"""Per-user eligibility rules for deals and promotion candidates."""

from dataclasses import dataclass
from datetime import UTC, datetime

from app.database.models import User, UserPreference
from app.domain.entities import PromotionCandidate
from app.domain.enums import PromotionType, VerificationStatus
from app.domain.policies import DiscountDecision, evaluate_deal_discount
from app.domain.provider_models import NormalizedDeal

# These sources/types require explicit evidence in the adapter before allowing
# provider assertion to trigger an alert. Unverified records are never included.
DEFAULT_PROVIDER_ASSERTED_ALLOWLIST: frozenset[tuple[str, PromotionType]] = frozenset(
    {
        ("gamerpower", PromotionType.FREE_TO_KEEP),
        ("gamerpower", PromotionType.FREE_WEEKEND),
        ("epic", PromotionType.FREE_WEEKEND),
    }
)


@dataclass(frozen=True, slots=True)
class EligibilityDecision:
    eligible: bool
    reason: str | None = None
    discount_decision: DiscountDecision | None = None


class EligibilityPolicy:
    """Centralized user/store/rule filtering; handlers do not implement policy."""

    def __init__(
        self,
        *,
        provider_asserted_allowlist: frozenset[tuple[str, PromotionType]] = (
            DEFAULT_PROVIDER_ASSERTED_ALLOWLIST
        ),
    ) -> None:
        self.provider_asserted_allowlist = provider_asserted_allowlist

    def deal_for_user(
        self,
        deal: NormalizedDeal,
        *,
        user: User,
        preferences: UserPreference,
        store_enabled: bool = True,
        now: datetime | None = None,
    ) -> EligibilityDecision:
        if not user.is_active:
            return EligibilityDecision(False, "user_inactive")
        if preferences.notifications_paused:
            return EligibilityDecision(False, "notifications_paused")
        if not preferences.notify_major_deals:
            return EligibilityDecision(False, "deal_notifications_disabled")
        if not store_enabled:
            return EligibilityDecision(False, "store_disabled")
        if deal.is_adult is True and not preferences.notify_mature_games:
            return EligibilityDecision(False, "mature_content_disabled")
        if preferences.minimum_review_count is not None:
            if deal.review_count is None or deal.review_count < preferences.minimum_review_count:
                return EligibilityDecision(False, "minimum_review_count_not_met")

        decision = evaluate_deal_discount(
            deal,
            minimum_discount_percent=preferences.minimum_discount_percent,
            region=preferences.region,
            currency=preferences.currency,
        )
        if not decision.qualifies:
            return EligibilityDecision(False, decision.reason, decision)
        current_time = now or datetime.now(UTC)
        if current_time.tzinfo is None:
            return EligibilityDecision(False, "current_time_not_timezone_aware", decision)
        now_utc = current_time.astimezone(UTC)
        if deal.expires_at is not None:
            if deal.expires_at.tzinfo is None:
                return EligibilityDecision(False, "expiry_not_timezone_aware", decision)
            if deal.expires_at.astimezone(UTC) <= now_utc:
                return EligibilityDecision(False, "offer_expired", decision)
        return EligibilityDecision(True, discount_decision=decision)

    def promotion_for_user(
        self,
        promotion: PromotionCandidate,
        *,
        user: User,
        preferences: UserPreference,
        store_enabled: bool = True,
        now: datetime | None = None,
    ) -> EligibilityDecision:
        if not user.is_active:
            return EligibilityDecision(False, "user_inactive")
        if preferences.notifications_paused:
            return EligibilityDecision(False, "notifications_paused")
        if not store_enabled:
            return EligibilityDecision(False, "store_disabled")
        if promotion.product_type is not None and promotion.product_type.casefold() != "game":
            return EligibilityDecision(False, "unsupported_product_type")
        if promotion.is_upcoming or not promotion.is_active:
            return EligibilityDecision(False, "promotion_not_active")
        if not promotion.region or not promotion.is_region_verified:
            return EligibilityDecision(False, "region_unverified")
        if promotion.region.upper() != preferences.region.upper():
            return EligibilityDecision(False, "region_mismatch")
        if promotion.is_adult is True and not preferences.notify_mature_games:
            return EligibilityDecision(False, "mature_content_disabled")
        current_time = now or datetime.now(UTC)
        if current_time.tzinfo is None:
            return EligibilityDecision(False, "current_time_not_timezone_aware")
        now_utc = current_time.astimezone(UTC)
        if promotion.starts_at is not None:
            if promotion.starts_at.tzinfo is None:
                return EligibilityDecision(False, "start_not_timezone_aware")
            if promotion.starts_at.astimezone(UTC) > now_utc:
                return EligibilityDecision(False, "promotion_not_started")
        if promotion.ends_at is not None:
            if promotion.ends_at.tzinfo is None:
                return EligibilityDecision(False, "expiry_not_timezone_aware")
            if promotion.ends_at.astimezone(UTC) <= now_utc:
                return EligibilityDecision(False, "promotion_expired")

        if promotion.verification_status == VerificationStatus.UNVERIFIED:
            return EligibilityDecision(False, "promotion_unverified")
        if promotion.verification_status == VerificationStatus.REJECTED:
            return EligibilityDecision(False, "promotion_rejected")
        if promotion.verification_status == VerificationStatus.PROVIDER_ASSERTED:
            source = (promotion.provider or "").casefold()
            allowed = (source, promotion.promotion_type) in self.provider_asserted_allowlist
            if not allowed:
                return EligibilityDecision(False, "provider_assertion_not_allowed")

        enabled_preference = {
            PromotionType.FREE_TO_KEEP: preferences.notify_free_to_keep,
            PromotionType.FREE_WEEKEND: preferences.notify_free_weekends,
            PromotionType.PERMANENT_FREE: preferences.notify_permanent_free,
            PromotionType.FREE_TRIAL: False,
            PromotionType.OTHER: False,
        }[promotion.promotion_type]
        if not enabled_preference:
            return EligibilityDecision(False, "promotion_type_disabled")
        return EligibilityDecision(True)
