"""Validated application settings loaded from environment variables."""

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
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
    enable_epic: bool = True
    epic_promotions_url: str = (
        "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
    )
    epic_locale: str = "en-US"
    epic_country: str = "US"
    epic_allow_countries: str = "US"
    region: str = "US"
    currency: str = "USD"
    language: str = "en-US"
    default_timezone: str = "UTC"
    min_discount_percent: int = Field(default=75, ge=0, le=100)
    http_connect_timeout: float = Field(default=10, gt=0)
    http_read_timeout: float = Field(default=30, gt=0)
    http_max_connections: int = Field(default=20, gt=0)
    http_max_keepalive_connections: int = Field(default=10, gt=0)

    @field_validator("region", "currency")
    @classmethod
    def uppercase_codes(cls, value: str) -> str:
        return value.strip().upper()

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
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide immutable-by-convention settings object."""

    return Settings()
