"""Repository methods for canonical games and storefronts."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import ExternalGameID, ExternalStoreID, Game, Store


class GameRepository:
    """Queries and writes canonical game identities."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, game_id: UUID) -> Game | None:
        return await self.session.get(Game, game_id)

    async def list_for_identity_candidates(self, limit: int = 5000) -> list[Game]:
        result = await self.session.scalars(select(Game).order_by(Game.title).limit(limit))
        return list(result)

    async def find_by_normalized_title(self, normalized_title: str) -> list[Game]:
        result = await self.session.scalars(
            select(Game).where(Game.normalized_title == normalized_title).order_by(Game.title)
        )
        return list(result)

    async def search_titles(self, normalized_query: str, limit: int = 10) -> list[Game]:
        result = await self.session.scalars(
            select(Game)
            .where(Game.normalized_title.contains(normalized_query))
            .order_by(Game.title)
            .limit(limit)
        )
        return list(result)

    async def find_by_external_id(self, provider: str, external_id: str) -> Game | None:
        statement = (
            select(Game)
            .join(ExternalGameID, ExternalGameID.game_id == Game.id)
            .where(ExternalGameID.provider == provider, ExternalGameID.external_id == external_id)
        )
        return await self.session.scalar(statement)

    async def get_external_mapping(self, provider: str, external_id: str) -> ExternalGameID | None:
        return await self.session.scalar(
            select(ExternalGameID).where(
                ExternalGameID.provider == provider,
                ExternalGameID.external_id == external_id,
            )
        )

    async def add_external_mapping(self, mapping: ExternalGameID) -> ExternalGameID:
        self.session.add(mapping)
        await self.session.flush()
        return mapping

    async def add(self, game: Game) -> Game:
        self.session.add(game)
        await self.session.flush()
        return game


class StoreRepository:
    """Queries and writes canonical store records."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, store_id: UUID) -> Store | None:
        return await self.session.get(Store, store_id)

    async def get_by_key(self, canonical_key: str) -> Store | None:
        return await self.session.scalar(select(Store).where(Store.canonical_key == canonical_key))

    async def find_external_mapping(
        self, provider: str, external_store_id: str, country: str
    ) -> ExternalStoreID | None:
        return await self.session.scalar(
            select(ExternalStoreID).where(
                ExternalStoreID.provider == provider,
                ExternalStoreID.external_store_id == external_store_id,
                ExternalStoreID.country == country,
            )
        )

    async def find_by_name_exact(self, name: str) -> list[Store]:
        result = await self.session.scalars(
            select(Store).where(func.lower(Store.name) == name.strip().casefold())
        )
        return list(result)

    async def add_external_mapping(self, mapping: ExternalStoreID) -> ExternalStoreID:
        self.session.add(mapping)
        await self.session.flush()
        return mapping

    async def list_active(self) -> list[Store]:
        result = await self.session.scalars(
            select(Store).where(Store.is_active.is_(True)).order_by(Store.name)
        )
        return list(result)

    async def add(self, store: Store) -> Store:
        self.session.add(store)
        await self.session.flush()
        return store
