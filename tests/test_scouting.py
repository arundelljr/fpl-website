from collections import defaultdict

import pytest

from app.services.archive import Gameweek, Pick, Squad
from app.services.scouting import Scouting, join, short_name
from app.services.stats import Manager

# Four managers, so one owner is exactly a quarter of the league: a differential
MANAGERS = [
    Manager(entry, name, f"{name} FC", rank=entry, total=0, event_total=0)
    for entry, name in [(1, "Alice Smith"), (2, "Ben Jones"), (3, "Cara Brown"), (4, "Dan Green")]
]
PLAYERS = {i: {"name": f"P{i}", "team": "ARS", "pos": "MID", "owned": 12.5} for i in range(1, 20)}


def squad(*xi, captain=None, vice=None, chip=None, bench=(), subs=()):
    """`xi` count (x1; the captain x2, or x3 with a Triple Captain); `bench` doesn't."""
    picks = [
        Pick(e, pos, (3 if chip == "3xc" else 2) if e == captain else 1, e == captain, e == vice)
        for pos, e in enumerate(xi, start=1)
    ]
    picks += [Pick(e, pos, 0, False, False) for pos, e in enumerate(bench, start=len(xi) + 1)]
    return Squad(chip, tuple(picks), tuple(subs))


def scouting(*weeks: Gameweek) -> Scouting:
    return Scouting(MANAGERS, PLAYERS, {w.gw: w for w in weeks})


def week(gw, points, squads, transfers=None) -> Gameweek:
    return Gameweek(gw, points, squads, transfers or {})


GW1 = week(
    1,
    {1: 10, 2: 4, 3: 6, 4: 2, 5: 8},
    {
        1: squad(1, 2, captain=1),  # 24 pts
        2: squad(2, 3, captain=3),  # 16
        3: squad(2, 4, captain=2),  # 10
        4: squad(2, 5, captain=5),  # 20
    },
)


def test_gains_add_up_to_points_minus_the_league_average():
    s = scouting(GW1)
    gains = defaultdict(float)
    for (entry, _), gain in s._gain.items():
        gains[entry] += gain
    average = (24 + 16 + 10 + 20) / 4
    assert gains == pytest.approx({1: 24 - average, 2: 16 - average, 3: 10 - average, 4: 20 - average})


def test_differentials_are_low_owned_players_ranked_by_gain():
    rows = scouting(GW1).differentials_table().rows
    # P1: 10 pts x (2 - 2/4) = +15 for Alice; P2 is owned by everyone, so it isn't one
    assert [(r["manager"], r["player"], r["gained"]) for r in rows] == [
        ("Alice Smith", "P1", "+15"),
        ("Dan Green", "P5", "+12"),
        ("Ben Jones", "P3", "+9"),
        ("Cara Brown", "P4", "+2"),
    ]
    assert rows[0]["owners"] == "Only them" and rows[0]["world"] == "12%" and rows[0]["held"] == 1


def test_differential_of_the_week_lists_ties():
    gw2 = week(
        2,
        {7: 4, 8: 4, 2: 1},
        {1: squad(2, 7, captain=2), 2: squad(2, 8, captain=2), 3: squad(2, captain=2), 4: squad(2, captain=2)},
    )
    s = scouting(GW1, gw2)
    assert [(d["player"], d["managers"], d["gained"]) for d in s.week_differential(2)] == [
        ("P7", "Alice Smith", "+3"),
        ("P8", "Ben Jones", "+3"),
    ]
    first = s.week_differential(1)[0]
    assert (first["points"], first["captained"], first["owners"], first["of"]) == (10, True, 1, 4)
    assert [r["gw"] for r in s.weekly_differentials_table().rows] == [2, 2, 1]


def test_captain_regret_counts_the_armband_against_the_best_player_picked():
    points = {1: 10, 2: 4, 3: 12, 9: 0}
    gw = week(
        1,
        points,
        {
            1: squad(1, 2, captain=2),  # armband on 4, not 10: 6 lost
            2: squad(1, 2, captain=2, chip="3xc"),  # x3, so twice the miss: 12 lost
            3: squad(1, 2, captain=1),  # right call
            # Captain P9 didn't play: the vice (P2) took the armband and P3 came
            # on. P3 wasn't picked to start, so it can't count against the armband.
            4: Squad(
                None,
                (Pick(3, 1, 1, False, False), Pick(2, 2, 2, False, True), Pick(1, 3, 1, False, False), Pick(9, 12, 0, True, False)),
                ((9, 3),),
            ),
        },
    )
    rows = {r["manager"]: r for r in scouting(gw).captain_regret_table().rows}
    assert {name: r["lost"] for name, r in rows.items()} == {
        "Ben Jones": 12, "Alice Smith": 6, "Dan Green": 6, "Cara Brown": 0,
    }
    assert rows["Cara Brown"]["right"] == "1 of 1"
    assert rows["Alice Smith"]["worst"] == "P2 4, not P1 10" and rows["Alice Smith"]["worst_sub"] == "GW1"


def test_transfers_are_scored_while_kept_skipping_chip_weeks():
    others = {e: squad(1, captain=1) for e in (2, 3, 4)}
    p = {1: 0, 2: 1, 3: 5, 4: 2, 9: 0}
    weeks = [
        week(1, p, {1: squad(1, 2, captain=1), **others}),
        week(2, p, {1: squad(1, 3, captain=1), **others}, {1: ((2, 3),)}),
        week(3, p, {1: squad(1, 9, captain=1, chip="freehit"), **others}, {1: ((3, 9),)}),  # skipped
        week(4, p, {1: squad(1, 3, captain=1), 2: squad(1, 4, captain=1, chip="wildcard"), 3: others[3], 4: others[4]},
             {2: ((1, 4),)}),  # wildcard moves aren't scored
        week(5, p, {1: squad(1, 4, captain=1), **others}, {1: ((3, 4),)}),
    ]
    s = scouting(*weeks)
    best = s.transfer_tables().options[0].table.rows
    # P2 -> P3 kept in GW2 and GW4 (the Free Hit week doesn't count, nor end it)
    assert [(r["move"], r["move_sub"], r["points_in"], r["points_out"], r["net"]) for r in best] == [
        ("P2 → P3", "GW2 · kept 2 GWs", 10, 2, "+8"),
    ]
    worst = s.transfer_tables("worst").options[1].table.rows
    assert [(r["move"], r["net"]) for r in worst] == [("P3 → P4", "−3")]
    assert s.transfer_tables("nope").selected == "best"


def test_ownership_and_captaincy_tables():
    s = scouting(GW1)
    selected = s.most_selected_table().rows
    assert (selected[0]["player"], selected[0]["season"], selected[0]["latest"]) == ("P2", "100%", "4 of 4")
    captained = {r["player"]: (r["times"], r["managers"], r["average"]) for r in s.most_captained_table().rows}
    assert captained["P1"] == (1, "1 of 4", "10.0")


def test_the_one_that_got_away_is_the_costliest_player():
    rows = {r["manager"]: r for r in scouting(GW1).got_away_table().rows}
    # Alice didn't own P5, whom Dan captained: 8 x (0 - 2/4) = -4
    assert rows["Alice Smith"]["player"] == "P5" and rows["Alice Smith"]["cost"] == "−4"
    assert rows["Alice Smith"]["held"] == "Never"


def test_hivemind_compares_the_latest_squads():
    gw = week(
        1,
        {},
        {1: squad(1, 2, 3, captain=1), 2: squad(1, 2, 4, captain=1), 3: squad(1, 5, 6, captain=1), 4: squad(7, 8, 9, captain=7)},
    )
    rows = {r["manager"]: r for r in scouting(gw).hivemind_table().rows}
    assert rows["Alice Smith"]["alike"] == "Ben J" and rows["Alice Smith"]["alike_sub"] == "2 of 15 shared"
    assert rows["Alice Smith"]["unlike"] == "Dan G"
    assert (rows["Dan Green"]["only"], rows["Dan Green"]["only_sub"]) == (3, "P7, P8, P9")
    assert next(iter(rows)) == "Dan Green"  # most players nobody else owns first


def test_season_facts_for_the_roast():
    facts = scouting(GW1).season_facts(3)
    assert facts["gws"] == "GW1"
    assert (facts["captain_lost"], facts["captain_right"], facts["managers"]) == (0, 1, 4)  # P2 was her best
    assert facts["got_away"] == {"player": "P1 (ARS MID)", "cost": 5, "held": 0}
    assert facts["best_differential"]["player"] == "P4 (ARS MID)"
    assert "worst_transfer" not in facts
    assert scouting(GW1).season_facts(99) is None


def test_no_gameweeks_yet():
    s = scouting()
    assert s.differentials_table().rows == [] and s.hivemind_table().rows == []
    assert s.most_selected_table().empty_message == "No gameweeks with final scores yet."


def test_names():
    assert short_name("John Arundell") == "John A" and short_name("Cher") == "Cher"
    assert join(["A"]) == "A" and join(["A", "B", "C"]) == "A, B & C"
