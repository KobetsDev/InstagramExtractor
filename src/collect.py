"""Stage 1 — collect Reels links from the Instagram profile via Playwriter."""

from __future__ import annotations

import json

from common import ROOT, load_config, log, p, pw_json, write_json, read_json


def collect(cfg: dict, limit: int = 0) -> dict:
    sources_path = p(cfg, "sources")
    module = ROOT / "src" / "collect_reels.js"
    opts = dict(cfg.get("collection", {}))
    if limit:
        opts["limit"] = limit

    js = f"""
const m = await import({json.dumps(str(module))});
const r = await m.collect({{
  page: state.page,
  profileUrl: {json.dumps(cfg['profile_url'])},
  outPath: {json.dumps(str(sources_path))},
  opts: {json.dumps(opts)}
}});
console.log("__RESULT__" + JSON.stringify(r));
"""
    log(cfg, f"Сбор Reels: {cfg['profile_url']}", "INFO", "collect")
    result = pw_json(cfg, js, timeout_ms=900_000)
    data = read_json(sources_path, {}) or {}
    log(cfg, f"Всего ссылок в sources.json: {len(data.get('reels', []))} "
             f"(добавлено за запуск: {result.get('added', 0)})", "INFO", "collect")
    return result


def list_sources(cfg: dict) -> list[dict]:
    data = read_json(p(cfg, "sources"), {}) or {}
    return data.get("reels", [])


def main(cfg: dict, args) -> None:
    collect(cfg, limit=getattr(args, "limit", 0) or 0)
