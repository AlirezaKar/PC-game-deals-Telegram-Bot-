"""Small immutable domain value objects, independent of SQLAlchemy."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from app.domain.enums import PromotionType, VerificationStatus


@dataclass(frozen=True, slots=True)
class Money:
    """A monetary amount paired with its ISO currency code."""

    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        if not self.amount.is_finite():
            raise ValueError("money amount must be finite")
        if len(self.currency) != 3 or not self.currency.isalpha():
            raise ValueError("currency must be a three-letter code")
        object.__setattr__(self, "currency", self.currency.upper())


@dataclass(frozen=True, slots=True)
class Discount:
    """Validated discount values in percentage points."""

    original_price: Decimal
    current_price: Decimal
    reported_percent: int

    def __post_init__(self) -> None:
        if not self.original_price.is_finite() or not self.current_price.is_finite():
            raise ValueError("prices must be finite")
        if self.original_price < 0 or self.current_price < 0:
            raise ValueError("prices cannot be negative")
        if not 0 <= self.reported_percent <= 100:
            raise ValueError("discount percent must be between 0 and 100")


@dataclass(frozen=True, slots=True)
class PromotionCandidate:
    """Provider-neutral candidate for a time-bounded promotion."""

    title: str
    promotion_type: PromotionType
    verification_status: VerificationStatus
    claim_url: str
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    game_id: UUID | None = None
    provider: str | None = None
    provider_promotion_id: str | None = None
    provider_game_id: str | None = None
    provider_store_id: str | None = None
    store_name: str | None = None
    description: str | None = None
    product_type: str | None = None
    entitlement_type: str | None = None
    source_url: str | None = None
    original_price: Decimal | None = None
    currency: str | None = None
    region: str | None = None
    is_adult: bool | None = None
    is_region_verified: bool = False
    is_active: bool = False
    is_upcoming: bool = False
