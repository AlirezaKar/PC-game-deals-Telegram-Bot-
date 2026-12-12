"""Model metadata tests that do not require a running PostgreSQL server."""

from decimal import Decimal

import pytest
from sqlalchemy import Numeric
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.database.base import Base
from app.database.models import (
    Deal,
    NotificationEvent,
    Promotion,
    Store,
    User,
    UserPreference,
)
from app.domain.entities import Money
from app.domain.enums import NotificationStatus, PromotionType, VerificationStatus


def test_all_core_tables_are_registered() -> None:
    expected = {
        "games",
        "external_game_ids",
        "stores",
        "external_store_ids",
        "users",
        "user_preferences",
        "user_store_preferences",
        "deals",
        "price_observations",
        "promotions",
        "notification_events",
        "wishlist_items",
        "provider_syncs",
        "provider_states",
    }
    assert expected == set(Base.metadata.tables)


def test_monetary_model_uses_numeric_not_float() -> None:
    assert isinstance(Deal.__table__.c.current_price.type, Numeric)
    assert Deal.__table__.c.current_price.type.precision == 12


def test_core_entities_compile_for_postgresql() -> None:
    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))
        assert f"CREATE TABLE {table.name}" in ddl


def test_enum_values_are_stable_domain_strings() -> None:
    assert PromotionType.FREE_TO_KEEP.value == "FREE_TO_KEEP"
    assert VerificationStatus.UNVERIFIED.value == "UNVERIFIED"
    assert NotificationStatus.PENDING.value == "PENDING"


def test_money_validates_and_normalizes_currency() -> None:
    assert Money(Decimal("1.25"), "usd").currency == "USD"
    with pytest.raises(ValueError):
        Money(Decimal("NaN"), "USD")


def test_preferences_default_discount_threshold_and_notifications() -> None:
    assert UserPreference.__table__.c.minimum_discount_percent.default.arg == 75
    assert UserPreference.__table__.c.notify_free_to_keep.default.arg is True
    assert UserPreference.__table__.c.notify_permanent_free.default.arg is False


def test_notification_fingerprint_is_unique_per_recipient() -> None:
    constraints = {constraint.name for constraint in NotificationEvent.__table__.constraints}
    assert "uq_notification_recipient_fingerprint" in constraints


def test_foreign_key_targets_exist() -> None:
    assert Deal.__table__.c.game_id.foreign_keys.pop().target_fullname == "games.id"
    assert Store.__tablename__ == "stores"
    assert User.__tablename__ == "users"
    assert Promotion.__tablename__ == "promotions"


@pytest.mark.asyncio
async def test_deal_repository_filters_unverified_and_below_threshold_offers() -> None:
    from app.database.repositories.offers import DealRepository

    class FakeSession:
        statement = None

        async def scalars(self, statement):
            self.statement = statement
            return ["qualifying-deal"]

    session = FakeSession()
    result = await DealRepository(session).list_qualifying(
        region="US", currency="USD", minimum_discount_percent=75
    )
    sql = str(session.statement.compile(dialect=postgresql.dialect()))
    assert result == ["qualifying-deal"]
    assert "is_region_verified IS true" in sql
    assert "discount_percent >=" in sql
    assert "current_price <" in sql


@pytest.mark.asyncio
async def test_promotion_repository_excludes_unverified_by_default() -> None:
    from app.database.repositories.offers import PromotionRepository

    class FakeSession:
        statement = None

        async def scalars(self, statement):
            self.statement = statement
            return []

    session = FakeSession()
    await PromotionRepository(session).list_active(PromotionType.FREE_TO_KEEP)
    sql = str(session.statement.compile(dialect=postgresql.dialect()))
    assert "verification_status IN" in sql
    assert "UNVERIFIED" not in sql
