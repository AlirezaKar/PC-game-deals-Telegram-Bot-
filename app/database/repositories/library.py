"""Wishlist operations backed by canonical games."""

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Game, WishlistItem


class WishlistRepository:
    """Add/remove unique user-game wishlist records."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_for_user(self, user_id: UUID) -> list[tuple[WishlistItem, Game]]:
        result = await self.session.execute(
            select(WishlistItem, Game)
            .join(Game, Game.id == WishlistItem.game_id)
            .where(WishlistItem.user_id == user_id)
            .order_by(Game.title)
        )
        return list(result.tuples())

    async def add(self, user_id: UUID, game_id: UUID) -> bool:
        existing = await self.session.scalar(
            select(WishlistItem).where(
                WishlistItem.user_id == user_id,
                WishlistItem.game_id == game_id,
            )
        )
        if existing is not None:
            return False
        self.session.add(WishlistItem(user_id=user_id, game_id=game_id))
        await self.session.flush()
        return True

    async def remove(self, user_id: UUID, game_id: UUID) -> bool:
        result = await self.session.execute(
            delete(WishlistItem).where(
                WishlistItem.user_id == user_id,
                WishlistItem.game_id == game_id,
            )
        )
        return bool(result.rowcount)
