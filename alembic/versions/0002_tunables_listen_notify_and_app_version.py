"""Add app.version tunable and PostgreSQL LISTEN/NOTIFY trigger on tunables table.

Revision ID: 0002_tunables_notify_version
Revises: 0001_ble_scale_tunables
Create Date: 2026-11-02 20:18:00+00:00
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from body_language import __version__

revision: str = "0002_tunables_notify_version"
down_revision: str | Sequence[str] | None = "0001_ble_scale_tunables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    version_json = json.dumps(__version__)
    op.execute(
        sa.text(
            """
            INSERT INTO tunables (key, category, value, value_type, description)
            VALUES ('app.version', 'system', CAST(:ver AS jsonb), 'string', 'Running Body Language application version')
            ON CONFLICT (key) DO UPDATE
                SET value = EXCLUDED.value,
                    updated_at = NOW()
            """
        ).bindparams(ver=version_json)
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION notify_tunable_change() RETURNS trigger AS $$
        BEGIN
            PERFORM pg_notify('tunables_updated', row_to_json(NEW)::text);
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute("DROP TRIGGER IF EXISTS trg_tunables_notify ON tunables")
    op.execute(
        """
        CREATE TRIGGER trg_tunables_notify
        AFTER INSERT OR UPDATE ON tunables
        FOR EACH ROW EXECUTE FUNCTION notify_tunable_change()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_tunables_notify ON tunables")
    op.execute("DROP FUNCTION IF EXISTS notify_tunable_change()")
    op.execute("DELETE FROM tunables WHERE key = 'app.version'")
