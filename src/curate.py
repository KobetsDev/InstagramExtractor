"""Stage 4 — filtering, dedupe, categorization, portrait crops and metadata."""

from __future__ import annotations

import json
import math
import os
import shutil
from pathlib import Path

from common import (ensure_crop_bin, log, now_iso, p, read_json, run,
                    write_json, CROP_BIN, ROOT)
from analyze import iter_analysis


# ------------------------------------------------------------------ filtering

def _best_face(rec: dict) -> dict | None:
    faces = rec.get("faces") or []
    return faces[0] if faces else None


def quality_score(rec: dict, face: dict, cfg: dict) -> float:
    sharp = float(face.get("face_sharpness") or 0)
    sharp_norm = min(1.0, math.log1p(sharp) / math.log1p(400))
    brightness = float(face.get("face_brightness") or 0)
    exposure = max(0.0, 1.0 - abs(brightness - 140.0) / 140.0)
    box = face.get("box") or {}
    size = min(1.0, float(box.get("h") or 0) / 0.35)
    landmarks = float(face.get("landmark_completeness") or 0)
    q = (0.45 * float(face.get("capture_quality") or 0)
         + 0.20 * sharp_norm
         + 0.15 * exposure
         + 0.10 * size
         + 0.10 * landmarks)
    text_area = 0.0
    for tb in (rec.get("text_boxes_xywh") or []):
        if isinstance(tb, (list, tuple)) and len(tb) >= 4:
            text_area += max(0.0, float(tb[2])) * max(0.0, float(tb[3]))
    q -= min(0.18, 0.35 * min(1.0, text_area))   # burned-in captions hurt photo value
    return round(max(0.0, min(1.0, q)), 4)


def evaluate(rec: dict, cfg: dict) -> tuple[bool, list[str], dict]:
    a = cfg["analysis"]
    reasons: list[str] = []
    face = _best_face(rec)
    if not face:
        return False, ["no_face"], {}

    box = face.get("box") or {}
    fh = float(box.get("h") or 0)
    fw = float(box.get("w") or 0)
    quality = float(face.get("capture_quality") or 0)
    sharp = float(face.get("face_sharpness") or 0)
    bright = float(face.get("face_brightness") or 0)
    over = float(face.get("face_overexposed") or 0)
    under = float(face.get("face_underexposed") or 0)
    yaw = abs(float(face.get("yaw_deg") or 0))
    roll = abs(float(face.get("roll_deg") or 0))
    landmarks = float(face.get("landmark_completeness") or 0)
    text_overlap = float(rec.get("text_face_overlap") or 0)

    if int(rec.get("face_count") or 0) > 1 and a.get("reject_multiple_faces", True):
        reasons.append("multiple_faces")
    if fh < a["min_face_height_ratio"] or float(face.get("area_ratio") or 0) < a["min_face_area_ratio"]:
        reasons.append("face_too_small")
    if quality < a["min_capture_quality"]:
        reasons.append("low_capture_quality")
    if sharp < a["min_sharpness"]:
        reasons.append("blurry")
    if bright < a["min_brightness"]:
        reasons.append("too_dark")
    if bright > a["max_brightness"]:
        reasons.append("too_bright")
    if over > a["max_overexposed_ratio"]:
        reasons.append("overexposed")
    if under > a["max_underexposed_ratio"]:
        reasons.append("underexposed")
    if yaw > a["max_abs_yaw_deg"]:
        reasons.append("extreme_yaw")
    if roll > a["max_abs_roll_deg"]:
        reasons.append("tilted")
    if text_overlap > a["max_text_overlap_ratio"]:
        reasons.append("text_over_face")
    if landmarks < 0.6:
        reasons.append("landmarks_incomplete")
    if float(rec.get("saturation") or 0) < a.get("min_saturation", 0.04):
        reasons.append("monochrome")

    # Face clipped by the frame edge.
    bx = float(box.get("x") or 0)
    by = float(box.get("y") or 0)
    bw = float(box.get("w") or 0)
    bh = float(box.get("h") or 0)
    if bx <= 0.004 or bx + bw >= 0.996 or by + bh >= 0.996:
        reasons.append("face_cropped")

    # Medical / sensitive scene heuristics (local classification + OCR).
    labels = rec.get("labels") or []
    min_conf = a.get("medical_label_min_confidence", 0.3)
    for item in labels:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        label, conf = str(item[0]).lower(), float(item[1])
        if conf >= min_conf and any(word in label for word in a.get("medical_labels", [])):
            reasons.append("medical_scene")
            break

    text_lower = " ".join(rec.get("text") or []).lower()
    if text_lower and any(k in text_lower for k in a.get("medical_text_keywords", [])):
        reasons.append("medical_text")

    visible = rec.get("body_visible") or {}
    text_boxes = rec.get("text_boxes_xywh") or []
    text_area = 0.0
    for tb in text_boxes:
        if isinstance(tb, (list, tuple)) and len(tb) >= 4:
            text_area += max(0.0, float(tb[2])) * max(0.0, float(tb[3]))
    text_area = min(1.0, text_area)

    metrics = {
        "face_box": box,
        "body_visible": sorted(visible.keys()),
        "text_area": round(text_area, 4),
        "face_h": round(fh, 4),
        "capture_quality": round(quality, 4),
        "sharpness": round(sharp, 2),
        "brightness": round(bright, 2),
        "overexposed": round(over, 4),
        "underexposed": round(under, 4),
        "yaw_deg": round(float(face.get("yaw_deg") or 0), 2),
        "roll_deg": round(float(face.get("roll_deg") or 0), 2),
        "smile": round(float(face.get("smile") or 0), 4),
        "mouth_open": round(float(face.get("mouth_open") or 0), 4),
        "landmarks": round(landmarks, 3),
        "text_overlap": round(text_overlap, 4),
        "saturation": round(float(rec.get("saturation") or 0), 4),
        "score": quality_score(rec, face, cfg),
    }
    return (len(reasons) == 0), reasons, metrics


# --------------------------------------------------------------------- dedupe

def hamming(a: str, b: str) -> int:
    try:
        return (int(a, 16) ^ int(b, 16)).bit_count()
    except (TypeError, ValueError):
        return 64


def _is_duplicate(new: dict, old: dict, cfg: dict) -> bool:
    d = cfg["dedupe"]
    hd = hamming(new.get("dhash", ""), old.get("dhash", ""))
    fhd = hamming(new.get("face_dhash", ""), old.get("face_dhash", ""))
    yaw_diff = abs(new["metrics"]["yaw_deg"] - old["metrics"]["yaw_deg"])
    smile_diff = abs(new["metrics"]["smile"] - old["metrics"]["smile"])

    if new["video_id"] != old["video_id"]:
        return hd <= d["cross_video_hash_distance"]

    dt = abs(new["timecode"] - old["timecode"])
    near = dt <= d["time_window_seconds"]
    limit = d["hash_distance"] if near else max(2, d["hash_distance"] - 2)
    same_pose = yaw_diff <= d["pose_delta_deg"] and smile_diff <= d["smile_delta"]
    if same_pose and hd <= limit:
        return True
    if near and same_pose and fhd <= limit:
        return True
    return False


def dedupe(candidates: list[dict], cfg: dict) -> tuple[list[dict], list[dict]]:
    """Near-duplicate removal.

    Same-video comparisons look at every accepted frame of that video.
    Cross-video comparisons use 8x8-bit band indexing on the 64-bit dHash:
    two hashes within 7 bits always share at least one band, so with the
    default threshold (<=4) no true duplicate can be missed.
    """
    accepted: list[dict] = []
    by_video: dict[str, list[dict]] = {}
    bands = [dict() for _ in range(8)]

    def add(item: dict) -> None:
        accepted.append(item)
        by_video.setdefault(item["video_id"], []).append(item)
        try:
            h = int(item.get("dhash") or "0", 16)
        except ValueError:
            return
        for bi in range(8):
            key = (h >> (bi * 8)) & 0xFF
            bands[bi].setdefault(key, []).append(item)

    def remove(item: dict) -> None:
        accepted.remove(item)
        by_video.get(item["video_id"], []).remove(item)
        try:
            h = int(item.get("dhash") or "0", 16)
        except ValueError:
            return
        for bi in range(8):
            key = (h >> (bi * 8)) & 0xFF
            lst = bands[bi].get(key)
            if lst and item in lst:
                lst.remove(item)

    dropped: list[dict] = []
    for cand in candidates:
        dup_of = None
        for prev in by_video.get(cand["video_id"], []):
            if _is_duplicate(cand, prev, cfg):
                dup_of = prev
                break
        if not dup_of:
            try:
                h = int(cand.get("dhash") or "0", 16)
            except ValueError:
                h = 0
            checked = set()
            for bi in range(8):
                key = (h >> (bi * 8)) & 0xFF
                for prev in bands[bi].get(key, []):
                    pid = id(prev)
                    if pid in checked or prev["video_id"] == cand["video_id"]:
                        continue
                    checked.add(pid)
                    if hamming(cand.get("dhash", ""), prev.get("dhash", "")) <= cfg["dedupe"]["cross_video_hash_distance"]:
                        dup_of = prev
                        break
                if dup_of:
                    break

        if not dup_of:
            add(cand)
            continue

        if cand["metrics"]["score"] > dup_of["metrics"]["score"] + 0.02:
            remove(dup_of)
            dup_of["status"] = "rejected"
            dup_of["reasons"] = ["duplicate"]
            dup_of["duplicate_of"] = cand["id"]
            dropped.append(dup_of)
            add(cand)
        else:
            cand["status"] = "rejected"
            cand["reasons"] = ["duplicate"]
            cand["duplicate_of"] = dup_of["id"]
            dropped.append(cand)

    return accepted, dropped


# ---------------------------------------------------------------- categorize

def categorize(metrics: dict, rec: dict, cfg: dict) -> tuple[list[str], str, str, str]:
    c = cfg["categorize"]
    yaw = metrics["yaw_deg"]
    smile = metrics["smile"]
    ay = abs(yaw)

    if ay <= c["frontal_max_yaw"]:
        pose = "frontal"
    elif ay <= c["three_quarter_max_yaw"]:
        pose = "three_quarter_right" if yaw > 0 else "three_quarter_left"
    elif ay <= c["profile_max_yaw"]:
        pose = "profile_right" if yaw > 0 else "profile_left"
    else:
        pose = "profile_right" if yaw > 0 else "profile_left"

    if smile >= c["smile_threshold"]:
        expression = "smile"
    elif smile <= c["neutral_max_smile"]:
        expression = "neutral"
    else:
        expression = "other"

    visible = set(metrics.get("body_visible") or [])
    if "left_ankle" in visible or "right_ankle" in visible:
        framing = "full"
    elif "left_hip" in visible or "right_hip" in visible:
        framing = "waist"
    elif metrics["face_h"] >= c["bust_min_face_ratio"]:
        framing = "bust"
    else:
        framing = "bust"

    cats = [pose]
    if expression in ("smile", "neutral"):
        cats.append(expression)
    cats.append(framing)
    if framing in ("waist", "full"):
        cats.append("body")
    return cats, pose, expression, framing


# --------------------------------------------------------------------- crops

def build_crops(cfg: dict, candidates: list[dict], out_dir: Path) -> None:
    if not candidates:
        return
    bin_path = ensure_crop_bin(cfg)
    out_dir.mkdir(parents=True, exist_ok=True)
    jobs = []
    for cand in candidates:
        box = cand["metrics"].get("face_box")
        if not box:
            continue
        dst = out_dir / f"{cand['id']}.jpg"
        thumb = out_dir.parent / "thumbs" / f"{cand['id']}.jpg"
        cand["crop"] = str(dst)
        cand["thumb"] = str(thumb)
        jobs.append({"src": cand["file"], "dst": str(dst), "box": box,
                     "padding": cfg["categorize"]["crop_padding"],
                     "quality": cfg["categorize"]["crop_jpeg_quality"] / 100.0,
                     "thumb": str(thumb), "thumb_size": 360})
    payload = "\n".join(json.dumps(j, ensure_ascii=False) for j in jobs)
    res = run([str(bin_path)], input_text=payload + "\n", timeout=3600)
    if res.returncode != 0:
        log(cfg, f"crop error: {res.stderr[-500:]}", "WARN", "curate")


def _cleanup_stale(folder: Path, keep: set[str], subdirs: set[str]) -> None:
    for f in folder.glob("*.jpg"):
        if f.stem not in keep:
            f.unlink(missing_ok=True)
    for sub in subdirs:
        d = folder / sub
        if d.is_dir():
            for f in d.glob("*.jpg"):
                if f.stem not in keep:
                    f.unlink(missing_ok=True)


def _link(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


# ---------------------------------------------------------------------- main

def curate(cfg: dict) -> dict:
    cand_dir = p(cfg, "candidates")
    rej_dir = p(cfg, "rejected")
    crops_dir = cand_dir / "crops"
    cand_dir.mkdir(parents=True, exist_ok=True)
    rej_dir.mkdir(parents=True, exist_ok=True)

    log(cfg, "Фильтрация кадров...", "INFO", "curate")
    dl_state = read_json(p(cfg, "download_state"), {}) or {}
    total = 0
    candidates: list[dict] = []
    rejected: list[dict] = []

    for video_id, meta, frame, rec in iter_analysis(cfg):
        total += 1
        ok, reasons, metrics = evaluate(rec, cfg)
        face = _best_face(rec) or {}
        item = {
            "id": f"{video_id}_{frame['i']:05d}",
            "video_id": video_id,
            "timecode": frame["t"],
            "file": str(p(cfg, "frames") / video_id / frame["file"]),
            "url": dl_state.get(video_id, {}).get("url")
                   or f"https://www.instagram.com/reel/{video_id}/",
            "width": rec.get("width"),
            "height": rec.get("height"),
            "dhash": rec.get("dhash", ""),
            "face_dhash": face.get("face_dhash", ""),
            "metrics": metrics,
            "status": "candidate" if ok else "rejected",
            "reasons": reasons,
        }
        (candidates if ok else rejected).append(item)

    log(cfg, f"Проанализировано {total}, прошло фильтр {len(candidates)}, "
             f"отклонено {len(rejected)}", "INFO", "curate")

    candidates.sort(key=lambda x: (x["video_id"], x["timecode"]))
    kept, dupes = dedupe(candidates, cfg)
    rejected.extend(dupes)
    log(cfg, f"После удаления дубликатов: {len(kept)} (удалено {len(dupes)})", "INFO", "curate")

    for item in kept:
        cats, pose, expression, framing = categorize(item["metrics"], item, cfg)
        item["categories"] = cats
        item["pose"] = pose
        item["expression"] = expression
        item["framing"] = framing

    build_crops(cfg, kept, crops_dir)

    # Drop links/crops left over from previous runs (frames that changed status).
    _cleanup_stale(cand_dir, {item["id"] for item in kept}, {"crops", "thumbs"})
    _cleanup_stale(rej_dir, {item["id"] for item in rejected}, set())

    # Materialise candidate / rejected folders as hardlinks (no extra disk use).
    for item in kept:
        _link(Path(item["file"]), cand_dir / f"{item['id']}.jpg")
    for item in rejected:
        _link(Path(item["file"]), rej_dir / f"{item['id']}.jpg")

    meta = {
        "generated_at": now_iso(),
        "profile": cfg.get("profile_url"),
        "counts": {
            "analyzed": total,
            "candidates": len(kept),
            "rejected": len(rejected),
            "duplicates": len(dupes),
        },
        "frames": {item["id"]: item for item in kept},
    }
    write_json(p(cfg, "metadata"), meta)
    write_json(rej_dir / "manifest.json", {
        "generated_at": now_iso(),
        "frames": {item["id"]: {"reasons": item.get("reasons", []),
                                "video_id": item["video_id"],
                                "timecode": item["timecode"],
                                "file": item["file"]} for item in rejected},
    })
    log(cfg, f"metadata.json: {len(kept)} кандидатов", "INFO", "curate")
    return meta


def main(cfg: dict, args) -> None:
    curate(cfg)
