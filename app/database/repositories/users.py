"""Repository methods for Telegram users and preferences."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import User, UserPreference, UserStorePreference


class UserRepository:
    """Look up users using Telegram's stable numeric user identifier."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_telegram_id(self, telegram_user_id: int) -> User | None:
        return await self.session.scalar(
            select(User).where(User.telegram_user_id == telegram_user_id)
        )

    async def register_or_update(
        self,
        *,
        telegram_user_id: int,
        telegram_chat_id: int,
        username: str | None,
        display_name: str | None,
        default_region: str = "US",
        default_currency: str = "USD",
        default_timezone: str = "UTC",
        minimum_discount_percent: int = 75,
    ) -> tuple[User, UserPreference]:
        now = datetime.now(UTC)
        user = await self.get_by_telegram_id(telegram_user_id)
        if user is None:
            user = User(
                telegram_user_id=telegram_user_id,
                telegram_chat_id=telegram_chat_id,
                username=username,
                display_name=display_name,
                is_active=True,
                last_interaction_at=now,
            )
            self.session.add(user)
            await self.session.flush()
        else:
            user.telegram_chat_id = telegram_chat_id
            user.username = username
            user.display_name = display_name
            user.is_active = True
            user.last_interaction_at = now
        preferences = await self.get_preferences(user.id)
        if preferences is None:
            preferences = UserPreference(
                user_id=user.id,
                region=default_region,
                currency=default_currency,
                minimum_discount_percent=minimum_discount_percent,
                notify_major_deals=True,
                notify_free_to_keep=True,
                notify_free_weekends=True,
                notify_historical_lows=True,
                notify_permanent_free=False,
                notify_mature_games=True,
                preferred_timezone=default_timezone,
                notifications_paused=False,
            )
            self.session.add(preferences)
        await self.session.flush()
        return user, preferences

    async def touch(self, user: User) -> None:
        user.last_interaction_at = datetime.now(UTC)
        await self.session.flush()

    async def list_active_with_preferences(self) -> list[tuple[User, UserPreference]]:
        result = await self.session.execute(
            select(User, UserPreference)
            .join(UserPreference, UserPreference.user_id == User.id)
            .where(User.is_active.is_(True), UserPreference.notifications_paused.is_(False))
        )
        return list(result.tuples())

    async def add(self, user: User) -> User:
        self.session.add(user)
        await self.session.flush()
        return user

    async def get_preferences(self, user_id: UUID) -> UserPreference | None:
        return await self.session.scalar(
            select(UserPreference).where(UserPreference.user_id == user_id)
        )

    async def add_preferences(self, preferences: UserPreference) -> UserPreference:
        self.session.add(preferences)
        await self.session.flush()
        return preferences


class UserStorePreferenceRepository:
    """Read per-user store overrides; missing rows mean enabled by default."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_for_user(self, user_id: UUID) -> list[UserStorePreference]:
        result = await self.session.scalars(
            select(UserStorePreference).where(UserStorePreference.user_id == user_id)
        )
        return list(result)

    async def toggle(self, user_id: UUID, store_id: UUID) -> bool:
        preference = await self.session.scalar(
            select(UserStorePreference).where(
                UserStorePreference.user_id == user_id,
                UserStorePreference.store_id == store_id,
            )
        )
        if preference is None:
            preference = UserStorePreference(user_id=user_id, store_id=store_id, enabled=False)
            self.session.add(preference)
        else:
            preference.enabled = not preference.enabled
        await self.session.flush()
        return preference.enabled
