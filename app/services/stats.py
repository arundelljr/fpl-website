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


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    numeric: bool = False
    sub_key: str | None = None  # optional second, muted line in the same cell


@dataclass
class Table:
    title: str
    columns: list[Column]
    rows: list[dict]
    note: str = ""
    empty_message: str = "No gameweeks played yet."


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


@dataclass
class LeagueStats:
    league_name: str
    standings: list[dict]
    events: list[dict]
    histories: dict[int, dict]
    form_window: int = 5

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

    # ── helpers ──────────────────────────────────────────────────────────────

    def _manager_cells(self, entry: int) -> dict:
        m = self._by_entry[entry]
        return {"manager": m.name, "team": m.team}

    def _per_manager(self, column: str, how: str, gws: list[int] | None = None) -> pd.Series:
        """Aggregate one gameweek column per manager; managers with no rows get NaN."""
        df = self.gameweeks if gws is None else self.gameweeks[self.gameweeks["gw"].isin(gws)]
        agg = df.groupby("entry")[column].agg(how)
        return agg.reindex([m.entry for m in self.managers])

    @staticmethod
    def _with_positions(rows: list[dict], key: str) -> list[dict]:
        """Sort rows by `key` (high first) and add a "pos" with ties sharing a position."""
        rows = sorted(rows, key=lambda r: (r[key] is None, -(r[key] or 0)))
        previous, pos = object(), 0
        for i, row in enumerate(rows, start=1):
            if row[key] != previous:
                pos, previous = i, row[key]
            row["pos"] = pos if row[key] is not None else "–"
        return rows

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
            rows=self._with_positions(rows, "value"),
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
            rows=self._with_positions(rows, "points") if gws else [],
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
            rows=self._with_positions(rows, "projection") if gws else [],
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
            rows=self._with_positions(rows, "bench"),
        )

    def bench_peak_table(self) -> Table:
        return self._peak_table("bench", "Most Points Left on the Bench", "Points")

    def chip_table(self) -> Table:
        """Points scored in each chip week (gameweek points minus transfer hits).

        Each chip can be played once per half-season, so a manager can have
        two scores per chip type.
        """
        net = self.gameweeks.assign(net=self.gameweeks["points"] - self.gameweeks["hits"])
        net_by_gw = {(r.entry, r.gw): int(r.net) for r in net.itertuples()}

        rows = []
        for m in self.managers:
            uses = sorted(
                (c["event"], c["name"]) for c in self.histories.get(m.entry, {}).get("chips", [])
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

        rows = self._with_positions(rows, "average")
        for row in rows:
            row["average"] = "–" if row["average"] is None else f"{row['average']:.1f}"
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
            note="Chip-week points after transfer hits, ranked by points per chip",
            empty_message="No managers in this league yet.",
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
        totals = self.gameweeks.pivot(index="gw", columns="entry", values="total").sort_index()
        points = self.gameweeks.pivot(index="gw", columns="entry", values="points").sort_index()
        ranks = totals.rank(axis=1, method="min", ascending=False)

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


def _gw_range(gws: list[int]) -> str:
    if not gws:
        return ""
    return f"GW{gws[0]}" if len(gws) == 1 else f"GW{gws[0]}–{gws[-1]}"
