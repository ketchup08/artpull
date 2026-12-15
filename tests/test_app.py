from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from artpull import color, db
from artpull.config import Config
from artpull.monbooru import Monbooru
from artpull.web import create_app


def cfg(tmp_path: Path, monbooru_url: str) -> Config:
    return Config(
        monbooru_url=monbooru_url,
        monbooru_token="test",
        europeana_key="",
        data_dir=tmp_path,
        fetch_interval_hours=24,
        max_per_source=5,
    )


class StubMonbooru:
    def __init__(self):
        self.pushed = []

    def handler(self, want_push):
        def do_post(self,):
            length = int(self.headers.get("content-length", 0))
            body = self.rfile.read(length)
            self.pushed.append(body)
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"id": 1}')

        return do_post


def test_color_analysis_uses_frame(tmp_path):
    image = Image.new("RGB", (128, 128), (200, 30, 30))
    buf = BytesIO()
    image.save(buf, format="JPEG")
    tags, shares = color.analyse(buf.getvalue())
    assert isinstance(tags, list)


def test_push_to_monbooru(tmp_path):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading

    pushed = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("content-length", 0))
            body = self.rfile.read(length)
            pushed.append(body)
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"id": 7}')

        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monbooru = Monbooru(f"http://127.0.0.1:{server.server_port}", "test")
        image = Image.new("RGB", (32, 32), (30, 30, 200))
        buf = BytesIO()
        image.save(buf, format="JPEG")
        result = monbooru.push(
            buf.getvalue(), "x.jpg", ["artist_x", "red"], "Modern Art"
        )
        assert result["id"] == 7
        assert pushed
        assert b'name="collection"' in pushed[0]
        assert b"Modern Art" in pushed[0]
    finally:
        server.shutdown()


def test_author_flow(tmp_path):
    stub_port = _start_stub()
    client = TestClient(create_app(cfg(tmp_path, f"http://127.0.0.1:{stub_port}")))
    response = client.post("/authors", data={"name": "Test Artist", "interval_hours": "24"})
    assert response.status_code == 200
    authors = db.list_authors(tmp_path / "artpull.db")
    assert authors[0]["name"] == "Test Artist"
    response = client.get("/authors")
    assert "Test Artist" in response.text


def test_push_uses_default_collection(tmp_path):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading

    from artpull import service

    bodies = []
    image = Image.new("RGB", (64, 64), (30, 30, 200))
    buf = BytesIO()
    image.save(buf, format="JPEG")
    jpeg = buf.getvalue()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("content-type", "image/jpeg")
            self.send_header("content-length", str(len(jpeg)))
            self.end_headers()
            self.wfile.write(jpeg)

        def do_POST(self):
            length = int(self.headers.get("content-length", 0))
            bodies.append(self.rfile.read(length))
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"id": 2}')

        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        path = tmp_path / "artpull.db"
        db.init(path)
        author_id = db.add_author(path, "Default Artist", 24, False, "")
        image_url = f"http://127.0.0.1:{server.server_port}/image.jpg"
        work_id = db.upsert_work(
            path, author_id, "test", "1", "Work", "Artist", "", "", "",
            image_url, "",
        )
        test_cfg = Config(
            monbooru_url=f"http://127.0.0.1:{server.server_port}",
            monbooru_token="test",
            europeana_key="",
            data_dir=tmp_path,
            fetch_interval_hours=24,
            max_per_source=5,
            monbooru_default_collection="Default Art",
        )
        service.push_work(
            test_cfg,
            {
                "id": work_id,
                "author_id": author_id,
                "source": "test",
                "source_id": "1",
                "artist": "Artist",
                "medium": "",
                "image_url": image_url,
                "thumb_url": "",
            },
        )
        assert b"Default Art" in bodies[0]
        row = db.get_work(path, work_id)
        assert row is not None and row["tags"]
    finally:
        server.shutdown()


def test_redirect_keeps_query():
    from artpull.web import _redirect

    response = _redirect("/works?author_id=1", "boom")
    assert response.headers["location"] == "/works?author_id=1&error=boom"


def test_push_author_only_unpushed(tmp_path, monkeypatch):
    from artpull import service

    path = tmp_path / "artpull.db"
    db.init(path)
    author_id = db.add_author(path, "Auto Artist", 24, False, "")
    first = db.upsert_work(path, author_id, "test", "1", "One", "A", "", "", "", "", "")
    second = db.upsert_work(path, author_id, "test", "2", "Two", "A", "", "", "", "", "")
    db.set_pushed(path, first, "2026-01-01T00:00:00+00:00")
    calls = []

    def fake_push(cfg, work):
        calls.append(work["id"])
        db.set_pushed(cfg.data_dir / "artpull.db", work["id"], "2026-01-01T00:00:00+00:00")

    monkeypatch.setattr(service, "push_work", fake_push)
    service.push_author(cfg(tmp_path, "http://127.0.0.1:1"), author_id)
    assert calls == [second]


def test_author_collection(tmp_path):
    client = TestClient(create_app(cfg(tmp_path, "http://127.0.0.1:1")))
    response = client.post(
        "/authors",
        data={"name": "Coll Artist", "interval_hours": "24", "collection": "Modern Art"},
    )
    assert response.status_code == 200
    author = db.list_authors(tmp_path / "artpull.db")[0]
    assert author["collection"] == "Modern Art"
    response = client.post(
        f"/authors/{author['id']}/update", data={"collection": "Impressionism"}
    )
    assert response.status_code == 200
    updated = db.get_author(tmp_path / "artpull.db", author["id"])
    assert updated is not None
    assert updated["collection"] == "Impressionism"


def test_init_migrates_collection_column(tmp_path):
    path = tmp_path / "old.db"
    with db.connect(path) as conn:
        conn.execute(
            "CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, "
            "interval_hours INTEGER NOT NULL DEFAULT 24, auto_push INTEGER NOT NULL DEFAULT 0, "
            "last_fetch_at TEXT, created_at TEXT NOT NULL)"
        )
    db.init(path)
    columns = {row["name"] for row in db.connect(path).execute("PRAGMA table_info(authors)")}
    assert "collection" in columns


def _start_stub():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("content-length", 0))
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"id": 1}')

        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_port
