"""Track Samsung oxygen record revisions so corrections and deletions can be replayed safely."""

from alembic import op

revision = "0016_samsung_oxygen_changes"
down_revision = "0015_oxygen_intervals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE samsung_oxygen_revisions (
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            uid VARCHAR(128) NOT NULL,
            changed_at TIMESTAMPTZ NOT NULL,
            deleted BOOLEAN NOT NULL,
            PRIMARY KEY (user_id, uid)
        )
        """
    )
    op.execute("ALTER TABLE telemetry_vitals ADD COLUMN samsung_oxygen_uid VARCHAR(128)")
    op.execute(
        """
        CREATE INDEX ix_telemetry_vitals_samsung_oxygen_uid
        ON telemetry_vitals (user_id, samsung_oxygen_uid)
        WHERE samsung_oxygen_uid IS NOT NULL
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_telemetry_vitals_samsung_oxygen_uid")
    op.execute("ALTER TABLE telemetry_vitals DROP COLUMN samsung_oxygen_uid")
    op.execute("DROP TABLE samsung_oxygen_revisions")
