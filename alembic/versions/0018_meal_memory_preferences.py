"""Add per-user meal memory window and nutrition reference standard preferences.

Revision ID: 0018_meal_memory_preferences
Revises: 0017_meal_photos
Create Date: 2026-12-23 13:00:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0018_meal_memory_preferences"
down_revision: str | Sequence[str] | None = "0017_meal_photos"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE users
            ADD COLUMN IF NOT EXISTS meal_memory_days INTEGER NOT NULL DEFAULT 14;
        """
    )
    op.execute(
        """
        ALTER TABLE users
            ADD COLUMN IF NOT EXISTS nutrition_standard VARCHAR(16) NOT NULL DEFAULT 'auto';
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS nutrition_standard;")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS meal_memory_days;")
