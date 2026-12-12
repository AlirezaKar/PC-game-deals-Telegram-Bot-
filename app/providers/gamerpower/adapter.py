"""GamerPower active giveaway adapter with fail-closed promotion semantics.

API documentation and terms: https://www.gamerpower.com/api-read
The adapter uses the documented active-giveaways endpoint, applies filters locally,
and preserves provider claim/source URLs and instructions. It does not scrape pages.
"""

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from app.config.settings import Settings, get_settings
from app.domain.entities import PromotionCandidate
from app.providers.base import (
    ProviderCapabilities,
    ProviderError,
    ProviderHealth,
    ProviderHealthStatus,
    ProviderHTTPError,
    ProviderRateLimitError,
    ProviderSchemaError,
)
from app.providers.gamerpower.schemas import GamerPowerGiveawayDTO
from app.providers.public_http import PublicJSONClient
from app.services.promotion_classifier import classify_promotion

logger = logging.getLogger(__name__)

# The API's platforms are a comma-separated label list, not a stable store catalogue.
PLATFORM_ALIASES = {
    "pc": ("pc", "PC"),
    "steam": ("steam", "Steam"),
    "epic games": ("epic-games", "Epic Games"),
    "epic games store": ("epic-games", "Epic Games Store"),
    "gog": ("gog", "GOG"),
    "ubisoft": ("ubisoft-connect", "Ubisoft"),
    "ubisoft connect": ("ubisoft-connect", "Ubisoft Connect"),
    "origin": ("ea-app", "Origin"),
    "ea app": ("ea-app", "EA app"),
    "battle.net": ("battle-net", "Battle.net"),
    "battlenet": ("battle-net", "Battle.net"),
    "itch.io": ("itch-io", "itch.io"),
    "amazon prime gaming": ("prime-gaming", "Amazon Prime Gaming"),
    "prime gaming": ("prime-gaming", "Prime Gaming"),
}

PERMANENT_CUES = (
    "keep forever",
    "yours to keep",
    "claim and keep",
    "free to keep",
    "permanent ownership",
    "own permanently",
    "keep the game",
)
WEEKEND_CUES = ("free weekend", "free-to-play weekend", "play free this weekend")
TEMPORARY_CUES = ("free trial", "limited-time access", "temporary access")


class GamerPowerProvider:
    """Fetch active PC giveaways from GamerPower's documented public API."""

    name = "gamerpower"
    capabilities = ProviderCapabilities(
        free_to_keep=True,
        free_weekends=True,
        background_polling_permitted=True,
    )

    def __init__(
        self,
        client: PublicJSONClient | None = None,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.client = client or PublicJSONClient(
            "https://www.gamerpower.com/api",
            user_agent="pc-game-deals-telegram-bot/0.1.0 (private personal use)",
        )
        self._clock = clock
        self._last_schema_rejections = 0

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "GamerPowerProvider":
        config = settings or get_settings()
        if not config.enable_gamerpower:
            raise ValueError("GamerPower is disabled by ENABLE_GAMERPOWER")
        client = PublicJSONClient(
            config.gamerpower_api_base_url,
            user_agent="pc-game-deals-telegram-bot/0.1.0 (private personal use)",
            timeout=httpx.Timeout(
                connect=config.http_connect_timeout,
                read=config.http_read_timeout,
                write=config.http_read_timeout,
                pool=config.http_connect_timeout,
            ),
            max_connections=config.http_max_connections,
        )
        return cls(client)

    async def close(self) -> None:
        await self.client.close()

    async def health_check(self) -> ProviderHealth:
        try:
            await self.fetch_giveaways()
            if self._last_schema_rejections:
                return ProviderHealth(
                    self.name,
                    ProviderHealthStatus.DEGRADED,
                    self._clock(),
                    "some giveaway records were malformed",
                )
        except ProviderRateLimitError:
            return ProviderHealth(self.name, ProviderHealthStatus.RATE_LIMITED, self._clock())
        except ProviderHTTPError as error:
            return ProviderHealth(
                self.name, ProviderHealthStatus.DEGRADED, self._clock(), error.code
            )
        except ProviderSchemaError as error:
            return ProviderHealth(
                self.name, ProviderHealthStatus.SCHEMA_ERROR, self._clock(), error.code
            )
        except ProviderError as error:
            return ProviderHealth(
                self.name, ProviderHealthStatus.DEGRADED, self._clock(), error.code
            )
        return ProviderHealth(self.name, ProviderHealthStatus.HEALTHY, self._clock())

    async def fetch_giveaways(
        self,
        platforms: list[str] | None = None,
        giveaway_type: str | None = None,
    ) -> list[PromotionCandidate]:
        """Fetch the active list and apply platform/type filters locally.

        No `platform` or `type` query parameters are sent: avoiding undocumented
        filtering behavior is safer than depending on guessed API parameters.
        """

        payload = await self.client.get_json("giveaways")
        if isinstance(payload, dict) and payload.get("status") == 0:
            return []
        if not isinstance(payload, list):
            raise ProviderSchemaError("GamerPower response did not contain a giveaway list")

        allowed = {value.strip().casefold() for value in platforms or [] if value.strip()}
        self._last_schema_rejections = 0
        candidates: list[PromotionCandidate] = []
        rejected = 0
        for raw in payload:
            try:
                giveaway = GamerPowerGiveawayDTO.model_validate(raw)
                if giveaway.status.casefold() != "active":
                    continue
                platform = self._select_pc_platform(giveaway.platform_names)
                if platform is None:
                    continue
                if allowed and not any(
                    value.casefold() in allowed for value in (platform[0], platform[1], "pc")
                ):
                    continue
                if giveaway_type and (giveaway.type or "").casefold() != giveaway_type.casefold():
                    continue
                candidate = self._map_giveaway(giveaway, platform)
                if candidate is not None:
                    candidates.append(candidate)
            except (ValidationError, ValueError, TypeError, InvalidOperation) as error:
                rejected += 1
                # Do not log provider text/URLs; retain only a safe count and exception class.
                logger.warning(
                    "Rejected malformed GamerPower record",
                    extra={
                        "provider": self.name,
                        "record_type": "giveaway",
                        "error_type": type(error).__name__,
                    },
                )
        self._last_schema_rejections = rejected
        if payload and rejected == len(payload):
            raise ProviderSchemaError("No valid giveaway records were present in the response")
        return candidates

    def _map_giveaway(
        self, giveaway: GamerPowerGiveawayDTO, platform: tuple[str, str]
    ) -> PromotionCandidate | None:
        if (giveaway.type or "").strip().casefold() != "game":
            return None
        end_date = self._parse_date(giveaway.end_date)
        now = self._clock().astimezone(UTC)
        if end_date is not None and end_date <= now:
            return None
        claim_url = self._safe_https_url(giveaway.open_giveaway_url or giveaway.gamerpower_url)
        source_url = self._safe_https_url(giveaway.gamerpower_url or claim_url)
        full_text = " ".join(
            (giveaway.title, giveaway.description, giveaway.instructions)
        ).casefold()
        explicit_weekend = any(cue in full_text for cue in WEEKEND_CUES)
        temporary = any(cue in full_text for cue in TEMPORARY_CUES)
        permanent = any(cue in full_text for cue in PERMANENT_CUES)
        has_paid_price = self._has_positive_worth(giveaway.worth)
        classification = classify_promotion(
            product_type="game",
            provider_giveaway=True,
            permanent_entitlement=permanent,
            authoritative_entitlement=False,
            temporary_access=temporary,
            explicit_free_weekend=explicit_weekend,
            paid_price_evidence=has_paid_price,
            has_bounded_window=end_date is not None,
        )
        description = (
            "\n\n".join(
                part.strip()
                for part in (giveaway.description, giveaway.instructions)
                if part.strip()
            )
            or None
        )
        return PromotionCandidate(
            title=giveaway.title,
            promotion_type=classification.promotion_type,
            verification_status=classification.verification_status,
            claim_url=claim_url,
            ends_at=end_date,
            provider=self.name,
            provider_promotion_id=str(giveaway.id),
            provider_store_id=platform[0],
            store_name=platform[1],
            description=description,
            product_type="game",
            entitlement_type=classification.entitlement_type,
            source_url=source_url,
            is_active=True,
        )

    @staticmethod
    def _select_pc_platform(platforms: list[str]) -> tuple[str, str] | None:
        recognized: list[tuple[str, str]] = []
        for platform in platforms:
            normalized = platform.strip().casefold()
            if normalized in PLATFORM_ALIASES:
                recognized.append(PLATFORM_ALIASES[normalized])
            elif normalized.startswith("pc ") or normalized.startswith("pc("):
                recognized.append(PLATFORM_ALIASES["pc"])
        # Prefer a concrete store when the source reports several platforms.
        for identifier, _name in recognized:
            if identifier != "pc":
                return next(item for item in recognized if item[0] == identifier)
        return recognized[0] if recognized else None

    @staticmethod
    def _safe_https_url(url: str | None) -> str:
        if not url:
            raise ValueError("giveaway has no claim URL")
        parsed = urlsplit(url.strip())
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("giveaway URL must be a credential-free HTTPS URL")
        return url.strip()

    @staticmethod
    def _parse_date(value: Any) -> datetime | None:
        if value is None or str(value).strip().casefold() in {"", "n/a", "none", "tba"}:
            return None
        if isinstance(value, datetime):
            parsed = value
        else:
            normalized = str(value).strip().replace("Z", "+00:00")
            try:
                parsed = datetime.fromisoformat(normalized)
            except ValueError as error:
                raise ValueError("invalid GamerPower end date") from error
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)

    @staticmethod
    def _has_positive_worth(value: str | None) -> bool:
        if not value:
            return False
        match = re.search(r"\d+(?:[.,]\d{1,2})?", value.replace(",", ""))
        if not match:
            return False
        try:
            return Decimal(match.group()).is_finite() and Decimal(match.group()) > 0
        except InvalidOperation:
            return False
