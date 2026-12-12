"""Establish the initial migration baseline; core tables follow in Phase 1."""

from collections.abc import Sequence

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the schema version table as the initial empty baseline."""


def downgrade() -> None:
    """Nothing to remove before application entities are introduced."""
