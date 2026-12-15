import json
from io import BytesIO

import httpx
from PIL import Image

KINDS = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "GIF": ("image/gif", ".gif"),
    "WEBP": ("image/webp", ".webp"),
}


class MonbooruError(Exception):
    pass


def image_kind(data: bytes) -> tuple[str, str]:
    try:
        return KINDS.get(Image.open(BytesIO(data)).format or "", KINDS["JPEG"])
    except Exception:
        return KINDS["JPEG"]


class Monbooru:
    def __init__(self, url: str, token: str):
        self.url = url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}

    def push(
        self,
        data: bytes,
        filename: str,
        tags: list[str],
        collection: str = "",
    ) -> dict:
        kind, _ = image_kind(data)
        fields = {"tags": json.dumps(tags)}
        if collection:
            fields["collection"] = collection
        endpoint = f"{self.url}/api/v1/images"
        try:
            response = httpx.post(
                endpoint,
                headers=self.headers,
                files={"file": (filename, data, kind)},
                data=fields,
                timeout=120.0,
            )
        except httpx.HTTPError as exc:
            raise MonbooruError(
                f"monbooru unreachable at {self.url} (check MONBOORU_URL): {exc}"
            ) from exc
        if response.is_error:
            detail = response.text.strip()[:300]
            hint = " (check MONBOORU_TOKEN)" if response.status_code in (401, 403) else ""
            raise MonbooruError(
                f"monbooru rejected the upload of {filename}: HTTP {response.status_code}"
                + hint
                + (f": {detail}" if detail else "")
            )
        try:
            body = response.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}
