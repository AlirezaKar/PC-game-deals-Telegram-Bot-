"""Local wishlist commands."""

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.handlers.common import ensure_message_user
from app.bot.presentation import escape
from app.database.repositories.catalogue import GameRepository
from app.database.repositories.library import WishlistRepository
from app.services.normalization import NormalizationService

router = Router(name="wishlist")


@router.message(Command("wishlist"))
async def wishlist_command(message: Message, session: AsyncSession) -> None:
    user, _preferences = await ensure_message_user(session, message)
    rows = await WishlistRepository(session).list_for_user(user.id)
    if not rows:
        await message.answer("Your wishlist is empty. Use /wishlist_add &lt;exact game title&gt;.")
        return
    lines = ["<b>Your wishlist</b>"]
    lines.extend(f"• {escape(game.title)}" for _item, game in rows[:50])
    await message.answer("\n".join(lines))


@router.message(Command("wishlist_add"))
async def wishlist_add_command(
    message: Message,
    command: CommandObject,
    session: AsyncSession,
) -> None:
    user, _preferences = await ensure_message_user(session, message)
    title = (command.args or "").strip()
    if not title:
        await message.answer("Use /wishlist_add &lt;exact game title&gt;.")
        return
    try:
        normalized = NormalizationService.normalize_title(title)
    except ValueError:
        await message.answer("Enter a game title to add.")
        return
    matches = await GameRepository(session).find_by_normalized_title(normalized)
    if len(matches) != 1:
        await message.answer(
            "No unique local match found. Use /search &lt;title&gt; and copy the exact title."
        )
        return
    created = await WishlistRepository(session).add(user.id, matches[0].id)
    await message.answer(
        f"{'Added' if created else 'Already on your wishlist'}: <b>{escape(matches[0].title)}</b>"
    )


@router.message(Command("wishlist_remove"))
async def wishlist_remove_command(
    message: Message,
    command: CommandObject,
    session: AsyncSession,
) -> None:
    user, _preferences = await ensure_message_user(session, message)
    title = (command.args or "").strip()
    if not title:
        await message.answer("Use /wishlist_remove &lt;exact game title&gt;.")
        return
    try:
        normalized = NormalizationService.normalize_title(title)
    except ValueError:
        await message.answer("Enter a game title to remove.")
        return
    matches = await GameRepository(session).find_by_normalized_title(normalized)
    if len(matches) != 1:
        await message.answer("No unique local match found; use /search first.")
        return
    removed = await WishlistRepository(session).remove(user.id, matches[0].id)
    await message.answer(
        f"{'Removed' if removed else 'Not on your wishlist'}: <b>{escape(matches[0].title)}</b>"
    )
