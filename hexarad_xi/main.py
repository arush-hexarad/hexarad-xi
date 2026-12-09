"""Hexarad XI: a draft fantasy league for the northern-winter Test season."""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from datetime import timedelta

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from . import config, cricsheet, db, draft, league, squad_rules, squads
from .scoring import CATEGORIES

log = logging.getLogger("hexarad_xi")
HERE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=HERE / "templates")


def flag(country: str, size: int = 18) -> Markup:
    """Small flag image for a country, or its short code (e.g. RSA) if we have no flag for it."""
    code = config.FLAG_CODES.get(country or "")
    if not code:
        return Markup('<span class="flag flag-text" title="{0}">{1}</span>').format(country, config.country_abbr(country))
    return Markup('<img class="flag" src="/static/flags/{0}.svg" alt="{1}" title="{1}" width="{2}" '
                  'height="{3}">').format(code, country, size, round(size * 0.75))


def team_name(manager) -> str:
    return (manager["team_name"] if manager and manager["team_name"] else None) or (manager["name"] if manager else "")


def history_period() -> str:
    end = config.SEASON_START - timedelta(days=1)
    return f"Men's Tests from {config.POOL_HISTORY_FROM:%-d %b %Y} to {end:%-d %b %Y}"


templates.env.globals.update(flag=flag, team_name=team_name, history_period=history_period)
MANAGER_COOKIE = "hxi_manager"
ADMIN_COOKIE = "hxi_admin"
COOKIE_ARGS = {"httponly": True, "samesite": "lax", "max_age": 60 * 60 * 24 * 200}


def admin_token() -> str:
    if config.ADMIN_TOKEN:
        return config.ADMIN_TOKEN
    if config.ON_VERCEL:
        raise HTTPException(503, "Set the ADMIN_TOKEN environment variable in Vercel, then redeploy.")
    conn = db.connect()
    try:
        token = db.get_setting(conn, "generated_admin_token")
        if not token:
            token = secrets.token_urlsafe(24)
            db.set_setting(conn, "generated_admin_token", token)
        return token
    finally:
        conn.close()


async def auto_fetch_loop():
    await asyncio.sleep(60)
    while True:
        conn = db.connect()
        try:
            result = await asyncio.to_thread(cricsheet.fetch_and_ingest, conn)
            log.info("Auto fetch: %s", result)
        except Exception as exc:  # keep the loop alive whatever happens
            log.warning("Auto fetch failed: %s", exc)
            db.log(conn, f"Automatic Cricsheet fetch failed: {exc}")
        finally:
            conn.close()
        await asyncio.sleep(config.AUTO_FETCH_HOURS * 3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    token = "" if config.ON_VERCEL else admin_token()
    if not config.ADMIN_TOKEN and token:
        log.warning("ADMIN_TOKEN not set. Generated admin login: /admin/login?token=%s", token)
    task = asyncio.create_task(auto_fetch_loop()) if config.AUTO_FETCH_HOURS > 0 else None
    yield
    if task:
        task.cancel()


app = FastAPI(title=config.LEAGUE_NAME, lifespan=lifespan)


# A private league: ask search engines not to crawl or index any page.
@app.middleware("http")
async def no_index(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response


@app.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
def robots():
    return "User-agent: *\nDisallow: /\n"
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


# --- Dependencies -----------------------------------------------------------------

def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


class Viewer:
    def __init__(self, manager=None, admin=False):
        self.manager = manager
        self.admin = admin

    @property
    def ok(self):
        return self.admin or self.manager is not None


def get_viewer(request: Request, conn=Depends(get_conn)) -> Viewer:
    manager = None
    token = request.cookies.get(MANAGER_COOKIE)
    if token:
        manager = conn.execute("SELECT * FROM managers WHERE token = ?", (token,)).fetchone()
    cookie = request.cookies.get(ADMIN_COOKIE, "")
    is_admin = bool(cookie) and hmac.compare_digest(cookie, admin_token())
    return Viewer(manager, is_admin)


def require_viewer(viewer: Viewer = Depends(get_viewer)) -> Viewer:
    if not viewer.ok:
        raise HTTPException(status_code=401)
    return viewer


def require_admin(viewer: Viewer = Depends(get_viewer)) -> Viewer:
    if not viewer.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    return viewer


@app.exception_handler(401)
async def unauthorised(request: Request, exc):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": "Open your invite link to sign in."}, status_code=401)
    return templates.TemplateResponse(request, "signin.html", {"config": config, "viewer": Viewer()},
                                      status_code=401)


def render(request, name, viewer, conn, **ctx):
    # First visit: a manager names their team before anything else.
    if viewer.manager is not None and not viewer.manager["team_name"] and name != "welcome.html":
        return RedirectResponse("/welcome", status_code=303)
    ctx.update(config=config, viewer=viewer, draft_status=draft.status(conn),
               flash=request.query_params.get("msg"), error=request.query_params.get("err"))
    return templates.TemplateResponse(request, name, ctx)


def back(url: str, msg: str = None, err: str = None):
    from urllib.parse import urlencode
    q = {k: v for k, v in (("msg", msg), ("err", err)) if v}
    return RedirectResponse(url + ("?" + urlencode(q) if q else ""), status_code=303)


# --- Sign in -----------------------------------------------------------------------

@app.get("/join/{token}")
def join(token: str, conn=Depends(get_conn)):
    m = conn.execute("SELECT * FROM managers WHERE token = ?", (token,)).fetchone()
    if not m:
        raise HTTPException(404, "That invite link isn't valid. Ask the commissioner for a new one.")
    resp = back("/", msg=f"Signed in as {m['name']}") if m["team_name"] else RedirectResponse("/welcome", 303)
    resp.set_cookie(MANAGER_COOKIE, token, **COOKIE_ARGS)
    return resp


@app.get("/welcome", response_class=HTMLResponse)
def welcome(request: Request, viewer=Depends(require_viewer), conn=Depends(get_conn)):
    if viewer.manager is None:
        return back("/")
    return render(request, "welcome.html", viewer, conn)


def _save_team_name(conn, manager_id: int, raw: str) -> str | None:
    """Returns an error message, or None on success."""
    name = " ".join(raw.split())
    if not 2 <= len(name) <= 40:
        return "Team names need 2 to 40 characters."
    clash = conn.execute("SELECT 1 FROM managers WHERE LOWER(team_name) = LOWER(?) AND id <> ?",
                         (name, manager_id)).fetchone()
    if clash:
        return f"Another team is already called {name}."
    with db.transaction(conn):
        old = conn.execute("SELECT name, team_name FROM managers WHERE id = ?", (manager_id,)).fetchone()
        conn.execute("UPDATE managers SET team_name = ? WHERE id = ?", (name, manager_id))
        db.log(conn, f"{old['name']} named their team {name}" if not old["team_name"]
               else f"{old['name']} renamed {old['team_name']} to {name}")
    return None


@app.post("/welcome")
def welcome_save(team: str = Form(...), viewer=Depends(require_viewer), conn=Depends(get_conn)):
    if viewer.manager is None:
        return back("/")
    err = _save_team_name(conn, viewer.manager["id"], team)
    return back("/welcome", err=err) if err else back("/", msg=f"Welcome to the league, {' '.join(team.split())}!")


@app.post("/team/{manager_id}/name")
def rename_team(manager_id: int, team: str = Form(...), viewer=Depends(require_viewer), conn=Depends(get_conn)):
    if not viewer.admin and (not viewer.manager or viewer.manager["id"] != manager_id):
        raise HTTPException(403)
    err = _save_team_name(conn, manager_id, team)
    return back(f"/team/{manager_id}", err=err, msg=None if err else "Team name saved")


@app.get("/admin/login")
def admin_login(token: str = ""):
    if not hmac.compare_digest(token, admin_token()):
        raise HTTPException(403, "Wrong admin token")
    resp = back("/admin", msg="Signed in as commissioner")
    resp.set_cookie(ADMIN_COOKIE, token, **COOKIE_ARGS)
    return resp


@app.get("/logout")
def logout():
    resp = back("/")
    resp.delete_cookie(MANAGER_COOKIE)
    resp.delete_cookie(ADMIN_COOKIE)
    return resp


# --- League pages -----------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def home(request: Request, viewer=Depends(require_viewer), conn=Depends(get_conn)):
    table = league.leaderboard(conn)
    matches = conn.execute("SELECT * FROM matches ORDER BY start_date DESC LIMIT 5").fetchall()
    return render(request, "leaderboard.html", viewer, conn, table=table, matches=matches,
                  last_fetch=db.get_setting(conn, "last_fetch"))


@app.get("/team/{manager_id}", response_class=HTMLResponse)
def team(request: Request, manager_id: int, viewer=Depends(require_viewer), conn=Depends(get_conn)):
    entry = next((t for t in league.leaderboard(conn) if t["manager"]["id"] == manager_id), None)
    if not entry:
        raise HTTPException(404)
    can_captain = (viewer.admin or (viewer.manager and viewer.manager["id"] == manager_id)) and \
        (viewer.admin or not league.captain_locked(conn))
    return render(request, "team.html", viewer, conn, entry=entry, can_captain=can_captain,
                  locked=league.captain_locked(conn))


@app.post("/team/{manager_id}/captain")
def set_captain(manager_id: int, player_id: str = Form(...), viewer=Depends(require_viewer), conn=Depends(get_conn)):
    if not viewer.admin:
        if not viewer.manager or viewer.manager["id"] != manager_id:
            raise HTTPException(403)
        if league.captain_locked(conn):
            return back(f"/team/{manager_id}", err="Captains are locked now the season has started.")
    owned = conn.execute("SELECT 1 FROM squads WHERE manager_id = ? AND player_id = ?", (manager_id, player_id)).fetchone()
    if not owned:
        return back(f"/team/{manager_id}", err="Pick a captain from your own squad.")
    with db.transaction(conn):
        conn.execute("UPDATE managers SET captain_id = ? WHERE id = ?", (player_id, manager_id))
        name = conn.execute("SELECT display_name FROM players WHERE id = ?", (player_id,)).fetchone()[0]
        m = conn.execute("SELECT name FROM managers WHERE id = ?", (manager_id,)).fetchone()[0]
        db.log(conn, f"{m} named {name} captain")
    return back(f"/team/{manager_id}", msg=f"{name} is your captain")


@app.get("/players", response_class=HTMLResponse)
def players(request: Request, viewer=Depends(require_viewer), conn=Depends(get_conn)):
    season = league.player_season(conn)
    owners = league.owners(conn)
    rows = []
    for p in conn.execute("SELECT * FROM players WHERE in_pool = 1").fetchall():
        s = season.get(p["id"], {"tests": 0, "points": 0, "average": 0.0})
        hist = round(p["hist_points"] / p["hist_tests"], 1) if p["hist_tests"] else None
        rows.append({**dict(p), **s, "owner": owners.get(p["id"]), "hist_avg": hist})
    rows.sort(key=lambda r: (-r["average"], -(r["hist_avg"] or 0)))
    # Before any season Test is scored, the useful default is pre-season points per Test.
    default_sort = "average" if any(r["tests"] for r in rows) else "histavg"
    return render(request, "players.html", viewer, conn, rows=rows, default_sort=default_sort)


@app.get("/players/{player_id}", response_class=HTMLResponse)
def player(request: Request, player_id: str, viewer=Depends(require_viewer), conn=Depends(get_conn)):
    p = conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()
    if not p:
        raise HTTPException(404)
    games = conn.execute(
        "SELECT ms.*, m.start_date, m.teams, m.venue, m.result FROM match_scores ms JOIN matches m ON m.id = ms.match_id "
        "WHERE ms.player_id = ? ORDER BY m.start_date", (player_id,)).fetchall()
    games = [{**dict(g), "detail": json.loads(g["detail"])} for g in games]
    season = league.player_season(conn).get(player_id, {"tests": 0, "points": 0, "average": 0.0})
    return render(request, "player.html", viewer, conn, p=p, games=games, season=season,
                  owner=league.owners(conn).get(player_id), categories=CATEGORIES)


def _match_rows(conn, match_id: str, owners: dict) -> list[dict]:
    rows = []
    for r in conn.execute("SELECT ms.*, p.display_name FROM match_scores ms LEFT JOIN players p ON p.id = ms.player_id "
                          "WHERE match_id = ? ORDER BY total DESC", (match_id,)).fetchall():
        d = json.loads(r["detail"])
        rows.append({**d, "display_name": r["display_name"] or d["name"], "owner": owners.get(r["player_id"])})
    return rows


@app.get("/results", response_class=HTMLResponse)
def results(request: Request, viewer=Depends(require_viewer), conn=Depends(get_conn)):
    owners = league.owners(conn)
    matches = []
    for m in conn.execute("SELECT * FROM matches ORDER BY start_date DESC").fetchall():
        rows = _match_rows(conn, m["id"], owners)
        matches.append({"m": m, "rows": rows, "notes": [n for r in rows for n in r["notes"]]})
    return render(request, "results.html", viewer, conn, matches=matches, categories=CATEGORIES)


@app.get("/matches")
def matches_redirect():
    return RedirectResponse("/results", status_code=301)


@app.get("/matches/{match_id}")
def match_redirect(match_id: str):
    return RedirectResponse(f"/results#m-{match_id}", status_code=301)


@app.get("/rules", response_class=HTMLResponse)
def rules(request: Request, viewer=Depends(get_viewer), conn=Depends(get_conn)):
    return render(request, "rules.html", viewer, conn, P=config.POINTS)


# --- Draft ----------------------------------------------------------------------

@app.get("/draft", response_class=HTMLResponse)
def draft_room(request: Request, viewer=Depends(require_viewer), conn=Depends(get_conn)):
    return render(request, "draft.html", viewer, conn)


@app.get("/api/draft")
def draft_state(viewer=Depends(require_viewer), conn=Depends(get_conn)):
    order = draft.managers_in_order(conn)
    on_clock, pick_no, rnd = draft.on_the_clock(conn)
    picks = conn.execute("SELECT pk.*, p.display_name, p.role, p.country FROM picks pk "
                         "JOIN players p ON p.id = pk.player_id ORDER BY pick_no").fetchall()
    taken = {r["player_id"] for r in conn.execute("SELECT player_id FROM squads").fetchall()}
    pool = []
    for p in conn.execute("SELECT * FROM players WHERE in_pool = 1 "
                          "ORDER BY hist_points * 1.0 / (CASE WHEN hist_tests > 1 THEN hist_tests ELSE 1 END) DESC").fetchall():
        if p["id"] in taken:
            continue
        pool.append({"id": p["id"], "name": p["display_name"], "country": p["country"], "role": p["role"],
                     "tests": p["hist_tests"], "runs": p["hist_runs"], "wickets": p["hist_wickets"],
                     "avg": round(p["hist_points"] / p["hist_tests"], 1) if p["hist_tests"] else None})
    me = viewer.manager["id"] if viewer.manager else None
    my_roles = draft.squad_roles(conn, me) if me else []
    clock_roles = draft.squad_roles(conn, on_clock["id"]) if on_clock else []
    return {
        "status": draft.status(conn),
        "managers": [{"id": m["id"], "name": m["name"], "team": team_name(m), "slot": m["draft_slot"]}
                     for m in order],
        "on_clock": {"id": on_clock["id"], "name": on_clock["name"], "team": team_name(on_clock)} if on_clock else None,
        "pick_no": pick_no, "round": rnd, "rounds": config.SQUAD_SIZE,
        "total_picks": draft.total_picks(conn),
        "picks": [{"pick_no": r["pick_no"], "manager_id": r["manager_id"], "player_id": r["player_id"],
                   "name": r["display_name"], "role": r["role"], "country": r["country"],
                   "by_admin": r["made_by"] == "admin"} for r in picks],
        "pool": pool,
        "me": me, "admin": viewer.admin,
        "my_shortfall": squad_rules.shortfall(my_roles) if me else None,
        # Commissioner's squad check: role picks each team still needs (all-rounders fill either gap).
        "shortfalls": {m["id"]: squad_rules.shortfall(draft.squad_roles(conn, m["id"])) for m in order}
        if viewer.admin else {},
        "allowed_roles": [r for r in config.ROLES if squad_rules.can_add(clock_roles, r)] if on_clock else [],
        "mins": {"WK": config.MIN_WK, "BAT": config.MIN_BAT, "BOWL": config.MIN_BOWL},
    }


@app.post("/api/draft/pick")
async def draft_pick(request: Request, viewer=Depends(require_viewer), conn=Depends(get_conn)):
    body = await request.json()
    try:
        p = draft.make_pick(conn, body.get("player_id", ""),
                            by_manager_id=viewer.manager["id"] if viewer.manager else None,
                            admin=viewer.admin and bool(body.get("as_admin")) or
                            (viewer.admin and not viewer.manager))
    except draft.DraftError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"ok": True, "picked": p["display_name"]}


# --- Scheduled fetch (Vercel Cron) ---------------------------------------------------

@app.get("/cron/fetch")
def cron_fetch(request: Request, conn=Depends(get_conn)):
    """Called daily by Vercel Cron, which sends 'Authorization: Bearer <CRON_SECRET>'."""
    if not config.CRON_SECRET:
        return JSONResponse({"error": "Set CRON_SECRET to enable scheduled fetches."}, status_code=503)
    if not hmac.compare_digest(request.headers.get("authorization", ""), f"Bearer {config.CRON_SECRET}"):
        raise HTTPException(403)
    try:
        result = cricsheet.fetch_and_ingest(conn)
    except Exception as exc:
        with db.transaction(conn):
            db.log(conn, f"Scheduled Cricsheet fetch failed: {exc}")
        return JSONResponse({"error": str(exc)}, status_code=502)
    return {"ok": True, "matches": result["matches"], "new_players": result["new_players"]}


# --- Admin -----------------------------------------------------------------------

@app.get("/admin", response_class=HTMLResponse)
def admin(request: Request, viewer=Depends(require_admin), conn=Depends(get_conn)):
    managers = draft.managers_in_order(conn)
    base = str(request.base_url).rstrip("/")
    pool_count = conn.execute("SELECT COUNT(*) FROM players WHERE in_pool = 1").fetchone()[0]
    unconfirmed = conn.execute("SELECT COUNT(*) FROM players WHERE in_pool = 1 AND role_confirmed = 0").fetchone()[0]
    squads = league.leaderboard(conn)
    free_agents = conn.execute("SELECT * FROM players WHERE in_pool = 1 AND id NOT IN (SELECT player_id FROM squads) "
                               "ORDER BY country, display_name").fetchall()
    logs = conn.execute("SELECT * FROM log ORDER BY id DESC LIMIT 40").fetchall()
    return render(request, "admin.html", viewer, conn, managers=managers, base=base, pool_count=pool_count,
                  unconfirmed=unconfirmed, squads=squads, free_agents=free_agents, logs=logs,
                  last_fetch=db.get_setting(conn, "last_fetch"),
                  match_count=conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0],
                  lock_override=db.get_setting(conn, "captain_lock_override"))


@app.post("/admin/managers")
def add_manager(name: str = Form(...), viewer=Depends(require_admin), conn=Depends(get_conn)):
    name = name.strip()
    if not name:
        return back("/admin", err="Enter a name.")
    if draft.status(conn) != "setup":
        return back("/admin", err="Managers can't be added after the draft has started.")
    try:
        with db.transaction(conn):
            conn.execute("INSERT INTO managers(name, token) VALUES (?, ?)", (name, secrets.token_urlsafe(16)))
            db.log(conn, f"Manager {name} added")
    except Exception:
        return back("/admin", err=f"There is already a manager called {name}.")
    return back("/admin", msg=f"Added {name}")


@app.post("/admin/managers/{manager_id}/delete")
def delete_manager(manager_id: int, viewer=Depends(require_admin), conn=Depends(get_conn)):
    if draft.status(conn) != "setup":
        return back("/admin", err="Managers can't be removed after the draft has started.")
    with db.transaction(conn):
        conn.execute("DELETE FROM managers WHERE id = ?", (manager_id,))
    return back("/admin", msg="Manager removed")


@app.post("/admin/managers/{manager_id}/rename")
def rename_manager(manager_id: int, name: str = Form(...), viewer=Depends(require_admin), conn=Depends(get_conn)):
    with db.transaction(conn):
        conn.execute("UPDATE managers SET name = ? WHERE id = ?", (name.strip(), manager_id))
    return back("/admin", msg="Renamed")


@app.post("/admin/managers/{manager_id}/new-link")
def new_link(manager_id: int, viewer=Depends(require_admin), conn=Depends(get_conn)):
    with db.transaction(conn):
        conn.execute("UPDATE managers SET token = ? WHERE id = ?", (secrets.token_urlsafe(16), manager_id))
    return back("/admin", msg="New invite link created; the old one no longer works")


@app.post("/admin/draft/{action}")
def draft_action(action: str, order: str = Form(""), viewer=Depends(require_admin), conn=Depends(get_conn)):
    try:
        if action == "randomise":
            draft.randomise_order(conn)
        elif action == "order":
            draft.set_order(conn, [int(x) for x in order.split(",") if x.strip()])
        elif action == "start":
            draft.start(conn)
        elif action == "pause":
            draft.set_status(conn, "paused")
        elif action == "resume":
            draft.set_status(conn, "live")
        elif action == "undo":
            draft.undo_last(conn)
        elif action == "reset":
            draft.reset(conn)
        else:
            raise HTTPException(404)
    except draft.DraftError as e:
        return back("/admin", err=str(e))
    return back("/admin", msg=f"Draft: {action} done")


@app.post("/admin/pool/import")
def pool_import(viewer=Depends(require_admin), conn=Depends(get_conn)):
    try:
        data = cricsheet.download()
    except Exception as e:
        return back("/admin", err=f"Couldn't download from Cricsheet ({e}).")
    r = cricsheet.import_pool(conn, cricsheet.pool_matches(data))
    return back("/admin", msg=f"Pool: read {r['tests']} Tests, added {r['added']}, refreshed {r['updated']}")


@app.post("/admin/upload")
async def upload(kind: str = Form(...), file: UploadFile = File(...), viewer=Depends(require_admin),
                 conn=Depends(get_conn)):
    data = await file.read()
    try:
        reader = cricsheet.pool_matches if kind == "pool" else cricsheet.season_matches
        matches = list(reader(data, file.filename or ""))
    except Exception as e:
        return back("/admin", err=f"Couldn't read that file: {e}")
    if kind == "pool":
        r = cricsheet.import_pool(conn, matches)
        return back("/admin", msg=f"Pool: read {r['tests']} Tests, added {r['added']}, refreshed {r['updated']}")
    r = cricsheet.ingest_season(conn, matches)
    msg = f"Scored {len(r['matches'])} season Test(s)"
    if r["new_players"]:
        msg += f"; new players added: {', '.join(r['new_players'])}"
    return back("/admin", msg=msg)


@app.post("/admin/upload-one")
async def upload_one(kind: str = Form(...), file: UploadFile = File(...), viewer=Depends(require_admin),
                     conn=Depends(get_conn)):
    """One file per request, so browsers can send a whole folder within Vercel's ~4 MB request limit."""
    data = await file.read()
    name = file.filename or ""
    try:
        reader = cricsheet.pool_matches if kind == "pool" else cricsheet.season_matches
        matches = list(reader(data, name.rsplit("/", 1)[-1]))
    except Exception as e:
        return JSONResponse({"file": name, "error": f"not a Cricsheet match file ({e})"}, status_code=400)
    if kind == "pool":
        r = cricsheet.add_history(conn, matches)
        return {"file": name, "used": r["tests"], "skipped": r["skipped"]}
    r = cricsheet.ingest_season(conn, matches)
    return {"file": name, "used": len(r["matches"]), "skipped": len(matches) - len(r["matches"]),
            "new_players": r["new_players"]}


@app.post("/admin/pool/rebuild")
def pool_rebuild(viewer=Depends(require_admin), conn=Depends(get_conn)):
    return cricsheet.rebuild_pool(conn)


@app.post("/admin/fetch")
def fetch_now(viewer=Depends(require_admin), conn=Depends(get_conn)):
    try:
        r = cricsheet.fetch_and_ingest(conn)
    except Exception as e:
        return back("/admin", err=f"Cricsheet fetch failed: {e}")
    return back("/admin", msg=f"Fetched Cricsheet: {len(r['matches'])} season Test(s) scored")


@app.post("/admin/matches/{match_id}/delete")
def delete_match(match_id: str, viewer=Depends(require_admin), conn=Depends(get_conn)):
    with db.transaction(conn):
        conn.execute("DELETE FROM match_scores WHERE match_id = ?", (match_id,))
        conn.execute("DELETE FROM matches WHERE id = ?", (match_id,))
        db.log(conn, f"Match {match_id} removed")
    return back("/results", msg="Match removed")


@app.post("/admin/squads/release")
def release(player_id: str = Form(...), viewer=Depends(require_admin), conn=Depends(get_conn)):
    with db.transaction(conn):
        row = conn.execute("SELECT m.name, p.display_name FROM squads s JOIN managers m ON m.id = s.manager_id "
                           "JOIN players p ON p.id = s.player_id WHERE s.player_id = ?", (player_id,)).fetchone()
        conn.execute("DELETE FROM squads WHERE player_id = ?", (player_id,))
        conn.execute("UPDATE managers SET captain_id = NULL WHERE captain_id = ?", (player_id,))
        if row:
            db.log(conn, f"{row['display_name']} released by {row['name']}")
    return back("/admin", msg="Player released")


@app.post("/admin/squads/add")
def add_to_squad(manager_id: int = Form(...), player_id: str = Form(...), viewer=Depends(require_admin),
                 conn=Depends(get_conn)):
    roles = draft.squad_roles(conn, manager_id)
    role = conn.execute("SELECT role FROM players WHERE id = ?", (player_id,)).fetchone()
    if len(roles) >= config.SQUAD_SIZE:
        return back("/admin", err=f"That squad already has {config.SQUAD_SIZE} players. Release someone first.")
    if role and not squad_rules.can_add(roles, role["role"]):
        return back("/admin", err=f"Adding a {role['role']} would leave that squad unable to field a legal XI.")
    try:
        with db.transaction(conn):
            conn.execute("INSERT INTO squads(player_id, manager_id, via) VALUES (?, ?, 'admin')", (player_id, manager_id))
            row = conn.execute("SELECT m.name, p.display_name FROM managers m, players p WHERE m.id = ? AND p.id = ?",
                               (manager_id, player_id)).fetchone()
            db.log(conn, f"{row['display_name']} added to {row['name']} by the commissioner")
    except Exception:
        return back("/admin", err="That player is already in a squad.")
    return back("/admin", msg="Player added")


@app.post("/admin/captains/{state}")
def captain_lock(state: str, viewer=Depends(require_admin), conn=Depends(get_conn)):
    with db.transaction(conn):
        db.set_setting(conn, "captain_lock_override", "unlocked" if state == "unlock" else None)
    return back("/admin", msg=f"Captain changes {'reopened' if state == 'unlock' else 'follow the season lock'}")


@app.get("/admin/squad-lists", response_class=HTMLResponse)
def admin_squad_lists(request: Request, viewer=Depends(require_admin), conn=Depends(get_conn)):
    text = db.get_setting(conn, "squad_lists") or squads.DEFAULT_SQUADS
    return render(request, "admin_squads.html", viewer, conn, text=text, report=None)


@app.post("/admin/squad-lists", response_class=HTMLResponse)
def apply_squad_lists(request: Request, text: str = Form(""), viewer=Depends(require_admin),
                      conn=Depends(get_conn)):
    report = squads.apply(conn, text)
    with db.transaction(conn):
        db.set_setting(conn, "squad_lists", text)
    return render(request, "admin_squads.html", viewer, conn, text=text, report=report)


@app.post("/admin/squad-lists/restore-names")
def restore_squad_names(viewer=Depends(require_admin), conn=Depends(get_conn)):
    text = db.get_setting(conn, "squad_lists") or squads.DEFAULT_SQUADS
    n = squads.restore_names(conn, text)
    return back("/admin/squad-lists", msg=f"Restored Cricsheet names for {n} player(s)")


@app.get("/admin/players", response_class=HTMLResponse)
def admin_players(request: Request, viewer=Depends(require_admin), conn=Depends(get_conn)):
    rows = conn.execute("SELECT * FROM players ORDER BY in_pool DESC, country, role_confirmed, display_name").fetchall()
    return render(request, "admin_players.html", viewer, conn, rows=rows)


@app.post("/admin/players")
async def save_players(request: Request, viewer=Depends(require_admin), conn=Depends(get_conn)):
    form = await request.form()
    ids = form.getlist("id")
    with db.transaction(conn):
        for pid in ids:
            role = form.get(f"role_{pid}")
            if role not in config.ROLES:
                continue
            conn.execute(
                "UPDATE players SET display_name = ?, role = ?, role_confirmed = 1, in_pool = ? WHERE id = ?",
                ((form.get(f"name_{pid}") or "").strip() or pid, role, 1 if form.get(f"pool_{pid}") else 0, pid))
        db.log(conn, f"Commissioner updated {len(ids)} player record(s)")
    return back("/admin/players", msg=f"Saved {len(ids)} players")
