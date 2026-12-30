"""App settings, read from environment variables (or a local .env file)."""

import os

from dotenv import load_dotenv

load_dotenv()


class Settings:
    # FPL classic league to show. League IDs change every season: copy the new
    # one from the league's URL on fantasy.premierleague.com
    # (.../leagues/<LEAGUE_ID>/standings/c).
    LEAGUE_ID: int = int(os.environ.get("LEAGUE_ID", "1045987"))

    # Where FPL data is fetched from. FPL refuses requests from Cloud Run's
    # shared addresses, so on Cloud Run point this at the Cloudflare Worker in
    # relay/worker.js (https://<worker>.workers.dev/api) and set the same
    # secret here and on the Worker.
    FPL_API_URL: str = os.environ.get("FPL_API_URL", "https://fantasy.premierleague.com/api").rstrip("/")
    FPL_RELAY_SECRET: str = os.environ.get("FPL_RELAY_SECRET", "")

    # How long fetched FPL data is reused before the next page view refetches it.
    CACHE_TTL_SECONDS: int = int(os.environ.get("CACHE_TTL_SECONDS", "900"))

    # Minimum gap between manual "Refresh" presses, to stay polite to the FPL API.
    REFRESH_COOLDOWN_SECONDS: int = int(os.environ.get("REFRESH_COOLDOWN_SECONDS", "60"))

    # After a failed fetch, wait this long before trying the FPL API again.
    RETRY_AFTER_ERROR_SECONDS: int = int(os.environ.get("RETRY_AFTER_ERROR_SECONDS", "60"))

    # Number of finished gameweeks the form table and projection use.
    FORM_WINDOW: int = int(os.environ.get("FORM_WINDOW", "5"))

    # Timezone for "last updated" times shown on the site.
    TIMEZONE: str = os.environ.get("TIMEZONE", "Europe/London")

    # ── "Roast Me" (worst score of the week, written by Claude) ──────────────
    # On when an Anthropic API key is set. For local development with another
    # credential (an `ant auth login` profile), set ROASTS_ENABLED=true instead.
    ROASTS_ENABLED: bool = (
        os.environ.get("ROASTS_ENABLED", "").lower() == "true" or bool(os.environ.get("ANTHROPIC_API_KEY"))
    )
    ROAST_MODEL: str = os.environ.get("ROAST_MODEL", "claude-opus-5-6")

    # Where generated roasts, and every squad from gameweeks with final scores,
    # are saved so each is written or fetched once. Set ROAST_BUCKET (a Cloud
    # Storage bucket name) on Cloud Run; without it they go to a local folder,
    # which Cloud Run wipes on every restart.
    ROAST_BUCKET: str = os.environ.get("ROAST_BUCKET", "")
    ROAST_DIR: str = os.environ.get("ROAST_DIR", ".data")


settings = Settings()
