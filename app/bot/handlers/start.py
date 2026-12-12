"""User registration and welcome message."""

from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.handlers.common import ensure_message_user
from app.bot.presentation import escape

router = Router(name="start")


@router.message(CommandStart())
async def start_command(message: Message, session: AsyncSession) -> None:
    user, preferences = await ensure_message_user(session, message)
    name = escape(user.display_name or "there")
    await message.answer(
        f"Hi {name}! I’ll look for PC game deals and promotions.\n\n"
        f"Region: <b>{escape(preferences.region)}</b> · "
        f"Currency: <b>{escape(preferences.currency)}</b>\n"
        f"Minimum discount: <b>{preferences.minimum_discount_percent}%</b>\n\n"
        "Use /deals, /freegames, /weekends, /settings, /stores, or /help to get started."
    )
