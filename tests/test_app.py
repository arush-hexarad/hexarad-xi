import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from hexarad_xi import config, main
from tests.cricsheet_builder import cape_town_2026


@pytest.fixture
def client(conn, monkeypatch):
    monkeypatch.setattr(config, "POOL_HISTORY_FROM", date(2026, 1, 1))
    monkeypatch.setattr(config, "SEASON_START", date(2026, 10, 1))
    monkeypatch.setattr(config, "SQUAD_SIZE", 5)
    monkeypatch.setattr(config, "MIN_BAT", 1)
    monkeypatch.setattr(config, "MIN_BOWL", 1)
    with TestClient(main.app) as c:
        yield c


def test_signed_out_sees_signin(client):
    r = client.get("/")
    assert r.status_code == 401 and "invite link" in r.text
    assert client.get("/rules").status_code == 200
    assert client.get("/admin/login?token=wrong").status_code == 403


def test_end_to_end(client, monkeypatch):
    assert client.get("/admin/login?token=test-admin").status_code == 200
    # Pool from an uploaded match (history window includes Oct 2026 for the pool...)
    monkeypatch.setattr(config, "SEASON_START", date(2026, 12, 1))
    match = json.dumps(cape_town_2026()).encode()
    r = client.post("/admin/upload", data={"kind": "pool"}, files={"file": ("1525661.json", match)})
    assert "added 22" in r.text
    for name in ("Alice", "Bob"):
        client.post("/admin/managers", data={"name": name})
    r = client.get("/admin")
    assert "Alice" in r.text and "/join/" in r.text
    client.post("/admin/draft/order", data={"order": "1,2"})
    r = client.post("/admin/draft/start")
    assert "Draft: start done" in r.text

    from hexarad_xi import db
    conn = db.connect()
    tokens = {row["name"]: row["token"] for row in conn.execute("SELECT * FROM managers")}
    pool = {row["display_name"]: row["id"] for row in conn.execute("SELECT * FROM players")}
    conn.close()

    alice, bob = TestClient(main.app), TestClient(main.app)
    r = alice.get(f"/join/{tokens['Alice']}")
    assert "Team name" in r.text                      # first visit asks for a team name
    assert "Team name" in alice.get("/").text          # ...and keeps asking until it's set
    r = alice.post("/welcome", data={"team": "  Baggy   Greens "})
    assert "Welcome to the league, Baggy Greens" in r.text
    bob.get(f"/join/{tokens['Bob']}")
    assert "already called" in bob.post("/welcome", data={"team": "baggy greens"}).text
    assert "need 2 to 40" in bob.post("/welcome", data={"team": "x"}).text
    bob.post("/welcome", data={"team": "Proteas Fan Club"})
    assert "Baggy Greens" in bob.get("/").text and "Proteas Fan Club" in bob.get("/").text
    state = alice.get("/api/draft").json()
    assert state["on_clock"]["name"] == "Alice" and state["me"] is not None
    assert state["on_clock"]["team"] == "Baggy Greens"

    r = bob.post("/api/draft/pick", json={"player_id": pool["Harmer"]})
    assert r.status_code == 400 and "Alice" in r.json()["error"]

    order = [("Alice", "Harmer"), ("Bob", "Starc"), ("Bob", "Carey"), ("Alice", "Rickelton"),
             ("Alice", "Mulder"), ("Bob", "Inglis"), ("Bob", "Lyon"), ("Alice", "Ackerman"),
             ("Alice", "Rabada"), ("Bob", "Green")]
    who = {"Alice": alice, "Bob": bob}
    for manager, player in order:
        r = who[manager].post("/api/draft/pick", json={"player_id": pool[player]})
        assert r.status_code == 200, (manager, player, r.json())
    assert alice.get("/api/draft").json()["status"] == "done"

    # Captain, then score the season match.
    me = alice.get("/api/draft").json()["me"]
    monkeypatch.setattr(config, "SEASON_START", date.today() + timedelta(days=30))  # captains still open
    r = alice.post(f"/team/{me}/captain", data={"player_id": pool["Harmer"]})
    assert "is your captain" in r.text
    monkeypatch.setattr(config, "SEASON_START", date(2026, 10, 1))
    r = client.post("/admin/upload", data={"kind": "season"}, files={"file": ("1525661.json", match)})
    assert "Scored 1 season Test" in r.text

    board = alice.get("/")
    assert board.status_code == 200 and "Alice" in board.text
    for path in ["/players", f"/players/{pool['Harmer']}", "/results", "/matches", "/results", f"/team/{me}",
                 "/draft", "/rules", "/admin/players"]:
        assert client.get(path).status_code == 200, path
    assert alice.get("/admin").status_code == 403
    assert "322" in client.get("/results").text
    assert client.get("/matches/1525661", follow_redirects=False).headers["location"] == "/results#m-1525661"
    r = alice.post(f"/team/{me}/name", data={"team": "Green & Gold"})
    assert "Team name saved" in r.text
    assert bob.post(f"/team/{me}/name", data={"team": "Hijacked"}).status_code == 403
    assert "/static/flags/za.svg" in client.get("/players").text


def test_site_is_not_indexable(client):
    r = client.get("/robots.txt")
    assert r.status_code == 200 and "Disallow: /" in r.text
    assert "noindex" in client.get("/").headers["x-robots-tag"]


def test_free_agent_swap_keeps_squad_size(client, conn):
    client.get("/admin/login?token=test-admin")
    for i, role in enumerate(["WK", "BAT", "BOWL", "AR", "BAT", "BOWL"]):
        conn.execute("INSERT INTO players(id, name, display_name, country, role) VALUES (?, ?, ?, 'Australia', ?)",
                     (f"p{i}", f"P{i}", f"P{i}", role))
    conn.execute("INSERT INTO managers(name, token, draft_slot, team_name) VALUES ('M', 'tok', 1, 'Team')")
    for i in range(5):
        conn.execute("INSERT INTO squads(player_id, manager_id) VALUES (?, 1)", (f"p{i}",))
    r = client.post("/admin/squads/add", data={"manager_id": 1, "player_id": "p5"}, follow_redirects=False)
    assert "already+has+5" in r.headers["location"]
    client.post("/admin/squads/release", data={"player_id": "p4"})
    r = client.post("/admin/squads/add", data={"manager_id": 1, "player_id": "p5"}, follow_redirects=False)
    assert "Player+added" in r.headers["location"]
    assert conn.execute("SELECT via FROM squads WHERE player_id = 'p5'").fetchone()[0] == "admin"
