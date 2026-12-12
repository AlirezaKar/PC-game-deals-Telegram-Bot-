"""Track canonical offers, campaigns, and each source's destination URL."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_offer_campaigns"
down_revision: str | None = "0002_core_entities"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add active campaign identity and preserve URL provenance per observation."""

    op.add_column(
        "deals",
        sa.Column("campaign_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE deals SET campaign_started_at = "
        "COALESCE(last_price_change_at, first_seen_at, now())"
    )
    op.alter_column(
        "deals",
        "campaign_started_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    )
    op.add_column("price_observations", sa.Column("deal_url", sa.Text(), nullable=True))
    op.execute(
        """UPDATE price_observations AS observation
           SET deal_url = deal.deal_url
           FROM deals AS deal
           WHERE observation.deal_id = deal.id AND observation.deal_url IS NULL"""
    )
    op.create_unique_constraint(
        "uq_deals_canonical_offer",
        "deals",
        ["game_id", "store_id", "region", "currency"],
    )


def downgrade() -> None:
    """Remove the Phase 4 offer identity additions."""

    op.drop_constraint("uq_deals_canonical_offer", "deals", type_="unique")
    op.drop_column("price_observations", "deal_url")
    op.drop_column("deals", "campaign_started_at")
