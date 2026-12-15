from collections.abc import Iterator
from contextlib import contextmanager

import httpx

from frame_server.library.museums import (
    Access,
    ArtInstituteChicago,
    ClevelandMuseum,
    Europeana,
    MetropolitanMuseum,
    Openverse,
    WikimediaCommons,
    client,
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


@contextmanager
def opened(cfg: Config) -> Iterator[tuple[httpx.Client, dict[str, object]]]:
    access = Access(europeana_key=cfg.europeana_key or "api2demo")
    with client() as http:
        yield http, {key: cls(http, access=access) for key, cls in SOURCES.items()}
