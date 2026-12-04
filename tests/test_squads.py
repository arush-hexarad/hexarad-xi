from hexarad_xi import squads
from hexarad_xi.cricsheet import ingest_season
from tests.cricsheet_builder import build_match, person_id


def add(conn, pid, name, country, role="BAT", display=None):
    conn.execute("INSERT INTO players(id, name, display_name, country, role) VALUES (?, ?, ?, ?, ?)",
                 (pid, name, display or name, country, role))


def test_default_squads_parse():
    entries, problems = squads.parse(squads.DEFAULT_SQUADS)
    assert not problems
    assert len(entries) == 15 + 16 + 13 + 16
    assert ("South Africa", "Lhuan-dré Pretorius", "BAT") in entries


def test_parse_flags_bad_lines():
    _, problems = squads.parse("Joe Root\n[Pakistan]\nX\n[England]\nY | KEEPER")
    assert len(problems) == 4


def test_apply_matches_adds_and_flags(conn):
    add(conn, "root", "JE Root", "England")
    add(conn, "smithj", "JL Smith", "England", "WK")
    add(conn, "smiths", "SPD Smith", "Australia")
    add(conn, "mulder", "PWA Mulder", "South Africa", "AR")
    add(conn, "dpret", "D Pretorius", "South Africa")
    add(conn, "lpret", "L Pretorius", "South Africa")
    add(conn, "brook", "HC Brook", "England", display="Harry Brook")
    add(conn, "foakes", "BT Foakes", "England", "WK")
    text = """[England]
Joe Root | BAT
Jamie Smith | WK
Harry Brook
Sonny Baker | BOWL
[Australia]
Steve Smith
[South Africa]
Wiaan Mulder | AR
Lhuan-dré Pretorius
"""
    r = squads.apply(conn, text)
    assert r["added"] == ["Sonny Baker (England, BOWL)"]
    assert r["loose"] == ["Wiaan Mulder = PWA Mulder"]
    assert not r["unresolved"]
    assert "JE Root → Joe Root" in r["renamed"] and "L Pretorius → Lhuan-dré Pretorius" in r["renamed"]
    assert not any("Brook" in x for x in r["renamed"])  # already renamed by the commissioner
    assert r["not_listed"] == ["BT Foakes (England)", "D Pretorius (South Africa)"]
    baker = conn.execute("SELECT * FROM players WHERE display_name = 'Sonny Baker'").fetchone()
    assert baker["id"].startswith("manual-") and baker["role"] == "BOWL" and baker["in_pool"] == 1
    # Running again changes nothing.
    again = squads.apply(conn, text)
    assert not again["added"] and not again["renamed"]
    assert conn.execute("SELECT COUNT(*) FROM players").fetchone()[0] == 9


def test_ambiguous_surname_is_not_guessed(conn):
    add(conn, "a", "JL Smith", "England")
    add(conn, "b", "JC Smith", "England")
    r = squads.apply(conn, "[England]\nJamie Smith\nTom Smith")
    assert len(r["unresolved"]) == 2 and not r["added"]


def test_manual_player_linked_when_they_play(conn):
    squads.apply(conn, "[England]\nSonny Baker | BOWL")
    manual = conn.execute("SELECT id FROM players").fetchone()["id"]
    conn.execute("INSERT INTO managers(name, token, draft_slot, captain_id) VALUES ('M', 't', 1, ?)", (manual,))
    conn.execute("INSERT INTO picks(pick_no, manager_id, player_id, made_by) VALUES (1, 1, ?, 'manager')", (manual,))
    conn.execute("INSERT INTO squads(player_id, manager_id) VALUES (?, 1)", (manual,))
    eng = ["Z Crawley", "S Baker"] + [f"Eng{i}" for i in range(9)]
    rsa = [f"Rsa{i}" for i in range(11)]
    m = build_match(("England", "South Africa"), {"England": eng, "South Africa": rsa},
                    [("South Africa", [("Rsa0", 5, "b", "S Baker", None)])], date="2026-12-17")
    ingest_season(conn, [("x1", m)])
    pid = person_id("S Baker")
    p = conn.execute("SELECT * FROM players WHERE id = ?", (pid,)).fetchone()
    assert p["display_name"] == "Sonny Baker" and p["role"] == "BOWL" and p["name"] == "S Baker"
    assert conn.execute("SELECT COUNT(*) FROM players WHERE id = ?", (manual,)).fetchone()[0] == 0
    assert conn.execute("SELECT player_id FROM picks").fetchone()[0] == pid
    assert conn.execute("SELECT player_id FROM squads").fetchone()[0] == pid
    assert conn.execute("SELECT captain_id FROM managers").fetchone()[0] == pid
    # Crawley wasn't added manually, so he comes in as a new Cricsheet player.
    assert conn.execute("SELECT 1 FROM players WHERE id = ?", (person_id("Z Crawley"),)).fetchone()
