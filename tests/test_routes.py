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


from app.services.roast import Roaster
from app.services.storage import LocalStore


class FakeWriter:
    def __init__(self):
        self.prompts = []

    async def __call__(self, prompt):
        self.prompts.append(prompt)
        return "Alice, that GW2 was a crime scene."


@pytest.fixture
def site(client, monkeypatch, tmp_path):
    """A client whose roasts come from a fake writer and are saved under tmp_path."""

    def use(writer=None):
        monkeypatch.setattr(main, "roaster", Roaster(LocalStore(tmp_path), writer, model="test"))
        return client(fpl_transport())

    return use


def test_home_defaults_to_current_gameweek(site):
    text = site(FakeWriter()).get("/").text
    assert '<option value="5" selected>Gameweek 5 (live)</option>' in text
    assert "so far" in text
    assert "The roast lands once this gameweek's final scores" in text


def test_home_shows_a_past_gameweek(site):
    text = site(FakeWriter()).get("/?gw=2").text
    assert '<option value="2" selected>Gameweek 2</option>' in text
    best, worst = text.split('gw-card-best', 1)[1].split('gw-card-worst', 1)
    assert "Cara" in best and "80" in best
    assert "Alice" in worst and "50 scored, −4 transfer hit" in worst and "Wildcard played" in worst
    assert 'data-roast-url="/roast/2"' in worst


def test_unknown_gameweek_falls_back_to_current(site):
    c = site(FakeWriter())
    for gw in ("99", "abc", "-1"):
        assert '<option value="5" selected>' in c.get(f"/?gw={gw}").text


def test_roast_is_written_on_request_then_shown_inline(site):
    writer = FakeWriter()
    c = site(writer)
    assert c.get("/roast/2").json() == {"status": "ready", "text": "Alice, that GW2 was a crime scene."}
    assert "Alice's XI" in writer.prompts[0]  # built from the real gameweek data

    text = c.get("/?gw=2").text
    assert "Alice, that GW2 was a crime scene." in text
    assert "data-roast-url" not in text  # nothing left to fetch
    c.get("/roast/2")
    assert len(writer.prompts) == 1


def test_no_roast_until_scores_are_final(site):
    writer = FakeWriter()
    c = site(writer)
    assert c.get("/roast/5").json() == {"status": "waiting"}
    assert c.get("/roast/9").status_code == 404
    assert writer.prompts == []


def test_roasts_switched_off(site):
    c = site(writer=None)
    assert "Roasts aren't switched on yet." in c.get("/?gw=2").text
    assert c.get("/roast/2").json() == {"status": "disabled"}
