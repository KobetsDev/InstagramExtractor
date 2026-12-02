"""Minimal local gallery server (stdlib only).

Endpoints:
  GET  /                 -> output/gallery.html
  GET  /api/photos       -> candidates + decisions + counts
  POST /api/decision     -> {id, decision}
  POST /api/export       -> {ids: [...]} copies into output/selected/
"""

from __future__ import annotations

import json
import os
import shutil
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from common import load_config, log, now_iso, p, read_json, write_json

FOLDER_MAP = {
    "frontal": "frontal",
    "three_quarter_left": "three-quarter",
    "three_quarter_right": "three-quarter",
    "profile_left": "profile",
    "profile_right": "profile",
    "neutral": "expressions/neutral",
    "smile": "expressions/smile",
    "bust": "body/bust",
    "waist": "body/waist",
    "full": "body/full",
}


def build_payload(cfg: dict) -> dict:
    meta = read_json(p(cfg, "metadata"), {}) or {}
    decisions = read_json(p(cfg, "decisions"), {}) or {}
    out = p(cfg, "output")
    photos = []
    counts = {"candidates": 0, "approved": 0, "rejected": 0, "undecided": 0}

    for fid, item in meta.get("frames", {}).items():
        full = Path(item["file"])
        try:
            rel_full = os.path.relpath(full, out)
        except ValueError:
            rel_full = str(full)
        thumb = rel_full
        crop = item.get("crop")
        rel_crop = None
        if crop and Path(crop).exists():
            rel_crop = os.path.relpath(crop, out)
            thumb = rel_crop
        thumb_src = item.get("thumb")
        if thumb_src and Path(thumb_src).exists():
            thumb = os.path.relpath(thumb_src, out)
        decision = (decisions.get(fid) or {}).get("decision", "pending")
        if decision == "approved":
            counts["approved"] += 1
        elif decision == "rejected":
            counts["rejected"] += 1
        else:
            counts["undecided"] += 1
        counts["candidates"] += 1
        photos.append({
            "id": fid,
            "video_id": item.get("video_id"),
            "timecode": item.get("timecode", 0),
            "url": item.get("url"),
            "score": (item.get("metrics") or {}).get("score", 0),
            "categories": item.get("categories", []),
            "pose": item.get("pose"),
            "expression": item.get("expression"),
            "framing": item.get("framing"),
            "metrics": item.get("metrics", {}),
            "thumb": thumb,
            "full": rel_full,
            "crop": rel_crop,
        })
    return {"profile": meta.get("profile"), "photos": photos,
            "decisions": decisions, "counts": counts}


def export_selected(cfg: dict, ids: list[str]) -> int:
    meta = read_json(p(cfg, "metadata"), {}) or {}
    frames = meta.get("frames", {})
    sel_dir = p(cfg, "selected")
    sel_dir.mkdir(parents=True, exist_ok=True)

    # Clear previous export (only image files inside the category folders).
    for sub in ("frontal", "three-quarter", "profile", "expressions", "body", "crops"):
        d = sel_dir / sub
        if d.is_dir():
            for f in d.rglob("*.jpg"):
                f.unlink()

    exported = []
    for fid in ids:
        item = frames.get(fid)
        if not item:
            continue
        src = Path(item["file"])
        if not src.exists():
            continue
        folders = {FOLDER_MAP[c] for c in item.get("categories", []) if c in FOLDER_MAP}
        if not folders:
            folders = {"frontal"}
        for folder in folders:
            dst = sel_dir / folder / f"{fid}.jpg"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        crop = item.get("crop")
        if crop and Path(crop).exists():
            dst = sel_dir / "crops" / f"{fid}.jpg"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(crop, dst)
        exported.append({
            "id": fid,
            "source": item.get("url"),
            "video_id": item.get("video_id"),
            "timecode": item.get("timecode"),
            "categories": item.get("categories", []),
            "pose": item.get("pose"),
            "expression": item.get("expression"),
            "framing": item.get("framing"),
            "score": (item.get("metrics") or {}).get("score"),
            "original": str(src),
        })

    write_json(sel_dir / "selected.json", {
        "exported_at": now_iso(),
        "count": len(exported),
        "items": exported,
    })
    return len(exported)


def make_handler(cfg: dict):
    output = p(cfg, "output")

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(output), **kwargs)

        def log_message(self, fmt, *args):  # quieter console
            return

        def _json(self, obj, status=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.split("?")[0] == "/api/photos":
                return self._json(build_payload(cfg))
            if self.path == "/":
                self.path = "/gallery.html"
            return super().do_GET()

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return self._json({"ok": False, "error": "bad json"}, 400)

            if self.path == "/api/decision":
                fid = payload.get("id")
                decision = payload.get("decision", "pending")
                if not fid:
                    return self._json({"ok": False, "error": "missing id"}, 400)
                decisions = read_json(p(cfg, "decisions"), {}) or {}
                if decision == "pending":
                    decisions.pop(fid, None)
                else:
                    decisions[fid] = {"decision": decision, "updated_at": now_iso()}
                write_json(p(cfg, "decisions"), decisions)
                return self._json({"ok": True, "id": fid, "decision": decision})

            if self.path == "/api/export":
                ids = payload.get("ids") or []
                if not ids:
                    decisions = read_json(p(cfg, "decisions"), {}) or {}
                    ids = [k for k, v in decisions.items() if v.get("decision") == "approved"]
                n = export_selected(cfg, ids)
                log(cfg, f"Экспорт: {n} фото в output/selected/", "INFO", "export")
                return self._json({"ok": True, "exported": n})

            return self._json({"ok": False, "error": "not found"}, 404)

    return Handler


def serve(cfg: dict, port: int | None = None, open_browser: bool = True) -> None:
    host = cfg["gallery"].get("host", "127.0.0.1")
    port = port or int(cfg["gallery"].get("port", 8765))
    handler = make_handler(cfg)
    for attempt in range(10):
        try:
            httpd = ThreadingHTTPServer((host, port), handler)
            break
        except OSError:
            port += 1
    else:
        raise SystemExit("Не удалось найти свободный порт")

    url = f"http://{host}:{port}/"
    log(cfg, f"Галерея: {url}", "INFO", "serve")
    if open_browser:
        import subprocess
        subprocess.Popen(["open", url])
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log(cfg, "Сервер остановлен", "INFO", "serve")
    finally:
        httpd.server_close()


def main(cfg: dict, args) -> None:
    serve(cfg, port=getattr(args, "port", None),
          open_browser=not getattr(args, "no_open", False))
