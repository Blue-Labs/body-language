"""Store manufacturer-processed oxygen interval bounds alongside average SpO2."""

from alembic import op

revision = "0015_oxygen_intervals"
down_revision = "0014_meal_glycemic_guidance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE telemetry_vitals ADD COLUMN oxygen_interval JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE telemetry_vitals DROP COLUMN oxygen_interval")
