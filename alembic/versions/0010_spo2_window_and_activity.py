"""SpO2 chart window and activity-adjusted heart-rate ceilings.

Revision ID: 0010_activity_spo2
Revises: 0009_vital_ranges
Create Date: 2026-11-11 06:55:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010_activity_spo2"
down_revision: str | Sequence[str] | None = "0009_vital_ranges"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO tunables (key, category, value, value_type, description) VALUES
            ('spo2.chart_hours', 'vitals', '168'::jsonb, 'int', 'Hours of SpO2 history drawn on the chart'),
            ('heart_rate.walk_steps_per_min', 'vitals', '40'::jsonb, 'int', 'Step rate that counts as walking and raises the heart-rate ceiling'),
            ('heart_rate.exercise_steps_per_min', 'vitals', '100'::jsonb, 'int', 'Step rate that counts as exercise'),
            ('heart_rate.walk_pct_max', 'vitals', '76'::jsonb, 'int', 'Walking heart-rate ceiling as a percent of max heart rate'),
            ('heart_rate.exercise_pct_max', 'vitals', '90'::jsonb, 'int', 'Exercise heart-rate ceiling as a percent of max heart rate'),
            ('heart_rate.activity_lookback_minutes', 'vitals', '10'::jsonb, 'int', 'Minutes of steps or posture used to explain a heart-rate reading')
        ON CONFLICT (key) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM tunables
        WHERE key IN (
            'spo2.chart_hours',
            'heart_rate.walk_steps_per_min',
            'heart_rate.exercise_steps_per_min',
            'heart_rate.walk_pct_max',
            'heart_rate.exercise_pct_max',
            'heart_rate.activity_lookback_minutes'
        );
        """
    )
