"""Inline keyboard factories with validated compact callback payloads."""

from uuid import UUID

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def settings_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="50%", callback_data="pref:discount:50"),
                InlineKeyboardButton(text="75%", callback_data="pref:discount:75"),
                InlineKeyboardButton(text="90%", callback_data="pref:discount:90"),
                InlineKeyboardButton(text="99%", callback_data="pref:discount:99"),
            ],
            [
                InlineKeyboardButton(text="Deal alerts", callback_data="pref:deals:toggle"),
                InlineKeyboardButton(text="Free-to-keep", callback_data="pref:free_to_keep:toggle"),
            ],
            [
                InlineKeyboardButton(text="Free Weekends", callback_data="pref:weekends:toggle"),
                InlineKeyboardButton(
                    text="Permanent free", callback_data="pref:permanent_free:toggle"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Historical lows", callback_data="pref:historical:toggle"
                ),
                InlineKeyboardButton(text="Mature games", callback_data="pref:mature:toggle"),
            ],
        ]
    )


def stores_keyboard(rows: list[tuple[UUID, str, bool]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"{'✅' if enabled else '☑️'} {name[:45]}",
                    callback_data=f"store:{store_id}",
                )
            ]
            for store_id, name, enabled in rows
        ]
    )


def deals_pagination_keyboard(
    page: int, has_previous: bool, has_next: bool
) -> InlineKeyboardMarkup:
    buttons: list[InlineKeyboardButton] = []
    if has_previous:
        buttons.append(InlineKeyboardButton(text="← Previous", callback_data=f"deals:{page - 1}"))
    if has_next:
        buttons.append(InlineKeyboardButton(text="Next →", callback_data=f"deals:{page + 1}"))
    return InlineKeyboardMarkup(inline_keyboard=[buttons] if buttons else [])
