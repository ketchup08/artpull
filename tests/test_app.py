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
            self.rfile.read(length)
            pushed.append(True)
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
        result = monbooru.push(buf.getvalue(), "x.jpg", ["artist_x", "red"])
        assert result["id"] == 7
        assert pushed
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
