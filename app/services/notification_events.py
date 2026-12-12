"""Deterministic event fingerprints and idempotent outbox planning."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

from app.database.models import (
    Deal,
    Game,
    NotificationEvent,
    Promotion,
    Store,
    User,
    UserPreference,
)
from app.database.repositories.notifications import NotificationEventRepository
from app.domain.entities import PromotionCandidate
from app.domain.enums import NotificationStatus
from app.domain.provider_models import NormalizedDeal
from app.services.eligibility import EligibilityPolicy


def deal_event_fingerprint(
    *,
    game_id: UUID,
    store_id: UUID,
    region: str,
    currency: str,
    campaign_started_at: datetime,
) -> str:
    """One key per active campaign; price updates do not re-alert by default."""

    stable_time = _utc_iso(campaign_started_at)
    material = "|".join(
        (
            "deal-v1",
            str(game_id),
            str(store_id),
            region.upper(),
            currency.upper(),
            stable_time,
        )
    )
    return f"deal:v1:{sha256(material.encode('utf-8')).hexdigest()}"


def promotion_event_fingerprint(promotion: Promotion) -> str:
    """Use canonical game/store and promotion window; source ID is fallback only."""

    if (
        promotion.game_id is not None
        and promotion.store_id is not None
        and promotion.starts_at is not None
        and promotion.ends_at is not None
    ):
        material = "|".join(
            (
                "promotion-v1",
                promotion.promotion_type.value,
                str(promotion.game_id),
                str(promotion.store_id),
                _utc_iso(promotion.starts_at),
                _utc_iso(promotion.ends_at),
            )
        )
    else:
        material = "|".join(
            (
                "promotion-v1-fallback",
                promotion.promotion_type.value,
                str(promotion.game_id or "unknown-game"),
                str(promotion.store_id or "unknown-store"),
                promotion.provider.casefold(),
                promotion.provider_promotion_id,
                _optional_utc_iso(promotion.starts_at),
                _optional_utc_iso(promotion.ends_at),
            )
        )
    return f"promotion:v1:{sha256(material.encode('utf-8')).hexdigest()}"


@dataclass(frozen=True, slots=True)
class NotificationRecipient:
    user: User
    preferences: UserPreference
    enabled_store_ids: frozenset[UUID] | None = None
    disabled_store_ids: frozenset[UUID] = frozenset()

    def store_enabled(self, store_id: UUID | None) -> bool:
        if store_id is None:
            return True
        if store_id in self.disabled_store_ids:
            return False
        return self.enabled_store_ids is None or store_id in self.enabled_store_ids


class NotificationEventPlanner:
    """Create one notification intent per eligible user and active campaign."""

    def __init__(
        self,
        repository: NotificationEventRepository,
        *,
        eligibility: EligibilityPolicy | None = None,
    ) -> None:
        self.repository = repository
        self.eligibility = eligibility or EligibilityPolicy()

    def make_deal_event(
        self,
        *,
        deal: Deal,
        game: Game,
        store: Store,
        recipient: NotificationRecipient,
        now: datetime | None = None,
        historical_low_label: str | None = None,
    ) -> NotificationEvent | None:
        normalized = NormalizedDeal(
            provider=deal.provider,
            provider_game_id=deal.provider_deal_id or str(game.id),
            game_title=game.title,
            product_type="game",
            provider_store_id=store.canonical_key,
            store_name=store.name,
            provider_deal_id=deal.provider_deal_id,
            deal_url=deal.deal_url,
            original_price=deal.original_price,
            current_price=deal.current_price,
            currency=deal.currency,
            discount_percent=deal.discount_percent,
            region=deal.region,
            is_region_verified=deal.is_region_verified,
            expires_at=deal.expires_at,
            is_active=deal.is_active,
            is_adult=game.is_adult,
        )
        event_now = now or datetime.now(UTC)
        decision = self.eligibility.deal_for_user(
            normalized,
            user=recipient.user,
            preferences=recipient.preferences,
            store_enabled=recipient.store_enabled(store.id),
            now=event_now,
        )
        if not decision.eligible:
            return None
        fingerprint = deal_event_fingerprint(
            game_id=deal.game_id,
            store_id=deal.store_id,
            region=deal.region,
            currency=deal.currency,
            campaign_started_at=deal.campaign_started_at,
        )
        payload = {
            "game_title": game.title,
            "store_name": store.name,
            "deal_url": deal.deal_url,
            "provider": deal.provider,
            "region": deal.region,
            "currency": deal.currency,
            "current_price": str(deal.current_price),
            "original_price": str(deal.original_price),
            "discount_percent": deal.discount_percent,
            "expires_at": _optional_utc_iso(deal.expires_at),
        }
        if recipient.preferences.notify_historical_lows and historical_low_label:
            payload["historical_low"] = historical_low_label
        return NotificationEvent(
            recipient_id=recipient.user.id,
            event_type="DEAL",
            deal_id=deal.id,
            event_fingerprint=fingerprint,
            payload_json=payload,
            status=NotificationStatus.PENDING,
            attempt_count=0,
            next_attempt_at=event_now,
        )

    def make_promotion_event(
        self,
        *,
        promotion: Promotion,
        recipient: NotificationRecipient,
        store: Store | None = None,
        game: Game | None = None,
        now: datetime | None = None,
    ) -> NotificationEvent | None:
        event_now = now or datetime.now(UTC)
        candidate = PromotionCandidate(
            title=promotion.title,
            promotion_type=promotion.promotion_type,
            verification_status=promotion.verification_status,
            claim_url=promotion.claim_url,
            starts_at=promotion.starts_at,
            ends_at=promotion.ends_at,
            provider=promotion.provider,
            provider_promotion_id=promotion.provider_promotion_id,
            provider_store_id=str(promotion.store_id) if promotion.store_id else None,
            store_name=store.name if store else None,
            description=promotion.description,
            product_type="game",
            entitlement_type=promotion.entitlement_type,
            region=promotion.region,
            is_region_verified=promotion.is_region_verified,
            is_adult=game.is_adult if game else None,
            is_active=promotion.is_active,
            is_upcoming=bool(promotion.starts_at and _is_future(promotion.starts_at, event_now)),
        )
        decision = self.eligibility.promotion_for_user(
            candidate,
            user=recipient.user,
            preferences=recipient.preferences,
            store_enabled=recipient.store_enabled(promotion.store_id),
            now=event_now,
        )
        if not decision.eligible:
            return None
        return NotificationEvent(
            recipient_id=recipient.user.id,
            event_type=promotion.promotion_type.value,
            promotion_id=promotion.id,
            event_fingerprint=promotion_event_fingerprint(promotion),
            payload_json={
                "title": promotion.title,
                "description": promotion.description,
                "promotion_type": promotion.promotion_type.value,
                "claim_url": promotion.claim_url,
                "store_name": store.name if store else None,
                "provider": promotion.provider,
                "starts_at": _optional_utc_iso(promotion.starts_at),
                "ends_at": _optional_utc_iso(promotion.ends_at),
                "verification_status": promotion.verification_status.value,
                "entitlement_type": promotion.entitlement_type,
                "region": promotion.region,
                "is_region_verified": promotion.is_region_verified,
            },
            status=NotificationStatus.PENDING,
            attempt_count=0,
            next_attempt_at=event_now,
        )

    async def queue_deal_for_recipients(
        self,
        *,
        deal: Deal,
        game: Game,
        store: Store,
        recipients: Sequence[NotificationRecipient],
        now: datetime | None = None,
        historical_low_label: str | None = None,
    ) -> int:
        events = [
            event
            for recipient in recipients
            if (
                event := self.make_deal_event(
                    deal=deal,
                    game=game,
                    store=store,
                    recipient=recipient,
                    now=now,
                    historical_low_label=historical_low_label,
                )
            )
            is not None
        ]
        return await self.enqueue(events)

    async def queue_promotion_for_recipients(
        self,
        *,
        promotion: Promotion,
        recipients: Sequence[NotificationRecipient],
        store: Store | None = None,
        game: Game | None = None,
        now: datetime | None = None,
    ) -> int:
        events = [
            event
            for recipient in recipients
            if (
                event := self.make_promotion_event(
                    promotion=promotion,
                    recipient=recipient,
                    store=store,
                    game=game,
                    now=now,
                )
            )
            is not None
        ]
        return await self.enqueue(events)

    async def enqueue(self, events: list[NotificationEvent]) -> int:
        """Insert events idempotently; the caller owns the surrounding transaction."""

        created = 0
        for event in events:
            created += int(await self.repository.insert_if_new(event))
        return created


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("fingerprint timestamps must be timezone-aware")
    return value.astimezone(UTC).isoformat()


def _optional_utc_iso(value: datetime | None) -> str:
    return _utc_iso(value) if value is not None else "unknown"


def _is_future(value: datetime, now: datetime | None) -> bool:
    if value.tzinfo is None:
        return True
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("current timestamp must be timezone-aware")
    return value.astimezone(UTC) > current.astimezone(UTC)
