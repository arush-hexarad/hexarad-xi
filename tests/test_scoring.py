from hexarad_xi.scoring import milestone_bonus, score_match
from tests.cricsheet_builder import build_match, cape_town_2026, person_id

# Hand-checked against the Cape Town scorecard (Oct 2026).
EXPECTED = {
    "Harmer": 322, "Starc": 260, "Rickelton": 218, "Ackerman": 194, "Mulder": 165,
    "Jansen": 151, "Inglis": 148, "Lyon": 145, "Carey": 112, "Markram": 110,
    "Green": 110, "Rabada": 97, "Renshaw": 79, "Bedingham": 76, "Head": 63,
    "Hazlewood": 52, "Cummins": 51, "Breetzke": 50, "Connolly": 49, "Bavuma": 35,
    "Coetzee": 26, "Labuschagne": 11,
}


def by_name(scores):
    return {p.name: p for p in scores.values()}


def test_cape_town_totals():
    scores = by_name(score_match(cape_town_2026()))
    assert {n: p.total for n, p in scores.items() if n in EXPECTED} == EXPECTED


def test_harmer_breakdown():
    h = by_name(score_match(cape_town_2026()))["Harmer"]
    assert h.points == {"batting": 1, "milestones": 0, "duck": 0, "wickets": 200,
                        "bowled_lbw": 20, "hauls": 60, "fielding": 16, "match": 25}
    assert h.wickets == [4, 6]


def test_substitute_catch_scores_nothing():
    scores = by_name(score_match(cape_town_2026()))
    assert "Bosch" not in scores or scores["Bosch"].total == 0
    assert scores["Harmer"].notes  # flagged for the commissioner


def test_milestones_replace_each_other():
    assert [milestone_bonus(r) for r in (49, 50, 99, 100, 149, 150, 199, 200, 300)] == \
        [0, 10, 10, 30, 30, 40, 40, 60, 60]


def test_duck_only_for_top_seven_and_dismissed():
    scores = by_name(score_match(cape_town_2026()))
    assert scores["Cummins"].points["duck"] == 0      # out for 0 at No. 8
    assert scores["Harmer"].points["duck"] == 0       # 0 not out
    assert scores["Labuschagne"].points["duck"] == -5  # out for 0 at No. 3


def test_assisted_run_out_and_draw():
    a = ["A1", "A2"]
    b = ["B1", "B2", "B3"]
    m = build_match(("A", "B"), {"A": a, "B": b}, [("A", [("A1", 10, "no", None, None), ("A2", 5, "b", "B1", None)])],
                    result="draw")
    m["innings"][0]["overs"][0]["deliveries"][0]["wickets"] = [
        {"player_out": "A1", "kind": "run out", "fielders": [{"name": "B2"}, {"name": "B3"}]}]
    s = by_name(score_match(m))
    assert s["B2"].points["fielding"] == 6 and s["B3"].points["fielding"] == 6
    assert all(p.points["match"] == 0 for p in s.values())
    assert s["A1"].player_id == person_id("A1")
