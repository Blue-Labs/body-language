"""Keep the saved meal photo so glucose drill-down windows can show the plate.

Revision ID: 0017_meal_photos
Revises: 0016_samsung_oxygen_changes
Create Date: 2026-12-23 12:30:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0017_meal_photos"
down_revision: str | Sequence[str] | None = "0016_samsung_oxygen_changes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE meals ADD COLUMN IF NOT EXISTS image_bytes BYTEA;")
    op.execute("ALTER TABLE meals ADD COLUMN IF NOT EXISTS image_mime VARCHAR(64);")


def downgrade() -> None:
    op.execute("ALTER TABLE meals DROP COLUMN IF EXISTS image_mime;")
    op.execute("ALTER TABLE meals DROP COLUMN IF EXISTS image_bytes;")
