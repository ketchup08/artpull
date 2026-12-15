import sqlite3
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


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def init(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as conn:
        conn.executescript(SCHEMA)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(authors)")}
        if "collection" not in columns:
            conn.execute("ALTER TABLE authors ADD COLUMN collection TEXT NOT NULL DEFAULT ''")


def add_author(
    path: Path,
    name: str,
    interval_hours: int,
    auto_push: bool,
    collection: str = "",
) -> int:
    with connect(path) as conn:
        cur = conn.execute(
            "INSERT INTO authors(name, interval_hours, auto_push, collection, created_at) "
            "VALUES(?,?,?,?,datetime('now'))",
            (name, interval_hours, int(auto_push), collection),
        )
        return int(cur.lastrowid)


def update_author_collection(path: Path, author_id: int, collection: str) -> None:
    with connect(path) as conn:
        conn.execute("UPDATE authors SET collection=? WHERE id=?", (collection, author_id))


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


def work_exists(path: Path, source: str, source_id: str) -> bool:
    with connect(path) as conn:
        return (
            conn.execute(
                "SELECT 1 FROM works WHERE source=? AND source_id=?", (source, source_id)
            ).fetchone()
            is not None
        )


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
            ON CONFLICT(source, source_id) DO UPDATE SET author_id=excluded.author_id""",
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
    import json

    with connect(path) as conn:
        conn.execute("UPDATE works SET tags=? WHERE id=?", (json.dumps(tags), work_id))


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


def get_work(path: Path, work_id: int) -> sqlite3.Row | None:
    with connect(path) as conn:
        return conn.execute("SELECT * FROM works WHERE id=?", (work_id,)).fetchone()
