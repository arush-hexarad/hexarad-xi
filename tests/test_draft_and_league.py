import secrets

import pytest

from hexarad_xi import config, draft, league, squad_rules
from hexarad_xi.cricsheet import guess_role, import_pool, ingest_season
from tests.cricsheet_builder import cape_town_2026, person_id


def add_players(conn, spec):
    """spec: list of (name, role)"""
    for name, role in spec:
        conn.execute("INSERT INTO players(id, name, display_name, country, role) VALUES (?, ?, ?, 'Australia', ?)",
                     (name, name, name, role))


def add_managers(conn, n):
    for i in range(n):
        conn.execute("INSERT INTO managers(name, token, draft_slot) VALUES (?, ?, ?)",
                     (f"M{i+1}", secrets.token_hex(4), i + 1))


def test_snake_order():
    order = ["A", "B", "C", "D"]
    seq = [draft.manager_for_pick(order, n)[0] for n in range(1, 13)]
    assert seq == list("ABCDDCBAABCD")


def test_shortfall_rules():
    assert squad_rules.shortfall([]) == 9
    assert squad_rules.shortfall(["WK"] + ["BAT"] * 4 + ["BOWL"] * 4) == 0
    assert squad_rules.shortfall(["WK"] + ["AR"] * 8) == 0
    assert squad_rules.shortfall(["WK", "WK"] + ["BAT"] * 3 + ["BOWL"] * 4) == 0  # 2nd keeper bats
    assert not squad_rules.can_add(["BAT"] * 8, "BAT")      # 9 BAT leaves 4 slots for 5 needed
    assert squad_rules.can_add(["BAT"] * 8, "BOWL")


def test_best_xi_respects_roles():
    squad = ([{"role": "BAT", "score": 100}] * 8 + [{"role": "WK", "score": 1}] +
             [{"role": "BOWL", "score": 2}] * 4)
    xi = squad_rules.best_xi(squad)
    roles = [p["role"] for p in xi]
    assert roles.count("WK") == 1 and roles.count("BOWL") == 4 and roles.count("BAT") == 6


def test_full_draft_flow(conn, monkeypatch):
    monkeypatch.setattr(config, "SQUAD_SIZE", 13)
    add_managers(conn, 2)
    add_players(conn, [(f"bat{i}", "BAT") for i in range(12)] + [(f"wk{i}", "WK") for i in range(3)]
                + [(f"bowl{i}", "BOWL") for i in range(12)])
    draft.start(conn)
    m1, m2 = draft.managers_in_order(conn)
    with pytest.raises(draft.DraftError):
        draft.make_pick(conn, "bat0", by_manager_id=m2["id"])  # not their turn
    draft.make_pick(conn, "bat0", by_manager_id=m1["id"])
    with pytest.raises(draft.DraftError):
        draft.make_pick(conn, "bat0", by_manager_id=m2["id"])  # already taken
    draft.undo_last(conn)
    # Fill both squads legally: each needs 1 WK, 4 BAT, 4 BOWL + 4 more.
    plan = {m1["id"]: ["wk0"] + [f"bat{i}" for i in range(6)] + [f"bowl{i}" for i in range(6)],
            m2["id"]: ["wk1"] + [f"bat{i}" for i in range(6, 12)] + [f"bowl{i}" for i in range(6, 12)]}
    while draft.status(conn) == "live":
        m, _, _ = draft.on_the_clock(conn)
        draft.make_pick(conn, plan[m["id"]].pop(0), by_manager_id=m["id"])
    assert draft.status(conn) == "done"
    assert conn.execute("SELECT COUNT(*) FROM squads").fetchone()[0] == 26


def test_role_guard_blocks_illegal_pick(conn):
    add_managers(conn, 2)
    add_players(conn, [(f"bat{i}", "BAT") for i in range(20)] + [(f"bowl{i}", "BOWL") for i in range(10)]
                + [("wk0", "WK"), ("wk1", "WK")])
    draft.start(conn)
    taken = 0
    with pytest.raises(draft.DraftError, match="minimums"):
        while True:
            m, _, _ = draft.on_the_clock(conn)
            draft.make_pick(conn, f"bat{taken}", by_manager_id=m["id"], admin=True)
            taken += 1


def test_ingest_and_per_test_average(conn, monkeypatch):
    from datetime import date
    monkeypatch.setattr(config, "SEASON_START", date(2026, 10, 1))
    monkeypatch.setattr(config, "SEASON_END", date(2027, 3, 10))
    r = ingest_season(conn, [("ct", cape_town_2026())])
    assert r["matches"] == ["ct"]
    assert len(r["new_players"]) == 22  # every player auto-added to the pool
    season = league.player_season(conn)
    harmer = season[person_id("Harmer")]
    assert harmer["tests"] == 1 and harmer["points"] == 322
    assert harmer["average"] == round(322 / 3, 1)  # min divisor of 3
    # Re-ingesting replaces rather than duplicates.
    ingest_season(conn, [("ct", cape_town_2026())])
    assert league.player_season(conn)[person_id("Harmer")]["tests"] == 1


def test_pool_import_uses_history_window(conn, monkeypatch):
    from datetime import date
    monkeypatch.setattr(config, "POOL_HISTORY_FROM", date(2026, 1, 1))
    monkeypatch.setattr(config, "SEASON_START", date(2026, 12, 1))
    r = import_pool(conn, [("ct", cape_town_2026())])
    assert r == {"tests": 1, "added": 22, "updated": 0}
    roles = {row["display_name"]: row["role"] for row in conn.execute("SELECT * FROM players")}
    assert roles["Carey"] == "WK"          # has a stumping
    assert roles["Starc"] == "BOWL"


def test_guess_role():
    base = {"tests": 10, "stumpings": 0, "balls": 0, "catches": 5, "runs": 400}
    assert guess_role(base) == "BAT"
    assert guess_role({**base, "stumpings": 2}) == "WK"
    assert guess_role({**base, "balls": 2000, "runs": 150}) == "BOWL"
    assert guess_role({**base, "balls": 1500, "runs": 400}) == "AR"


def test_captain_multiplier_and_leaderboard(conn, monkeypatch):
    from datetime import date
    monkeypatch.setattr(config, "SEASON_START", date(2026, 10, 1))
    ingest_season(conn, [("ct", cape_town_2026())])
    add_managers(conn, 1)
    mid = conn.execute("SELECT id FROM managers").fetchone()[0]
    for name in ["Harmer", "Starc", "Carey", "Rickelton", "Ackerman", "Mulder", "Inglis", "Markram",
                 "Lyon", "Rabada", "Jansen", "Green", "Cummins"]:
        conn.execute("INSERT INTO squads(player_id, manager_id) VALUES (?, ?)", (person_id(name), mid))
    conn.execute("UPDATE players SET role = 'BOWL' WHERE display_name IN ('Harmer','Starc','Lyon','Rabada','Cummins')")
    conn.execute("UPDATE players SET role = 'WK' WHERE display_name IN ('Carey','Rickelton')")
    conn.execute("UPDATE players SET role = 'AR' WHERE display_name IN ('Mulder','Jansen','Green')")
    conn.execute("UPDATE players SET role = 'BAT' WHERE display_name IN ('Ackerman','Inglis','Markram')")
    conn.execute("UPDATE managers SET captain_id = ?", (person_id("Harmer"),))
    t = league.leaderboard(conn)[0]
    harmer = next(p for p in t["squad"] if p["display_name"] == "Harmer")
    assert harmer["captain"] and harmer["score"] == round(round(322 / 3, 1) * 1.5, 1)
    assert sum(p["counting"] for p in t["squad"]) == 11


def test_commissioner_can_override_when_no_legal_pick(conn, monkeypatch):
    for k, v in {"SQUAD_SIZE": 2, "MIN_WK": 0, "MIN_BAT": 0, "MIN_BOWL": 1}.items():
        monkeypatch.setattr(config, k, v)
    add_managers(conn, 2)
    add_players(conn, [(f"bat{i}", "BAT") for i in range(4)] + [("bowl0", "BOWL")])
    draft.start(conn)
    m1, m2 = [m["id"] for m in draft.managers_in_order(conn)]
    draft.make_pick(conn, "bat0", by_manager_id=m1)
    draft.make_pick(conn, "bowl0", by_manager_id=m2)   # the last bowler goes
    draft.make_pick(conn, "bat1", by_manager_id=m2)
    # M1 still needs a bowler but none are left: managers are blocked, the commissioner is not.
    with pytest.raises(draft.DraftError, match="minimums"):
        draft.make_pick(conn, "bat2", by_manager_id=m1)
    draft.make_pick(conn, "bat2", admin=True)
    assert draft.status(conn) == "done"


def test_country_abbreviations():
    assert config.country_abbr("South Africa") == "RSA"
    assert config.country_abbr("New Zealand") == "NZ"
    assert config.country_abbr("United Arab Emirates") == "UAE"
    from hexarad_xi.main import flag
    assert "RSA" in str(flag("South Africa")) or "za.svg" in str(flag("South Africa"))
    assert ">WI<" in str(flag("West Indies"))


def test_free_agent_only_scores_from_tests_after_joining(conn):
    from tests.cricsheet_builder import build_match
    aus = ["Drafted"] + [f"A{i}" for i in range(9)] + ["Pickup"]
    nz = [f"N{i}" for i in range(11)]
    card = [("N0", 0, "b", "Pickup", None), ("N1", 0, "b", "Drafted", None)]
    t1 = build_match(("Australia", "New Zealand"), {"Australia": aus, "New Zealand": nz},
                     [("New Zealand", card)], date="2026-12-10", result="draw")
    t2 = build_match(("Australia", "New Zealand"), {"Australia": aus, "New Zealand": nz},
                     [("New Zealand", card)], date="2026-12-20", result="draw")
    t2["info"]["event"]["match_number"] = 2
    ingest_season(conn, [("t1", t1), ("t2", t2)])
    add_managers(conn, 1)
    conn.execute("INSERT INTO squads(player_id, manager_id, via) VALUES (?, 1, 'draft')", (person_id("Drafted"),))
    # Picked up on day 3 of the first Test: only the second Test should count.
    conn.execute("INSERT INTO squads(player_id, manager_id, via, added_at) VALUES (?, 1, 'admin', '2026-12-12 09:00:00')",
                 (person_id("Pickup"),))
    squad = {p["name"]: p for p in league.leaderboard(conn)[0]["squad"]}
    assert squad["Drafted"]["tests"] == 2 and squad["Drafted"]["joined"] is None
    assert squad["Pickup"]["tests"] == 1 and squad["Pickup"]["joined"] == "2026-12-12"
    assert squad["Pickup"]["points"] == squad["Drafted"]["points"] // 2  # same per-Test haul, half the Tests
    # The player's own season record is unchanged.
    assert league.player_season(conn)[person_id("Pickup")]["tests"] == 2
