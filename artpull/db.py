import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS authors (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    interval_hours INTEGER NOT NULL DEFAULT 24,
    auto_push INTEGER NOT NULL DEFAULT 0,
    collection TEXT NOT NULL DEFAULT '',
    last_fetch_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS works (
    id INTEGER PRIMARY KEY,
    author_id INTEGER NOT NULL REFERENCES authors(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    artist TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    medium TEXT NOT NULL DEFAULT '',
    license TEXT NOT NULL DEFAULT '',
    image_url TEXT NOT NULL DEFAULT '',
    thumb_url TEXT NOT NULL DEFAULT '',
    thumb_path TEXT,
    tags TEXT NOT NULL DEFAULT '',
    pushed_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (source, source_id)
);
CREATE INDEX IF NOT EXISTS works_author ON works(author_id);
"""

MIGRATIONS = {
    "authors": {"collection": "TEXT NOT NULL DEFAULT ''"},
    "works": {
        "thumb_path": "TEXT",
        "tags": "TEXT NOT NULL DEFAULT ''",
        "pushed_at": "TEXT",
    },
}


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(path, timeout=30)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        with conn:
            yield conn


def init(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as conn:
        conn.executescript(SCHEMA)
        for table, wanted in MIGRATIONS.items():
            columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
            for name, kind in wanted.items():
                if name not in columns:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


class DuplicateAuthor(ValueError):
    pass


def add_author(
    path: Path,
    name: str,
    interval_hours: int,
    auto_push: bool,
    collection: str = "",
) -> int:
    with connect(path) as conn:
        if conn.execute("SELECT 1 FROM authors WHERE name=?", (name,)).fetchone():
            raise DuplicateAuthor(f"author {name!r} already exists")
        cur = conn.execute(
            "INSERT INTO authors(name, interval_hours, auto_push, collection, created_at) "
            "VALUES(?,?,?,?,datetime('now'))",
            (name, interval_hours, int(auto_push), collection),
        )
        return int(cur.lastrowid)


def update_author(
    path: Path, author_id: int, collection: str, auto_push: bool, interval_hours: int
) -> None:
    with connect(path) as conn:
        conn.execute(
            "UPDATE authors SET collection=?, auto_push=?, interval_hours=? WHERE id=?",
            (collection, int(auto_push), interval_hours, author_id),
        )


#: The internal author the automatic random intake files its works under.
RANDOM_AUTHOR = "Random (automatic)"


def ensure_random_author(
    path: Path, collection: str, auto_push: bool, interval_hours: int
) -> sqlite3.Row:
    """The random intake's author row, created when missing and kept in step
    with the configured collection, auto push and interval."""
    with connect(path) as conn:
        row = conn.execute("SELECT * FROM authors WHERE name=?", (RANDOM_AUTHOR,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO authors(name, interval_hours, auto_push, collection, created_at) "
                "VALUES(?,?,?,?,datetime('now'))",
                (RANDOM_AUTHOR, interval_hours, int(auto_push), collection),
            )
        elif (row["collection"], bool(row["auto_push"]), row["interval_hours"]) != (
            collection,
            auto_push,
            interval_hours,
        ):
            conn.execute(
                "UPDATE authors SET collection=?, auto_push=?, interval_hours=? WHERE id=?",
                (collection, int(auto_push), interval_hours, row["id"]),
            )
        return conn.execute("SELECT * FROM authors WHERE name=?", (RANDOM_AUTHOR,)).fetchone()


def list_authors(path: Path) -> list[sqlite3.Row]:
    with connect(path) as conn:
        return conn.execute("SELECT * FROM authors ORDER BY name").fetchall()


def get_author(path: Path, author_id: int) -> sqlite3.Row | None:
    with connect(path) as conn:
        return conn.execute("SELECT * FROM authors WHERE id=?", (author_id,)).fetchone()


def delete_author(path: Path, author_id: int) -> None:
    with connect(path) as conn:
        conn.execute("DELETE FROM authors WHERE id=?", (author_id,))


def mark_last_fetch(path: Path, author_id: int) -> None:
    with connect(path) as conn:
        conn.execute("UPDATE authors SET last_fetch_at=datetime('now') WHERE id=?", (author_id,))


def find_work(path: Path, source: str, source_id: str) -> sqlite3.Row | None:
    with connect(path) as conn:
        return conn.execute(
            "SELECT * FROM works WHERE source=? AND source_id=?", (source, source_id)
        ).fetchone()


def upsert_work(
    path: Path,
    author_id: int,
    source: str,
    source_id: str,
    title: str,
    artist: str,
    year: str,
    medium: str,
    license: str,
    image_url: str,
    thumb_url: str,
) -> int:
    with connect(path) as conn:
        conn.execute(
            """INSERT INTO works(author_id, source, source_id, title, artist, year, medium,
            license, image_url, thumb_url, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,datetime('now'))
            ON CONFLICT(source, source_id) DO UPDATE SET
                title=COALESCE(NULLIF(excluded.title, ''), title),
                artist=COALESCE(NULLIF(excluded.artist, ''), artist),
                year=COALESCE(NULLIF(excluded.year, ''), year),
                medium=COALESCE(NULLIF(excluded.medium, ''), medium),
                license=COALESCE(NULLIF(excluded.license, ''), license),
                image_url=COALESCE(NULLIF(excluded.image_url, ''), image_url),
                thumb_url=COALESCE(NULLIF(excluded.thumb_url, ''), thumb_url)""",
            (author_id, source, source_id, title, artist, year, medium, license, image_url, thumb_url),
        )
        row = conn.execute(
            "SELECT id FROM works WHERE source=? AND source_id=?", (source, source_id)
        ).fetchone()
        return int(row["id"])


def set_thumb(path: Path, work_id: int, thumb_path: str) -> None:
    with connect(path) as conn:
        conn.execute("UPDATE works SET thumb_path=? WHERE id=?", (thumb_path, work_id))


def set_tags(path: Path, work_id: int, tags: list[str]) -> None:
    with connect(path) as conn:
        conn.execute("UPDATE works SET tags=? WHERE id=?", (json.dumps(tags), work_id))


def parse_tags(value: str | None) -> list[str]:
    if not value:
        return []
    try:
        tags = json.loads(value)
    except ValueError:
        return []
    return [str(t) for t in tags] if isinstance(tags, list) else []


def set_pushed(path: Path, work_id: int, at: str) -> None:
    with connect(path) as conn:
        conn.execute("UPDATE works SET pushed_at=? WHERE id=?", (at, work_id))


def list_works(path: Path, author_id: int | None = None) -> list[sqlite3.Row]:
    with connect(path) as conn:
        if author_id is None:
            return conn.execute("SELECT * FROM works ORDER BY id DESC").fetchall()
        return conn.execute(
            "SELECT * FROM works WHERE author_id=? ORDER BY id DESC", (author_id,)
        ).fetchall()


def unpushed_works(path: Path, author_id: int) -> list[sqlite3.Row]:
    with connect(path) as conn:
        return conn.execute(
            "SELECT * FROM works WHERE author_id=? AND pushed_at IS NULL ORDER BY id",
            (author_id,),
        ).fetchall()


def get_work(path: Path, work_id: int) -> sqlite3.Row | None:
    with connect(path) as conn:
        return conn.execute("SELECT * FROM works WHERE id=?", (work_id,)).fetchone()
