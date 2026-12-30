"""FPL API client with an in-memory cache.

One "snapshot" holds everything the site needs: the league standings, the
season's gameweeks, and each manager's gameweek history. A manager's history
already carries points, bench points, transfer hits and chips per gameweek, so
a snapshot costs 2 + (number of managers) requests, made concurrently.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from app.config import settings

BASE_URL = settings.FPL_API_URL
USER_AGENT = "fpl-league-site/2.0"
MAX_STANDINGS_PAGES = 10  # 50 managers a page

log = logging.getLogger(__name__)


class FPLDataUnavailable(Exception):
    """The FPL API could not be reached and there is no cached data to fall back on."""


@dataclass(frozen=True, eq=False)
class Snapshot:
    league_id: int
    league_name: str
    standings: list[dict]
    events: list[dict]
    histories: dict[int, dict]
    fetched_at: datetime
    players: dict[int, dict] = field(default_factory=dict)  # id -> name, team, position


async def _get_json(client: httpx.AsyncClient, path: str) -> dict:
    response = await client.get(f"{BASE_URL}{path}")
    response.raise_for_status()
    return response.json()


async def _fetch_standings(client: httpx.AsyncClient, league_id: int) -> tuple[str, list[dict]]:
    results: list[dict] = []
    for page in range(1, MAX_STANDINGS_PAGES + 1):
        data = await _get_json(client, f"/leagues-classic/{league_id}/standings/?page_standings={page}")
        results.extend(data["standings"]["results"])
        if not data["standings"].get("has_next"):
            break
    return data["league"]["name"], results


def _client(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    headers = {"User-Agent": USER_AGENT}
    if settings.FPL_RELAY_SECRET:
        headers["X-Relay-Secret"] = settings.FPL_RELAY_SECRET
    return httpx.AsyncClient(
        timeout=15,
        headers=headers,
        limits=httpx.Limits(max_connections=6),
        follow_redirects=True,
        transport=transport,
    )


def _players(bootstrap: dict) -> dict[int, dict]:
    teams = {t["id"]: t["short_name"] for t in bootstrap.get("teams", [])}
    positions = {t["id"]: t["singular_name_short"] for t in bootstrap.get("element_types", [])}
    return {
        p["id"]: {
            "name": p["web_name"],
            "team": teams.get(p["team"], "?"),
            "pos": positions.get(p["element_type"], "?"),
            # Share of all FPL managers who own the player today, in %
            "owned": float(p.get("selected_by_percent") or 0),
        }
        for p in bootstrap.get("elements", [])
    }


async def fetch_snapshot(league_id: int, transport: httpx.AsyncBaseTransport | None = None) -> Snapshot:
    async with _client(transport) as client:
        bootstrap_task = asyncio.create_task(_get_json(client, "/bootstrap-static/"))
        try:
            league_name, standings = await _fetch_standings(client, league_id)
            histories = await asyncio.gather(
                *(_get_json(client, f"/entry/{row['entry']}/history/") for row in standings)
            )
            bootstrap = await bootstrap_task
        finally:
            bootstrap_task.cancel()

    return Snapshot(
        league_id=league_id,
        league_name=league_name,
        standings=standings,
        events=bootstrap["events"],
        histories={row["entry"]: history for row, history in zip(standings, histories)},
        fetched_at=datetime.now(timezone.utc),
        players=_players(bootstrap),
    )


async def fetch_gameweek_detail(
    entries: list[int], gw: int, transport: httpx.AsyncBaseTransport | None = None
) -> dict:
    """What some managers picked in one gameweek, and how every player scored.

    Returns {"live": {player id: stats}, "picks": {entry: picks}, "transfers": {entry: [transfers that gameweek]}}.
    """
    async with _client(transport) as client:
        live, picks, transfers = await asyncio.gather(
            _get_json(client, f"/event/{gw}/live/"),
            asyncio.gather(*(_get_json(client, f"/entry/{e}/event/{gw}/picks/") for e in entries)),
            asyncio.gather(*(_get_json(client, f"/entry/{e}/transfers/") for e in entries)),
        )
    return {
        "live": {el["id"]: el["stats"] for el in live["elements"]},
        "picks": dict(zip(entries, picks)),
        "transfers": {e: [t for t in ts if t["event"] == gw] for e, ts in zip(entries, transfers)},
    }


async def fetch_live_points(gw: int, transport: httpx.AsyncBaseTransport | None = None) -> dict[int, int]:
    """Every player's points in one gameweek: {player id: points}."""
    async with _client(transport) as client:
        live = await _get_json(client, f"/event/{gw}/live/")
    return {el["id"]: int(el["stats"]["total_points"]) for el in live["elements"]}


async def fetch_picks(entry: int, gw: int, transport: httpx.AsyncBaseTransport | None = None) -> dict:
    """One manager's 15 picks for a gameweek, after any automatic substitutions."""
    async with _client(transport) as client:
        return await _get_json(client, f"/entry/{entry}/event/{gw}/picks/")


async def fetch_squads(
    gw: int, entries: list[int], transport: httpx.AsyncBaseTransport | None = None
) -> tuple[dict[int, int], dict[int, dict]]:
    """Every player's points in a gameweek, and some managers' picks for it."""
    async with _client(transport) as client:
        live, picks = await asyncio.gather(
            _get_json(client, f"/event/{gw}/live/"),
            asyncio.gather(*(_get_json(client, f"/entry/{e}/event/{gw}/picks/") for e in entries)),
        )
    points = {el["id"]: int(el["stats"]["total_points"]) for el in live["elements"]}
    return points, dict(zip(entries, picks))


async def fetch_transfers(entries: list[int], transport: httpx.AsyncBaseTransport | None = None) -> dict[int, list[dict]]:
    """Every transfer each manager has made this season."""
    async with _client(transport) as client:
        transfers = await asyncio.gather(*(_get_json(client, f"/entry/{e}/transfers/") for e in entries))
    return dict(zip(entries, transfers))


class SnapshotCache:
    """Holds the latest snapshot; refetches when it is older than the TTL.

    If a refetch fails, the previous snapshot keeps being served (and
    `last_error` says why) until the FPL API answers again.
    """

    def __init__(
        self,
        league_id: int,
        ttl: float,
        refresh_cooldown: float,
        retry_after_error: float,
        transport: httpx.AsyncBaseTransport | None = None,
        clock=time.monotonic,
    ):
        self.league_id = league_id
        self.ttl = ttl
        self.refresh_cooldown = refresh_cooldown
        self.retry_after_error = retry_after_error
        self.transport = transport
        self.clock = clock
        self.snapshot: Snapshot | None = None
        self.last_error: str | None = None
        self._fetched_at = float("-inf")
        self._next_attempt_at = float("-inf")
        self._lock = asyncio.Lock()

    def _is_fresh(self) -> bool:
        return self.snapshot is not None and self.clock() - self._fetched_at < self.ttl

    async def get(self) -> Snapshot:
        if self._is_fresh() or (self.snapshot is not None and self.clock() < self._next_attempt_at):
            return self.snapshot
        async with self._lock:
            if self._is_fresh():  # another request refreshed it while we waited
                return self.snapshot
            if self.snapshot is not None and self.clock() < self._next_attempt_at:
                return self.snapshot
            return await self._refetch()

    async def refresh(self) -> str:
        """Refetch now, unless the data was fetched very recently.

        Returns "done", "cooldown" or "failed".
        """
        async with self._lock:
            if self.snapshot is not None and self.clock() - self._fetched_at < self.refresh_cooldown:
                return "cooldown"
            try:
                await self._refetch()
            except FPLDataUnavailable:
                return "failed"
            return "failed" if self.last_error else "done"

    async def _refetch(self) -> Snapshot:
        try:
            snapshot = await fetch_snapshot(self.league_id, transport=self.transport)
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            log.warning("FPL fetch failed: %r%s", exc, _response_details(exc))
            self.last_error = _describe(exc)
            self._next_attempt_at = self.clock() + self.retry_after_error
            if self.snapshot is None:
                raise FPLDataUnavailable(self.last_error) from exc
            return self.snapshot
        self.snapshot = snapshot
        self.last_error = None
        self._fetched_at = self.clock()
        return snapshot


def _response_details(exc: Exception) -> str:
    """Who answered a failed request, and what they said: shows in the logs
    whether a refusal came from FPL itself or a firewall in front of it."""
    if not isinstance(exc, httpx.HTTPStatusError):
        return ""
    r = exc.response
    headers = {k: v for k, v in r.headers.items() if k.lower() in ("server", "content-type", "cf-ray", "x-cache", "via")}
    body = " ".join(r.text[:300].split())
    return f" headers={headers} body={body!r}"


def _describe(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        if exc.response.status_code == 404:
            return "The FPL API doesn't recognise this league ID."
        if exc.response.status_code == 503:
            return "The FPL game is being updated."
        return f"The FPL API returned an error ({exc.response.status_code})."
    if isinstance(exc, httpx.TimeoutException):
        return "The FPL API took too long to respond."
    if isinstance(exc, httpx.HTTPError):
        return "Couldn't connect to the FPL API."
    return "The FPL API returned data in an unexpected shape."


cache = SnapshotCache(
    league_id=settings.LEAGUE_ID,
    ttl=settings.CACHE_TTL_SECONDS,
    refresh_cooldown=settings.REFRESH_COOLDOWN_SECONDS,
    retry_after_error=settings.RETRY_AFTER_ERROR_SECONDS,
)
