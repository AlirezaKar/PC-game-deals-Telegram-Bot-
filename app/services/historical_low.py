"""Historical-low signals with explicit source, store, and coverage scope."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from app.database.models import PriceObservation
from app.database.repositories.observations import PriceObservationRepository


@dataclass(frozen=True, slots=True)
class HistoricalLowResult:
    is_historical_low: bool
    label: str | None
    source: str
    region: str
    currency: str
    scope: str
    observed_history_count: int
    history_start: datetime | None
    checked_at: datetime


def assess_store_historical_low(
    *,
    current_price: Decimal,
    observations: Sequence[PriceObservation],
    game_id: UUID,
    store_id: UUID,
    region: str,
    currency: str,
    history_complete: bool = False,
    checked_at: datetime | None = None,
) -> HistoricalLowResult:
    """Compare only same-store/region/currency observations; never overclaim."""

    if not current_price.is_finite() or current_price < 0:
        raise ValueError("current price must be a finite nonnegative Decimal")
    now = checked_at or datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("checked_at must be timezone-aware")
    checked_at_utc = now.astimezone(UTC)
    comparable = [
        item
        for item in observations
        if item.game_id == game_id
        and item.store_id == store_id
        and _timestamp_utc(item.observed_at) < checked_at_utc
        and item.region.upper() == region.upper()
        and item.currency.upper() == currency.upper()
        and item.current_price.is_finite()
        and item.current_price >= 0
    ]
    prior_low = min((item.current_price for item in comparable), default=None)
    is_low = prior_low is not None and current_price <= prior_low
    label = None
    if is_low:
        label = (
            "Historical low at this store"
            if history_complete
            else "Lowest price observed in available history"
        )
    starts = [item.observed_at for item in comparable]
    history_start = min(starts) if starts else None
    if history_start is not None and history_start.tzinfo is None:
        history_start = history_start.replace(tzinfo=UTC)
    return HistoricalLowResult(
        is_historical_low=is_low,
        label=label,
        source="local_price_observations",
        region=region.upper(),
        currency=currency.upper(),
        scope="same_store",
        observed_history_count=len(comparable),
        history_start=history_start,
        checked_at=now.astimezone(UTC),
    )


def _timestamp_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class HistoricalLowService:
    """Database-backed helper for same-store tracked history only."""

    def __init__(self, repository: PriceObservationRepository) -> None:
        self.repository = repository

    async def for_store(
        self,
        *,
        game_id: UUID,
        store_id: UUID,
        current_price: Decimal,
        region: str,
        currency: str,
        history_complete: bool = False,
        checked_at: datetime | None = None,
    ) -> HistoricalLowResult:
        observations = await self.repository.list_history(
            game_id=game_id,
            store_id=store_id,
            region=region,
            currency=currency,
        )
        return assess_store_historical_low(
            current_price=current_price,
            observations=observations,
            game_id=game_id,
            store_id=store_id,
            region=region,
            currency=currency,
            history_complete=history_complete,
            checked_at=checked_at,
        )
