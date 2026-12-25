"""repair stored source configs that the stricter models would reject (#333)

Two validation rules tightened in 2.5.0 could otherwise make an existing row
fail to load, which would break that user's sources page and their runs:

* Findly's ``career_site_url`` must now be http(s). A value without a scheme
  gets ``https://``; any other scheme is replaced by ``https://``.
* A source ``id`` must match ``^[A-Za-z0-9_-]{1,64}$``. A row with any other
  id gets a fresh 12-hex-character one, in the row, in its config, and in
  every job that points at it.

Idempotent. The downgrade is a no-op, since the original values aren't kept.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-24
"""
from alembic import op

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        r"""
        UPDATE sources
        SET config = jsonb_set(
            config, '{career_site_url}',
            to_jsonb('https://' || regexp_replace(
                config->>'career_site_url', '^[A-Za-z][A-Za-z0-9+.-]*:/*', ''
            ))
        )
        WHERE type = 'findly'
          AND config ? 'career_site_url'
          AND config->>'career_site_url' !~* '^https?://'
        """
    )
    op.execute(
        r"""
        DO $$
        DECLARE
            r record;
            fresh text;
        BEGIN
            FOR r IN SELECT id, user_id FROM sources WHERE id !~ '^[A-Za-z0-9_-]{1,64}$' LOOP
                LOOP
                    fresh := substr(md5(random()::text || clock_timestamp()::text || r.id), 1, 12);
                    EXIT WHEN NOT EXISTS (SELECT 1 FROM sources WHERE id = fresh);
                END LOOP;
                UPDATE jobs SET source_id = fresh WHERE user_id = r.user_id AND source_id = r.id;
                UPDATE sources
                SET id = fresh, config = jsonb_set(config, '{id}', to_jsonb(fresh))
                WHERE id = r.id;
            END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    pass
