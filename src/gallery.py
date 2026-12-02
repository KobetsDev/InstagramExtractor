"""Gallery builder — copies the static UI next to the data."""

from __future__ import annotations

import shutil

from common import ROOT, log, p


def build_gallery(cfg: dict) -> str:
    template = ROOT / "src" / "gallery.html"
    dst = p(cfg, "gallery")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template, dst)
    log(cfg, f"gallery.html обновлён: {dst}", "INFO", "gallery")
    return str(dst)


def main(cfg: dict, args) -> None:
    build_gallery(cfg)
