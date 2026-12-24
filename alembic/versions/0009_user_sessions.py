"""server-side session records, so a session can be revoked (#326)

The session cookie stays a Starlette signed cookie, but it now carries a
random session id that must match a row here. Logging out deletes the row,
so a copied cookie stops working at once instead of living out its 7 days;
"sign out of all other devices" deletes the user's other rows. Cookies
issued before this migration carry no id and are signed out once.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-24
"""
from alembic import op

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE user_sessions (
            id           TEXT PRIMARY KEY,
            user_id      UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute("CREATE INDEX user_sessions_user_id ON user_sessions(user_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS user_sessions")
