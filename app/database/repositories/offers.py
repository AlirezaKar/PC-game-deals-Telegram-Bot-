"""Repository methods for active deals and promotion records."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Deal, Game, Promotion, Store
from app.domain.enums import PromotionType, VerificationStatus


class DealRepository:
    """Read and persist normalized store offers."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, deal_id: UUID) -> Deal | None:
        return await self.session.get(Deal, deal_id)

    async def get_canonical_offer(
        self, game_id: UUID, store_id: UUID, region: str, currency: str
    ) -> Deal | None:
        statement = (
            select(Deal)
            .where(
                Deal.game_id == game_id,
                Deal.store_id == store_id,
                Deal.region == region,
                Deal.currency == currency,
            )
            .with_for_update()
        )
        return await self.session.scalar(statement)

    async def list_qualifying(
        self,
        *,
        region: str,
        currency: str,
        minimum_discount_percent: int,
        limit: int = 50,
    ) -> list[Deal]:
        statement = (
            select(Deal)
            .where(
                Deal.is_active.is_(True),
                Deal.is_region_verified.is_(True),
                Deal.region == region,
                Deal.currency == currency,
                Deal.discount_percent >= minimum_discount_percent,
                Deal.current_price < Deal.original_price,
                or_(Deal.expires_at.is_(None), Deal.expires_at > func.now()),
            )
            .order_by(Deal.discount_percent.desc(), Deal.last_seen_at.desc())
            .limit(limit)
        )
        result = await self.session.scalars(statement)
        return list(result)

    async def list_browse(
        self,
        *,
        region: str,
        currency: str,
        minimum_discount_percent: int,
        include_mature: bool,
        limit: int = 50,
        offset: int = 0,
    ) -> list[tuple[Deal, Game, Store]]:
        conditions = [
            Deal.is_active.is_(True),
            Deal.is_region_verified.is_(True),
            Deal.region == region.upper(),
            Deal.currency == currency.upper(),
            Deal.discount_percent >= minimum_discount_percent,
            Deal.discount_percent < 100,
            Deal.current_price < Deal.original_price,
            or_(Deal.expires_at.is_(None), Deal.expires_at > func.now()),
        ]
        if not include_mature:
            conditions.append(or_(Game.is_adult.is_(False), Game.is_adult.is_(None)))
        result = await self.session.execute(
            select(Deal, Game, Store)
            .join(Game, Game.id == Deal.game_id)
            .join(Store, Store.id == Deal.store_id)
            .where(and_(*conditions))
            .order_by(Deal.discount_percent.desc(), Deal.last_seen_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.tuples())

    async def add(self, deal: Deal) -> Deal:
        self.session.add(deal)
        await self.session.flush()
        return deal

    async def deactivate_expired(self, *, now: datetime) -> int:
        result = await self.session.execute(
            update(Deal)
            .where(
                Deal.is_active.is_(True),
                Deal.expires_at.is_not(None),
                Deal.expires_at <= now,
            )
            .values(is_active=False)
        )
        return int(result.rowcount or 0)


class PromotionRepository:
    """Read and persist distinct promotional events."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, promotion_id: UUID) -> Promotion | None:
        return await self.session.get(Promotion, promotion_id)

    async def get_by_provider_id(self, provider: str, external_id: str) -> Promotion | None:
        statement = select(Promotion).where(
            Promotion.provider == provider,
            Promotion.provider_promotion_id == external_id,
        )
        return await self.session.scalar(statement)

    async def deactivate_missing(self, provider: str, *, seen_since: datetime) -> int:
        result = await self.session.execute(
            update(Promotion)
            .where(
                Promotion.provider == provider,
                Promotion.is_active.is_(True),
                Promotion.last_seen_at < seen_since,
            )
            .values(is_active=False)
        )
        return int(result.rowcount or 0)

    async def deactivate_expired(self, *, now: datetime) -> int:
        result = await self.session.execute(
            update(Promotion)
            .where(
                Promotion.is_active.is_(True),
                Promotion.ends_at.is_not(None),
                Promotion.ends_at <= now,
            )
            .values(is_active=False)
        )
        return int(result.rowcount or 0)

    async def list_active(
        self,
        promotion_type: PromotionType,
        allowed_verification: tuple[VerificationStatus, ...] = (
            VerificationStatus.VERIFIED,
            VerificationStatus.PROVIDER_ASSERTED,
        ),
        limit: int = 50,
    ) -> list[Promotion]:
        statement = (
            select(Promotion)
            .where(
                Promotion.is_active.is_(True),
                Promotion.promotion_type == promotion_type,
                Promotion.verification_status.in_(allowed_verification),
                or_(Promotion.starts_at.is_(None), Promotion.starts_at <= func.now()),
                or_(Promotion.ends_at.is_(None), Promotion.ends_at > func.now()),
            )
            .order_by(Promotion.ends_at.asc().nulls_last(), Promotion.first_seen_at.desc())
            .limit(limit)
        )
        result = await self.session.scalars(statement)
        return list(result)

    async def add(self, promotion: Promotion) -> Promotion:
        self.session.add(promotion)
        await self.session.flush()
        return promotion
