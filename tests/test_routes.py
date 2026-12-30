import pytest
from fastapi.testclient import TestClient

from app import main
from app.services import fpl_api
from app.services.archive import GameweekArchive
from app.services.fpl_api import SnapshotCache
from app.services.squads import SquadCache
from app.services.storage import LocalStore
from tests.conftest import fpl_transport


@pytest.fixture
def client(monkeypatch, tmp_path):
    def use(transport):
        cache = SnapshotCache(league_id=99, ttl=900, refresh_cooldown=60, retry_after_error=60, transport=transport)
        monkeypatch.setattr(fpl_api, "cache", cache)
        monkeypatch.setattr(main, "squads", SquadCache(ttl=900))
        monkeypatch.setattr(main, "archive", GameweekArchive(LocalStore(tmp_path / "archive"), league_id=99))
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
        ("/scouting_report", "Captain Regret"),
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


def test_cards_have_a_squad_toggle_per_manager(site):
    text = site(FakeWriter()).get("/?gw=2").text
    best, worst = text.split("gw-card-best", 1)[1].split("gw-card-worst", 1)
    assert 'data-squad-url="/squad/2/3"' in best and "Cara's squad" in best
    assert 'data-squad-url="/squad/2/1"' in worst and "Alice's squad" in worst
    assert "js/squad.js" in text


def test_squad_lists_the_team_with_points(client):
    response = client(fpl_transport()).get("/squad/4/1")
    assert response.status_code == 200
    text = response.text
    assert "Alice's squad, gameweek 4" in text
    assert "Haaland" in text and ">C</abbr>" in text
    assert "didn't play" in text and "auto-sub" in text
    # Raya 6 + Haaland 2 x2 + Havertz 0; Gabriel on the bench doesn't count
    assert '<th scope="row" colspan="3">Total</th><td class="num">10</td>' in text


@pytest.mark.parametrize("path", ["/squad/4/999", "/squad/1/3", "/squad/99/1"])
def test_no_squad_outside_the_league_or_its_gameweeks(client, path):
    response = client(fpl_transport()).get(path)
    assert response.status_code == 404
    assert "No squad for this gameweek." in response.text


def test_squad_says_so_when_fpl_fails(client):
    c = client(fpl_transport())
    c.get("/")  # the league data loads fine...
    fpl_api.cache.transport = fpl_transport(fail=True)  # ...then FPL goes down
    response = c.get("/squad/4/1")
    assert response.status_code == 503
    assert "get this squad from FPL just now" in response.text


def test_chip_scores_have_a_half_season_dropdown(client):
    c = client(fpl_transport())
    text = c.get("/scoring_info").text
    assert '<option value="1" selected>First half · GW1–19</option>' in text
    assert '<div data-choice="1" >' in text and '<div data-choice="2" hidden>' in text
    assert "The second set of chips arrives in GW20." in text
    assert "js/table_choice.js" in text

    text = c.get("/scoring_info?chips=2").text  # what the Show button sends without JavaScript
    assert '<option value="2" selected>Second half · GW20–' in text
    assert '<div data-choice="1" hidden>' in text

    assert '<option value="1" selected>' in c.get("/scoring_info?chips=nope").text


def test_scouting_report_covers_the_final_gameweeks(client, tmp_path):
    c = client(fpl_transport())
    text = c.get("/scouting_report").text
    assert "Who we've picked, captained and missed, GW1–4" in text
    for title in ["Differentials of the Season", "Differential of the Week", "Most Selected", "Most Captained",
                  "The One That Got Away", "Transfers", "Hivemind"]:
        assert f'<h2 class="card-title">{title}</h2>' in text
    # Everyone has the same squad in the test data: Haaland is in all of them
    assert "100%" in text and "No low-owned player has gained anyone points yet." in text
    saved = sorted(p.name for p in (tmp_path / "archive/gameweeks/league-99").iterdir())
    assert saved == ["gw-01.json", "gw-02.json", "gw-03.json", "gw-04.json"]  # not GW5, still in progress

    assert '<option value="worst" selected>Worst</option>' in c.get("/scouting_report?transfers=worst").text


def test_scouting_report_says_so_when_fpl_fails(client):
    c = client(fpl_transport())
    c.get("/")  # the league data loads fine...
    fpl_api.cache.transport = fpl_transport(fail=True)  # ...then FPL goes down before any squads are saved
    response = c.get("/scouting_report")
    assert response.status_code == 200
    assert "get everyone's squads from FPL just now" in response.text


def test_home_shows_the_differential_of_the_week_once_final(site):
    c = site(FakeWriter())
    assert "Nobody gained on the league from a low-owned player this week." in c.get("/?gw=4").text
    assert "Picked once this gameweek's final scores are confirmed." in c.get("/").text  # GW5 is live


def test_roast_gets_the_season_so_far(site):
    writer = FakeWriter()
    site(writer).get("/roast/2")
    prompt = writer.prompts[0]
    assert "Alice's season so far (GW1–2), from every squad they picked:" in prompt
    # Raya (6) beat captain Haaland (2) in both weeks: 4 lost each time
    assert "- Captaincy: 8 pts lost by not giving the armband to the best player in their XI, the most in the league" in prompt
    assert "- Worst captaincy call: GW1, the armband on Haaland (2 pts) while Raya scored 6." in prompt
