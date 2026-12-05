from datetime import UTC, date, datetime, tzinfo
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://postgres:postgres@127.0.0.1:15433/minemydinner"
    test_database_url: str = (
        "postgresql+psycopg://postgres:postgres@127.0.0.1:15433/minemydinner_test"
    )
    google_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    deepseek_api_key: SecretStr | None = None
    # Model IDs that replace the defaults in config/models.yaml. Empty keeps the default.
    gemini_model: str | None = None
    openai_model: str | None = None
    deepseek_model: str | None = None
    gemini_embedding_model: str | None = None
    llm_monthly_cap_usd: Decimal = Decimal("20")
    extraction_log_max_rows: int = 500
    # Cross-site and DNS-rebinding guard for the API (see main.py). Set these from the
    # environment as JSON lists, e.g. ALLOWED_ORIGINS=["http://localhost:3000"].
    allowed_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    allowed_hosts: list[str] = ["localhost", "127.0.0.1"]
    # Saved screenshots. The data folder is git-ignored.
    image_dir: Path = REPO_ROOT / "backend" / "data" / "images"
    # The app's time zone, an IANA name such as "Asia/Shanghai": today's date and a saved
    # plan's date are read in it. Unset uses the local zone of the machine the backend runs on.
    app_time_zone: str | None = None
    # The engine of new chat threads: the planning workflow or the main agent. A thread keeps
    # the engine it was created with.
    chat_engine: Literal["workflow", "agent"] = "workflow"

    @field_validator("app_time_zone")
    @classmethod
    def _known_zone(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        try:
            ZoneInfo(value.strip())
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError(f"Unknown time zone: {value}") from error
        return value.strip()

    def model_overrides(self) -> dict[str, str | None]:
        return {
            "gemini": self.gemini_model,
            "openai": self.openai_model,
            "deepseek": self.deepseek_model,
            "gemini_embedding": self.gemini_embedding_model,
        }


def app_zone(settings: Settings) -> tzinfo | None:
    """The app's time zone; None for the machine's local zone."""
    return ZoneInfo(settings.app_time_zone) if settings.app_time_zone else None


def local_date(moment: datetime, settings: Settings) -> date:
    """The date of an aware time in the app's time zone."""
    zone = app_zone(settings)
    # astimezone() with no zone converts to the machine's local zone, daylight saving included.
    return (moment.astimezone(zone) if zone is not None else moment.astimezone()).date()


def app_today(settings: Settings) -> date:
    return local_date(datetime.now(UTC), settings)


@lru_cache
def get_settings() -> Settings:
    return Settings()
