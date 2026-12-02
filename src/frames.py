"""Stage 2 — frame extraction with FFmpeg (original resolution, no filters)."""

from __future__ import annotations

import re
from pathlib import Path

from common import (ffprobe_duration, log, p, read_json, run, write_json,
                    ffprobe_streams)

PTS_RE = re.compile(r"pts_time:\s*([0-9.]+)")


def _video_path(cfg: dict, video_id: str, record: dict | None = None) -> str | None:
    if record and record.get("file"):
        return record["file"]
    vdir = p(cfg, "videos")
    for ext in ("mp4", "webm", "mov", "mkv"):
        cand = vdir / f"{video_id}.{ext}"
        if cand.exists():
            return str(cand)
    return None


def extract_frames(cfg: dict, video_id: str, record: dict | None = None,
                   force: bool = False) -> dict | None:
    fdir = p(cfg, "frames") / video_id
    meta_path = fdir / "frames_meta.json"
    if meta_path.exists() and not force:
        return read_json(meta_path)

    video = _video_path(cfg, video_id, record)
    if not video:
        log(cfg, f"Видео не найдено для {video_id}", "ERROR", "frames")
        return None

    fdir.mkdir(parents=True, exist_ok=True)
    for old in fdir.glob("*.jpg"):
        old.unlink()

    fps = float(cfg["frames"]["fps"])
    quality = int(cfg["frames"]["jpeg_quality"])
    limit = int(cfg["frames"].get("max_frames_per_video") or 0)

    vf = f"fps={fps},showinfo"
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-i", video,
           "-vf", vf, "-q:v", str(quality), "-fps_mode", "vfr"]
    if limit:
        cmd += ["-frames:v", str(limit)]
    cmd.append(str(fdir / "%06d.jpg"))

    res = run(cmd, timeout=7200)
    if res.returncode != 0:
        log(cfg, f"ffmpeg error {video_id}: {res.stderr[-500:]}", "ERROR", "frames")
        return None

    timecodes = [float(x) for x in PTS_RE.findall(res.stderr)]
    files = sorted(fdir.glob("*.jpg"))
    if not files:
        log(cfg, f"Кадры не извлечены: {video_id}", "ERROR", "frames")
        return None

    frames = []
    for idx, f in enumerate(files):
        tc = timecodes[idx] if idx < len(timecodes) else idx / fps
        new_name = f"f{idx:05d}_t{tc:08.3f}.jpg"
        target = fdir / new_name
        if f.name != new_name:
            f.rename(target)
        frames.append({"i": idx, "file": new_name, "t": round(tc, 3)})

    streams = ffprobe_streams(Path(video))
    duration = ffprobe_duration(Path(video))
    meta = {
        "video_id": video_id,
        "video": video,
        "fps": fps,
        "width": streams.get("width"),
        "height": streams.get("height"),
        "duration": round(duration, 3),
        "count": len(frames),
        "frames": frames,
    }
    write_json(meta_path, meta)
    log(cfg, f"{video_id}: {len(frames)} кадров @ {fps} fps "
             f"({meta['width']}x{meta['height']}, {duration:.1f}s)", "INFO", "frames")
    return meta


def main(cfg: dict, args) -> None:
    from common import read_json as rj
    state = rj(p(cfg, "download_state"), {}) or {}
    ids = [vid for vid, rec in state.items() if rec.get("status") == "ok"]
    if getattr(args, "video", None):
        ids = [args.video]
    for i, vid in enumerate(ids, 1):
        extract_frames(cfg, vid, state.get(vid), force=getattr(args, "force", False))
