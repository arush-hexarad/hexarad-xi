"""League settings. Everything a commissioner might want to tweak lives here.

Most values can be overridden with environment variables so the same image
can be redeployed for a future season without code changes.
"""
import os
from datetime import date
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


# --- Season -----------------------------------------------------------------
# Only men's Test matches starting inside this window score points.
SEASON_START = date.fromisoformat(_env("SEASON_START", "2026-12-01"))
SEASON_END = date.fromisoformat(_env("SEASON_END", "2027-03-10"))

# Nations whose players make up the draft pool (Cricsheet team names).
NATIONS = [n.strip() for n in _env(
    "NATIONS", "Australia,India,New Zealand,South Africa,England").split(",")]

# Pool import looks at Tests from this date up to SEASON_START to build the
# player list and the "fantasy points per Test" history shown in the draft.
POOL_HISTORY_FROM = date.fromisoformat(_env("POOL_HISTORY_FROM", "2025-06-01"))

# --- Squads -------------------------------------------------------------------
SQUAD_SIZE = int(_env("SQUAD_SIZE", "13"))
XI_SIZE = 11
# Minimum roles in a squad and in the counting XI. All-rounders (AR) can fill a
# batting or a bowling gap; keepers beyond the first count as batters.
MIN_WK = 1
MIN_BAT = 4
MIN_BOWL = 4
ROLES = ["BAT", "WK", "AR", "BOWL"]

# Short country codes, used wherever a country is abbreviated.
COUNTRY_ABBR = {
    "Australia": "AUS", "India": "IND", "New Zealand": "NZ", "South Africa": "RSA", "England": "ENG",
    "Pakistan": "PAK", "Sri Lanka": "SL", "Bangladesh": "BAN", "Zimbabwe": "ZIM", "Ireland": "IRE",
    "Afghanistan": "AFG", "West Indies": "WI",
}


def country_abbr(country: str) -> str:
    return COUNTRY_ABBR.get(country or "") or "".join(w[0] for w in (country or "?").split()).upper()[:3]


# Flag images in static/flags (from the MIT-licensed flag-icons project).
FLAG_CODES = {
    "Australia": "au", "India": "in", "New Zealand": "nz", "South Africa": "za", "England": "gb-eng",
    "Pakistan": "pk", "Sri Lanka": "lk", "Bangladesh": "bd", "Zimbabwe": "zw", "Ireland": "ie",
    "Afghanistan": "af",
}

# --- Season maths -------------------------------------------------------------
MIN_DIVISOR = 3          # season score = points / max(Tests played, 3)
# Player lists hide players with fewer Tests than this by default (small samples skew pts/Test).
MIN_TESTS_FILTER = 4
CAPTAIN_MULTIPLIER = 1.5

# --- Scoring ------------------------------------------------------------------
POINTS = {
    "run": 1,
    # Highest milestone reached in an innings (they replace, not stack).
    "milestones": [(200, 60), (150, 40), (100, 30), (50, 10)],
    "duck": -5,             # dismissed for 0, batting positions 1-7 only
    "duck_max_position": 7,
    "wicket": 20,
    "bowled_lbw": 5,
    "haul_4": 10,           # 4 wickets in an innings
    "haul_5": 25,           # 5+ wickets in an innings (replaces haul_4)
    "match_10": 25,         # 10+ wickets in the match (on top of the above)
    "catch": 8,
    "stumping": 12,
    "run_out_direct": 12,   # only fielder credited
    "run_out_assist": 6,    # each fielder when 2+ are credited
    "player_of_match": 20,
    "win": 5,
}

# Dismissals that count as a wicket for the bowler.
BOWLER_WICKETS = {"bowled", "caught", "caught and bowled", "lbw", "stumped", "hit wicket"}
# Dismissals that do not count as a dismissal for the duck rule.
NOT_DISMISSED = {"retired hurt", "retired not out"}

# --- Infrastructure -------------------------------------------------------------
DATA_DIR = Path(_env("DATA_DIR", str(Path(__file__).resolve().parent.parent / "data")))
DB_PATH = DATA_DIR / "hexarad_xi.sqlite3"
# Postgres connection string (Vercel + Neon/Supabase). Empty = local SQLite file.
DATABASE_URL = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or ""
ON_VERCEL = bool(os.environ.get("VERCEL"))
# Full archive of men's Tests (pool import, and fallback for score fetches).
CRICSHEET_URL = _env("CRICSHEET_URL", "https://cricsheet.org/downloads/tests_male_json.zip")
# Small archive of matches Cricsheet added in the last 7 days (daily score fetch).
CRICSHEET_RECENT_URL = _env("CRICSHEET_RECENT_URL", "https://cricsheet.org/downloads/recently_added_7_male_json.zip")
# Hours between automatic Cricsheet fetches by the server itself; 0 disables it.
# On Vercel nothing runs between requests, so a daily Vercel Cron job calls /cron/fetch instead.
AUTO_FETCH_HOURS = float(_env("AUTO_FETCH_HOURS", "0" if ON_VERCEL else "6"))
CRON_SECRET = _env("CRON_SECRET", "")
ADMIN_TOKEN = _env("ADMIN_TOKEN", "")
LEAGUE_NAME = _env("LEAGUE_NAME", "Hexarad XI")
DRAFT_POLL_SECONDS = 3
