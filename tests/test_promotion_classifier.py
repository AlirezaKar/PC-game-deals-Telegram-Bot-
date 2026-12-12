"""Fail-closed promotion classification tests."""

from app.domain.enums import PromotionType, VerificationStatus
from app.services.promotion_classifier import classify_promotion


def test_only_authoritative_paid_permanent_full_game_is_verified_free_to_keep() -> None:
    result = classify_promotion(
        product_type="game",
        permanent_entitlement=True,
        authoritative_entitlement=True,
        paid_price_evidence=True,
    )
    assert result.promotion_type == PromotionType.FREE_TO_KEEP
    assert result.verification_status == VerificationStatus.VERIFIED


def test_provider_giveaway_without_entitlement_evidence_remains_unverified() -> None:
    result = classify_promotion(product_type="game", provider_giveaway=True)
    assert result.promotion_type == PromotionType.FREE_TO_KEEP
    assert result.verification_status == VerificationStatus.UNVERIFIED


def test_free_weekend_is_not_free_to_keep() -> None:
    result = classify_promotion(
        product_type="game",
        explicit_free_weekend=True,
        has_bounded_window=True,
    )
    assert result.promotion_type == PromotionType.FREE_WEEKEND
    assert result.verification_status == VerificationStatus.PROVIDER_ASSERTED
    assert result.entitlement_type == "temporary_access"


def test_free_weekend_without_clear_dates_stays_unverified_and_distinct() -> None:
    result = classify_promotion(product_type="game", explicit_free_weekend=True)
    assert result.promotion_type == PromotionType.FREE_WEEKEND
    assert result.verification_status == VerificationStatus.UNVERIFIED


def test_dlc_and_unknown_product_types_are_rejected() -> None:
    for product_type in ("dlc", None, "software"):
        result = classify_promotion(product_type=product_type, provider_giveaway=True)
        assert result.promotion_type == PromotionType.OTHER
        assert result.verification_status == VerificationStatus.REJECTED


def test_permanent_free_is_separate_from_giveaway() -> None:
    result = classify_promotion(product_type="game", permanent_free=True)
    assert result.promotion_type == PromotionType.PERMANENT_FREE
    assert result.verification_status == VerificationStatus.PROVIDER_ASSERTED
