"""Glucose chart tunables and profile glycemic status.

Revision ID: 0008_glucose_chart
Revises: 0007_profile_timezone
Create Date: 2026-11-11 06:10:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008_glucose_chart"
down_revision: str | Sequence[str] | None = "0007_profile_timezone"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE users
            ADD COLUMN IF NOT EXISTS glycemic_status VARCHAR(16) NOT NULL DEFAULT 'normal';
        """
    )
    op.execute(
        """
        INSERT INTO tunables (key, category, value, value_type, description) VALUES
            ('glucose.chart_floor_mg_dl', 'glucose', '40'::jsonb, 'int', 'Bottom score of the glucose chart, mg/dL'),
            ('glucose.chart_ceiling_mg_dl', 'glucose', '250'::jsonb, 'int', 'Ceiling score of the glucose chart, mg/dL'),
            ('glucose.sample_interval_minutes', 'glucose', '5'::jsonb, 'int', 'One chart dot per this many minutes'),
            ('glucose.chart_hours', 'glucose', '24'::jsonb, 'int', 'Hours of glucose history drawn on the chart'),
            ('glucose.postprandial_window_minutes', 'glucose', '120'::jsonb, 'int', 'Minutes after a meal treated as postprandial'),
            ('glucose.age_reference_years', 'glucose', '40'::jsonb, 'int', 'Age at which the published baseline ranges apply with no shift'),
            ('glucose.fasting_mg_dl_per_decade', 'glucose', '1'::jsonb, 'float', 'Fasting ceiling increase per decade after the reference age'),
            ('glucose.postprandial_mg_dl_per_decade', 'glucose', '5'::jsonb, 'float', 'Postprandial marker increase per decade after the reference age'),
            ('glucose.elderly_age_years', 'glucose', '65'::jsonb, 'int', 'Age when the diabetic fasting floor first rises'),
            ('glucose.elderly_second_step_age_years', 'glucose', '75'::jsonb, 'int', 'Age when the diabetic fasting floor rises a second time'),
            ('glucose.elderly_lower_raise_mg_dl', 'glucose', '10'::jsonb, 'int', 'mg/dL added to the diabetic fasting floor at each older-age step'),
            ('glucose.normal.fasting_low', 'glucose', '70'::jsonb, 'int', 'Normal fasting range low, mg/dL'),
            ('glucose.normal.fasting_high', 'glucose', '99'::jsonb, 'int', 'Normal fasting range high, mg/dL'),
            ('glucose.normal.postprandial_low', 'glucose', '0'::jsonb, 'int', 'Normal postprandial low, mg/dL. 0 means an upper bound only'),
            ('glucose.normal.postprandial_high', 'glucose', '140'::jsonb, 'int', 'Normal postprandial high, mg/dL'),
            ('glucose.prediabetes.fasting_low', 'glucose', '100'::jsonb, 'int', 'Pre-diabetes fasting range low, mg/dL'),
            ('glucose.prediabetes.fasting_high', 'glucose', '125'::jsonb, 'int', 'Pre-diabetes fasting range high, mg/dL'),
            ('glucose.prediabetes.postprandial_low', 'glucose', '140'::jsonb, 'int', 'Pre-diabetes postprandial low, mg/dL. 0 means an upper bound only'),
            ('glucose.prediabetes.postprandial_high', 'glucose', '199'::jsonb, 'int', 'Pre-diabetes postprandial high, mg/dL'),
            ('glucose.diabetic.fasting_low', 'glucose', '80'::jsonb, 'int', 'Diabetic fasting range low, mg/dL'),
            ('glucose.diabetic.fasting_high', 'glucose', '130'::jsonb, 'int', 'Diabetic fasting range high, mg/dL'),
            ('glucose.diabetic.postprandial_low', 'glucose', '0'::jsonb, 'int', 'Diabetic postprandial low, mg/dL. 0 means an upper bound only'),
            ('glucose.diabetic.postprandial_high', 'glucose', '180'::jsonb, 'int', 'Diabetic postprandial high, mg/dL')
        ON CONFLICT (key) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM tunables
        WHERE key IN (
            'glucose.chart_floor_mg_dl',
            'glucose.chart_ceiling_mg_dl',
            'glucose.sample_interval_minutes',
            'glucose.chart_hours',
            'glucose.postprandial_window_minutes',
            'glucose.age_reference_years',
            'glucose.fasting_mg_dl_per_decade',
            'glucose.postprandial_mg_dl_per_decade',
            'glucose.elderly_age_years',
            'glucose.elderly_second_step_age_years',
            'glucose.elderly_lower_raise_mg_dl',
            'glucose.normal.fasting_low',
            'glucose.normal.fasting_high',
            'glucose.normal.postprandial_low',
            'glucose.normal.postprandial_high',
            'glucose.prediabetes.fasting_low',
            'glucose.prediabetes.fasting_high',
            'glucose.prediabetes.postprandial_low',
            'glucose.prediabetes.postprandial_high',
            'glucose.diabetic.fasting_low',
            'glucose.diabetic.fasting_high',
            'glucose.diabetic.postprandial_low',
            'glucose.diabetic.postprandial_high'
        );
        """
    )
    op.execute(
        """
        ALTER TABLE users DROP COLUMN IF EXISTS glycemic_status;
        """
    )
