"""Inline preference controls and notification pause/resume commands."""

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.handlers.common import ensure_callback_user, ensure_message_user
from app.bot.keyboards import settings_keyboard

router = Router(name="settings")


def _render_settings(preferences) -> str:
    return (
        "<b>Your settings</b>\n"
        f"Region/currency: {preferences.region}/{preferences.currency}\n"
        f"Minimum discount: {preferences.minimum_discount_percent}%\n"
        f"Free-to-keep alerts: {'on' if preferences.notify_free_to_keep else 'off'}\n"
        f"Free Weekend alerts: {'on' if preferences.notify_free_weekends else 'off'}\n"
        f"Historical-low alerts: {'on' if preferences.notify_historical_lows else 'off'}\n"
        f"Mature games: {'included' if preferences.notify_mature_games else 'excluded'}\n"
        f"Notifications: {'paused' if preferences.notifications_paused else 'active'}\n"
        "Timezone: "
        f"{preferences.preferred_timezone}"
    )


@router.message(Command("settings"))
async def settings_command(message: Message, session: AsyncSession) -> None:
    _user, preferences = await ensure_message_user(session, message)
    text = _render_settings(preferences)
    await message.answer(text, reply_markup=settings_keyboard())


@router.callback_query(F.data.startswith("pref:"))
async def preference_callback(callback: CallbackQuery, session: AsyncSession) -> None:
    if callback.message is None:
        await callback.answer()
        return
    _user, preferences = await ensure_callback_user(session, callback)
    try:
        _, key, value = (callback.data or "").split(":", 2)
    except ValueError:
        await callback.answer("Invalid setting", show_alert=True)
        return
    if key == "discount":
        try:
            threshold = int(value)
        except ValueError:
            await callback.answer("Invalid threshold", show_alert=True)
            return
        if threshold not in {50, 75, 90, 100}:
            await callback.answer("Choose 50, 75, 90, or 100 percent.", show_alert=True)
            return
        preferences.minimum_discount_percent = threshold
    else:
        fields = {
            "free_to_keep": "notify_free_to_keep",
            "weekends": "notify_free_weekends",
            "historical": "notify_historical_lows",
            "mature": "notify_mature_games",
        }
        field = fields.get(key)
        if field is None or value != "toggle":
            await callback.answer("Invalid setting", show_alert=True)
            return
        setattr(preferences, field, not getattr(preferences, field))
    await session.flush()
    text = _render_settings(preferences)
    await callback.message.edit_text(text, reply_markup=settings_keyboard())
    await callback.answer("Settings saved")


async def _set_paused(message: Message, session: AsyncSession, paused: bool) -> None:
    _user, preferences = await ensure_message_user(session, message)
    preferences.notifications_paused = paused
    await session.flush()
    await message.answer(
        "Notifications paused. Use /resume to turn them back on."
        if paused
        else "Notifications resumed."
    )


@router.message(Command("pause"))
async def pause_command(message: Message, session: AsyncSession) -> None:
    await _set_paused(message, session, True)


@router.message(Command("resume"))
async def resume_command(message: Message, session: AsyncSession) -> None:
    await _set_paused(message, session, False)
