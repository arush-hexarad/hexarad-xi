"""Storage: Postgres when DATABASE_URL is set (Vercel + Neon/Supabase), SQLite otherwise.

Queries are written once with `?` placeholders and portable SQL; this module
translates for Postgres and gives both backends rows that work as dicts and
by position (row["name"], row[0], dict(row)).
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from . import config

TABLES = """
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
    id {serial},
    name TEXT NOT NULL UNIQUE,
    token TEXT NOT NULL UNIQUE,
    draft_slot INTEGER,               -- 1..N, order in round 1
    captain_id TEXT REFERENCES players(id),
    team_name TEXT                    -- chosen by the manager on first sign-in
);
CREATE TABLE IF NOT EXISTS picks (
    pick_no INTEGER PRIMARY KEY,      -- 1-based overall pick number
    manager_id INTEGER NOT NULL REFERENCES managers(id),
    player_id TEXT NOT NULL UNIQUE REFERENCES players(id),
    made_by TEXT NOT NULL,            -- 'manager' or 'admin'
    made_at TEXT NOT NULL DEFAULT {now}
);
CREATE TABLE IF NOT EXISTS squads (
    player_id TEXT PRIMARY KEY REFERENCES players(id),
    manager_id INTEGER NOT NULL REFERENCES managers(id),
    via TEXT NOT NULL DEFAULT 'draft',
    added_at TEXT NOT NULL DEFAULT {now}
);
CREATE TABLE IF NOT EXISTS matches (
    id TEXT PRIMARY KEY,              -- Cricsheet match id (file name)
    start_date TEXT NOT NULL,
    teams TEXT NOT NULL,
    venue TEXT,
    result TEXT,
    event TEXT,
    ingested_at TEXT NOT NULL DEFAULT {now}
);
CREATE TABLE IF NOT EXISTS match_scores (
    match_id TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
    player_id TEXT NOT NULL,
    team TEXT NOT NULL,
    total INTEGER NOT NULL,
    detail TEXT NOT NULL,             -- JSON breakdown
    PRIMARY KEY (match_id, player_id)
);
CREATE TABLE IF NOT EXISTS hist_scores (   -- pre-season Tests, for the draft-room history
    match_id TEXT NOT NULL,
    player_id TEXT NOT NULL,
    name TEXT NOT NULL,
    team TEXT NOT NULL,
    start_date TEXT NOT NULL,
    total INTEGER NOT NULL,
    runs INTEGER NOT NULL,
    wickets INTEGER NOT NULL,
    balls INTEGER NOT NULL,
    catches INTEGER NOT NULL,
    stumpings INTEGER NOT NULL,
    PRIMARY KEY (match_id, player_id)
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS log (
    id {serial},
    at TEXT NOT NULL DEFAULT {now},
    message TEXT NOT NULL
);
"""

SQLITE = {"serial": "INTEGER PRIMARY KEY AUTOINCREMENT", "now": "(datetime('now'))"}
POSTGRES = {"serial": "SERIAL PRIMARY KEY",
            "now": "(to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))"}

# Columns added after the first release: (table, column, type). Applied on connect.
MIGRATIONS = [("managers", "team_name", "TEXT")]

_pg_schema_ready: set[str] = set()


class Row(dict):
    """A dict that can also be indexed by column position."""

    def __init__(self, names, values):
        super().__init__(zip(names, values))
        self._values = tuple(values)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


def _sqlite_row(cursor, values):
    return Row([d[0] for d in cursor.description], values)


def _pg_row_factory(cursor):
    names = [d.name for d in cursor.description] if cursor.description else []
    return lambda values: Row(names, values)


class Connection:
    """Minimal common interface over sqlite3 and psycopg connections."""

    def __init__(self, raw, kind: str):
        self.raw = raw
        self.kind = kind

    @property
    def is_postgres(self) -> bool:
        return self.kind == "postgres"

    def execute(self, sql: str, params=()):
        if self.is_postgres:
            sql = sql.replace("%", "%%").replace("?", "%s")
        return self.raw.execute(sql, params)

    def close(self):
        self.raw.close()


def database_url() -> str:
    return config.DATABASE_URL


def connect(path=None) -> Connection:
    url = database_url()
    if url and path is None:
        return _connect_postgres(url)
    return _connect_sqlite(path or config.DB_PATH)


def _connect_sqlite(path) -> Connection:
    if str(path) != ":memory:":
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    raw.row_factory = _sqlite_row
    raw.execute("PRAGMA foreign_keys = ON")
    raw.execute("PRAGMA journal_mode = WAL")
    raw.executescript(TABLES.format(**SQLITE))
    for table, column, ctype in MIGRATIONS:
        cols = {r[1] for r in raw.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            raw.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ctype}")
    return Connection(raw, "sqlite")


def _connect_postgres(url: str) -> Connection:
    import psycopg  # only needed in Postgres deployments

    # prepare_threshold=None keeps us compatible with transaction-mode poolers
    # (Neon's pooled URL, Supabase's port 6543), which can't hold prepared statements.
    raw = psycopg.connect(url, autocommit=True, prepare_threshold=None, row_factory=_pg_row_factory,
                          connect_timeout=15)
    conn = Connection(raw, "postgres")
    if url not in _pg_schema_ready:
        with transaction(conn):
            conn.execute("SELECT pg_advisory_xact_lock(42001)")  # one schema creator at a time
            for stmt in TABLES.format(**POSTGRES).split(";"):
                body = "\n".join(line.split("--")[0] for line in stmt.splitlines()).strip()
                if body:
                    raw.execute(body)
            for table, column, ctype in MIGRATIONS:
                raw.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {ctype}")
        _pg_schema_ready.add(url)
    return conn


@contextmanager
def transaction(conn: Connection):
    conn.execute("BEGIN" if conn.is_postgres else "BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def lock_draft(conn: Connection):
    """Serialise draft picks. SQLite's BEGIN IMMEDIATE already does; Postgres needs a lock."""
    if conn.is_postgres:
        conn.execute("SELECT pg_advisory_xact_lock(42002)")


def get_setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row and row["value"] is not None else default


def set_setting(conn, key, value):
    conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def log(conn, message: str):
    conn.execute("INSERT INTO log(message) VALUES (?)", (message,))
