"""digest recipient verification (#335)

A member's digest now reaches only their own account email plus addresses
that confirmed through a signed link. This table records, per user, which
addresses confirmed and when a confirmation email was last sent (at most one
per address per day). Admins are exempt.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-24
"""
from alembic import op

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE digest_recipients (
            user_id      UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            email        TEXT NOT NULL,
            verified_at  TIMESTAMPTZ,
            last_sent_at TIMESTAMPTZ,
            PRIMARY KEY (user_id, email)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS digest_recipients")
