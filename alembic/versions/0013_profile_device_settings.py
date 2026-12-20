"""Per-person Dexcom, watch, scale, and timezone settings.

Revision ID: 0013_profile_device_settings
Revises: 0012_gemini_api_key
Create Date: 2026-12-20 03:25:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013_profile_device_settings"
down_revision: str | Sequence[str] | None = "0012_gemini_api_key"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS profile_device_settings (
            user_id UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            dexcom_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            dexcom_region VARCHAR(8) NOT NULL DEFAULT 'us',
            watch_mac VARCHAR(32) NOT NULL DEFAULT '',
            scale_mac VARCHAR(32) NOT NULL DEFAULT '',
            timezone VARCHAR(64) NOT NULL DEFAULT 'America/New_York',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS profile_device_settings;")
