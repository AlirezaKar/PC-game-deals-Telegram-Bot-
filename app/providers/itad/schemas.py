"""Pydantic schemas for IsThereAnyDeal API response DTOs.

Official API docs: https://docs.isthereanydeal.com/
The API key is sent via the ITAD-API-Key header. Unknown payload fields are ignored,
but required deal identity, store, price, currency, and URL values are validated.
"""

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ITADDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class MoneyDTO(ITADDTO):
    amount: Decimal
    currency: str

    @field_validator("currency")
    @classmethod
    def uppercase_currency(cls, value: str) -> str:
        currency = value.strip().upper()
        if len(currency) != 3 or not currency.isalpha():
            raise ValueError("invalid currency code")
        return currency

    @field_validator("amount")
    @classmethod
    def nonnegative_amount(cls, value: Decimal) -> Decimal:
        if not value.is_finite() or value < 0:
            raise ValueError("price amount must be a finite nonnegative Decimal")
        return value


class ShopDTO(ITADDTO):
    id: int | str
    title: str | None = None
    name: str | None = None
    active: bool = Field(default=True, validation_alias="active")

    @model_validator(mode="before")
    @classmethod
    def normalize_active_name(cls, value: Any) -> Any:
        if isinstance(value, dict) and "active" not in value and "isActive" in value:
            return {**value, "active": value["isActive"]}
        return value

    @model_validator(mode="after")
    def has_display_name(self) -> "ShopDTO":
        if not (self.title or self.name):
            raise ValueError("shop must include title or name")
        return self

    @property
    def display_name(self) -> str:
        return (self.title or self.name or "").strip()


class DealDTO(ITADDTO):
    shop: ShopDTO
    url: str
    price: MoneyDTO
    regular: MoneyDTO
    cut: int = Field(ge=0, le=100)
    timestamp: Any = None
    expiry: Any = None
    id: str | None = None


class DealListItemDTO(ITADDTO):
    id: str
    title: str
    type: str | None = None
    mature: bool = False
    deal: DealDTO


class DealListResponseDTO(ITADDTO):
    items: list[DealListItemDTO] = Field(alias="list")
    has_more: bool = False

    @model_validator(mode="before")
    @classmethod
    def normalize_page_flag(cls, value: Any) -> Any:
        if isinstance(value, dict) and "has_more" not in value and "hasMore" in value:
            return {**value, "has_more": value["hasMore"]}
        return value


class ShopListResponseDTO(ITADDTO):
    shops: list[ShopDTO] = Field(alias="list")


class PriceGameDTO(ITADDTO):
    id: str
    deals: list[DealDTO] = Field(default_factory=list)


class PriceListResponseDTO(ITADDTO):
    items: list[PriceGameDTO]

    @model_validator(mode="before")
    @classmethod
    def normalize_envelope(cls, value: Any) -> Any:
        if isinstance(value, list):
            return {"items": value}
        if isinstance(value, dict) and "items" not in value and "list" in value:
            return {**value, "items": value["list"]}
        return value


class HistoryItemDTO(ITADDTO):
    timestamp: Any
    price: MoneyDTO | Decimal
    shop: ShopDTO | None = None
    currency: str | None = None


class HistoryResponseDTO(ITADDTO):
    history: list[HistoryItemDTO] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def normalize_history_envelope(cls, value: Any) -> Any:
        if isinstance(value, list):
            return {"history": value}
        if isinstance(value, dict):
            for key in ("list", "data"):
                if "history" not in value and isinstance(value.get(key), list):
                    return {**value, "history": value[key]}
        return value
