import io
import json
import zipfile
from datetime import date

from fastapi.testclient import TestClient

from hexarad_xi import config, cricsheet, db, main
from tests.cricsheet_builder import cape_town_2026


def make_zip(matches: dict, readme: str | None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for mid, m in matches.items():
            z.writestr(f"{mid}.json", json.dumps(m))
        if readme is not None:
            z.writestr("README.txt", readme)
    return buf.getvalue()


def test_readme_filter_skips_out_of_window_matches():
    m = cape_town_2026()
    readme = ("The JSON files...\n\n"
              "2026-10-27 - international - Test - male - 111 - South Africa vs Australia\n"
              "2025-01-01 - international - Test - male - 222 - India vs England\n"
              "2026-10-28 - club - IPL - male - 333 - A vs B\n")
    data = make_zip({"111": m, "222": m, "333": m}, readme)
    ids = [mid for mid, _ in cricsheet.iter_matches(data, since=date(2026, 10, 1), until=date(2027, 3, 1))]
    assert ids == ["111"]
    # Without a README every match is read (and filtered later by date).
    data = make_zip({"111": m, "222": m}, None)
    assert len(list(cricsheet.iter_matches(data, since=date(2026, 10, 1)))) == 2


def test_fetch_falls_back_to_full_archive(conn, monkeypatch):
    monkeypatch.setattr(config, "SEASON_START", date(2026, 10, 1))
    full = make_zip({"1525661": cape_town_2026()}, None)
    calls = []

    def fake_download(url=None):
        calls.append(url)
        if url == config.CRICSHEET_RECENT_URL:
            raise OSError("404")
        return full

    monkeypatch.setattr(cricsheet, "download", fake_download)
    # First run goes straight to the full archive.
    assert cricsheet.fetch_and_ingest(conn)["matches"] == ["1525661"]
    assert calls == [config.CRICSHEET_URL]
    # Later runs try the small archive first, then fall back.
    calls.clear()
    cricsheet.fetch_and_ingest(conn)
    assert calls == [config.CRICSHEET_RECENT_URL, config.CRICSHEET_URL]
    assert conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0] == 1


def test_cron_endpoint_requires_secret(conn, monkeypatch):
    monkeypatch.setattr(config, "SEASON_START", date(2026, 10, 1))
    monkeypatch.setattr(cricsheet, "download", lambda url=None: make_zip({"1525661": cape_town_2026()}, None))
    client = TestClient(main.app)
    monkeypatch.setattr(config, "CRON_SECRET", "")
    assert client.get("/cron/fetch").status_code == 503
    monkeypatch.setattr(config, "CRON_SECRET", "s3cret")
    assert client.get("/cron/fetch").status_code == 403
    r = client.get("/cron/fetch", headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 200 and r.json()["matches"] == ["1525661"]
    assert "322" in client.get("/matches/1525661", cookies={"hxi_admin": "test-admin"}).text
