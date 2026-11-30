import os

os.environ.setdefault("AUTO_FETCH_HOURS", "0")
os.environ.setdefault("ADMIN_TOKEN", "test-admin")

import pytest  # noqa: E402

from app import config, db  # noqa: E402


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.sqlite3")
    c = db.connect()
    yield c
    c.close()
