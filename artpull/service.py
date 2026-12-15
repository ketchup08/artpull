import logging
import random
import re
from datetime import datetime, timezone

import httpx
from frame_server.library.draw_plan import painted
from frame_server.library.museums import Discovery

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
                content = _download_thumb(http, item.thumb_url)
                if content is not None:
                    _keep_thumb(cfg, key, item, work_id, content)
    db.mark_last_fetch(path, author["id"])
    return added, seen


#: Most items a random draw looks at in one source before trying the next, so
#: a source that only yields known works (or works without thumbnails) can't
#: page on forever.
RANDOM_DRAWS_PER_SOURCE = 30


def random_author(cfg: Config):
    """The internal author the random intake files its works under, in step
    with the configuration."""
    return db.ensure_random_author(
        cfg.db_path,
        cfg.random_collection or cfg.monbooru_default_collection,
        cfg.random_auto_push,
        cfg.random_interval_hours,
    )


def fetch_random(cfg: Config) -> tuple[int, int]:
    """Draw random paintings from the museums, no author needed, and store up
    to ``cfg.random_count`` new ones under the random author.

    Sources are tried in random order; one that fails, yields nothing or only
    known works is skipped. Returns (added, already_known)."""
    path = cfg.db_path
    author = random_author(cfg)
    rng = random.SystemRandom()
    spec = Discovery(kind="painting")
    added = 0
    seen = 0
    with opened(cfg) as (http, sources):
        keys = list(sources)
        rng.shuffle(keys)
        for key in keys:
            if added >= cfg.random_count:
                break
            looked = 0
            try:
                for item in sources[key].random_draw(spec, rng):
                    looked += 1
                    if looked > RANDOM_DRAWS_PER_SOURCE:
                        break
                    try:
                        if db.find_work(path, key, item.source_id) is not None:
                            seen += 1
                            continue
                        if not item.thumb_url:
                            continue
                        # Museums' "painting" filters are coarse (Openverse's
                        # gave ewers and textiles): keep what frame's own
                        # draws count as a painting.
                        if not painted(item):
                            continue
                        content = _download_thumb(http, item.thumb_url)
                        if content is None:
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
                        _keep_thumb(cfg, key, item, work_id, content)
                    except Exception:
                        log.warning("random item from %s failed", key, exc_info=True)
                        continue
                    added += 1
                    log.info("random intake: %s %s %r", key, item.source_id, item.title)
                    if added >= cfg.random_count:
                        break
            except Exception:
                log.warning("random draw on %s failed", key, exc_info=True)
                continue
    if added < cfg.random_count:
        log.info("random intake found %d of %d new works", added, cfg.random_count)
    if cfg.random_auto_push:
        push_author(cfg, author["id"])
    db.mark_last_fetch(path, author["id"])
    return added, seen


def _download_thumb(http, url: str) -> bytes | None:
    try:
        resp = http.get(url)
        resp.raise_for_status()
    except Exception:
        log.warning("thumbnail download failed: %s", url, exc_info=True)
        return None
    return resp.content


def _keep_thumb(cfg: Config, key: str, item, work_id: int, content: bytes) -> None:
    thumb_file = cfg.data_dir / "thumbs" / _safe(f"{key}_{item.source_id}.jpg")
    thumb_file.parent.mkdir(parents=True, exist_ok=True)
    thumb_file.write_bytes(content)
    db.set_thumb(cfg.db_path, work_id, str(thumb_file))
    color_tags, _ = analyse(content, item.medium, "")
    db.set_tags(cfg.db_path, work_id, _tags(item.artist, color_tags))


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
