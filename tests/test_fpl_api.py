import asyncio

import pytest

from app.services.fpl_api import FPLDataUnavailable, SnapshotCache, fetch_snapshot
from tests.conftest import fpl_transport


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make_cache(transport, clock):
    return SnapshotCache(league_id=99, ttl=900, refresh_cooldown=60, retry_after_error=60, transport=transport, clock=clock)


def test_snapshot_needs_one_history_request_per_manager():
    calls = []
    snapshot = asyncio.run(fetch_snapshot(99, transport=fpl_transport(calls=calls)))
    assert snapshot.league_name == "Test League"
    assert sorted(snapshot.histories) == [1, 2, 3]
    assert len(snapshot.events) == 6
    assert sorted(calls) == sorted([
        "/bootstrap-static/",
        "/leagues-classic/99/standings/",
        "/entry/1/history/",
        "/entry/2/history/",
        "/entry/3/history/",
    ])


def test_cache_reuses_data_until_ttl_expires():
    calls, clock = [], FakeClock()
    cache = make_cache(fpl_transport(calls=calls), clock)

    first = asyncio.run(cache.get())
    clock.now += 899
    assert asyncio.run(cache.get()) is first
    assert len(calls) == 5

    clock.now += 2
    assert asyncio.run(cache.get()) is not first
    assert len(calls) == 10


def test_stale_data_is_served_when_fpl_is_down():
    clock = FakeClock()
    cache = make_cache(fpl_transport(), clock)
    first = asyncio.run(cache.get())

    cache.transport = fpl_transport(fail=True)
    clock.now += 1000
    assert asyncio.run(cache.get()) is first
    assert cache.last_error == "The FPL game is being updated."

    # Doesn't retry on every page view while FPL is down
    calls = []
    cache.transport = fpl_transport(fail=True, calls=calls)
    clock.now += 30
    asyncio.run(cache.get())
    assert calls == []

    # Recovers once FPL answers again
    cache.transport = fpl_transport()
    clock.now += 31
    assert asyncio.run(cache.get()) is not first
    assert cache.last_error is None


def test_no_data_at_all_raises():
    cache = make_cache(fpl_transport(fail=True), FakeClock())
    with pytest.raises(FPLDataUnavailable):
        asyncio.run(cache.get())


def test_unknown_league_explains_itself():
    cache = make_cache(fpl_transport(league_id=12345), FakeClock())
    with pytest.raises(FPLDataUnavailable, match="doesn't recognise this league ID"):
        asyncio.run(cache.get())


def test_manual_refresh_has_a_cooldown():
    clock = FakeClock()
    cache = make_cache(fpl_transport(), clock)
    asyncio.run(cache.get())

    clock.now += 30
    assert asyncio.run(cache.refresh()) == "cooldown"
    clock.now += 31
    assert asyncio.run(cache.refresh()) == "done"

    cache.transport = fpl_transport(fail=True)
    clock.now += 61
    assert asyncio.run(cache.refresh()) == "failed"


def test_relay_secret_is_sent_only_when_set(monkeypatch):
    import httpx

    from app.services import fpl_api

    seen = []

    def handler(request):
        seen.append(request.headers.get("x-relay-secret"))
        return httpx.Response(200, json={})

    async def call():
        async with fpl_api._client(httpx.MockTransport(handler)) as client:
            await client.get("https://relay.example/api/bootstrap-static/")

    asyncio.run(call())
    monkeypatch.setattr(fpl_api.settings, "FPL_RELAY_SECRET", "s3cret")
    asyncio.run(call())
    assert seen == [None, "s3cret"]
