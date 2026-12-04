"""Fetch Cricsheet data, build the player pool, and ingest season matches."""
from __future__ import annotations

import io
import re
import json
import urllib.request
import zipfile
from pathlib import Path
from typing import Iterable, Iterator

from . import config, db, squads
from .scoring import is_season_match, match_meta, score_match


def download(url: str = None) -> bytes:
    """Download a Cricsheet archive into memory (Vercel has no lasting disk)."""
    url = url or config.CRICSHEET_URL
    req = urllib.request.Request(url, headers={"User-Agent": "hexarad-xi-fantasy/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


# README.txt lines look like:
# 2026-10-27 - international - Test - male - 1525661 - South Africa vs Australia
README_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2}) - [^-]+ - (.+?) - (male|female) - (\d+) - (.*)$")


def _wanted_from_readme(z: zipfile.ZipFile, since: str | None, until: str | None) -> set[str] | None:
    """Use the archive's README to skip parsing matches outside the date window."""
    try:
        text = z.read("README.txt").decode("utf-8", "replace")
    except KeyError:
        return None
    wanted, seen = set(), 0
    for line in text.splitlines():
        m = README_LINE.match(line.strip())
        if not m:
            continue
        seen += 1
        day, mtype, gender, mid = m.group(1), m.group(2).strip(), m.group(3), m.group(4)
        if mtype == "Test" and gender == "male" and (not since or day >= since) and (not until or day <= until):
            wanted.add(mid)
    return wanted if seen else None  # unrecognised README: read everything


def iter_matches(source: bytes | Path, filename: str = "", since=None, until=None) -> Iterator[tuple[str, dict]]:
    """Yield (match_id, match) from a zip archive or a single JSON file.

    since/until (dates) let a big archive skip matches outside the window cheaply.
    """
    data = source.read_bytes() if isinstance(source, Path) else source
    name = filename or (source.name if isinstance(source, Path) else "")
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            wanted = _wanted_from_readme(z, since and since.isoformat(), until and until.isoformat())
            for member in z.namelist():
                if not member.endswith(".json"):
                    continue
                if wanted is not None and Path(member).stem not in wanted:
                    continue
                try:
                    yield Path(member).stem, json.loads(z.read(member))
                except (ValueError, KeyError):
                    continue
    else:
        match = json.loads(data)
        mid = Path(name).stem if name else match_id_from_info(match)
        yield mid, match


def pool_matches(data: bytes, filename: str = ""):
    return iter_matches(data, filename, since=config.POOL_HISTORY_FROM, until=config.SEASON_START)


def season_matches(data: bytes, filename: str = ""):
    return iter_matches(data, filename, since=config.SEASON_START, until=config.SEASON_END)


def match_id_from_info(match: dict) -> str:
    info = match["info"]
    return "upload-" + info["dates"][0] + "-" + "-".join(t.replace(" ", "") for t in info.get("teams", []))


def guess_role(stats: dict) -> str:
    tests = max(stats["tests"], 1)
    if stats["stumpings"] > 0 or (stats["balls"] == 0 and stats["catches"] / tests >= 2.5):
        return "WK"
    if stats["balls"] / tests >= 60 or stats.get("wickets", 0) / tests >= 1.5:
        return "AR" if stats["runs"] / tests >= 35 else "BOWL"
    return "BAT"


def add_history(conn, matches: Iterable[tuple[str, dict]]) -> dict:
    """Store per-player scores for pre-season Tests (POOL_HISTORY_FROM to SEASON_START).

    Re-adding a match replaces it, so files can be uploaded in any order or more than once.
    Call rebuild_pool() afterwards to refresh the player pool.
    """
    used = skipped = 0
    for mid, m in matches:
        info = m.get("info", {})
        first = (info.get("dates") or [""])[0]
        if (info.get("match_type") != "Test" or info.get("gender") != "male"
                or not (config.POOL_HISTORY_FROM.isoformat() <= first < config.SEASON_START.isoformat())
                or not any(t in config.NATIONS for t in info.get("teams", []))):
            skipped += 1
            continue
        rows = [pm for pm in score_match(m).values() if pm.team in config.NATIONS]
        with db.transaction(conn):
            conn.execute("DELETE FROM hist_scores WHERE match_id = ?", (mid,))
            for pm in rows:
                conn.execute(
                    "INSERT INTO hist_scores(match_id, player_id, name, team, start_date, total, runs, wickets, "
                    "balls, catches, stumpings) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (mid, pm.player_id, pm.name, pm.team, first, pm.total, sum(pm.runs), sum(pm.wickets),
                     pm.balls_bowled, pm.catches, pm.stumpings))
        used += 1
    return {"tests": used, "skipped": skipped}


def rebuild_pool(conn) -> dict:
    """Recompute every player's pre-season stats from hist_scores and add new players.

    Display names and roles the commissioner has confirmed are kept.
    """
    window = (config.POOL_HISTORY_FROM.isoformat(), config.SEASON_START.isoformat())
    agg = conn.execute(
        "SELECT player_id, COUNT(*) AS tests, SUM(total) AS points, SUM(runs) AS runs, SUM(wickets) AS wickets, "
        "SUM(balls) AS balls, SUM(catches) AS catches, SUM(stumpings) AS stumpings FROM hist_scores "
        "WHERE start_date >= ? AND start_date < ? GROUP BY player_id", window).fetchall()
    latest = {}
    for r in conn.execute("SELECT player_id, name, team FROM hist_scores WHERE start_date >= ? AND start_date < ? "
                          "ORDER BY start_date", window).fetchall():
        latest[r["player_id"]] = r  # last one wins = most recent Test
    added = updated = 0
    with db.transaction(conn):
        for a in agg:
            s = {k: int(a[k] or 0) for k in ("tests", "points", "runs", "wickets", "balls", "catches", "stumpings")}
            pid, name, team = a["player_id"], latest[a["player_id"]]["name"], latest[a["player_id"]]["team"]
            role = guess_role(s)
            if conn.execute("SELECT 1 FROM players WHERE id = ?", (pid,)).fetchone() is None \
                    and not squads.adopt(conn, pid, name, team):
                conn.execute(
                    "INSERT INTO players(id, name, display_name, country, role, hist_tests, hist_points, "
                    "hist_runs, hist_wickets) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (pid, name, name, team, role, s["tests"], s["points"], s["runs"], s["wickets"]))
                added += 1
            else:
                conn.execute(
                    "UPDATE players SET name = ?, country = ?, hist_tests = ?, hist_points = ?, hist_runs = ?, "
                    "hist_wickets = ?, role = CASE WHEN role_confirmed = 1 THEN role ELSE ? END WHERE id = ?",
                    (name, team, s["tests"], s["points"], s["runs"], s["wickets"], role, pid))
                updated += 1
        tests = conn.execute("SELECT COUNT(DISTINCT match_id) FROM hist_scores WHERE start_date >= ? AND start_date < ?",
                             window).fetchone()[0]
        db.log(conn, f"Player pool rebuilt from {tests} pre-season Tests: {added} players added, {updated} refreshed")
    return {"added": added, "updated": updated, "pool_tests": int(tests)}


def import_pool(conn, matches: Iterable[tuple[str, dict]]) -> dict:
    """Add pre-season Tests to the history, then rebuild the pool."""
    h = add_history(conn, matches)
    r = rebuild_pool(conn)
    return {"tests": h["tests"], "added": r["added"], "updated": r["updated"]}


def ingest_season(conn, matches: Iterable[tuple[str, dict]], *, force_ids: set[str] = frozenset()) -> dict:
    """Score every season Test found. Re-scoring an existing match replaces it."""
    done, new_players = [], []
    for mid, m in matches:
        if not is_season_match(m, config.SEASON_START, config.SEASON_END, config.NATIONS):
            continue
        meta = match_meta(m)
        scores = score_match(m)
        with db.transaction(conn):
            conn.execute("DELETE FROM matches WHERE id = ?", (mid,))
            conn.execute(
                "INSERT INTO matches(id, start_date, teams, venue, result, event) VALUES (?, ?, ?, ?, ?, ?)",
                (mid, meta["start_date"], " v ".join(meta["teams"]), meta["venue"], meta["result"],
                 meta["event"] + (f" ({_ordinal(meta['match_number'])} Test)" if meta["match_number"] else "")))
            for pm in scores.values():
                conn.execute(
                    "INSERT INTO match_scores(match_id, player_id, team, total, detail) VALUES (?, ?, ?, ?, ?)",
                    (mid, pm.player_id, pm.team, pm.total, json.dumps(pm.to_dict())))
                if pm.team in config.NATIONS and not conn.execute(
                        "SELECT 1 FROM players WHERE id = ?", (pm.player_id,)).fetchone() \
                        and not squads.adopt(conn, pm.player_id, pm.name, pm.team):
                    role = guess_role({"tests": 1, "stumpings": pm.stumpings, "balls": pm.balls_bowled,
                                       "catches": pm.catches, "runs": sum(pm.runs),
                                       "wickets": sum(pm.wickets)})
                    conn.execute("INSERT INTO players(id, name, display_name, country, role) VALUES (?, ?, ?, ?, ?)",
                                 (pm.player_id, pm.name, pm.name, pm.team, role))
                    new_players.append(f"{pm.name} ({pm.team})")
            db.log(conn, f"Scored {' v '.join(meta['teams'])} starting {meta['start_date']} ({meta['result']})")
        done.append(mid)
    if new_players:
        with db.transaction(conn):
            db.log(conn, "New players added to the pool (check roles): " + ", ".join(new_players))
    return {"matches": done, "new_players": new_players}


def _ordinal(n) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return str(n)
    return f"{n}{'tsnrhtdd'[(n // 10 % 10 != 1) * (n % 10 < 4) * n % 10::4]}"


def fetch_and_ingest(conn) -> dict:
    """Score new season Tests. Uses Cricsheet's small "recently added" archive,
    falling back to the full Test archive on the first run or if that fails."""
    sources = [config.CRICSHEET_URL]
    if db.get_setting(conn, "last_fetch"):
        sources.insert(0, config.CRICSHEET_RECENT_URL)
    errors = []
    for url in sources:
        try:
            data = download(url)
        except Exception as exc:
            errors.append(f"{url}: {exc}")
            continue
        result = ingest_season(conn, season_matches(data))
        with db.transaction(conn):
            db.set_setting(conn, "last_fetch", _now())
            db.log(conn, f"Cricsheet fetch from {url.rsplit('/', 1)[-1]}: {len(result['matches'])} season Test(s) scored")
        result["source"] = url
        return result
    raise RuntimeError("; ".join(errors))


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
