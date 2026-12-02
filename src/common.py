"""Shared helpers for Instagram Extractor.

Only the Python standard library is used. Heavy lifting lives in FFmpeg,
yt-dlp and the compiled Apple Vision helper (src/analyze.swift).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
BUILD_DIR = ROOT / ".build"
VISION_BIN = BUILD_DIR / "vision-analyze"
CROP_BIN = BUILD_DIR / "portrait-crop"
SESSION_FILE = ROOT / "output" / ".playwriter_session.json"


# ---------------------------------------------------------------- config / fs

def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise SystemExit(
            "Не найден config.json.\n"
            "Скопируйте config.example.json в config.json и укажите profile_url:\n"
            "  cp config.example.json config.json"
        )
    with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


def save_config(cfg: dict) -> None:
    write_json(CONFIG_PATH, cfg)


def p(cfg: dict, key: str) -> Path:
    return ROOT / cfg["paths"][key]


def ensure_dirs(cfg: dict) -> None:
    for key in ("output", "videos", "frames", "candidates", "rejected", "selected", "logs"):
        p(cfg, key).mkdir(parents=True, exist_ok=True)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(path: Path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ------------------------------------------------------------------- logging

_LOG_PATH: Path | None = None


def _log_path(cfg: dict) -> Path:
    global _LOG_PATH
    if _LOG_PATH is None:
        _LOG_PATH = p(cfg, "logs") / "run.log"
    return _LOG_PATH


def log(cfg: dict, msg: str, level: str = "INFO", stage: str = "") -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    prefix = f"[{ts}] {level:5s}"
    if stage:
        prefix += f" [{stage}]"
    line = f"{prefix} {msg}"
    print(line, flush=True)
    try:
        path = _log_path(cfg)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().isoformat(timespec='seconds')} {level:5s} {stage:12s} {msg}\n")
    except OSError:
        pass


# ------------------------------------------------------------------ processes

def run(cmd: list[str], timeout: float | None = None, cwd: Path | None = None,
        input_text: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd or ROOT),
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def which(tool: str) -> str | None:
    return shutil.which(tool)


def require_tool(cfg: dict, tool: str, hint: str) -> str:
    found = which(tool)
    if not found:
        log(cfg, f"Не найден инструмент '{tool}'. {hint}", "ERROR")
        sys.exit(1)
    return found


def ffprobe_duration(path: Path) -> float:
    try:
        res = run([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=nw=1:nk=1", str(path),
        ], timeout=60)
        return float(res.stdout.strip() or 0)
    except (ValueError, subprocess.TimeoutExpired):
        return 0.0


def ffprobe_streams(path: Path) -> dict:
    try:
        res = run([
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,avg_frame_rate,codec_name",
            "-of", "json", str(path),
        ], timeout=60)
        data = json.loads(res.stdout or "{}")
        return (data.get("streams") or [{}])[0]
    except (json.JSONDecodeError, subprocess.TimeoutExpired):
        return {}


# --------------------------------------------------------------- apple build

def ensure_vision_bin(cfg: dict) -> Path:
    src = ROOT / "src" / "analyze.swift"
    if VISION_BIN.exists() and VISION_BIN.stat().st_mtime >= src.stat().st_mtime:
        return VISION_BIN
    BUILD_DIR.mkdir(exist_ok=True)
    log(cfg, "Сборка Apple Vision анализатора (swiftc -O)...", "INFO", "build")
    res = run(["swiftc", "-O", "-o", str(VISION_BIN), str(src)], timeout=600)
    if res.returncode != 0:
        log(cfg, f"swiftc error: {res.stderr[:2000]}", "ERROR", "build")
        sys.exit(1)
    return VISION_BIN


def ensure_crop_bin(cfg: dict) -> Path:
    src = ROOT / "src" / "crop.swift"
    if CROP_BIN.exists() and CROP_BIN.stat().st_mtime >= src.stat().st_mtime:
        return CROP_BIN
    BUILD_DIR.mkdir(exist_ok=True)
    log(cfg, "Сборка кроппера портретов...", "INFO", "build")
    res = run(["swiftc", "-O", "-o", str(CROP_BIN), str(src)], timeout=600)
    if res.returncode != 0:
        log(cfg, f"swiftc error: {res.stderr[:2000]}", "ERROR", "build")
        sys.exit(1)
    return CROP_BIN


# ----------------------------------------------------------------- playwriter

def _pw(args: list[str], timeout: float = 120) -> subprocess.CompletedProcess:
    return run(["playwriter"] + args, timeout=timeout)


def pw_sessions() -> list[int]:
    res = _pw(["session", "list"], timeout=60)
    ids = []
    for line in (res.stdout + res.stderr).splitlines():
        parts = line.split()
        # Table rows start with the numeric session id: "4  Chromium  -  install:..."
        if len(parts) >= 4 and parts[0].isdigit():
            ids.append(int(parts[0]))
    return ids


def ensure_session(cfg: dict, force_new: bool = False) -> int:
    """Return a live Playwriter session id, creating one when needed."""
    stored = read_json(SESSION_FILE, {}) or {}
    sid = stored.get("id")
    live = pw_sessions()
    if not force_new and sid and sid in live:
        return int(sid)
    res = _pw(["session", "new"], timeout=120)
    text = res.stdout + res.stderr
    for line in text.splitlines():
        if line.lower().startswith("session ") and "created" in line.lower():
            try:
                sid = int(line.split()[1])
            except (ValueError, IndexError):
                continue
            write_json(SESSION_FILE, {"id": sid, "created_at": now_iso()})
            log(cfg, f"Playwriter session {sid} создана", "INFO", "browser")
            return sid
    raise RuntimeError(f"Не удалось создать Playwriter сессию: {text[:500]}")


def pw_eval(cfg: dict, js: str, timeout_ms: int = 60000) -> str:
    """Run JS in the current Playwriter session and return console output."""
    sid = ensure_session(cfg)
    bootstrap = (
        "if (!state.page || state.page.isClosed()) { state.page = await context.newPage(); }\n"
        + js
    )
    res = _pw(["-s", str(sid), "--timeout", str(timeout_ms), "-e", bootstrap],
              timeout=timeout_ms / 1000 + 30)
    out = res.stdout + res.stderr
    if res.returncode != 0:
        raise RuntimeError(out[-3000:])
    return out


def pw_json(cfg: dict, js: str, timeout_ms: int = 60000) -> dict:
    """Like pw_eval but expects a `__RESULT__{json}` marker line."""
    out = pw_eval(cfg, js, timeout_ms)
    for line in out.splitlines():
        if "__RESULT__" in line:
            payload = line.split("__RESULT__", 1)[1].strip()
            return json.loads(payload)
    raise RuntimeError(f"Playwriter не вернул результат: {out[-2000:]}")


def export_cookies(cfg: dict) -> Path:
    """Export instagram.com cookies from the authorized browser into Netscape format."""
    out_path = p(cfg, "cookies")
    js = f"""
const fs = await import("node:fs");
const cookies = await context.cookies(["https://www.instagram.com/", "https://www.instagram.com"]);
if (!cookies.length) {{ console.log("__RESULT__" + JSON.stringify({{count: 0}})); }}
else {{
  const lines = ["# Netscape HTTP Cookie File", "# exported by Instagram Extractor"];
  for (const c of cookies) {{
    lines.push([c.domain, c.domain.startsWith(".") ? "TRUE" : "FALSE", c.path,
                c.secure ? "TRUE" : "FALSE", c.expires && c.expires > 0 ? Math.floor(c.expires) : 0,
                c.name, c.value].join("\\t"));
  }}
  fs.writeFileSync({json.dumps(str(out_path))}, lines.join("\\n") + "\\n", {{mode: 0o600}});
  console.log("__RESULT__" + JSON.stringify({{count: cookies.length}}));
}}
"""
    data = pw_json(cfg, js)
    log(cfg, f"Экспортировано cookies: {data.get('count', 0)}", "INFO", "cookies")
    if not data.get("count"):
        log(cfg, "Cookies Instagram не найдены — браузер не авторизован?", "WARN", "cookies")
    return out_path


# ------------------------------------------------------------------- misc ui

def human_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def progress(i: int, total: int, label: str = "") -> str:
    pct = 100 * i / total if total else 0
    return f"{i}/{total} ({pct:.0f}%) {label}".strip()
