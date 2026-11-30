"""Snake draft: order, validation, picks, undo."""
import random

from . import config, db, squad_rules


class DraftError(Exception):
    pass


def managers_in_order(conn) -> list:
    return conn.execute("SELECT * FROM managers ORDER BY draft_slot, id").fetchall()


def total_picks(conn) -> int:
    n = conn.execute("SELECT COUNT(*) FROM managers").fetchone()[0]
    return n * config.SQUAD_SIZE


def manager_for_pick(order: list, pick_no: int):
    """Snake: round 1 goes 1..N, round 2 goes N..1, and so on."""
    n = len(order)
    rnd, idx = divmod(pick_no - 1, n)
    if rnd % 2 == 1:
        idx = n - 1 - idx
    return order[idx], rnd + 1


def status(conn) -> str:
    return db.get_setting(conn, "draft_status", "setup")  # setup | live | paused | done


def randomise_order(conn):
    if status(conn) != "setup":
        raise DraftError("The draft order is fixed once the draft has started.")
    ids = [m["id"] for m in conn.execute("SELECT id FROM managers").fetchall()]
    random.shuffle(ids)
    with db.transaction(conn):
        for slot, mid in enumerate(ids, 1):
            conn.execute("UPDATE managers SET draft_slot = ? WHERE id = ?", (slot, mid))
        db.log(conn, "Draft order randomised")


def set_order(conn, manager_ids: list[int]):
    if status(conn) != "setup":
        raise DraftError("The draft order is fixed once the draft has started.")
    with db.transaction(conn):
        for slot, mid in enumerate(manager_ids, 1):
            conn.execute("UPDATE managers SET draft_slot = ? WHERE id = ?", (slot, mid))


def start(conn):
    order = managers_in_order(conn)
    if len(order) < 2:
        raise DraftError("Add at least two managers before starting the draft.")
    if any(m["draft_slot"] is None for m in order):
        randomise_order(conn)
    pool = conn.execute("SELECT COUNT(*) FROM players WHERE in_pool = 1").fetchone()[0]
    if pool < total_picks(conn):
        raise DraftError(f"The pool has {pool} players but the draft needs {total_picks(conn)}.")
    with db.transaction(conn):
        db.set_setting(conn, "draft_status", "live")
        db.log(conn, "Draft started")


def set_status(conn, value: str):
    with db.transaction(conn):
        db.set_setting(conn, "draft_status", value)
        db.log(conn, f"Draft status set to {value}")


def next_pick_no(conn) -> int:
    return conn.execute("SELECT COALESCE(MAX(pick_no), 0) + 1 FROM picks").fetchone()[0]


def on_the_clock(conn):
    if status(conn) not in ("live", "paused"):
        return None, None, None
    pick_no = next_pick_no(conn)
    if pick_no > total_picks(conn):
        return None, None, None
    manager, rnd = manager_for_pick(managers_in_order(conn), pick_no)
    return manager, pick_no, rnd


def squad_roles(conn, manager_id: int) -> list[str]:
    rows = conn.execute("SELECT p.role FROM squads s JOIN players p ON p.id = s.player_id "
                        "WHERE s.manager_id = ?", (manager_id,)).fetchall()
    return [r["role"] for r in rows]


def legal_pick_exists(conn, roles: list[str]) -> bool:
    available = {r["role"] for r in conn.execute(
        "SELECT DISTINCT role FROM players WHERE in_pool = 1 AND id NOT IN (SELECT player_id FROM squads)")}
    return any(squad_rules.can_add(roles, r) for r in available)


def make_pick(conn, player_id: str, *, by_manager_id: int | None = None, admin: bool = False):
    with db.transaction(conn):
        db.lock_draft(conn)
        if status(conn) != "live":
            raise DraftError("The draft is not live.")
        manager, pick_no, _ = on_the_clock(conn)
        if manager is None:
            raise DraftError("The draft is complete.")
        if not admin and by_manager_id != manager["id"]:
            raise DraftError(f"It's {manager['name']}'s pick.")
        player = conn.execute("SELECT * FROM players WHERE id = ? AND in_pool = 1", (player_id,)).fetchone()
        if not player:
            raise DraftError("That player isn't in the pool.")
        if conn.execute("SELECT 1 FROM squads WHERE player_id = ?", (player_id,)).fetchone():
            raise DraftError(f"{player['display_name']} has already been picked.")
        roles = squad_roles(conn, manager["id"])
        if not squad_rules.can_add(roles, player["role"]) and not (admin and not legal_pick_exists(conn, roles)):
            raise DraftError(
                f"Picking a {player['role']} now would leave {manager['name']} unable to meet the squad "
                f"minimums ({config.MIN_WK} WK, {config.MIN_BAT} BAT, {config.MIN_BOWL} BOWL; AR fills either).")
        conn.execute("INSERT INTO picks(pick_no, manager_id, player_id, made_by) VALUES (?, ?, ?, ?)",
                     (pick_no, manager["id"], player_id, "admin" if admin else "manager"))
        conn.execute("INSERT INTO squads(player_id, manager_id, via) VALUES (?, ?, 'draft')",
                     (player_id, manager["id"]))
        db.log(conn, f"Pick {pick_no}: {manager['name']} took {player['display_name']}"
                     + (" (entered by admin)" if admin else ""))
        if pick_no >= total_picks(conn):
            db.set_setting(conn, "draft_status", "done")
            db.log(conn, "Draft complete")
    return player


def undo_last(conn):
    with db.transaction(conn):
        db.lock_draft(conn)
        last = conn.execute("SELECT * FROM picks ORDER BY pick_no DESC LIMIT 1").fetchone()
        if not last:
            raise DraftError("No picks to undo.")
        conn.execute("DELETE FROM picks WHERE pick_no = ?", (last["pick_no"],))
        conn.execute("DELETE FROM squads WHERE player_id = ? AND via = 'draft'", (last["player_id"],))
        conn.execute("UPDATE managers SET captain_id = NULL WHERE captain_id = ?", (last["player_id"],))
        if status(conn) == "done":
            db.set_setting(conn, "draft_status", "live")
        db.log(conn, f"Pick {last['pick_no']} undone")


def reset(conn):
    with db.transaction(conn):
        conn.execute("DELETE FROM picks")
        conn.execute("DELETE FROM squads")
        conn.execute("UPDATE managers SET captain_id = NULL")
        db.set_setting(conn, "draft_status", "setup")
        db.log(conn, "Draft reset")
