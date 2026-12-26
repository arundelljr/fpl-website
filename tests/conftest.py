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


BOOTSTRAP = {
    "events": make_events(),
    "teams": [{"id": 1, "short_name": "ARS"}, {"id": 2, "short_name": "MCI"}],
    "element_types": [{"id": 1, "singular_name_short": "GKP"}, {"id": 4, "singular_name_short": "FWD"}],
    "elements": [
        {"id": 10, "web_name": "Raya", "team": 1, "element_type": 1},
        {"id": 20, "web_name": "Haaland", "team": 2, "element_type": 4},
        {"id": 30, "web_name": "Havertz", "team": 1, "element_type": 4},
        {"id": 40, "web_name": "Doku", "team": 2, "element_type": 4},
        {"id": 50, "web_name": "Gabriel", "team": 1, "element_type": 1},
    ],
}

# Everyone's GW2 and GW4 picks look the same; the roast tests only read Alice's.
PICKS = {
    "active_chip": None,
    "automatic_subs": [{"element_in": 50, "element_out": 30}],
    "picks": [
        {"element": 10, "position": 1, "multiplier": 1, "is_captain": False, "is_vice_captain": False},
        {"element": 20, "position": 2, "multiplier": 2, "is_captain": True, "is_vice_captain": False},
        {"element": 30, "position": 3, "multiplier": 1, "is_captain": False, "is_vice_captain": True},
        {"element": 50, "position": 12, "multiplier": 0, "is_captain": False, "is_vice_captain": False},
    ],
}

LIVE = {
    "elements": [
        {"id": 10, "stats": {"total_points": 6, "minutes": 90}},
        {"id": 20, "stats": {"total_points": 2, "minutes": 90}},
        {"id": 30, "stats": {"total_points": 0, "minutes": 0}},
        {"id": 40, "stats": {"total_points": 15, "minutes": 90}},
        {"id": 50, "stats": {"total_points": 1, "minutes": 90}},
    ]
}

TRANSFERS = [
    {"event": 2, "element_out": 40, "element_in": 30},
    {"event": 1, "element_out": 20, "element_in": 40},
]


def fpl_transport(league_id=99, fail=False, calls=None):
    """A mock FPL API. `calls` (a list) records each requested path."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api")
        if calls is not None:
            calls.append(path)
        if fail:
            return httpx.Response(503, text="The game is being updated.")
        if path == "/bootstrap-static/":
            return httpx.Response(200, json=BOOTSTRAP)
        if path == f"/leagues-classic/{league_id}/standings/":
            return httpx.Response(
                200,
                json={"league": {"name": "Test League"}, "standings": {"results": STANDINGS, "has_next": False}},
            )
        if path.startswith("/entry/") and path.endswith("/history/"):
            return httpx.Response(200, json=HISTORIES[int(path.split("/")[2])])
        if path.startswith("/entry/") and path.endswith("/picks/"):
            return httpx.Response(200, json=PICKS)
        if path.startswith("/entry/") and path.endswith("/transfers/"):
            return httpx.Response(200, json=TRANSFERS)
        if path.startswith("/event/") and path.endswith("/live/"):
            return httpx.Response(200, json=LIVE)
        return httpx.Response(404)

    return httpx.MockTransport(handler)
