"""Phase 5 Telegram runtime and presentation tests."""

from datetime import UTC, datetime

import pytest
from aiogram.enums import ParseMode
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.bot.bot import create_bot, create_dispatcher
from app.bot.presentation import format_local_time, safe_link
from app.config.settings import Settings


def test_bot_requires_token() -> None:
    with pytest.raises(ValueError, match="TELEGRAM_BOT_TOKEN"):
        create_bot(Settings(telegram_bot_token=None))


def test_bot_uses_html_parse_mode() -> None:
    bot = create_bot(Settings(telegram_bot_token="123456:testing-token"))
    try:
        assert bot.default.parse_mode == ParseMode.HTML
    finally:
        import asyncio

        asyncio.run(bot.session.close())


def test_dispatcher_registers_phase_five_commands() -> None:
    dispatcher = create_dispatcher(async_sessionmaker())
    router_names = {router.name for router in dispatcher.sub_routers}
    assert {
        "start",
        "help",
        "deals",
        "promotions",
        "settings",
        "stores",
        "search",
        "wishlist",
        "stats",
    } <= router_names
    assert "message" in dispatcher.resolve_used_update_types()
    assert "callback_query" in dispatcher.resolve_used_update_types()


def test_presentation_restricts_links_and_formats_utc() -> None:
    assert safe_link("https://store.example/game") == "https://store.example/game"
    assert safe_link("javascript:alert(1)") is None
    assert safe_link("https://user:pass@example.com/game") is None
    assert format_local_time(datetime(2026, 1, 1, tzinfo=UTC), "America/Los_Angeles").startswith(
        "2025-12-31 16:00"
    )
    assert format_local_time(datetime(2026, 1, 1), "invalid/timezone").startswith(
        "2026-01-01 00:00 UTC"
    )
