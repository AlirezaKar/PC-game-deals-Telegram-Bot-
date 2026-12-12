"""Local database deal browsing and pagination."""

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.handlers.common import ensure_callback_user, ensure_message_user
from app.bot.keyboards import deals_pagination_keyboard
from app.bot.presentation import (
    escape,
    format_local_time,
    format_money,
    safe_link,
    source_attribution,
)
from app.database.repositories.offers import DealRepository
from app.database.repositories.users import UserStorePreferenceRepository

router = Router(name="deals")
PAGE_SIZE = 5
QUERY_LIMIT = 500


async def _render_deals(
    session: AsyncSession,
    user_id,
    preferences,
    page: int,
) -> tuple[str, object | None]:
    rows = await DealRepository(session).list_browse(
        region=preferences.region,
        currency=preferences.currency,
        minimum_discount_percent=preferences.minimum_discount_percent,
        include_mature=preferences.notify_mature_games,
        limit=QUERY_LIMIT,
        offset=0,
    )
    store_preferences = await UserStorePreferenceRepository(session).list_for_user(user_id)
    overrides = {item.store_id: item.enabled for item in store_preferences}
    rows = [row for row in rows if overrides.get(row[0].store_id, True)]
    start = page * PAGE_SIZE
    page_rows = rows[start : start + PAGE_SIZE]
    if not page_rows:
        return "No qualifying active deals found for your current settings.", None

    blocks: list[str] = []
    for deal, game, store in page_rows:
        link = safe_link(deal.deal_url)
        title = escape(game.title)
        title_line = f'<a href="{escape(link)}">{title}</a>' if link else title
        expires = (
            "\n⏳ Expires: "
            + escape(format_local_time(deal.expires_at, preferences.preferred_timezone))
            if deal.expires_at
            else "\n⏳ Expiry not reported"
        )
        blocks.append(
            f"🎮 <b>{title_line}</b>\n"
            f"🔥 <b>{deal.discount_percent}% OFF</b> · "
            f"<s>{format_money(deal.original_price, deal.currency)}</s> → "
            f"<b>{format_money(deal.current_price, deal.currency)}</b>\n"
            f"🏪 {escape(store.name)} · {escape(deal.region)}\n"
            f"Source: {source_attribution(deal.provider)}{expires}"
        )
    has_previous = page > 0
    has_next = start + PAGE_SIZE < len(rows) or len(rows) == QUERY_LIMIT
    keyboard = deals_pagination_keyboard(page, has_previous, has_next)
    return "\n\n".join(blocks), keyboard if keyboard.inline_keyboard else None


@router.message(Command("deals"))
async def deals_command(message: Message, session: AsyncSession) -> None:
    user, preferences = await ensure_message_user(session, message)
    text, keyboard = await _render_deals(session, user.id, preferences, 0)
    await message.answer(text, reply_markup=keyboard, disable_web_page_preview=True)


@router.callback_query(F.data.startswith("deals:"))
async def deals_page_callback(callback: CallbackQuery, session: AsyncSession) -> None:
    if callback.message is None:
        await callback.answer()
        return
    try:
        page = int((callback.data or "").split(":", 1)[1])
        if not 0 <= page <= 100:
            raise ValueError
    except ValueError:
        await callback.answer("Invalid page", show_alert=True)
        return
    user, preferences = await ensure_callback_user(session, callback)
    text, keyboard = await _render_deals(session, user.id, preferences, page)
    await callback.message.edit_text(text, reply_markup=keyboard, disable_web_page_preview=True)
    await callback.answer()
