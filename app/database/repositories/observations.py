"""Price observation persistence queries."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import PriceObservation


class PriceObservationRepository:
    """Persist price changes while avoiding identical repeated poll rows."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def latest_for_source(
        self,
        *,
        game_id: UUID,
        store_id: UUID,
        provider: str,
        region: str,
        currency: str,
    ) -> PriceObservation | None:
        statement = (
            select(PriceObservation)
            .where(
                PriceObservation.game_id == game_id,
                PriceObservation.store_id == store_id,
                PriceObservation.provider == provider,
                PriceObservation.region == region,
                PriceObservation.currency == currency,
            )
            .order_by(PriceObservation.observed_at.desc())
            .limit(1)
        )
        return await self.session.scalar(statement)

    async def add(self, observation: PriceObservation) -> PriceObservation:
        self.session.add(observation)
        await self.session.flush()
        return observation

    async def list_history(
        self,
        *,
        game_id: UUID,
        store_id: UUID,
        region: str,
        currency: str,
    ) -> list[PriceObservation]:
        statement = (
            select(PriceObservation)
            .where(
                PriceObservation.game_id == game_id,
                PriceObservation.store_id == store_id,
                PriceObservation.region == region,
                PriceObservation.currency == currency,
            )
            .order_by(PriceObservation.observed_at.asc())
        )
        result = await self.session.scalars(statement)
        return list(result)
