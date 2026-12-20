"""Pin the Ablegrid scale scanner to a BlueZ adapter.

Revision ID: 0003_ble_adapter
Revises: 0002_tunables_notify_version
Create Date: 2026-11-11 01:35:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_ble_adapter"
down_revision: str | Sequence[str] | None = "0002_tunables_notify_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO tunables (key, category, value, value_type, description) VALUES
            ('ble.adapter', 'ble', '""'::jsonb, 'string', 'BlueZ adapter name for the Ablegrid scanner. Empty uses the default controller, which on scott is the Realtek Bluetooth 5.4 dongle.')
        ON CONFLICT (key) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM tunables
        WHERE key = 'ble.adapter';
        """
    )
