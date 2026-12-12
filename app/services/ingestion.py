"""Periodic provider polling and atomic persistence of normalized records."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config.settings import Settings
from app.database.models import (
    Game,
    ProviderState,
    ProviderSync,
    Store,
    UserStorePreference,
)
from app.database.repositories.catalogue import StoreRepository
from app.database.repositories.notifications import NotificationEventRepository
from app.database.repositories.observations import PriceObservationRepository
from app.database.repositories.offers import DealRepository, PromotionRepository
from app.database.repositories.users import UserRepository
from app.domain.enums import ProviderSyncStatus
from app.domain.provider_models import DealQuery
from app.providers.base import ProviderError, ProviderRateLimitError
from app.providers.itad.adapter import ITADProvider
from app.services.deal_upsert import DealIngestionService
from app.services.historical_low import HistoricalLowService
from app.services.identity_resolution import StoreIdentityResolver
from app.services.notification_events import (
    NotificationEventPlanner,
    NotificationRecipient,
)
from app.services.promotion_ingestion import InvalidPromotionError, PromotionIngestionService

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SyncResult:
    provider: str
    fetched: int
    created: int
    updated: int
    rejected: int
    status: ProviderSyncStatus


class ProviderSyncRunner:
    """Run one bounded sync per provider and persist sync/backoff state."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        providers: dict[str, Any],
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.providers = providers

    async def is_due(self, provider: str, interval_seconds: int, now: datetime) -> bool:
        async with self.session_factory() as session:
            state = await session.scalar(
                select(ProviderState).where(
                    ProviderState.provider == provider,
                    ProviderState.job_name == "poll",
                )
            )
            if state is None:
                return True
            if state.rate_limited_until and _as_utc(state.rate_limited_until) > _as_utc(now):
                return False
            return (
                state.last_attempt_at is None
                or (now - _as_utc(state.last_attempt_at)).total_seconds() >= interval_seconds
            )

    async def run_provider(self, provider: str) -> SyncResult:
        adapter = self.providers[provider]
        started_at = datetime.now(UTC)
        sync_id = await self._begin(provider, started_at)
        try:
            if provider == "itad":
                batches = await self._fetch_itad(adapter)
                result = await self._persist_itad(provider, batches)
            elif provider == "gamerpower":
                candidates = await adapter.fetch_giveaways(platforms=["pc"])
                result = await self._persist_promotions(provider, candidates, started_at)
            elif provider == "epic":
                candidates = await adapter.fetch_promotions()
                result = await self._persist_promotions(provider, candidates, started_at)
            else:
                raise ValueError(f"Unsupported provider worker: {provider}")
            await self._finish(sync_id, provider, result, started_at, error_code=None)
            logger.info(
                "Provider sync finished",
                extra={
                    "service": "ingestion",
                    "provider": provider,
                    "status": result.status.value,
                    "records_fetched": result.fetched,
                    "records_created": result.created,
                    "records_updated": result.updated,
                    "records_rejected": result.rejected,
                },
            )
            return result
        except asyncio.CancelledError:
            await self._finish(sync_id, provider, None, started_at, error_code="cancelled")
            raise
        except ProviderError as error:
            await self._finish(
                sync_id,
                provider,
                None,
                started_at,
                error_code=error.code,
                retry_after=(
                    error.retry_after_seconds if isinstance(error, ProviderRateLimitError) else None
                ),
            )
            logger.warning(
                "Provider sync failed",
                extra={
                    "service": "ingestion",
                    "provider": provider,
                    "status": "failed",
                    "error_code": error.code,
                },
            )
            return SyncResult(provider, 0, 0, 0, 0, ProviderSyncStatus.FAILED)
        except Exception as error:
            await self._finish(sync_id, provider, None, started_at, error_code="internal_error")
            logger.error(
                "Provider sync failed",
                extra={
                    "service": "ingestion",
                    "provider": provider,
                    "status": "failed",
                    "error_type": type(error).__name__,
                },
            )
            return SyncResult(provider, 0, 0, 0, 0, ProviderSyncStatus.FAILED)

    async def _fetch_itad(self, provider: ITADProvider):
        batches = []
        for region, currency in self.settings.supported_region_currencies:
            stores = await provider.fetch_stores(region)
            query = DealQuery(
                region=region,
                currency=currency,
                minimum_discount_percent=self.settings.itad_minimum_discount_percent,
                limit=200,
                include_mature=True,
            )
            deals = []
            offset = query.offset
            complete = False
            for _ in range(self.settings.itad_max_pages_per_poll):
                page = await provider.fetch_deal_page(
                    DealQuery(
                        region=query.region,
                        currency=query.currency,
                        minimum_discount_percent=query.minimum_discount_percent,
                        limit=query.limit,
                        offset=offset,
                        include_mature=query.include_mature,
                    )
                )
                deals.extend(page.deals)
                if not page.has_more or page.next_offset is None:
                    complete = True
                    break
                offset = page.next_offset
            batches.append((stores, deals, not complete))
        return batches

    async def _persist_itad(self, provider_name: str, batches) -> SyncResult:
        fetched = sum(len(stores) + len(deals) for stores, deals, _truncated in batches)
        truncated = any(truncated for _stores, _deals, truncated in batches)
        created = updated = rejected = 0
        async with self.session_factory() as session, session.begin():
            store_resolver = StoreIdentityResolver(StoreRepository(session))
            for stores, _deals, _truncated in batches:
                for source in stores:
                    try:
                        await store_resolver.resolve(source)
                    except ValueError:
                        rejected += 1
            recipients = await _load_recipients(session)
            planner = NotificationEventPlanner(NotificationEventRepository(session))
            ingestion = DealIngestionService(session)
            historical_lows = HistoricalLowService(PriceObservationRepository(session))
            deal_repository = DealRepository(session)
            for _stores, deals, _truncated in batches:
                for normalized in deals:
                    if not normalized.is_region_verified:
                        rejected += 1
                        continue
                    try:
                        outcome = await ingestion.ingest(normalized)
                    except (ValueError, ArithmeticError):
                        rejected += 1
                        continue
                    created += int(outcome.created)
                    updated += int(not outcome.created)
                    game = await session.get(Game, outcome.deal.game_id)
                    store = await session.get(Store, outcome.deal.store_id)
                    if game is None or store is None:
                        rejected += 1
                        continue
                    low = await historical_lows.for_store(
                        game_id=outcome.deal.game_id,
                        store_id=outcome.deal.store_id,
                        current_price=outcome.deal.current_price,
                        region=outcome.deal.region,
                        currency=outcome.deal.currency,
                        checked_at=outcome.deal.last_price_change_at,
                    )
                    await planner.queue_deal_for_recipients(
                        deal=outcome.deal,
                        game=game,
                        store=store,
                        recipients=recipients,
                        historical_low_label=low.label if low.is_historical_low else None,
                    )
            await deal_repository.deactivate_expired(now=datetime.now(UTC))
        status = (
            ProviderSyncStatus.PARTIAL if rejected or truncated else ProviderSyncStatus.SUCCEEDED
        )
        return SyncResult(provider_name, fetched, created, updated, rejected, status)

    async def _persist_promotions(self, provider_name: str, candidates, started_at) -> SyncResult:
        fetched = len(candidates)
        created = updated = rejected = 0
        async with self.session_factory() as session, session.begin():
            recipients = await _load_recipients(session)
            planner = NotificationEventPlanner(NotificationEventRepository(session))
            ingestion = PromotionIngestionService(session, self.settings)
            repository = PromotionRepository(session)
            for candidate in candidates:
                try:
                    outcome = await ingestion.ingest(candidate)
                except (InvalidPromotionError, ValueError, ArithmeticError):
                    rejected += 1
                    continue
                created += int(outcome.created)
                updated += int(not outcome.created)
                await planner.queue_promotion_for_recipients(
                    promotion=outcome.promotion,
                    recipients=recipients,
                    store=outcome.store,
                    game=outcome.game,
                )
            rejected += int(getattr(self.providers[provider_name], "_last_schema_rejections", 0))
            if rejected == 0:
                await repository.deactivate_missing(provider_name, seen_since=started_at)
            await repository.deactivate_expired(now=datetime.now(UTC))
        status = ProviderSyncStatus.PARTIAL if rejected else ProviderSyncStatus.SUCCEEDED
        return SyncResult(provider_name, fetched, created, updated, rejected, status)

    async def _begin(self, provider: str, now: datetime) -> UUID:
        async with self.session_factory() as session, session.begin():
            state = await session.scalar(
                select(ProviderState).where(
                    ProviderState.provider == provider,
                    ProviderState.job_name == "poll",
                )
            )
            if state is None:
                state = ProviderState(provider=provider, job_name="poll")
                session.add(state)
                await session.flush()
            state.last_attempt_at = now
            state.updated_at = now
            state.rate_limited_until = None
            sync = ProviderSync(provider=provider, job_name="poll", started_at=now)
            session.add(sync)
            await session.flush()
            return sync.id

    async def _finish(
        self,
        sync_id: UUID,
        provider: str,
        result: SyncResult | None,
        started_at: datetime,
        *,
        error_code: str | None,
        retry_after: float | None = None,
    ) -> None:
        now = datetime.now(UTC)
        async with self.session_factory() as session, session.begin():
            sync = await session.get(ProviderSync, sync_id)
            state = await session.scalar(
                select(ProviderState).where(
                    ProviderState.provider == provider,
                    ProviderState.job_name == "poll",
                )
            )
            if sync is None or state is None:
                return
            sync.finished_at = now
            if result is None:
                sync.status = ProviderSyncStatus.FAILED
                sync.error_code = error_code or "provider_error"
                state.last_error_at = now
                state.consecutive_failures += 1
                backoff = max(60.0, min(retry_after or 0.0, 86400.0))
                if retry_after is None:
                    backoff = min(
                        3600.0,
                        60.0 * (2 ** min(state.consecutive_failures - 1, 6)),
                    )
                state.rate_limited_until = now + timedelta(seconds=backoff)
            else:
                sync.status = result.status
                sync.records_fetched = result.fetched
                sync.records_created = result.created
                sync.records_updated = result.updated
                sync.records_rejected = result.rejected
                if result.status == ProviderSyncStatus.FAILED:
                    sync.error_code = error_code or "provider_error"
                else:
                    state.last_success_at = now
                    state.consecutive_failures = 0
                    state.last_error_at = None
                    state.rate_limited_until = None
            sync.next_run_at = now + timedelta(seconds=self._interval(provider))
            state.updated_at = now

    def _interval(self, provider: str) -> int:
        return {
            "itad": self.settings.itad_poll_interval_seconds,
            "gamerpower": self.settings.gamerpower_poll_interval_seconds,
            "epic": self.settings.epic_poll_interval_seconds,
        }[provider]


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


async def _load_recipients(session: AsyncSession) -> list[NotificationRecipient]:
    pairs = await UserRepository(session).list_active_with_preferences()
    user_ids = [user.id for user, _ in pairs]
    disabled: dict[UUID, set[UUID]] = {}
    if user_ids:
        rows = await session.scalars(
            select(UserStorePreference).where(
                UserStorePreference.user_id.in_(user_ids),
                UserStorePreference.enabled.is_(False),
            )
        )
        for row in rows:
            disabled.setdefault(row.user_id, set()).add(row.store_id)
    return [
        NotificationRecipient(
            user=user,
            preferences=preferences,
            disabled_store_ids=frozenset(disabled.get(user.id, set())),
        )
        for user, preferences in pairs
    ]
