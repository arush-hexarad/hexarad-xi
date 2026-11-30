import os

os.environ.setdefault("AUTO_FETCH_HOURS", "0")
os.environ.setdefault("ADMIN_TOKEN", "test-admin")

import pytest  # noqa: E402

from hexarad_xi import config, db  # noqa: E402

# Set TEST_DATABASE_URL (a throwaway Postgres database) to run every test on Postgres too.
PG_URL = os.environ.get("TEST_DATABASE_URL")
BACKENDS = ["sqlite"] + (["postgres"] if PG_URL else [])


@pytest.fixture(params=BACKENDS)
def conn(request, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.sqlite3")
    if request.param == "postgres":
        import psycopg
        with psycopg.connect(PG_URL, autocommit=True) as raw:
            raw.execute("DROP SCHEMA public CASCADE")
            raw.execute("CREATE SCHEMA public")
        db._pg_schema_ready.clear()
        monkeypatch.setattr(config, "DATABASE_URL", PG_URL)
    else:
        monkeypatch.setattr(config, "DATABASE_URL", "")
    c = db.connect()
    yield c
    c.close()
