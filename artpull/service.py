import logging
import re
from datetime import datetime, timezone

import httpx

from .color import analyse
from .config import Config
from . import db
from .monbooru import Monbooru
from .sources import opened

log = logging.getLogger(__name__)


def _artist_tag(artist: str) -> str:
    """Spell the artist as a monbooru artist-category tag form."""
    name = "_".join(artist.split())
    # monbooru matches category prefixes in any case; don't prefix twice.
    if name[:7].lower() == "artist:":
        name = name[7:].lstrip("_")
    return f"artist:{name}" if name else ""


def _tags(artist: str, color_tags: list[str]) -> list[str]:
    tags = []
    artist_tag = _artist_tag(artist)
    if artist_tag:
        tags.append(artist_tag)
    tags.extend(color_tags)
    seen = set()
    return [t for t in tags if not (t in seen or seen.add(t))]


def fetch_author(cfg: Config, author: dict) -> tuple[int, int]:
    """Search every source for the author's works and store the new ones.

    Returns (added, already_known)."""
    path = cfg.db_path
    added = 0
    seen = 0
    with opened(cfg) as (http, sources):
        for key, source in sources.items():
            try:
                _, items = source.search_by(author["name"], limit=cfg.max_per_source)
            except Exception:
                log.warning("search on %s failed for %r", key, author["name"], exc_info=True)
                continue
            for item in items:
                if db.find_work(path, key, item.source_id) is not None:
                    seen += 1
                    continue
                work_id = db.upsert_work(
                    path,
                    author["id"],
                    key,
                    item.source_id,
                    item.title,
                    item.artist,
                    str(item.year or ""),
                    item.medium,
                    item.license,
                    item.image_url,
                    item.thumb_url,
                )
                added += 1
                if not item.thumb_url:
                    continue
                try:
                    resp = http.get(item.thumb_url)
                    resp.raise_for_status()
                except Exception:
                    log.warning("thumbnail download failed: %s", item.thumb_url, exc_info=True)
                    continue
                thumb_file = cfg.data_dir / "thumbs" / _safe(f"{key}_{item.source_id}.jpg")
                thumb_file.parent.mkdir(parents=True, exist_ok=True)
                thumb_file.write_bytes(resp.content)
                db.set_thumb(path, work_id, str(thumb_file))
                color_tags, _ = analyse(resp.content, item.medium, "")
                db.set_tags(path, work_id, _tags(item.artist, color_tags))
    db.mark_last_fetch(path, author["id"])
    return added, seen


def push_work(cfg: Config, work: dict) -> dict:
    url = work["image_url"] or work["thumb_url"]
    if not url:
        raise ValueError("no image")
    response = httpx.get(url, timeout=120.0, follow_redirects=True)
    response.raise_for_status()
    color_tags, _ = analyse(response.content, work["medium"], "")
    tags = _tags(work["artist"], color_tags)
    db.set_tags(cfg.db_path, work["id"], tags)
    filename = _safe(f"{work['source']}_{work['source_id']}.jpg")
    author = db.get_author(cfg.db_path, work["author_id"])
    collection = (author["collection"] if author else "") or cfg.monbooru_default_collection
    result = Monbooru(cfg.monbooru_url, cfg.monbooru_token).push(
        response.content, filename, tags, collection
    )
    at = datetime.now(timezone.utc).isoformat()
    db.set_pushed(cfg.db_path, work["id"], at)
    return {"id": result.get("id"), "tags": tags}


def push_author(cfg: Config, author_id: int) -> None:
    for work in db.unpushed_works(cfg.db_path, author_id):
        try:
            push_work(cfg, dict(work))
        except Exception:
            log.warning("push of work %s failed", work["id"], exc_info=True)


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)[:120]
