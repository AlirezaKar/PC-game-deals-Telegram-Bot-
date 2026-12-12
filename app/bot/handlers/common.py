"""Shared handler context helpers."""

from aiogram.types import CallbackQuery, Message
from aiogram.types import User as TelegramUser
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import get_settings
from app.database.models import User, UserPreference
from app.database.repositories.users import UserRepository


async def ensure_registered(
    session: AsyncSession,
    telegram_user: TelegramUser,
    chat_id: int,
) -> tuple[User, UserPreference]:
    config = get_settings()
    return await UserRepository(session).register_or_update(
        telegram_user_id=telegram_user.id,
        telegram_chat_id=chat_id,
        username=telegram_user.username,
        display_name=telegram_user.full_name,
        default_region=config.region,
        default_currency=config.currency,
        default_timezone=config.default_timezone,
        minimum_discount_percent=config.min_discount_percent,
    )


async def ensure_message_user(
    session: AsyncSession, message: Message
) -> tuple[User, UserPreference]:
    assert message.from_user is not None
    return await ensure_registered(session, message.from_user, message.chat.id)


async def ensure_callback_user(
    session: AsyncSession, callback: CallbackQuery
) -> tuple[User, UserPreference]:
    chat_id = callback.message.chat.id if callback.message else callback.from_user.id
    return await ensure_registered(session, callback.from_user, chat_id)
