"""Operational stats that are directly supported by stored data."""

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.handlers.common import ensure_message_user
from app.database.repositories.statistics import StatisticsRepository

router = Router(name="stats")


@router.message(Command("stats"))
async def stats_command(message: Message, session: AsyncSession) -> None:
    await ensure_message_user(session, message)
    stats = await StatisticsRepository(session).get()
    await message.answer(
        "<b>Bot activity</b>\n"
        f"Deals discovered: {stats.deals_discovered}\n"
        f"Promotions discovered: {stats.promotions_discovered}\n"
        f"Notifications sent: {stats.notifications_sent}\n"
        f"Active stores: {stats.active_stores}\n"
        f"Active free-to-keep promotions: {stats.active_free_to_keep}\n\n"
        "Estimated savings are not shown because purchases are not tracked."
    )
