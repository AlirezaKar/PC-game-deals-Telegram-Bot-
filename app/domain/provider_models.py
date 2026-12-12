"""Provider-neutral request and normalized response models."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DealQuery:
    region: str = "US"
    currency: str = "USD"
    minimum_discount_percent: int = 75
    limit: int = 200
    offset: int = 0
    include_mature: bool = True

    def __post_init__(self) -> None:
        if not 0 <= self.minimum_discount_percent <= 100:
            raise ValueError("minimum discount must be between 0 and 100")
        if not 1 <= self.limit <= 200:
            raise ValueError("limit must be between 1 and 200")
        if self.offset < 0:
            raise ValueError("offset cannot be negative")
        object.__setattr__(self, "region", self.region.upper())
        object.__setattr__(self, "currency", self.currency.upper())


@dataclass(frozen=True, slots=True)
class NormalizedStore:
    provider: str
    provider_store_id: str
    name: str
    country: str
    is_active: bool


@dataclass(frozen=True, slots=True)
class NormalizedDeal:
    provider: str
    provider_game_id: str
    game_title: str
    product_type: str
    provider_store_id: str
    store_name: str
    provider_deal_id: str | None
    deal_url: str
    original_price: Decimal
    current_price: Decimal
    currency: str
    discount_percent: int
    region: str
    is_region_verified: bool
    source_timestamp: datetime | None = None
    expires_at: datetime | None = None
    is_active: bool = True
    is_adult: bool | None = None
    review_count: int | None = None


@dataclass(frozen=True, slots=True)
class NormalizedPrice:
    provider: str
    provider_game_id: str
    provider_store_id: str
    store_name: str
    deal_url: str
    original_price: Decimal
    current_price: Decimal
    currency: str
    discount_percent: int
    region: str
    is_region_verified: bool
    source_timestamp: datetime | None = None
    expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class PriceObservation:
    provider_game_id: str
    provider_store_id: str | None
    observed_at: datetime
    price: Decimal
    currency: str
    region: str


@dataclass(frozen=True, slots=True)
class ExternalGameMatch:
    provider_game_id: str
    title: str
    slug: str | None = None
    product_type: str = "game"
    url: str | None = None


@dataclass(frozen=True, slots=True)
class DealPage:
    deals: tuple[NormalizedDeal, ...]
    has_more: bool
    next_offset: int | None
