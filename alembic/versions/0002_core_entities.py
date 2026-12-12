"""Create canonical game, offer, user, and provider persistence tables."""

# Static SQL is emitted by SQLAlchemy's PostgreSQL DDL compiler.
# ruff: noqa: E501

from collections.abc import Sequence

from alembic import op

revision: str = "0002_core_entities"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the Phase 1 persistence schema for PostgreSQL."""

    op.execute("""CREATE TABLE games (
	id UUID NOT NULL,
	title VARCHAR(500) NOT NULL,
	normalized_title VARCHAR(500) NOT NULL,
	description TEXT,
	release_date DATE,
	cover_image_url TEXT,
	is_adult BOOLEAN,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)""")

    op.execute("""CREATE INDEX ix_games_normalized_title ON games (normalized_title)""")

    op.execute("""CREATE TABLE provider_states (
	id UUID NOT NULL,
	provider VARCHAR(80) NOT NULL,
	job_name VARCHAR(120) NOT NULL,
	cursor_json JSON,
	last_success_at TIMESTAMP WITH TIME ZONE,
	last_attempt_at TIMESTAMP WITH TIME ZONE,
	last_error_at TIMESTAMP WITH TIME ZONE,
	consecutive_failures INTEGER DEFAULT '0' NOT NULL,
	rate_limited_until TIMESTAMP WITH TIME ZONE,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_provider_states_provider_job UNIQUE (provider, job_name)
)""")

    op.execute("""CREATE TABLE provider_syncs (
	id UUID NOT NULL,
	provider VARCHAR(80) NOT NULL,
	job_name VARCHAR(120) NOT NULL,
	started_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	finished_at TIMESTAMP WITH TIME ZONE,
	status VARCHAR(9) DEFAULT 'RUNNING' NOT NULL,
	records_fetched INTEGER DEFAULT '0' NOT NULL,
	records_created INTEGER DEFAULT '0' NOT NULL,
	records_updated INTEGER DEFAULT '0' NOT NULL,
	records_rejected INTEGER DEFAULT '0' NOT NULL,
	error_code VARCHAR(100),
	error_summary TEXT,
	next_run_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT provider_sync_status CHECK (status IN ('RUNNING', 'SUCCEEDED', 'PARTIAL', 'FAILED'))
)""")

    op.execute(
        """CREATE INDEX ix_provider_syncs_provider_job_started ON provider_syncs (provider, job_name, started_at)"""
    )

    op.execute("""CREATE TABLE stores (
	id UUID NOT NULL,
	canonical_key VARCHAR(120) NOT NULL,
	name VARCHAR(255) NOT NULL,
	website_url TEXT,
	logo_url TEXT,
	is_active BOOLEAN DEFAULT 'true' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_stores_canonical_key UNIQUE (canonical_key)
)""")

    op.execute("""CREATE TABLE users (
	id UUID NOT NULL,
	telegram_user_id BIGINT NOT NULL,
	telegram_chat_id BIGINT NOT NULL,
	username VARCHAR(255),
	display_name VARCHAR(255),
	is_active BOOLEAN DEFAULT 'true' NOT NULL,
	last_interaction_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_users_telegram_user_id UNIQUE (telegram_user_id)
)""")

    op.execute("""CREATE TABLE deals (
	id UUID NOT NULL,
	game_id UUID NOT NULL,
	store_id UUID NOT NULL,
	provider VARCHAR(80) NOT NULL,
	provider_deal_id VARCHAR(255),
	deal_url TEXT NOT NULL,
	original_price NUMERIC(12, 2) NOT NULL,
	current_price NUMERIC(12, 2) NOT NULL,
	currency VARCHAR(3) NOT NULL,
	discount_percent INTEGER NOT NULL,
	region VARCHAR(2) NOT NULL,
	is_region_verified BOOLEAN DEFAULT 'true' NOT NULL,
	is_active BOOLEAN DEFAULT 'true' NOT NULL,
	first_seen_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	last_seen_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE,
	last_price_change_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT ck_deals_original_price_nonnegative CHECK (original_price >= 0),
	CONSTRAINT ck_deals_current_price_nonnegative CHECK (current_price >= 0),
	CONSTRAINT ck_deals_discount_percent CHECK (discount_percent >= 0 AND discount_percent <= 100),
	FOREIGN KEY(game_id) REFERENCES games (id),
	FOREIGN KEY(store_id) REFERENCES stores (id)
)""")

    op.execute("""CREATE INDEX ix_deals_active_discount ON deals (is_active, discount_percent)""")

    op.execute("""CREATE INDEX ix_deals_game_store_region ON deals (game_id, store_id, region)""")

    op.execute("""CREATE INDEX ix_deals_last_seen_at ON deals (last_seen_at)""")

    op.execute("""CREATE TABLE external_game_ids (
	id UUID NOT NULL,
	game_id UUID NOT NULL,
	provider VARCHAR(80) NOT NULL,
	external_id VARCHAR(255) NOT NULL,
	external_url TEXT,
	confidence NUMERIC(4, 3) NOT NULL,
	match_method VARCHAR(80),
	verified_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_external_game_provider_id UNIQUE (provider, external_id),
	CONSTRAINT ck_external_game_confidence CHECK (confidence >= 0 AND confidence <= 1),
	FOREIGN KEY(game_id) REFERENCES games (id) ON DELETE CASCADE
)""")

    op.execute("""CREATE INDEX ix_external_game_game_id ON external_game_ids (game_id)""")

    op.execute("""CREATE TABLE external_store_ids (
	id UUID NOT NULL,
	store_id UUID NOT NULL,
	provider VARCHAR(80) NOT NULL,
	external_store_id VARCHAR(255) NOT NULL,
	country VARCHAR(2) NOT NULL,
	is_active BOOLEAN DEFAULT 'true' NOT NULL,
	last_synced_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT uq_external_store_provider_id_country UNIQUE (provider, external_store_id, country),
	FOREIGN KEY(store_id) REFERENCES stores (id) ON DELETE CASCADE
)""")

    op.execute("""CREATE INDEX ix_external_store_store_id ON external_store_ids (store_id)""")

    op.execute("""CREATE TABLE promotions (
	id UUID NOT NULL,
	game_id UUID,
	store_id UUID,
	provider VARCHAR(80) NOT NULL,
	provider_promotion_id VARCHAR(255) NOT NULL,
	promotion_type VARCHAR(14) NOT NULL,
	title VARCHAR(500) NOT NULL,
	description TEXT,
	claim_url TEXT NOT NULL,
	starts_at TIMESTAMP WITH TIME ZONE,
	ends_at TIMESTAMP WITH TIME ZONE,
	entitlement_type VARCHAR(100),
	verification_status VARCHAR(17) DEFAULT 'UNVERIFIED' NOT NULL,
	is_active BOOLEAN DEFAULT 'true' NOT NULL,
	first_seen_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	last_seen_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(game_id) REFERENCES games (id) ON DELETE SET NULL,
	FOREIGN KEY(store_id) REFERENCES stores (id) ON DELETE SET NULL,
	CONSTRAINT promotion_type CHECK (promotion_type IN ('FREE_TO_KEEP', 'FREE_WEEKEND', 'PERMANENT_FREE', 'FREE_TRIAL', 'OTHER')),
	CONSTRAINT verification_status CHECK (verification_status IN ('VERIFIED', 'PROVIDER_ASSERTED', 'UNVERIFIED', 'REJECTED'))
)""")

    op.execute(
        """CREATE INDEX ix_promotions_active_type_ends ON promotions (is_active, promotion_type, ends_at)"""
    )

    op.execute("""CREATE TABLE user_preferences (
	id UUID NOT NULL,
	user_id UUID NOT NULL,
	region VARCHAR(2) DEFAULT 'US' NOT NULL,
	currency VARCHAR(3) DEFAULT 'USD' NOT NULL,
	minimum_discount_percent INTEGER DEFAULT '75' NOT NULL,
	notify_major_deals BOOLEAN DEFAULT 'true' NOT NULL,
	notify_free_to_keep BOOLEAN DEFAULT 'true' NOT NULL,
	notify_free_weekends BOOLEAN DEFAULT 'true' NOT NULL,
	notify_historical_lows BOOLEAN DEFAULT 'true' NOT NULL,
	notify_permanent_free BOOLEAN DEFAULT 'false' NOT NULL,
	notify_mature_games BOOLEAN DEFAULT 'true' NOT NULL,
	minimum_review_count INTEGER,
	preferred_timezone VARCHAR(80) DEFAULT 'UTC' NOT NULL,
	notifications_paused BOOLEAN DEFAULT 'false' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_user_preferences_user_id UNIQUE (user_id),
	CONSTRAINT ck_user_preferences_discount_percent CHECK (minimum_discount_percent >= 0 AND minimum_discount_percent <= 100),
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
)""")

    op.execute("""CREATE TABLE user_store_preferences (
	id UUID NOT NULL,
	user_id UUID NOT NULL,
	store_id UUID NOT NULL,
	enabled BOOLEAN DEFAULT 'true' NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_user_store_preferences_user_store UNIQUE (user_id, store_id),
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
	FOREIGN KEY(store_id) REFERENCES stores (id) ON DELETE CASCADE
)""")

    op.execute("""CREATE TABLE wishlist_items (
	id UUID NOT NULL,
	user_id UUID NOT NULL,
	game_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	notify_on_any_qualifying_deal BOOLEAN DEFAULT 'true' NOT NULL,
	minimum_discount_override INTEGER,
	PRIMARY KEY (id),
	CONSTRAINT uq_wishlist_user_game UNIQUE (user_id, game_id),
	CONSTRAINT ck_wishlist_minimum_discount CHECK (minimum_discount_override IS NULL OR (minimum_discount_override >= 0 AND minimum_discount_override <= 100)),
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
	FOREIGN KEY(game_id) REFERENCES games (id) ON DELETE CASCADE
)""")

    op.execute("""CREATE TABLE notification_events (
	id UUID NOT NULL,
	recipient_id UUID NOT NULL,
	event_type VARCHAR(80) NOT NULL,
	deal_id UUID,
	promotion_id UUID,
	event_fingerprint VARCHAR(255) NOT NULL,
	payload_json JSON NOT NULL,
	status VARCHAR(10) DEFAULT 'PENDING' NOT NULL,
	attempt_count INTEGER DEFAULT '0' NOT NULL,
	next_attempt_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	sent_at TIMESTAMP WITH TIME ZONE,
	telegram_message_id BIGINT,
	last_error_code VARCHAR(100),
	last_error_at TIMESTAMP WITH TIME ZONE,
	processing_started_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT uq_notification_recipient_fingerprint UNIQUE (recipient_id, event_fingerprint),
	CONSTRAINT ck_notification_attempt_count_nonnegative CHECK (attempt_count >= 0),
	FOREIGN KEY(recipient_id) REFERENCES users (id) ON DELETE CASCADE,
	FOREIGN KEY(deal_id) REFERENCES deals (id) ON DELETE SET NULL,
	FOREIGN KEY(promotion_id) REFERENCES promotions (id) ON DELETE SET NULL,
	CONSTRAINT notification_status CHECK (status IN ('PENDING', 'PROCESSING', 'SENT', 'RETRY', 'FAILED', 'CANCELLED'))
)""")

    op.execute(
        """CREATE INDEX ix_notification_events_status_next_attempt ON notification_events (status, next_attempt_at)"""
    )

    op.execute("""CREATE TABLE price_observations (
	id UUID NOT NULL,
	game_id UUID NOT NULL,
	store_id UUID NOT NULL,
	provider VARCHAR(80) NOT NULL,
	deal_id UUID,
	region VARCHAR(2) NOT NULL,
	currency VARCHAR(3) NOT NULL,
	original_price NUMERIC(12, 2) NOT NULL,
	current_price NUMERIC(12, 2) NOT NULL,
	discount_percent INTEGER NOT NULL,
	observed_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	source_timestamp TIMESTAMP WITH TIME ZONE,
	is_region_verified BOOLEAN DEFAULT 'true' NOT NULL,
	raw_reference VARCHAR(255),
	PRIMARY KEY (id),
	CONSTRAINT ck_price_observations_original_price_nonnegative CHECK (original_price >= 0),
	CONSTRAINT ck_price_observations_current_price_nonnegative CHECK (current_price >= 0),
	CONSTRAINT ck_price_observations_discount_percent CHECK (discount_percent >= 0 AND discount_percent <= 100),
	FOREIGN KEY(game_id) REFERENCES games (id),
	FOREIGN KEY(store_id) REFERENCES stores (id),
	FOREIGN KEY(deal_id) REFERENCES deals (id) ON DELETE SET NULL
)""")

    op.execute(
        """CREATE INDEX ix_price_observations_game_store_observed ON price_observations (game_id, store_id, observed_at)"""
    )

    op.execute(
        """CREATE INDEX ix_price_observations_observed ON price_observations (observed_at)"""
    )

    op.execute(
        """CREATE INDEX ix_price_observations_store_observed ON price_observations (store_id, observed_at)"""
    )


def downgrade() -> None:
    """Drop Phase 1 tables in dependency-safe reverse order."""
    op.drop_table("price_observations")
    op.drop_table("notification_events")
    op.drop_table("wishlist_items")
    op.drop_table("user_store_preferences")
    op.drop_table("user_preferences")
    op.drop_table("promotions")
    op.drop_table("external_store_ids")
    op.drop_table("external_game_ids")
    op.drop_table("deals")
    op.drop_table("users")
    op.drop_table("stores")
    op.drop_table("provider_syncs")
    op.drop_table("provider_states")
    op.drop_table("games")
