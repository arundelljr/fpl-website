# FPL league site

A website for a Fantasy Premier League classic league. It shows:

- **Home**: the best and worst score of any gameweek (the current one by default). Each manager's squad for that week opens underneath, with points, captain and auto-subs, and a "Roast Me" section has Claude roast the week's worst manager. Below them is the week's differential: the low-owned player who gained a manager the most on the league.
- **League Tables**: the standings, form over the last five finished gameweeks, and a projected final table if that form continues.
- **Scoring Info**: each manager's best gameweek, points left on the bench, chip scores for each half of the season (chips reset at GW20) and the top scorer of every gameweek.
- **Season Tracker**: an interactive chart of everyone's league position, week by week.
- **Scouting Report**: what everyone's squads say about how the league picks: differentials of the season and of each week, the most selected players (against worldwide ownership), the most captained, captain regret, the player who has cost each manager most, the best and worst transfers, and how alike everyone's squads are.

All data comes from the public FPL API, so the site needs no keys or logins. It's a small FastAPI app that renders Jinja templates. It used to be a Streamlit app.

## Run it locally

```sh
python3.11 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env          # then set LEAGUE_ID
.venv/bin/uvicorn app.main:app --reload --port 8080
```

Open http://localhost:8080. Run the tests with `.venv/bin/python -m pytest`.

## Configuration

Settings are read from environment variables, or from `.env` when running locally. See `.env.example`.

| Variable | Default | What it does |
|---|---|---|
| `LEAGUE_ID` | `1045987` | The classic league to show. **League IDs change every season.** Copy the new one from the league's URL. |
| `FPL_API_URL` | `https://fantasy.premierleague.com/api` | Where FPL data is fetched from. On Cloud Run, the relay's address (see below). |
| `FPL_RELAY_SECRET` | none | Sent to the relay with every request. Must match the Worker's `RELAY_SECRET`. |
| `CACHE_TTL_SECONDS` | `900` | How long fetched data is reused before a page view fetches it again. |
| `REFRESH_COOLDOWN_SECONDS` | `60` | Minimum gap between presses of the Refresh button. |
| `RETRY_AFTER_ERROR_SECONDS` | `60` | How long to wait before retrying the FPL API after a failure. |
| `FORM_WINDOW` | `5` | Number of finished gameweeks the form table and projection use. |
| `TIMEZONE` | `Europe/London` | Timezone for the "Updated" time. |
| `ANTHROPIC_API_KEY` | none | Turns on roasts. Use a personal Anthropic Console account. |
| `ROAST_MODEL` | `claude-opus-5-6` | Claude model that writes the roasts. |
| `ROAST_BUCKET` | none | Cloud Storage bucket where roasts and finished gameweeks' squads are saved. Without it, they go to `.data/`, which Cloud Run wipes on restart. |

## How it works

- `app/services/fpl_api.py` fetches the league standings, the season's gameweeks and each manager's history. That's 2 requests plus one per manager, made concurrently. The result is cached in memory. If the FPL API is down (it's often offline while gameweeks update), the site keeps serving the last data it fetched and shows a warning.
- `app/services/stats.py` turns that data into the tables and the chart data. It's pure pandas with no network access, so it's covered by offline tests in `tests/`.
- `app/services/archive.py` keeps every manager's squad for each gameweek with final scores. Those never change, so each is fetched from FPL once (one request for the week's player points, plus two per manager) and saved to the bucket. The first visit after deploying fetches the season so far, about 250 requests, which takes around 15 seconds. After that, only a newly finished gameweek is fetched.
- `app/services/scouting.py` turns the saved squads into the Scouting Report. Most of it uses "points gained on the league": what a player earned a manager minus what they earned the league's average manager. Added up over all a manager's players, that's exactly their points minus the league average.
- `app/main.py` holds the routes. `app/templates/` and `app/static/` hold the pages, the styling and the season tracker chart, which is plain JavaScript with no chart library.

## Roast Me

Once a gameweek's final scores are confirmed (bonus points included), the first visit to that gameweek asks Claude for a roast of the worst-scoring manager. The roast is saved and shown to everyone after that, so it costs one API call per gameweek, about 2–5 cents. The prompt includes the manager's picks, captain, bench, transfers and hits for the week, and their season so far from the Scouting Report: captain regret, worst transfer, costliest player and best differential. The instructions keep it to FPL decisions. Edit `SYSTEM_PROMPT` in `app/services/roast.py` to change the tone.

## Deploy (Cloud Run)

The `Dockerfile` serves the app on `$PORT`, as Cloud Run expects. From this folder, logged in to gcloud with the right account and project:

```sh
gcloud run deploy fpl-website --source . --region europe-west2 \
  --allow-unauthenticated
```

### The FPL relay

FPL refuses requests from Cloud Run's shared outgoing addresses (it answers 403), but accepts requests from Cloudflare. So on Cloud Run the site fetches FPL data through a small Cloudflare Worker, `relay/worker.js`, on Cloudflare's free plan. It only passes on `GET /api/...` requests that carry the secret header.

1. In Cloudflare, create a Worker, paste in `relay/worker.js` and deploy.
2. In the Worker's Settings > Variables and Secrets, add a secret `RELAY_SECRET` with a long random value.
3. On Cloud Run, set `FPL_API_URL` to `https://<worker address>/api` and `FPL_RELAY_SECRET` to the same value.

Locally, leave both unset: the site calls FPL directly.
