"""The Scouting Report: what the league's squads say about how we pick.

Built from the gameweek archive, with no network access, so it's tested offline.

Most of it rests on "points gained on the league". Each gameweek a player earns
a manager points x multiplier (0 on the bench, 2 as captain). The league's
average manager got points x (everyone's multipliers added up / managers), so
the manager gained the difference. If everyone owns a player, nobody gains;
if only you own one who scores 10 in a league of 13, you gain about 9.
Added up over every player, a manager's gains are exactly their points minus
the league average (before transfer hits), so they show what moved the table.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

from app.services.archive import Gameweek, Squad
from app.services.stats import MANAGER_NAME, POS, Column, Manager, Table, TableChoice, TableOption, rank_rows

# A differential is a player owned by a quarter of the league or fewer
DIFFERENTIAL_SHARE = 0.25
TOP = 10

PLAYER = Column("player", "Player", sub_key="player_sub")
GAINED = Column("gained", "Gained", numeric=True)
EMPTY = "No gameweeks with final scores yet."


@dataclass
class _Holding:
    """One manager's ownership of one player."""

    gws: int = 0
    share: float = 0.0  # league ownership share, added up over the weeks held
    gain: float = 0.0  # points gained on the league while held

    @property
    def average_share(self) -> float:
        return self.share / self.gws if self.gws else 0.0


@dataclass
class _Captaincy:
    weeks: int = 0
    lost: int = 0  # extra points the armband would have earned on the best player in the XI
    right: int = 0  # weeks the armband was on the best player
    worst: dict | None = None
    worst_lost: int = 0


def signed(value: float) -> str:
    v = round(value)
    return f"+{v}" if v > 0 else f"−{-v}" if v < 0 else "0"


def percent(value: float) -> str:
    return f"{value:.1f}%" if value < 10 else f"{value:.0f}%"


def short_name(name: str) -> str:
    """"John Arundell" -> "John A": short, but still tells two Bens apart."""
    parts = name.split()
    return f"{parts[0]} {parts[-1][0]}" if len(parts) > 1 else name


def join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " & " + names[-1]


class Scouting:
    def __init__(self, managers: list[Manager], players: dict[int, dict], gameweeks: dict[int, Gameweek]):
        self.managers = managers
        self.players = players
        self._by_entry = {m.entry: m for m in managers}
        self.gameweeks = {gw: gameweeks[gw] for gw in sorted(gameweeks)}
        self.gws = list(self.gameweeks)

        self._gain: dict[tuple[int, int], float] = defaultdict(float)  # (entry, player) -> season gain
        self._held: dict[tuple[int, int], _Holding] = defaultdict(_Holding)
        self._owned_weeks: Counter[int] = Counter()  # player -> manager-weeks in a squad
        self._manager_weeks = 0
        self._weekly: dict[int, list[dict]] = {}
        self._captained: dict[int, list[tuple[int, int]]] = defaultdict(list)  # player -> [(entry, points)]
        self._captaincy: dict[int, _Captaincy] = defaultdict(_Captaincy)
        for week in self.gameweeks.values():
            self._add_week(week)
        self._transfers = self._all_transfers()

    # ── building ─────────────────────────────────────────────────────────────

    def _squads(self, week: Gameweek) -> dict[int, Squad]:
        return {e: s for e, s in week.squads.items() if e in self._by_entry}

    def _add_week(self, week: Gameweek) -> None:
        squads = self._squads(week)
        if not squads:
            return
        n = len(squads)
        multipliers = {e: {p.element: p.multiplier for p in s.picks} for e, s in squads.items()}
        owners = Counter(element for m in multipliers.values() for element in m)
        average: dict[int, float] = defaultdict(float)  # the league's "effective ownership"
        for m in multipliers.values():
            for element, x in m.items():
                average[element] += x / n
        self._manager_weeks += n
        self._owned_weeks.update(owners)

        candidates = []
        for entry, mine in multipliers.items():
            for element, avg in average.items():
                gain = week.points.get(element, 0) * (mine.get(element, 0) - avg)
                self._gain[(entry, element)] += gain
                if element in mine:
                    holding = self._held[(entry, element)]
                    holding.gws += 1
                    holding.share += owners[element] / n
                    holding.gain += gain
                    if gain > 0 and owners[element] / n <= DIFFERENTIAL_SHARE:
                        candidates.append((round(gain, 6), element, entry, mine[element]))
        if candidates:
            best = max(c[0] for c in candidates)
            winners: dict[int, list] = defaultdict(list)
            for gain, element, entry, multiplier in candidates:
                if gain == best:
                    winners[element].append((entry, multiplier))
            self._weekly[week.gw] = [
                {
                    **self._player_cells(element),
                    "entries": [e for e, _ in picked],
                    "managers": join([self._by_entry[e].name for e, _ in picked]),
                    "managers_short": join([short_name(self._by_entry[e].name) for e, _ in picked]),
                    "points": week.points.get(element, 0),
                    "captained": any(m >= 2 for _, m in picked),
                    "owners": owners[element],
                    "of": n,
                    "gain": best,
                    "gained": signed(best),
                }
                for element, picked in winners.items()
            ]

        for entry, squad in squads.items():
            captain = next((p for p in squad.picks if p.is_captain), None)
            if captain:
                self._captained[captain.element].append((entry, week.points.get(captain.element, 0)))
            self._add_captaincy(entry, squad, week)

    def _add_captaincy(self, entry: int, squad: Squad, week: Gameweek) -> None:
        """How many points the armband missed: what it would have earned on the
        best player in the XI as picked, minus what it did earn."""
        pts = week.points
        xi = squad.picked_xi
        if not xi:
            return
        armband = max(squad.picks, key=lambda p: p.multiplier)
        if armband.multiplier >= 2:
            worn, extra = pts.get(armband.element, 0), armband.multiplier - 1
        else:  # captain and vice-captain both missed the game
            armband = next((p for p in squad.picks if p.is_captain), armband)
            worn, extra = 0, 2 if squad.chip == "3xc" else 1
        best = max(xi, key=lambda p: pts.get(p.element, 0))
        lost = max(0, (pts.get(best.element, 0) - worn) * extra)

        c = self._captaincy[entry]
        c.weeks += 1
        c.lost += lost
        c.right += lost == 0
        if lost > c.worst_lost:
            c.worst_lost = lost
            c.worst = {
                "gw": week.gw,
                "captain": self._name(armband.element),
                "captain_points": worn,
                "best": self._name(best.element),
                "best_points": pts.get(best.element, 0),
            }

    def _all_transfers(self) -> list[dict]:
        """Each transfer, scored over the gameweeks the new player was kept:
        their points against the points of the player sold.

        Wildcard and Free Hit weeks are left out: FPL pairs up a chip's many
        moves in no particular order (a midfielder "for" a goalkeeper), and a
        Free Hit squad reverts the week after."""
        rows = []
        for i, (gw, week) in enumerate(self.gameweeks.items()):
            for entry, moves in week.transfers.items():
                squad = week.squads.get(entry)
                if entry not in self._by_entry or squad is None or squad.chip in ("wildcard", "freehit"):
                    continue
                for out, signed_in in moves:
                    kept = points_in = points_out = 0
                    for later in self.gws[i:]:
                        s = self.gameweeks[later].squads.get(entry)
                        if s is not None and s.chip == "freehit":
                            continue
                        if s is None or signed_in not in s.elements:
                            break
                        kept += 1
                        points_in += self.gameweeks[later].points.get(signed_in, 0)
                        points_out += self.gameweeks[later].points.get(out, 0)
                    if kept:
                        rows.append({
                            "entry": entry,
                            "gw": gw,
                            "out": out,
                            "in": signed_in,
                            "kept": kept,
                            "points_in": points_in,
                            "points_out": points_out,
                            "net": points_in - points_out,
                        })
        return rows

    # ── helpers ──────────────────────────────────────────────────────────────

    def _name(self, element: int) -> str:
        return self.players.get(element, {}).get("name", f"Player #{element}")

    def _player_cells(self, element: int) -> dict:
        p = self.players.get(element, {})
        return {
            "player": p.get("name", f"Player #{element}"),
            "player_sub": f"{p.get('team', '')} {p.get('pos', '')}".strip(),
            "club": p.get("team", ""),
            "pos": p.get("pos", ""),
        }

    def _player_label(self, element: int) -> str:
        cells = self._player_cells(element)
        return f"{cells['player']} ({cells['player_sub']})" if cells["player_sub"] else cells["player"]

    def _world(self, element: int) -> str:
        return percent(self.players.get(element, {}).get("owned", 0.0))

    def _owners_text(self, share: float) -> str:
        owners = max(1, round(share * len(self.managers)))
        return "Only them" if owners == 1 else f"{owners} of {len(self.managers)}"

    @property
    def gw_range(self) -> str:
        if not self.gws:
            return ""
        return f"GW{self.gws[0]}" if len(self.gws) == 1 else f"GW{self.gws[0]}–{self.gws[-1]}"

    def _differentials(self) -> list[tuple[int, int, _Holding]]:
        return [
            (entry, element, h)
            for (entry, element), h in self._held.items()
            if h.gain > 0 and h.average_share <= DIFFERENTIAL_SHARE
        ]

    # ── tables ───────────────────────────────────────────────────────────────

    def differentials_table(self) -> Table:
        rows = [
            {
                "manager": self._by_entry[entry].name,
                **self._player_cells(element),
                "rank_by": round(h.gain),
                "gained": signed(h.gain),
                "held": h.gws,
                "owners": self._owners_text(h.average_share),
                "world": self._world(element),
            }
            for entry, element, h in self._differentials()
        ]
        return Table(
            title="Differentials of the Season",
            columns=[
                POS,
                MANAGER_NAME,
                PLAYER,
                GAINED,
                Column("held", "GWs held", numeric=True),
                Column("owners", "Owned by", numeric=True),
                Column("world", "Worldwide", numeric=True),
            ],
            rows=rank_rows(rows, "rank_by")[:TOP],
            note=(
                "Players owned by a quarter of us or fewer, ranked by points gained on the league "
                "while they were in the squad. Owned by: how many of us had them, on average. "
                "Worldwide: share of all FPL managers who own them today."
            ),
            empty_message=EMPTY if not self.gws else "No low-owned player has gained anyone points yet.",
        )

    def week_differential(self, gw: int) -> list[dict]:
        """The low-owned player who gained a manager the most on the league in
        one gameweek; ties are all listed."""
        return self._weekly.get(gw, [])

    def weekly_differentials_table(self) -> Table:
        rows = []
        for gw in reversed(self.gws):
            for d in self._weekly.get(gw, []):
                sub = d["managers_short"] + (" (C)" if d["captained"] else "")
                rows.append({"gw": gw, "player": d["player"], "player_sub": sub, "gained": d["gained"]})
        return Table(
            title="Differential of the Week",
            columns=[Column("gw", "GW", numeric=True), Column("player", "Player", sub_key="player_sub"), GAINED],
            rows=rows,
            note="The biggest gain each week from a player a quarter of us or fewer owned. (C): captained.",
            empty_message=EMPTY,
        )

    def most_selected_table(self) -> Table:
        latest = self.gws[-1] if self.gws else None
        latest_owners = Counter(e for s in self._squads(self.gameweeks[latest]).values() for e in s.elements) if latest else Counter()
        latest_size = len(self._squads(self.gameweeks[latest])) if latest else 0
        rows = [
            {
                **self._player_cells(element),
                "rank_by": round(weeks / self._manager_weeks, 4),
                "season": f"{weeks / self._manager_weeks:.0%}",
                "latest": f"{latest_owners[element]} of {latest_size}",
                "world": self._world(element),
            }
            for element, weeks in sorted(self._owned_weeks.items(), key=lambda kv: -latest_owners[kv[0]])
        ]  # ties on the season share go to the player more of us own now
        return Table(
            title="Most Selected",
            columns=[
                POS,
                PLAYER,
                Column("season", "Season", numeric=True),
                Column("latest", f"GW{latest}" if latest else "Latest", numeric=True),
                Column("world", "Worldwide", numeric=True),
            ],
            rows=rank_rows(rows, "rank_by")[:TOP],
            note=f"Share of our squads each week, {self.gw_range}, against all FPL managers today",
            empty_message=EMPTY,
        )

    def most_captained_table(self) -> Table:
        size = len(self.managers)
        rows = [
            {
                **self._player_cells(element),
                "times": len(picks),
                "managers": f"{len({e for e, _ in picks})} of {size}",
                "average": f"{sum(p for _, p in picks) / len(picks):.1f}",
            }
            for element, picks in self._captained.items()
        ]
        return Table(
            title="Most Captained",
            columns=[
                POS,
                PLAYER,
                Column("times", "Times", numeric=True),
                Column("managers", "By", numeric=True),
                Column("average", "Avg pts", numeric=True),
            ],
            rows=rank_rows(rows, "times")[:TOP],
            note="Armbands handed out; average points before doubling",
            empty_message=EMPTY,
        )

    def captain_regret_table(self) -> Table:
        rows = []
        for m in self.managers:
            c = self._captaincy.get(m.entry)
            if not c or not c.weeks:
                continue
            worst = c.worst
            rows.append({
                "manager": m.name,
                "lost": c.lost,
                "right": f"{c.right} of {c.weeks}",
                "worst": f"{worst['captain']} {worst['captain_points']}, not {worst['best']} {worst['best_points']}" if worst else "–",
                "worst_sub": f"GW{worst['gw']}" if worst else "",
            })
        return Table(
            title="Captain Regret",
            columns=[
                POS,
                MANAGER_NAME,
                Column("lost", "Pts lost", numeric=True),
                Column("right", "Right call", numeric=True),
                Column("worst", "Worst call", sub_key="worst_sub"),
            ],
            rows=rank_rows(rows, "lost"),
            note="Points the armband would have earned on the best player in your XI each week, minus what it earned",
            empty_message=EMPTY,
        )

    def got_away_table(self) -> Table:
        rows = []
        for m in self.managers:
            costs = [(gain, element) for (entry, element), gain in self._gain.items() if entry == m.entry and gain < 0]
            if not costs:
                continue
            gain, element = min(costs)
            weeks = self._captaincy[m.entry].weeks if m.entry in self._captaincy else 0
            held = self._held[(m.entry, element)].gws if (m.entry, element) in self._held else 0
            rows.append({
                "manager": m.name,
                **self._player_cells(element),
                "rank_by": -round(gain),
                "cost": signed(gain),
                "held": f"{held} of {weeks}" if held else "Never",
                "league": f"{self._owned_weeks[element] / self._manager_weeks:.0%}",
            })
        return Table(
            title="The One That Got Away",
            columns=[
                POS,
                MANAGER_NAME,
                PLAYER,
                Column("cost", "Cost", numeric=True),
                Column("held", "GWs owned", numeric=True),
                Column("league", "Our squads", numeric=True),
            ],
            rows=rank_rows(rows, "rank_by"),
            note=(
                "The player who has cost each of us the most against the league: by not owning them, "
                "benching them, or not captaining them when others did. Our squads: share of our squads they were in."
            ),
            empty_message=EMPTY,
        )

    def _transfer_table(self, best: bool) -> Table:
        moves = [t for t in self._transfers if (t["net"] > 0 if best else t["net"] < 0)]
        rows = [
            {
                "manager": self._by_entry[t["entry"]].name,
                "move": f"{self._name(t['out'])} → {self._name(t['in'])}",
                "move_sub": f"GW{t['gw']} · kept {t['kept']} GW{'s' if t['kept'] != 1 else ''}",
                "points_in": t["points_in"],
                "points_out": t["points_out"],
                "rank_by": t["net"] if best else -t["net"],
                "net": signed(t["net"]),
            }
            for t in moves
        ]
        return Table(
            title="Best Transfers" if best else "Worst Transfers",
            columns=[
                POS,
                MANAGER_NAME,
                Column("move", "Out → In", sub_key="move_sub"),
                Column("points_in", "In", numeric=True),
                Column("points_out", "Out", numeric=True),
                Column("net", "Net", numeric=True),
            ],
            rows=rank_rows(rows, "rank_by")[:TOP],
            empty_message=EMPTY if not self.gws else "No transfers to show yet.",
        )

    def transfer_tables(self, which: str | None = None) -> TableChoice:
        return TableChoice(
            title="Transfers",
            param="transfers",
            label="Best or worst transfers",
            options=[
                TableOption("best", "Best", self._transfer_table(best=True)),
                TableOption("worst", "Worst", self._transfer_table(best=False)),
            ],
            selected=which if which in ("best", "worst") else "best",
            note=(
                "Points the player signed scored while kept, against the player sold over the same weeks. "
                "Wildcard and Free Hit weeks are left out."
            ),
        )

    def hivemind_table(self) -> Table:
        latest = self.gws[-1] if self.gws else None
        squads = {e: s.elements for e, s in self._squads(self.gameweeks[latest]).items()} if latest else {}
        rows = []
        for m in self.managers:
            mine = squads.get(m.entry)
            if mine is None or len(squads) < 2:
                continue
            shared = {o: len(mine & theirs) for o, theirs in squads.items() if o != m.entry}
            most, least = max(shared.values()), min(shared.values())
            only = sorted(
                (e for e in mine if not any(e in theirs for o, theirs in squads.items() if o != m.entry)),
                key=self._name,
            )
            rows.append({
                "manager": m.name,
                "alike": join([short_name(self._by_entry[o].name) for o, n in shared.items() if n == most]),
                "alike_sub": f"{most} of 15 shared",
                "unlike": join([short_name(self._by_entry[o].name) for o, n in shared.items() if n == least]),
                "unlike_sub": f"{least} of 15 shared",
                "only": len(only),
                "only_sub": ", ".join(self._name(e) for e in only),
            })
        rows.sort(key=lambda r: -r["only"])
        return Table(
            title="Hivemind",
            columns=[
                MANAGER_NAME,
                Column("alike", "Most alike", sub_key="alike_sub", wrap=True),
                Column("unlike", "Least alike", sub_key="unlike_sub", wrap=True),
                Column("only", "Only them", sub_key="only_sub", wrap=True),
            ],
            rows=rows,
            note=f"GW{latest} squads. Only them: players nobody else owns." if latest else "",
            empty_message=EMPTY,
        )

    # ── for the roast ────────────────────────────────────────────────────────

    def season_facts(self, entry: int) -> dict | None:
        """A manager's season so far, for the roast prompt: plain facts."""
        c = self._captaincy.get(entry)
        if not c or not c.weeks:
            return None
        ranked = [o.lost for o in self._captaincy.values() if o.weeks]
        facts: dict = {
            "gws": self.gw_range,
            "captain_lost": c.lost,
            "captain_lost_rank": 1 + sum(1 for lost in ranked if lost > c.lost),
            "managers": len(ranked),
            "captain_right": c.right,
            "weeks": c.weeks,
            "worst_captain": c.worst,
        }
        mine = [t for t in self._transfers if t["entry"] == entry]
        if mine and (worst := min(mine, key=lambda t: t["net"]))["net"] < 0:
            facts["worst_transfer"] = {
                **worst,
                "out": self._player_label(worst["out"]),
                "in": self._player_label(worst["in"]),
            }
        costs = [(gain, element) for (e, element), gain in self._gain.items() if e == entry and gain < 0]
        if costs:
            gain, element = min(costs)
            held = self._held.get((entry, element))
            facts["got_away"] = {"player": self._player_label(element), "cost": -round(gain), "held": held.gws if held else 0}
        differentials = [(h.gain, element) for e, element, h in self._differentials() if e == entry]
        if differentials:
            gain, element = max(differentials)
            facts["best_differential"] = {
                "player": self._player_label(element),
                "gain": round(gain),
                "held": self._held[(entry, element)].gws,
            }
        return facts
