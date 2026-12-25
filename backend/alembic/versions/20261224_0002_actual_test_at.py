"""Store the first actual test handoff on the local requirement."""

import sqlalchemy as sa

from alembic import op

revision = "20261224_0002"
down_revision = "20261218_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("requirements", sa.Column("actual_test_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("requirements", "actual_test_at")
