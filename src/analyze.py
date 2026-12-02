"""Stage 3 — local frame analysis through the compiled Apple Vision helper."""

from __future__ import annotations

import json
import subprocess
import sys

from common import (ROOT, ensure_vision_bin, log, p, read_json, write_json,
                    ffprobe_duration)


def _analysis_dir(cfg: dict):
    d = p(cfg, "output") / "analysis"
    d.mkdir(parents=True, exist_ok=True)
    return d


def analyze_frames(cfg: dict, video_id: str, force: bool = False) -> dict | None:
    meta_path = p(cfg, "frames") / video_id / "frames_meta.json"
    meta = read_json(meta_path)
    if not meta:
        log(cfg, f"Нет frames_meta.json для {video_id}", "WARN", "analyze")
        return None

    out_path = _analysis_dir(cfg) / f"{video_id}.json"
    existing = read_json(out_path)
    if existing and existing.get("done") and not force:
        return existing

    frames = meta["frames"]
    if force:
        existing = None
    done = (existing or {}).get("frames", {})

    todo = [f for f in frames if f["file"] not in done]
    if not todo:
        return existing

    bin_path = ensure_vision_bin(cfg)
    a = cfg["analysis"]
    fdir = p(cfg, "frames") / video_id

    payload = []
    for f in todo:
        payload.append(json.dumps({
            "path": str(fdir / f["file"]),
            "text": bool(a.get("detect_text", True)),
            "text_level": a.get("text_level", "fast"),
            "classify": bool(a.get("detect_classification", True)),
            "body": bool(a.get("detect_body", True)),
        }, ensure_ascii=False))

    log(cfg, f"{video_id}: анализ {len(todo)} кадров...", "INFO", "analyze")
    proc = subprocess.run(
        [str(bin_path)],
        input="\n".join(payload) + "\n",
        capture_output=True, text=True, timeout=7200,
    )
    if proc.returncode != 0:
        log(cfg, f"vision-analyze error {video_id}: {proc.stderr[-800:]}", "ERROR", "analyze")
        return existing

    by_path = {}
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        by_path[rec.get("path")] = rec

    ok = 0
    for f in todo:
        rec = by_path.get(str(fdir / f["file"]))
        if not rec or not rec.get("ok"):
            done[f["file"]] = {"error": (rec or {}).get("error", "analysis failed")}
            continue
        done[f["file"]] = rec
        ok += 1

    result = {
        "video_id": video_id,
        "done": True,
        "analyzed": len(done),
        "errors": len(todo) - ok,
        "duration": meta.get("duration"),
        "width": meta.get("width"),
        "height": meta.get("height"),
        "frames": done,
    }
    write_json(out_path, result)
    log(cfg, f"{video_id}: готово {ok}/{len(todo)} кадров", "INFO", "analyze")
    return result


def iter_analysis(cfg: dict):
    """Yield (video_id, meta, frame_meta, analysis) for every analyzed frame."""
    state = read_json(p(cfg, "download_state"), {}) or {}
    for video_id in state:
        meta = read_json(p(cfg, "frames") / video_id / "frames_meta.json")
        ana = read_json(_analysis_dir(cfg) / f"{video_id}.json")
        if not meta or not ana:
            continue
        for f in meta["frames"]:
            rec = ana.get("frames", {}).get(f["file"])
            if rec and rec.get("ok"):
                yield video_id, meta, f, rec


def main(cfg: dict, args) -> None:
    state = read_json(p(cfg, "download_state"), {}) or {}
    ids = [vid for vid, rec in state.items() if rec.get("status") == "ok"]
    if getattr(args, "video", None):
        ids = [args.video]
    for i, vid in enumerate(ids, 1):
        analyze_frames(cfg, vid, force=getattr(args, "force", False))
