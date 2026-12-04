"""Announced Test squads: match them to the pool and add players Cricsheet doesn't know yet.

A squad list is plain text the commissioner can edit on /admin/squad-lists:

    [England]
    Joe Root | BAT
    Jamie Smith | WK

The role is only used for players that have to be added; existing players keep their
name, role and Cricsheet link. Added players are named Cricsheet-style ("S Baker").
Players added here get a "manual-…" id. When they first appear in a Cricsheet match,
`adopt()` moves them (and any draft pick, squad place or captaincy) onto the Cricsheet id.
"""
from __future__ import annotations

import re
import unicodedata

from . import config, db

MANUAL_PREFIX = "manual-"

# Squads announced for the first two series of 2026-27 (AUS v NZ, RSA v ENG).
# Roles are only used for players not already in the pool.
DEFAULT_SQUADS = """\
[England]
Joe Root | BAT
Jofra Archer | BOWL
Gus Atkinson | BOWL
Sonny Baker | BOWL
Jacob Bethell | AR
Harry Brook | BAT
Sam Cook | BOWL
Jordan Cox | BAT
Ben Duckett | BAT
Emilio Gay | BAT
Dan Lawrence | BAT
Liam Patterson-White | AR
Ollie Robinson | BOWL
Jamie Smith | WK
Josh Tongue | BOWL

[South Africa]
Temba Bavuma | BAT
Marques Ackerman | BAT
David Bedingham | BAT
Corbin Bosch | AR
Tony de Zorzi | BAT
Zubayr Hamza | BAT
Simon Harmer | BOWL
Marco Jansen | AR
Keshav Maharaj | BOWL
Aiden Markram | BAT
Wiaan Mulder | AR
Lungi Ngidi | BOWL
Anrich Nortje | BOWL
Lhuan-dré Pretorius | BAT
Kagiso Rabada | BOWL
Ryan Rickelton | WK

[Australia]
Pat Cummins | BOWL
Scott Boland | BOWL
Alex Carey | WK
Jack Clayton | BAT
Cameron Green | AR
Josh Hazlewood | BOWL
Travis Head | BAT
Josh Inglis | WK
Michael Neser | AR
Matthew Renshaw | BAT
Corey Rocchiccioli | BOWL
Steve Smith | BAT
Mitchell Starc | BOWL

[New Zealand]
Tom Latham | BAT
Tom Blundell | WK
Devon Conway | BAT
Jacob Duffy | BOWL
Matt Fisher | BOWL
Dean Foxcroft | AR
Matt Henry | BOWL
Kyle Jamieson | BOWL
Daryl Mitchell | BAT
Henry Nicholls | BAT
Will O'Rourke | BOWL
Glenn Phillips | AR
Michael Rae | BOWL
Rachin Ravindra | AR
Nathan Smith | AR
Will Young | BAT
"""


def _tokens(name: str) -> list[str]:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = s.replace("-", "")
    return [re.sub(r"[^a-z0-9]", "", t) for t in s.split() if re.sub(r"[^a-z0-9]", "", t)]


def surname(name: str) -> str:
    t = _tokens(name)
    return t[-1] if t else ""


def initial(name: str) -> str:
    t = _tokens(name)
    return t[0][0] if len(t) > 1 else ""


def cricsheet_style(name: str) -> str:
    """"Sonny Baker" -> "S Baker", "Tony de Zorzi" -> "T de Zorzi": matches the pool's naming."""
    parts = name.split()
    return name if len(parts) < 2 else f"{parts[0][0].upper()} {' '.join(parts[1:])}"


def parse(text: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Return ([(country, name, role)], problems)."""
    entries, problems, country = [], [], None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.fullmatch(r"\[(.+)\]", line)
        if m:
            country = m.group(1).strip()
            if country not in config.NATIONS:
                problems.append(f"Line {n}: '{country}' isn't one of the league's nations")
                country = None
            continue
        if country is None:
            problems.append(f"Line {n}: '{line}' isn't under a [Country] heading")
            continue
        name, _, role = (p.strip() for p in line.partition("|"))
        role = (role or "BAT").upper()
        if role not in config.ROLES:
            problems.append(f"Line {n}: role '{role}' should be one of {', '.join(config.ROLES)}")
            continue
        entries.append((country, name, role))
    return entries, problems


def find(candidates, name: str):
    """Pick the player `name` refers to from rows with id/name/display_name.

    Returns (row, how) or (None, reason). Surname must match; the first initial
    breaks ties. A lone surname match with a different initial still counts
    (nicknames: "Gus" Atkinson, Wiaan Mulder is "PWA Mulder").
    """
    sn, ini = surname(name), initial(name)
    same = [c for c in candidates if sn and sn in (surname(c["name"]), surname(c["display_name"]))]
    if not same:
        return None, "not found"
    exact = [c for c in same if _tokens(c["display_name"]) == _tokens(name) or _tokens(c["name"]) == _tokens(name)]
    if len(exact) == 1:
        return exact[0], "name"
    by_initial = [c for c in same if ini and ini in (initial(c["name"]), initial(c["display_name"]))]
    if len(by_initial) == 1:
        return by_initial[0], "surname and initial"
    if len(same) == 1 and not by_initial:
        return same[0], "surname only"
    return None, "ambiguous: " + ", ".join(c["display_name"] for c in same)


def _slug(country: str, name: str) -> str:
    return MANUAL_PREFIX + "-".join(_tokens(config.country_abbr(country)) + _tokens(name))


def apply(conn, text: str) -> dict:
    """Match each listed player to the pool, adding anyone who isn't there."""
    entries, problems = parse(text)
    report = {"matched": [], "loose": [], "added": [], "unresolved": [], "problems": problems,
              "not_listed": []}
    seen = set()
    with db.transaction(conn):
        for country, name, role in entries:
            rows = conn.execute("SELECT * FROM players WHERE country = ?", (country,)).fetchall()
            row, how = find(rows, name)
            if row is None and how != "not found":
                report["unresolved"].append(f"{name} ({country}): {how}")
                continue
            if row is None:
                pid = _slug(country, name)
                seen.add(pid)
                if conn.execute("SELECT 1 FROM players WHERE id = ?", (pid,)).fetchone():
                    report["matched"].append(name)
                    continue
                conn.execute("INSERT INTO players(id, name, display_name, country, role, role_confirmed, in_pool) "
                             "VALUES (?, ?, ?, ?, ?, 1, 1)", (pid, name, cricsheet_style(name), country, role))
                report["added"].append(f"{name} ({country}, {role})")
                continue
            seen.add(row["id"])
            (report["loose"] if how == "surname only" else report["matched"]).append(
                f"{name} = {row['display_name']}" if how == "surname only" else name)
            if not row["in_pool"]:
                conn.execute("UPDATE players SET in_pool = 1 WHERE id = ?", (row["id"],))
        countries = {c for c, _, _ in entries}
        for p in conn.execute("SELECT id, display_name, country FROM players WHERE in_pool = 1 "
                              "ORDER BY country, display_name").fetchall():
            if p["country"] in countries and p["id"] not in seen:
                report["not_listed"].append(f"{p['display_name']} ({p['country']})")
        db.log(conn, f"Squad lists applied: {len(report['matched']) + len(report['loose'])} matched, "
                     f"{len(report['added'])} added" + (": " + ", ".join(report["added"]) if report["added"] else ""))
    return report


def adopt(conn, pid: str, name: str, country: str) -> bool:
    """A Cricsheet player not in the pool: if a manually added player is the same person,
    move them onto the Cricsheet id (keeping picks, squad place and captaincy). Call inside a transaction."""
    manual = conn.execute("SELECT * FROM players WHERE country = ? AND id LIKE ?",
                          (country, MANUAL_PREFIX + "%")).fetchall()
    if not manual:
        return False
    row, _ = find(manual, name)
    if row is None:
        return False
    old = row["id"]
    conn.execute("INSERT INTO players(id, name, display_name, country, role, role_confirmed, in_pool, hist_tests, "
                 "hist_points, hist_runs, hist_wickets) SELECT ?, ?, CASE WHEN display_name = ? THEN ? "
                 "ELSE display_name END, country, role, role_confirmed, "
                 "in_pool, hist_tests, hist_points, hist_runs, hist_wickets FROM players WHERE id = ?",
                 (pid, name, cricsheet_style(row["name"]), name, old))
    conn.execute("UPDATE picks SET player_id = ? WHERE player_id = ?", (pid, old))
    conn.execute("UPDATE squads SET player_id = ? WHERE player_id = ?", (pid, old))
    conn.execute("UPDATE managers SET captain_id = ? WHERE captain_id = ?", (pid, old))
    conn.execute("UPDATE match_scores SET player_id = ? WHERE player_id = ?", (pid, old))
    conn.execute("DELETE FROM players WHERE id = ?", (old,))
    db.log(conn, f"Linked manually added {row['display_name']} ({country}) to Cricsheet player {name}")
    return True


def restore_names(conn, text: str) -> int:
    """Undo the full-name renaming done by the first version of `apply`: players listed in
    `text` go back to their Cricsheet name, and manually added players to "S Baker" style."""
    entries, _ = parse(text)
    listed = {(c, tuple(_tokens(n))) for c, n, _ in entries}
    changed = 0
    with db.transaction(conn):
        for p in conn.execute("SELECT id, name, display_name, country FROM players").fetchall():
            if p["id"].startswith(MANUAL_PREFIX):
                new = cricsheet_style(p["name"]) if p["display_name"] == p["name"] else None
            else:
                new = p["name"] if (p["country"], tuple(_tokens(p["display_name"]))) in listed else None
            if new and new != p["display_name"]:
                conn.execute("UPDATE players SET display_name = ? WHERE id = ?", (new, p["id"]))
                changed += 1
        db.log(conn, f"Restored Cricsheet-style names for {changed} player(s)")
    return changed
