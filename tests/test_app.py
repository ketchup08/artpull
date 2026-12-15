import sqlite3
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from artpull import color, db
from artpull.config import Config
from artpull.monbooru import Monbooru
from artpull.web import create_app


def cfg(tmp_path: Path, monbooru_url: str, **extra) -> Config:
    # The random intake is off unless a test turns it on, so run_due stays
    # about the authors it was given.
    extra.setdefault("random_enabled", False)
    return Config(
        monbooru_url=monbooru_url,
        monbooru_token="test",
        europeana_key="",
        data_dir=tmp_path,
        fetch_interval_hours=24,
        max_per_source=5,
        **extra,
    )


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
        assert b'"artist:Artist"' in bodies[0]
        row = db.get_work(path, work_id)
        assert row is not None and row["tags"]
        assert db.parse_tags(row["tags"])[0] == "artist:Artist"
    finally:
        server.shutdown()


def test_tags_prefix_artist_and_keep_colour_tags():
    from artpull.service import _tags

    colours = ["red", "dominant_blue", "warm"]
    assert _tags("Claude Monet", colours) == [
        "artist:Claude_Monet", "red", "dominant_blue", "warm",
    ]
    # Colour tags pass through untouched: no category is invented for them.
    assert _tags("", colours) == colours
    assert _tags("   ", colours) == colours
    # An artist already spelled as a form is not prefixed twice.
    assert _tags("artist:Claude_Monet", [])[0] == "artist:Claude_Monet"
    assert _tags("Artist:Claude Monet", [])[0] == "artist:Claude_Monet"
    assert _tags("  Vincent  van Gogh ", ["red", "red"]) == [
        "artist:Vincent_van_Gogh", "red",
    ]


def test_redirect_keeps_query():
    from artpull.web import _redirect

    response = _redirect("/works?author_id=1", "boom")
    assert response.headers["location"] == "/works?author_id=1&error=boom"


def test_due_uses_author_interval():
    from datetime import datetime, timedelta, timezone

    from artpull.web import _due

    last = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    author = {"last_fetch_at": last}
    assert _due(author, 24) is False
    assert _due(author, 1) is True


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
    with db.connect(path) as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(authors)")}
    assert "collection" in columns


def test_author_update_settings(tmp_path):
    client = TestClient(create_app(cfg(tmp_path, "http://127.0.0.1:1")))
    client.post("/authors", data={"name": "Set Artist", "interval_hours": "24"})
    path = tmp_path / "artpull.db"
    author = db.list_authors(path)[0]
    response = client.post(
        f"/authors/{author['id']}/update",
        data={"collection": " Baroque ", "auto_push": "true", "interval_hours": "6"},
    )
    assert response.status_code == 200
    updated = db.get_author(path, author["id"])
    assert updated["collection"] == "Baroque"
    assert updated["auto_push"] == 1
    assert updated["interval_hours"] == 6

    # A partial update keeps the fields it leaves out.
    client.post(f"/authors/{author['id']}/update", data={"collection": "Rococo"})
    updated = db.get_author(path, author["id"])
    assert updated["collection"] == "Rococo"
    assert updated["auto_push"] == 1
    assert updated["interval_hours"] == 6

    client.post(f"/authors/{author['id']}/update", data={"auto_push": "false"})
    updated = db.get_author(path, author["id"])
    assert updated["auto_push"] == 0
    assert updated["collection"] == "Rococo"


def test_update_missing_author(tmp_path):
    client = TestClient(create_app(cfg(tmp_path, "http://127.0.0.1:1")))
    response = client.post("/authors/999/update", data={"collection": "X"}, follow_redirects=False)
    assert response.status_code == 303
    assert "error=no+author" in response.headers["location"]


def test_fetch_author_uses_opened_sources(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from artpull import service

    image = Image.new("RGB", (32, 32), (200, 30, 30))
    buf = BytesIO()
    image.save(buf, format="JPEG")
    jpeg = buf.getvalue()

    def item(source_id, thumb_url=""):
        return SimpleNamespace(
            id=f"fake:{source_id}",
            source_id=source_id,
            title=f"Work {source_id}",
            artist="Fake Artist",
            year=1900,
            medium="oil",
            license="CC0",
            image_url=f"http://img/{source_id}",
            thumb_url=thumb_url,
        )

    class FakeSource:
        def __init__(self, items):
            self.items = items

        def search_by(self, artist, limit=20):
            assert artist == "Fake Artist"
            return len(self.items), self.items[:limit]

    class Broken:
        def search_by(self, artist, limit=20):
            raise RuntimeError("down")

    class FakeHttp:
        def get(self, url):
            return SimpleNamespace(content=jpeg, raise_for_status=lambda: None)

    @contextmanager
    def fake_opened(c):
        yield FakeHttp(), {
            "fake": FakeSource([item("1", "http://thumb/1"), item("2")]),
            "broken": Broken(),
        }

    monkeypatch.setattr(service, "opened", fake_opened)
    test_cfg = cfg(tmp_path, "http://127.0.0.1:1")
    path = test_cfg.db_path
    db.init(path)
    author_id = db.add_author(path, "Fake Artist", 24, False, "")
    author = dict(db.get_author(path, author_id))

    assert service.fetch_author(test_cfg, author) == (2, 0)
    works = {w["source_id"]: w for w in db.list_works(path, author_id)}
    assert set(works) == {"1", "2"}
    assert works["1"]["year"] == "1900"
    assert works["1"]["thumb_path"] and Path(works["1"]["thumb_path"]).exists()
    stored = db.parse_tags(works["1"]["tags"])
    assert stored[0] == "artist:Fake_Artist"
    assert "Fake_Artist" not in stored
    assert works["2"]["thumb_path"] is None
    assert db.get_author(path, author_id)["last_fetch_at"]

    # A second fetch finds the same works already stored.
    assert service.fetch_author(test_cfg, author) == (0, 2)


def test_sources_opened_builds_all_sources():
    from artpull import sources

    with sources.opened(cfg(Path("."), "http://127.0.0.1:1")) as (http, built):
        assert set(built) == set(sources.SOURCES)
        assert all(hasattr(s, "search_by") for s in built.values())


def test_run_due_uses_each_authors_interval(tmp_path, monkeypatch):
    from artpull import service, web

    test_cfg = cfg(tmp_path, "http://127.0.0.1:1")
    path = test_cfg.db_path
    db.init(path)
    hourly = db.add_author(path, "Hourly", 1, False, "")
    daily = db.add_author(path, "Daily", 24, False, "")
    fresh = db.add_author(path, "Never Fetched", 24, True, "")
    with db.connect(path) as conn:
        conn.execute(
            "UPDATE authors SET last_fetch_at=datetime('now', '-2 hours') WHERE id IN (?, ?)",
            (hourly, daily),
        )
    fetched, pushed = [], []
    monkeypatch.setattr(service, "fetch_author", lambda c, a: fetched.append(a["id"]))
    monkeypatch.setattr(service, "push_author", lambda c, i: pushed.append(i))

    assert sorted(web.run_due(test_cfg)) == sorted([hourly, fresh])
    assert sorted(fetched) == sorted([hourly, fresh])
    assert pushed == [fresh]

    # Changing the interval through the update route changes the schedule.
    client = TestClient(create_app(test_cfg))
    client.post(f"/authors/{daily}/update", data={"interval_hours": "1"})
    fetched.clear()
    assert daily in web.run_due(test_cfg)


def test_run_due_keeps_going_after_a_failure(tmp_path, monkeypatch):
    from artpull import service, web

    test_cfg = cfg(tmp_path, "http://127.0.0.1:1")
    db.init(test_cfg.db_path)
    bad = db.add_author(test_cfg.db_path, "Bad", 24, False, "")
    good = db.add_author(test_cfg.db_path, "Good", 24, False, "")

    def fetch(c, author):
        if author["id"] == bad:
            raise RuntimeError("down")

    monkeypatch.setattr(service, "fetch_author", fetch)
    assert web.run_due(test_cfg) == [good]


def test_init_keeps_existing_works(tmp_path):
    path = tmp_path / "artpull.db"
    db.init(path)
    author_id = db.add_author(path, "Kept", 24, False, "")
    db.upsert_work(path, author_id, "test", "1", "One", "A", "", "", "", "", "")
    # A work whose author row is missing (e.g. written before foreign keys
    # were enforced; a plain connection has them off) must survive a restart.
    raw = sqlite3.connect(path)
    raw.execute(
        "INSERT INTO works(author_id, source, source_id, created_at) "
        "VALUES(999, 'test', 'orphan', datetime('now'))"
    )
    raw.commit()
    raw.close()

    db.init(path)
    db.init(path)
    assert {w["source_id"] for w in db.list_works(path)} == {"1", "orphan"}
    assert db.list_authors(path)[0]["name"] == "Kept"


def test_connect_commits_and_rolls_back(tmp_path):
    path = tmp_path / "artpull.db"
    db.init(path)
    with pytest.raises(RuntimeError):
        with db.connect(path) as conn:
            conn.execute(
                "INSERT INTO authors(name, created_at) VALUES('Gone', datetime('now'))"
            )
            raise RuntimeError("boom")
    assert db.list_authors(path) == []
    db.add_author(path, "Stays", 24, False, "")
    assert [a["name"] for a in db.list_authors(path)] == ["Stays"]


def test_add_author_validation_and_default_interval(tmp_path):
    test_cfg = Config(
        monbooru_url="http://127.0.0.1:1",
        monbooru_token="",
        europeana_key="",
        data_dir=tmp_path,
        fetch_interval_hours=6,
        max_per_source=5,
    )
    client = TestClient(create_app(test_cfg))
    path = test_cfg.db_path

    assert 'value="6"' in client.get("/authors").text
    client.post("/authors", data={"name": " Default Hours ", "interval_hours": ""})
    author = db.list_authors(path)[0]
    assert author["name"] == "Default Hours"
    assert author["interval_hours"] == 6
    assert author["auto_push"] == 0

    client.post("/authors", data={"name": "Pusher", "auto_push": "true", "interval_hours": "3"})
    pusher = [a for a in db.list_authors(path) if a["name"] == "Pusher"][0]
    assert pusher["auto_push"] == 1 and pusher["interval_hours"] == 3

    for data, message in [
        ({"name": "   "}, "name+is+required"),
        ({"name": "Default Hours"}, "already+exists"),
        ({"name": "Zero", "interval_hours": "0"}, "at+least+1"),
        ({"name": "Words", "interval_hours": "often"}, "whole+number"),
    ]:
        response = client.post("/authors", data=data, follow_redirects=False)
        assert response.status_code == 303
        assert message in response.headers["location"], data
    assert len(db.list_authors(path)) == 2


def test_author_update_interval_partial_and_invalid(tmp_path):
    client = TestClient(create_app(cfg(tmp_path, "http://127.0.0.1:1")))
    path = tmp_path / "artpull.db"
    client.post(
        "/authors",
        data={"name": "Part", "interval_hours": "12", "collection": "C", "auto_push": "true"},
    )
    author_id = db.list_authors(path)[0]["id"]

    # Interval only: the other fields keep their values.
    client.post(f"/authors/{author_id}/update", data={"interval_hours": "3"})
    row = db.get_author(path, author_id)
    assert (row["interval_hours"], row["collection"], row["auto_push"]) == (3, "C", 1)

    # An empty interval keeps the stored one.
    client.post(f"/authors/{author_id}/update", data={"interval_hours": "", "collection": "D"})
    row = db.get_author(path, author_id)
    assert (row["interval_hours"], row["collection"]) == (3, "D")

    # An invalid interval is refused and nothing changes.
    for bad in ("0", "-4", "soon"):
        response = client.post(
            f"/authors/{author_id}/update",
            data={"interval_hours": bad, "collection": "E"},
            follow_redirects=False,
        )
        assert "error=" in response.headers["location"]
    row = db.get_author(path, author_id)
    assert (row["interval_hours"], row["collection"]) == (3, "D")

    # Clearing the collection is allowed (falls back to the default collection).
    client.post(f"/authors/{author_id}/update", data={"collection": "  "})
    assert db.get_author(path, author_id)["collection"] == ""


def test_works_filter_and_media(tmp_path):
    client = TestClient(create_app(cfg(tmp_path, "http://127.0.0.1:1")))
    assert client.get("/works?author_id=").status_code == 200
    assert client.get("/works?author_id=1").status_code == 200
    assert client.get("/media/missing.jpg").status_code == 404
    thumbs = tmp_path / "thumbs"
    thumbs.mkdir()
    (thumbs / "a.jpg").write_bytes(b"x")
    assert client.get("/media/a.jpg").content == b"x"


def test_works_page_shows_readable_tags(tmp_path):
    client = TestClient(create_app(cfg(tmp_path, "http://127.0.0.1:1")))
    path = tmp_path / "artpull.db"
    author_id = db.add_author(path, "Monet", 24, False)
    tagged = db.upsert_work(path, author_id, "met", "1", "Tagged", "Monet", "", "", "", "", "")
    empty = db.upsert_work(path, author_id, "met", "2", "Empty", "Monet", "", "", "", "", "")
    db.upsert_work(path, author_id, "met", "3", "Untagged", "Monet", "", "", "", "", "")
    db.set_tags(path, tagged, ["Monet", "blue"])
    db.set_tags(path, empty, [])

    html = client.get(f"/works?author_id={author_id}").text
    assert "<td>Monet, blue</td>" in html
    assert "[&#34;" not in html and '["' not in html and "<td>[]</td>" not in html
    assert html.count("<td>-</td>") == 2


def test_config_validation(monkeypatch):
    from artpull import config

    for name in ("MONBOORU_URL", "FETCH_INTERVAL_HOURS", "MAX_PER_SOURCE"):
        monkeypatch.delenv(name, raising=False)
    loaded = config.load()
    assert loaded.fetch_interval_hours == 24 and loaded.max_per_source == 10
    assert loaded.monbooru_url == "http://localhost:8455"

    monkeypatch.setenv("MONBOORU_URL", "booru:8455/")
    monkeypatch.setenv("FETCH_INTERVAL_HOURS", " 6 ")
    loaded = config.load()
    assert loaded.monbooru_url == "http://booru:8455"
    assert loaded.fetch_interval_hours == 6

    monkeypatch.setenv("FETCH_INTERVAL_HOURS", "0")
    with pytest.raises(ValueError, match="FETCH_INTERVAL_HOURS must be at least 1"):
        config.load()
    monkeypatch.setenv("FETCH_INTERVAL_HOURS", "daily")
    with pytest.raises(ValueError, match="whole number"):
        config.load()


def test_monbooru_errors_are_useful():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import socket
    import threading

    from artpull.monbooru import MonbooruError

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]
    with pytest.raises(MonbooruError, match="unreachable.*MONBOORU_URL"):
        Monbooru(f"http://127.0.0.1:{closed_port}", "t").push(b"x", "x.jpg", [])

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length", 0)))
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b"bad token")

        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(MonbooruError) as info:
            Monbooru(f"http://127.0.0.1:{server.server_port}", "t").push(b"x", "x.jpg", [])
        message = str(info.value)
        assert "HTTP 401" in message and "MONBOORU_TOKEN" in message and "bad token" in message
    finally:
        server.shutdown()


def _jpeg(rgb=(200, 30, 30)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (32, 32), rgb).save(buf, format="JPEG")
    return buf.getvalue()


def _image_and_upload_stub():
    """A server that answers any GET with a JPEG and records POSTed bodies."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading

    jpeg = _jpeg((30, 30, 200))
    bodies = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("content-type", "image/jpeg")
            self.send_header("content-length", str(len(jpeg)))
            self.end_headers()
            self.wfile.write(jpeg)

        def do_POST(self):
            bodies.append(self.rfile.read(int(self.headers.get("content-length", 0))))
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"id": 3}')

        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, bodies


def _fake_random_sources(monkeypatch, base_url: str):
    """Patch service.opened with a source drawing 2 new paintings and 1 the
    db already has, a broken source and an empty one."""
    from contextlib import contextmanager
    from types import SimpleNamespace

    from artpull import service

    from frame_server.library.models import Item

    jpeg = _jpeg()
    drawn = []

    def item(source_id, thumb=True, medium="oil on canvas"):
        return Item(
            id=f"fake:{source_id}",
            source="fake",
            source_id=source_id,
            title=f"Random {source_id}",
            artist="Fake Artist",
            year=1890,
            medium=medium,
            license="CC0",
            image_url=f"{base_url}/image/{source_id}.jpg",
            thumb_url=f"{base_url}/thumb/{source_id}.jpg" if thumb else "",
        )

    class FakeSource:
        def random_draw(self, spec, rng):
            assert spec.kind == "painting"
            drawn.append(spec)
            yield item("dup")
            yield item("nothumb", thumb=False)
            # A coarse "painting" filter let a pot through: it is left out.
            yield item("ewer", medium="glazed earthenware")
            yield item("r1")
            yield item("r2")

    class Broken:
        def random_draw(self, spec, rng):
            raise RuntimeError("bot wall")

    class Empty:
        def random_draw(self, spec, rng):
            return iter(())

    class FakeHttp:
        def get(self, url):
            return SimpleNamespace(content=jpeg, raise_for_status=lambda: None)

    @contextmanager
    def fake_opened(c):
        yield FakeHttp(), {"fake": FakeSource(), "broken": Broken(), "empty": Empty()}

    monkeypatch.setattr(service, "opened", fake_opened)
    return drawn


def test_fetch_random_adds_paintings_and_pushes(tmp_path, monkeypatch):
    from artpull import service

    server, bodies = _image_and_upload_stub()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        _fake_random_sources(monkeypatch, base)
        test_cfg = cfg(
            tmp_path, base, random_enabled=True, random_count=5,
            monbooru_default_collection="Default Art",
        )
        path = test_cfg.db_path
        db.init(path)
        other = db.add_author(path, "Someone", 24, False, "")
        db.upsert_work(path, other, "fake", "dup", "Known", "X", "", "", "", "", "")
        # An older unpushed random work goes out with the new ones.
        old_random = service.random_author(test_cfg)["id"]
        db.upsert_work(
            path, old_random, "fake", "old", "Old", "Fake Artist", "", "", "",
            f"{base}/image/old.jpg", "",
        )

        assert service.fetch_random(test_cfg) == (2, 1)
        author = service.random_author(test_cfg)
        assert author["id"] == old_random
        assert author["name"] == db.RANDOM_AUTHOR
        assert author["collection"] == "Default Art" and author["auto_push"] == 1
        assert author["last_fetch_at"]
        works = {w["source_id"]: w for w in db.list_works(path, author["id"])}
        assert set(works) == {"r1", "r2", "old"}
        for key in ("r1", "r2"):
            work = works[key]
            assert Path(work["thumb_path"]).exists()
            tags = db.parse_tags(work["tags"])
            assert tags[0] == "artist:Fake_Artist"
            assert len(tags) > 1  # colour tags from frame
        assert all(w["pushed_at"] for w in works.values())
        assert len(bodies) == 3
        assert all(b"Default Art" in b and b"artist:Fake_Artist" in b for b in bodies)
        # The duplicate stays with its own author; no thumb or no painting: not kept.
        assert db.find_work(path, "fake", "dup")["author_id"] == other
        assert db.find_work(path, "fake", "ewer") is None
        assert db.find_work(path, "fake", "nothumb") is None

        # Nothing new the second time: every drawn work is already known.
        assert service.fetch_random(test_cfg) == (0, 3)
        assert len(bodies) == 3
    finally:
        server.shutdown()


def test_fetch_random_stops_at_count_and_respects_no_push(tmp_path, monkeypatch):
    from artpull import service

    _fake_random_sources(monkeypatch, "http://img")
    pushed = []
    monkeypatch.setattr(service, "push_work", lambda c, w: pushed.append(w["id"]))
    test_cfg = cfg(
        tmp_path, "http://127.0.0.1:1", random_enabled=True, random_auto_push=False,
        random_collection="Random Art", random_interval_hours=6,
    )
    db.init(test_cfg.db_path)

    added, _ = service.fetch_random(test_cfg)
    assert added == 1  # RANDOM_COUNT defaults to 1
    author = service.random_author(test_cfg)
    assert (author["collection"], author["auto_push"], author["interval_hours"]) == (
        "Random Art", 0, 6,
    )
    works = db.list_works(test_cfg.db_path, author["id"])
    assert len(works) == 1 and works[0]["pushed_at"] is None
    assert pushed == []

    # A changed configuration updates the same row.
    changed = cfg(
        tmp_path, "http://127.0.0.1:1", random_enabled=True, random_auto_push=True,
        random_interval_hours=12, monbooru_default_collection="Fallback",
    )
    again = service.random_author(changed)
    assert again["id"] == author["id"]
    assert (again["collection"], again["auto_push"], again["interval_hours"]) == (
        "Fallback", 1, 12,
    )
    assert [a["name"] for a in db.list_authors(test_cfg.db_path)] == [db.RANDOM_AUTHOR]


def test_run_due_runs_random_intake_when_due(tmp_path, monkeypatch):
    from artpull import service, web

    test_cfg = cfg(tmp_path, "http://127.0.0.1:1", random_enabled=True, random_interval_hours=6)
    path = test_cfg.db_path
    db.init(path)
    artist = db.add_author(path, "Artist", 24, True, "")
    calls, fetched, pushed = [], [], []

    def fake_random(c):
        calls.append(c)
        db.mark_last_fetch(c.db_path, service.random_author(c)["id"])
        return 1, 0

    monkeypatch.setattr(service, "fetch_random", fake_random)
    def fake_author(c, a):
        fetched.append(a["name"])
        db.mark_last_fetch(c.db_path, a["id"])

    monkeypatch.setattr(service, "fetch_author", fake_author)
    monkeypatch.setattr(service, "push_author", lambda c, i: pushed.append(i))

    random_id = service.random_author(test_cfg)["id"]
    assert sorted(web.run_due(test_cfg)) == sorted([random_id, artist])
    assert len(calls) == 1
    # The random author is never searched or pushed as a normal author.
    assert fetched == ["Artist"] and pushed == [artist]

    # Fresh: nothing runs again.
    assert web.run_due(test_cfg) == []
    assert len(calls) == 1

    # Older than its interval: due again.
    with db.connect(path) as conn:
        conn.execute(
            "UPDATE authors SET last_fetch_at=datetime('now', '-7 hours') WHERE id=?",
            (random_id,),
        )
    assert web.run_due(test_cfg) == [random_id]
    assert len(calls) == 2

    # Disabled: never runs.
    with db.connect(path) as conn:
        conn.execute("UPDATE authors SET last_fetch_at=NULL WHERE id=?", (random_id,))
    off = cfg(tmp_path, "http://127.0.0.1:1", random_enabled=False)
    assert web.run_due(off) == []
    assert len(calls) == 2


def test_run_due_survives_random_failure(tmp_path, monkeypatch):
    from artpull import service, web

    test_cfg = cfg(tmp_path, "http://127.0.0.1:1", random_enabled=True)
    db.init(test_cfg.db_path)
    good = db.add_author(test_cfg.db_path, "Good", 24, False, "")

    def boom(c):
        raise RuntimeError("all museums down")

    monkeypatch.setattr(service, "fetch_random", boom)
    monkeypatch.setattr(service, "fetch_author", lambda c, a: None)
    assert web.run_due(test_cfg) == [good]


def test_random_config(monkeypatch):
    from artpull import config

    for name in (
        "RANDOM_ENABLED", "RANDOM_INTERVAL_HOURS", "RANDOM_COUNT",
        "RANDOM_COLLECTION", "RANDOM_AUTO_PUSH",
    ):
        monkeypatch.delenv(name, raising=False)
    loaded = config.load()
    assert loaded.random_enabled is True
    assert loaded.random_interval_hours == 24 and loaded.random_count == 1
    assert loaded.random_collection == "" and loaded.random_auto_push is True

    monkeypatch.setenv("RANDOM_ENABLED", " off ")
    monkeypatch.setenv("RANDOM_INTERVAL_HOURS", "6")
    monkeypatch.setenv("RANDOM_COUNT", " 3 ")
    monkeypatch.setenv("RANDOM_COLLECTION", " Random Art ")
    monkeypatch.setenv("RANDOM_AUTO_PUSH", "False")
    loaded = config.load()
    assert loaded.random_enabled is False
    assert (loaded.random_interval_hours, loaded.random_count) == (6, 3)
    assert loaded.random_collection == "Random Art" and loaded.random_auto_push is False

    monkeypatch.setenv("RANDOM_ENABLED", "yes")
    assert config.load().random_enabled is True

    for name, value, message in [
        ("RANDOM_COUNT", "0", "RANDOM_COUNT must be at least 1"),
        ("RANDOM_INTERVAL_HOURS", "-1", "RANDOM_INTERVAL_HOURS must be at least 1"),
        ("RANDOM_INTERVAL_HOURS", "daily", "whole number"),
        ("RANDOM_ENABLED", "maybe", "RANDOM_ENABLED must be true or false"),
        ("RANDOM_AUTO_PUSH", "2", "RANDOM_AUTO_PUSH must be true or false"),
    ]:
        monkeypatch.setenv(name, value)
        with pytest.raises(ValueError, match=message):
            config.load()
        monkeypatch.delenv(name)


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
