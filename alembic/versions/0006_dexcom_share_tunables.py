"""Dexcom Share glucose poller tunables.

Revision ID: 0006_dexcom_share
Revises: 0005_watch_ble
Create Date: 2026-11-11 04:35:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006_dexcom_share"
down_revision: str | Sequence[str] | None = "0005_watch_ble"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO tunables (key, category, value, value_type, description) VALUES
            ('dexcom.enabled', 'ingestion', 'true'::jsonb, 'bool', 'Poll Dexcom Share for the G7 glucose reading'),
            ('dexcom.poll_seconds', 'ingestion', '300'::jsonb, 'int', 'Seconds between Dexcom Share polls'),
            ('dexcom.region', 'ingestion', '"us"'::jsonb, 'string', 'Dexcom Share region: us, ous, or jp')
        ON CONFLICT (key) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM tunables
        WHERE key IN ('dexcom.enabled', 'dexcom.poll_seconds', 'dexcom.region');
        """
    )
