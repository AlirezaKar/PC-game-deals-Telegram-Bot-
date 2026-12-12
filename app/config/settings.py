"""Validated application settings loaded from environment variables."""

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration; secrets are never included in repr output."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "game-deals-bot"
    log_level: str = "INFO"
    database_url: str = "postgresql+asyncpg://gamebot:change-me@localhost:5432/gamebot"
    telegram_bot_token: SecretStr | None = None
    telegram_default_chat_id: int | None = None
    enable_itad: bool = True
    itad_api_key: SecretStr | None = None
    itad_api_base_url: str = "https://api.isthereanydeal.com"
    enable_gamerpower: bool = True
    gamerpower_api_base_url: str = "https://www.gamerpower.com/api"
    enable_epic: bool = False
    epic_promotions_url: str = (
        "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
    )
    epic_locale: str = "en-US"
    epic_country: str = "US"
    epic_allow_countries: str = "US"
    region: str = "US"
    currency: str = "USD"
    ingestion_regions: str | None = None
    language: str = "en-US"
    default_timezone: str = "UTC"
    min_discount_percent: int = Field(default=75, ge=0, le=100)
    itad_minimum_discount_percent: int = Field(default=50, ge=0, le=99)
    itad_max_pages_per_poll: int = Field(default=5, ge=1, le=10)
    itad_poll_interval_seconds: int = Field(default=21600, ge=3600)
    gamerpower_poll_interval_seconds: int = Field(default=21600, ge=3600)
    epic_poll_interval_seconds: int = Field(default=21600, ge=3600)
    worker_tick_seconds: int = Field(default=30, ge=5, le=300)
    notification_batch_size: int = Field(default=20, ge=1, le=100)
    notification_max_attempts: int = Field(default=5, ge=1, le=12)
    http_connect_timeout: float = Field(default=10, gt=0)
    http_read_timeout: float = Field(default=30, gt=0)
    http_max_connections: int = Field(default=20, gt=0)
    http_max_keepalive_connections: int = Field(default=10, gt=0)

    @field_validator("region", "currency")
    @classmethod
    def uppercase_codes(cls, value: str, info: ValidationInfo) -> str:
        normalized = value.strip().upper()
        expected_length = 2 if info.field_name == "region" else 3
        if (
            len(normalized) != expected_length
            or not normalized.isascii()
            or not normalized.isalpha()
        ):
            raise ValueError("region must be two letters and currency must be three letters")
        return normalized

    @field_validator("ingestion_regions")
    @classmethod
    def validate_ingestion_regions(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        pairs = [item.strip().upper() for item in value.split(",") if item.strip()]
        if not pairs or len(pairs) > 5:
            raise ValueError(
                "ingestion_regions must contain between one and five REGION:CURRENCY pairs"
            )
        for pair in pairs:
            parts = pair.split(":")
            if len(parts) != 2 or len(parts[0]) != 2 or len(parts[1]) != 3:
                raise ValueError("ingestion_regions entries must use REGION:CURRENCY format")
            if (
                not parts[0].isascii()
                or not parts[0].isalpha()
                or not parts[1].isascii()
                or not parts[1].isalpha()
            ):
                raise ValueError("ingestion_regions codes must contain letters only")
        return ",".join(dict.fromkeys(pairs))

    @field_validator("itad_api_base_url", "gamerpower_api_base_url", "epic_promotions_url")
    @classmethod
    def require_secure_provider_urls(cls, value: str) -> str:
        parsed = urlsplit(value.strip())
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "provider base URLs must be credential-free HTTPS URLs without query strings"
            )
        return value.rstrip("/")

    @field_validator("default_timezone")
    @classmethod
    def validate_default_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("default_timezone must be a valid IANA timezone") from error
        return value

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            raise ValueError("log_level must be a standard logging level")
        return normalized

    @model_validator(mode="after")
    def validate_keepalive_pool(self) -> "Settings":
        if self.http_max_keepalive_connections > self.http_max_connections:
            raise ValueError("keepalive connections cannot exceed max connections")
        if self.ingestion_regions is not None and (self.region, self.currency) not in tuple(
            (item.split(":", 1)[0], item.split(":", 1)[1])
            for item in self.ingestion_regions.split(",")
        ):
            raise ValueError("REGION/CURRENCY must be included in INGESTION_REGIONS")
        return self

    @property
    def supported_region_currencies(self) -> tuple[tuple[str, str], ...]:
        if self.ingestion_regions is None:
            return ((self.region, self.currency),)
        return tuple(
            (item.split(":", 1)[0], item.split(":", 1)[1])
            for item in self.ingestion_regions.split(",")
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide immutable-by-convention settings object."""

    return Settings()
