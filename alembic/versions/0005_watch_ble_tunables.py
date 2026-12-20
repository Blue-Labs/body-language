"""Galaxy Watch 9 BLE heart-rate source tunables.

Revision ID: 0005_watch_ble
Revises: 0004_ble_adapter_default
Create Date: 2026-11-11 03:20:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_watch_ble"
down_revision: str | Sequence[str] | None = "0004_ble_adapter_default"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO tunables (key, category, value, value_type, description) VALUES
            ('ble.watch_enabled', 'ble', 'true'::jsonb, 'bool', 'Connect to the Galaxy Watch 9 and read the standard heart-rate service'),
            ('ble.watch_target_mac', 'ble', '"66:C3:D3:F6:B4:EA"'::jsonb, 'string', 'Galaxy Watch 9 public address seen as Galaxy Watch9 (H0KF)')
        ON CONFLICT (key) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM tunables
        WHERE key IN ('ble.watch_enabled', 'ble.watch_target_mac');
        """
    )
