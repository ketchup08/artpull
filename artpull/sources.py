import httpx

from frame_server.library.museums import (
    Access,
    ArtInstituteChicago,
    ClevelandMuseum,
    Europeana,
    MetropolitanMuseum,
    Openverse,
    WikimediaCommons,
)

from .config import Config

SOURCES = {
    "europeana": Europeana,
    "wmc": WikimediaCommons,
    "openverse": Openverse,
    "met": MetropolitanMuseum,
    "aic": ArtInstituteChicago,
    "cma": ClevelandMuseum,
}


def build(cfg: Config) -> dict[str, object]:
    http = httpx.Client(timeout=30.0, follow_redirects=True)
    access = Access(europeana_key=cfg.europeana_key or "api2demo")
    return {key: cls(http, access=access) for key, cls in SOURCES.items()}
