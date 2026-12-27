import asyncio

from app.services.squads import SquadCache, build_squad
from tests.conftest import fpl_transport

PLAYERS = {
    1: {"name": "Raya", "team": "ARS", "pos": "GKP"},
    2: {"name": "Haaland", "team": "MCI", "pos": "FWD"},
    3: {"name": "Saliba", "team": "ARS", "pos": "DEF"},
    4: {"name": "Palmer", "team": "CHE", "pos": "MID"},
    5: {"name": "Pope", "team": "NEW", "pos": "GKP"},
    6: {"name": "Gvardiol", "team": "MCI", "pos": "DEF"},
}
POINTS = {1: 6, 2: 9, 3: 2, 4: 0, 5: 1, 6: 7}


def pick(element, position, multiplier=1, captain=False, vice=False):
    return {
        "element": element,
        "position": position,
        "multiplier": multiplier,
        "is_captain": captain,
        "is_vice_captain": vice,
    }


def picks(chip=None, subs=(), bench_multiplier=0):
    # Listed out of order on purpose, with a forward before a defender in the XI
    return {
        "active_chip": chip,
        "automatic_subs": list(subs),
        "picks": [
            pick(5, 12, bench_multiplier),
            pick(2, 2, 2, captain=True),
            pick(1, 1),
            pick(3, 3, vice=True),
            pick(6, 4),
            pick(4, 13, bench_multiplier),
        ],
    }


def names(rows):
    return [r["name"] for r in rows]


def test_xi_runs_goalkeeper_to_forwards_and_bench_keeps_its_order():
    squad = build_squad(picks(), POINTS, PLAYERS)
    assert names(squad["starters"]) == ["Raya", "Saliba", "Gvardiol", "Haaland"]
    assert names(squad["bench"]) == ["Pope", "Palmer"]


def test_captain_counts_double_and_the_bench_doesnt_count():
    squad = build_squad(picks(), POINTS, PLAYERS)
    haaland = squad["starters"][-1]
    assert (haaland["armband"], haaland["points"], haaland["counted"]) == ("C", 9, 18)
    assert squad["starters"][1]["armband"] == "V"
    assert [(r["counts"], r["points"]) for r in squad["bench"]] == [(False, 1), (False, 0)]
    assert squad["total"] == 6 + 18 + 2 + 7
    assert not squad["bench_boost"]


def test_triple_captain_and_bench_boost():
    tc = build_squad({**picks(chip="3xc"), "picks": [pick(2, 1, 3, captain=True)]}, POINTS, PLAYERS)
    assert (tc["starters"][0]["armband"], tc["total"]) == ("TC", 27)

    bb = build_squad(picks(chip="bboost", bench_multiplier=1), POINTS, PLAYERS)
    assert bb["bench_boost"] and all(r["counts"] for r in bb["bench"])
    assert bb["total"] == 6 + 18 + 2 + 7 + 1 + 0


def test_automatic_substitutions_are_marked():
    squad = build_squad(picks(subs=[{"element_in": 6, "element_out": 4}]), POINTS, PLAYERS)
    gvardiol = next(r for r in squad["starters"] if r["name"] == "Gvardiol")
    palmer = next(r for r in squad["bench"] if r["name"] == "Palmer")
    assert gvardiol["came_on"] and not gvardiol["went_off"]
    assert palmer["went_off"] and not palmer["came_on"]


def test_unknown_player_still_listed():
    squad = build_squad({"picks": [pick(999, 1)]}, {999: 3}, PLAYERS)
    assert (squad["starters"][0]["name"], squad["total"]) == ("Player #999", 3)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def fetch_count(calls, kind):
    return sum(1 for path in calls if path.startswith(kind))


def test_final_gameweek_is_fetched_once_and_live_points_are_shared():
    calls, clock = [], Clock()
    cache = SquadCache(ttl=60, clock=clock)
    transport = fpl_transport(calls=calls)

    async def run():
        for entry in (1, 2):
            await cache.squad(entry, 4, final=True, players={}, transport=transport)
        clock.now = 10_000
        await cache.squad(1, 4, final=True, players={}, transport=transport)

    asyncio.run(run())
    assert fetch_count(calls, "/event/4/live/") == 1
    assert fetch_count(calls, "/entry/") == 2


def test_live_gameweek_is_refetched_after_the_ttl():
    calls, clock = [], Clock()
    cache = SquadCache(ttl=60, clock=clock)
    transport = fpl_transport(calls=calls)

    async def run():
        await cache.squad(1, 5, final=False, players={}, transport=transport)
        clock.now = 30
        await cache.squad(1, 5, final=False, players={}, transport=transport)
        clock.now = 61
        await cache.squad(1, 5, final=False, players={}, transport=transport)

    asyncio.run(run())
    assert fetch_count(calls, "/event/5/live/") == 2
    assert fetch_count(calls, "/entry/1/event/5/picks/") == 2
