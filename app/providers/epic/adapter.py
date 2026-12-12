"""Defensive Epic Games Store free-promotion discovery.

The public freeGamesPromotions storefront endpoint is undocumented and may change.
Treat schema errors as provider degradation, poll it independently, and never infer
permanent ownership from a zero price alone. Official API/terms information is
not available for this public endpoint; this code does not claim affiliation.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, urlsplit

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
from app.providers.epic.schemas import EpicProductDTO, EpicPromotionsResponseDTO
from app.providers.public_http import PublicJSONClient
from app.services.promotion_classifier import classify_promotion

logger = logging.getLogger(__name__)


class EpicPromotionsProvider:
    """Fetch current/upcoming Epic store offers and classify cautiously."""

    name = "epic"
    capabilities = ProviderCapabilities(
        free_to_keep=True,
        free_weekends=True,
        background_polling_permitted=True,
    )

    def __init__(
        self,
        *,
        endpoint_url: str = (
            "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
        ),
        locale: str = "en-US",
        country: str = "US",
        allow_countries: str = "US",
        client: PublicJSONClient | None = None,
        timeout: httpx.Timeout | None = None,
        max_connections: int = 10,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        parsed = urlsplit(endpoint_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Epic promotions endpoint must be a credential-free HTTPS URL")
        self._path = parsed.path.lstrip("/")
        self._locale = locale
        self._country = country.upper()
        self._allow_countries = allow_countries
        self._clock = clock
        self._last_schema_rejections = 0
        self.client = client or PublicJSONClient(
            f"{parsed.scheme}://{parsed.netloc}",
            user_agent="pc-game-deals-telegram-bot/0.1.0 (private personal use)",
            max_response_bytes=8 * 1024 * 1024,
            timeout=timeout,
            max_connections=max_connections,
        )

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "EpicPromotionsProvider":
        config = settings or get_settings()
        if not config.enable_epic:
            raise ValueError("Epic promotions are disabled by ENABLE_EPIC")
        return cls(
            endpoint_url=config.epic_promotions_url,
            locale=config.epic_locale,
            country=config.epic_country,
            allow_countries=config.epic_allow_countries,
            timeout=httpx.Timeout(
                connect=config.http_connect_timeout,
                read=config.http_read_timeout,
                write=config.http_read_timeout,
                pool=config.http_connect_timeout,
            ),
            max_connections=config.http_max_connections,
        )

    async def close(self) -> None:
        await self.client.close()

    async def health_check(self) -> ProviderHealth:
        try:
            await self.fetch_promotions()
            if self._last_schema_rejections:
                return ProviderHealth(
                    self.name,
                    ProviderHealthStatus.DEGRADED,
                    self._clock(),
                    "some promotion records were malformed",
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

    async def fetch_promotions(self) -> list[PromotionCandidate]:
        params = {
            "locale": self._locale,
            "country": self._country,
            "allowCountries": self._allow_countries,
        }
        payload = await self.client.get_json(self._path, params=params)
        try:
            response = EpicPromotionsResponseDTO.model_validate(payload)
        except ValidationError as error:
            raise ProviderSchemaError("Epic promotions envelope changed or was invalid") from error

        elements = response.data.catalog.search_store.elements
        self._last_schema_rejections = 0
        candidates: list[PromotionCandidate] = []
        rejected = 0
        for raw in elements:
            try:
                product = EpicProductDTO.model_validate(raw)
                candidates.extend(self._map_product(product))
            except (ValidationError, ValueError, TypeError, InvalidOperation) as error:
                rejected += 1
                logger.warning(
                    "Rejected malformed Epic promotion record",
                    extra={
                        "provider": self.name,
                        "record_type": "promotion",
                        "error_type": type(error).__name__,
                    },
                )
        self._last_schema_rejections = rejected
        if elements and rejected == len(elements):
            raise ProviderSchemaError("No valid Epic product records were present")
        return candidates

    def _map_product(self, product: EpicProductDTO) -> list[PromotionCandidate]:
        product_type = self._product_type(product)
        if product_type != "game":
            return []
        promotions = product.promotions
        if promotions is None:
            return []
        current = self._flatten_groups(promotions, "promotionalOffers")
        upcoming = self._flatten_groups(promotions, "upcomingPromotionalOffers")
        results: list[PromotionCandidate] = []
        for offer, from_upcoming in [
            *((item, False) for item in current),
            *((item, True) for item in upcoming),
        ]:
            candidate = self._map_offer(product, offer, from_upcoming)
            if candidate is not None:
                results.append(candidate)
        return results

    def _map_offer(
        self,
        product: EpicProductDTO,
        offer: dict[str, Any],
        from_upcoming: bool,
    ) -> PromotionCandidate | None:
        start = self._parse_date(offer.get("startDate"))
        end = self._parse_date(offer.get("endDate"))
        now = self._clock().astimezone(UTC)
        if end is not None and end <= now:
            return None
        is_upcoming = bool(from_upcoming or (start is not None and start > now))
        is_active = bool(start is not None and end is not None and start <= now < end)

        discount_setting = offer.get("discountSetting")
        discount_percent = self._percent(
            discount_setting.get("discountPercentage")
            if isinstance(discount_setting, dict)
            else None
        )
        original_price, current_price, currency = self._prices(product.price)
        if current_price == Decimal("0") and discount_percent is None:
            raise ValueError("Epic free offer was missing its discount percentage")
        if discount_percent == 100 and current_price is None:
            raise ValueError("Epic free offer was missing its current price")
        if discount_percent != 100 or current_price != Decimal("0"):
            return None
        if original_price is not None and original_price <= Decimal("0"):
            # A zero/unknown regular price may be a permanently free game, not a giveaway.
            return None

        metadata = " ".join(
            str(value)
            for value in (
                product.title,
                product.description or "",
                offer.get("offerType", ""),
                offer.get("promotionType", ""),
                offer.get("entitlementType", ""),
                offer.get("entitlement", ""),
            )
        ).casefold()
        entitlement_type = self._explicit_entitlement(offer)
        explicit_weekend = "free weekend" in metadata or entitlement_type == "temporary_access"
        temporary = "free trial" in metadata or "temporary access" in metadata
        permanent = entitlement_type == "permanent_ownership"
        classification = classify_promotion(
            product_type="game",
            provider_giveaway=True,
            permanent_entitlement=permanent,
            authoritative_entitlement=permanent,
            temporary_access=temporary,
            explicit_free_weekend=explicit_weekend,
            paid_price_evidence=original_price is not None and original_price > 0,
            has_bounded_window=start is not None and end is not None,
        )

        slug = product.url_slug or product.product_slug
        claim_url = (
            f"https://store.epicgames.com/{quote(self._locale, safe='')}/p/{quote(slug, safe='')}"
            if slug
            else f"https://store.epicgames.com/{quote(self._locale, safe='')}/free-games"
        )
        offer_id = offer.get("id") or offer.get("offerId")
        if isinstance(offer_id, int) and not isinstance(offer_id, bool):
            offer_id = str(offer_id)
        if not isinstance(offer_id, str) or not offer_id.strip():
            raise ValueError("Epic promotion was missing a stable offer ID")
        starts_key = start.isoformat() if start else "start-unknown"
        promotion_id = f"{product.id}:{offer_id}:{starts_key}"
        return PromotionCandidate(
            title=product.title.strip(),
            promotion_type=classification.promotion_type,
            verification_status=classification.verification_status,
            claim_url=claim_url,
            starts_at=start,
            ends_at=end,
            provider=self.name,
            provider_promotion_id=promotion_id,
            provider_game_id=product.id,
            provider_store_id="epic",
            store_name="Epic Games Store",
            description=product.description,
            product_type="game",
            entitlement_type=classification.entitlement_type,
            source_url=claim_url,
            original_price=original_price,
            currency=currency,
            region=self._country,
            is_region_verified=(
                self._country == "US" and self._locale.casefold() == "en-us" and currency == "USD"
            ),
            is_active=is_active,
            is_upcoming=is_upcoming,
        )

    @staticmethod
    def _product_type(product: EpicProductDTO) -> str:
        raw_type = product.product_type or product.offer_type or ""
        normalized = raw_type.strip().casefold().replace("-", "_").replace(" ", "_")
        if normalized in {"base_game", "game", "full_game"}:
            return "game"
        return "unknown"

    @staticmethod
    def _flatten_groups(promotions: dict[str, Any], key: str) -> list[dict[str, Any]]:
        groups = promotions.get(key, [])
        if groups is None:
            return []
        if not isinstance(groups, list):
            raise ValueError("Epic promotions field was not a list")
        offers: list[dict[str, Any]] = []
        for group in groups:
            if not isinstance(group, dict):
                raise ValueError("Epic promotion group was not an object")
            nested = group.get("promotionalOffers", [])
            if not isinstance(nested, list):
                raise ValueError("Epic promotionalOffers field was not a list")
            for offer in nested:
                if not isinstance(offer, dict):
                    raise ValueError("Epic offer was not an object")
                offers.append(offer)
        return offers

    @staticmethod
    def _percent(value: Any) -> int | None:
        if value is None:
            return None
        try:
            parsed = int(value)
        except (ValueError, TypeError, OverflowError):
            return None
        return parsed if 0 <= parsed <= 100 else None

    @staticmethod
    def _prices(
        raw_price: dict[str, Any] | None,
    ) -> tuple[Decimal | None, Decimal | None, str | None]:
        if not isinstance(raw_price, dict):
            return None, None, None
        total = raw_price.get("totalPrice")
        if not isinstance(total, dict):
            return None, None, None
        original = EpicPromotionsProvider._decimal_or_none(total.get("originalPrice"))
        current = EpicPromotionsProvider._decimal_or_none(total.get("discountPrice"))
        currency = total.get("currencyCode")
        return original, current, str(currency).upper() if currency else None

    @staticmethod
    def _decimal_or_none(value: Any) -> Decimal | None:
        if value is None:
            return None
        try:
            amount = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            return None
        return amount if amount.is_finite() and amount >= 0 else None

    @staticmethod
    def _explicit_entitlement(offer: dict[str, Any]) -> str | None:
        # Only explicit semantic fields count. A 100% price reduction alone is not proof.
        for key in ("entitlementType", "entitlement", "offerType", "promotionType"):
            value = offer.get(key)
            if not isinstance(value, str):
                continue
            normalized = value.casefold().replace("-", "_").replace(" ", "_")
            if any(word in normalized for word in ("permanent", "free_to_keep", "keep_forever")):
                return "permanent_ownership"
            if any(word in normalized for word in ("free_weekend", "temporary_access")):
                return "temporary_access"
        return None

    @staticmethod
    def _parse_date(value: Any) -> datetime | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Epic promotion timestamp was not a string")
        normalized = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError as error:
            raise ValueError("Epic promotion timestamp was invalid") from error
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
