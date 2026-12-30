"""snoozed reminders and cycle end date"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("snooze_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("cycles", sa.Column("ended", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("cycles", "ended")
    op.drop_column("users", "snooze_until")
