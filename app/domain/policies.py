"""Provider-independent deal qualification policy."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from app.domain.provider_models import NormalizedDeal


class DiscountBand(StrEnum):
    BELOW_MAJOR = "BELOW_MAJOR"
    MAJOR = "MAJOR"
    EXTREME = "EXTREME"
    REQUIRES_PROMOTION_CLASSIFICATION = "REQUIRES_PROMOTION_CLASSIFICATION"


@dataclass(frozen=True, slots=True)
class DiscountDecision:
    qualifies: bool
    band: DiscountBand
    reason: str | None = None


def discount_band(discount_percent: int) -> DiscountBand:
    if discount_percent >= 100:
        return DiscountBand.REQUIRES_PROMOTION_CLASSIFICATION
    if discount_percent >= 90:
        return DiscountBand.EXTREME
    if discount_percent >= 75:
        return DiscountBand.MAJOR
    return DiscountBand.BELOW_MAJOR


def evaluate_deal_discount(
    deal: NormalizedDeal,
    *,
    minimum_discount_percent: int,
    region: str,
    currency: str,
) -> DiscountDecision:
    """Evaluate only real, active, region-confirmed full-game discounts."""

    band = discount_band(deal.discount_percent)
    if deal.product_type.strip().casefold() != "game":
        return DiscountDecision(False, band, "unsupported_product_type")
    if not deal.is_active:
        return DiscountDecision(False, band, "inactive_offer")
    if not deal.is_region_verified:
        return DiscountDecision(False, band, "region_unverified")
    if deal.region.upper() != region.upper():
        return DiscountDecision(False, band, "region_mismatch")
    if deal.currency.upper() != currency.upper():
        return DiscountDecision(False, band, "currency_mismatch")
    if not deal.original_price.is_finite() or not deal.current_price.is_finite():
        return DiscountDecision(False, band, "invalid_price")
    if deal.original_price <= Decimal("0") or deal.current_price < Decimal("0"):
        return DiscountDecision(False, band, "invalid_price")
    if deal.current_price >= deal.original_price:
        return DiscountDecision(False, band, "not_discounted")
    if not 0 <= deal.discount_percent <= 100:
        return DiscountDecision(False, band, "invalid_discount")
    if deal.discount_percent == 100:
        return DiscountDecision(False, band, "requires_promotion_classification")
    if deal.discount_percent < minimum_discount_percent:
        return DiscountDecision(False, band, "below_user_threshold")
    return DiscountDecision(True, band)
