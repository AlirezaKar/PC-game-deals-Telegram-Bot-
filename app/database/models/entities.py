"""SQLAlchemy persistence models for canonical entities and observed offers."""

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.domain.enums import (
    NotificationStatus,
    PromotionType,
    ProviderSyncStatus,
    VerificationStatus,
)


def enum_column(enum_class: type[Enum], name: str) -> SAEnum:
    """Use portable strings plus named DB checks rather than PG enum types."""

    return SAEnum(
        enum_class,
        name=name,
        native_enum=False,
        create_constraint=True,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
        length=max(len(member.value) for member in enum_class),
    )


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Game(TimestampMixin, Base):
    __tablename__ = "games"
    __table_args__ = (Index("ix_games_normalized_title", "normalized_title"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    release_date: Mapped[date | None] = mapped_column(Date)
    cover_image_url: Mapped[str | None] = mapped_column(Text)
    is_adult: Mapped[bool | None] = mapped_column(Boolean)


class ExternalGameID(Base):
    __tablename__ = "external_game_ids"
    __table_args__ = (
        UniqueConstraint("provider", "external_id", name="uq_external_game_provider_id"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_external_game_confidence"),
        Index("ix_external_game_game_id", "game_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    game_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("games.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    external_url: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False, default=Decimal("1"))
    match_method: Mapped[str | None] = mapped_column(String(80))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Store(TimestampMixin, Base):
    __tablename__ = "stores"
    __table_args__ = (UniqueConstraint("canonical_key", name="uq_stores_canonical_key"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    canonical_key: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    website_url: Mapped[str | None] = mapped_column(Text)
    logo_url: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


class ExternalStoreID(Base):
    __tablename__ = "external_store_ids"
    __table_args__ = (
        UniqueConstraint(
            "provider", "external_store_id", "country", name="uq_external_store_provider_id_country"
        ),
        Index("ix_external_store_store_id", "store_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("stores.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    external_store_id: Mapped[str] = mapped_column(String(255), nullable=False)
    country: Mapped[str] = mapped_column(String(2), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("telegram_user_id", name="uq_users_telegram_user_id"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    username: Mapped[str | None] = mapped_column(String(255))
    display_name: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    last_interaction_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    preferences: Mapped["UserPreference | None"] = relationship(
        back_populates="user", cascade="all, delete-orphan", uselist=False
    )


class UserPreference(TimestampMixin, Base):
    __tablename__ = "user_preferences"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_user_preferences_user_id"),
        CheckConstraint(
            "minimum_discount_percent >= 0 AND minimum_discount_percent <= 100",
            name="ck_user_preferences_discount_percent",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    region: Mapped[str] = mapped_column(
        String(2), nullable=False, default="US", server_default="US"
    )
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="USD", server_default="USD"
    )
    minimum_discount_percent: Mapped[int] = mapped_column(
        Integer, nullable=False, default=75, server_default="75"
    )
    notify_major_deals: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    notify_free_to_keep: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    notify_free_weekends: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    notify_historical_lows: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    notify_permanent_free: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    notify_mature_games: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    minimum_review_count: Mapped[int | None] = mapped_column(Integer)
    preferred_timezone: Mapped[str] = mapped_column(
        String(80), nullable=False, default="UTC", server_default="UTC"
    )
    notifications_paused: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    user: Mapped[User] = relationship(back_populates="preferences")


class UserStorePreference(Base):
    __tablename__ = "user_store_preferences"
    __table_args__ = (
        UniqueConstraint("user_id", "store_id", name="uq_user_store_preferences_user_store"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    store_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("stores.id", ondelete="CASCADE"), nullable=False
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


class Deal(TimestampMixin, Base):
    __tablename__ = "deals"
    __table_args__ = (
        UniqueConstraint(
            "game_id", "store_id", "region", "currency", name="uq_deals_canonical_offer"
        ),
        Index("ix_deals_game_store_region", "game_id", "store_id", "region"),
        Index("ix_deals_active_discount", "is_active", "discount_percent"),
        Index("ix_deals_last_seen_at", "last_seen_at"),
        CheckConstraint("original_price >= 0", name="ck_deals_original_price_nonnegative"),
        CheckConstraint("current_price >= 0", name="ck_deals_current_price_nonnegative"),
        CheckConstraint(
            "discount_percent >= 0 AND discount_percent <= 100", name="ck_deals_discount_percent"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    game_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("games.id"), nullable=False
    )
    store_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("stores.id"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    provider_deal_id: Mapped[str | None] = mapped_column(String(255))
    deal_url: Mapped[str] = mapped_column(Text, nullable=False)
    original_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    current_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    discount_percent: Mapped[int] = mapped_column(Integer, nullable=False)
    region: Mapped[str] = mapped_column(String(2), nullable=False)
    is_region_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    campaign_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_price_change_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PriceObservation(Base):
    __tablename__ = "price_observations"
    __table_args__ = (
        Index("ix_price_observations_game_store_observed", "game_id", "store_id", "observed_at"),
        Index("ix_price_observations_store_observed", "store_id", "observed_at"),
        Index("ix_price_observations_observed", "observed_at"),
        CheckConstraint(
            "original_price >= 0", name="ck_price_observations_original_price_nonnegative"
        ),
        CheckConstraint(
            "current_price >= 0", name="ck_price_observations_current_price_nonnegative"
        ),
        CheckConstraint(
            "discount_percent >= 0 AND discount_percent <= 100",
            name="ck_price_observations_discount_percent",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    game_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("games.id"), nullable=False
    )
    store_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("stores.id"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    deal_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("deals.id", ondelete="SET NULL")
    )
    deal_url: Mapped[str | None] = mapped_column(Text)
    region: Mapped[str] = mapped_column(String(2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    original_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    current_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    discount_percent: Mapped[int] = mapped_column(Integer, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
    source_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_region_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    raw_reference: Mapped[str | None] = mapped_column(String(255))


class Promotion(TimestampMixin, Base):
    __tablename__ = "promotions"
    __table_args__ = (
        UniqueConstraint(
            "provider", "provider_promotion_id", name="uq_promotions_provider_external_id"
        ),
        Index("ix_promotions_active_type_ends", "is_active", "promotion_type", "ends_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    game_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("games.id", ondelete="SET NULL")
    )
    store_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("stores.id", ondelete="SET NULL")
    )
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    provider_promotion_id: Mapped[str] = mapped_column(String(255), nullable=False)
    promotion_type: Mapped[PromotionType] = mapped_column(
        enum_column(PromotionType, "promotion_type"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    claim_url: Mapped[str] = mapped_column(Text, nullable=False)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    region: Mapped[str | None] = mapped_column(String(2))
    is_region_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    entitlement_type: Mapped[str | None] = mapped_column(String(100))
    verification_status: Mapped[VerificationStatus] = mapped_column(
        enum_column(VerificationStatus, "verification_status"),
        nullable=False,
        default=VerificationStatus.UNVERIFIED,
        server_default=VerificationStatus.UNVERIFIED.value,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class NotificationEvent(Base):
    __tablename__ = "notification_events"
    __table_args__ = (
        UniqueConstraint(
            "recipient_id", "event_fingerprint", name="uq_notification_recipient_fingerprint"
        ),
        Index("ix_notification_events_status_next_attempt", "status", "next_attempt_at"),
        CheckConstraint("attempt_count >= 0", name="ck_notification_attempt_count_nonnegative"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    recipient_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    deal_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("deals.id", ondelete="SET NULL")
    )
    promotion_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("promotions.id", ondelete="SET NULL")
    )
    event_fingerprint: Mapped[str] = mapped_column(String(255), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[NotificationStatus] = mapped_column(
        enum_column(NotificationStatus, "notification_status"),
        nullable=False,
        default=NotificationStatus.PENDING,
        server_default=NotificationStatus.PENDING.value,
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger)
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processing_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WishlistItem(Base):
    __tablename__ = "wishlist_items"
    __table_args__ = (
        UniqueConstraint("user_id", "game_id", name="uq_wishlist_user_game"),
        CheckConstraint(
            "minimum_discount_override IS NULL OR "
            "(minimum_discount_override >= 0 AND minimum_discount_override <= 100)",
            name="ck_wishlist_minimum_discount",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    game_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("games.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    notify_on_any_qualifying_deal: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    minimum_discount_override: Mapped[int | None] = mapped_column(Integer)


class ProviderSync(Base):
    __tablename__ = "provider_syncs"
    __table_args__ = (
        Index("ix_provider_syncs_provider_job_started", "provider", "job_name", "started_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    job_name: Mapped[str] = mapped_column(String(120), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[ProviderSyncStatus] = mapped_column(
        enum_column(ProviderSyncStatus, "provider_sync_status"),
        nullable=False,
        default=ProviderSyncStatus.RUNNING,
        server_default=ProviderSyncStatus.RUNNING.value,
    )
    records_fetched: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    records_created: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    records_updated: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    records_rejected: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_summary: Mapped[str | None] = mapped_column(Text)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProviderState(Base):
    __tablename__ = "provider_states"
    __table_args__ = (
        UniqueConstraint("provider", "job_name", name="uq_provider_states_provider_job"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    job_name: Mapped[str] = mapped_column(String(120), nullable=False)
    cursor_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    rate_limited_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
