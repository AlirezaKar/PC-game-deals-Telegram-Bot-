"""Local canonical-game search; no broad provider catalogue query."""

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.handlers.common import ensure_message_user
from app.bot.presentation import escape
from app.database.repositories.catalogue import GameRepository
from app.services.normalization import NormalizationService

router = Router(name="search")


@router.message(Command("search"))
async def search_command(
    message: Message,
    command: CommandObject,
    session: AsyncSession,
) -> None:
    await ensure_message_user(session, message)
    query = (command.args or "").strip()
    if not query:
        await message.answer("Use /search &lt;game title&gt;.")
        return
    if len(query) > 120:
        await message.answer("Please keep the search under 120 characters.")
        return
    try:
        normalized = NormalizationService.normalize_title(query)
    except ValueError:
        await message.answer("Enter a game title to search.")
        return
    games = await GameRepository(session).search_titles(normalized, limit=10)
    if not games:
        await message.answer(
            "No local match found. Provider search remains disabled until its endpoint is verified."
        )
        return
    lines = ["<b>Local game matches</b>"]
    for game in games:
        release = f" · {game.release_date.isoformat()}" if game.release_date else ""
        lines.append(f"• {escape(game.title)}{release}")
    lines.append("\nAdd a match with /wishlist_add &lt;exact game title&gt;.")
    await message.answer("\n".join(lines))
