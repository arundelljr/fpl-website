"""FPL league site — FastAPI application."""

from __future__ import annotations

import inspect
import logging
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import settings
from app.services import fpl_api
from app.services.archive import ArchiveIncomplete, GameweekArchive
from app.services.fpl_api import FPLDataUnavailable, Snapshot
from app.services.roast import Roaster, build_prompt, claude_writer
from app.services.scouting import Scouting
from app.services.squads import SquadCache
from app.services.stats import LeagueStats
from app.services.storage import JSONStore, LocalStore, make_store

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

APP_DIR = Path(__file__).parent
TZ = ZoneInfo(settings.TIMEZONE)

app = FastAPI(title="FPL League", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


templates.env.filters["ordinal"] = _ordinal

PAGES = {
    "/": "home",
    "/league_tables": "league_tables",
    "/scoring_info": "scoring_info",
    "/season_tracker": "season_tracker",
    "/scouting_report": "scouting_report",
}


def _make_store() -> JSONStore:
    try:
        return make_store(settings.ROAST_BUCKET, settings.ROAST_DIR)
    except Exception:
        log.exception("Couldn't open the bucket; saving data locally instead")
        return LocalStore(settings.ROAST_DIR)


def _make_roaster(store: JSONStore) -> Roaster:
    writer = None
    if settings.ROASTS_ENABLED:
        try:
            writer = claude_writer(settings.ROAST_MODEL)
        except Exception:
            log.exception("Couldn't set up the Anthropic client; roasts are off")
    return Roaster(store=store, writer=writer, model=settings.ROAST_MODEL)


store = _make_store()
roaster = _make_roaster(store)
squads = SquadCache(ttl=settings.CACHE_TTL_SECONDS)
archive = GameweekArchive(store, settings.LEAGUE_ID)

REFRESH_MESSAGES = {
    "done": ("ok", "Data refreshed from FPL."),
    "cooldown": ("info", "Data was refreshed less than a minute ago — try again shortly."),
    "failed": ("warn", "Couldn't refresh from FPL just now."),
}


@lru_cache(maxsize=2)
def build_stats(snapshot: Snapshot) -> LeagueStats:
    """Stats for a snapshot, computed once per fetch rather than per page view."""
    return LeagueStats(
        league_name=snapshot.league_name,
        standings=snapshot.standings,
        events=snapshot.events,
        histories=snapshot.histories,
        form_window=settings.FORM_WINDOW,
        players=snapshot.players,
    )


async def _scouting(stats: LeagueStats, gws: dict[int, set[int]]) -> Scouting:
    """The Scouting Report's stats over some finished gameweeks
    ({gameweek: entries of the managers who played it}).

    Raises ArchiveIncomplete if FPL can't be reached for squads not saved yet.
    """
    gameweeks = await archive.load(gws, transport=fpl_api.cache.transport)
    return Scouting(stats.managers, stats.players, gameweeks)


async def _week_differential(stats: LeagueStats, summary: dict) -> dict:
    """The home page's differential of the week: {"state": ..., "picks": [...]}."""
    if not summary["final"]:
        return {"state": "waiting", "picks": []}
    gw = summary["gw"]
    try:
        scouting = await _scouting(stats, {gw: stats.final_gw_entries().get(gw, set())})
    except ArchiveIncomplete:
        return {"state": "unavailable", "picks": []}
    picks = scouting.week_differential(gw)
    return {"state": "ready" if picks else "none", "picks": picks}


def _status(stats: LeagueStats, snapshot: Snapshot) -> dict:
    cache = fpl_api.cache
    if stats.current_gw is None:
        gameweek = "Pre-season"
    elif stats.current_gw_finished:
        gameweek = f"Gameweek {stats.current_gw} · finished"
    else:
        gameweek = f"Gameweek {stats.current_gw} · in progress"
    return {
        "gameweek": gameweek,
        "updated": snapshot.fetched_at.astimezone(TZ).strftime("%a %-d %b, %H:%M"),
        "error": cache.last_error,
    }


async def _render(request: Request, template: str, page_context) -> HTMLResponse:
    try:
        snapshot = await fpl_api.cache.get()
    except FPLDataUnavailable as exc:
        return templates.TemplateResponse(
            request,
            "error.html",
            {"active": None, "site_name": "FPL League", "message": str(exc), "path": request.url.path},
            status_code=503,
        )
    stats = build_stats(snapshot)
    flash = REFRESH_MESSAGES.get(request.query_params.get("refresh", ""))
    page = page_context(stats)
    if inspect.isawaitable(page):
        page = await page
    context = {
        "active": PAGES[request.url.path],
        "site_name": stats.league_name,
        "status": _status(stats, snapshot),
        "flash": flash,
        "path": request.url.path,
        **page,
    }
    return templates.TemplateResponse(request, template, context)


def _roast_state(summary: dict, saved: dict | None) -> str:
    if saved:
        return "ready"
    if not summary["final"]:
        return "waiting"  # scores can still change until bonus points are confirmed
    return "pending" if roaster.enabled else "disabled"


@app.get("/", response_class=HTMLResponse)
async def home(request: Request, gw: str | None = None):
    requested = int(gw) if gw and gw.isdigit() else None

    async def context(stats: LeagueStats) -> dict:
        selected = requested if requested in stats.played_gws else stats.default_gw()
        summary = stats.gameweek_summary(selected) if selected else None
        saved = await roaster.saved(fpl_api.cache.league_id, selected) if summary else None
        return {
            "stats": stats,
            "summary": summary,
            "gw_options": stats.gameweek_options(),
            "roast": saved,
            "roast_state": _roast_state(summary, saved) if summary else None,
            "differential": await _week_differential(stats, summary) if summary else None,
        }

    return await _render(request, "home.html", context)


@app.get("/roast/{gw}")
async def roast(gw: int):
    """The roast for a finished gameweek, written on first request. Fetched by the home page."""
    try:
        snapshot = await fpl_api.cache.get()
    except FPLDataUnavailable:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    stats = build_stats(snapshot)
    summary = stats.gameweek_summary(gw)
    if summary is None:
        return JSONResponse({"status": "unknown_gameweek"}, status_code=404)
    if not summary["final"]:
        return JSONResponse({"status": "waiting"})

    async def make_prompt() -> tuple[str, list[str]]:
        worst = summary["worst"]
        detail = await fpl_api.fetch_gameweek_detail(
            [m["entry"] for m in worst], gw, transport=fpl_api.cache.transport
        )
        league = {m["entry"]: stats.league_context(gw, m["entry"]) for m in worst}
        try:
            scouting = await _scouting(stats, stats.final_gw_entries(up_to=gw))
            season = {m["entry"]: scouting.season_facts(m["entry"]) for m in worst}
        except ArchiveIncomplete:
            log.warning("Roasting GW%s without the season's squads", gw)
            season = {}
        prompt = build_prompt(snapshot.league_name, summary, detail, snapshot.players, league, season)
        return prompt, [m["name"] for m in worst]

    result = await roaster.get_or_write(snapshot.league_id, gw, make_prompt)
    if result:
        return JSONResponse({"status": "ready", "text": result["text"]})
    return JSONResponse({"status": "disabled" if not roaster.enabled else "unavailable"})


@app.get("/squad/{gw}/{entry}", response_class=HTMLResponse)
async def squad(request: Request, gw: int, entry: int):
    """A manager's squad for a gameweek: a fragment the home page loads when a card's squad is opened."""

    def message(text: str, status_code: int) -> HTMLResponse:
        return templates.TemplateResponse(request, "_squad.html", {"message": text}, status_code=status_code)

    unavailable = "Couldn't get this squad from FPL just now. Close it and open it again to retry."
    try:
        snapshot = await fpl_api.cache.get()
    except FPLDataUnavailable:
        return message(unavailable, 503)
    stats = build_stats(snapshot)
    manager = stats.manager(entry)
    if manager is None or not stats.played_in(entry, gw):
        return message("No squad for this gameweek.", 404)
    try:
        squad = await squads.squad(
            entry, gw, final=gw in stats.final_gws, players=snapshot.players, transport=fpl_api.cache.transport
        )
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        log.warning("Squad fetch failed: %r%s", exc, fpl_api._response_details(exc))
        return message(unavailable, 503)
    return templates.TemplateResponse(request, "_squad.html", {"squad": squad, "manager": manager, "gw": gw})


@app.get("/league_tables", response_class=HTMLResponse)
async def league_tables(request: Request):
    return await _render(
        request,
        "tables.html",
        lambda stats: {
            "title": "League Tables",
            "tables": [stats.league_table(), stats.form_table(), stats.projection_table()],
            "wide_tables": [],
        },
    )


@app.get("/scoring_info", response_class=HTMLResponse)
async def scoring_info(request: Request, chips: str | None = None):
    half = int(chips) if chips in ("1", "2") else None
    return await _render(
        request,
        "tables.html",
        lambda stats: {
            "title": "Scoring Info",
            "tables": [stats.highest_scores_table(), stats.bench_totals_table(), stats.bench_peak_table()],
            "wide_tables": [stats.chip_tables(half), stats.top_score_per_gw_table()],
        },
    )


@app.get("/scouting_report", response_class=HTMLResponse)
async def scouting_report(request: Request, transfers: str | None = None):
    async def context(stats: LeagueStats) -> dict:
        try:
            scouting = await _scouting(stats, stats.final_gw_entries())
        except ArchiveIncomplete:
            return {"scouting": None}
        return {"scouting": scouting, "transfers": scouting.transfer_tables(transfers)}

    return await _render(request, "scouting_report.html", context)


@app.get("/season_tracker", response_class=HTMLResponse)
async def season_tracker(request: Request):
    return await _render(request, "season_tracker.html", lambda stats: {"history": stats.rank_history()})


@app.post("/refresh")
async def refresh(next: str = "/"):
    result = await fpl_api.cache.refresh()
    target = next if next in PAGES else "/"
    return RedirectResponse(f"{target}?refresh={result}", status_code=303)
