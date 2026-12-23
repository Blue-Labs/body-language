"""Heart-rate, SpO2, and body-fat range charts.

Heart rate uses the American Heart Association awake ranges by age (PALS brackets
for children, 60–100 bpm for adolescents and adults). SpO2 uses the usual pulse-ox
cutoffs: 95–100% normal, 90–94% low, below 90% hypoxemia. Body fat uses the
age-and-sex healthy, overweight, and obese cutoffs from Gallagher et al., Am J Clin
Nutr 2000. Ages under 20 use the 20–39 row, and ages 80 and older use the 60–79 row.
"""

import itertools
import json
import math
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field

from body_language.core.crypto import UTCModel, ensure_utc
from body_language.core.glucose_chart import completed_age
from body_language.core.oxygen import OxygenInterval
from body_language.core.steps import (
    STEP_SOURCE_PRIORITY,
    StepReading,
    best_step_reading,
    step_channels,
)
from body_language.core.tunables import TunableEntry

type DotMarker = Literal["in_range", "caution", "out_of_range"]
type BandTone = Literal["ok", "caution"]
type ChartAxis = Literal["time", "date"]
type BiologicalSex = Literal["male", "female"]


class TunableLookup(Protocol):
    def get(self, key: str, default: Any = None) -> Any: ...


class TimedSample(UTCModel):
    recorded_at: datetime
    value: float
    source: str = ""
    oxygen_interval: OxygenInterval | None = None


class ContextSample(UTCModel):
    recorded_at: datetime
    posture: str


class RangeBandView(UTCModel):
    low: float
    high: float
    label: str
    tone: BandTone


class ActivitySpanView(UTCModel):
    start: datetime
    end: datetime
    low: float
    high: float
    label: str


class RangeDotView(UTCModel):
    recorded_at: datetime
    value: float
    in_range: bool
    marker: DotMarker
    context: str = ""
    series: str = ""
    oxygen_interval: OxygenInterval | None = None


class ChartSeriesView(UTCModel):
    key: str
    label: str


class ChartGuideView(UTCModel):
    value: float
    label: str


class StepRatePointView(UTCModel):
    recorded_at: datetime
    steps_per_min: float


class StepDayBalloonView(UTCModel):
    recorded_at: datetime
    steps: int


class RangeChartView(UTCModel):
    floor: float
    ceiling: float
    unit: str
    decimals: int
    axis: ChartAxis
    window_start: datetime
    window_end: datetime
    timezone: str
    bands: list[RangeBandView]
    spans: list[ActivitySpanView] = Field(default_factory=list)
    series: list[ChartSeriesView] = Field(default_factory=list)
    guides: list[ChartGuideView] = Field(default_factory=list)
    step_rate_points: list[StepRatePointView] = Field(default_factory=list)
    step_rate_max: float = 100.0
    step_day_balloons: list[StepDayBalloonView] = Field(default_factory=list)
    dots: list[RangeDotView]
    show_today: bool
    today_pct: int | None
    window_pct: int | None
    window_label: str
    range_note: str


class VitalChartsView(UTCModel):
    heart_rate: RangeChartView
    spo2: RangeChartView
    blood_pressure: RangeChartView
    body_fat: RangeChartView


class VitalRangeSettings(UTCModel):
    sample_interval_minutes: int = 5
    chart_hours: int = 24
    heart_rate_floor: int = 40
    heart_rate_ceiling: int = 200
    heart_rate_adult_low: int = 60
    heart_rate_adult_high: int = 100
    heart_rate_walk_steps_per_min: int = 40
    heart_rate_exercise_steps_per_min: int = 100
    heart_rate_walk_pct: int = 76
    heart_rate_exercise_pct: int = 90
    heart_rate_lookback_minutes: int = 10
    spo2_chart_hours: int = 168
    spo2_floor: int = 70
    spo2_ceiling: int = 100
    spo2_normal_low: int = 95
    spo2_normal_high: int = 100
    spo2_low: int = 90
    body_fat_floor: float = 0
    body_fat_ceiling: float = 60
    body_fat_chart_days: int = 90
    body_fat_interval_minutes: int = 1
    bp_chart_days: int = 90
    bp_floor: int = 40
    bp_ceiling: int = 180
    bp_systolic_normal: int = 120
    bp_diastolic_normal: int = 80


# healthy_low, healthy_high, overweight_high. Obese starts above overweight_high.
_GALLAGHER: dict[tuple[BiologicalSex, str], tuple[int, int, int]] = {
    ("male", "20-39"): (8, 19, 24),
    ("male", "40-59"): (11, 21, 27),
    ("male", "60-79"): (13, 24, 29),
    ("female", "20-39"): (21, 32, 38),
    ("female", "40-59"): (23, 33, 39),
    ("female", "60-79"): (24, 35, 41),
}


def vital_tunable_entries() -> list[TunableEntry]:
    base = VitalRangeSettings()
    specs: list[tuple[str, Any, str, str]] = [
        (
            "vitals.sample_interval_minutes",
            base.sample_interval_minutes,
            "int",
            "Minutes per heart-rate and SpO2 chart dot",
        ),
        (
            "vitals.chart_hours",
            base.chart_hours,
            "int",
            "Hours of heart-rate and SpO2 history drawn on the charts",
        ),
        (
            "heart_rate.chart_floor_bpm",
            base.heart_rate_floor,
            "int",
            "Bottom score of the heart-rate chart, bpm",
        ),
        (
            "heart_rate.chart_ceiling_bpm",
            base.heart_rate_ceiling,
            "int",
            "Ceiling score of the heart-rate chart, bpm",
        ),
        (
            "heart_rate.adult_low_bpm",
            base.heart_rate_adult_low,
            "int",
            "Resting heart-rate low for ages 12 and older, bpm",
        ),
        (
            "heart_rate.adult_high_bpm",
            base.heart_rate_adult_high,
            "int",
            "Resting heart-rate high for ages 12 and older, bpm",
        ),
        (
            "heart_rate.walk_steps_per_min",
            base.heart_rate_walk_steps_per_min,
            "int",
            "Step rate that counts as walking and raises the heart-rate ceiling",
        ),
        (
            "heart_rate.exercise_steps_per_min",
            base.heart_rate_exercise_steps_per_min,
            "int",
            "Step rate that counts as exercise",
        ),
        (
            "heart_rate.walk_pct_max",
            base.heart_rate_walk_pct,
            "int",
            "Walking heart-rate ceiling as a percent of max heart rate",
        ),
        (
            "heart_rate.exercise_pct_max",
            base.heart_rate_exercise_pct,
            "int",
            "Exercise heart-rate ceiling as a percent of max heart rate",
        ),
        (
            "heart_rate.activity_lookback_minutes",
            base.heart_rate_lookback_minutes,
            "int",
            "Minutes of steps or posture used to explain a heart-rate reading",
        ),
        (
            "spo2.chart_hours",
            base.spo2_chart_hours,
            "int",
            "Hours of SpO2 history drawn on the chart",
        ),
        ("spo2.chart_floor_pct", base.spo2_floor, "int", "Bottom score of the SpO2 chart, percent"),
        (
            "spo2.chart_ceiling_pct",
            base.spo2_ceiling,
            "int",
            "Ceiling score of the SpO2 chart, percent",
        ),
        ("spo2.normal_low_pct", base.spo2_normal_low, "int", "Normal SpO2 low, percent"),
        ("spo2.normal_high_pct", base.spo2_normal_high, "int", "Normal SpO2 high, percent"),
        ("spo2.low_pct", base.spo2_low, "int", "SpO2 below this percent is hypoxemia"),
        (
            "body_fat.chart_floor_pct",
            base.body_fat_floor,
            "float",
            "Bottom score of the body-fat chart, percent",
        ),
        (
            "body_fat.chart_ceiling_pct",
            base.body_fat_ceiling,
            "float",
            "Ceiling score of the body-fat chart, percent",
        ),
        (
            "body_fat.chart_days",
            base.body_fat_chart_days,
            "int",
            "Days of body-fat history drawn on the chart",
        ),
        (
            "body_fat.sample_interval_minutes",
            base.body_fat_interval_minutes,
            "int",
            "Minutes per body-fat chart dot",
        ),
        (
            "bp.chart_days",
            base.bp_chart_days,
            "int",
            "Days of blood-pressure history drawn on the chart",
        ),
        (
            "bp.chart_floor_mmhg",
            base.bp_floor,
            "int",
            "Bottom score of the blood-pressure chart, mmHg",
        ),
        (
            "bp.chart_ceiling_mmhg",
            base.bp_ceiling,
            "int",
            "Ceiling score of the blood-pressure chart, mmHg",
        ),
        (
            "bp.systolic_normal_mmhg",
            base.bp_systolic_normal,
            "int",
            "Systolic under this mmHg is the normal guide",
        ),
        (
            "bp.diastolic_normal_mmhg",
            base.bp_diastolic_normal,
            "int",
            "Diastolic under this mmHg is the normal guide",
        ),
    ]
    return [
        TunableEntry(
            key=key,
            category="vitals",
            value=value,
            value_type=value_type,  # type: ignore[arg-type]
            description=description,
        )
        for key, value, value_type, description in specs
    ]


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except TypeError, ValueError:
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except TypeError, ValueError:
        return default


def _ordered(low: int, high: int) -> tuple[int, int]:
    if low > high:
        return high, low
    return low, high


def settings_from_tunables(tunables: TunableLookup) -> VitalRangeSettings:
    base = VitalRangeSettings()
    hr_floor = min(
        max(
            _as_int(
                tunables.get("heart_rate.chart_floor_bpm", base.heart_rate_floor),
                base.heart_rate_floor,
            ),
            20,
        ),
        100,
    )
    hr_ceiling = _as_int(
        tunables.get("heart_rate.chart_ceiling_bpm", base.heart_rate_ceiling),
        base.heart_rate_ceiling,
    )
    hr_ceiling = min(max(hr_ceiling, hr_floor + 20), 260)
    walk_steps = min(
        max(
            _as_int(
                tunables.get(
                    "heart_rate.walk_steps_per_min",
                    base.heart_rate_walk_steps_per_min,
                ),
                base.heart_rate_walk_steps_per_min,
            ),
            10,
        ),
        160,
    )
    exercise_steps = min(
        max(
            _as_int(
                tunables.get(
                    "heart_rate.exercise_steps_per_min",
                    base.heart_rate_exercise_steps_per_min,
                ),
                base.heart_rate_exercise_steps_per_min,
            ),
            walk_steps,
        ),
        220,
    )
    adult_low, adult_high = _ordered(
        _as_int(
            tunables.get("heart_rate.adult_low_bpm", base.heart_rate_adult_low),
            base.heart_rate_adult_low,
        ),
        _as_int(
            tunables.get("heart_rate.adult_high_bpm", base.heart_rate_adult_high),
            base.heart_rate_adult_high,
        ),
    )
    spo2_floor = min(
        max(_as_int(tunables.get("spo2.chart_floor_pct", base.spo2_floor), base.spo2_floor), 50), 95
    )
    spo2_ceiling = min(
        max(
            _as_int(tunables.get("spo2.chart_ceiling_pct", base.spo2_ceiling), base.spo2_ceiling),
            spo2_floor + 5,
        ),
        100,
    )
    normal_low, normal_high = _ordered(
        _as_int(tunables.get("spo2.normal_low_pct", base.spo2_normal_low), base.spo2_normal_low),
        _as_int(tunables.get("spo2.normal_high_pct", base.spo2_normal_high), base.spo2_normal_high),
    )
    normal_high = min(normal_high, spo2_ceiling)
    normal_low = min(max(normal_low, spo2_floor), normal_high)
    low_pct = _as_int(tunables.get("spo2.low_pct", base.spo2_low), base.spo2_low)
    low_pct = min(max(low_pct, spo2_floor), normal_low - 1)
    fat_floor = min(
        max(
            _as_float(
                tunables.get("body_fat.chart_floor_pct", base.body_fat_floor), base.body_fat_floor
            ),
            0,
        ),
        40,
    )
    fat_ceiling = _as_float(
        tunables.get("body_fat.chart_ceiling_pct", base.body_fat_ceiling), base.body_fat_ceiling
    )
    fat_ceiling = min(max(fat_ceiling, fat_floor + 10), 80)
    return VitalRangeSettings(
        sample_interval_minutes=min(
            max(
                _as_int(
                    tunables.get("vitals.sample_interval_minutes", base.sample_interval_minutes),
                    base.sample_interval_minutes,
                ),
                1,
            ),
            60,
        ),
        chart_hours=min(
            max(_as_int(tunables.get("vitals.chart_hours", base.chart_hours), base.chart_hours), 1),
            72,
        ),
        heart_rate_floor=hr_floor,
        heart_rate_ceiling=hr_ceiling,
        heart_rate_adult_low=adult_low,
        heart_rate_adult_high=adult_high,
        heart_rate_walk_steps_per_min=walk_steps,
        heart_rate_exercise_steps_per_min=exercise_steps,
        heart_rate_walk_pct=min(
            max(
                _as_int(
                    tunables.get("heart_rate.walk_pct_max", base.heart_rate_walk_pct),
                    base.heart_rate_walk_pct,
                ),
                50,
            ),
            90,
        ),
        heart_rate_exercise_pct=min(
            max(
                _as_int(
                    tunables.get("heart_rate.exercise_pct_max", base.heart_rate_exercise_pct),
                    base.heart_rate_exercise_pct,
                ),
                60,
            ),
            100,
        ),
        heart_rate_lookback_minutes=min(
            max(
                _as_int(
                    tunables.get(
                        "heart_rate.activity_lookback_minutes",
                        base.heart_rate_lookback_minutes,
                    ),
                    base.heart_rate_lookback_minutes,
                ),
                1,
            ),
            60,
        ),
        spo2_chart_hours=min(
            max(
                _as_int(
                    tunables.get("spo2.chart_hours", base.spo2_chart_hours), base.spo2_chart_hours
                ),
                1,
            ),
            24 * 30,
        ),
        spo2_floor=spo2_floor,
        spo2_ceiling=spo2_ceiling,
        spo2_normal_low=normal_low,
        spo2_normal_high=normal_high,
        spo2_low=low_pct,
        body_fat_floor=fat_floor,
        body_fat_ceiling=fat_ceiling,
        body_fat_chart_days=min(
            max(
                _as_int(
                    tunables.get("body_fat.chart_days", base.body_fat_chart_days),
                    base.body_fat_chart_days,
                ),
                7,
            ),
            365,
        ),
        body_fat_interval_minutes=min(
            max(
                _as_int(
                    tunables.get(
                        "body_fat.sample_interval_minutes", base.body_fat_interval_minutes
                    ),
                    base.body_fat_interval_minutes,
                ),
                1,
            ),
            60,
        ),
        bp_chart_days=min(
            max(_as_int(tunables.get("bp.chart_days", base.bp_chart_days), base.bp_chart_days), 7),
            365,
        ),
        bp_floor=min(
            max(_as_int(tunables.get("bp.chart_floor_mmhg", base.bp_floor), base.bp_floor), 20), 80
        ),
        bp_ceiling=min(
            max(
                _as_int(tunables.get("bp.chart_ceiling_mmhg", base.bp_ceiling), base.bp_ceiling),
                120,
            ),
            250,
        ),
        bp_systolic_normal=min(
            max(
                _as_int(
                    tunables.get("bp.systolic_normal_mmhg", base.bp_systolic_normal),
                    base.bp_systolic_normal,
                ),
                90,
            ),
            160,
        ),
        bp_diastolic_normal=min(
            max(
                _as_int(
                    tunables.get("bp.diastolic_normal_mmhg", base.bp_diastolic_normal),
                    base.bp_diastolic_normal,
                ),
                50,
            ),
            110,
        ),
    )


def _zone(timezone_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError, ValueError:
        return ZoneInfo("America/New_York")


def _local_today(moment: datetime, timezone_name: str) -> tuple[datetime, date, ZoneInfo]:
    zone = _zone(timezone_name)
    local_now = ensure_utc(moment).astimezone(zone)
    today_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    return today_start, local_now.date(), zone


def resting_heart_rate_band(
    birth_date: date | None,
    today: date,
    settings: VitalRangeSettings,
) -> tuple[int, int, str]:
    """AHA awake resting range for the person's age, plus a short label for the note."""
    adult = (
        settings.heart_rate_adult_low,
        settings.heart_rate_adult_high,
        "adolescents and adults",
    )
    if birth_date is None:
        low, high, group = adult
        return low, high, group
    days = (today - birth_date).days
    years = completed_age(birth_date, today)
    if years is None:
        years = 0
    if days < 28:
        return 100, 205, "neonates"
    if years < 1:
        return 100, 180, "infants"
    if years <= 2:
        return 98, 140, "toddlers"
    if years <= 5:
        return 80, 120, "preschool children"
    if years <= 11:
        return 75, 118, "school-age children"
    low, high, group = adult
    return low, high, group


def spo2_marker(value: float, settings: VitalRangeSettings) -> DotMarker:
    if settings.spo2_normal_low <= value <= settings.spo2_normal_high:
        return "in_range"
    if settings.spo2_low <= value < settings.spo2_normal_low:
        return "caution"
    return "out_of_range"


def _gallagher_bracket(age_years: int | None) -> tuple[str, str]:
    if age_years is None or age_years < 20:
        return "20-39", "Using the 20–39 bracket, the youngest group in that table."
    if age_years <= 39:
        return "20-39", ""
    if age_years <= 59:
        return "40-59", ""
    if age_years <= 79:
        return "60-79", ""
    return "60-79", "Using the 60–79 bracket, the oldest group in that table."


def body_fat_cutoffs(
    age_years: int | None,
    biological_sex: str | None,
) -> tuple[BiologicalSex, int, int, int, str]:
    sex: BiologicalSex = "female" if biological_sex == "female" else "male"
    bracket, extra = _gallagher_bracket(age_years)
    low, high, overweight_high = _GALLAGHER[(sex, bracket)]
    return sex, low, high, overweight_high, extra


def body_fat_marker(
    value: float, healthy_low: int, healthy_high: int, overweight_high: int
) -> DotMarker:
    if healthy_low <= value <= healthy_high:
        return "in_range"
    if healthy_high < value <= overweight_high:
        return "caution"
    return "out_of_range"


def _bucket(samples: list[TimedSample], interval_minutes: int) -> list[TimedSample]:
    step = max(1, interval_minutes) * 60
    chosen: dict[int, TimedSample] = {}
    for sample in sorted(samples, key=lambda item: item.recorded_at):
        epoch = int(sample.recorded_at.timestamp())
        chosen[epoch - (epoch % step)] = sample
    return [chosen[key] for key in sorted(chosen)]


def _percent(inside: int, total: int) -> int | None:
    if total <= 0:
        return None
    return math.floor((100.0 * inside / total) + 0.5)


def _window_samples(
    samples: list[TimedSample],
    start: datetime,
    end: datetime,
    interval_minutes: int,
) -> list[TimedSample]:
    windowed = [
        sample
        for sample in samples
        if (
            sample.oxygen_interval.start <= end and sample.oxygen_interval.end >= start
            if sample.oxygen_interval is not None
            else start <= sample.recorded_at <= end
        )
    ]
    points = _bucket(
        [sample for sample in windowed if sample.oxygen_interval is None], interval_minutes
    )
    intervals = [sample for sample in windowed if sample.oxygen_interval is not None]
    return sorted(points + intervals, key=lambda sample: sample.recorded_at)


def _percent_in_range(samples: list[TimedSample], classify) -> int | None:
    if not samples:
        return None
    inside = sum(1 for sample in samples if classify(sample) == "in_range")
    return _percent(inside, len(samples))


def max_heart_rate(age_years: int | None) -> int:
    """AHA estimated maximum, 220 minus age."""
    years = 40 if age_years is None else max(0, age_years)
    return min(210, max(120, 220 - years))


def _steps_per_minute(
    moment: datetime,
    steps: list[TimedSample],
    lookback: timedelta,
) -> float | None:
    """Cadence from a cumulative step counter, or from a short-window step count."""
    bucketed = _bucket(steps, 5)
    rate: float | None = None
    for previous, current in itertools.pairwise(bucketed):
        if current.recorded_at < moment - lookback or previous.recorded_at > moment:
            continue
        if moment > current.recorded_at + lookback:
            continue
        minutes = (current.recorded_at - previous.recorded_at).total_seconds() / 60.0
        if minutes <= 0 or minutes > 30:
            continue
        delta = current.value - previous.value
        if delta < 0:
            continue
        rate = delta / max(minutes, 5.0)
    if rate is not None:
        return rate
    ordered = sorted(steps, key=lambda sample: sample.recorded_at)
    nearby = [
        sample
        for sample in ordered
        if abs((sample.recorded_at - moment).total_seconds()) <= lookback.total_seconds()
    ]
    if len(nearby) == 1 and nearby[0].value <= 500:
        return nearby[0].value / 5.0
    return None


def _step_rate_series(
    steps: list[TimedSample],
    window_start: datetime,
    window_end: datetime,
    interval_minutes: int,
) -> list[StepRatePointView]:
    """Builds a bucketed steps-per-minute series across `[window_start, window_end]`."""
    step_min = max(1, interval_minutes)
    margin = timedelta(minutes=step_min * 2)
    scoped = [
        sample
        for sample in steps
        if window_start - margin <= ensure_utc(sample.recorded_at) <= window_end
    ]
    bucketed = _bucket(scoped, step_min)
    if not bucketed:
        return []
    if len(bucketed) == 1:
        only = bucketed[0]
        if window_start <= only.recorded_at <= window_end and only.value <= 500:
            return [
                StepRatePointView(
                    recorded_at=only.recorded_at,
                    steps_per_min=round(max(0.0, only.value / float(step_min)), 1),
                )
            ]
        return []

    points: list[StepRatePointView] = []
    gap_threshold = float(max(30, step_min * 4))
    interval_delta = timedelta(minutes=step_min)
    for previous, current in itertools.pairwise(bucketed):
        minutes = (current.recorded_at - previous.recorded_at).total_seconds() / 60.0
        if minutes <= 0:
            continue
        delta = current.value - previous.value
        if delta < 0:
            rate = (
                current.value / max(minutes, float(step_min))
                if current.value <= 500 and current.source not in STEP_SOURCE_PRIORITY
                else 0.0
            )
        else:
            rate = delta / max(minutes, float(step_min))
        clamped = round(min(220.0, max(0.0, rate)), 1)

        if minutes > gap_threshold:
            idle_after_prev = previous.recorded_at + interval_delta
            idle_before_cur = current.recorded_at - interval_delta
            if window_start <= idle_after_prev < idle_before_cur <= window_end:
                points.append(StepRatePointView(recorded_at=idle_after_prev, steps_per_min=0.0))
            if window_start <= idle_before_cur < current.recorded_at:
                points.append(StepRatePointView(recorded_at=idle_before_cur, steps_per_min=0.0))

        if window_start <= current.recorded_at <= window_end:
            points.append(StepRatePointView(recorded_at=current.recorded_at, steps_per_min=clamped))
    return points


def running_daily_step_totals(
    steps: list[TimedSample],
    timezone_name: str,
) -> list[TimedSample]:
    """Track the larger of the watch and preferred phone totals on each local day."""
    zone = _zone(timezone_name)
    by_day: dict[date, list[TimedSample]] = {}
    for sample in sorted(steps, key=lambda sample: sample.recorded_at):
        day = sample.recorded_at.astimezone(zone).date()
        by_day.setdefault(day, []).append(sample)
    totals: list[TimedSample] = []
    for samples in by_day.values():
        readings = [StepReading(sample.recorded_at, sample.value, sample.source) for sample in samples]
        channels = step_channels({reading.channel for reading in readings})
        current: dict[str, StepReading] = {}
        for reading in readings:
            channel = reading.channel
            if channel not in channels:
                continue
            previous = current.get(channel)
            if previous is None or reading.channel_order >= previous.channel_order:
                current[channel] = reading
            best = best_step_reading(current)
            totals.append(TimedSample(recorded_at=reading.recorded_at, value=best.value, source=best.source))
    return totals


def step_history_since(
    window_start: datetime,
    lookback_minutes: int,
    timezone_name: str,
) -> datetime:
    """Loads step samples from local midnight of the first visible day."""
    zone = _zone(timezone_name)
    start = ensure_utc(window_start)
    local_start = start.astimezone(zone)
    day_start = local_start.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    lookback_start = start - timedelta(minutes=max(0, lookback_minutes))
    return min(day_start, lookback_start)


def _step_day_balloons(
    steps: list[TimedSample],
    window_start: datetime,
    window_end: datetime,
    zone: ZoneInfo,
) -> list[StepDayBalloonView]:
    """Pins each finished day's step total to the following midnight, and today to now."""
    start = ensure_utc(window_start)
    end = ensure_utc(window_end)
    by_day: dict[date, list[TimedSample]] = {}
    for sample in steps:
        moment = ensure_utc(sample.recorded_at)
        if moment > end:
            continue
        local_day = moment.astimezone(zone).date()
        by_day.setdefault(local_day, []).append(sample)
    balloons: list[StepDayBalloonView] = []
    for day in sorted(by_day):
        day_samples = by_day[day]
        total = int(round(max(day_samples, key=lambda sample: sample.recorded_at).value))
        if total < 0:
            continue
        next_day = day + timedelta(days=1)
        midnight = datetime(next_day.year, next_day.month, next_day.day, tzinfo=zone).astimezone(
            UTC
        )
        pin = end if midnight > end else midnight
        if pin < start or pin > end:
            continue
        balloons.append(StepDayBalloonView(recorded_at=pin, steps=total))
    return balloons


def _posture_at(
    moment: datetime,
    context: list[ContextSample],
    lookback: timedelta,
) -> str | None:
    prior = [
        mark
        for mark in context
        if mark.recorded_at <= moment and moment - mark.recorded_at <= lookback
    ]
    if not prior:
        return None
    return max(prior, key=lambda mark: mark.recorded_at).posture


def activity_zone(
    moment: datetime,
    steps: list[TimedSample],
    context: list[ContextSample],
    settings: VitalRangeSettings,
) -> str:
    """Walking and exercise come from step rate or movement posture, not from heart rate."""
    lookback = timedelta(minutes=settings.heart_rate_lookback_minutes)
    cadence = _steps_per_minute(moment, steps, lookback)
    posture = _posture_at(moment, context, lookback)
    if cadence is not None and cadence >= settings.heart_rate_exercise_steps_per_min:
        return "exercise"
    if posture in {"ACTIVE_WALKING", "MOWING_LAWN"} or (
        cadence is not None and cadence >= settings.heart_rate_walk_steps_per_min
    ):
        return "walking"
    return "rest"


def _zone_ceiling(
    zone: str,
    resting_high: int,
    hr_max: int,
    settings: VitalRangeSettings,
) -> int:
    if zone == "exercise":
        percent = settings.heart_rate_exercise_pct
    elif zone == "walking":
        percent = settings.heart_rate_walk_pct
    else:
        return resting_high
    scaled = math.floor((hr_max * percent / 100.0) + 0.5)
    return max(resting_high, scaled)


def _merge_spans(spans: list[ActivitySpanView]) -> list[ActivitySpanView]:
    if not spans:
        return []
    ordered = sorted(spans, key=lambda span: (span.start, span.label))
    merged = [ordered[0]]
    for span in ordered[1:]:
        previous = merged[-1]
        if span.label == previous.label and span.start <= previous.end:
            merged[-1] = previous.model_copy(update={"end": max(previous.end, span.end)})
        else:
            merged.append(span)
    return merged


def _chart(
    *,
    samples: list[TimedSample],
    floor: float,
    ceiling: float,
    unit: str,
    decimals: int,
    axis: ChartAxis,
    window_start: datetime,
    window_end: datetime,
    today_start: datetime,
    timezone_name: str,
    zone: ZoneInfo,
    interval_minutes: int,
    bands: list[RangeBandView],
    classify,
    show_today: bool,
    window_label: str,
    range_note: str,
    rolling_start: datetime | None = None,
    spans: list[ActivitySpanView] | None = None,
    step_rate_points: list[StepRatePointView] | None = None,
    step_rate_max: float = 100.0,
    step_day_balloons: list[StepDayBalloonView] | None = None,
    detail=None,
) -> RangeChartView:
    chart_samples = _window_samples(samples, window_start, window_end, interval_minutes)
    today_samples = _window_samples(samples, today_start, window_end, interval_minutes)
    rolling_samples = chart_samples
    if rolling_start is not None:
        rolling_samples = _window_samples(samples, rolling_start, window_end, interval_minutes)
    return RangeChartView(
        floor=floor,
        ceiling=ceiling,
        unit=unit,
        decimals=decimals,
        axis=axis,
        window_start=window_start,
        window_end=window_end,
        timezone=getattr(zone, "key", None) or timezone_name,
        bands=bands,
        spans=spans or [],
        step_rate_points=step_rate_points or [],
        step_rate_max=step_rate_max,
        step_day_balloons=step_day_balloons or [],
        dots=[
            RangeDotView(
                recorded_at=sample.recorded_at,
                value=round(sample.value, decimals),
                in_range=classify(sample) == "in_range",
                marker=classify(sample),
                context="" if detail is None else detail(sample),
                oxygen_interval=sample.oxygen_interval,
            )
            for sample in chart_samples
        ],
        show_today=show_today,
        today_pct=_percent_in_range(today_samples, classify),
        window_pct=_percent_in_range(rolling_samples if show_today else chart_samples, classify),
        window_label=window_label,
        range_note=range_note,
    )


def _include_latest_sample(
    samples: list[TimedSample],
    window_start: datetime,
    window_end: datetime,
) -> datetime:
    """Keeps a spot reading on the chart when it falls just outside the requested window."""
    end = window_end + timedelta(minutes=2)
    earliest = window_end - timedelta(days=30)
    newest = None
    for sample in samples:
        moment = ensure_utc(sample.recorded_at)
        if moment <= end and (newest is None or moment > newest):
            newest = moment
    if newest is not None and newest < window_start and newest >= earliest:
        return newest
    return window_start


def _bp_side_marker(value: float, normal: int) -> DotMarker:
    if value < normal:
        return "in_range"
    if value < normal + 10:
        return "caution"
    return "out_of_range"


def _bp_pairs(
    systolic: list[TimedSample],
    diastolic: list[TimedSample],
) -> list[tuple[float, float]]:
    by_time = {sample.recorded_at: sample.value for sample in diastolic}
    return [
        (sample.value, by_time[sample.recorded_at])
        for sample in systolic
        if sample.recorded_at in by_time
    ]


def _bp_percent(
    pairs: list[tuple[float, float]], systolic_normal: int, diastolic_normal: int
) -> int | None:
    if not pairs:
        return None
    inside = sum(
        1
        for systolic, diastolic in pairs
        if systolic < systolic_normal and diastolic < diastolic_normal
    )
    return _percent(inside, len(pairs))


def _axis_for_window(window: timedelta) -> ChartAxis:
    return "date" if window > timedelta(hours=48) else "time"


def spo2_label_from_window(window: timedelta) -> str:
    hours = window.total_seconds() / 3600.0
    if hours >= 48 and hours % 24 == 0:
        return f"{int(hours // 24)} days"
    if hours >= 24:
        return f"{int(hours)}h"
    return f"{int(hours)}h"


def _blood_pressure_chart(
    *,
    systolic: list[TimedSample],
    diastolic: list[TimedSample],
    settings: VitalRangeSettings,
    moment: datetime,
    today_start: datetime,
    timezone_name: str,
    zone: ZoneInfo,
    window: timedelta | None = None,
    window_label: str | None = None,
) -> RangeChartView:
    span = window if window is not None else timedelta(days=settings.bp_chart_days)
    window_start = moment - span
    window_end = moment
    systolic_dots = _window_samples(systolic, window_start, window_end, 1)
    diastolic_dots = _window_samples(diastolic, window_start, window_end, 1)
    today_pairs = _bp_pairs(
        _window_samples(systolic, today_start, window_end, 1),
        _window_samples(diastolic, today_start, window_end, 1),
    )
    window_pairs = _bp_pairs(systolic_dots, diastolic_dots)
    axis: ChartAxis = "date" if window is None else _axis_for_window(span)
    label = window_label or f"{settings.bp_chart_days} days"
    dots: list[RangeDotView] = []
    for sample in systolic_dots:
        marker = _bp_side_marker(sample.value, settings.bp_systolic_normal)
        dots.append(
            RangeDotView(
                recorded_at=sample.recorded_at,
                value=round(sample.value),
                in_range=marker == "in_range",
                marker=marker,
                context="systolic",
                series="systolic",
            )
        )
    for sample in diastolic_dots:
        marker = _bp_side_marker(sample.value, settings.bp_diastolic_normal)
        dots.append(
            RangeDotView(
                recorded_at=sample.recorded_at,
                value=round(sample.value),
                in_range=marker == "in_range",
                marker=marker,
                context="diastolic",
                series="diastolic",
            )
        )
    dots.sort(key=lambda dot: (dot.recorded_at, dot.series))
    return RangeChartView(
        floor=settings.bp_floor,
        ceiling=max(settings.bp_ceiling, settings.bp_floor + 40),
        unit="mmHg",
        decimals=0,
        axis=axis,
        window_start=window_start,
        window_end=window_end,
        timezone=getattr(zone, "key", None) or timezone_name,
        bands=[],
        series=[
            ChartSeriesView(key="systolic", label="Systolic"),
            ChartSeriesView(key="diastolic", label="Diastolic"),
        ],
        guides=[
            ChartGuideView(
                value=settings.bp_systolic_normal, label=str(settings.bp_systolic_normal)
            ),
            ChartGuideView(
                value=settings.bp_diastolic_normal, label=str(settings.bp_diastolic_normal)
            ),
        ],
        dots=dots,
        show_today=True,
        today_pct=_bp_percent(
            today_pairs, settings.bp_systolic_normal, settings.bp_diastolic_normal
        ),
        window_pct=_bp_percent(
            window_pairs, settings.bp_systolic_normal, settings.bp_diastolic_normal
        ),
        window_label=label,
        range_note=(
            f"Normal is systolic under {settings.bp_systolic_normal} and diastolic under "
            f"{settings.bp_diastolic_normal} mmHg (ACC/AHA). "
            f"A side within 10 mmHg above its line is elevated. Higher than that is hypertension."
        ),
    )


def build_vital_charts(
    *,
    heart_rate: list[TimedSample],
    spo2: list[TimedSample],
    body_fat: list[TimedSample],
    birth_date: date | None,
    biological_sex: str | None,
    timezone_name: str,
    settings: VitalRangeSettings,
    now: datetime,
    steps: list[TimedSample] | None = None,
    context: list[ContextSample] | None = None,
    blood_pressure_systolic: list[TimedSample] | None = None,
    blood_pressure_diastolic: list[TimedSample] | None = None,
    window: timedelta | None = None,
    sample_interval_minutes: int | None = None,
    window_label: str | None = None,
) -> VitalChartsView:
    moment = ensure_utc(now)
    today_start, today, zone = _local_today(moment, timezone_name)
    age = completed_age(birth_date, today)
    hr_low, hr_high, hr_group = resting_heart_rate_band(birth_date, today, settings)
    age_text = "Birthday not set" if birth_date is None else f"Age {age}"
    step_samples = running_daily_step_totals(
        [sample for sample in steps or [] if sample.recorded_at <= moment], timezone_name
    )
    context_samples = context or []
    hr_max = max_heart_rate(age)
    walk_ceiling = _zone_ceiling("walking", hr_high, hr_max, settings)
    exercise_ceiling = _zone_ceiling("exercise", hr_high, hr_max, settings)
    zone_labels = {
        "walking": f"Walking up to {walk_ceiling}",
        "exercise": f"Exercise up to {exercise_ceiling}",
    }
    zone_ceilings = {"rest": hr_high, "walking": walk_ceiling, "exercise": exercise_ceiling}
    interval = (
        settings.sample_interval_minutes
        if sample_interval_minutes is None
        else max(1, sample_interval_minutes)
    )
    fat_interval = 1 if window is not None else settings.body_fat_interval_minutes

    def heart_zone(sample: TimedSample) -> str:
        return activity_zone(sample.recorded_at, step_samples, context_samples, settings)

    def classify_heart(sample: TimedSample) -> DotMarker:
        ceiling = zone_ceilings[heart_zone(sample)]
        if hr_low <= sample.value <= ceiling:
            return "in_range"
        return "out_of_range"

    half = timedelta(minutes=interval / 2)
    day_start = moment - (window if window is not None else timedelta(hours=settings.chart_hours))
    visible_heart = _window_samples(heart_rate, day_start, moment, interval)
    activity_spans: list[ActivitySpanView] = []
    for sample in visible_heart:
        zone_name = heart_zone(sample)
        if zone_name == "rest":
            continue
        activity_spans.append(
            ActivitySpanView(
                start=sample.recorded_at - half,
                end=sample.recorded_at + half,
                low=hr_high,
                high=zone_ceilings[zone_name],
                label=zone_labels[zone_name],
            )
        )
    heart = _chart(
        samples=heart_rate,
        floor=settings.heart_rate_floor,
        ceiling=settings.heart_rate_ceiling,
        unit="bpm",
        decimals=0,
        axis="time" if window is None else _axis_for_window(window),
        window_start=day_start,
        window_end=moment,
        today_start=today_start,
        timezone_name=timezone_name,
        zone=zone,
        interval_minutes=interval,
        bands=[
            RangeBandView(
                low=hr_low,
                high=hr_high,
                label=f"Resting {hr_low}–{hr_high}",
                tone="ok",
            )
        ],
        classify=classify_heart,
        detail=heart_zone,
        spans=_merge_spans(activity_spans),
        step_rate_points=_step_rate_series(
            step_samples,
            day_start,
            moment,
            interval,
        ),
        step_rate_max=float(settings.heart_rate_exercise_steps_per_min),
        step_day_balloons=_step_day_balloons(step_samples, day_start, moment, zone),
        show_today=True,
        window_label=window_label or "24h",
        range_note=(
            f"{age_text}. At rest, {hr_low}–{hr_high} bpm (AHA awake range for {hr_group}). "
            f"Walking raises the ceiling to {walk_ceiling} bpm, and exercise to {exercise_ceiling} bpm, "
            f"from a max of {hr_max} (220 − age)."
        ),
        rolling_start=day_start if window is not None else moment - timedelta(hours=24),
    )
    spo2_bands = [
        RangeBandView(
            low=settings.spo2_low,
            high=settings.spo2_normal_low,
            label=f"Low {settings.spo2_low}–{settings.spo2_normal_low - 1}",
            tone="caution",
        ),
        RangeBandView(
            low=settings.spo2_normal_low,
            high=settings.spo2_normal_high,
            label=f"Normal {settings.spo2_normal_low}–{settings.spo2_normal_high}",
            tone="ok",
        ),
    ]
    if window is None:
        spo2_start = _include_latest_sample(
            spo2,
            moment - timedelta(hours=settings.spo2_chart_hours),
            moment,
        )
        spo2_hours = (moment - spo2_start).total_seconds() / 3600.0
        if settings.spo2_chart_hours % 24 == 0 and settings.spo2_chart_hours >= 48:
            spo2_label = f"{settings.spo2_chart_hours // 24} days"
        else:
            spo2_label = f"{settings.spo2_chart_hours}h"
        spo2_axis: ChartAxis = "date" if spo2_hours > 48 else "time"
        spo2_rolling = moment - timedelta(hours=24)
    else:
        spo2_start = moment - window
        spo2_label = window_label or spo2_label_from_window(window)
        spo2_axis = _axis_for_window(window)
        spo2_rolling = spo2_start
    spo2_end = moment
    oxygen = _chart(
        samples=spo2,
        floor=settings.spo2_floor,
        ceiling=settings.spo2_ceiling,
        unit="%",
        decimals=0,
        axis=spo2_axis,
        window_start=spo2_start,
        window_end=spo2_end,
        today_start=today_start,
        timezone_name=timezone_name,
        zone=zone,
        interval_minutes=interval,
        bands=spo2_bands,
        classify=lambda sample: spo2_marker(sample.value, settings),
        show_today=True,
        window_label=spo2_label,
        range_note=(
            f"Normal oxygen saturation is {settings.spo2_normal_low}–{settings.spo2_normal_high}%. "
            f"{settings.spo2_low}–{settings.spo2_normal_low - 1}% is low. "
            f"Below {settings.spo2_low}% is hypoxemia. "
            "Samsung sleep readings show interval SpO₂ values and min–max ranges."
        ),
        rolling_start=spo2_rolling,
    )
    sex, fat_low, fat_high, overweight_high, extra = body_fat_cutoffs(age, biological_sex)
    sex_label = "Female" if sex == "female" else "Male"
    fat_note = (
        f"{sex_label}, {age_text[0].lower() + age_text[1:]}. "
        f"Healthy {fat_low}–{fat_high}%. Overweight {fat_high + 1}–{overweight_high}%. "
        f"Obese from {overweight_high + 1}%. Gallagher et al., 2000."
    )
    if extra:
        fat_note = f"{fat_note} {extra}"
    fat = _chart(
        samples=body_fat,
        floor=settings.body_fat_floor,
        ceiling=settings.body_fat_ceiling,
        unit="%",
        decimals=1,
        axis="date" if window is None else _axis_for_window(window),
        window_start=moment
        - (window if window is not None else timedelta(days=settings.body_fat_chart_days)),
        window_end=moment,
        today_start=today_start,
        timezone_name=timezone_name,
        zone=zone,
        interval_minutes=fat_interval,
        bands=[
            RangeBandView(
                low=fat_low, high=fat_high, label=f"Healthy {fat_low}–{fat_high}", tone="ok"
            ),
            RangeBandView(
                low=fat_high,
                high=overweight_high,
                label=f"Overweight {fat_high + 1}–{overweight_high}",
                tone="caution",
            ),
        ],
        classify=lambda sample: body_fat_marker(sample.value, fat_low, fat_high, overweight_high),
        show_today=False,
        window_label=window_label or f"{settings.body_fat_chart_days} days",
        range_note=fat_note,
    )
    pressure = _blood_pressure_chart(
        systolic=blood_pressure_systolic or [],
        diastolic=blood_pressure_diastolic or [],
        settings=settings,
        moment=moment,
        today_start=today_start,
        timezone_name=timezone_name,
        zone=zone,
        window=window,
        window_label=window_label,
    )
    return VitalChartsView(heart_rate=heart, spo2=oxygen, blood_pressure=pressure, body_fat=fat)


def embed_json(view: RangeChartView) -> str:
    return json.dumps(view.model_dump(mode="json")).replace("<", "\\u003c")
