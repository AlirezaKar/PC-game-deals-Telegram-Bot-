"""Store listing and per-user store toggles."""

from uuid import UUID

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.handlers.common import ensure_callback_user, ensure_message_user
from app.bot.keyboards import stores_keyboard
from app.bot.presentation import escape
from app.database.repositories.catalogue import StoreRepository
from app.database.repositories.users import UserStorePreferenceRepository

router = Router(name="stores")


async def _store_rows(session: AsyncSession, user_id: UUID) -> list[tuple[UUID, str, bool]]:
    stores = await StoreRepository(session).list_active()
    preferences = await UserStorePreferenceRepository(session).list_for_user(user_id)
    overrides = {item.store_id: item.enabled for item in preferences}
    return [(store.id, store.name, overrides.get(store.id, True)) for store in stores]


def _store_text(rows: list[tuple[UUID, str, bool]]) -> str:
    if not rows:
        return "No active stores are synchronized yet."
    return "Toggle stores for your deal and promotion lists.\n\n" + "\n".join(
        f"{'✅' if enabled else '☑️'} {escape(name)}" for _, name, enabled in rows
    )


@router.message(Command("stores"))
async def stores_command(message: Message, session: AsyncSession) -> None:
    user, _preferences = await ensure_message_user(session, message)
    rows = await _store_rows(session, user.id)
    await message.answer(_store_text(rows), reply_markup=stores_keyboard(rows))


@router.callback_query(F.data.startswith("store:"))
async def store_toggle_callback(callback: CallbackQuery, session: AsyncSession) -> None:
    if callback.message is None:
        await callback.answer()
        return
    try:
        store_id = UUID((callback.data or "").split(":", 1)[1])
    except ValueError:
        await callback.answer("Invalid store", show_alert=True)
        return
    store = await StoreRepository(session).get(store_id)
    if store is None or not store.is_active:
        await callback.answer("That store is not currently available.", show_alert=True)
        return
    user, _preferences = await ensure_callback_user(session, callback)
    enabled = await UserStorePreferenceRepository(session).toggle(user.id, store_id)
    rows = await _store_rows(session, user.id)
    await callback.message.edit_text(_store_text(rows), reply_markup=stores_keyboard(rows))
    await callback.answer(f"{store.name}: {'enabled' if enabled else 'disabled'}")
