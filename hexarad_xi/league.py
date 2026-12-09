"""Season scores, best XIs and the leaderboard."""
from datetime import date

from . import config, db, squad_rules


def player_season(conn) -> dict[str, dict]:
    """Season totals for every player who has appeared in a scoring Test."""
    rows = conn.execute(
        "SELECT player_id, COUNT(*) AS tests, SUM(total) AS points FROM match_scores GROUP BY player_id"
    ).fetchall()
    out = {}
    for r in rows:
        divisor = max(r["tests"], config.MIN_DIVISOR)
        points = int(r["points"])  # Postgres returns SUM() as Decimal
        out[r["player_id"]] = {"tests": int(r["tests"]), "points": points,
                               "average": round(points / divisor, 1)}
    return out


def season_started(today: date | None = None) -> bool:
    return (today or date.today()) >= config.SEASON_START


def captain_locked(conn, today: date | None = None) -> bool:
    if db.get_setting(conn, "captain_lock_override") == "unlocked":
        return False
    return season_started(today)


def late_join_stats(conn, manager_id) -> dict[str, dict]:
    """Season stats for players a team picked up after the draft, counting only Tests that
    start after the day they joined (UTC), so a pickup mid-Test or mid-season gains nothing
    from before it."""
    rows = conn.execute(
        "SELECT s.player_id, COUNT(ms.match_id) AS tests, COALESCE(SUM(ms.total), 0) AS points "
        "FROM squads s JOIN match_scores ms ON ms.player_id = s.player_id "
        "JOIN matches mt ON mt.id = ms.match_id "
        "WHERE s.manager_id = ? AND s.via <> 'draft' AND mt.start_date > substr(s.added_at, 1, 10) "
        "GROUP BY s.player_id", (manager_id,)).fetchall()
    return {r["player_id"]: {"tests": int(r["tests"]), "points": int(r["points"]),
                             "average": round(int(r["points"]) / max(int(r["tests"]), config.MIN_DIVISOR), 1)}
            for r in rows}


def leaderboard(conn) -> list[dict]:
    season = player_season(conn)
    managers = conn.execute("SELECT * FROM managers ORDER BY draft_slot, id").fetchall()
    table = []
    for m in managers:
        rows = conn.execute(
            "SELECT p.*, s.via, s.added_at FROM squads s JOIN players p ON p.id = s.player_id "
            "WHERE s.manager_id = ? ORDER BY p.display_name", (m["id"],)).fetchall()
        late = late_join_stats(conn, m["id"])
        squad = []
        for p in rows:
            if p["via"] == "draft":
                s = season.get(p["id"], {"tests": 0, "points": 0, "average": 0.0})
                joined = None
            else:
                # Picked up after the draft: only Tests starting after the day they joined count.
                s = late.get(p["id"], {"tests": 0, "points": 0, "average": 0.0})
                joined = p["added_at"][:10]
            is_captain = p["id"] == m["captain_id"]
            score = s["average"] * (config.CAPTAIN_MULTIPLIER if is_captain else 1)
            squad.append({**dict(p), **s, "captain": is_captain, "score": round(score, 1), "joined": joined})
        xi = squad_rules.best_xi(squad)
        xi_ids = {p["id"] for p in xi}
        for p in squad:
            p["counting"] = p["id"] in xi_ids
        squad.sort(key=lambda p: (not p["counting"], -p["score"], p["display_name"]))
        table.append({
            "manager": dict(m),
            "total": round(sum(p["score"] for p in xi), 1),
            "squad": squad,
            "squad_ok": squad_rules.valid_xi([p["role"] for p in squad]) if squad else False,
        })
    table.sort(key=lambda t: -t["total"])
    for i, t in enumerate(table, 1):
        t["rank"] = i
    return table


def owners(conn) -> dict[str, str]:
    rows = conn.execute("SELECT s.player_id, m.name, m.team_name FROM squads s "
                        "JOIN managers m ON m.id = s.manager_id").fetchall()
    return {r["player_id"]: r["team_name"] or r["name"] for r in rows}
