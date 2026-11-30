"""Role requirements for squads and the counting XI."""
from itertools import combinations

from . import config


def shortfall(roles: list[str]) -> int:
    """How many more players (at minimum) are needed to meet the role minimums.

    All-rounders fill batting or bowling gaps; extra keepers count as batters.
    """
    wk = roles.count("WK")
    bat = roles.count("BAT") + max(0, wk - config.MIN_WK)
    bowl = roles.count("BOWL")
    ar = roles.count("AR")
    need_wk = max(0, config.MIN_WK - wk)
    need_bat = max(0, config.MIN_BAT - bat)
    need_bowl = max(0, config.MIN_BOWL - bowl)
    ar_used = min(ar, need_bat + need_bowl)
    return need_wk + need_bat + need_bowl - ar_used


def valid_xi(roles: list[str]) -> bool:
    return shortfall(roles) == 0


def can_add(current_roles: list[str], new_role: str, squad_size: int = None) -> bool:
    """Would adding new_role still leave room to complete a legal squad?"""
    squad_size = squad_size or config.SQUAD_SIZE
    roles = current_roles + [new_role]
    if len(roles) > squad_size:
        return False
    return shortfall(roles) <= squad_size - len(roles)


def best_xi(players: list[dict], size: int = None) -> list[dict]:
    """Pick the highest-scoring legal XI from a squad.

    players: dicts with 'role' and 'score'. Returns the chosen players. If no
    legal XI exists (e.g. a squad edited by hand), falls back to the top `size`.
    """
    size = size or config.XI_SIZE
    if len(players) <= size:
        return list(players)
    best, best_score = None, None
    for combo in combinations(players, size):
        if not valid_xi([p["role"] for p in combo]):
            continue
        s = sum(p["score"] for p in combo)
        if best_score is None or s > best_score:
            best, best_score = combo, s
    if best is None:
        return sorted(players, key=lambda p: p["score"], reverse=True)[:size]
    return list(best)
