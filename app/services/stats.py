"""League statistics built from raw FPL API data.

Nothing here touches the network: `LeagueStats` takes the JSON the API
returned and turns it into display tables, so it can be tested offline.
Managers are keyed by FPL entry ID throughout (names are only for display),
so two managers with the same name can't overwrite each other.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

CHIP_LABELS = {
    "wildcard": "Wildcard",
    "freehit": "Free Hit",
    "bboost": "Bench Boost",
    "3xc": "Triple Captain",
}

# Managers get every chip twice: one set to play in GW1-19 and a fresh set from
# GW20 (FPL's bootstrap-static "chips" list gives these windows).
SECOND_CHIP_SET_FROM = 20
CHIP_NOTE = "Chip-week points after transfer hits, ranked by points per chip"


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    numeric: bool = False
    sub_key: str | None = None  # optional second, muted line in the same cell
    wrap: bool = False  # let long text wrap instead of widening the table


@dataclass
class Table:
    title: str
    columns: list[Column]
    rows: list[dict]
    note: str = ""
    empty_message: str = "No gameweeks played yet."


@dataclass
class TableOption:
    value: str
    label: str
    table: Table


@dataclass
class TableChoice:
    """One card holding versions of a table, with a dropdown to pick between them.

    `param` is the query parameter that picks a version when the page loads.
    """

    title: str
    param: str
    label: str
    options: list[TableOption]
    selected: str
    note: str = ""


@dataclass(frozen=True)
class Manager:
    entry: int
    name: str
    team: str
    rank: int
    total: int
    event_total: int


POS = Column("pos", "#", numeric=True)
MANAGER = Column("manager", "Manager", sub_key="team")
MANAGER_NAME = Column("manager", "Manager")


def rank_rows(rows: list[dict], key: str) -> list[dict]:
    """Sort rows by `key` (high first) and add a "pos" with ties sharing a position."""
    rows = sorted(rows, key=lambda r: (r[key] is None, -(r[key] or 0)))
    previous, pos = object(), 0
    for i, row in enumerate(rows, start=1):
        if row[key] != previous:
            pos, previous = i, row[key]
        row["pos"] = pos if row[key] is not None else "–"
    return rows


@dataclass
class LeagueStats:
    league_name: str
    standings: list[dict]
    events: list[dict]
    histories: dict[int, dict]
    form_window: int = 5
    players: dict[int, dict] = field(default_factory=dict)  # FPL player id -> name, team, pos, owned

    managers: list[Manager] = field(init=False)
    gameweeks: pd.DataFrame = field(init=False)

    def __post_init__(self) -> None:
        self.managers = [
            Manager(
                entry=row["entry"],
                name=row["player_name"],
                team=row["entry_name"],
                rank=row["rank"],
                total=row["total"],
                event_total=row["event_total"],
            )
            for row in sorted(self.standings, key=lambda r: r["rank_sort"])
        ]
        self._by_entry = {m.entry: m for m in self.managers}

        rows = [
            {
                "entry": entry,
                "gw": gw["event"],
                "points": gw["points"],
                "total": gw["total_points"],
                "bench": gw["points_on_bench"],
                "hits": gw["event_transfers_cost"],
            }
            for entry, history in self.histories.items()
            if entry in self._by_entry
            for gw in history.get("current", [])
        ]
        self.gameweeks = pd.DataFrame(rows, columns=["entry", "gw", "points", "total", "bench", "hits"])

        current = next((e for e in self.events if e.get("is_current")), None)
        self.current_gw: int | None = current["id"] if current else None
        self.current_gw_finished: bool = bool(current and current.get("finished"))
        self.season_length: int = len(self.events) or 38
        self.finished_gws: list[int] = sorted(e["id"] for e in self.events if e.get("finished"))
        # Finished and with bonus points confirmed: scores won't change any more
        self.final_gws: set[int] = {e["id"] for e in self.events if e.get("finished") and e.get("data_checked")}

        self._chips = {
            (entry, chip["event"]): chip["name"]
            for entry, history in self.histories.items()
            for chip in history.get("chips", [])
        }
        if self.gameweeks.empty:
            self._totals = self._ranks = pd.DataFrame()
        else:
            self._totals = self.gameweeks.pivot(index="gw", columns="entry", values="total").sort_index()
            self._ranks = self._totals.rank(axis=1, method="min", ascending=False)

    # ── helpers ──────────────────────────────────────────────────────────────

    def _manager_cells(self, entry: int) -> dict:
        m = self._by_entry[entry]
        return {"manager": m.name, "team": m.team}

    def _per_manager(self, column: str, how: str, gws: list[int] | None = None) -> pd.Series:
        """Aggregate one gameweek column per manager; managers with no rows get NaN."""
        df = self.gameweeks if gws is None else self.gameweeks[self.gameweeks["gw"].isin(gws)]
        agg = df.groupby("entry")[column].agg(how)
        return agg.reindex([m.entry for m in self.managers])

    def _peak_table(self, column: str, title: str, value_label: str) -> Table:
        df = self.gameweeks.sort_values(["entry", column, "gw"], ascending=[True, False, True])
        best = df.drop_duplicates("entry")  # earliest gameweek wins a tie, as before
        rows = [
            {**self._manager_cells(r.entry), "value": int(getattr(r, column)), "gw": int(r.gw)}
            for r in best.itertuples()
        ]
        return Table(
            title=title,
            columns=[POS, MANAGER, Column("value", value_label, numeric=True), Column("gw", "GW", numeric=True)],
            rows=rank_rows(rows, "value"),
        )

    @property
    def form_gws(self) -> list[int]:
        return self.finished_gws[-self.form_window:]

    @property
    def gws_remaining(self) -> int:
        return self.season_length - (self.current_gw or 0)

    # ── tables ───────────────────────────────────────────────────────────────

    def league_table(self) -> Table:
        rows = [
            {"pos": m.rank, **self._manager_cells(m.entry), "event_total": m.event_total, "total": m.total}
            for m in self.managers
        ]
        gw_label = f"GW{self.current_gw}" if self.current_gw else "GW"
        return Table(
            title="League Table",
            columns=[POS, MANAGER, Column("event_total", gw_label, numeric=True), Column("total", "Total", numeric=True)],
            rows=rows,
            empty_message="No managers in this league yet.",
        )

    def form_table(self) -> Table:
        gws = self.form_gws
        points = self._per_manager("points", "sum", gws).fillna(0)
        rows = [{**self._manager_cells(entry), "points": int(value)} for entry, value in points.items()]
        return Table(
            title=f"Form (last {self.form_window} GWs)",
            columns=[POS, MANAGER, Column("points", "Points", numeric=True)],
            rows=rank_rows(rows, "points") if gws else [],
            note=_gw_range(gws),
            empty_message="No finished gameweeks yet.",
        )

    def projection_table(self) -> Table:
        gws = self.form_gws
        points = self._per_manager("points", "sum", gws).fillna(0)
        remaining = self.gws_remaining
        rows = []
        for m in self.managers:
            per_gw = points[m.entry] / len(gws) if gws else 0.0
            rows.append({
                **self._manager_cells(m.entry),
                "per_gw": f"{per_gw:.1f}",
                "projection": m.total + round(per_gw * remaining),
            })
        return Table(
            title="Projected Final Total",
            columns=[POS, MANAGER, Column("per_gw", "Form/GW", numeric=True), Column("projection", "Projected", numeric=True)],
            rows=rank_rows(rows, "projection") if gws else [],
            note=f"Current total + last-{self.form_window}-GW average × {remaining} GWs left",
            empty_message="No finished gameweeks yet.",
        )

    def highest_scores_table(self) -> Table:
        return self._peak_table("points", "Highest Gameweek Score", "Score")

    def bench_totals_table(self) -> Table:
        bench = self._per_manager("bench", "sum")
        rows = [{**self._manager_cells(entry), "bench": int(value)} for entry, value in bench.dropna().items()]
        return Table(
            title="Total Points Left on the Bench",
            columns=[POS, MANAGER, Column("bench", "Points", numeric=True)],
            rows=rank_rows(rows, "bench"),
        )

    def bench_peak_table(self) -> Table:
        return self._peak_table("bench", "Most Points Left on the Bench", "Points")

    @property
    def current_chip_half(self) -> int:
        """1 while the first set of chips is in play (GW1-19), 2 from GW20."""
        return 2 if (self.current_gw or 0) >= SECOND_CHIP_SET_FROM else 1

    def chip_half_gws(self, half: int) -> tuple[int, int]:
        if half == 1:
            return 1, SECOND_CHIP_SET_FROM - 1
        return SECOND_CHIP_SET_FROM, max(self.season_length, SECOND_CHIP_SET_FROM)

    def chip_table(self, half: int) -> Table:
        """Points scored in each chip week of one half of the season
        (gameweek points minus transfer hits)."""
        first, last = self.chip_half_gws(half)
        net = self.gameweeks.assign(net=self.gameweeks["points"] - self.gameweeks["hits"])
        net_by_gw = {(r.entry, r.gw): int(r.net) for r in net.itertuples()}

        rows = []
        for m in self.managers:
            uses = sorted(
                (c["event"], c["name"])
                for c in self.histories.get(m.entry, {}).get("chips", [])
                if first <= c["event"] <= last
            )
            row = {**self._manager_cells(m.entry), **{chip: [] for chip in CHIP_LABELS}}
            scores = []
            for gw, chip in uses:
                score = net_by_gw.get((m.entry, gw))
                if score is None:
                    continue
                scores.append(score)
                row.setdefault(chip, []).append(f"{score} (GW{gw})")
            for chip in CHIP_LABELS:
                row[chip] = ", ".join(row[chip]) or "–"
            row["used"] = len(scores)
            row["total"] = sum(scores)
            row["average"] = round(sum(scores) / len(scores), 1) if scores else None
            rows.append(row)

        if not any(row["used"] for row in rows):
            rows = []
        rows = rank_rows(rows, "average")
        for row in rows:
            row["average"] = "–" if row["average"] is None else f"{row['average']:.1f}"

        if half == 2 and self.current_chip_half == 1:
            empty = f"The second set of chips arrives in GW{SECOND_CHIP_SET_FROM}."
        else:
            empty = f"No chips played in GW{first}–{last} yet."
        return Table(
            title="Chip Scores",
            columns=[
                POS,
                MANAGER,
                *(Column(chip, label) for chip, label in CHIP_LABELS.items()),
                Column("used", "Used", numeric=True),
                Column("total", "Total", numeric=True),
                Column("average", "Per chip", numeric=True),
            ],
            rows=rows,
            note=CHIP_NOTE,
            empty_message=empty if self.managers else "No managers in this league yet.",
        )

    def chip_tables(self, half: int | None = None) -> TableChoice:
        """Chip scores with a dropdown for each half of the season; the
        current half unless `half` picks one."""
        options = []
        for h, name in ((1, "First half"), (2, "Second half")):
            first, last = self.chip_half_gws(h)
            options.append(TableOption(str(h), f"{name} · GW{first}–{last}", self.chip_table(h)))
        return TableChoice(
            title="Chip Scores",
            param="chips",
            label="Which chips",
            options=options,
            selected=str(half if half in (1, 2) else self.current_chip_half),
            note=CHIP_NOTE,
        )

    def top_score_per_gw_table(self) -> Table:
        rows = []
        for gw, group in self.gameweeks.groupby("gw"):
            best = group["points"].max()
            winners = [self._by_entry[e].name for e in group.loc[group["points"] == best, "entry"]]
            live = gw == self.current_gw and not self.current_gw_finished
            rows.append({"gw": f"{gw} (live)" if live else int(gw), "manager": " & ".join(winners), "score": int(best)})
        rows.reverse()  # latest gameweek first
        return Table(
            title="Top Score per Gameweek",
            columns=[Column("gw", "GW", numeric=True), Column("manager", "Manager"), Column("score", "Score", numeric=True)],
            rows=rows,
        )

    # ── season tracker ───────────────────────────────────────────────────────

    def rank_history(self) -> dict:
        """League position after every gameweek, for the season tracker chart.

        Positions are recomputed from each manager's running total; ties share
        the higher position. A manager with no entry for a gameweek (joined the
        game late) gets null there.
        """
        if self.gameweeks.empty:
            return {"gameweeks": [], "managers": []}
        totals, ranks = self._totals, self._ranks
        points = self.gameweeks.pivot(index="gw", columns="entry", values="points").sort_index()

        def as_list(frame: pd.DataFrame, entry: int) -> list[int | None]:
            if entry not in frame.columns:
                return [None] * len(frame.index)
            return [None if pd.isna(v) else int(v) for v in frame[entry]]

        return {
            "gameweeks": [int(gw) for gw in totals.index],
            "managers": [
                {
                    "entry": m.entry,
                    "name": m.name,
                    "team": m.team,
                    "ranks": as_list(ranks, m.entry),
                    "totals": as_list(totals, m.entry),
                    "points": as_list(points, m.entry),
                }
                for m in self.managers
            ],
        }

    # ── home page gameweek summary ───────────────────────────────────────────

    @property
    def played_gws(self) -> list[int]:
        return sorted(int(gw) for gw in self.gameweeks["gw"].unique())

    def manager(self, entry: int) -> Manager | None:
        return self._by_entry.get(entry)

    def final_gw_entries(self, up_to: int | None = None) -> dict[int, set[int]]:
        """Gameweeks with final scores (up to `up_to`), each with the managers who played it."""
        df = self.gameweeks[self.gameweeks["gw"].isin(self.final_gws)]
        if up_to is not None:
            df = df[df["gw"] <= up_to]
        return {int(gw): {int(e) for e in group["entry"]} for gw, group in df.groupby("gw")}

    def played_in(self, entry: int, gw: int) -> bool:
        """Whether a manager in this league has a score for the gameweek."""
        df = self.gameweeks
        return bool(((df["entry"] == entry) & (df["gw"] == gw)).any())

    def default_gw(self) -> int | None:
        """The current gameweek if it has scores yet, otherwise the latest that does."""
        played = self.played_gws
        if not played:
            return None
        return self.current_gw if self.current_gw in played else played[-1]

    def gameweek_options(self) -> list[dict]:
        """Gameweeks for the home page selector, newest first."""
        return [
            {"gw": gw, "label": f"Gameweek {gw}" + (" (live)" if self.is_live(gw) else "")}
            for gw in reversed(self.played_gws)
        ]

    def is_live(self, gw: int) -> bool:
        return gw == self.current_gw and not self.current_gw_finished

    def _rank_at(self, entry: int, gw: int) -> int | None:
        if gw not in self._ranks.index or entry not in self._ranks.columns:
            return None
        value = self._ranks.at[gw, entry]
        return None if pd.isna(value) else int(value)

    def gameweek_summary(self, gw: int) -> dict | None:
        """Best and worst scores of one gameweek, by points after transfer hits.

        Tied managers are all listed.
        """
        df = self.gameweeks[self.gameweeks["gw"] == gw]
        if df.empty:
            return None
        df = df.assign(net=df["points"] - df["hits"])

        def card(row) -> dict:
            entry = int(row.entry)
            manager = self._by_entry[entry]
            rank, rank_before = self._rank_at(entry, gw), self._rank_at(entry, gw - 1)
            return {
                "entry": entry,
                "name": manager.name,
                "first_name": manager.name.split()[0] if manager.name.strip() else manager.name,
                "team": manager.team,
                "net": int(row.net),
                "points": int(row.points),
                "hits": int(row.hits),
                "bench": int(row.bench),
                "total": int(row.total),
                "chip": CHIP_LABELS.get(self._chips.get((entry, gw)), self._chips.get((entry, gw))),
                "rank": rank,
                "rank_before": rank_before,
                "movement": None if rank is None or rank_before is None else rank_before - rank,
                "initials": _initials(manager.name),
            }

        average = float(df["net"].mean())
        return {
            "gw": gw,
            "live": self.is_live(gw),
            "final": gw in self.final_gws,
            "average": round(average),
            "managers_played": len(df),
            "league_size": len(self.managers),
            "best": [card(r) for r in df[df["net"] == df["net"].max()].itertuples()],
            "worst": [card(r) for r in df[df["net"] == df["net"].min()].itertuples()],
        }

    def league_context(self, gw: int, entry: int) -> dict:
        """Where a manager stood in the league after a gameweek, for the roast."""
        totals = self._totals.loc[gw].dropna().sort_values(ascending=False)
        ranks = self._ranks.loc[gw]
        table = [
            {"entry": int(e), "pos": int(ranks[e]), "name": self._by_entry[int(e)].name, "total": int(t)}
            for e, t in totals.items()
        ]
        index = next(i for i, row in enumerate(table) if row["entry"] == entry)
        me = table[index]

        def neighbour(i: int) -> dict | None:
            if not 0 <= i < len(table):
                return None
            row = table[i]
            return {"name": row["name"], "pos": row["pos"], "gap": abs(row["total"] - me["total"])}

        positions = [int(r) for r in self._ranks.loc[:gw, entry].dropna()] if entry in self._ranks.columns else []
        net = self.gameweeks.assign(net=self.gameweeks["points"] - self.gameweeks["hits"])
        net = net[net["gw"] <= gw]
        lowest = net[net["net"] == net.groupby("gw")["net"].transform("min")]

        return {
            "table": table,
            "pos": me["pos"],
            "league_size": len(table),
            "gap_to_leader": table[0]["total"] - me["total"],
            "above": neighbour(index - 1),
            "below": neighbour(index + 1),
            "positions": positions,
            "best_position": min(positions) if positions else None,
            "worst_position": max(positions) if positions else None,
            "lowest_scores": int((lowest["entry"] == entry).sum()),
        }


def _initials(name: str) -> str:
    parts = [p for p in name.split() if p]
    if not parts:
        return "?"
    return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()


def _gw_range(gws: list[int]) -> str:
    if not gws:
        return ""
    return f"GW{gws[0]}" if len(gws) == 1 else f"GW{gws[0]}–{gws[-1]}"
