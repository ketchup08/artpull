import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    monbooru_url: str
    monbooru_token: str
    europeana_key: str
    data_dir: Path
    fetch_interval_hours: int
    max_per_source: int
    monbooru_default_collection: str = ""

    @property
    def db_path(self) -> Path:
        return self.data_dir / "artpull.db"


def _int(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    if not value:
        return default
    try:
        number = int(value)
    except ValueError:
        raise ValueError(f"{name} must be a whole number, got {value!r}") from None
    if number < 1:
        raise ValueError(f"{name} must be at least 1, got {number}")
    return number


def _url(value: str) -> str:
    value = value.strip().rstrip("/")
    if value and "://" not in value:
        value = f"http://{value}"
    return value


def load() -> Config:
    return Config(
        monbooru_url=_url(os.environ.get("MONBOORU_URL", "") or "http://localhost:8455"),
        monbooru_token=os.environ.get("MONBOORU_TOKEN", "").strip(),
        europeana_key=os.environ.get("EUROPEANA_KEY", "").strip(),
        data_dir=Path(os.environ.get("DATA_DIR", "").strip() or "data"),
        fetch_interval_hours=_int("FETCH_INTERVAL_HOURS", 24),
        max_per_source=_int("MAX_PER_SOURCE", 10),
        monbooru_default_collection=os.environ.get("MONBOORU_DEFAULT_COLLECTION", "").strip(),
    )
