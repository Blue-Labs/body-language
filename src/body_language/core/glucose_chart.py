"""Glucose chart bands, age adjustment, and time-in-range.

Baseline ranges are the adult clinical cutoffs:

- Normal fasting 70–99 mg/dL, postprandial under 140
- Pre-diabetes fasting 100–125 mg/dL, postprandial 140–199
- Diabetic fasting 80–130 mg/dL, postprandial under 180

After the reference age (40), ceilings follow published drift: fasting glucose rises
about 1 mg/dL per decade (Baltimore Longitudinal Study of Aging) and two-hour
postprandial glucose rises about 5 mg/dL per decade (DECODE). Ages at or under the
reference keep the adult baseline. From 65, and again from 75, the diabetic fasting
floor steps up so the target is less aggressive about hypoglycemia (ADA older-adult
targets). Normal and pre-diabetes floors stay put.
"""

import json
import math
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field

from body_language.core.crypto import UTCModel, ensure_utc
from body_language.core.tunables import TunableEntry

type GlycemicStatus = Literal["normal", "prediabetes", "diabetic"]
type GlucoseContext = Literal["fasting", "postprandial"]
type DotMarker = Literal["in_range", "normal", "out_of_range"]
type ChartAxis = Literal["time", "date"]

STATUS_LABELS: dict[GlycemicStatus, str] = {
    "normal": "Normal",
    "prediabetes": "Pre-diabetes",
    "diabetic": "Diabetic",
}


class TunableLookup(Protocol):
    def get(self, key: str, default: Any = None) -> Any: ...


class StatusRange(UTCModel):
    fasting_low: int
    fasting_high: int
    postprandial_low: int | None = None
    postprandial_high: int


class GlucoseRangeSettings(UTCModel):
    floor_mg_dl: int = 40
    ceiling_mg_dl: int = 250
    sample_interval_minutes: int = 5
    chart_hours: int = 24
    postprandial_window_minutes: int = 120
    age_reference_years: int = 40
    fasting_mg_dl_per_decade: float = 1.0
    postprandial_mg_dl_per_decade: float = 5.0
    elderly_age_years: int = 65
    elderly_second_step_age_years: int = 75
    elderly_lower_raise_mg_dl: int = 10
    ranges: dict[GlycemicStatus, StatusRange] = Field(default_factory=dict)


class GlucoseSample(UTCModel):
    recorded_at: datetime
    value_mg_dl: int


class ChartBand(UTCModel):
    kind: Literal["fasting", "postprandial"]
    low: int
    high: int
    label: str
    upper_only: bool = False


class ChartDot(UTCModel):
    recorded_at: datetime
    value_mg_dl: int
    in_range: bool
    context: GlucoseContext
    marker: DotMarker


class ChartMealItem(UTCModel):
    name: str
    estimated_grams: float = 0.0
    calories: int = 0
    carbs_g: float = 0.0
    protein_g: float = 0.0
    fat_g: float = 0.0
    included: bool = True


class ChartMeal(UTCModel):
    """Saved meal shown on a glucose postprandial window."""

    meal_id: UUID
    recorded_at: datetime
    has_image: bool = False
    image_url: str | None = None
    classification: str = "FOOD_PHOTO"
    consumed_ratio: float = 1.0
    calories: int = 0
    carbs_g: float = 0.0
    protein_g: float = 0.0
    fat_g: float = 0.0
    items: list[ChartMealItem] = Field(default_factory=list)
    notes: str | None = None
    glycemic_load: float | None = None
    glycemic_load_band: str | None = None
    ingest_order: list[str] = Field(default_factory=list)
    elevated_glucose_hours: float | None = None
    glycemic_summary: str | None = None


class CalorieBalloonView(UTCModel):
    recorded_at: datetime
    calories: int


class GlucoseChartView(UTCModel):
    floor_mg_dl: int
    ceiling_mg_dl: int
    sample_interval_minutes: int
    chart_hours: int
    axis: ChartAxis = "time"
    window_start: datetime
    window_end: datetime
    timezone: str
    glycemic_status: GlycemicStatus
    status_label: str
    birth_date: date | None
    age_years: int | None
    fasting_low: int
    fasting_high: int
    postprandial_low: int | None
    postprandial_high: int
    bands: list[ChartBand]
    dots: list[ChartDot]
    meal_times: list[datetime]
    meals: list[ChartMeal] = Field(default_factory=list)
    postprandial_window_minutes: int
    tir_today_pct: int | None
    tir_24h_pct: int | None
    calories_today: int = 0
    calorie_balloons: list[CalorieBalloonView] = Field(default_factory=list)
    today_start: datetime
    range_note: str
    normal_fasting_low: int | None = None
    normal_fasting_high: int | None = None


def default_status_ranges() -> dict[GlycemicStatus, StatusRange]:
    return {
        "normal": StatusRange(
            fasting_low=70, fasting_high=99, postprandial_low=None, postprandial_high=140
        ),
        "prediabetes": StatusRange(
            fasting_low=100, fasting_high=125, postprandial_low=140, postprandial_high=199
        ),
        "diabetic": StatusRange(
            fasting_low=80, fasting_high=130, postprandial_low=None, postprandial_high=180
        ),
    }


def default_glucose_settings() -> GlucoseRangeSettings:
    return GlucoseRangeSettings(ranges=default_status_ranges())


def glucose_tunable_entries() -> list[TunableEntry]:
    """In-memory seeds. Alembic 0008 inserts the same keys into PostgreSQL."""
    ranges = default_status_ranges()
    entries = [
        TunableEntry(
            key="glucose.chart_floor_mg_dl",
            category="glucose",
            value=40,
            value_type="int",
            description="Bottom score of the glucose chart, mg/dL",
        ),
        TunableEntry(
            key="glucose.chart_ceiling_mg_dl",
            category="glucose",
            value=250,
            value_type="int",
            description="Ceiling score of the glucose chart, mg/dL",
        ),
        TunableEntry(
            key="glucose.sample_interval_minutes",
            category="glucose",
            value=5,
            value_type="int",
            description="One chart dot per this many minutes",
        ),
        TunableEntry(
            key="glucose.chart_hours",
            category="glucose",
            value=24,
            value_type="int",
            description="Hours of glucose history drawn on the chart",
        ),
        TunableEntry(
            key="glucose.postprandial_window_minutes",
            category="glucose",
            value=120,
            value_type="int",
            description="Minutes after a meal treated as postprandial",
        ),
        TunableEntry(
            key="glucose.age_reference_years",
            category="glucose",
            value=40,
            value_type="int",
            description="Age at which the published baseline ranges apply with no shift",
        ),
        TunableEntry(
            key="glucose.fasting_mg_dl_per_decade",
            category="glucose",
            value=1,
            value_type="float",
            description="Fasting ceiling increase per decade after the reference age",
        ),
        TunableEntry(
            key="glucose.postprandial_mg_dl_per_decade",
            category="glucose",
            value=5,
            value_type="float",
            description="Postprandial marker increase per decade after the reference age",
        ),
        TunableEntry(
            key="glucose.elderly_age_years",
            category="glucose",
            value=65,
            value_type="int",
            description="Age when the diabetic fasting floor first rises",
        ),
        TunableEntry(
            key="glucose.elderly_second_step_age_years",
            category="glucose",
            value=75,
            value_type="int",
            description="Age when the diabetic fasting floor rises a second time",
        ),
        TunableEntry(
            key="glucose.elderly_lower_raise_mg_dl",
            category="glucose",
            value=10,
            value_type="int",
            description="mg/dL added to the diabetic fasting floor at each older-age step",
        ),
    ]
    for status, spec in ranges.items():
        entries.extend(
            [
                TunableEntry(
                    key=f"glucose.{status}.fasting_low",
                    category="glucose",
                    value=spec.fasting_low,
                    value_type="int",
                    description=f"{STATUS_LABELS[status]} fasting range low, mg/dL",
                ),
                TunableEntry(
                    key=f"glucose.{status}.fasting_high",
                    category="glucose",
                    value=spec.fasting_high,
                    value_type="int",
                    description=f"{STATUS_LABELS[status]} fasting range high, mg/dL",
                ),
                TunableEntry(
                    key=f"glucose.{status}.postprandial_low",
                    category="glucose",
                    value=0 if spec.postprandial_low is None else spec.postprandial_low,
                    value_type="int",
                    description=(
                        f"{STATUS_LABELS[status]} postprandial low, mg/dL. "
                        "0 means an upper bound only"
                    ),
                ),
                TunableEntry(
                    key=f"glucose.{status}.postprandial_high",
                    category="glucose",
                    value=spec.postprandial_high,
                    value_type="int",
                    description=f"{STATUS_LABELS[status]} postprandial high, mg/dL",
                ),
            ]
        )
    return entries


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


def _optional_bound(value: int) -> int | None:
    return None if value <= 0 else value


def _ordered_pair(low: int, high: int) -> tuple[int, int]:
    if low > high:
        return high, low
    return low, high


def settings_from_tunables(tunables: TunableLookup) -> GlucoseRangeSettings:
    """Reads chart, age, and range tunables, falling back to the clinical defaults."""
    base = default_glucose_settings()
    floor = _as_int(tunables.get("glucose.chart_floor_mg_dl", base.floor_mg_dl), base.floor_mg_dl)
    floor = min(max(floor, 0), 400)
    ceiling = _as_int(
        tunables.get("glucose.chart_ceiling_mg_dl", base.ceiling_mg_dl), base.ceiling_mg_dl
    )
    ceiling = min(max(ceiling, floor + 10), 600)
    ranges: dict[GlycemicStatus, StatusRange] = {}
    for status, spec in base.ranges.items():
        fasting_low, fasting_high = _ordered_pair(
            _as_int(
                tunables.get(f"glucose.{status}.fasting_low", spec.fasting_low), spec.fasting_low
            ),
            _as_int(
                tunables.get(f"glucose.{status}.fasting_high", spec.fasting_high), spec.fasting_high
            ),
        )
        pp_low = _optional_bound(
            _as_int(
                tunables.get(
                    f"glucose.{status}.postprandial_low",
                    0 if spec.postprandial_low is None else spec.postprandial_low,
                ),
                0 if spec.postprandial_low is None else spec.postprandial_low,
            )
        )
        pp_high = _as_int(
            tunables.get(f"glucose.{status}.postprandial_high", spec.postprandial_high),
            spec.postprandial_high,
        )
        if pp_low is not None and pp_low > pp_high:
            pp_low, pp_high = pp_high, pp_low
        ranges[status] = StatusRange(
            fasting_low=fasting_low,
            fasting_high=fasting_high,
            postprandial_low=pp_low,
            postprandial_high=pp_high,
        )
    second_step = _as_int(
        tunables.get("glucose.elderly_second_step_age_years", base.elderly_second_step_age_years),
        base.elderly_second_step_age_years,
    )
    elderly_age = _as_int(
        tunables.get("glucose.elderly_age_years", base.elderly_age_years),
        base.elderly_age_years,
    )
    return GlucoseRangeSettings(
        floor_mg_dl=floor,
        ceiling_mg_dl=ceiling,
        sample_interval_minutes=min(
            max(
                _as_int(
                    tunables.get("glucose.sample_interval_minutes", base.sample_interval_minutes),
                    base.sample_interval_minutes,
                ),
                1,
            ),
            60,
        ),
        chart_hours=min(
            max(
                _as_int(tunables.get("glucose.chart_hours", base.chart_hours), base.chart_hours), 1
            ),
            72,
        ),
        postprandial_window_minutes=min(
            max(
                _as_int(
                    tunables.get(
                        "glucose.postprandial_window_minutes",
                        base.postprandial_window_minutes,
                    ),
                    base.postprandial_window_minutes,
                ),
                1,
            ),
            360,
        ),
        age_reference_years=max(
            0,
            _as_int(
                tunables.get("glucose.age_reference_years", base.age_reference_years),
                base.age_reference_years,
            ),
        ),
        fasting_mg_dl_per_decade=max(
            0.0,
            _as_float(
                tunables.get("glucose.fasting_mg_dl_per_decade", base.fasting_mg_dl_per_decade),
                base.fasting_mg_dl_per_decade,
            ),
        ),
        postprandial_mg_dl_per_decade=max(
            0.0,
            _as_float(
                tunables.get(
                    "glucose.postprandial_mg_dl_per_decade",
                    base.postprandial_mg_dl_per_decade,
                ),
                base.postprandial_mg_dl_per_decade,
            ),
        ),
        elderly_age_years=max(0, elderly_age),
        elderly_second_step_age_years=max(elderly_age, second_step),
        elderly_lower_raise_mg_dl=max(
            0,
            _as_int(
                tunables.get("glucose.elderly_lower_raise_mg_dl", base.elderly_lower_raise_mg_dl),
                base.elderly_lower_raise_mg_dl,
            ),
        ),
        ranges=ranges,
    )


def normalize_status(value: str | None) -> GlycemicStatus:
    if value in {"normal", "prediabetes", "diabetic"}:
        return value  # type: ignore[return-value]
    return "normal"


def completed_age(birth_date: date | None, today: date) -> int | None:
    if birth_date is None:
        return None
    years = today.year - birth_date.year
    if (today.month, today.day) < (birth_date.month, birth_date.day):
        years -= 1
    return max(0, years)


def _round_mg(value: float) -> int:
    return math.floor(value + 0.5)


def _fmt_number(value: float) -> str:
    rounded = round(value, 2)
    if rounded == int(rounded):
        return str(int(rounded))
    return str(rounded)


class ResolvedBands(UTCModel):
    fasting_low: int
    fasting_high: int
    postprandial_low: int | None
    postprandial_high: int


def resolve_bands(
    status: GlycemicStatus,
    age_years: int | None,
    settings: GlucoseRangeSettings,
) -> ResolvedBands:
    spec = settings.ranges[status]
    fasting_low = float(spec.fasting_low)
    fasting_high = float(spec.fasting_high)
    pp_low = None if spec.postprandial_low is None else float(spec.postprandial_low)
    pp_high = float(spec.postprandial_high)
    if age_years is not None and age_years > settings.age_reference_years:
        decades = (age_years - settings.age_reference_years) / 10.0
        fasting_high += decades * settings.fasting_mg_dl_per_decade
        pp_high += decades * settings.postprandial_mg_dl_per_decade
        if pp_low is not None:
            pp_low += decades * settings.postprandial_mg_dl_per_decade
    if status == "diabetic" and age_years is not None and age_years >= settings.elderly_age_years:
        steps = 2 if age_years >= settings.elderly_second_step_age_years else 1
        fasting_low += steps * settings.elderly_lower_raise_mg_dl

    low = _round_mg(fasting_low)
    high = _round_mg(fasting_high)
    high_pp = _round_mg(pp_high)
    low_pp = None if pp_low is None else _round_mg(pp_low)

    low = min(max(low, settings.floor_mg_dl), settings.ceiling_mg_dl - 20)
    high = min(max(high, low + 5), settings.ceiling_mg_dl - 5)
    high_pp = min(max(high_pp, high + 1), settings.ceiling_mg_dl)
    if low_pp is not None:
        low_pp = min(max(low_pp, low), high_pp - 5)
    return ResolvedBands(
        fasting_low=low,
        fasting_high=high,
        postprandial_low=low_pp,
        postprandial_high=high_pp,
    )


def _local_zone(timezone_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError, ValueError:
        return ZoneInfo("America/New_York")


def meal_history_since(window_start: datetime, timezone_name: str) -> datetime:
    """Loads meals from local midnight of the first visible day."""
    zone = _local_zone(timezone_name)
    start = ensure_utc(window_start)
    local_start = start.astimezone(zone)
    return local_start.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def _meals_through(meals: list[ChartMeal], moment: datetime) -> list[ChartMeal]:
    end = ensure_utc(moment)
    return [meal for meal in meals if ensure_utc(meal.recorded_at) <= end]


def _calories_today(meals: list[ChartMeal], today_start: datetime, moment: datetime) -> int:
    start = ensure_utc(today_start)
    end = ensure_utc(moment)
    return sum(
        max(0, int(meal.calories))
        for meal in meals
        if start <= ensure_utc(meal.recorded_at) <= end
    )


def _running_daily_calorie_totals(
    meals: list[ChartMeal],
    zone: ZoneInfo,
) -> list[tuple[ChartMeal, int]]:
    """Pairs each meal with the local-day calorie total after that meal."""
    running: dict[date, int] = {}
    totals: list[tuple[ChartMeal, int]] = []
    for meal in sorted(meals, key=lambda item: ensure_utc(item.recorded_at)):
        day = ensure_utc(meal.recorded_at).astimezone(zone).date()
        running[day] = running.get(day, 0) + max(0, int(meal.calories))
        totals.append((meal, running[day]))
    return totals


def _calorie_balloons(
    meals: list[ChartMeal],
    window_start: datetime,
    window_end: datetime,
    zone: ZoneInfo,
    *,
    axis: ChartAxis,
    postprandial_window: timedelta,
) -> list[CalorieBalloonView]:
    """Pins running daily totals to meal times, or daily totals to midnight on long windows."""
    start = ensure_utc(window_start)
    end = ensure_utc(window_end)
    visible_meals = _meals_through(meals, end)
    if axis == "date":
        by_day: dict[date, int] = {}
        for meal, total in _running_daily_calorie_totals(visible_meals, zone):
            by_day[ensure_utc(meal.recorded_at).astimezone(zone).date()] = total
        balloons: list[CalorieBalloonView] = []
        for day in sorted(by_day):
            next_day = day + timedelta(days=1)
            midnight = datetime(next_day.year, next_day.month, next_day.day, tzinfo=zone).astimezone(
                UTC
            )
            pin = end if midnight > end else midnight
            if pin < start or pin > end:
                continue
            balloons.append(CalorieBalloonView(recorded_at=pin, calories=by_day[day]))
        return balloons

    visible_from = start - postprandial_window
    return [
        CalorieBalloonView(recorded_at=ensure_utc(meal.recorded_at), calories=total)
        for meal, total in _running_daily_calorie_totals(visible_meals, zone)
        if visible_from <= ensure_utc(meal.recorded_at) <= end
    ]


def _is_postprandial(moment: datetime, meal_times: list[datetime], window: timedelta) -> bool:
    for meal in meal_times:
        if meal <= moment <= meal + window:
            return True
    return False


def _value_in_range(value: int, postprandial: bool, bands: ResolvedBands) -> bool:
    if postprandial:
        if bands.postprandial_low is None:
            return bands.fasting_low <= value < bands.postprandial_high
        return bands.postprandial_low <= value <= bands.postprandial_high
    return bands.fasting_low <= value <= bands.fasting_high


def _dot_marker(
    value: int,
    postprandial: bool,
    bands: ResolvedBands,
    status: GlycemicStatus,
    normal_bands: ResolvedBands | None,
) -> DotMarker:
    """Pre-diabetes readings under the band, but inside the normal fasting span, stay green."""
    if _value_in_range(value, postprandial, bands):
        return "in_range"
    if status == "prediabetes" and normal_bands is not None:
        floor = bands.fasting_low
        if postprandial and bands.postprandial_low is not None:
            floor = bands.postprandial_low
        if value < floor and normal_bands.fasting_low <= value <= normal_bands.fasting_high:
            return "normal"
    return "out_of_range"


def bucket_samples(samples: list[GlucoseSample], interval_minutes: int) -> list[GlucoseSample]:
    """Keeps the latest reading in each clock-aligned interval."""
    step = max(1, interval_minutes) * 60
    chosen: dict[int, GlucoseSample] = {}
    for sample in sorted(samples, key=lambda item: item.recorded_at):
        epoch = int(sample.recorded_at.timestamp())
        key = epoch - (epoch % step)
        chosen[key] = sample
    return [chosen[key] for key in sorted(chosen)]


def _percent(inside: int, total: int) -> int | None:
    if total <= 0:
        return None
    return math.floor((100.0 * inside / total) + 0.5)


def _tir_percent(
    samples: list[GlucoseSample],
    start: datetime,
    end: datetime,
    meal_times: list[datetime],
    bands: ResolvedBands,
    interval_minutes: int,
    window: timedelta,
) -> int | None:
    windowed = [sample for sample in samples if start <= sample.recorded_at <= end]
    dots = bucket_samples(windowed, interval_minutes)
    if not dots:
        return None
    inside = 0
    for dot in dots:
        postprandial = _is_postprandial(dot.recorded_at, meal_times, window)
        if _value_in_range(dot.value_mg_dl, postprandial, bands):
            inside += 1
    return _percent(inside, len(dots))


def _range_note(
    age_years: int | None,
    status: GlycemicStatus,
    settings: GlucoseRangeSettings,
) -> str:
    window = settings.postprandial_window_minutes
    tir = (
        "In range means inside the fasting band, or inside the postprandial band "
        f"for {window} minutes after a meal."
    )
    if age_years is None:
        return f"Set a birthday in the profile to age-adjust these ranges. {tir}"
    if age_years <= settings.age_reference_years:
        return f"Age {age_years}. Ranges use the adult baseline. {tir}"
    note = (
        f"Age {age_years}. Ceilings rise {_fmt_number(settings.fasting_mg_dl_per_decade)} mg/dL "
        f"fasting and {_fmt_number(settings.postprandial_mg_dl_per_decade)} mg/dL postprandial "
        f"per decade after {settings.age_reference_years}."
    )
    if status == "diabetic" and age_years >= settings.elderly_age_years:
        note += (
            f" Diabetic fasting floor rises {settings.elderly_lower_raise_mg_dl} mg/dL "
            f"from age {settings.elderly_age_years}"
        )
        if age_years >= settings.elderly_second_step_age_years:
            note += f" and again at {settings.elderly_second_step_age_years}"
        note += "."
    return f"{note} {tir}"


def meal_photo_url(meal_id: UUID) -> str:
    return f"/api/v1/meals/{meal_id}/photo"


def chart_meal_from_record(
    *,
    meal_id: UUID,
    recorded_at: datetime,
    has_image: bool,
    classification: str,
    consumed_ratio: float,
    base_calories: int,
    base_carbs_g: float,
    base_protein_g: float,
    base_fat_g: float,
    items_breakdown: list[dict[str, Any]],
    notes: str | None,
    glycemic_guidance: dict[str, Any] | None,
) -> ChartMeal:
    """Builds a chart meal from a saved log, scaling macros to the consumed portion."""
    ratio = max(0.0, float(consumed_ratio))
    guidance = glycemic_guidance or {}
    items: list[ChartMealItem] = []
    for raw in items_breakdown:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        items.append(
            ChartMealItem(
                name=name,
                estimated_grams=float(raw.get("estimated_grams") or 0.0),
                calories=int(raw.get("calories") or 0),
                carbs_g=float(raw.get("carbs_g") or 0.0),
                protein_g=float(raw.get("protein_g") or 0.0),
                fat_g=float(raw.get("fat_g") or 0.0),
                included=bool(raw.get("included", True)),
            )
        )
    load = guidance.get("glycemic_load")
    hours = guidance.get("elevated_glucose_hours")
    order = guidance.get("ingest_order") or []
    return ChartMeal(
        meal_id=meal_id,
        recorded_at=ensure_utc(recorded_at),
        has_image=has_image,
        image_url=meal_photo_url(meal_id) if has_image else None,
        classification=classification or "FOOD_PHOTO",
        consumed_ratio=round(ratio, 2),
        calories=round(base_calories * ratio),
        carbs_g=round(float(base_carbs_g) * ratio, 2),
        protein_g=round(float(base_protein_g) * ratio, 2),
        fat_g=round(float(base_fat_g) * ratio, 2),
        items=items,
        notes=notes,
        glycemic_load=None if load is None else float(load),
        glycemic_load_band=(
            None
            if guidance.get("glycemic_load_band") is None
            else str(guidance["glycemic_load_band"])
        ),
        ingest_order=[str(step) for step in order if str(step).strip()],
        elevated_glucose_hours=None if hours is None else float(hours),
        glycemic_summary=(
            None
            if guidance.get("glycemic_summary") in {None, ""}
            else str(guidance["glycemic_summary"])
        ),
    )


def build_glucose_chart(
    *,
    samples: list[GlucoseSample],
    meal_times: list[datetime],
    birth_date: date | None,
    glycemic_status: str | None,
    timezone_name: str,
    settings: GlucoseRangeSettings,
    now: datetime,
    chart_hours: int | None = None,
    sample_interval_minutes: int | None = None,
    meals: list[ChartMeal] | None = None,
) -> GlucoseChartView:
    moment = ensure_utc(now)
    zone = _local_zone(timezone_name)
    local_now = moment.astimezone(zone)
    today_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    status = normalize_status(glycemic_status)
    age = completed_age(birth_date, local_now.date())
    bands = resolve_bands(status, age, settings)
    normal_bands = resolve_bands("normal", age, settings) if status == "prediabetes" else None
    hours = settings.chart_hours if chart_hours is None else max(1, chart_hours)
    interval = (
        settings.sample_interval_minutes
        if sample_interval_minutes is None
        else max(1, sample_interval_minutes)
    )
    normalized = sorted(
        (
            GlucoseSample(recorded_at=sample.recorded_at, value_mg_dl=int(sample.value_mg_dl))
            for sample in samples
        ),
        key=lambda sample: sample.recorded_at,
    )
    chart_meals = sorted(meals or [], key=lambda meal: meal.recorded_at)
    meal_moments = [meal.recorded_at for meal in chart_meals] if chart_meals else list(meal_times)
    meals_utc = sorted({ensure_utc(meal) for meal in meal_moments})
    window = timedelta(minutes=settings.postprandial_window_minutes)
    window_start = moment - timedelta(hours=hours)
    chart_samples = bucket_samples(
        [sample for sample in normalized if window_start <= sample.recorded_at <= moment],
        interval,
    )
    dots: list[ChartDot] = []
    for sample in chart_samples:
        postprandial = _is_postprandial(sample.recorded_at, meals_utc, window)
        in_range = _value_in_range(sample.value_mg_dl, postprandial, bands)
        dots.append(
            ChartDot(
                recorded_at=sample.recorded_at,
                value_mg_dl=sample.value_mg_dl,
                in_range=in_range,
                context="postprandial" if postprandial else "fasting",
                marker=_dot_marker(sample.value_mg_dl, postprandial, bands, status, normal_bands),
            )
        )
    visible_meals = [meal for meal in meals_utc if window_start - window <= meal <= moment]
    visible_chart_meals = [
        meal
        for meal in chart_meals
        if window_start - window <= ensure_utc(meal.recorded_at) <= moment
    ]
    pp_label = (
        f"Postprandial <{bands.postprandial_high}"
        if bands.postprandial_low is None
        else f"Postprandial {bands.postprandial_low}–{bands.postprandial_high}"
    )
    return GlucoseChartView(
        floor_mg_dl=settings.floor_mg_dl,
        ceiling_mg_dl=settings.ceiling_mg_dl,
        sample_interval_minutes=interval,
        chart_hours=hours,
        axis="date" if hours > 48 else "time",
        window_start=window_start,
        window_end=moment,
        timezone=getattr(zone, "key", None) or timezone_name,
        glycemic_status=status,
        status_label=STATUS_LABELS[status],
        birth_date=birth_date,
        age_years=age,
        fasting_low=bands.fasting_low,
        fasting_high=bands.fasting_high,
        postprandial_low=bands.postprandial_low,
        postprandial_high=bands.postprandial_high,
        bands=[
            ChartBand(
                kind="fasting",
                low=bands.fasting_low,
                high=bands.fasting_high,
                label=f"Fasting {bands.fasting_low}–{bands.fasting_high}",
                upper_only=False,
            ),
            ChartBand(
                kind="postprandial",
                low=bands.fasting_low if bands.postprandial_low is None else bands.postprandial_low,
                high=bands.postprandial_high,
                label=pp_label,
                upper_only=bands.postprandial_low is None,
            ),
        ],
        dots=dots,
        meal_times=visible_meals,
        meals=visible_chart_meals,
        postprandial_window_minutes=settings.postprandial_window_minutes,
        tir_today_pct=_tir_percent(
            normalized,
            today_start,
            moment,
            meals_utc,
            bands,
            interval,
            window,
        ),
        tir_24h_pct=_tir_percent(
            normalized,
            moment - timedelta(hours=24),
            moment,
            meals_utc,
            bands,
            interval,
            window,
        ),
        calories_today=_calories_today(chart_meals, today_start, moment),
        calorie_balloons=_calorie_balloons(
            chart_meals,
            window_start,
            moment,
            zone,
            axis="date" if hours > 48 else "time",
            postprandial_window=window,
        ),
        today_start=today_start,
        range_note=_range_note(age, status, settings),
        normal_fasting_low=None if normal_bands is None else normal_bands.fasting_low,
        normal_fasting_high=None if normal_bands is None else normal_bands.fasting_high,
    )


def chart_json(view: GlucoseChartView) -> str:
    """Serializes a chart for embedding in a script tag."""
    return json.dumps(view.model_dump(mode="json")).replace("<", "\\u003c")
