"""Fail-closed promotion semantics shared by giveaway/storefront adapters."""

from dataclasses import dataclass

from app.domain.enums import PromotionType, VerificationStatus


@dataclass(frozen=True, slots=True)
class PromotionClassification:
    promotion_type: PromotionType
    verification_status: VerificationStatus
    entitlement_type: str


def classify_promotion(
    *,
    product_type: str | None,
    provider_giveaway: bool = False,
    permanent_entitlement: bool = False,
    authoritative_entitlement: bool = False,
    temporary_access: bool = False,
    explicit_free_weekend: bool = False,
    permanent_free: bool = False,
    paid_price_evidence: bool = False,
    has_bounded_window: bool = False,
) -> PromotionClassification:
    """Classify only evidence-backed full-game offers; ambiguous records stay unverified."""

    normalized_product_type = (product_type or "").strip().casefold()
    if normalized_product_type != "game":
        return PromotionClassification(
            PromotionType.OTHER,
            VerificationStatus.REJECTED,
            "unsupported_product_type",
        )

    if permanent_free:
        return PromotionClassification(
            PromotionType.PERMANENT_FREE,
            VerificationStatus.PROVIDER_ASSERTED,
            "permanently_free",
        )

    if explicit_free_weekend:
        return PromotionClassification(
            PromotionType.FREE_WEEKEND,
            (
                VerificationStatus.PROVIDER_ASSERTED
                if has_bounded_window
                else VerificationStatus.UNVERIFIED
            ),
            "temporary_access",
        )

    if temporary_access:
        return PromotionClassification(
            PromotionType.FREE_TRIAL,
            (
                VerificationStatus.PROVIDER_ASSERTED
                if has_bounded_window
                else VerificationStatus.UNVERIFIED
            ),
            "temporary_access",
        )

    if permanent_entitlement and paid_price_evidence:
        return PromotionClassification(
            PromotionType.FREE_TO_KEEP,
            (
                VerificationStatus.VERIFIED
                if authoritative_entitlement
                else VerificationStatus.PROVIDER_ASSERTED
            ),
            "permanent_ownership",
        )

    if provider_giveaway:
        return PromotionClassification(
            PromotionType.FREE_TO_KEEP,
            VerificationStatus.UNVERIFIED,
            "entitlement_unconfirmed",
        )

    return PromotionClassification(
        PromotionType.OTHER,
        VerificationStatus.UNVERIFIED,
        "promotion_semantics_unconfirmed",
    )
