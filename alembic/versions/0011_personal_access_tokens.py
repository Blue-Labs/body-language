"""Per-user personal access tokens for widgets and other non-browser clients.

Revision ID: 0011_personal_access_tokens
Revises: 0010_activity_spo2
Create Date: 2026-12-20 02:25:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011_personal_access_tokens"
down_revision: str | Sequence[str] | None = "0010_activity_spo2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS personal_access_tokens (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            label VARCHAR(120) NOT NULL,
            token_prefix VARCHAR(16) NOT NULL,
            token_hash CHAR(64) NOT NULL UNIQUE,
            scopes JSONB NOT NULL DEFAULT '["glucose:read"]'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_used_at TIMESTAMPTZ,
            revoked_at TIMESTAMPTZ
        );
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS personal_access_tokens_user_id_idx
            ON personal_access_tokens (user_id);
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS personal_access_tokens_user_id_idx;")
    op.execute("DROP TABLE IF EXISTS personal_access_tokens;")
