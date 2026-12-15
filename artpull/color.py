import logging
from io import BytesIO

from PIL import Image

from frame_server.library import colors

log = logging.getLogger(__name__)


def analyse(data: bytes, medium: str = "", classification: str = "") -> tuple[list[str], dict]:
    try:
        img = Image.open(BytesIO(data)).convert("RGB")
        result = colors.analyse(img, medium=medium, classification=classification)
    except Exception:
        log.exception("colour analysis failed")
        return [], {}
    return list(result.tags), dict(result.shares)
