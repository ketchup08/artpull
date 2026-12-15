from dataclasses import dataclass
from pathlib import Path
import os


@dataclass(frozen=True)
class Config:
    monbooru_url: str
    monbooru_token: str
    europeana_key: str
    data_dir: Path
    fetch_interval_hours: int
    max_per_source: int
    monbooru_default_collection: str = ""


def load() -> Config:
    return Config(
        monbooru_url=os.environ.get("MONBOORU_URL", "http://localhost:8455"),
        monbooru_token=os.environ.get("MONBOORU_TOKEN", ""),
        europeana_key=os.environ.get("EUROPEANA_KEY", ""),
        data_dir=Path(os.environ.get("DATA_DIR", "data")),
        fetch_interval_hours=int(os.environ.get("FETCH_INTERVAL_HOURS", "24")),
        max_per_source=int(os.environ.get("MAX_PER_SOURCE", "10")),
        monbooru_default_collection=os.environ.get("MONBOORU_DEFAULT_COLLECTION", ""),
    )
