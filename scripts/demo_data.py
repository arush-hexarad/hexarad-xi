"""Fill a throwaway database with synthetic players and Tests so you can click around.

    DATA_DIR=/tmp/hxi-demo python -m scripts.demo_data

Players are fictional ("AUS Bat 1" etc.). Never point this at the real league's DATA_DIR.
"""
import random
import secrets
from datetime import date, timedelta

from hexarad_xi import config, cricsheet, db, draft
from tests.cricsheet_builder import build_match

random.seed(7)
NATIONS = config.NATIONS
SQUADS = {n: [f"{config.country_abbr(n)} {r} {i}" for r, k in (("Bat", 6), ("Keep", 1), ("AllR", 1), ("Bowl", 5)) for i in range(1, k + 1)]
          for n in NATIONS}


def innings_card(bat_xi, bowlers, fielders):
    card = []
    for i, b in enumerate(bat_xi):
        top = i < 7
        runs = int(random.expovariate(1 / (38 if top else 12)))
        if i == 10:
            card.append((b, runs, "no", None, None))
            continue
        kind = random.choice(["c", "c", "c", "b", "lbw", "c", "st" if random.random() < .1 else "c"])
        bowler = random.choice(bowlers)
        fielder = random.choice(fielders) if kind in ("c", "st") else None
        if kind == "st":
            fielder = [f for f in fielders if "Keep" in f][0]
        card.append((b, runs, kind, bowler, fielder))
    return card


def fake_test(a, b, start):
    def xi(n):
        sq = SQUADS[n]
        return sq[:8] + random.sample(sq[8:], 3)
    xa, xb = xi(a), xi(b)
    bowl_a = [p for p in xa if "Bowl" in p or "AllR" in p]
    bowl_b = [p for p in xb if "Bowl" in p or "AllR" in p]
    inns = [(a, innings_card(xa, bowl_b, xb)), (b, innings_card(xb, bowl_a, xa)),
            (a, innings_card(xa, bowl_b, xb)), (b, innings_card(xb, bowl_a, xa))]
    winner = random.choice([a, b, None])
    potm = [random.choice(xa + xb)]
    return build_match((a, b), {a: xa, b: xb}, inns, date=start.isoformat(), winner=winner,
                       by={"runs": random.randint(20, 250)} if winner else None, potm=potm,
                       result=None if winner else "draw", venue="Demo Oval")


def main():
    conn = db.connect()
    history, season = [], []
    d = config.POOL_HISTORY_FROM
    i = 0
    while d < config.SEASON_START:
        a, b = random.sample(NATIONS, 2)
        history.append((f"hist{i}", fake_test(a, b, d)))
        d += timedelta(days=9)
        i += 1
    cricsheet.import_pool(conn, history)
    names = {"Alex": "Nightwatchmen", "Sam": "Silly Point", "Jordan": "Third Man Walking", "Priya": "Leg Before Wicket"}
    for n, team in names.items():
        conn.execute("INSERT INTO managers(name, token, team_name) VALUES (?, ?, ?) ON CONFLICT(name) DO NOTHING",
                     (n, secrets.token_urlsafe(8), team))
    draft.set_order(conn, [r["id"] for r in conn.execute("SELECT id FROM managers ORDER BY id")])
    conn.execute("UPDATE players SET role = 'WK', role_confirmed = 1 WHERE name LIKE '%Keep%'")
    conn.execute("UPDATE players SET role = 'AR', role_confirmed = 1 WHERE name LIKE '%AllR%'")
    conn.execute("UPDATE players SET role = 'BOWL', role_confirmed = 1 WHERE name LIKE '%Bowl%'")
    conn.execute("UPDATE players SET role = 'BAT', role_confirmed = 1 WHERE name LIKE '%Bat%'")
    draft.start(conn)
    stop_after = int(__import__("os").environ.get("DEMO_PICKS", "30"))
    while draft.status(conn) == "live" and draft.next_pick_no(conn) <= stop_after:
        m, _, _ = draft.on_the_clock(conn)
        roles = draft.squad_roles(conn, m["id"])
        before = draft.next_pick_no(conn)
        for p in conn.execute("SELECT * FROM players WHERE in_pool = 1 AND id NOT IN (SELECT player_id FROM squads) "
                              "ORDER BY hist_points * 1.0 / (CASE WHEN hist_tests > 1 THEN hist_tests ELSE 1 END) DESC").fetchall():
            from hexarad_xi import squad_rules
            if squad_rules.can_add(roles, p["role"]):
                draft.make_pick(conn, p["id"], by_manager_id=m["id"])
                break
        if draft.next_pick_no(conn) == before:
            print("No legal pick left for", m["name"]); break
    if draft.status(conn) == "done":
        d = config.SEASON_START + timedelta(days=8)
        for j, (a, b) in enumerate([("Australia", "New Zealand"), ("South Africa", "England")] * 2):
            season.append((f"season{j}", fake_test(a, b, d)))
            d += timedelta(days=8)
        cricsheet.ingest_season(conn, season)
    print("Admin token:", db.get_setting(conn, "generated_admin_token") or config.ADMIN_TOKEN)
    for r in conn.execute("SELECT name, token FROM managers"):
        print(f"{r['name']}: /join/{r['token']}")


if __name__ == "__main__":
    main()
