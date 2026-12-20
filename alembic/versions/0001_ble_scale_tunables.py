"""Add Ablegrid FI2016LB BLE scale scanner runtime tunables.

Revision ID: 0001_ble_scale_tunables
Revises: None
Create Date: 2026-11-02 19:45:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_ble_scale_tunables"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO tunables (key, category, value, value_type, description) VALUES
            ('ble.scale_enabled', 'ble', 'true'::jsonb, 'bool', 'Enable background Bleak BLE scanner for Ablegrid FI2016LB scale'),
            ('ble.scale_target_mac', 'ble', '""'::jsonb, 'string', 'Optional MAC address filter for Ablegrid FI2016LB scale'),
            ('ble.scale_rssi_min_dbm', 'ble', '-90'::jsonb, 'int', 'Minimum BLE RSSI threshold (dBm) for Ablegrid scale advertisements'),
            ('ble.scale_debounce_seconds', 'ble', '30'::jsonb, 'int', 'Cooldown window in seconds after locking a stabilized scale weigh-in')
        ON CONFLICT (key) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM tunables
        WHERE key IN (
            'ble.scale_enabled',
            'ble.scale_target_mac',
            'ble.scale_rssi_min_dbm',
            'ble.scale_debounce_seconds'
        );
        """
    )
