import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import db, service
from .config import Config, load

BASE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=BASE / "templates")


def _db(cfg: Config) -> Path:
    return cfg.data_dir / "artpull.db"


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


def create_app(cfg: Config) -> FastAPI:
    db.init(_db(cfg))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = threading.Event()

        def loop():
            while not stop.wait(600):
                for author in db.list_authors(_db(cfg)):
                    if _due(author, cfg.fetch_interval_hours):
                        try:
                            service.fetch_author(cfg, dict(author))
                            if author["auto_push"]:
                                service.push_author(cfg, author["id"])
                        except Exception:
                            pass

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
        path = _db(cfg)
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "authors": db.list_authors(path),
                "works": db.list_works(path)[:20],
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
                "authors": db.list_authors(_db(cfg)),
                "cfg": cfg,
                "error": request.query_params.get("error", ""),
            },
        )

    @app.post("/authors")
    def add_author(
        name: str = Form(...),
        interval_hours: int = Form(24),
        auto_push: bool = Form(False),
        collection: str = Form(""),
    ):
        try:
            db.add_author(_db(cfg), name.strip(), interval_hours, auto_push, collection.strip())
        except Exception as exc:
            return _redirect("/authors", str(exc))
        return RedirectResponse("/authors", status_code=303)

    @app.post("/authors/{author_id}/update")
    def update_author(author_id: int, collection: str = Form("")):
        db.update_author_collection(_db(cfg), author_id, collection.strip())
        return RedirectResponse("/authors", status_code=303)

    @app.post("/authors/{author_id}/delete")
    def delete_author(author_id: int):
        db.delete_author(_db(cfg), author_id)
        return RedirectResponse("/authors", status_code=303)

    @app.post("/authors/{author_id}/fetch")
    def fetch_author(author_id: int):
        author = db.get_author(_db(cfg), author_id)
        if author is None:
            return _redirect("/authors", "no author")
        try:
            service.fetch_author(cfg, dict(author))
            if author["auto_push"]:
                service.push_author(cfg, author["id"])
        except Exception as exc:
            return _redirect("/authors", str(exc))
        return RedirectResponse(f"/works?author_id={author_id}", status_code=303)

    @app.get("/works")
    def works_page(request: Request, author_id: int | None = None):
        return templates.TemplateResponse(
            request,
            "works.html",
            {
                "works": db.list_works(_db(cfg), author_id),
                "authors": db.list_authors(_db(cfg)),
                "author_id": author_id,
                "cfg": cfg,
                "error": request.query_params.get("error", ""),
            },
        )

    @app.post("/works/{work_id}/push")
    def push_work(work_id: int):
        work = db.get_work(_db(cfg), work_id)
        if work is None:
            return _redirect("/works", "no work")
        try:
            service.push_work(cfg, dict(work))
        except Exception as exc:
            return _redirect(f"/works?author_id={work['author_id']}", str(exc))
        return RedirectResponse(f"/works?author_id={work['author_id']}", status_code=303)

    @app.get("/media/{name}")
    def media(request: Request, name: str):
        return FileResponse(cfg.data_dir / "thumbs" / name)

    return app


app = create_app(load())
