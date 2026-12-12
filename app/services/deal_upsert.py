"""Canonical store-offer upserts and change-only price observations."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Deal, PriceObservation
from app.database.repositories.observations import PriceObservationRepository
from app.database.repositories.offers import DealRepository
from app.domain.provider_models import NormalizedDeal, NormalizedStore
from app.services.identity_resolution import (
    GameIdentityResolution,
    GameIdentityResolver,
    StoreIdentityResolution,
    StoreIdentityResolver,
)


class InvalidRegularDealError(ValueError):
    """The offer is not a valid regular discount; 100% offers are promotions."""


@dataclass(frozen=True, slots=True)
class DealUpsertResult:
    deal: Deal
    created: bool
    reactivated: bool
    price_changed: bool
    observation_created: bool
    identity_match_method: str | None = None


class DealUpserter:
    """Maintain one canonical current offer per game/store/region/currency."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        deal_repository: DealRepository | None = None,
        observation_repository: PriceObservationRepository | None = None,
        provider_priority: dict[str, int] | None = None,
    ) -> None:
        self.session = session
        self.deals = deal_repository or DealRepository(session)
        self.observations = observation_repository or PriceObservationRepository(session)
        self.provider_priority = provider_priority or {"itad": 100, "epic": 80, "cheapshark": 50}

    async def upsert(
        self,
        normalized: NormalizedDeal,
        *,
        game_id: UUID,
        store_id: UUID,
        observed_at: datetime | None = None,
    ) -> DealUpsertResult:
        self._validate_regular_deal(normalized)
        now = observed_at or datetime.now(UTC)
        if now.tzinfo is None:
            raise ValueError("observed_at must be timezone-aware")
        now = now.astimezone(UTC)
        region = normalized.region.upper()
        currency = normalized.currency.upper()

        existing = await self.deals.get_canonical_offer(game_id, store_id, region, currency)
        created = existing is None
        existing_expired = bool(
            existing is not None
            and existing.expires_at is not None
            and existing.expires_at.tzinfo is not None
            and existing.expires_at.astimezone(UTC) <= now
        )
        reactivated = bool(existing is not None and (not existing.is_active or existing_expired))
        if existing is None:
            deal = Deal(
                game_id=game_id,
                store_id=store_id,
                provider=normalized.provider,
                provider_deal_id=normalized.provider_deal_id,
                deal_url=normalized.deal_url,
                original_price=normalized.original_price,
                current_price=normalized.current_price,
                currency=currency,
                discount_percent=normalized.discount_percent,
                region=region,
                is_region_verified=normalized.is_region_verified,
                is_active=normalized.is_active,
                first_seen_at=now,
                campaign_started_at=now,
                last_seen_at=now,
                expires_at=normalized.expires_at,
                last_price_change_at=now,
            )
            await self.deals.add(deal)
            price_changed = True
        else:
            deal = existing
            was_active = deal.is_active
            should_replace_display = (
                reactivated
                or normalized.provider == deal.provider
                or self.provider_priority.get(normalized.provider, 0)
                >= self.provider_priority.get(deal.provider, 0)
            )
            price_changed = should_replace_display and self._price_state_changed(deal, normalized)
            deal.last_seen_at = now
            deal.is_active = normalized.is_active
            deal.expires_at = normalized.expires_at
            if reactivated:
                deal.campaign_started_at = now
            if price_changed:
                deal.last_price_change_at = now
            if should_replace_display:
                deal.provider = normalized.provider
                deal.provider_deal_id = normalized.provider_deal_id
                deal.deal_url = normalized.deal_url
                deal.original_price = normalized.original_price
                deal.current_price = normalized.current_price
                deal.discount_percent = normalized.discount_percent
                deal.is_region_verified = normalized.is_region_verified
            if not was_active and deal.is_active:
                reactivated = True
            await self.session.flush()

        observation_created = await self._record_observation(
            deal=deal,
            normalized=normalized,
            observed_at=now,
        )
        return DealUpsertResult(
            deal=deal,
            created=created,
            reactivated=reactivated,
            price_changed=price_changed,
            observation_created=observation_created,
        )

    async def _record_observation(
        self, *, deal: Deal, normalized: NormalizedDeal, observed_at: datetime
    ) -> bool:
        latest = await self.observations.latest_for_source(
            game_id=deal.game_id,
            store_id=deal.store_id,
            provider=normalized.provider,
            region=normalized.region.upper(),
            currency=normalized.currency.upper(),
        )
        if latest is not None and (
            latest.original_price == normalized.original_price
            and latest.current_price == normalized.current_price
            and latest.discount_percent == normalized.discount_percent
            and latest.deal_url == normalized.deal_url
            and latest.raw_reference == normalized.provider_deal_id
            and latest.is_region_verified == normalized.is_region_verified
        ):
            return False
        await self.observations.add(
            PriceObservation(
                game_id=deal.game_id,
                store_id=deal.store_id,
                provider=normalized.provider,
                deal_id=deal.id,
                deal_url=normalized.deal_url,
                region=normalized.region.upper(),
                currency=normalized.currency.upper(),
                original_price=normalized.original_price,
                current_price=normalized.current_price,
                discount_percent=normalized.discount_percent,
                observed_at=observed_at,
                source_timestamp=normalized.source_timestamp,
                is_region_verified=normalized.is_region_verified,
                raw_reference=normalized.provider_deal_id,
            )
        )
        return True

    @staticmethod
    def _price_state_changed(deal: Deal, normalized: NormalizedDeal) -> bool:
        return any(
            (
                deal.original_price != normalized.original_price,
                deal.current_price != normalized.current_price,
                deal.discount_percent != normalized.discount_percent,
                deal.currency != normalized.currency.upper(),
            )
        )

    @staticmethod
    def _validate_regular_deal(normalized: NormalizedDeal) -> None:
        if normalized.product_type.strip().casefold() != "game":
            raise InvalidRegularDealError("Only full-game offers can be stored as deals")
        if not normalized.is_active:
            raise InvalidRegularDealError("Inactive offers cannot be upserted as current deals")
        if not normalized.original_price.is_finite() or not normalized.current_price.is_finite():
            raise InvalidRegularDealError("Offer prices must be finite Decimal values")
        if normalized.original_price <= Decimal("0") or normalized.current_price < Decimal("0"):
            raise InvalidRegularDealError("Offer prices are outside the allowed range")
        if not 0 <= normalized.discount_percent < 100:
            raise InvalidRegularDealError(
                "Discount percent must be 0-99; 100% offers require promotion classification"
            )
        if normalized.current_price >= normalized.original_price:
            raise InvalidRegularDealError("A regular deal must be below its original price")
        if not normalized.provider.strip() or not normalized.provider_game_id.strip():
            raise InvalidRegularDealError("Provider and external game identity are required")
        if len(normalized.region.strip()) != 2 or len(normalized.currency.strip()) != 3:
            raise InvalidRegularDealError("Offer region and currency codes have invalid lengths")
        if normalized.expires_at is not None and normalized.expires_at.tzinfo is None:
            raise InvalidRegularDealError("Offer expiry must be timezone-aware")
        parsed_url = urlsplit(normalized.deal_url.strip())
        if (
            parsed_url.scheme != "https"
            or not parsed_url.hostname
            or parsed_url.username is not None
            or parsed_url.password is not None
        ):
            raise InvalidRegularDealError("Deal destination must be a credential-free HTTPS URL")


class DealIngestionService:
    """Resolve provider identities, then atomically upsert the canonical offer."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        game_resolver: GameIdentityResolver | None = None,
        store_resolver: StoreIdentityResolver | None = None,
        upserter: DealUpserter | None = None,
    ) -> None:
        from app.database.repositories.catalogue import GameRepository, StoreRepository

        self.session = session
        self.games = game_resolver or GameIdentityResolver(GameRepository(session))
        self.stores = store_resolver or StoreIdentityResolver(StoreRepository(session))
        self.upserter = upserter or DealUpserter(session)

    async def ingest(self, normalized: NormalizedDeal) -> DealUpsertResult:
        game_resolution: GameIdentityResolution = await self.games.resolve_deal(normalized)
        store_resolution: StoreIdentityResolution = await self.stores.resolve(
            NormalizedStore(
                provider=normalized.provider,
                provider_store_id=normalized.provider_store_id,
                name=normalized.store_name,
                country=normalized.region,
                is_active=True,
            )
        )
        result = await self.upserter.upsert(
            normalized,
            game_id=game_resolution.game.id,
            store_id=store_resolution.store.id,
        )
        return DealUpsertResult(
            deal=result.deal,
            created=result.created,
            reactivated=result.reactivated,
            price_changed=result.price_changed,
            observation_created=result.observation_created,
            identity_match_method=game_resolution.match_method,
        )
