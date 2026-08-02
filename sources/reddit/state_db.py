"""
Dedup and run-history state, backed by a small SQLite file at paths.STATE_DB_PATH.

This is what makes "run twice, get zero new rows" possible: a post is only
ever enriched and written once, and discovery stops as soon as it reaches
posts older than the last successful run for that source.
"""
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from core import paths

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen_reddit (
    post_id      TEXT PRIMARY KEY,
    subreddit    TEXT,
    created_utc  INTEGER,
    first_seen   INTEGER
);

CREATE TABLE IF NOT EXISTS run_state (
    source        TEXT PRIMARY KEY,
    last_run_utc  INTEGER
);

CREATE TABLE IF NOT EXISTS run_log (
    harvest_run_id  TEXT PRIMARY KEY,
    mode            TEXT,
    group_name      TEXT,
    started_at      INTEGER,
    ended_at        INTEGER,
    posts_enriched  INTEGER,
    status          TEXT
);
"""


def init_state_db(db_path: Path = None) -> None:
    """Create the state DB and its tables if they don't already exist. Idempotent."""
    db_path = db_path or paths.STATE_DB_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def connect(db_path: Path = None):
    db_path = db_path or paths.STATE_DB_PATH
    conn = sqlite3.connect(db_path)
    try:
        yield conn
    finally:
        conn.close()


def seen(conn, post_id: str) -> bool:
    cur = conn.execute("SELECT 1 FROM seen_reddit WHERE post_id = ?", (post_id,))
    return cur.fetchone() is not None


def mark_seen(conn, post_id: str, subreddit: str, created_utc: int) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO seen_reddit (post_id, subreddit, created_utc, first_seen) "
        "VALUES (?, ?, ?, ?)",
        (post_id, subreddit, created_utc, int(time.time())),
    )
    conn.commit()


def get_last_run(conn, source: str) -> int:
    """source is a per-group watermark key, e.g. 'reddit:test' or 'reddit:core'."""
    cur = conn.execute("SELECT last_run_utc FROM run_state WHERE source = ?", (source,))
    row = cur.fetchone()
    return row[0] if row else 0


def set_last_run(conn, source: str, ts: int) -> None:
    conn.execute(
        "INSERT INTO run_state (source, last_run_utc) VALUES (?, ?) "
        "ON CONFLICT(source) DO UPDATE SET last_run_utc = excluded.last_run_utc",
        (source, ts),
    )
    conn.commit()


def log_run(conn, harvest_run_id: str, mode: str, group_name: str,
            started_at: int, ended_at: int, posts_enriched: int, status: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO run_log "
        "(harvest_run_id, mode, group_name, started_at, ended_at, posts_enriched, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (harvest_run_id, mode, group_name, started_at, ended_at, posts_enriched, status),
    )
    conn.commit()


def count_successful_runs(conn, group_name: str = None) -> int:
    """Used to check 'have I had 3 successful runs yet' before enabling nightly scheduling."""
    if group_name:
        cur = conn.execute(
            "SELECT COUNT(*) FROM run_log WHERE status = 'success' AND group_name = ?",
            (group_name,),
        )
    else:
        cur = conn.execute("SELECT COUNT(*) FROM run_log WHERE status = 'success'")
    return cur.fetchone()[0]