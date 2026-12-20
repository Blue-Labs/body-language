"""Shareable chart drill-down periods, filters, sorting, and subject slugs."""

from datetime import date, datetime, timedelta
from typing import Literal
from urllib.parse import urlencode
from uuid import UUID

from body_language.core.crypto import UTCModel
from body_language.core.glucose_chart import ChartDot, GlucoseChartView
from body_language.core.vital_ranges import RangeChartView, RangeDotView

type ChartId = Literal["glucose", "heart-rate", "spo2", "blood-pressure", "body-fat"]
type PeriodId = Literal["1hr", "6hr", "12hr", "24hr", "1wk", "1mo", "6mo", "1yr"]
type RangeFilter = Literal["all", "in_range", "normal", "caution", "out_of_range"]
type SortId = Literal["time_desc", "time_asc", "value_desc", "value_asc"]
type ChartKind = Literal["glucose", "range"]

PERIODS: dict[PeriodId, timedelta] = {
    "1hr": timedelta(hours=1),
    "6hr": timedelta(hours=6),
    "12hr": timedelta(hours=12),
    "24hr": timedelta(hours=24),
    "1wk": timedelta(days=7),
    "1mo": timedelta(days=30),
    "6mo": timedelta(days=182),
    "1yr": timedelta(days=365),
}

PERIOD_LABELS: dict[PeriodId, str] = {
    "1hr": "1 hour",
    "6hr": "6 hours",
    "12hr": "12 hours",
    "24hr": "24 hours",
    "1wk": "1 week",
    "1mo": "1 month",
    "6mo": "6 months",
    "1yr": "1 year",
}

PERIOD_INTERVAL_MINUTES: dict[PeriodId, int] = {
    "1hr": 1,
    "6hr": 5,
    "12hr": 5,
    "24hr": 5,
    "1wk": 15,
    "1mo": 60,
    "6mo": 240,
    "1yr": 720,
}

SORT_LABELS: dict[SortId, str] = {
    "time_desc": "Newest first",
    "time_asc": "Oldest first",
    "value_desc": "Highest value",
    "value_asc": "Lowest value",
}

RANGE_LABELS: dict[RangeFilter, str] = {
    "all": "All readings",
    "in_range": "In range",
    "normal": "Normal",
    "caution": "Borderline",
    "out_of_range": "Out of range",
}

DEFAULT_SUBJECT_SLUG = "david"
DEFAULT_SORT: SortId = "time_desc"
DEFAULT_RANGE: RangeFilter = "all"
DEFAULT_CONTEXT = "all"


class ChartSpec(UTCModel):
    chart_id: ChartId
    title: str
    kind: ChartKind
    default_period: PeriodId
    range_filters: list[RangeFilter]
    context_filters: list[tuple[str, str]]
    sparse: bool = False


CHARTS: dict[ChartId, ChartSpec] = {
    "glucose": ChartSpec(
        chart_id="glucose",
        title="Glucose",
        kind="glucose",
        default_period="24hr",
        range_filters=["all", "in_range", "normal", "out_of_range"],
        context_filters=[
            ("all", "All contexts"),
            ("fasting", "Fasting"),
            ("postprandial", "Postprandial"),
        ],
    ),
    "heart-rate": ChartSpec(
        chart_id="heart-rate",
        title="Heart rate",
        kind="range",
        default_period="24hr",
        range_filters=["all", "in_range", "out_of_range"],
        context_filters=[
            ("all", "All activity"),
            ("rest", "Rest"),
            ("walking", "Walking"),
            ("exercise", "Exercise"),
        ],
    ),
    "spo2": ChartSpec(
        chart_id="spo2",
        title="SpO2",
        kind="range",
        default_period="1wk",
        range_filters=["all", "in_range", "caution", "out_of_range"],
        context_filters=[("all", "All readings")],
    ),
    "blood-pressure": ChartSpec(
        chart_id="blood-pressure",
        title="Blood pressure",
        kind="range",
        default_period="6mo",
        range_filters=["all", "in_range", "caution", "out_of_range"],
        context_filters=[
            ("all", "Both sides"),
            ("systolic", "Systolic"),
            ("diastolic", "Diastolic"),
        ],
        sparse=True,
    ),
    "body-fat": ChartSpec(
        chart_id="body-fat",
        title="Body fat",
        kind="range",
        default_period="6mo",
        range_filters=["all", "in_range", "caution", "out_of_range"],
        context_filters=[("all", "All readings")],
        sparse=True,
    ),
}


class ChartSubject(UTCModel):
    id: UUID
    slug: str
    display_name: str
    birth_date: date
    biological_sex: str
    glycemic_status: str
    height_cm: float


class ChartQuery(UTCModel):
    chart_id: ChartId
    subject: str
    period: PeriodId
    range_filter: RangeFilter = DEFAULT_RANGE
    context: str = DEFAULT_CONTEXT
    sort: SortId = DEFAULT_SORT


class ChartReadingRow(UTCModel):
    recorded_at: datetime
    value: float
    unit: str
    marker: str
    context: str
    series: str = ""
    label: str


class ChartExploreView(UTCModel):
    chart_id: ChartId
    title: str
    kind: ChartKind
    query: ChartQuery
    share_path: str
    subject: ChartSubject
    subjects: list[ChartSubject]
    periods: list[tuple[PeriodId, str]]
    range_filters: list[tuple[RangeFilter, str]]
    context_filters: list[tuple[str, str]]
    sorts: list[tuple[SortId, str]]
    glucose_chart: GlucoseChartView | None = None
    range_chart: RangeChartView | None = None
    rows: list[ChartReadingRow]
    reading_count: int
    window_label: str


def subject_slug(display_name: str) -> str:
    chars = [ch.lower() if ch.isalnum() else "-" for ch in display_name.strip()]
    slug = "".join(chars).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug or DEFAULT_SUBJECT_SLUG


def parse_chart_id(value: str) -> ChartId | None:
    if value in CHARTS:
        return value  # type: ignore[return-value]
    return None


def parse_period(value: str | None, chart_id: ChartId) -> PeriodId:
    if value in PERIODS:
        return value  # type: ignore[return-value]
    return CHARTS[chart_id].default_period


def parse_range_filter(value: str | None, chart_id: ChartId) -> RangeFilter:
    allowed = CHARTS[chart_id].range_filters
    if value in allowed:
        return value  # type: ignore[return-value]
    return DEFAULT_RANGE


def parse_context(value: str | None, chart_id: ChartId) -> str:
    allowed = {key for key, _label in CHARTS[chart_id].context_filters}
    if value in allowed:
        return value
    return DEFAULT_CONTEXT


def parse_sort(value: str | None) -> SortId:
    if value in SORT_LABELS:
        return value  # type: ignore[return-value]
    return DEFAULT_SORT


def parse_chart_query(
    chart_id: ChartId,
    *,
    subject: str | None,
    period: str | None,
    range_filter: str | None,
    context: str | None,
    sort: str | None,
    default_subject: str,
) -> ChartQuery:
    token = (subject or "").strip() or default_subject
    return ChartQuery(
        chart_id=chart_id,
        subject=token,
        period=parse_period(period, chart_id),
        range_filter=parse_range_filter(range_filter, chart_id),
        context=parse_context(context, chart_id),
        sort=parse_sort(sort),
    )


def period_window(period: PeriodId) -> timedelta:
    return PERIODS[period]


def period_hours(period: PeriodId) -> int:
    return max(1, int(PERIODS[period].total_seconds() // 3600))


def sample_interval_minutes(period: PeriodId, *, sparse: bool = False) -> int:
    if sparse:
        return 1
    return PERIOD_INTERVAL_MINUTES[period]


def share_path(query: ChartQuery) -> str:
    params = {
        "subject": query.subject,
        "period": query.period,
        "range": query.range_filter,
        "context": query.context,
        "sort": query.sort,
    }
    return f"/charts/{query.chart_id}?{urlencode(params)}"


def dashboard_chart_path(chart_id: ChartId, subject: str) -> str:
    spec = CHARTS[chart_id]
    query = ChartQuery(chart_id=chart_id, subject=subject, period=spec.default_period)
    return share_path(query)


def _marker_matches(marker: str, range_filter: RangeFilter) -> bool:
    if range_filter == "all":
        return True
    return marker == range_filter


def filter_glucose_dots(
    dots: list[ChartDot],
    range_filter: RangeFilter,
    context: str,
) -> list[ChartDot]:
    kept: list[ChartDot] = []
    for dot in dots:
        if not _marker_matches(dot.marker, range_filter):
            continue
        if context != DEFAULT_CONTEXT and dot.context != context:
            continue
        kept.append(dot)
    return kept


def filter_range_dots(
    dots: list[RangeDotView],
    range_filter: RangeFilter,
    context: str,
) -> list[RangeDotView]:
    kept: list[RangeDotView] = []
    for dot in dots:
        if not _marker_matches(dot.marker, range_filter):
            continue
        if context != DEFAULT_CONTEXT and context not in {dot.context, dot.series}:
            continue
        kept.append(dot)
    return kept


def sort_glucose_dots(dots: list[ChartDot], sort: SortId) -> list[ChartDot]:
    reverse_time = sort == "time_desc"
    reverse_value = sort == "value_desc"
    if sort in {"time_desc", "time_asc"}:
        return sorted(dots, key=lambda dot: dot.recorded_at, reverse=reverse_time)
    return sorted(dots, key=lambda dot: (dot.value_mg_dl, dot.recorded_at), reverse=reverse_value)


def sort_range_dots(dots: list[RangeDotView], sort: SortId) -> list[RangeDotView]:
    reverse_time = sort == "time_desc"
    reverse_value = sort == "value_desc"
    if sort in {"time_desc", "time_asc"}:
        return sorted(dots, key=lambda dot: (dot.recorded_at, dot.series), reverse=reverse_time)
    return sorted(
        dots, key=lambda dot: (dot.value, dot.recorded_at, dot.series), reverse=reverse_value
    )


def glucose_rows(dots: list[ChartDot], unit: str = "mg/dL") -> list[ChartReadingRow]:
    rows: list[ChartReadingRow] = []
    for dot in dots:
        state = {
            "in_range": "in range",
            "normal": "normal",
            "out_of_range": "out of range",
        }.get(dot.marker, dot.marker)
        rows.append(
            ChartReadingRow(
                recorded_at=dot.recorded_at,
                value=float(dot.value_mg_dl),
                unit=unit,
                marker=dot.marker,
                context=dot.context,
                label=f"{dot.value_mg_dl} {unit} · {dot.context} · {state}",
            )
        )
    return rows


def range_rows(dots: list[RangeDotView], unit: str, decimals: int) -> list[ChartReadingRow]:
    rows: list[ChartReadingRow] = []
    for dot in dots:
        value = round(dot.value, decimals) if decimals else round(dot.value)
        state = {
            "in_range": "in range",
            "caution": "borderline",
            "out_of_range": "out of range",
        }.get(dot.marker, dot.marker)
        context = dot.context or dot.series
        detail = f" · {context}" if context else ""
        formatted = f"{value:.{decimals}f}" if decimals else str(int(value))
        rows.append(
            ChartReadingRow(
                recorded_at=dot.recorded_at,
                value=float(dot.value),
                unit=unit,
                marker=dot.marker,
                context=context,
                series=dot.series,
                label=f"{formatted} {unit}{detail} · {state}",
            )
        )
    return rows


def apply_glucose_query(
    chart: GlucoseChartView, query: ChartQuery
) -> tuple[GlucoseChartView, list[ChartReadingRow]]:
    filtered = filter_glucose_dots(chart.dots, query.range_filter, query.context)
    plotted = chart.model_copy(update={"dots": filtered})
    rows = glucose_rows(sort_glucose_dots(filtered, query.sort))
    return plotted, rows


def apply_range_query(
    chart: RangeChartView, query: ChartQuery
) -> tuple[RangeChartView, list[ChartReadingRow]]:
    filtered = filter_range_dots(chart.dots, query.range_filter, query.context)
    plotted = chart.model_copy(update={"dots": filtered})
    rows = range_rows(sort_range_dots(filtered, query.sort), chart.unit, chart.decimals)
    return plotted, rows


def explore_view(
    *,
    query: ChartQuery,
    subject: ChartSubject,
    subjects: list[ChartSubject],
    glucose_chart: GlucoseChartView | None = None,
    range_chart: RangeChartView | None = None,
) -> ChartExploreView:
    spec = CHARTS[query.chart_id]
    rows: list[ChartReadingRow] = []
    plotted_glucose = glucose_chart
    plotted_range = range_chart
    if glucose_chart is not None:
        plotted_glucose, rows = apply_glucose_query(glucose_chart, query)
    elif range_chart is not None:
        plotted_range, rows = apply_range_query(range_chart, query)
    return ChartExploreView(
        chart_id=query.chart_id,
        title=spec.title,
        kind=spec.kind,
        query=query,
        share_path=share_path(query),
        subject=subject,
        subjects=subjects,
        periods=[(period, PERIOD_LABELS[period]) for period in PERIODS],
        range_filters=[(item, RANGE_LABELS[item]) for item in spec.range_filters],
        context_filters=spec.context_filters,
        sorts=[(item, SORT_LABELS[item]) for item in SORT_LABELS],
        glucose_chart=plotted_glucose,
        range_chart=plotted_range,
        rows=rows,
        reading_count=len(rows),
        window_label=PERIOD_LABELS[query.period],
    )
