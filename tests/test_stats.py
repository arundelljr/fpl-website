from app.services.stats import LeagueStats
from tests.conftest import _gw, make_events


def stats(data, form_window=3):
    return LeagueStats(**data, form_window=form_window)


def summary(table, *keys):
    return [tuple(row[k] for k in keys) for row in table.rows]


def test_gameweek_state(league_data):
    s = stats(league_data)
    assert s.current_gw == 5
    assert not s.current_gw_finished
    assert s.finished_gws == [1, 2, 3, 4]
    assert s.gws_remaining == 1


def test_league_table_follows_standings(league_data):
    table = stats(league_data).league_table()
    assert summary(table, "pos", "manager", "team", "event_total", "total") == [
        (1, "Ben", "Ben's Bargains", 35, 255),
        (2, "Alice", "Alice's XI", 30, 250),
        (3, "Cara", "Cara Carries", 30, 230),
    ]
    assert table.columns[2].label == "GW5"


def test_form_uses_finished_gameweeks_only(league_data):
    table = stats(league_data).form_table()  # GW2-4; live GW5 excluded
    assert summary(table, "pos", "manager", "points") == [(1, "Cara", 200), (2, "Alice", 160), (3, "Ben", 150)]
    assert table.note == "GW2–4"


def test_projection_rounds_once_at_the_end(league_data):
    table = stats(league_data).projection_table()
    # total + round(form/GW × 1 GW left): Alice 250 + round(53.3), Cara 230 + round(66.7)
    assert summary(table, "manager", "per_gw", "projection") == [
        ("Ben", "50.0", 305),
        ("Alice", "53.3", 303),
        ("Cara", "66.7", 297),
    ]


def test_highest_scores_share_position_on_ties(league_data):
    table = stats(league_data).highest_scores_table()
    assert summary(table, "pos", "manager", "value", "gw") == [
        (1, "Cara", 80, 2),
        (2, "Alice", 70, 3),
        (2, "Ben", 70, 1),
    ]


def test_bench_tables(league_data):
    s = stats(league_data)
    assert summary(s.bench_totals_table(), "manager", "bench") == [("Alice", 27), ("Ben", 16), ("Cara", 8)]
    # Alice left 10 on the bench in GW2 and GW4: the earlier one is reported
    assert summary(s.bench_peak_table(), "manager", "value", "gw") == [("Ben", 12, 3), ("Alice", 10, 2), ("Cara", 4, 3)]


def test_chip_table_scores_each_chip_week(league_data):
    # The fixture's Alice plays two wildcards in one half, which FPL wouldn't
    # allow; the table lists both rather than lose one.
    rows = {row["manager"]: row for row in stats(league_data).chip_table(1).rows}
    alice = rows["Alice"]
    assert alice["wildcard"] == "46 (GW2), 40 (GW4)"  # GW2 is 50 minus a 4-point hit
    assert alice["3xc"] == "70 (GW3)"
    assert (alice["used"], alice["total"], alice["average"], alice["pos"]) == (3, 156, "52.0", 2)
    assert (rows["Ben"]["bboost"], rows["Ben"]["average"], rows["Ben"]["pos"]) == ("55 (GW3)", "55.0", 1)
    assert (rows["Cara"]["used"], rows["Cara"]["average"], rows["Cara"]["pos"], rows["Cara"]["freehit"]) == (0, "–", "–", "–")


def test_chip_scores_are_split_at_gw20(league_data):
    league_data["events"] = make_events(current=21, finished_through=21, count=38)
    alice = league_data["histories"][1]
    alice["current"] += [_gw(19, 61, 311), _gw(20, 30, 341), _gw(21, 66, 407, hits=4)]
    alice["chips"] = [{"name": "wildcard", "event": 4}, {"name": "3xc", "event": 19}, {"name": "wildcard", "event": 21}]
    s = stats(league_data)

    first = {row["manager"]: row for row in s.chip_table(1).rows}
    assert summary(s.chip_table(1), "manager", "wildcard", "3xc", "used") == [
        ("Ben", "–", "–", 1),  # Ben's GW3 bench boost: 55
        ("Alice", "40 (GW4)", "61 (GW19)", 2),
        ("Cara", "–", "–", 0),
    ]
    assert first["Alice"]["average"] == "50.5"

    second = s.chip_table(2)
    assert summary(second, "pos", "manager", "wildcard", "used", "total") == [
        (1, "Alice", "62 (GW21)", 1, 62),
        ("–", "Ben", "–", 0, 0),
        ("–", "Cara", "–", 0, 0),
    ]
    assert s.chip_tables().selected == "2"  # the current half by default
    assert s.chip_tables(1).selected == "1"
    assert [o.label for o in s.chip_tables().options] == ["First half · GW1–19", "Second half · GW20–38"]


def test_second_half_chips_empty_before_gw20(league_data):
    s = stats(league_data)  # current gameweek 5
    assert s.chip_tables().selected == "1"
    assert s.chip_tables(7).selected == "1"
    second = s.chip_table(2)
    assert second.rows == []
    assert second.empty_message == "The second set of chips arrives in GW20."


def test_top_score_per_gameweek_lists_ties_and_marks_live(league_data):
    table = stats(league_data).top_score_per_gw_table()
    assert summary(table, "gw", "manager", "score") == [
        ("5 (live)", "Ben", 35),
        (4, "Cara", 50),
        (3, "Alice & Cara", 70),
        (2, "Cara", 80),
        (1, "Ben", 70),
    ]


def test_rank_history_handles_ties_and_late_joiners(league_data):
    history = stats(league_data).rank_history()
    assert history["gameweeks"] == [1, 2, 3, 4, 5]
    ranks = {m["name"]: m["ranks"] for m in history["managers"]}
    assert ranks == {
        "Ben": [1, 1, 2, 1, 1],
        "Alice": [2, 2, 1, 1, 2],
        "Cara": [None, 3, 3, 3, 3],
    }
    cara = next(m for m in history["managers"] if m["name"] == "Cara")
    assert cara["totals"] == [None, 80, 150, 200, 230]


def test_managers_with_the_same_name_are_kept_apart(league_data):
    league_data["standings"][2]["player_name"] = "Alice"
    totals = summary(stats(league_data).bench_totals_table(), "manager", "bench")
    assert totals == [("Alice", 27), ("Ben", 16), ("Alice", 8)]


def test_pre_season(league_data):
    league_data["events"] = [{"id": i, "is_current": False, "finished": False} for i in range(1, 39)]
    league_data["histories"] = {entry: {"current": [], "chips": []} for entry in league_data["histories"]}
    s = stats(league_data)
    assert s.current_gw is None and s.gws_remaining == 38
    assert len(s.league_table().rows) == 3
    for table in (s.form_table(), s.projection_table(), s.highest_scores_table(), s.bench_totals_table(),
                  s.bench_peak_table(), s.top_score_per_gw_table()):
        assert table.rows == []
    assert s.rank_history() == {"gameweeks": [], "managers": []}


def test_gameweek_selector_defaults_to_current(league_data):
    s = stats(league_data)
    assert s.default_gw() == 5
    assert [o["label"] for o in s.gameweek_options()] == [
        "Gameweek 5 (live)", "Gameweek 4", "Gameweek 3", "Gameweek 2", "Gameweek 1",
    ]


def test_gameweek_summary_ranks_by_points_after_hits(league_data):
    summary = stats(league_data).gameweek_summary(2)
    assert (summary["live"], summary["final"], summary["average"]) == (False, True, 59)  # (46 + 50 + 80) / 3
    assert [m["name"] for m in summary["best"]] == ["Cara"]
    [alice] = summary["worst"]
    assert {k: alice[k] for k in ("name", "net", "points", "hits", "bench", "total", "chip", "rank", "rank_before", "movement", "initials")} == {
        "name": "Alice", "net": 46, "points": 50, "hits": 4, "bench": 10, "total": 110,
        "chip": "Wildcard", "rank": 2, "rank_before": 2, "movement": 0, "initials": "A",
    }
    cara = summary["best"][0]
    assert (cara["rank"], cara["rank_before"], cara["movement"]) == (3, None, None)  # joined in GW2


def test_gameweek_summary_lists_ties_and_live_state(league_data):
    s = stats(league_data)
    gw3 = s.gameweek_summary(3)
    assert [m["name"] for m in gw3["best"]] == ["Alice", "Cara"]
    assert [m["chip"] for m in gw3["worst"]] == ["Bench Boost"]
    gw5 = s.gameweek_summary(5)
    assert (gw5["live"], gw5["final"]) == (True, False)
    assert s.gameweek_summary(6) is None


def test_league_context_for_the_roast(league_data):
    s = stats(league_data)
    cara = s.league_context(4, 3)  # GW4 totals: Alice 220, Ben 220, Cara 200
    assert [(r["pos"], r["name"], r["total"]) for r in cara["table"]] == [(1, "Alice", 220), (1, "Ben", 220), (3, "Cara", 200)]
    assert (cara["pos"], cara["league_size"], cara["gap_to_leader"]) == (3, 3, 20)
    assert cara["above"] == {"name": "Ben", "pos": 1, "gap": 20} and cara["below"] is None
    assert cara["positions"] == [3, 3, 3]  # joined in GW2
    assert (cara["best_position"], cara["worst_position"]) == (3, 3)
    # Lowest score of the week: GW1 Alice, GW2 Alice, GW3 Ben, GW4 Alice
    assert cara["lowest_scores"] == 0
    assert s.league_context(4, 1)["lowest_scores"] == 3
    assert s.league_context(4, 1)["above"] is None  # joint top, listed first
