"""Build minimal Cricsheet-format matches from a compact scorecard, for tests.

Each batting entry: (batter, runs, kind, bowler, fielder)
kind: "c", "b", "lbw", "st", "ro", "cb", "sub", "hw", or "no" (not out).
"""
import hashlib

KINDS = {"c": "caught", "b": "bowled", "lbw": "lbw", "st": "stumped", "ro": "run out",
         "cb": "caught and bowled", "sub": "caught", "hw": "hit wicket"}


def person_id(name: str) -> str:
    return hashlib.md5(name.encode()).hexdigest()[:8]


def build_match(teams, xis, innings, *, date="2026-10-27", winner=None, by=None,
                potm=(), venue="Newlands", result=None):
    deliveries_by_innings = []
    for bat_team, card in innings:
        bowl_team = teams[1] if bat_team == teams[0] else teams[0]
        default_bowler = next(b for _, _, _, b, _ in card if b) if any(b for *_, b, _ in card) else xis[bowl_team][-1]
        deliveries = []
        names = [c[0] for c in card]
        for i, (bat, runs, kind, bowler, fielder) in enumerate(card):
            partner = names[i + 1] if i + 1 < len(names) else names[max(0, i - 1)]
            d = {"batter": bat, "bowler": bowler or default_bowler, "non_striker": partner,
                 "runs": {"batter": runs, "extras": 0, "total": runs}}
            if kind != "no":
                w = {"player_out": bat, "kind": KINDS[kind]}
                if kind in ("c", "st", "ro"):
                    w["fielders"] = [{"name": fielder}]
                elif kind == "sub":
                    w["fielders"] = [{"name": fielder, "substitute": True}]
                d["wickets"] = [w]
            deliveries.append(d)
        overs = [{"over": i // 6, "deliveries": deliveries[i:i + 6]} for i in range(0, len(deliveries), 6)]
        deliveries_by_innings.append({"team": bat_team, "overs": overs})

    all_names = {n for xi in xis.values() for n in xi}
    for _, card in innings:
        for row in card:
            for n in (row[0], row[3], row[4]):
                if n:
                    all_names.add(n)
    outcome = {}
    if winner:
        outcome = {"winner": winner, "by": by or {}}
    elif result:
        outcome = {"result": result}
    return {
        "meta": {"data_version": "1.1.0"},
        "info": {
            "match_type": "Test", "gender": "male", "dates": [date], "teams": list(teams),
            "venue": venue, "outcome": outcome, "player_of_match": list(potm),
            "players": {t: list(xi) for t, xi in xis.items()},
            "registry": {"people": {n: person_id(n) for n in sorted(all_names)}},
            "event": {"name": "Test series", "match_number": 3},
        },
        "innings": deliveries_by_innings,
    }


SA = ["Markram", "Ackerman", "Bedingham", "Bavuma", "Breetzke", "Rickelton", "Mulder",
      "Jansen", "Harmer", "Coetzee", "Rabada"]
AUS = ["Renshaw", "Head", "Labuschagne", "Green", "Inglis", "Carey", "Connolly",
       "Cummins", "Starc", "Lyon", "Hazlewood"]


def cape_town_2026():
    """South Africa v Australia, 3rd Test, Newlands, 27-31 Oct 2026 (from the scorecard)."""
    sa1 = [("Markram", 78, "c", "Hazlewood", "Starc"), ("Ackerman", 95, "st", "Lyon", "Carey"),
           ("Bedingham", 50, "c", "Starc", "Hazlewood"), ("Bavuma", 0, "b", "Lyon", None),
           ("Breetzke", 2, "lbw", "Connolly", None), ("Rickelton", 42, "lbw", "Starc", None),
           ("Mulder", 0, "c", "Starc", "Carey"), ("Jansen", 52, "b", "Starc", None),
           ("Harmer", 0, "no", None, None), ("Coetzee", 0, "b", "Starc", None),
           ("Rabada", 0, "lbw", "Starc", None)]
    aus1 = [("Renshaw", 74, "c", "Jansen", "Rickelton"), ("Head", 41, "b", "Harmer", None),
            ("Labuschagne", 0, "c", "Harmer", "Markram"), ("Green", 65, "c", "Jansen", "Harmer"),
            ("Inglis", 102, "c", "Harmer", "Rickelton"), ("Carey", 80, "c", "Harmer", "Markram"),
            ("Connolly", 29, "cb", "Jansen", None), ("Cummins", 0, "lbw", "Rabada", None),
            ("Starc", 11, "c", "Coetzee", "Rickelton"), ("Lyon", 1, "c", "Mulder", "Harmer"),
            ("Hazlewood", 4, "no", None, None)]
    sa2 = [("Markram", 1, "c", "Starc", "Head"), ("Ackerman", 62, "c", "Starc", "Green"),
           ("Bedingham", 11, "c", "Hazlewood", "Lyon"), ("Bavuma", 35, "b", "Lyon", None),
           ("Breetzke", 43, "c", "Cummins", "Starc"), ("Rickelton", 101, "ro", None, "Inglis"),
           ("Mulder", 115, "c", "Cummins", "Starc"), ("Jansen", 0, "c", "Starc", "Lyon"),
           ("Harmer", 1, "b", "Lyon", None), ("Coetzee", 1, "ro", None, "Labuschagne"),
           ("Rabada", 2, "no", None, None)]
    aus2 = [("Head", 14, "c", "Rabada", "Jansen"), ("Renshaw", 0, "c", "Rabada", "Rickelton"),
            ("Labuschagne", 4, "lbw", "Rabada", None), ("Green", 27, "b", "Harmer", None),
            ("Inglis", 4, "ro", None, "Ackerman"), ("Carey", 2, "c", "Harmer", "Jansen"),
            ("Connolly", 0, "c", "Harmer", "Rickelton"), ("Starc", 0, "sub", "Harmer", "Bosch"),
            ("Cummins", 11, "lbw", "Harmer", None), ("Lyon", 33, "no", None, None),
            ("Hazlewood", 0, "b", "Harmer", None)]
    return build_match(("South Africa", "Australia"), {"South Africa": SA, "Australia": AUS},
                       [("South Africa", sa1), ("Australia", aus1), ("South Africa", sa2), ("Australia", aus2)],
                       winner="South Africa", by={"runs": 176}, potm=["Harmer"])
