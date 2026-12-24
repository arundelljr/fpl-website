import pytest
from fastapi.testclient import TestClient

from app import main
from app.services import fpl_api
from app.services.fpl_api import SnapshotCache
from tests.conftest import fpl_transport


@pytest.fixture
def client(monkeypatch):
    def use(transport):
        cache = SnapshotCache(league_id=99, ttl=900, refresh_cooldown=60, retry_after_error=60, transport=transport)
        monkeypatch.setattr(fpl_api, "cache", cache)
        main.build_stats.cache_clear()
        return TestClient(main.app)

    return use


@pytest.mark.parametrize(
    "path, expected",
    [
        ("/", "Welcome to"),
        ("/league_tables", "Projected Final Total"),
        ("/scoring_info", "46 (GW2), 40 (GW4)"),
        ("/season_tracker", 'id="rank-data"'),
    ],
)
def test_pages_render(client, path, expected):
    response = client(fpl_transport()).get(path)
    assert response.status_code == 200
    assert expected in response.text
    assert "Test League" in response.text
    assert "Gameweek 5 · in progress" in response.text


def test_names_are_escaped(client, monkeypatch):
    from tests import conftest

    monkeypatch.setitem(conftest.STANDINGS[0], "player_name", "<script>alert(1)</script>")
    text = client(fpl_transport()).get("/season_tracker").text
    assert "<script>alert(1)</script>" not in text


def test_error_page_when_fpl_is_unreachable(client):
    response = client(fpl_transport(fail=True)).get("/league_tables")
    assert response.status_code == 503
    assert "The FPL game is being updated." in response.text


def test_refresh_only_redirects_to_site_pages(client):
    c = client(fpl_transport())
    c.get("/")
    response = c.post("/refresh?next=/scoring_info", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "/scoring_info?refresh=cooldown")
    response = c.post("/refresh?next=https://example.com", follow_redirects=False)
    assert response.headers["location"] == "/?refresh=cooldown"
