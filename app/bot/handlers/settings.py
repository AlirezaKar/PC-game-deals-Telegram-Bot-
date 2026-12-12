"""Inline preference controls and notification pause/resume commands."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.handlers.common import ensure_callback_user, ensure_message_user
from app.bot.keyboards import settings_keyboard
from app.bot.presentation import escape
from app.config.settings import get_settings

router = Router(name="settings")


def _render_settings(preferences) -> str:
    return (
        "<b>Your settings</b>\n"
        f"Region/currency: {escape(preferences.region)}/{escape(preferences.currency)}\n"
        f"Minimum discount: {preferences.minimum_discount_percent}%\n"
        f"Deal alerts: {'on' if preferences.notify_major_deals else 'off'}\n"
        f"Free-to-keep alerts: {'on' if preferences.notify_free_to_keep else 'off'}\n"
        f"Free Weekend alerts: {'on' if preferences.notify_free_weekends else 'off'}\n"
        f"Permanent-free alerts: {'on' if preferences.notify_permanent_free else 'off'}\n"
        f"Historical-low alerts: {'on' if preferences.notify_historical_lows else 'off'}\n"
        f"Mature games: {'included' if preferences.notify_mature_games else 'excluded'}\n"
        f"Notifications: {'paused' if preferences.notifications_paused else 'active'}\n"
        "Timezone: "
        f"{escape(preferences.preferred_timezone)}"
    )


@router.message(Command("settings"))
async def settings_command(message: Message, session: AsyncSession) -> None:
    _user, preferences = await ensure_message_user(session, message)
    text = _render_settings(preferences)
    await message.answer(text, reply_markup=settings_keyboard())


@router.message(Command("region"))
async def region_command(
    message: Message,
    command: CommandObject,
    session: AsyncSession,
) -> None:
    _user, preferences = await ensure_message_user(session, message)
    values = (command.args or "").split()
    if len(values) != 2:
        await message.answer(
            "Use /region &lt;two-letter country&gt; &lt;three-letter currency&gt;."
        )
        return
    region, currency = (value.upper() for value in values)
    if (
        len(region) != 2
        or not region.isascii()
        or not region.isalpha()
        or len(currency) != 3
        or not currency.isascii()
        or not currency.isalpha()
    ):
        await message.answer("Country must be two letters and currency must be three letters.")
        return
    configured_pairs = get_settings().supported_region_currencies
    if (region, currency) not in configured_pairs:
        options = ", ".join(f"{country}/{code}" for country, code in configured_pairs)
        await message.answer(f"That region is not synchronized. Available: {escape(options)}.")
        return
    preferences.region = region
    preferences.currency = currency
    await session.flush()
    await message.answer(f"Region and currency updated: {region}/{currency}.")


@router.message(Command("timezone"))
async def timezone_command(
    message: Message,
    command: CommandObject,
    session: AsyncSession,
) -> None:
    _user, preferences = await ensure_message_user(session, message)
    timezone_name = (command.args or "").strip()
    if not timezone_name:
        await message.answer(
            "Use /timezone &lt;IANA timezone&gt;, for example /timezone America/Los_Angeles."
        )
        return
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        await message.answer("That timezone is not recognized. Use an IANA timezone name.")
        return
    preferences.preferred_timezone = timezone_name
    await session.flush()
    await message.answer(f"Timezone updated: {timezone_name}.")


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
        if threshold not in {50, 75, 90, 99}:
            await callback.answer("Choose 50, 75, 90, or 99 percent.", show_alert=True)
            return
        preferences.minimum_discount_percent = threshold
    else:
        fields = {
            "deals": "notify_major_deals",
            "free_to_keep": "notify_free_to_keep",
            "weekends": "notify_free_weekends",
            "permanent_free": "notify_permanent_free",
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
