"""Local timezone for day-boundary telemetry such as steps.

Revision ID: 0007_profile_timezone
Revises: 0006_dexcom_share
Create Date: 2026-11-11 05:20:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_profile_timezone"
down_revision: str | Sequence[str] | None = "0006_dexcom_share"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO tunables (key, category, value, value_type, description) VALUES
            ('profile.timezone', 'profile', '"America/New_York"'::jsonb, 'string', 'Local timezone used for day boundaries such as the step counter')
        ON CONFLICT (key) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM tunables
        WHERE key = 'profile.timezone';
        """
    )
