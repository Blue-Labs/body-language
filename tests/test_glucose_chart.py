"""Glucose chart bands, age adjustment, time in range, and profile wiring."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from body_language.core.glucose_chart import (
    ChartMeal,
    GlucoseSample,
    build_glucose_chart,
    chart_json,
    chart_meal_from_record,
    default_glucose_settings,
    meal_history_since,
    settings_from_tunables,
)
from body_language.db.repository import DEFAULT_PROFILE_ID, TelemetryRepository
from body_language.main import create_app
from body_language.services.meal_vision import MealAnalysisResult, MealItemBreakdown

NOW = datetime(2026, 11, 11, 15, 0, tzinfo=UTC)
ZONE = "America/New_York"


class _Tunables:
    def __init__(self, values: dict[str, object]) -> None:
        self.values = values

    def get(self, key: str, default: object = None) -> object:
        return self.values.get(key, default)


def _chart(
    samples: list[GlucoseSample],
    *,
    status: str = "normal",
    birth: date | None = date(1986, 11, 11),
    meals: list[datetime] | None = None,
    settings: object | None = None,
):
    return build_glucose_chart(
        samples=samples,
        meal_times=meals or [],
        birth_date=birth,
        glycemic_status=status,
        timezone_name=ZONE,
        settings=settings or default_glucose_settings(),
        now=NOW,
    )


def _at(hour: int, minute: int, day: int = 11, value: int = 90) -> GlucoseSample:
    return GlucoseSample(
        recorded_at=datetime(2026, 11, day, hour, minute, tzinfo=UTC),
        value_mg_dl=value,
    )


def _meal(hour: int, minute: int, calories: int, day: int = 11) -> ChartMeal:
    return ChartMeal(
        meal_id=uuid4(),
        recorded_at=datetime(2026, 11, day, hour, minute, tzinfo=UTC),
        calories=calories,
    )


def _meal_chart(
    meals: list[ChartMeal],
    *,
    now: datetime = NOW,
    chart_hours: int | None = None,
):
    return build_glucose_chart(
        samples=[GlucoseSample(recorded_at=now, value_mg_dl=96)],
        meal_times=[],
        meals=meals,
        birth_date=date(1986, 11, 11),
        glycemic_status="normal",
        timezone_name=ZONE,
        settings=default_glucose_settings(),
        now=now,
        chart_hours=chart_hours,
    )


def test_adult_baseline_bands_for_each_glycemic_status() -> None:
    normal = _chart([], status="normal")
    prediabetes = _chart([], status="prediabetes")
    diabetic = _chart([], status="diabetic")

    assert normal.age_years == 40
    assert (normal.fasting_low, normal.fasting_high, normal.postprandial_high) == (70, 99, 140)
    assert normal.postprandial_low is None
    assert normal.bands[0].label == "Fasting 70–99"
    assert normal.bands[1].label == "Postprandial <140"

    assert (prediabetes.fasting_low, prediabetes.fasting_high) == (100, 125)
    assert (prediabetes.postprandial_low, prediabetes.postprandial_high) == (140, 199)
    assert prediabetes.bands[1].label == "Postprandial 140–199"

    assert (diabetic.fasting_low, diabetic.fasting_high, diabetic.postprandial_high) == (
        80,
        130,
        180,
    )
    assert diabetic.postprandial_low is None
    assert normal.floor_mg_dl == 40
    assert normal.ceiling_mg_dl == 250
    assert normal.sample_interval_minutes == 5


def test_age_shifts_ceilings_and_raises_only_the_diabetic_floor() -> None:
    normal_70 = _chart([], birth=date(1956, 11, 11))
    diabetic_70 = _chart([], status="diabetic", birth=date(1956, 11, 11))
    diabetic_75 = _chart([], status="diabetic", birth=date(1951, 11, 11))
    diabetic_80 = _chart([], status="diabetic", birth=date(1946, 11, 11))
    young = _chart([], birth=date(2001, 11, 11))
    unset = _chart([], birth=None)
    mid = _chart([], birth=date(1981, 11, 11))

    assert young.age_years == 25
    assert (young.fasting_low, young.fasting_high, young.postprandial_high) == (70, 99, 140)
    assert "adult baseline" in young.range_note

    assert unset.age_years is None
    assert (unset.fasting_low, unset.fasting_high) == (70, 99)
    assert "birthday" in unset.range_note.lower()

    assert mid.age_years == 45
    assert (mid.fasting_high, mid.postprandial_high) == (100, 143)

    assert normal_70.age_years == 70
    assert (normal_70.fasting_low, normal_70.fasting_high, normal_70.postprandial_high) == (
        70,
        102,
        155,
    )

    assert diabetic_70.age_years == 70
    assert (diabetic_70.fasting_low, diabetic_70.fasting_high, diabetic_70.postprandial_high) == (
        90,
        133,
        195,
    )
    assert "fasting floor" in diabetic_70.range_note.lower()

    assert (diabetic_75.fasting_low, diabetic_75.fasting_high, diabetic_75.postprandial_high) == (
        100,
        134,
        198,
    )
    assert (diabetic_80.fasting_low, diabetic_80.fasting_high, diabetic_80.postprandial_high) == (
        100,
        134,
        200,
    )


def test_extreme_age_shift_stays_inside_the_chart_ceiling() -> None:
    settings = default_glucose_settings()
    settings.postprandial_mg_dl_per_decade = 100
    chart = _chart([], status="diabetic", birth=date(1946, 11, 11), settings=settings)
    assert chart.postprandial_high == 250
    assert chart.fasting_high < chart.postprandial_high
    assert chart.fasting_low < chart.fasting_high


def test_tunables_override_floor_and_fasting_high() -> None:
    settings = settings_from_tunables(
        _Tunables(
            {
                "glucose.chart_floor_mg_dl": 55,
                "glucose.chart_ceiling_mg_dl": 240,
                "glucose.sample_interval_minutes": 15,
                "glucose.normal.fasting_high": 110,
            }
        )
    )
    chart = _chart([], settings=settings)
    assert chart.floor_mg_dl == 55
    assert chart.ceiling_mg_dl == 240
    assert chart.sample_interval_minutes == 15
    assert chart.fasting_high == 110


def test_five_minute_bucket_keeps_the_latest_reading() -> None:
    chart = _chart([_at(14, 1, value=90), _at(14, 3, value=180), _at(14, 6, value=88)])
    assert [(dot.value_mg_dl, dot.in_range) for dot in chart.dots] == [(180, False), (88, True)]
    assert chart.tir_today_pct == 50


def test_time_in_range_splits_today_from_the_rolling_day() -> None:
    chart = _chart(
        [
            _at(14, 0, value=90),
            _at(14, 5, value=160),
            _at(16, 0, day=10, value=200),
        ]
    )
    assert chart.tir_today_pct == 50
    assert chart.tir_24h_pct == 33
    assert chart.tir_today_pct != chart.tir_24h_pct


def test_postprandial_window_uses_the_horizontal_marker() -> None:
    meal = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)
    normal = _chart(
        [
            _at(12, 30, value=120),
            _at(12, 35, value=140),
            _at(14, 30, value=120),
        ],
        meals=[meal],
    )
    assert [(dot.value_mg_dl, dot.context, dot.in_range) for dot in normal.dots] == [
        (120, "postprandial", True),
        (140, "postprandial", False),
        (120, "fasting", False),
    ]
    assert normal.tir_today_pct == 33

    edge = _chart(
        [_at(14, 0, value=130), _at(14, 5, value=130)],
        meals=[datetime(2026, 11, 11, 12, 0, tzinfo=UTC)],
    )
    assert [(dot.context, dot.in_range) for dot in edge.dots] == [
        ("postprandial", True),
        ("fasting", False),
    ]

    prediabetes = _chart(
        [
            _at(13, 0, value=150),
            _at(13, 10, value=130),
            _at(11, 0, value=110),
            _at(11, 10, value=90),
        ],
        status="prediabetes",
        meals=[meal],
    )
    assert [(dot.value_mg_dl, dot.context, dot.in_range) for dot in prediabetes.dots] == [
        (110, "fasting", True),
        (90, "fasting", False),
        (150, "postprandial", True),
        (130, "postprandial", False),
    ]

    diabetic = _chart(
        [_at(12, 30, value=179), _at(12, 40, value=180)],
        status="diabetic",
        meals=[meal],
    )
    assert [dot.in_range for dot in diabetic.dots] == [True, False]


def test_prediabetes_normal_fasting_span_is_marked_green_and_stays_out_of_tir() -> None:
    meal = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)
    chart = _chart(
        [
            _at(11, 0, value=90),
            _at(11, 10, value=69),
            _at(11, 20, value=160),
            _at(11, 30, value=110),
            _at(12, 30, value=85),
            _at(12, 40, value=120),
        ],
        status="prediabetes",
        meals=[meal],
    )
    assert [(dot.value_mg_dl, dot.marker, dot.in_range) for dot in chart.dots] == [
        (90, "normal", False),
        (69, "out_of_range", False),
        (160, "out_of_range", False),
        (110, "in_range", True),
        (85, "normal", False),
        (120, "out_of_range", False),
    ]
    assert chart.normal_fasting_low == 70
    assert chart.normal_fasting_high == 99
    assert chart.tir_today_pct == 17
    assert _chart([_at(11, 0, value=90)]).dots[0].marker == "in_range"
    assert _chart([_at(11, 0, value=90)], status="diabetic").dots[0].marker == "in_range"


def test_chart_meals_scale_macros_and_keep_the_photo_url() -> None:
    meal_id = uuid4()
    meal_at = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)
    meal = chart_meal_from_record(
        meal_id=meal_id,
        recorded_at=meal_at,
        has_image=True,
        classification="FOOD_PHOTO",
        consumed_ratio=0.5,
        base_calories=400,
        base_carbs_g=40,
        base_protein_g=20,
        base_fat_g=10,
        items_breakdown=[
            {
                "name": "Toast",
                "estimated_grams": 60,
                "calories": 400,
                "carbs_g": 40,
                "protein_g": 20,
                "fat_g": 10,
                "included": True,
            }
        ],
        notes="Half the plate",
        glycemic_guidance={
            "glycemic_load": 16.0,
            "glycemic_load_band": "medium",
            "ingest_order": ["Butter", "Toast"],
            "elevated_glucose_hours": 2.5,
            "glycemic_summary": "Butter first can slow the toast starch.",
        },
    )
    chart = build_glucose_chart(
        samples=[_at(12, 30, value=120)],
        meal_times=[],
        meals=[meal],
        birth_date=date(1986, 11, 11),
        glycemic_status="normal",
        timezone_name=ZONE,
        settings=default_glucose_settings(),
        now=NOW,
    )
    assert chart.dots[0].context == "postprandial"
    assert len(chart.meals) == 1
    assert chart.meals[0].calories == 200
    assert chart.meals[0].carbs_g == 20
    assert chart.meals[0].image_url == f"/api/v1/meals/{meal_id}/photo"
    assert chart.meals[0].ingest_order == ["Butter", "Toast"]
    assert chart.calories_today == 200
    assert [(balloon.recorded_at, balloon.calories) for balloon in chart.calorie_balloons] == [
        (meal_at, 200),
    ]


def test_meal_chips_show_the_running_daily_calorie_total() -> None:
    breakfast = _meal(13, 0, 450)
    lunch = _meal(16, 30, 700)
    chart = _meal_chart([breakfast, lunch], now=datetime(2026, 11, 11, 18, 0, tzinfo=UTC))
    assert [(balloon.recorded_at, balloon.calories) for balloon in chart.calorie_balloons] == [
        (breakfast.recorded_at, 450),
        (lunch.recorded_at, 1150),
    ]
    assert chart.calories_today == 1150


def test_short_window_running_total_includes_an_earlier_meal() -> None:
    breakfast = _meal(9, 0, 450)
    lunch = _meal(16, 0, 700)
    now = datetime(2026, 11, 11, 18, 0, tzinfo=UTC)
    chart = _meal_chart([breakfast, lunch], now=now, chart_hours=6)
    assert [meal.recorded_at for meal in chart.meals] == [lunch.recorded_at]
    assert [(balloon.recorded_at, balloon.calories) for balloon in chart.calorie_balloons] == [
        (lunch.recorded_at, 1150),
    ]


def test_calorie_totals_reset_at_local_midnight() -> None:
    dinner = _meal(23, 0, 800, day=10)
    breakfast = _meal(13, 0, 450)
    chart = _meal_chart([dinner, breakfast])
    assert [(balloon.recorded_at, balloon.calories) for balloon in chart.calorie_balloons] == [
        (dinner.recorded_at, 800),
        (breakfast.recorded_at, 450),
    ]
    assert chart.calories_today == 450


def test_week_chart_pins_daily_calorie_totals_to_midnight() -> None:
    yesterday = _meal(16, 0, 600, day=10)
    today = _meal(13, 0, 450)
    chart = _meal_chart([yesterday, today], chart_hours=168)
    assert chart.axis == "date"
    assert [(balloon.recorded_at, balloon.calories) for balloon in chart.calorie_balloons] == [
        (datetime(2026, 11, 11, 5, 0, tzinfo=UTC), 600),
        (NOW, 450),
    ]
    assert chart.calories_today == 450


def test_calories_today_ignores_yesterday() -> None:
    chart = _meal_chart([_meal(23, 0, 800, day=10), _meal(13, 0, 450)])
    assert chart.calories_today == 450
    empty = _chart([])
    assert empty.calories_today == 0
    assert empty.calorie_balloons == []


def test_meal_history_starts_at_local_midnight_of_the_window() -> None:
    window_start = datetime(2026, 11, 11, 9, 0, tzinfo=UTC)
    assert meal_history_since(window_start, ZONE) == datetime(2026, 11, 11, 5, 0, tzinfo=UTC)


def test_chart_json_escapes_postprandial_marker_for_script_tags() -> None:
    payload = chart_json(_chart([]))
    assert "<" not in payload
    assert "\\u003c140" in payload


def test_empty_windows_report_no_time_in_range() -> None:
    chart = _chart([])
    assert chart.dots == []
    assert chart.tir_today_pct is None
    assert chart.tir_24h_pct is None


def test_dashboard_renders_chart_and_glycemic_status_choices() -> None:
    app = create_app()
    with TestClient(app) as client:
        html = client.get("/").text
        assert 'id="glucose-chart"' in html
        assert 'id="glucose-chart-data"' in html
        assert "Calories today" in html
        assert 'data-telemetry-id="glucose-calories-today"' in html
        assert 'id="profile-birth-date"' in html
        assert 'id="profile-glycemic-status"' in html
        assert ">Normal</option>" in html
        assert ">Pre-diabetes</option>" in html
        assert ">Diabetic</option>" in html
        assert "glucose.chart_floor_mg_dl" in html
        assert "glucose.chart_ceiling_mg_dl" in html
        assert "glucose.sample_interval_minutes" in html
        assert "In range means inside the fasting band" in html


def _dot_at(dots: list[dict[str, object]], value: int, recorded: datetime) -> bool:
    for dot in dots:
        if dot["value_mg_dl"] != value:
            continue
        stamp = str(dot["recorded_at"]).replace("Z", "+00:00")
        if abs((datetime.fromisoformat(stamp) - recorded).total_seconds()) < 1:
            return True
    return False


def _years_ago(years: int) -> str:
    today = date.today()
    try:
        born = today.replace(year=today.year - years)
    except ValueError:
        born = today.replace(year=today.year - years, day=28)
    return born.isoformat()


def _skip_live_database(client: TestClient) -> None:
    if client.app.state.repository.db_available:
        pytest.skip("live database is connected; chart fixtures are not written")


async def test_repository_keeps_glucose_dots_and_meal_times_without_a_database() -> None:
    repo = TelemetryRepository()
    recorded = datetime(2026, 11, 11, 15, 0, tzinfo=UTC)
    meal_at = datetime(2026, 11, 11, 14, 0, tzinfo=UTC)
    await repo.update_user_biometrics(
        DEFAULT_PROFILE_ID,
        birth_date=date(1986, 11, 11),
        glycemic_status="diabetic",
    )
    await repo.record_glucose(
        user_id=DEFAULT_PROFILE_ID,
        value_mg_dl=176,
        trend_arrow="→",
        rate_of_change=0.2,
        recorded_at=recorded,
        source="test_glucose_chart",
    )
    await repo.save_meal(
        DEFAULT_PROFILE_ID,
        MealAnalysisResult(
            meal_id=uuid4(),
            recorded_at=meal_at,
            classification="FOOD_PHOTO",
            ai_model_used="test",
            items=[
                MealItemBreakdown(
                    name="oats",
                    estimated_grams=80,
                    calories=100,
                    carbs_g=20,
                    protein_g=4,
                    fat_g=2,
                )
            ],
        ),
    )
    assert repo.snapshot.glycemic_status == "diabetic"
    assert repo.snapshot.birth_date == date(1986, 11, 11)
    samples = await repo.load_glucose_samples(DEFAULT_PROFILE_ID, recorded - timedelta(hours=2))
    meals = await repo.load_meal_times(DEFAULT_PROFILE_ID, meal_at - timedelta(minutes=1))
    assert samples == [(recorded, 176)]
    assert meals == [meal_at]


def test_profile_birthday_and_status_change_the_live_chart() -> None:
    app = create_app()
    with TestClient(app) as client:
        _skip_live_database(client)
        before = client.get("/api/v1/glucose/chart").json()
        try:
            saved = client.post(
                "/api/v1/profile/preferences",
                json={"birth_date": _years_ago(40), "glycemic_status": "diabetic"},
            )
            assert saved.status_code == 200
            chart = client.get("/api/v1/glucose/chart").json()
            assert chart["glycemic_status"] == "diabetic"
            assert chart["status_label"] == "Diabetic"
            assert chart["age_years"] == 40
            assert chart["fasting_low"] == 80
            assert chart["fasting_high"] == 130
            assert chart["postprandial_low"] is None
            assert chart["postprandial_high"] == 180
            assert chart["floor_mg_dl"] == 40
            assert chart["ceiling_mg_dl"] == 250

            older = client.post(
                "/api/v1/profile/preferences",
                json={"birth_date": _years_ago(70), "glycemic_status": "diabetic"},
            )
            assert older.status_code == 200
            aged = client.get("/api/v1/glucose/chart").json()
            assert aged["age_years"] == 70
            assert aged["fasting_low"] == 90
            assert aged["fasting_high"] == 133
            assert aged["postprandial_high"] == 195
        finally:
            client.post(
                "/api/v1/profile/preferences",
                json={
                    "birth_date": before["birth_date"],
                    "glycemic_status": before["glycemic_status"],
                },
            )


def test_ingested_readings_become_dots_and_purge_removes_them() -> None:
    app = create_app()
    recorded = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    with TestClient(app) as client:
        _skip_live_database(client)
        ingested = client.post(
            "/api/v1/ingest/s26-batch",
            json=[
                {
                    "metric_type": "glucose",
                    "value": 187,
                    "unit": "mg/dL",
                    "recorded_at": recorded.isoformat(),
                    "source": "test_glucose_chart",
                }
            ],
        )
        assert ingested.status_code == 200
        chart = client.get("/api/v1/glucose/chart").json()
        assert _dot_at(chart["dots"], 187, recorded)
        assert chart["tir_24h_pct"] is not None

        purged = client.post(
            "/api/v1/admin/purge-test-data",
            json={"source_filter": "test_glucose_chart"},
        )
        assert purged.status_code == 200
        after = client.get("/api/v1/glucose/chart").json()
        assert not _dot_at(after["dots"], 187, recorded)


def test_floor_tunable_updates_the_chart_and_is_restored() -> None:
    app = create_app()
    with TestClient(app) as client:
        _skip_live_database(client)
        current = client.get("/api/v1/glucose/chart").json()
        original = current["floor_mg_dl"]
        replacement = 56 if original == 55 else 55
        try:
            patched = client.patch(
                "/api/v1/tunables",
                json={"key": "glucose.chart_floor_mg_dl", "value": replacement},
            )
            assert patched.status_code == 200
            updated = client.get("/api/v1/glucose/chart").json()
            assert updated["floor_mg_dl"] == replacement
        finally:
            client.patch(
                "/api/v1/tunables",
                json={"key": "glucose.chart_floor_mg_dl", "value": original},
            )


@pytest.mark.asyncio
async def test_saved_meals_do_not_leak_onto_another_profiles_chart() -> None:
    repo = TelemetryRepository()
    other_id = uuid4()
    recorded = datetime.now(UTC).replace(microsecond=0)
    meal = MealAnalysisResult(
        recorded_at=recorded,
        classification="FOOD_PHOTO",
        ai_model_used="gemini-test",
        items=[
            MealItemBreakdown(
                name="Toast",
                estimated_grams=40.0,
                calories=120,
                carbs_g=22.0,
                protein_g=4.0,
                fat_g=1.5,
            )
        ],
    )
    await repo.save_meal(other_id, meal)
    since = recorded - timedelta(hours=1)
    owner_meals = await repo.load_chart_meals(DEFAULT_PROFILE_ID, since)
    other_meals = await repo.load_chart_meals(other_id, since)
    assert all(item.meal_id != meal.meal_id for item in owner_meals)
    assert any(item.meal_id == meal.meal_id for item in other_meals)
