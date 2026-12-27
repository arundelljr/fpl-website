"""Managers' squads for one gameweek, listed under the home page cards.

How FPL's picks data behaves (checked against a real league, GW1-16 of 2026/27):
- points x multiplier, summed over all 15 picks, is the manager's gameweek score;
- after automatic substitutions, the player who came on sits in the XI and the
  player replaced is on the bench with multiplier 0;
- if the captain didn't play, the captain moves to the bench at x0 and the
  vice-captain gets x2 (x3 with a Triple Captain);
- with a Bench Boost the bench players have multiplier 1.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

import httpx

from app.services import fpl_api

POSITION_ORDER = {"GKP": 0, "DEF": 1, "MID": 2, "FWD": 3}


def build_squad(picks: dict, points: dict[int, int], players: dict[int, dict]) -> dict:
    """The starting XI (goalkeeper first, forwards last) and the bench, in bench order."""
    subs = picks.get("automatic_subs") or []
    came_on = {s["element_in"] for s in subs}
    went_off = {s["element_out"] for s in subs}
    triple_captain = picks.get("active_chip") == "3xc"

    def row(pick: dict) -> dict:
        element = pick["element"]
        player = players.get(element, {})
        pts = points.get(element, 0)
        if pick["is_captain"]:
            armband = "TC" if triple_captain else "C"
        elif pick["is_vice_captain"]:
            armband = "V"
        else:
            armband = None
        return {
            "name": player.get("name", f"Player #{element}"),
            "club": player.get("team", ""),
            "pos": player.get("pos", ""),
            "points": pts,
            "counted": pts * pick["multiplier"],
            "counts": pick["multiplier"] > 0,
            "armband": armband,
            "came_on": element in came_on,
            "went_off": element in went_off,
        }

    ordered = sorted(picks["picks"], key=lambda p: p["position"])
    starters = sorted(
        (row(p) for p in ordered if p["position"] <= 11),
        key=lambda r: POSITION_ORDER.get(r["pos"], len(POSITION_ORDER)),
    )
    bench = [row(p) for p in ordered if p["position"] > 11]
    return {
        "starters": starters,
        "bench": bench,
        "bench_boost": picks.get("active_chip") == "bboost",
        "total": sum(r["counted"] for r in starters + bench),
    }


@dataclass
class _Cached:
    value: object
    fetched_at: float
    final: bool


class SquadCache:
    """Picks and live points from FPL, cached.

    A gameweek whose scores are final won't change again, so its data is kept
    for good. Anything else is refetched after `ttl` seconds, like the rest of
    the site. Live points are shared by every manager in the same gameweek.
    """

    def __init__(self, ttl: float, clock: Callable[[], float] = time.monotonic):
        self.ttl = ttl
        self.clock = clock
        self._data: dict[tuple, _Cached] = {}

    async def _get(self, key: tuple, final: bool, fetch: Callable[[], Awaitable[object]]):
        hit = self._data.get(key)
        if hit and (hit.final or self.clock() - hit.fetched_at < self.ttl):
            return hit.value
        value = await fetch()
        self._data[key] = _Cached(value, self.clock(), final)
        return value

    async def squad(
        self,
        entry: int,
        gw: int,
        *,
        final: bool,
        players: dict[int, dict],
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> dict:
        points, picks = await asyncio.gather(
            self._get(("live", gw), final, lambda: fpl_api.fetch_live_points(gw, transport)),
            self._get(("picks", entry, gw), final, lambda: fpl_api.fetch_picks(entry, gw, transport)),
        )
        return build_squad(picks, points, players)
