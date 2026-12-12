"""aiogram Bot/Dispatcher construction and polling lifecycle."""

import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import ErrorEvent
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.handlers import (
    deals,
    help,
    promotions,
    search,
    settings,
    start,
    stats,
    stores,
    wishlist,
)
from app.bot.middlewares import DatabaseSessionMiddleware, PrivateChatMiddleware
from app.config.settings import Settings, get_settings
from app.database.session import create_engine

logger = logging.getLogger(__name__)


def create_bot(settings: Settings | None = None) -> Bot:
    config = settings or get_settings()
    if config.telegram_bot_token is None:
        raise ValueError("TELEGRAM_BOT_TOKEN must be configured to run the bot")
    return Bot(
        token=config.telegram_bot_token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def create_dispatcher(
    session_factory: async_sessionmaker[AsyncSession],
) -> Dispatcher:
    dispatcher = Dispatcher()
    dispatcher.update.outer_middleware(PrivateChatMiddleware())
    dispatcher.update.outer_middleware(DatabaseSessionMiddleware(session_factory))
    for router in (
        start.router,
        help.router,
        deals.router,
        promotions.router,
        settings.router,
        stores.router,
        search.router,
        wishlist.router,
        stats.router,
    ):
        dispatcher.include_router(router)

    @dispatcher.errors()
    async def handle_update_error(event: ErrorEvent) -> bool:
        logger.error(
            "Telegram update handler failed",
            extra={
                "service": "bot",
                "status": "error",
                "error_type": type(event.exception).__name__,
            },
        )
        if event.update.message:
            await event.update.message.answer("Sorry, something went wrong. Please try again.")
        elif event.update.callback_query:
            await event.update.callback_query.answer("Something went wrong.", show_alert=True)
        return True

    return dispatcher


async def run_bot() -> None:
    """Start Telegram long polling and cleanly close bot/database resources."""

    config = get_settings()
    bot = create_bot(config)
    engine = create_engine(config)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    dispatcher = create_dispatcher(session_factory)
    try:
        await dispatcher.start_polling(bot, allowed_updates=dispatcher.resolve_used_update_types())
    finally:
        await bot.session.close()
        await engine.dispose()
