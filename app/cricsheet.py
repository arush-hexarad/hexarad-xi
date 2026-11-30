"""Fetch Cricsheet data, build the player pool, and ingest season matches."""
from __future__ import annotations

import io
import json
import urllib.request
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Iterator

from . import config, db
from .scoring import is_season_match, match_meta, score_match


def download(url: str = None, dest: Path = None) -> Path:
    url = url or config.CRICSHEET_URL
    dest = dest or (config.DATA_DIR / "cricsheet_tests.zip")
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "hexarad-xi-fantasy/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest.with_suffix(".tmp"), "wb") as f:
        while chunk := r.read(1 << 16):
            f.write(chunk)
    dest.with_suffix(".tmp").replace(dest)
    return dest


def iter_matches(source: bytes | Path, filename: str = "") -> Iterator[tuple[str, dict]]:
    """Yield (match_id, match) from a zip archive or a single JSON file."""
    data = source.read_bytes() if isinstance(source, Path) else source
    name = filename or (source.name if isinstance(source, Path) else "")
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for member in z.namelist():
                if member.endswith(".json"):
                    try:
                        yield Path(member).stem, json.loads(z.read(member))
                    except (ValueError, KeyError):
                        continue
    else:
        match = json.loads(data)
        mid = Path(name).stem if name else match_id_from_info(match)
        yield mid, match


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


def _empty_stats():
    return {"tests": 0, "points": 0, "runs": 0, "wickets": 0, "balls": 0, "catches": 0,
            "stumpings": 0, "name": "", "country": "", "last_date": ""}


def _accumulate(stats, pm, date_str):
    s = stats[pm.player_id]
    s["tests"] += 1
    s["points"] += pm.total
    s["runs"] += sum(pm.runs)
    s["wickets"] += sum(pm.wickets)
    s["balls"] += pm.balls_bowled
    s["catches"] += pm.catches
    s["stumpings"] += pm.stumpings
    if date_str >= s["last_date"]:
        s["last_date"] = date_str
        s["name"] = pm.name
        s["country"] = pm.team


def import_pool(conn, matches: Iterable[tuple[str, dict]]) -> dict:
    """Build/refresh the player pool from Tests between POOL_HISTORY_FROM and SEASON_START.

    Existing display names and confirmed roles are kept; only stats and guesses refresh.
    """
    stats = defaultdict(_empty_stats)
    used = 0
    for _, m in matches:
        info = m.get("info", {})
        if info.get("match_type") != "Test" or info.get("gender") != "male":
            continue
        first = (info.get("dates") or [""])[0]
        if not (config.POOL_HISTORY_FROM.isoformat() <= first < config.SEASON_START.isoformat()):
            continue
        if not any(t in config.NATIONS for t in info.get("teams", [])):
            continue
        used += 1
        for pm in score_match(m).values():
            if pm.team in config.NATIONS:
                _accumulate(stats, pm, first)

    added = updated = 0
    with db.transaction(conn):
        for pid, s in stats.items():
            row = conn.execute("SELECT * FROM players WHERE id = ?", (pid,)).fetchone()
            role = guess_role(s)
            if row is None:
                conn.execute(
                    "INSERT INTO players(id, name, display_name, country, role, hist_tests, hist_points, "
                    "hist_runs, hist_wickets) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (pid, s["name"], s["name"], s["country"], role, s["tests"], s["points"], s["runs"], s["wickets"]))
                added += 1
            else:
                conn.execute(
                    "UPDATE players SET name = ?, country = ?, hist_tests = ?, hist_points = ?, hist_runs = ?, "
                    "hist_wickets = ?, role = CASE WHEN role_confirmed = 1 THEN role ELSE ? END WHERE id = ?",
                    (s["name"], s["country"], s["tests"], s["points"], s["runs"], s["wickets"], role, pid))
                updated += 1
        db.log(conn, f"Pool import: {used} Tests read, {added} players added, {updated} refreshed")
    return {"tests": used, "added": added, "updated": updated}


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
                        "SELECT 1 FROM players WHERE id = ?", (pm.player_id,)).fetchone():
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
    path = download()
    result = ingest_season(conn, iter_matches(path))
    with db.transaction(conn):
        db.set_setting(conn, "last_fetch", _now())
    return result


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
