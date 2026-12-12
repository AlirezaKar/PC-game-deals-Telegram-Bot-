"""Telegram-safe HTML formatting helpers."""

import html
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def escape(value: str | None) -> str:
    return html.escape(value or "", quote=True)


def safe_link(url: str) -> str | None:
    normalized = url.strip()
    if len(normalized) > 2048:
        return None
    try:
        parsed = urlsplit(normalized)
    except ValueError:
        return None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None
    return normalized


def format_local_time(value: datetime, timezone_name: str) -> str:
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        zone = UTC
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(zone).strftime("%Y-%m-%d %H:%M %Z")


def source_attribution(provider: str) -> str:
    sources = {
        "itad": ("IsThereAnyDeal", "https://isthereanydeal.com/"),
        "gamerpower": ("GamerPower", "https://www.gamerpower.com/"),
        "epic": ("Epic Games Store", "https://store.epicgames.com/"),
        "cheapshark": ("CheapShark", "https://www.cheapshark.com/"),
    }
    label, url = sources.get(provider.casefold(), (provider, ""))
    if not url:
        return escape(label)
    return f'<a href="{escape(url)}">{escape(label)}</a>'


def format_money(value: Decimal, currency: str) -> str:
    amount = f"{value:,.2f}"
    if currency.upper() == "USD":
        return f"${amount}"
    return f"{amount} {escape(currency.upper())}"
