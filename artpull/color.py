from io import BytesIO

from PIL import Image

from frame_server.library import colors


def analyse(data: bytes, medium: str = "", classification: str = "") -> tuple[list[str], dict]:
    try:
        img = Image.open(BytesIO(data)).convert("RGB")
        result = colors.analyse(img, medium=medium, classification=classification)
        return list(result.tags), dict(result.shares)
    except Exception:
        return [], {}
