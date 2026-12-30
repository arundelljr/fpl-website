"""Every manager's squad for each gameweek with final scores, saved for good.

Once FPL has confirmed a gameweek's scores (bonus points included), its picks,
player points and transfers never change. So each one is fetched from FPL
once, saved to the JSON store (the Cloud Storage bucket on Cloud Run, a local
folder otherwise) and read back from there after that. A new gameweek costs
one request for player points plus two per manager; the whole season so far
costs that once, on the first visit after it's deployed.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import httpx

from app.services import fpl_api
from app.services.storage import JSONStore

log = logging.getLogger(__name__)

FORMAT_VERSION = 1


@dataclass(frozen=True)
class Pick:
    element: int
    position: int  # 1-11 the team that counted (after automatic subs), 12-15 the bench
    multiplier: int  # 0 benched, 1 counted, 2 captain, 3 triple captain
    is_captain: bool
    is_vice_captain: bool


@dataclass(frozen=True)
class Squad:
    chip: str | None  # "wildcard", "freehit", "bboost", "3xc" or None
    picks: tuple[Pick, ...]
    subs: tuple[tuple[int, int], ...]  # automatic substitutions: (player out, player in)

    @property
    def elements(self) -> set[int]:
        return {p.element for p in self.picks}

    @property
    def picked_xi(self) -> list[Pick]:
        """The starting XI as the manager picked it, before automatic subs."""
        came_on = {i for _, i in self.subs}
        went_off = {o for o, _ in self.subs}
        return [p for p in self.picks if (p.position <= 11 and p.element not in came_on) or p.element in went_off]


@dataclass(frozen=True)
class Gameweek:
    gw: int
    points: dict[int, int]  # every player's points
    squads: dict[int, Squad]  # by manager entry
    transfers: dict[int, tuple[tuple[int, int], ...]]  # by entry: (player out, player in) for this gameweek

    def to_json(self) -> dict:
        return {
            "version": FORMAT_VERSION,
            "gw": self.gw,
            "points": {str(k): v for k, v in self.points.items()},
            "squads": {
                str(entry): {
                    "chip": s.chip,
                    "picks": [[p.element, p.position, p.multiplier, p.is_captain, p.is_vice_captain] for p in s.picks],
                    "subs": [list(sub) for sub in s.subs],
                }
                for entry, s in self.squads.items()
            },
            "transfers": {str(entry): [list(t) for t in ts] for entry, ts in self.transfers.items()},
        }

    @classmethod
    def from_json(cls, data: dict) -> Gameweek:
        return cls(
            gw=int(data["gw"]),
            points={int(k): int(v) for k, v in data["points"].items()},
            squads={
                int(entry): Squad(
                    chip=s["chip"],
                    picks=tuple(Pick(int(e), int(pos), int(m), bool(c), bool(v)) for e, pos, m, c, v in s["picks"]),
                    subs=tuple((int(o), int(i)) for o, i in s["subs"]),
                )
                for entry, s in data["squads"].items()
            },
            transfers={int(entry): tuple((int(o), int(i)) for o, i in ts) for entry, ts in data["transfers"].items()},
        )


def squad_from_api(picks: dict) -> Squad:
    return Squad(
        chip=picks.get("active_chip"),
        picks=tuple(
            Pick(p["element"], p["position"], p["multiplier"], p["is_captain"], p["is_vice_captain"])
            for p in picks["picks"]
        ),
        subs=tuple((s["element_out"], s["element_in"]) for s in picks.get("automatic_subs") or []),
    )


class ArchiveIncomplete(Exception):
    """Some gameweeks couldn't be fetched from FPL. Those that could are saved."""


class GameweekArchive:
    def __init__(self, store: JSONStore, league_id: int):
        self.store = store
        self.league_id = league_id
        self._memory: dict[int, Gameweek] = {}
        self._lock = asyncio.Lock()

    def key(self, gw: int) -> str:
        return f"gameweeks/league-{self.league_id}/gw-{gw:02d}.json"

    def _complete(self, gw: int, entries: set[int]) -> Gameweek | None:
        saved = self._memory.get(gw)
        return saved if saved and entries <= saved.squads.keys() else None

    async def load(
        self, wanted: dict[int, set[int]], transport: httpx.AsyncBaseTransport | None = None
    ) -> dict[int, Gameweek]:
        """Gameweeks with final scores, each with the squads of the managers
        who played it: `wanted` maps gameweek -> those managers' entries.

        Raises ArchiveIncomplete if FPL can't be reached for one that isn't saved yet.
        """
        if all(self._complete(gw, entries) for gw, entries in wanted.items()):
            return {gw: self._memory[gw] for gw in wanted}
        async with self._lock:  # one visitor fetches; anyone else waits for it
            await self._read_saved([gw for gw, entries in wanted.items() if not self._complete(gw, entries)])
            missing = {gw: entries for gw, entries in wanted.items() if not self._complete(gw, entries)}
            if missing:
                await self._fetch(missing, transport)
        return {gw: self._memory[gw] for gw in wanted}

    async def _read_saved(self, gws: list[int]) -> None:
        async def read(gw: int) -> None:
            try:
                data = await self.store.get(self.key(gw))
                if data and data.get("version") == FORMAT_VERSION:
                    self._memory[gw] = Gameweek.from_json(data)
            except Exception:
                log.exception("Couldn't read saved gameweek %s", gw)

        await asyncio.gather(*(read(gw) for gw in gws if gw not in self._memory))

    async def _fetch(self, missing: dict[int, set[int]], transport: httpx.AsyncBaseTransport | None) -> None:
        """Fetch what's missing, a gameweek at a time, saving each as it arrives."""
        to_fetch = {
            gw: sorted(entries - (self._memory[gw].squads.keys() if gw in self._memory else set()))
            for gw, entries in missing.items()
        }
        try:
            # One request per manager covers their transfers for the whole season
            transfers = await fpl_api.fetch_transfers(sorted(set().union(*to_fetch.values())), transport)
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            log.warning("Transfers fetch failed: %r%s", exc, fpl_api._response_details(exc))
            raise ArchiveIncomplete(sorted(missing)) from exc

        failed = []
        for gw, entries in sorted(to_fetch.items()):
            saved = self._memory.get(gw)
            try:
                points, picks = await fpl_api.fetch_squads(gw, entries, transport)
                squads = {e: squad_from_api(p) for e, p in picks.items()}
            except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
                log.warning("Squads fetch for GW%s failed: %r%s", gw, exc, fpl_api._response_details(exc))
                failed.append(gw)
                continue
            gameweek = Gameweek(
                gw=gw,
                points=points,
                squads={**(saved.squads if saved else {}), **squads},
                transfers={
                    **(saved.transfers if saved else {}),
                    **{
                        e: tuple((t["element_out"], t["element_in"]) for t in transfers.get(e, []) if t["event"] == gw)
                        for e in entries
                    },
                },
            )
            self._memory[gw] = gameweek
            try:
                await self.store.put(self.key(gw), gameweek.to_json())
            except Exception:
                log.exception("Couldn't save gameweek %s; keeping it in memory", gw)
        if failed:
            raise ArchiveIncomplete(failed)
