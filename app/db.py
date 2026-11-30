"""SQLite storage. One file, no ORM; fine for a 4-manager league."""
import sqlite3
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    id TEXT PRIMARY KEY,              -- Cricsheet person id
    name TEXT NOT NULL,               -- Cricsheet name, e.g. "MA Starc"
    display_name TEXT NOT NULL,
    country TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'BAT', -- BAT / WK / AR / BOWL
    role_confirmed INTEGER NOT NULL DEFAULT 0,
    in_pool INTEGER NOT NULL DEFAULT 1,
    hist_tests INTEGER NOT NULL DEFAULT 0,
    hist_points INTEGER NOT NULL DEFAULT 0,
    hist_runs INTEGER NOT NULL DEFAULT 0,
    hist_wickets INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS managers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    token TEXT NOT NULL UNIQUE,
    draft_slot INTEGER,               -- 1..N, order in round 1
    captain_id TEXT REFERENCES players(id)
);
CREATE TABLE IF NOT EXISTS picks (
    pick_no INTEGER PRIMARY KEY,      -- 1-based overall pick number
    manager_id INTEGER NOT NULL REFERENCES managers(id),
    player_id TEXT NOT NULL UNIQUE REFERENCES players(id),
    made_by TEXT NOT NULL,            -- 'manager' or 'admin'
    made_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS squads (
    player_id TEXT PRIMARY KEY REFERENCES players(id),
    manager_id INTEGER NOT NULL REFERENCES managers(id),
    via TEXT NOT NULL DEFAULT 'draft',
    added_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS matches (
    id TEXT PRIMARY KEY,              -- Cricsheet match id (file name)
    start_date TEXT NOT NULL,
    teams TEXT NOT NULL,
    venue TEXT,
    result TEXT,
    event TEXT,
    ingested_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS match_scores (
    match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
    player_id TEXT NOT NULL,
    team TEXT NOT NULL,
    total INTEGER NOT NULL,
    detail TEXT NOT NULL,             -- JSON breakdown
    PRIMARY KEY (match_id, player_id)
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL DEFAULT (datetime('now')),
    message TEXT NOT NULL
);
"""


def connect(path=None) -> sqlite3.Connection:
    path = path or config.DB_PATH
    if str(path) != ":memory:":
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def get_setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key, value):
    conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def log(conn, message: str):
    conn.execute("INSERT INTO log(message) VALUES (?)", (message,))
