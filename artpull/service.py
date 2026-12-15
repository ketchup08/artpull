import json
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .color import analyse
from .config import Config
from . import db
from .monbooru import Monbooru
from .sources import build


def _tags(artist: str, color_tags: list[str]) -> list[str]:
    tags = []
    if artist.strip():
        tags.append(artist.strip().replace(" ", "_"))
    tags.extend(color_tags)
    seen = set()
    return [t for t in tags if not (t in seen or seen.add(t))]


def fetch_author(cfg: Config, author: dict) -> tuple[int, int]:
    path = cfg.data_dir / "artpull.db"
    sources = build(cfg)
    added = 0
    seen = 0
    for key, source in sources.items():
        try:
            _, items = source.search_by(author["name"], limit=cfg.max_per_source)
        except Exception:
            continue
        for item in items:
            if db.work_exists(path, key, item.id.split(":", 1)[-1]):
                seen += 1
                continue
            thumb_path = ""
            if item.thumb_url:
                try:
                    resp = httpx.get(item.thumb_url, timeout=30.0, follow_redirects=True)
                    resp.raise_for_status()
                    thumb_file = cfg.data_dir / "thumbs" / _safe(f"{key}_{item.source_id}.jpg")
                    thumb_file.parent.mkdir(parents=True, exist_ok=True)
                    thumb_file.write_bytes(resp.content)
                    thumb_path = str(thumb_file)
                except Exception:
                    pass
            work_id = db.upsert_work(
                path,
                author["id"],
                key,
                item.id.split(":", 1)[-1],
                item.title,
                item.artist,
                str(item.year or ""),
                item.medium,
                item.license,
                item.image_url,
                item.thumb_url,
            )
            if thumb_path:
                db.set_thumb(path, work_id, thumb_path)
                try:
                    tags, _ = analyse(Path(thumb_path).read_bytes(), item.medium, "")
                    db.set_tags(path, work_id, _tags(item.artist, tags))
                except Exception:
                    pass
            added += 1
    db.mark_last_fetch(path, author["id"])
    return added, seen


def push_work(cfg: Config, work: dict) -> str:
    url = work["image_url"] or work["thumb_url"]
    if not url:
        raise ValueError("no image")
    response = httpx.get(url, timeout=120.0, follow_redirects=True)
    response.raise_for_status()
    color_tags, _ = analyse(response.content, work["medium"], "")
    tags = _tags(work["artist"], color_tags)
    db.set_tags(cfg.data_dir / "artpull.db", work["id"], tags)
    filename = _safe(f"{work['source']}_{work['source_id']}.jpg")
    author = db.get_author(cfg.data_dir / "artpull.db", work["author_id"])
    collection = (author["collection"] if author else "") or cfg.monbooru_default_collection
    result = Monbooru(cfg.monbooru_url, cfg.monbooru_token).push(
        response.content, filename, tags, collection
    )
    at = datetime.now(timezone.utc).isoformat()
    db.set_pushed(cfg.data_dir / "artpull.db", work["id"], at)
    return json.dumps({"id": result.get("id"), "tags": tags})


def push_author(cfg: Config, author_id: int) -> None:
    path = cfg.data_dir / "artpull.db"
    for work in db.list_works(path, author_id):
        if work["pushed_at"]:
            continue
        try:
            push_work(cfg, dict(work))
        except Exception:
            pass


def _safe(name: str) -> str:
    import re

    return re.sub(r"[^A-Za-z0-9._-]", "_", name)[:120]
