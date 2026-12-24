"""App settings, read from environment variables (or a local .env file)."""

import os

from dotenv import load_dotenv

load_dotenv()


class Settings:
    # FPL classic league to show. League IDs change every season: copy the new
    # one from the league's URL on fantasy.premierleague.com
    # (.../leagues/<LEAGUE_ID>/standings/c).
    LEAGUE_ID: int = int(os.environ.get("LEAGUE_ID", "1045987"))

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


settings = Settings()
