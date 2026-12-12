"""IsThereAnyDeal adapter: validated DTOs to provider-neutral records.

Use the documented API for private personal use only, respect its current limits
and terms, retain the provider's destination URL, and attribute IsThereAnyDeal in
user-facing deal messages. Do not imply provider affiliation.
"""

import logging
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from app.config.settings import Settings, get_settings
from app.domain.provider_models import (
    DealPage,
    DealQuery,
    ExternalGameMatch,
    NormalizedDeal,
    NormalizedPrice,
    NormalizedStore,
    PriceObservation,
)
from app.providers.base import (
    ProviderCapabilities,
    ProviderCapabilityError,
    ProviderError,
    ProviderHealth,
    ProviderHealthStatus,
    ProviderHTTPError,
    ProviderRateLimitError,
    ProviderSchemaError,
)
from app.providers.itad.client import ITADClient
from app.providers.itad.schemas import (
    DealDTO,
    DealListItemDTO,
    DealListResponseDTO,
    HistoryResponseDTO,
    PriceListResponseDTO,
    ShopListResponseDTO,
)

logger = logging.getLogger(__name__)


class ITADProvider:
    """Multi-store deal and price adapter for IsThereAnyDeal."""

    name = "itad"
    capabilities = ProviderCapabilities(
        regular_deals=True,
        regional_prices=True,
        price_history=True,
        store_catalogue=True,
        interactive_search=False,
        background_polling_permitted=True,
    )

    def __init__(self, client: ITADClient, *, expected_currency: str = "USD") -> None:
        self.client = client
        self.expected_currency = expected_currency.upper()

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "ITADProvider":
        """Construct an ITAD client from validated app settings."""

        config = settings or get_settings()
        if not config.enable_itad:
            raise ValueError("IsThereAnyDeal is disabled by ENABLE_ITAD")
        if config.itad_api_key is None:
            raise ValueError("ITAD_API_KEY must be configured to enable IsThereAnyDeal")
        client = ITADClient(
            config.itad_api_key.get_secret_value(),
            base_url=config.itad_api_base_url,
            timeout=httpx.Timeout(
                connect=config.http_connect_timeout,
                read=config.http_read_timeout,
                write=config.http_read_timeout,
                pool=config.http_connect_timeout,
            ),
            max_connections=config.http_max_connections,
            max_keepalive_connections=config.http_max_keepalive_connections,
        )
        return cls(client, expected_currency=config.currency)

    async def close(self) -> None:
        await self.client.close()

    async def health_check(self) -> ProviderHealth:
        try:
            await self.fetch_stores("US")
        except ProviderRateLimitError:
            return ProviderHealth(self.name, ProviderHealthStatus.RATE_LIMITED, datetime.now(UTC))
        except ProviderHTTPError as error:
            status = (
                ProviderHealthStatus.AUTH_ERROR
                if error.status_code in (401, 403)
                else ProviderHealthStatus.DEGRADED
            )
            return ProviderHealth(self.name, status, datetime.now(UTC), error.code)
        except ProviderSchemaError as error:
            return ProviderHealth(
                self.name, ProviderHealthStatus.SCHEMA_ERROR, datetime.now(UTC), error.code
            )
        except ProviderError as error:
            return ProviderHealth(
                self.name, ProviderHealthStatus.DEGRADED, datetime.now(UTC), error.code
            )
        return ProviderHealth.healthy(self.name)

    async def fetch_deals(self, query: DealQuery) -> list[NormalizedDeal]:
        """Fetch one documented deals-list page; use fetch_all_deals to paginate."""

        page = await self.fetch_deal_page(query)
        return list(page.deals)

    async def fetch_all_deals(
        self,
        query: DealQuery,
        *,
        max_pages: int = 10,
    ) -> list[NormalizedDeal]:
        """Fetch consecutive result pages with a hard safety cap."""

        if max_pages < 1:
            raise ValueError("max_pages must be positive")
        all_deals: list[NormalizedDeal] = []
        offset = query.offset
        for _ in range(max_pages):
            page_query = DealQuery(
                region=query.region,
                currency=query.currency,
                minimum_discount_percent=query.minimum_discount_percent,
                limit=query.limit,
                offset=offset,
                include_mature=query.include_mature,
            )
            page = await self.fetch_deal_page(page_query)
            all_deals.extend(page.deals)
            if not page.has_more or page.next_offset is None:
                break
            offset = page.next_offset
        return all_deals

    async def fetch_deal_page(self, query: DealQuery) -> DealPage:
        """Fetch a page while retaining provider pagination state."""

        body = {
            "country": query.region,
            "offset": query.offset,
            "limit": query.limit,
            "sort": "-cut",
            "nondeals": False,
            "mature": query.include_mature,
            "filter": {"cut": {"min": query.minimum_discount_percent, "max": None}},
        }
        payload = await self.client.post_json("deals/v2", json=body)
        response = self._validate_page(payload)
        deals = tuple(
            item
            for entry in response.items
            if (item := self._map_deal_list_entry(entry, query)) is not None
        )
        next_offset = query.offset + query.limit if response.has_more else None
        return DealPage(deals, response.has_more, next_offset)

    async def fetch_stores(self, country: str) -> list[NormalizedStore]:
        payload = await self.client.get_json(
            "service/shops/v1", params={"country": country.upper()}
        )
        raw_items = self._extract_list(payload, keys=("list", "shops"))
        if raw_items is None:
            raise ProviderSchemaError("IsThereAnyDeal shop response did not contain a shop list")
        stores: list[NormalizedStore] = []
        rejected = 0
        for raw in raw_items:
            try:
                shop = self._validate(ShopListResponseDTO, {"list": [raw]}).shops[0]
            except (ValidationError, ProviderSchemaError):
                rejected += 1
                continue
            stores.append(
                NormalizedStore(
                    provider=self.name,
                    provider_store_id=str(shop.id),
                    name=shop.display_name,
                    country=country.upper(),
                    is_active=shop.active,
                )
            )
        self._report_rejections("shop", len(raw_items), rejected)
        if raw_items and not stores:
            raise ProviderSchemaError("No valid stores were present in the provider response")
        return stores

    async def fetch_prices(
        self,
        game_ids: list[str],
        country: str,
        shop_ids: list[int] | None = None,
        currency: str | None = None,
    ) -> list[NormalizedPrice]:
        """Fetch current offers for batches of at most 200 ITAD game UUIDs."""

        if not game_ids:
            return []
        expected_currency = (currency or self.expected_currency).upper()
        allowed_shop_ids = {str(shop_id) for shop_id in shop_ids} if shop_ids is not None else None
        prices: list[NormalizedPrice] = []
        for start in range(0, len(game_ids), 200):
            batch = game_ids[start : start + 200]
            payload = await self.client.post_json(
                "games/prices/v3",
                params={"country": country.upper()},
                json=batch,
            )
            raw_items = self._extract_list(payload, keys=("list", "items"))
            if raw_items is None:
                raise ProviderSchemaError("IsThereAnyDeal prices response was not a list")
            rejected = 0
            for raw in raw_items:
                try:
                    game = self._validate(PriceListResponseDTO, [raw]).items[0]
                except (ValidationError, ProviderSchemaError):
                    rejected += 1
                    continue
                for offer in game.deals:
                    if allowed_shop_ids is not None and str(offer.shop.id) not in allowed_shop_ids:
                        continue
                    prices.append(self._map_price(game.id, offer, country, expected_currency))
            self._report_rejections("price", len(raw_items), rejected)
            if raw_items and rejected == len(raw_items):
                raise ProviderSchemaError(
                    "No valid price records were present in the provider response"
                )
        return prices

    async def fetch_price_history(
        self,
        game_id: str,
        country: str,
        since: datetime | None = None,
    ) -> list[PriceObservation]:
        params: dict[str, str] = {"id": game_id, "country": country.upper()}
        if since is not None:
            params["since"] = self._iso_timestamp(since)
        payload = await self.client.get_json("games/history/v2", params=params)
        try:
            history = self._validate(HistoryResponseDTO, payload)
        except (ValidationError, ProviderSchemaError) as error:
            raise ProviderSchemaError("IsThereAnyDeal history response was invalid") from error
        observations: list[PriceObservation] = []
        for entry in history.history:
            try:
                timestamp = self._parse_timestamp(entry.timestamp)
                amount = (
                    entry.price.amount
                    if hasattr(entry.price, "amount")
                    else Decimal(str(entry.price))
                )
                if not amount.is_finite() or amount < 0:
                    raise ValueError("invalid price")
            except (ValueError, TypeError, InvalidOperation) as error:
                raise ProviderSchemaError(
                    "IsThereAnyDeal history contained an invalid observation"
                ) from error
            observations.append(
                PriceObservation(
                    provider_game_id=game_id,
                    provider_store_id=str(entry.shop.id) if entry.shop else None,
                    observed_at=timestamp,
                    price=amount,
                    currency=(
                        entry.currency
                        or (entry.price.currency if hasattr(entry.price, "currency") else None)
                        or self.expected_currency
                    ).upper(),
                    region=country.upper(),
                )
            )
        return observations

    async def lookup_game(self, title: str) -> list[ExternalGameMatch]:
        """Fail closed until the current docs confirm an interactive search endpoint."""

        del title
        raise ProviderCapabilityError(
            "IsThereAnyDeal interactive game search endpoint is unverified"
        )

    def _map_deal_list_entry(
        self, entry: DealListItemDTO, query: DealQuery
    ) -> NormalizedDeal | None:
        product_type = entry.type.strip().lower() if entry.type else "unknown"
        if product_type != "game":
            return None
        try:
            if not entry.title.strip() or not entry.deal.shop.display_name:
                raise ValueError("missing normalized title or store name")
            return NormalizedDeal(
                provider=self.name,
                provider_game_id=entry.id,
                game_title=entry.title.strip(),
                product_type=product_type,
                provider_store_id=str(entry.deal.shop.id),
                store_name=entry.deal.shop.display_name,
                provider_deal_id=entry.deal.id,
                deal_url=self._safe_https_url(entry.deal.url),
                original_price=entry.deal.regular.amount,
                current_price=entry.deal.price.amount,
                currency=entry.deal.price.currency,
                discount_percent=entry.deal.cut,
                region=query.region,
                is_region_verified=(
                    bool(query.region)
                    and entry.deal.price.currency == query.currency
                    and entry.deal.regular.currency == query.currency
                ),
                source_timestamp=self._optional_timestamp(entry.deal.timestamp),
                expires_at=self._optional_timestamp(entry.deal.expiry),
            )
        except (ValueError, TypeError) as error:
            raise ProviderSchemaError(
                "IsThereAnyDeal deal contained invalid normalized data"
            ) from error

    def _map_price(
        self, game_id: str, deal: DealDTO, country: str, expected_currency: str
    ) -> NormalizedPrice:
        try:
            return NormalizedPrice(
                provider=self.name,
                provider_game_id=game_id,
                provider_store_id=str(deal.shop.id),
                store_name=deal.shop.display_name,
                deal_url=self._safe_https_url(deal.url),
                original_price=deal.regular.amount,
                current_price=deal.price.amount,
                currency=deal.price.currency,
                discount_percent=deal.cut,
                region=country.upper(),
                is_region_verified=(
                    bool(country)
                    and deal.price.currency == expected_currency
                    and deal.regular.currency == expected_currency
                ),
                source_timestamp=self._optional_timestamp(deal.timestamp),
                expires_at=self._optional_timestamp(deal.expiry),
            )
        except (ValueError, TypeError) as error:
            raise ProviderSchemaError(
                "IsThereAnyDeal price contained invalid normalized data"
            ) from error

    @staticmethod
    def _validate_page(payload: Any) -> DealListResponseDTO:
        try:
            return ITADProvider._validate(DealListResponseDTO, payload)
        except (ValidationError, ProviderSchemaError) as error:
            raise ProviderSchemaError("IsThereAnyDeal deal response was invalid") from error

    @staticmethod
    def _validate(model: type[Any], payload: Any) -> Any:
        try:
            return model.model_validate(payload)
        except ValidationError as error:
            raise ProviderSchemaError() from error

    @staticmethod
    def _extract_list(payload: Any, *, keys: tuple[str, ...]) -> list[Any] | None:
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            for key in keys:
                if isinstance(payload.get(key), list):
                    return payload[key]
        return None

    @staticmethod
    def _safe_https_url(url: str) -> str:
        parsed = urlsplit(url.strip())
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("provider URL must be a credential-free HTTPS URL")
        return url.strip()

    @classmethod
    def _optional_timestamp(cls, value: Any) -> datetime | None:
        if value is None:
            return None
        return cls._parse_timestamp(value)

    @staticmethod
    def _parse_timestamp(value: Any) -> datetime:
        if isinstance(value, datetime):
            result = value
        elif isinstance(value, int | float):
            try:
                result = datetime.fromtimestamp(value, tz=UTC)
            except (OverflowError, OSError, ValueError) as error:
                raise ValueError("invalid Unix timestamp") from error
        elif isinstance(value, str):
            normalized = value.strip().replace("Z", "+00:00")
            try:
                result = datetime.fromisoformat(normalized)
            except ValueError as error:
                raise ValueError("invalid provider timestamp") from error
        else:
            raise ValueError("unsupported provider timestamp")
        if result.tzinfo is None:
            result = result.replace(tzinfo=UTC)
        return result.astimezone(UTC)

    @staticmethod
    def _iso_timestamp(value: datetime) -> str:
        if value.tzinfo is None:
            raise ValueError("since timestamp must be timezone-aware")
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _report_rejections(kind: str, total: int, rejected: int) -> None:
        if rejected:
            logger.warning(
                "Rejected malformed IsThereAnyDeal records",
                extra={
                    "provider": "itad",
                    "record_type": kind,
                    "records_fetched": total,
                    "records_rejected": rejected,
                },
            )
