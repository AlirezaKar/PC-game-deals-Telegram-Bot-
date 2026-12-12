"""Bounded sync, promotion validation, and outbox presentation tests."""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config.settings import Settings
from app.database.models import User, UserPreference
from app.domain.entities import PromotionCandidate
from app.domain.enums import PromotionType, VerificationStatus
from app.domain.provider_models import DealPage
from app.services.eligibility import EligibilityPolicy
from app.services.ingestion import ProviderSyncRunner
from app.services.notification_delivery import (
    ClaimedNotification,
    _event_expired,
    _render_notification,
)
from app.services.promotion_ingestion import InvalidPromotionError, PromotionIngestionService

NOW = datetime(2026, 12, 12, tzinfo=UTC)


def test_settings_region_currency_pairs_are_normalized_and_capped() -> None:
    settings = Settings(ingestion_regions="us:usd,CA:cad")
    assert settings.supported_region_currencies == (("US", "USD"), ("CA", "CAD"))
    with pytest.raises(ValueError, match="REGION:CURRENCY"):
        Settings(ingestion_regions="USA:USD")
    with pytest.raises(ValueError, match="five"):
        Settings(ingestion_regions="US:USD,CA:CAD,GB:GBP,AU:AUD,DE:EUR,JP:JPY")


def test_settings_default_region_must_be_ingested() -> None:
    with pytest.raises(ValueError, match="included in INGESTION_REGIONS"):
        Settings(region="CA", currency="CAD", ingestion_regions="US:USD")


@pytest.mark.asyncio
async def test_itad_fetch_is_bounded_and_reports_truncated_page_cap() -> None:
    settings = Settings(itad_max_pages_per_poll=2)
    runner = ProviderSyncRunner(async_sessionmaker(), settings, {})

    class FakeITAD:
        calls = 0

        async def fetch_stores(self, region):
            assert region == "US"
            return []

        async def fetch_deal_page(self, query):
            self.calls += 1
            return DealPage((), has_more=True, next_offset=query.offset + query.limit)

    provider = FakeITAD()
    batches = await runner._fetch_itad(provider)
    assert provider.calls == 2
    assert batches == [([], [], True)]


def test_promotion_persistence_requires_stable_identity_and_secure_destination() -> None:
    candidate = PromotionCandidate(
        title="Free weekend title",
        promotion_type=PromotionType.FREE_WEEKEND,
        verification_status=VerificationStatus.PROVIDER_ASSERTED,
        claim_url="https://store.example/game",
        provider="provider",
        provider_promotion_id="campaign-1",
        product_type="game",
        is_active=True,
    )
    PromotionIngestionService._validate(candidate)
    with pytest.raises(InvalidPromotionError, match="stable promotion ID"):
        PromotionIngestionService._validate(
            PromotionCandidate(
                title="No source ID",
                promotion_type=PromotionType.FREE_TO_KEEP,
                verification_status=VerificationStatus.UNVERIFIED,
                claim_url="https://store.example/game",
                provider="provider",
                product_type="game",
            )
        )
    with pytest.raises(InvalidPromotionError, match="HTTPS"):
        PromotionIngestionService._validate(
            PromotionCandidate(
                title="Unsafe URL",
                promotion_type=PromotionType.FREE_TO_KEEP,
                verification_status=VerificationStatus.UNVERIFIED,
                claim_url="javascript:alert(1)",
                provider="provider",
                provider_promotion_id="unsafe-1",
                product_type="game",
            )
        )


def test_promotion_region_evidence_is_required_when_region_is_reported() -> None:
    user = User(telegram_user_id=1, telegram_chat_id=1, is_active=True)
    preferences = UserPreference(
        region="US",
        currency="USD",
        minimum_discount_percent=75,
        notify_free_to_keep=True,
        notify_free_weekends=True,
        notify_mature_games=True,
        notifications_paused=False,
    )
    candidate = PromotionCandidate(
        title="Giveaway",
        promotion_type=PromotionType.FREE_TO_KEEP,
        verification_status=VerificationStatus.PROVIDER_ASSERTED,
        claim_url="https://store.example/game",
        provider="gamerpower",
        product_type="game",
        is_active=True,
        region="CA",
        is_region_verified=False,
    )
    policy = EligibilityPolicy()
    assert (
        policy.promotion_for_user(candidate, user=user, preferences=preferences, now=NOW).reason
        == "region_unverified"
    )
    verified_wrong_region = replace(candidate, is_region_verified=True)
    assert (
        policy.promotion_for_user(
            verified_wrong_region, user=user, preferences=preferences, now=NOW
        ).reason
        == "region_mismatch"
    )


def test_notification_rendering_escapes_titles_and_distinguishes_free_weekends() -> None:
    event = ClaimedNotification(
        event_id=uuid4(),
        recipient_id=uuid4(),
        chat_id=123,
        event_type="FREE_WEEKEND",
        payload={
            "title": "A <Title>",
            "claim_url": "https://store.example/game",
            "provider": "gamerpower",
            "ends_at": datetime(2026, 12, 13, tzinfo=UTC).isoformat(),
            "description": "temporary access",
        },
        timezone_name="UTC",
        attempt_count=1,
    )
    rendered = _render_notification(event)
    assert "temporary access, not ownership" in rendered
    assert "A &lt;Title&gt;" in rendered
    assert "Ends: 2026-12-13" in rendered
    assert "Source:" in rendered


def test_expired_outbox_events_are_cancelled_before_sending() -> None:
    event = ClaimedNotification(
        event_id=uuid4(),
        recipient_id=uuid4(),
        chat_id=123,
        event_type="DEAL",
        payload={"expires_at": "2026-12-11T23:59:00+00:00"},
        timezone_name="UTC",
        attempt_count=1,
    )
    assert _event_expired(event, NOW)
    assert not _event_expired(replace(event, payload={"expires_at": "unknown"}), NOW)


def test_compose_and_example_keep_database_password_aligned() -> None:
    from pathlib import Path

    example = Path(".env.example").read_text()
    compose = Path("docker-compose.yml").read_text()
    assert "POSTGRES_PASSWORD=change-me-local-only" in example
    assert "gamebot:change-me-local-only@localhost" in example
    assert "POSTGRES_PASSWORD: ${POSTGRES_PASSWORD" in compose
    assert "@db:5432/gamebot" in compose
