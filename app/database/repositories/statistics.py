"""Small database-backed counters; no estimated purchase savings."""

from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Deal, NotificationEvent, Promotion, Store
from app.domain.enums import NotificationStatus, PromotionType, VerificationStatus


@dataclass(frozen=True, slots=True)
class BotStatistics:
    deals_discovered: int
    promotions_discovered: int
    notifications_sent: int
    active_stores: int
    active_free_to_keep: int


class StatisticsRepository:
    """Report counts directly supported by persisted rows."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self) -> BotStatistics:
        deals = await self._count(select(func.count()).select_from(Deal))
        promotions = await self._count(select(func.count()).select_from(Promotion))
        sent = await self._count(
            select(func.count())
            .select_from(NotificationEvent)
            .where(NotificationEvent.status == NotificationStatus.SENT)
        )
        stores = await self._count(
            select(func.count()).select_from(Store).where(Store.is_active.is_(True))
        )
        free_to_keep = await self._count(
            select(func.count())
            .select_from(Promotion)
            .where(
                Promotion.is_active.is_(True),
                Promotion.promotion_type == PromotionType.FREE_TO_KEEP,
                Promotion.verification_status.in_(
                    (VerificationStatus.VERIFIED, VerificationStatus.PROVIDER_ASSERTED)
                ),
                or_(Promotion.starts_at.is_(None), Promotion.starts_at <= func.now()),
                or_(Promotion.ends_at.is_(None), Promotion.ends_at > func.now()),
            )
        )
        return BotStatistics(deals, promotions, sent, stores, free_to_keep)

    async def _count(self, statement) -> int:
        return int(await self.session.scalar(statement) or 0)
