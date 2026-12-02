#!/usr/bin/env python3
"""Instagram Extractor — local pipeline for building a portrait reference library.

Usage:
  python3 src/cli.py collect   [--limit N]
  python3 src/cli.py download  [--limit N] [--retry-failed] [--method auto|browser|ytdlp]
  python3 src/cli.py download  --import-dir /path/to/videos
  python3 src/cli.py frames    [--video ID] [--force]
  python3 src/cli.py analyze   [--video ID] [--force]
  python3 src/cli.py curate
  python3 src/cli.py gallery
  python3 src/cli.py serve     [--port 8765] [--no-open]
  python3 src/cli.py export    [--ids ID,ID]
  python3 src/cli.py status
  python3 src/cli.py run       [--limit N] [--method auto|browser|ytdlp] [--serve]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (ROOT, ensure_dirs, load_config, log, now_iso, p, read_json,
                    write_json, export_cookies, ensure_session, pw_sessions)


def cmd_doctor(cfg: dict, args) -> None:
    import shutil as _sh
    import subprocess as _sp
    print("Окружение:")
    for tool, hint in (("ffmpeg", "brew install ffmpeg"), ("ffprobe", "brew install ffmpeg"),
                       ("yt-dlp", "brew install yt-dlp"), ("swiftc", "Xcode Command Line Tools"),
                       ("playwriter", "npm i -g playwriter")):
        path = _sh.which(tool)
        print(f"  {tool:10s} {'OK  ' + path if path else 'НЕТ  (' + hint + ')'}")
    if _sh.which("swiftc"):
        out = _sp.run(["swiftc", "--version"], capture_output=True, text=True).stdout.splitlines()
        print(f"  swift      {out[0] if out else ''}")
    print(f"  python     {sys.version.split()[0]}")
    try:
        from common import pw_sessions
        print(f"  playwriter sessions: {pw_sessions()}")
    except Exception as exc:  # noqa: BLE001
        print(f"  playwriter sessions: ошибка {exc}")


def cmd_status(cfg: dict, args) -> None:
    sources = read_json(p(cfg, "sources"), {}) or {}
    state = read_json(p(cfg, "download_state"), {}) or {}
    meta = read_json(p(cfg, "metadata"), {}) or {}
    decisions = read_json(p(cfg, "decisions"), {}) or {}
    ok = sum(1 for v in state.values() if v.get("status") == "ok")
    bad = sum(1 for v in state.values() if v.get("status") == "error")
    approved = sum(1 for v in decisions.values() if v.get("decision") == "approved")
    print(f"Профиль:            {cfg.get('profile_url')}")
    print(f"Ссылок в sources:   {len(sources.get('reels', []))}")
    print(f"Видео скачано:      {ok} (ошибок: {bad})")
    print(f"Кандидатов:         {len(meta.get('frames', {}))}")
    print(f"Одобрено вручную:   {approved}")
    print(f"Сессии Playwriter:  {pw_sessions()}")


def cmd_export(cfg: dict, args) -> None:
    from serve import export_selected
    decisions = read_json(p(cfg, "decisions"), {}) or {}
    ids = [x for x in (args.ids or "").split(",") if x] or \
          [k for k, v in decisions.items() if v.get("decision") == "approved"]
    n = export_selected(cfg, ids)
    print(f"Экспортировано {n} фото в {p(cfg, 'selected')}")


def cmd_run(cfg: dict, args) -> None:
    from collect import collect
    from download import download_all
    from frames import extract_frames
    from analyze import analyze_frames
    from curate import curate
    from gallery import build_gallery

    ensure_dirs(cfg)
    ensure_session(cfg)
    export_cookies(cfg)

    collect(cfg)
    state = download_all(cfg, limit=args.limit or 0, retry_failed=args.retry_failed,
                         method=args.method)

    ids = [vid for vid, rec in state.items() if rec.get("status") == "ok"]
    for vid in ids:
        extract_frames(cfg, vid, state.get(vid), force=args.force)
    for vid in ids:
        analyze_frames(cfg, vid, force=args.force)

    curate(cfg)
    build_gallery(cfg)
    cmd_status(cfg, args)

    if args.serve:
        from serve import serve
        serve(cfg, open_browser=True)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Instagram Extractor")
    ap.add_argument("--config", default=None, help="путь к config.json")
    sub = ap.add_subparsers(dest="command", required=True)

    s = sub.add_parser("collect", help="собрать ссылки на Reels")
    s.add_argument("--limit", type=int, default=0)

    s = sub.add_parser("download", help="скачать видео")
    s.add_argument("--limit", type=int, default=0)
    s.add_argument("--retry-failed", action="store_true")
    s.add_argument("--method", choices=["auto", "browser", "ytdlp"], default=None)
    s.add_argument("--import-dir", default=None)

    s = sub.add_parser("cookies", help="экспортировать cookies из браузера")

    s = sub.add_parser("frames", help="извлечь кадры")
    s.add_argument("--video", default=None)
    s.add_argument("--force", action="store_true")

    s = sub.add_parser("analyze", help="анализ кадров через Apple Vision")
    s.add_argument("--video", default=None)
    s.add_argument("--force", action="store_true")

    sub.add_parser("curate", help="фильтрация, дубликаты, категории, кропы")
    sub.add_parser("gallery", help="собрать gallery.html")

    s = sub.add_parser("serve", help="локальный сервер галереи")
    s.add_argument("--port", type=int, default=None)
    s.add_argument("--no-open", action="store_true")

    s = sub.add_parser("export", help="экспорт одобренных фото")
    s.add_argument("--ids", default="")

    sub.add_parser("status", help="состояние пайплайна")
    sub.add_parser("doctor", help="проверка окружения")

    s = sub.add_parser("run", help="полный цикл")
    s.add_argument("--limit", type=int, default=0)
    s.add_argument("--method", choices=["auto", "browser", "ytdlp"], default=None)
    s.add_argument("--force", action="store_true")
    s.add_argument("--retry-failed", action="store_true")
    s.add_argument("--serve", action="store_true")
    return ap


def main() -> None:
    args = build_parser().parse_args()
    cfg = load_config()
    if args.config:
        with open(args.config, encoding="utf-8") as fh:
            cfg = json.load(fh)
    ensure_dirs(cfg)
    log(cfg, f"Команда: {args.command}", "INFO", "cli")

    if args.command == "collect":
        from collect import collect
        collect(cfg, limit=args.limit)
    elif args.command == "download":
        from download import import_local, download_all
        if args.import_dir:
            import_local(cfg, args.import_dir)
        else:
            download_all(cfg, limit=args.limit, retry_failed=args.retry_failed,
                         method=args.method)
    elif args.command == "cookies":
        ensure_session(cfg)
        export_cookies(cfg)
    elif args.command == "frames":
        from frames import main as frames_main
        frames_main(cfg, args)
    elif args.command == "analyze":
        from analyze import main as analyze_main
        analyze_main(cfg, args)
    elif args.command == "curate":
        from curate import curate
        curate(cfg)
    elif args.command == "gallery":
        from gallery import build_gallery
        build_gallery(cfg)
    elif args.command == "serve":
        from serve import serve
        serve(cfg, port=args.port, open_browser=not args.no_open)
    elif args.command == "export":
        cmd_export(cfg, args)
    elif args.command == "status":
        cmd_status(cfg, args)
    elif args.command == "doctor":
        cmd_doctor(cfg, args)
    elif args.command == "run":
        cmd_run(cfg, args)


if __name__ == "__main__":
    main()
