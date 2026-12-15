import json
from io import BytesIO

import httpx
from PIL import Image


class Monbooru:
    def __init__(self, url: str, token: str):
        self.url = url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}

    def push(self, data: bytes, filename: str, tags: list[str]) -> dict:
        kind = "image/jpeg"
        try:
            kind = Image.open(BytesIO(data)).format
            kind = {"PNG": "image/png", "GIF": "image/gif"}.get(kind, "image/jpeg")
        except Exception:
            pass
        response = httpx.post(
            f"{self.url}/api/v1/images",
            headers=self.headers,
            files={"file": (filename, data, kind)},
            data={"tags": json.dumps(tags)},
            timeout=120.0,
        )
        response.raise_for_status()
        return response.json()
