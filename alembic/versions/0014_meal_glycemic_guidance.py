"""Persist AI meal glycemic load, ingest order, and elevation duration.

Revision ID: 0014_meal_glycemic_guidance
Revises: 0013_profile_device_settings
Create Date: 2026-12-22 16:30:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014_meal_glycemic_guidance"
down_revision: str | Sequence[str] | None = "0013_profile_device_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE meals
            ADD COLUMN IF NOT EXISTS glycemic_guidance JSONB NOT NULL DEFAULT '{}'::jsonb;
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE meals DROP COLUMN IF EXISTS glycemic_guidance;")
