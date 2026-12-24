"""Synthetic FPL API data shared by the tests.

Three managers over a six-gameweek "season": GW1-4 finished, GW5 in progress,
GW6 not started. Cara joined in GW2. Alice played the wildcard twice (once
per half-season) plus a triple captain; Ben played a bench boost.
"""

import copy

import httpx
import pytest


def _gw(event, points, total, bench=0, hits=0):
    return {
        "event": event,
        "points": points,
        "total_points": total,
        "points_on_bench": bench,
        "event_transfers_cost": hits,
    }


def make_events(current=5, finished_through=4, count=6):
    return [
        {"id": i, "is_current": i == current, "finished": i <= finished_through, "data_checked": i <= finished_through}
        for i in range(1, count + 1)
    ]


STANDINGS = [
    {"entry": 2, "player_name": "Ben", "entry_name": "Ben's Bargains", "rank": 1, "rank_sort": 1, "total": 255, "event_total": 35},
    {"entry": 1, "player_name": "Alice", "entry_name": "Alice's XI", "rank": 2, "rank_sort": 2, "total": 250, "event_total": 30},
    {"entry": 3, "player_name": "Cara", "entry_name": "Cara Carries", "rank": 3, "rank_sort": 3, "total": 230, "event_total": 30},
]

HISTORIES = {
    1: {
        "current": [
            _gw(1, 60, 60, bench=5),
            _gw(2, 50, 110, bench=10, hits=4),
            _gw(3, 70, 180, bench=2),
            _gw(4, 40, 220, bench=10),
            _gw(5, 30, 250),
        ],
        "chips": [
            {"name": "wildcard", "event": 2},
            {"name": "3xc", "event": 3},
            {"name": "wildcard", "event": 4},
        ],
    },
    2: {
        "current": [
            _gw(1, 70, 70, bench=1),
            _gw(2, 50, 120, bench=3),
            _gw(3, 55, 175, bench=12),
            _gw(4, 45, 220),
            _gw(5, 35, 255),
        ],
        "chips": [{"name": "bboost", "event": 3}],
    },
    3: {
        "current": [
            _gw(2, 80, 80),
            _gw(3, 70, 150, bench=4),
            _gw(4, 50, 200, bench=4),
            _gw(5, 30, 230),
        ],
        "chips": [],
    },
}


@pytest.fixture
def league_data():
    return {
        "league_name": "Test League",
        "standings": copy.deepcopy(STANDINGS),
        "events": make_events(),
        "histories": copy.deepcopy(HISTORIES),
    }


def fpl_transport(league_id=99, fail=False, calls=None):
    """A mock FPL API. `calls` (a list) records each requested path."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api")
        if calls is not None:
            calls.append(path)
        if fail:
            return httpx.Response(503, text="The game is being updated.")
        if path == "/bootstrap-static/":
            return httpx.Response(200, json={"events": make_events()})
        if path == f"/leagues-classic/{league_id}/standings/":
            return httpx.Response(
                200,
                json={"league": {"name": "Test League"}, "standings": {"results": STANDINGS, "has_next": False}},
            )
        if path.startswith("/entry/") and path.endswith("/history/"):
            return httpx.Response(200, json=HISTORIES[int(path.split("/")[2])])
        return httpx.Response(404)

    return httpx.MockTransport(handler)
