import logging
import sqlite3
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import db, service
from .config import Config, load

BASE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=BASE / "templates")
# Tags are stored as a JSON list; show them as "a, b" (empty string when none).
templates.env.filters["tags"] = lambda value: ", ".join(db.parse_tags(value))
log = logging.getLogger(__name__)

#: How often the background scheduler looks for authors that are due.
CHECK_SECONDS = 600


def _redirect(where: str, error: str = "") -> RedirectResponse:
    if error:
        parts = urlsplit(where)
        query = parse_qsl(parts.query)
        query.append(("error", error))
        where = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))
    return RedirectResponse(where, status_code=303)


def _due(author, hours: int) -> bool:
    if not author["last_fetch_at"]:
        return True
    last = datetime.fromisoformat(author["last_fetch_at"])
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - last).total_seconds() >= hours * 3600


def _hours(value: str) -> int:
    """A form's interval in hours: a whole number of at least 1."""
    try:
        hours = int(value.strip())
    except ValueError:
        raise ValueError(f"interval must be a whole number of hours, got {value!r}") from None
    if hours < 1:
        raise ValueError("interval must be at least 1 hour")
    return hours


def run_due(cfg: Config) -> list[int]:
    """Fetch (and auto push) every author whose own interval has passed.

    Returns the ids of the authors that were fetched."""
    fetched = []
    if cfg.random_enabled:
        try:
            random_author = service.random_author(cfg)
            if _due(random_author, cfg.random_interval_hours):
                service.fetch_random(cfg)
                fetched.append(random_author["id"])
        except Exception:
            log.warning("scheduled random intake failed", exc_info=True)
    for author in db.list_authors(cfg.db_path):
        # The random intake has its own schedule above; it is never searched by name.
        if author["name"] == db.RANDOM_AUTHOR:
            continue
        # interval_hours is NOT NULL; the fallback only covers rows stored as 0.
        if not _due(author, author["interval_hours"] or cfg.fetch_interval_hours):
            continue
        try:
            service.fetch_author(cfg, dict(author))
            if author["auto_push"]:
                service.push_author(cfg, author["id"])
        except Exception:
            log.warning("scheduled fetch failed for %r", author["name"], exc_info=True)
            continue
        fetched.append(author["id"])
    return fetched


def create_app(cfg: Config) -> FastAPI:
    db.init(cfg.db_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = threading.Event()

        def loop():
            while not stop.wait(CHECK_SECONDS):
                try:
                    run_due(cfg)
                except Exception:
                    log.exception("scheduler pass failed")

        threading.Thread(target=loop, daemon=True).start()
        try:
            yield
        finally:
            stop.set()

    app = FastAPI(title="artpull", lifespan=lifespan)
    app.state.cfg = cfg
    app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

    @app.get("/")
    def index(request: Request):
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "authors": db.list_authors(cfg.db_path),
                "works": db.list_works(cfg.db_path)[:20],
                "cfg": cfg,
                "error": request.query_params.get("error", ""),
            },
        )

    @app.get("/authors")
    def authors_page(request: Request):
        return templates.TemplateResponse(
            request,
            "authors.html",
            {
                "authors": db.list_authors(cfg.db_path),
                "cfg": cfg,
                "error": request.query_params.get("error", ""),
            },
        )

    @app.post("/authors")
    def add_author(
        name: str = Form(...),
        interval_hours: str = Form(""),
        auto_push: bool = Form(False),
        collection: str = Form(""),
    ):
        name = name.strip()
        if not name:
            return _redirect("/authors", "author name is required")
        try:
            hours = _hours(interval_hours) if interval_hours.strip() else cfg.fetch_interval_hours
            db.add_author(cfg.db_path, name, hours, auto_push, collection.strip())
        except (ValueError, sqlite3.IntegrityError) as exc:
            return _redirect("/authors", str(exc))
        return RedirectResponse("/authors", status_code=303)

    @app.post("/authors/{author_id}/update")
    def update_author(
        author_id: int,
        collection: str | None = Form(None),
        auto_push: bool | None = Form(None),
        interval_hours: str | None = Form(None),
    ):
        # Fields left out of the form (or an empty interval) keep their stored values.
        author = db.get_author(cfg.db_path, author_id)
        if author is None:
            return _redirect("/authors", "no author")
        hours = author["interval_hours"]
        if interval_hours is not None and interval_hours.strip():
            try:
                hours = _hours(interval_hours)
            except ValueError as exc:
                return _redirect("/authors", str(exc))
        db.update_author(
            cfg.db_path,
            author_id,
            author["collection"] if collection is None else collection.strip(),
            bool(author["auto_push"]) if auto_push is None else auto_push,
            hours,
        )
        return RedirectResponse("/authors", status_code=303)

    @app.post("/authors/{author_id}/delete")
    def delete_author(author_id: int):
        db.delete_author(cfg.db_path, author_id)
        return RedirectResponse("/authors", status_code=303)

    @app.post("/authors/{author_id}/fetch")
    def fetch_author(author_id: int):
        author = db.get_author(cfg.db_path, author_id)
        if author is None:
            return _redirect("/authors", "no author")
        try:
            if author["name"] == db.RANDOM_AUTHOR:
                # Draws at random (and pushes per RANDOM_AUTO_PUSH) instead of
                # searching the museums for the literal name.
                service.fetch_random(cfg)
            else:
                service.fetch_author(cfg, dict(author))
                if author["auto_push"]:
                    service.push_author(cfg, author["id"])
        except Exception as exc:
            return _redirect("/authors", str(exc))
        return RedirectResponse(f"/works?author_id={author_id}", status_code=303)

    @app.get("/works")
    def works_page(request: Request, author_id: str = ""):
        # The filter's "all authors" option submits an empty author_id.
        selected = int(author_id) if author_id.strip().isdigit() else None
        return templates.TemplateResponse(
            request,
            "works.html",
            {
                "works": db.list_works(cfg.db_path, selected),
                "authors": db.list_authors(cfg.db_path),
                "author_id": selected,
                "cfg": cfg,
                "error": request.query_params.get("error", ""),
            },
        )

    @app.post("/works/{work_id}/push")
    def push_work(work_id: int):
        work = db.get_work(cfg.db_path, work_id)
        if work is None:
            return _redirect("/works", "no work")
        try:
            service.push_work(cfg, dict(work))
        except Exception as exc:
            return _redirect(f"/works?author_id={work['author_id']}", str(exc))
        return RedirectResponse(f"/works?author_id={work['author_id']}", status_code=303)

    @app.get("/media/{name}")
    def media(name: str):
        thumbs = (cfg.data_dir / "thumbs").resolve()
        file = (thumbs / name).resolve()
        if file.parent != thumbs or not file.is_file():
            raise HTTPException(status_code=404)
        return FileResponse(file)

    return app


app = create_app(load())
