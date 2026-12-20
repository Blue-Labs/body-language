"""Use the BlueZ default controller for the Ablegrid scanner.

Revision ID: 0004_ble_adapter_default
Revises: 0003_ble_adapter
Create Date: 2026-11-11 01:45:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_ble_adapter_default"
down_revision: str | Sequence[str] | None = "0003_ble_adapter"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE tunables
        SET value = '""'::jsonb,
            description = 'BlueZ adapter name for the Ablegrid scanner. Empty uses the default controller, which on scott is the Realtek Bluetooth 5.4 dongle.'
        WHERE key = 'ble.adapter';
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE tunables
        SET value = '"hci1"'::jsonb,
            description = 'BlueZ adapter for the Ablegrid scale scanner. hci1 is the Realtek Bluetooth 5.4 dongle on scott.'
        WHERE key = 'ble.adapter';
        """
    )
