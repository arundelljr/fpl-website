import asyncio
from types import SimpleNamespace

import pytest

from app.services import roast as roast_module
from app.services.fpl_api import fetch_gameweek_detail, fetch_snapshot
from app.services.roast import Roaster, build_prompt
from app.services.stats import LeagueStats
from app.services.storage import LocalStore
from tests.conftest import fpl_transport


def alice_gw2_prompt():
    snapshot = asyncio.run(fetch_snapshot(99, transport=fpl_transport()))
    stats = LeagueStats(snapshot.league_name, snapshot.standings, snapshot.events, snapshot.histories)
    summary = stats.gameweek_summary(2)
    detail = asyncio.run(fetch_gameweek_detail([1], 2, transport=fpl_transport()))
    league = {1: stats.league_context(2, 1)}
    return build_prompt(snapshot.league_name, summary, detail, snapshot.players, league)


def test_prompt_has_the_damning_details():
    prompt = alice_gw2_prompt()
    for fact in [
        "League average this gameweek: 59 pts. Best score: Cara with 80 pts.",
        "Worst score: Alice (first name Alice), team name \"Alice's XI\", with 46 pts (50 scored, minus a 4-point transfer hit).",
        "League position: 2 before this gameweek, 2 after. Season total: 110 pts.",
        "Chip played: Wildcard.",
        "League table after gameweek 2 (position, manager, season total):\n1. Ben 120\n2. Alice 110\n3. Cara 80",
        "Where Alice stands now: 2 of 3, 10 pts behind the leader, Ben, 30 pts ahead of Cara (3).",
        "Alice's league position after each gameweek so far: 2, 2 (best 2, worst 2).",
        "Weeks Alice has had the league's lowest score this season, including this one: 2.",
        "- Haaland (MCI FWD): 2 pts (captain, x2 = 4 pts)",
        "- Havertz (ARS FWD): 0 pts (vice-captain; didn't play)",
        "Bench, in order: Gabriel (ARS GKP) 1 pts (bench total 10 pts).",
        "Automatic substitutions: Gabriel (ARS GKP) came on for Havertz (ARS FWD).",
        # Only GW2's transfer, not GW1's
        "Transfers for this gameweek: OUT Doku (MCI FWD) (15 pts this gameweek) -> IN Havertz (ARS FWD) (0 pts), costing a -4 points hit.",
    ]:
        assert fact in prompt, fact
    assert prompt.startswith("<gameweek_data>") and prompt.endswith("</gameweek_data>")


class FakeWriter:
    def __init__(self, text="You absolute melt.", delay=0.0):
        self.text, self.delay, self.calls = text, delay, 0

    async def __call__(self, prompt):
        self.calls += 1
        await asyncio.sleep(self.delay)
        return self.text


async def make_prompt():
    return "<gameweek_data>…</gameweek_data>", ["Alice"]


def test_roast_is_written_once_and_saved(tmp_path):
    writer = FakeWriter()
    roaster = Roaster(LocalStore(tmp_path), writer, model="test-model")
    first = asyncio.run(roaster.get_or_write(99, 2, make_prompt))
    again = asyncio.run(roaster.get_or_write(99, 2, make_prompt))
    assert first["text"] == again["text"] == "You absolute melt."
    assert first["managers"] == ["Alice"] and first["model"] == "test-model"
    assert writer.calls == 1
    assert (tmp_path / "roasts/league-99/gw-02.json").exists()

    # A restarted app finds the saved roast instead of writing a new one
    fresh = Roaster(LocalStore(tmp_path), FakeWriter("different"), model="test-model")
    assert asyncio.run(fresh.get_or_write(99, 2, make_prompt))["text"] == "You absolute melt."
    assert fresh.writer.calls == 0


def test_simultaneous_visitors_trigger_one_roast(tmp_path):
    writer = FakeWriter(delay=0.05)
    roaster = Roaster(LocalStore(tmp_path), writer, model="m")

    async def three_visitors():
        return await asyncio.gather(*(roaster.get_or_write(99, 4, make_prompt) for _ in range(3)))

    results = asyncio.run(three_visitors())
    assert writer.calls == 1
    assert len({r["text"] for r in results}) == 1


def test_failed_roast_waits_before_retrying(tmp_path):
    now = [1000.0]
    writer = FakeWriter(text=None)
    roaster = Roaster(LocalStore(tmp_path), writer, model="m", clock=lambda: now[0])
    assert asyncio.run(roaster.get_or_write(99, 3, make_prompt)) is None
    now[0] += 60
    assert asyncio.run(roaster.get_or_write(99, 3, make_prompt)) is None
    assert writer.calls == 1
    now[0] += 600
    writer.text = "Back from the dead."
    assert asyncio.run(roaster.get_or_write(99, 3, make_prompt))["text"] == "Back from the dead."


def test_errors_are_contained(tmp_path):
    async def broken(prompt):
        raise RuntimeError("boom")

    roaster = Roaster(LocalStore(tmp_path), broken, model="m")
    assert asyncio.run(roaster.get_or_write(99, 3, make_prompt)) is None


def test_disabled_roaster_never_writes(tmp_path):
    roaster = Roaster(LocalStore(tmp_path), None, model="m")
    assert not roaster.enabled
    assert asyncio.run(roaster.get_or_write(99, 3, make_prompt)) is None


class FakeAnthropic:
    """Stands in for anthropic.AsyncAnthropic and records the request."""

    last_request = None
    response = None

    def __init__(self):
        async def create(**kwargs):
            FakeAnthropic.last_request = kwargs
            return FakeAnthropic.response

        self.beta = SimpleNamespace(messages=SimpleNamespace(create=create))


@pytest.fixture
def fake_anthropic(monkeypatch):
    monkeypatch.setattr(roast_module.anthropic, "AsyncAnthropic", FakeAnthropic)
    return FakeAnthropic


def text_response(text, stop_reason="end_turn"):
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
    )


def test_claude_request_shape(fake_anthropic):
    fake_anthropic.response = text_response("  Roasted.  ")
    write = roast_module.claude_writer("claude-opus-5-6")
    assert asyncio.run(write("<gameweek_data>x</gameweek_data>")) == "Roasted."
    request = fake_anthropic.last_request
    assert request["model"] == "claude-opus-5-6"
    assert request["fallbacks"] == "default" and request["betas"] == ["server-side-fallback-2026-07-01"]
    assert request["output_config"] == {"effort": "medium"}
    assert "thinking" not in request  # always on for this model; effort controls it
    assert request["system"] == roast_module.SYSTEM_PROMPT
    assert request["messages"] == [{"role": "user", "content": "<gameweek_data>x</gameweek_data>"}]


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
def test_claude_unfinished_answers_are_dropped(fake_anthropic, stop_reason):
    fake_anthropic.response = text_response("half a roa", stop_reason=stop_reason)
    assert asyncio.run(roast_module.claude_writer("m")("x")) is None


def test_standing_says_level_for_a_tie():
    from app.services.roast import _standing_lines

    table = [{"name": "Tim", "pos": 1, "total": 1053}, {"name": "Harry", "pos": 6, "total": 980}, {"name": "Joe", "pos": 6, "total": 980}]
    league = {
        "table": table, "pos": 6, "league_size": 13, "gap_to_leader": 73,
        "above": {"name": "Harry", "pos": 6, "gap": 0}, "below": {"name": "Ben", "pos": 8, "gap": 8},
        "positions": [3, 6], "best_position": 3, "worst_position": 6, "lowest_scores": 1,
    }
    line = _standing_lines({"first_name": "Joe"}, league)[0]
    assert line == "Where Joe stands now: 6 of 13, 73 pts behind the leader, Tim, level with Harry (6), 8 pts ahead of Ben (8)."


@pytest.mark.parametrize("rank, words", [(1, "the most in the league"), (3, "the 3rd most of 13"), (13, "the fewest in the league")])
def test_season_lines_place_captain_regret_in_the_league(rank, words):
    from app.services.roast import _season_lines

    facts = {"gws": "GW1–17", "captain_lost": 57, "captain_lost_rank": rank, "managers": 13, "captain_right": 5, "weeks": 17}
    lines = _season_lines("Ben", facts)
    assert lines[0] == "Ben's season so far (GW1–17), from every squad they picked:"
    assert lines[1] == f"- Captaincy: 57 pts lost by not giving the armband to the best player in their XI, {words}; the right call in 5 of 17 gameweeks."
    assert len(lines) == 2  # no worst call, transfer, costly player or differential to report
