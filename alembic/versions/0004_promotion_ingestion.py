"""Add idempotent promotion identity and region evidence.

Revision ID: 0004_promotion_ingestion
Revises: 0003_offer_campaigns
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_promotion_ingestion"
down_revision: str | None = "0003_offer_campaigns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("promotions", sa.Column("region", sa.String(length=2), nullable=True))
    op.add_column(
        "promotions",
        sa.Column(
            "is_region_verified",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.create_unique_constraint(
        "uq_promotions_provider_external_id",
        "promotions",
        ["provider", "provider_promotion_id"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_promotions_provider_external_id", "promotions", type_="unique")
    op.drop_column("promotions", "is_region_verified")
    op.drop_column("promotions", "region")
