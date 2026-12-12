"""Persistence model registry used by Alembic metadata discovery."""

from app.database.models.entities import (
    Deal,
    ExternalGameID,
    ExternalStoreID,
    Game,
    NotificationEvent,
    PriceObservation,
    Promotion,
    ProviderState,
    ProviderSync,
    Store,
    User,
    UserPreference,
    UserStorePreference,
    WishlistItem,
)

__all__ = [
    "Deal",
    "ExternalGameID",
    "ExternalStoreID",
    "Game",
    "NotificationEvent",
    "PriceObservation",
    "Promotion",
    "ProviderState",
    "ProviderSync",
    "Store",
    "User",
    "UserPreference",
    "UserStorePreference",
    "WishlistItem",
]
