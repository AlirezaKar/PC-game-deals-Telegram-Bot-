"""Bot command help."""

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

router = Router(name="help")

HELP_TEXT = """<b>Commands</b>
/deals — browse qualifying local deals
/freegames — active free-to-keep promotions
/weekends — active Free Weekend promotions
/search &lt;title&gt; — search the local game catalogue
/settings — discount, region, timezone, and notification preferences
/region &lt;country&gt; &lt;currency&gt; — set codes, e.g. /region US USD
/timezone &lt;IANA name&gt; — e.g. /timezone America/Los_Angeles
/stores — enable or disable stores
/wishlist — list saved games
/wishlist_add &lt;title&gt; — add a local game to your wishlist
/wishlist_remove &lt;title&gt; — remove a wishlist game
/stats — database-backed activity counts
/pause and /resume — pause or resume notifications

Deals use your saved region, currency, and threshold. The bot never buys or claims offers."""


@router.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(HELP_TEXT)
