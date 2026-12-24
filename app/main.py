"""FPL league site — FastAPI application."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import settings
from app.services import fpl_api
from app.services.fpl_api import FPLDataUnavailable, Snapshot
from app.services.stats import LeagueStats

logging.basicConfig(level=logging.INFO)

APP_DIR = Path(__file__).parent
TZ = ZoneInfo(settings.TIMEZONE)

app = FastAPI(title="FPL League", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")

PAGES = {
    "/": "home",
    "/league_tables": "league_tables",
    "/scoring_info": "scoring_info",
    "/season_tracker": "season_tracker",
}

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
    )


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
    context = {
        "active": PAGES[request.url.path],
        "site_name": stats.league_name,
        "status": _status(stats, snapshot),
        "flash": flash,
        "path": request.url.path,
        **page_context(stats),
    }
    return templates.TemplateResponse(request, template, context)


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return await _render(request, "home.html", lambda stats: {"stats": stats})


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
async def scoring_info(request: Request):
    return await _render(
        request,
        "tables.html",
        lambda stats: {
            "title": "Scoring Info",
            "tables": [stats.highest_scores_table(), stats.bench_totals_table(), stats.bench_peak_table()],
            "wide_tables": [stats.chip_table(), stats.top_score_per_gw_table()],
        },
    )


@app.get("/season_tracker", response_class=HTMLResponse)
async def season_tracker(request: Request):
    return await _render(request, "season_tracker.html", lambda stats: {"history": stats.rank_history()})


@app.post("/refresh")
async def refresh(next: str = "/"):
    result = await fpl_api.cache.refresh()
    target = next if next in PAGES else "/"
    return RedirectResponse(f"{target}?refresh={result}", status_code=303)
