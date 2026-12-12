"""Per-update database unit of work and private-chat enforcement."""

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, Update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


class PrivateChatMiddleware(BaseMiddleware):
    """Silently reject group/supergroup/channel updates in v1."""

    async def __call__(
        self,
        handler: Callable[[Update, dict[str, Any]], Awaitable[Any]],
        event: Update,
        data: dict[str, Any],
    ) -> Any:
        message: Message | None = event.message or event.edited_message
        if message is not None and message.chat.type != "private":
            return None
        callback: CallbackQuery | None = event.callback_query
        if callback and callback.message and callback.message.chat.type != "private":
            await callback.answer("This bot only works in private chats.", show_alert=True)
            return None
        return await handler(event, data)


class DatabaseSessionMiddleware(BaseMiddleware):
    """Give each Telegram update one async session/transaction."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def __call__(
        self,
        handler: Callable[[Update, dict[str, Any]], Awaitable[Any]],
        event: Update,
        data: dict[str, Any],
    ) -> Any:
        async with self.session_factory() as session:
            async with session.begin():
                data["session"] = session
                return await handler(event, data)
