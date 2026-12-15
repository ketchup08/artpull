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
    #: Automatic random intake: paintings drawn at random from the museums.
    random_enabled: bool = True
    random_interval_hours: int = 24
    random_count: int = 1
    random_collection: str = ""
    random_auto_push: bool = True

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


_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _bool(name: str, default: bool) -> bool:
    value = os.environ.get(name, "").strip().lower()
    if not value:
        return default
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ValueError(f"{name} must be true or false, got {value!r}")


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
        random_enabled=_bool("RANDOM_ENABLED", True),
        random_interval_hours=_int("RANDOM_INTERVAL_HOURS", 24),
        random_count=_int("RANDOM_COUNT", 1),
        random_collection=os.environ.get("RANDOM_COLLECTION", "").strip(),
        random_auto_push=_bool("RANDOM_AUTO_PUSH", True),
    )
