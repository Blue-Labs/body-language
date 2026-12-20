"""Heart-rate, SpO2, and body-fat chart tunables.

Revision ID: 0009_vital_ranges
Revises: 0008_glucose_chart
Create Date: 2026-11-11 06:40:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009_vital_ranges"
down_revision: str | Sequence[str] | None = "0008_glucose_chart"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO tunables (key, category, value, value_type, description) VALUES
            ('vitals.sample_interval_minutes', 'vitals', '5'::jsonb, 'int', 'Minutes per heart-rate and SpO2 chart dot'),
            ('vitals.chart_hours', 'vitals', '24'::jsonb, 'int', 'Hours of heart-rate and SpO2 history drawn on the charts'),
            ('heart_rate.chart_floor_bpm', 'vitals', '40'::jsonb, 'int', 'Bottom score of the heart-rate chart, bpm'),
            ('heart_rate.chart_ceiling_bpm', 'vitals', '200'::jsonb, 'int', 'Ceiling score of the heart-rate chart, bpm'),
            ('heart_rate.adult_low_bpm', 'vitals', '60'::jsonb, 'int', 'Resting heart-rate low for ages 12 and older, bpm'),
            ('heart_rate.adult_high_bpm', 'vitals', '100'::jsonb, 'int', 'Resting heart-rate high for ages 12 and older, bpm'),
            ('spo2.chart_floor_pct', 'vitals', '70'::jsonb, 'int', 'Bottom score of the SpO2 chart, percent'),
            ('spo2.chart_ceiling_pct', 'vitals', '100'::jsonb, 'int', 'Ceiling score of the SpO2 chart, percent'),
            ('spo2.normal_low_pct', 'vitals', '95'::jsonb, 'int', 'Normal SpO2 low, percent'),
            ('spo2.normal_high_pct', 'vitals', '100'::jsonb, 'int', 'Normal SpO2 high, percent'),
            ('spo2.low_pct', 'vitals', '90'::jsonb, 'int', 'SpO2 below this percent is hypoxemia'),
            ('body_fat.chart_floor_pct', 'vitals', '0'::jsonb, 'float', 'Bottom score of the body-fat chart, percent'),
            ('body_fat.chart_ceiling_pct', 'vitals', '60'::jsonb, 'float', 'Ceiling score of the body-fat chart, percent'),
            ('body_fat.chart_days', 'vitals', '90'::jsonb, 'int', 'Days of body-fat history drawn on the chart'),
            ('body_fat.sample_interval_minutes', 'vitals', '1'::jsonb, 'int', 'Minutes per body-fat chart dot')
        ON CONFLICT (key) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM tunables
        WHERE key IN (
            'vitals.sample_interval_minutes',
            'vitals.chart_hours',
            'heart_rate.chart_floor_bpm',
            'heart_rate.chart_ceiling_bpm',
            'heart_rate.adult_low_bpm',
            'heart_rate.adult_high_bpm',
            'spo2.chart_floor_pct',
            'spo2.chart_ceiling_pct',
            'spo2.normal_low_pct',
            'spo2.normal_high_pct',
            'spo2.low_pct',
            'body_fat.chart_floor_pct',
            'body_fat.chart_ceiling_pct',
            'body_fat.chart_days',
            'body_fat.sample_interval_minutes'
        );
        """
    )
