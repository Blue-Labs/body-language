"""Global write-only Gemini API key tunable for the meal logger.

Revision ID: 0012_gemini_api_key
Revises: 0011_personal_access_tokens
Create Date: 2026-12-20 02:55:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012_gemini_api_key"
down_revision: str | Sequence[str] | None = "0011_personal_access_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO tunables (key, category, value, value_type, description) VALUES
            ('ai.gemini_api_key', 'ai', '""'::jsonb, 'string', 'Write-only Gemini API key for the meal logger. The stored value is never displayed.')
        ON CONFLICT (key) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM tunables WHERE key = 'ai.gemini_api_key'")
