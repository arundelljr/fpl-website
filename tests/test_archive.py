import asyncio

import httpx
import pytest

from app.services.archive import ArchiveIncomplete, Gameweek, GameweekArchive, squad_from_api
from app.services.storage import LocalStore
from tests.conftest import PICKS, fpl_transport


def load(archive, wanted, transport):
    return asyncio.run(archive.load(wanted, transport=transport))


def test_each_gameweek_is_fetched_once_then_read_from_the_store(tmp_path):
    calls = []
    archive = GameweekArchive(LocalStore(tmp_path), league_id=99)
    weeks = load(archive, {1: {1, 2}, 2: {1, 2, 3}}, fpl_transport(calls=calls))

    assert sorted(calls) == sorted([
        "/entry/1/transfers/", "/entry/2/transfers/", "/entry/3/transfers/",
        "/event/1/live/", "/entry/1/event/1/picks/", "/entry/2/event/1/picks/",
        "/event/2/live/", "/entry/1/event/2/picks/", "/entry/2/event/2/picks/", "/entry/3/event/2/picks/",
    ])
    assert (tmp_path / "gameweeks/league-99/gw-02.json").exists()
    assert weeks[2].points[40] == 15 and set(weeks[2].squads) == {1, 2, 3}
    assert weeks[2].transfers[1] == ((40, 30),) and weeks[1].transfers[1] == ((20, 40),)  # each in its own week

    # Same visitor again: memory. A restarted server: the store. Neither asks FPL.
    load(archive, {1: {1, 2}}, fpl_transport(calls=calls))
    restarted = GameweekArchive(LocalStore(tmp_path), league_id=99)
    calls.clear()
    assert load(restarted, {1: {1, 2}, 2: {1, 2, 3}}, fpl_transport(calls=calls)) == weeks
    assert calls == []


def test_a_manager_who_joins_later_is_fetched_alone(tmp_path):
    archive = GameweekArchive(LocalStore(tmp_path), league_id=99)
    load(archive, {2: {1, 2}}, fpl_transport())
    calls = []
    weeks = load(GameweekArchive(LocalStore(tmp_path), league_id=99), {2: {1, 2, 3}}, fpl_transport(calls=calls))
    assert sorted(calls) == ["/entry/3/event/2/picks/", "/entry/3/transfers/", "/event/2/live/"]
    assert set(weeks[2].squads) == {1, 2, 3}


def test_fpl_failing_keeps_what_was_fetched(tmp_path):
    working = fpl_transport()

    def gw3_down(request: httpx.Request) -> httpx.Response:
        if "/event/3/" in request.url.path:
            return httpx.Response(503)
        return working.handle_request(request)

    archive = GameweekArchive(LocalStore(tmp_path), league_id=99)
    with pytest.raises(ArchiveIncomplete):
        load(archive, {2: {1}, 3: {1}}, httpx.MockTransport(gw3_down))
    assert (tmp_path / "gameweeks/league-99/gw-02.json").exists()
    assert not (tmp_path / "gameweeks/league-99/gw-03.json").exists()

    calls = []
    load(archive, {2: {1}, 3: {1}}, fpl_transport(calls=calls))
    assert "/entry/1/event/2/picks/" not in calls and "/event/3/live/" in calls


def test_saved_format_round_trips():
    gw = Gameweek(4, {10: 6, 20: -1}, {1: squad_from_api(PICKS)}, {1: ((40, 30),)})
    assert Gameweek.from_json(gw.to_json()) == gw


def test_picked_xi_is_the_team_before_automatic_subs():
    squad = squad_from_api(PICKS)  # Gabriel (50) came on for Havertz (30)
    assert [p.element for p in squad.picked_xi] == [10, 20, 30]
