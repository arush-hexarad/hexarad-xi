"""Turn one Cricsheet JSON match into fantasy points per player.

Pure functions only: no database, no network. The rules are in config.POINTS.
Cricsheet JSON format reference: https://cricsheet.org/format/json/
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from . import config

CATEGORIES = ["batting", "milestones", "duck", "wickets", "bowled_lbw", "hauls", "fielding", "match"]


@dataclass
class PlayerMatch:
    player_id: str
    name: str
    team: str
    points: dict = field(default_factory=lambda: {c: 0 for c in CATEGORIES})
    runs: list = field(default_factory=list)          # runs per innings batted
    wickets: list = field(default_factory=list)       # wickets per innings bowled
    balls_bowled: int = 0
    catches: int = 0
    stumpings: int = 0
    run_outs: int = 0
    notes: list = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(self.points.values())

    def to_dict(self) -> dict:
        return {
            "player_id": self.player_id, "name": self.name, "team": self.team,
            "total": self.total, "points": self.points, "runs": self.runs,
            "wickets": self.wickets, "balls_bowled": self.balls_bowled,
            "catches": self.catches, "stumpings": self.stumpings,
            "run_outs": self.run_outs, "notes": self.notes,
        }


def milestone_bonus(runs: int) -> int:
    for threshold, bonus in config.POINTS["milestones"]:
        if runs >= threshold:
            return bonus
    return 0


def match_meta(match: dict) -> dict:
    info = match["info"]
    outcome = info.get("outcome", {})
    winner = outcome.get("winner")
    if winner:
        by = outcome.get("by", {})
        if "innings" in by:
            margin = f"an innings and {by.get('runs', 0)} runs"
        elif "runs" in by:
            margin = f"{by['runs']} runs"
        elif "wickets" in by:
            margin = f"{by['wickets']} wickets"
        else:
            margin = ""
        result = f"{winner} won" + (f" by {margin}" if margin else "")
    else:
        result = (outcome.get("result") or "result pending").capitalize()
    return {
        "teams": info.get("teams", []),
        "start_date": info["dates"][0],
        "venue": info.get("venue", ""),
        "city": info.get("city", ""),
        "winner": winner,
        "result": result,
        "match_type": info.get("match_type"),
        "gender": info.get("gender"),
        "event": (info.get("event") or {}).get("name", ""),
        "match_number": (info.get("event") or {}).get("match_number"),
    }


def score_match(match: dict) -> dict[str, PlayerMatch]:
    """Return {cricsheet person id: PlayerMatch} for every player in the match."""
    P = config.POINTS
    info = match["info"]
    registry = info.get("registry", {}).get("people", {})

    def pid(name: str) -> str:
        # Cricsheet always registers players; fall back to the name just in case.
        return registry.get(name, f"name:{name}")

    players: dict[str, PlayerMatch] = {}
    name_to_team: dict[str, str] = {}
    for team, names in info.get("players", {}).items():
        for name in names:
            name_to_team[name] = team
            players[pid(name)] = PlayerMatch(pid(name), name, team)

    def get(name: str, team_hint: str | None = None) -> PlayerMatch:
        key = pid(name)
        if key not in players:  # e.g. a concussion replacement not in info.players
            team = name_to_team.get(name) or team_hint or "Unknown"
            players[key] = PlayerMatch(key, name, team)
        return players[key]

    teams = info.get("teams", [])

    def other(team: str) -> str | None:
        rest = [t for t in teams if t != team]
        return rest[0] if rest else None

    match_wickets: dict[str, int] = defaultdict(int)

    for innings in match.get("innings", []):
        if innings.get("super_over"):
            continue
        bat_team = innings["team"]
        bowl_team = other(bat_team)
        order: list[str] = []           # batting order by first appearance
        runs: dict[str, int] = defaultdict(int)
        dismissed: set[str] = set()
        inn_wickets: dict[str, int] = defaultdict(int)

        for over in innings.get("overs", []):
            for d in over.get("deliveries", []):
                for rep in (d.get("replacements", {}) or {}).get("match", []):
                    get(rep["in"], rep.get("team"))
                for who in (d["batter"], d["non_striker"]):
                    if who not in order:
                        order.append(who)
                runs[d["batter"]] += d["runs"]["batter"]
                extras = d.get("extras", {})
                bowler = get(d["bowler"], bowl_team)
                if "wides" not in extras and "noballs" not in extras:
                    bowler.balls_bowled += 1

                for w in d.get("wickets", []):
                    kind = w["kind"]
                    out = w["player_out"]
                    if out not in order:
                        order.append(out)
                    if kind not in config.NOT_DISMISSED:
                        dismissed.add(out)
                    fielders = [f for f in w.get("fielders", []) if not f.get("substitute")]
                    subs = [f for f in w.get("fielders", []) if f.get("substitute")]

                    if kind in config.BOWLER_WICKETS:
                        bowler.points["wickets"] += P["wicket"]
                        inn_wickets[d["bowler"]] += 1
                        match_wickets[d["bowler"]] += 1
                        if kind in ("bowled", "lbw"):
                            bowler.points["bowled_lbw"] += P["bowled_lbw"]

                    if kind == "caught and bowled":
                        bowler.points["fielding"] += P["catch"]
                        bowler.catches += 1
                    elif kind == "caught" and fielders:
                        f = get(fielders[0]["name"], bowl_team)
                        f.points["fielding"] += P["catch"]
                        f.catches += 1
                    elif kind == "stumped" and fielders:
                        f = get(fielders[0]["name"], bowl_team)
                        f.points["fielding"] += P["stumping"]
                        f.stumpings += 1
                    elif kind == "run out" and fielders:
                        value = P["run_out_direct"] if len(w.get("fielders", [])) == 1 else P["run_out_assist"]
                        for fd in fielders:
                            f = get(fd["name"], bowl_team)
                            f.points["fielding"] += value
                            f.run_outs += 1
                    if subs and kind in ("caught", "run out", "stumped"):
                        bowler.notes.append(f"{out} {kind} by substitute {subs[0]['name']} (fielder scores 0)")

        # Batting points for the innings.
        for pos, name in enumerate(order, start=1):
            r = runs.get(name, 0)
            p = get(name, bat_team)
            p.runs.append(r)
            p.points["batting"] += r * P["run"]
            p.points["milestones"] += milestone_bonus(r)
            if r == 0 and name in dismissed and pos <= P["duck_max_position"]:
                p.points["duck"] += P["duck"]

        # Innings haul bonuses.
        for name, n in inn_wickets.items():
            p = get(name)
            p.wickets.append(n)
            if n >= 5:
                p.points["hauls"] += P["haul_5"]
            elif n >= 4:
                p.points["hauls"] += P["haul_4"]

    for name, n in match_wickets.items():
        if n >= 10:
            get(name).points["hauls"] += P["match_10"]

    winner = info.get("outcome", {}).get("winner")
    if winner:
        for p in players.values():
            if p.team == winner:
                p.points["match"] += P["win"]
    for name in info.get("player_of_match", []) or []:
        get(name).points["match"] += P["player_of_match"]

    return players


def is_season_match(match: dict, start, end, nations) -> bool:
    info = match.get("info", {})
    if info.get("match_type") != "Test" or info.get("gender") != "male":
        return False
    first = info.get("dates", [None])[0]
    if not first or not (start.isoformat() <= first <= end.isoformat()):
        return False
    return any(t in nations for t in info.get("teams", []))
