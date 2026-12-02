"""Stage 2 — download Reels video-only streams.

Preferred path: yt-dlp with cookies exported from the authorized browser.
If the CLI network path is blocked (per-app VPN / TLS filtering) the browser
download module is used instead: the page's signed DASH manifest is fetched
inside the authorized session, which also yields a video-only stream.

No CAPTCHA or access restrictions are bypassed: if the page asks for a login
or a check, the download is recorded as failed and the run continues.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from common import (export_cookies, ffprobe_duration, ffprobe_streams, log, p,
                    read_json, run, which, write_json, pw_json, ROOT)
from collect import list_sources


def load_state(cfg: dict) -> dict:
    return read_json(p(cfg, "download_state"), {}) or {}


def save_state(cfg: dict, state: dict) -> None:
    write_json(p(cfg, "download_state"), state)


def _find_video(cfg: dict, video_id: str) -> Path | None:
    for ext in ("mp4", "webm", "mov", "mkv"):
        cand = p(cfg, "videos") / f"{video_id}.{ext}"
        if cand.exists() and cand.stat().st_size > 1024:
            return cand
    return None


def strip_audio(cfg: dict, path: Path) -> bool:
    res = run(["ffprobe", "-v", "error", "-select_streams", "a",
               "-show_entries", "stream=index", "-of", "csv=p=0", str(path)], timeout=60)
    if not res.stdout.strip():
        return False
    tmp = path.with_name(path.stem + ".noaudio" + path.suffix)
    res = run(["ffmpeg", "-hide_banner", "-nostdin", "-y", "-i", str(path),
               "-map", "0:v:0", "-c", "copy", "-an", str(tmp)], timeout=1800)
    if res.returncode == 0 and tmp.exists() and tmp.stat().st_size > 1024:
        path.unlink()
        tmp.rename(path)
        return True
    if tmp.exists():
        tmp.unlink()
    return False


def _record_success(cfg: dict, state: dict, video_id: str, rec: dict,
                    path: Path, method: str, extra: dict | None = None) -> None:
    streams = ffprobe_streams(path)
    duration = ffprobe_duration(path)
    entry = {
        "status": "ok",
        "file": str(path),
        "method": method,
        "bytes": path.stat().st_size,
        "width": streams.get("width"),
        "height": streams.get("height"),
        "duration": round(duration, 3),
        "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "url": rec.get("url"),
    }
    if extra:
        for k, v in extra.items():
            if v is not None:
                entry[k] = v
    state[video_id] = entry
    log(cfg, f"{video_id}: {entry['width']}x{entry['height']}, "
             f"{duration:.1f}s, {entry['bytes'] / 1e6:.1f}MB [{method}]", "INFO", "download")


def _probe_ytdlp(cfg: dict, url: str) -> bool:
    tool = which("yt-dlp")
    if not tool:
        return False
    cookies = p(cfg, "cookies")
    cmd = [tool, "--no-warnings", "--no-progress", "--simulate", "-f",
           cfg["download"].get("format", "bv*"), url]
    if cookies.exists():
        cmd[1:1] = ["--cookies", str(cookies)]
    try:
        res = run(cmd, timeout=60)
        return res.returncode == 0
    except Exception:
        return False


def download_ytdlp(cfg: dict, rec: dict, video_id: str) -> dict:
    tool = which("yt-dlp")
    if not tool:
        return {"ok": False, "error": "yt-dlp not installed"}
    cookies = p(cfg, "cookies")
    if not cookies.exists():
        export_cookies(cfg)
    fmt = cfg["download"].get("format", "bv*")
    fallback = cfg["download"].get("fallback_format", "b")
    outtmpl = str(p(cfg, "videos") / "%(id)s.%(ext)s")
    cmd = [tool, "--no-warnings", "--no-progress", "--no-playlist",
           "--write-info-json", "-f", f"{fmt}/{fallback}",
           "-o", outtmpl, rec["url"]]
    if cookies.exists():
        cmd[1:1] = ["--cookies", str(cookies)]
    res = run(cmd, timeout=1800)
    path = _find_video(cfg, video_id)
    if res.returncode != 0 or not path:
        err = (res.stderr or res.stdout)[-400:].strip()
        return {"ok": False, "error": err or "yt-dlp failed"}

    extra = {}
    info_path = p(cfg, "videos") / f"{video_id}.info.json"
    info = read_json(info_path)
    if info:
        extra = {"title": (info.get("title") or "")[:300],
                 "upload_date": info.get("upload_date")}
        try:
            info_path.unlink()
        except OSError:
            pass
    return {"ok": True, "path": path, "extra": extra}


def download_browser(cfg: dict, rec: dict, video_id: str) -> dict:
    out_path = p(cfg, "videos") / f"{video_id}.mp4"
    module = ROOT / "src" / "browser_download.js"
    js = f"""
const m = await import({json.dumps(str(module))});
const r = await m.downloadReel({{
  page: state.page,
  url: {json.dumps(rec['url'])},
  outPath: {json.dumps(str(out_path))}
}});
console.log("__RESULT__" + JSON.stringify(r));
"""
    try:
        data = pw_json(cfg, js, timeout_ms=300000)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[-500:]}
    if not data.get("ok"):
        return {"ok": False, "error": data.get("error") or "browser download failed"}
    if not out_path.exists():
        return {"ok": False, "error": "browser reported success but file is missing"}
    extra = {
        "kind": data.get("kind"),
        "has_audio": data.get("has_audio"),
        "duration": data.get("duration"),
        "username": data.get("username"),
    }
    return {"ok": True, "path": out_path, "extra": extra}


def download_all(cfg: dict, limit: int = 0, retry_failed: bool = False,
                 method: str | None = None) -> dict:
    reels = list_sources(cfg)
    state = load_state(cfg)
    dcfg = cfg.get("download", {})
    method = method or dcfg.get("mode", "auto")

    if not reels:
        log(cfg, "sources.json пуст — сначала выполните collect", "WARN", "download")
        return state

    todo = []
    for rec in reels:
        vid = rec["id"]
        prev = state.get(vid, {})
        if prev.get("status") == "ok" and _find_video(cfg, vid):
            continue
        if prev.get("status") == "error" and not retry_failed:
            continue
        todo.append(rec)
        if limit and len(todo) >= limit:
            break

    if not todo:
        log(cfg, "Нет новых видео для загрузки", "INFO", "download")
        return state

    if method == "auto":
        probe = todo[0]
        if _probe_ytdlp(cfg, probe["url"]):
            method = "ytdlp"
        else:
            method = "browser"
        log(cfg, f"Метод загрузки: {method}", "INFO", "download")

    delay = float(dcfg.get("delay_seconds", 2.0))
    ok = err = 0
    for i, rec in enumerate(todo, 1):
        vid = rec["id"]
        log(cfg, f"({i}/{len(todo)}) {vid}", "INFO", "download")
        result = download_browser(cfg, rec, vid) if method == "browser" else download_ytdlp(cfg, rec, vid)
        if result.get("ok"):
            path = result["path"]
            if dcfg.get("strip_audio", True):
                strip_audio(cfg, path)
            _record_success(cfg, state, vid, rec, path, method, result.get("extra"))
            ok += 1
        else:
            state[vid] = {
                "status": "error",
                "error": result.get("error", "unknown"),
                "url": rec.get("url"),
                "failed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            log(cfg, f"{vid}: ошибка — {str(result.get('error'))[:200]}", "WARN", "download")
            err += 1
        save_state(cfg, state)
        if i < len(todo):
            time.sleep(delay)

    log(cfg, f"Загрузка: {ok} ok, {err} ошибок", "INFO", "download")
    return state


def import_local(cfg: dict, folder: str) -> int:
    """Register local video files as sources (no network, no re-encode)."""
    src = Path(folder).expanduser().resolve()
    if not src.is_dir():
        log(cfg, f"Папка не найдена: {src}", "ERROR", "import")
        return 0
    state = load_state(cfg)
    vdir = p(cfg, "videos")
    count = 0
    for f in sorted(src.iterdir()):
        if f.suffix.lower() not in (".mp4", ".mov", ".m4v", ".webm", ".mkv"):
            continue
        vid = f.stem.replace(" ", "_")
        target = vdir / f"{vid}{f.suffix.lower()}"
        if not target.exists():
            shutil.copy2(f, target)
        state[vid] = {
            "status": "ok",
            "file": str(target),
            "method": "local",
            "bytes": target.stat().st_size,
            "imported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        count += 1
    save_state(cfg, state)
    log(cfg, f"Импортировано локальных видео: {count}", "INFO", "import")
    return count


def main(cfg: dict, args) -> None:
    if getattr(args, "import_dir", None):
        import_local(cfg, args.import_dir)
        return
    download_all(cfg, limit=getattr(args, "limit", 0) or 0,
                 retry_failed=getattr(args, "retry_failed", False),
                 method=getattr(args, "method", None))
