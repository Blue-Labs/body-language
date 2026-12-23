"""Heart-rate, SpO2, and body-fat range charts."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from body_language.core.vital_ranges import (
    ContextSample,
    TimedSample,
    VitalRangeSettings,
    body_fat_cutoffs,
    build_vital_charts,
    resting_heart_rate_band,
    running_daily_step_totals,
    spo2_marker,
    step_history_since,
)
from body_language.main import create_app

NOW = datetime(2026, 11, 11, 15, 0, tzinfo=UTC)
TODAY = date(2026, 11, 11)
ZONE = "America/New_York"


def _at(hour: int, minute: int, value: float) -> TimedSample:
    return TimedSample(
        recorded_at=datetime(2026, 11, 11, hour, minute, tzinfo=UTC),
        value=value,
    )


def _charts(**kwargs):
    defaults = {
        "heart_rate": [],
        "spo2": [],
        "body_fat": [],
        "birth_date": date(1981, 11, 11),
        "biological_sex": "male",
        "timezone_name": ZONE,
        "settings": VitalRangeSettings(),
        "now": NOW,
    }
    defaults.update(kwargs)
    return build_vital_charts(**defaults)


def test_daily_charts_share_the_same_clock() -> None:
    heart = _charts(heart_rate=[_at(14, 0, 72)]).heart_rate
    assert heart.window_end == NOW
    assert heart.window_start == NOW - timedelta(hours=24)
    assert heart.axis == "time"


def test_aha_resting_heart_rate_follows_age() -> None:
    settings = VitalRangeSettings()
    assert resting_heart_rate_band(date(1986, 11, 11), TODAY, settings)[:2] == (60, 100)
    assert resting_heart_rate_band(date(2024, 11, 11), TODAY, settings)[:2] == (98, 140)
    assert resting_heart_rate_band(date(2022, 11, 11), TODAY, settings)[:2] == (80, 120)
    assert resting_heart_rate_band(date(2018, 6, 1), TODAY, settings)[:2] == (75, 118)
    assert resting_heart_rate_band(date(2026, 6, 1), TODAY, settings)[:2] == (100, 180)
    assert resting_heart_rate_band(date(2026, 11, 1), TODAY, settings)[:2] == (100, 205)
    assert resting_heart_rate_band(None, TODAY, settings)[:2] == (60, 100)

    adult = settings.model_copy(update={"heart_rate_adult_low": 50, "heart_rate_adult_high": 90})
    assert resting_heart_rate_band(date(1986, 11, 11), TODAY, adult)[:2] == (50, 90)
    assert resting_heart_rate_band(date(2022, 11, 11), TODAY, adult)[:2] == (80, 120)


def test_heart_rate_chart_marks_exertion_outside_the_resting_band() -> None:
    chart = _charts(heart_rate=[_at(14, 0, 72), _at(14, 2, 68), _at(14, 10, 132)]).heart_rate
    assert [(dot.value, dot.marker) for dot in chart.dots] == [
        (68, "in_range"),
        (132, "out_of_range"),
    ]
    assert chart.bands[0].label == "Resting 60–100"
    assert "AHA awake range" in chart.range_note
    assert chart.today_pct == 50
    assert chart.window_pct == 50


def test_spo2_bands_separate_normal_low_and_hypoxemia() -> None:
    assert spo2_marker(98, VitalRangeSettings()) == "in_range"
    assert spo2_marker(92, VitalRangeSettings()) == "caution"
    assert spo2_marker(88, VitalRangeSettings()) == "out_of_range"
    chart = _charts(spo2=[_at(14, 0, 97), _at(14, 10, 92), _at(14, 20, 88)]).spo2
    assert [dot.marker for dot in chart.dots] == ["in_range", "caution", "out_of_range"]
    assert [band.label for band in chart.bands] == ["Low 90–94", "Normal 95–100"]
    assert chart.today_pct == 33
    assert "hypoxemia" in chart.range_note


def test_gallagher_body_fat_ranges_follow_age_and_sex() -> None:
    assert body_fat_cutoffs(45, "male")[:4] == ("male", 11, 21, 27)
    assert body_fat_cutoffs(30, "female")[:4] == ("female", 21, 32, 38)
    assert body_fat_cutoffs(70, "male")[:4] == ("male", 13, 24, 29)
    _sex, low, high, overweight, extra = body_fat_cutoffs(16, "male")
    assert (low, high, overweight) == (8, 19, 24)
    assert "20–39" in extra

    male = _charts(body_fat=[_at(14, 0, 18.4), _at(14, 30, 26), _at(15, 0, 31)]).body_fat
    assert [dot.marker for dot in male.dots] == ["in_range", "caution", "out_of_range"]
    assert male.bands[0].label == "Healthy 11–21"
    assert male.show_today is False
    assert male.window_label == "90 days"
    assert "Gallagher et al., 2000" in male.range_note

    female = _charts(biological_sex="female", body_fat=[_at(14, 0, 18.4)]).body_fat
    assert female.dots[0].marker == "out_of_range"
    assert female.bands[0].label == "Healthy 23–33"


def test_walking_and_exercise_raise_the_heart_rate_ceiling() -> None:
    moment = datetime(2026, 11, 11, 14, 5, tzinfo=UTC)
    walking_steps = [
        TimedSample(recorded_at=moment - timedelta(minutes=5), value=1000),
        TimedSample(recorded_at=moment, value=1250),
    ]
    walking = _charts(
        heart_rate=[TimedSample(recorded_at=moment, value=110)],
        steps=walking_steps,
    ).heart_rate
    assert walking.dots[0].marker == "in_range"
    assert walking.dots[0].context == "walking"
    assert walking.spans
    assert "Walking raises the ceiling" in walking.range_note

    resting = _charts(heart_rate=[TimedSample(recorded_at=moment, value=110)]).heart_rate
    assert resting.dots[0].marker == "out_of_range"
    assert resting.dots[0].context == "rest"

    running_steps = [
        TimedSample(recorded_at=moment - timedelta(minutes=5), value=100),
        TimedSample(recorded_at=moment, value=700),
    ]
    hard = _charts(
        heart_rate=[
            TimedSample(recorded_at=moment, value=150),
            TimedSample(recorded_at=moment + timedelta(minutes=5), value=170),
        ],
        steps=running_steps,
    ).heart_rate
    assert [dot.marker for dot in hard.dots] == ["in_range", "out_of_range"]

    labeled_only = _charts(
        heart_rate=[TimedSample(recorded_at=moment, value=140)],
        context=[ContextSample(recorded_at=moment, posture="EXERCISING")],
    ).heart_rate
    assert labeled_only.dots[0].marker == "out_of_range"


def test_spo2_spot_check_outside_a_day_still_draws() -> None:
    recent = _charts(spo2=[TimedSample(recorded_at=NOW - timedelta(hours=25), value=92)]).spo2
    assert [dot.value for dot in recent.dots] == [92]
    assert recent.window_label == "7 days"

    narrow = VitalRangeSettings(spo2_chart_hours=24)
    included = _charts(
        spo2=[TimedSample(recorded_at=NOW - timedelta(hours=25), value=92)],
        settings=narrow,
    ).spo2
    assert [dot.value for dot in included.dots] == [92]

    stale = _charts(
        spo2=[TimedSample(recorded_at=NOW - timedelta(days=40), value=92)],
        settings=narrow,
    ).spo2
    assert stale.dots == []


def test_dashboard_renders_the_three_range_charts() -> None:
    app = create_app()
    with TestClient(app) as client:
        html = client.get("/").text
        assert 'id="heart-rate-chart"' in html
        assert 'id="spo2-chart"' in html
        assert 'id="body-fat-chart"' in html
        assert 'id="blood-pressure-chart"' in html
        assert "systolic under 120" in html
        assert "AHA awake range" in html
        assert "hypoxemia" in html
        assert "Gallagher et al., 2000" in html


def _skip_live_database(client: TestClient) -> None:
    if client.app.state.repository.db_available:
        pytest.skip("live database is connected; chart fixtures are not written")


def test_ingested_vitals_and_scale_land_on_the_range_charts() -> None:
    app = create_app()
    recorded = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    with TestClient(app) as client:
        _skip_live_database(client)
        ingested = client.post(
            "/api/v1/ingest/s26-batch",
            json=[
                {
                    "metric_type": "heart_rate",
                    "value": 72,
                    "unit": "bpm",
                    "recorded_at": recorded.isoformat(),
                    "source": "test_vital_ranges",
                },
                {
                    "metric_type": "spo2",
                    "value": 97,
                    "unit": "%",
                    "recorded_at": recorded.isoformat(),
                    "source": "test_vital_ranges",
                },
            ],
        )
        assert ingested.status_code == 200
        charts = client.get("/api/v1/vitals/charts").json()
        assert any(
            dot["value"] == 72 and dot["marker"] == "in_range"
            for dot in charts["heart_rate"]["dots"]
        )
        assert any(
            dot["value"] == 97 and dot["marker"] == "in_range" for dot in charts["spo2"]["dots"]
        )

        weighed = client.post(
            "/api/v1/ingest/scale-ble",
            json={"manufacturer_hex": bytes([0xAC, 0x02, 0x20, 0x3A, 0x01, 0xEF, 0x01]).hex()},
        )
        assert weighed.status_code == 200
        body_fat = weighed.json()["bia_comparison"]["calculated"]["body_fat_pct"]
        after = client.get("/api/v1/vitals/charts").json()
        assert any(
            abs(dot["value"] - round(body_fat, 1)) < 0.05 for dot in after["body_fat"]["dots"]
        )


def test_samsung_sleep_oxygen_keeps_intervals_and_spot_readings_on_the_chart() -> None:
    app = create_app()
    base = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=2)
    rows = []
    for minute in (1, 3):
        middle = base + timedelta(minutes=minute)
        rows.append({
            "metric_type": "spo2",
            "value": 93,
            "unit": "%",
            "recorded_at": middle.isoformat(),
            "source": "samsung_sleep_oxygen",
            "oxygen_interval": {
                "start": (middle - timedelta(seconds=45)).isoformat(),
                "end": (middle + timedelta(seconds=45)).isoformat(),
                "minimum": 86,
                "maximum": 98,
            },
        })
    spot = {
        "metric_type": "spo2",
        "value": 97,
        "unit": "%",
        "recorded_at": (base + timedelta(hours=1)).isoformat(),
    }
    with TestClient(app) as client:
        _skip_live_database(client)
        assert client.post("/api/v1/ingest/s26-batch", json=[spot]).status_code == 200
        url = "/api/v1/ingest/s26-batch?history=true"
        for _ in range(2):
            assert client.post(url, json=rows).json() == {"ingested_count": 2, "history": True}
        dots = client.get("/api/v1/vitals/charts").json()["spo2"]["dots"]
        assert len(dots) == 3
        for dot, row in zip(dots, rows, strict=False):
            bounds = dot["oxygen_interval"]
            assert datetime.fromisoformat(bounds["start"]) == datetime.fromisoformat(
                row["oxygen_interval"]["start"]
            )
            assert datetime.fromisoformat(bounds["end"]) == datetime.fromisoformat(
                row["oxygen_interval"]["end"]
            )
            assert (dot["value"], bounds["minimum"], bounds["maximum"]) == (93, 86, 98)
        assert dots[-1]["oxygen_interval"] is None
        assert app.state.repository.snapshot.watch_spo2_display == "97%"
        assert client.post(url, json=[rows[0] | {"value": 99}]).status_code == 422
        assert client.post(url, json=[rows[0] | {"metric_type": "steps"}]).status_code == 422
        assert client.post("/api/v1/ingest/s26-batch", json=rows).status_code == 422


def test_history_backfill_keeps_the_live_card_and_the_older_samples() -> None:
    app = create_app()
    live = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    older = live - timedelta(hours=2)
    with TestClient(app) as client:
        _skip_live_database(client)
        current = client.post(
            "/api/v1/ingest/s26-batch",
            json=[
                {
                    "metric_type": "heart_rate",
                    "value": 80,
                    "unit": "bpm",
                    "recorded_at": live.isoformat(),
                    "source": "test_history",
                },
                {
                    "metric_type": "steps",
                    "value": 9000,
                    "unit": "steps",
                    "recorded_at": live.isoformat(),
                    "source": "test_history",
                },
                {
                    "metric_type": "glucose",
                    "value": 110,
                    "unit": "mg/dL",
                    "recorded_at": live.isoformat(),
                    "source": "test_history",
                },
            ],
        )
        assert current.status_code == 200
        imported = client.post(
            "/api/v1/ingest/s26-batch",
            params={"history": "true"},
            json=[
                {
                    "metric_type": "heart_rate",
                    "value": 61,
                    "unit": "bpm",
                    "recorded_at": older.isoformat(),
                    "source": "test_history",
                },
                {
                    "metric_type": "heart_rate",
                    "value": 62,
                    "unit": "bpm",
                    "recorded_at": older.isoformat(),
                    "source": "test_history",
                },
                {
                    "metric_type": "steps",
                    "value": 15,
                    "unit": "steps",
                    "recorded_at": older.isoformat(),
                    "source": "test_history",
                },
                {
                    "metric_type": "glucose",
                    "value": 240,
                    "unit": "mg/dL",
                    "recorded_at": older.isoformat(),
                    "source": "test_history",
                },
            ],
        )
        assert imported.status_code == 200
        body = imported.json()
        assert body["history"] is True
        assert body["ingested_count"] == 3
        page = client.get("/").text
        assert 'data-telemetry-id="watch-hr-current">80 bpm' in page
        assert 'data-telemetry-id="watch-steps-current">9,000' in page
        assert 'data-telemetry-id="glucose-current">110 mg/dL' in page
        vitals = client.get("/api/v1/vitals/charts").json()
        heart = [dot["value"] for dot in vitals["heart_rate"]["dots"]]
        assert 62 in heart
        assert 80 in heart
        assert 61 not in heart
        glucose = client.get("/api/v1/glucose/chart").json()
        glucose_values = [dot["value_mg_dl"] for dot in glucose["dots"]]
        assert 240 in glucose_values
        assert 110 in glucose_values


def test_blood_pressure_pair_shows_on_the_watch_card() -> None:
    app = create_app()
    recorded = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    older = recorded - timedelta(days=2)
    with TestClient(app) as client:
        _skip_live_database(client)
        current = client.post(
            "/api/v1/ingest/s26-batch",
            json=[
                {
                    "metric_type": "blood_pressure_systolic",
                    "value": 118,
                    "unit": "mmHg",
                    "recorded_at": recorded.isoformat(),
                    "source": "test_bp",
                },
                {
                    "metric_type": "blood_pressure_diastolic",
                    "value": 76,
                    "unit": "mmHg",
                    "recorded_at": recorded.isoformat(),
                    "source": "test_bp",
                },
            ],
        )
        assert current.status_code == 200
        assert 'data-telemetry-id="watch-bp-current">118/76' in client.get("/").text
        imported = client.post(
            "/api/v1/ingest/s26-batch",
            params={"history": "true"},
            json=[
                {
                    "metric_type": "blood_pressure_systolic",
                    "value": 140,
                    "unit": "mmHg",
                    "recorded_at": older.isoformat(),
                    "source": "test_bp",
                },
                {
                    "metric_type": "blood_pressure_diastolic",
                    "value": 90,
                    "unit": "mmHg",
                    "recorded_at": older.isoformat(),
                    "source": "test_bp",
                },
            ],
        )
        assert imported.status_code == 200
        assert imported.json()["ingested_count"] == 2
        assert 'data-telemetry-id="watch-bp-current">118/76' in client.get("/").text
        pressure = client.get("/api/v1/vitals/charts").json()["blood_pressure"]
        assert any(dot["value"] == 118 and dot["series"] == "systolic" for dot in pressure["dots"])
        assert any(dot["value"] == 76 and dot["series"] == "diastolic" for dot in pressure["dots"])
        assert any(dot["value"] == 140 and dot["series"] == "systolic" for dot in pressure["dots"])
        assert pressure["today_pct"] == 100
        assert pressure["window_pct"] == 50
        assert {guide["value"] for guide in pressure["guides"]} == {120, 80}


def test_heart_rate_chart_builds_steps_per_minute_line_points() -> None:
    t0 = datetime(2026, 11, 11, 14, 0, tzinfo=UTC)
    t1 = t0 + timedelta(minutes=5)
    t2 = t0 + timedelta(minutes=10)
    t3 = t0 + timedelta(minutes=15)
    chart = _charts(
        heart_rate=[
            TimedSample(recorded_at=t1, value=74),
            TimedSample(recorded_at=t2, value=108),
            TimedSample(recorded_at=t3, value=142),
        ],
        steps=[
            TimedSample(recorded_at=t0, value=250),
            TimedSample(recorded_at=t1, value=250),
            TimedSample(recorded_at=t2, value=500),
            TimedSample(recorded_at=t3, value=1100),
        ],
    ).heart_rate
    assert chart.step_rate_max == 100.0
    assert [(pt.recorded_at, pt.steps_per_min) for pt in chart.step_rate_points] == [
        (t1, 0.0),
        (t2, 50.0),
        (t3, 120.0),
    ]
    assert [(balloon.recorded_at, balloon.steps) for balloon in chart.step_day_balloons] == [
        (NOW, 1100),
    ]


def test_heart_rate_chart_pins_daily_step_totals_to_midnight() -> None:
    yesterday_end = datetime(2026, 11, 11, 4, 59, 59, tzinfo=UTC)
    today_morning = datetime(2026, 11, 11, 14, 0, tzinfo=UTC)
    today_later = datetime(2026, 11, 11, 14, 40, tzinfo=UTC)
    charts = _charts(
        heart_rate=[TimedSample(recorded_at=today_morning, value=72)],
        steps=[
            TimedSample(recorded_at=yesterday_end, value=12345),
            TimedSample(recorded_at=today_morning, value=250),
            TimedSample(recorded_at=today_later, value=1880),
        ],
    )
    assert [
        (balloon.recorded_at, balloon.steps) for balloon in charts.heart_rate.step_day_balloons
    ] == [
        (datetime(2026, 11, 11, 5, 0, tzinfo=UTC), 12345),
        (NOW, 1880),
    ]
    assert charts.spo2.step_day_balloons == []
    window_start = NOW - timedelta(hours=24)
    assert step_history_since(window_start, 10, ZONE) == datetime(2026, 11, 10, 5, 0, tzinfo=UTC)


def test_heart_rate_chart_keeps_yesterday_total_just_after_midnight() -> None:
    just_after_midnight = datetime(2026, 12, 20, 5, 33, tzinfo=UTC)
    charts = _charts(
        now=just_after_midnight,
        heart_rate=[TimedSample(recorded_at=just_after_midnight, value=72)],
        steps=[
            TimedSample(recorded_at=datetime(2026, 12, 20, 4, 10, tzinfo=UTC), value=6376),
            TimedSample(recorded_at=datetime(2026, 12, 20, 5, 20, tzinfo=UTC), value=604),
        ],
    )
    assert [
        (balloon.recorded_at, balloon.steps) for balloon in charts.heart_rate.step_day_balloons
    ] == [
        (datetime(2026, 12, 20, 5, 0, tzinfo=UTC), 6376),
        (just_after_midnight, 604),
    ]


def test_heart_rate_week_chart_pins_a_chip_to_every_midnight() -> None:
    just_after_midnight = datetime(2026, 12, 20, 5, 33, tzinfo=UTC)
    charts = _charts(
        now=just_after_midnight,
        window=timedelta(days=7),
        heart_rate=[TimedSample(recorded_at=just_after_midnight, value=72)],
        steps=[
            TimedSample(recorded_at=datetime(2026, 12, 18, 4, 0, tzinfo=UTC), value=4100),
            TimedSample(recorded_at=datetime(2026, 12, 19, 4, 0, tzinfo=UTC), value=5200),
            TimedSample(recorded_at=datetime(2026, 12, 20, 4, 10, tzinfo=UTC), value=6376),
            TimedSample(recorded_at=datetime(2026, 12, 20, 5, 20, tzinfo=UTC), value=604),
        ],
    )
    assert [
        (balloon.recorded_at, balloon.steps) for balloon in charts.heart_rate.step_day_balloons
    ] == [
        (datetime(2026, 12, 18, 5, 0, tzinfo=UTC), 4100),
        (datetime(2026, 12, 19, 5, 0, tzinfo=UTC), 5200),
        (datetime(2026, 12, 20, 5, 0, tzinfo=UTC), 6376),
        (just_after_midnight, 604),
    ]


def test_daily_step_total_keeps_the_higher_device_count() -> None:
    morning = datetime(2026, 11, 11, 14, 0, tzinfo=UTC)
    later = datetime(2026, 11, 11, 14, 40, tzinfo=UTC)
    charts = _charts(
        heart_rate=[TimedSample(recorded_at=morning, value=72)],
        steps=[
            TimedSample(recorded_at=morning, value=2328),
            TimedSample(recorded_at=later, value=658),
        ],
    )
    assert [
        (balloon.recorded_at, balloon.steps) for balloon in charts.heart_rate.step_day_balloons
    ] == [
        (NOW, 2328),
    ]
    totals = running_daily_step_totals(
        [
            TimedSample(recorded_at=morning, value=2328),
            TimedSample(recorded_at=later, value=658),
        ],
        ZONE,
    )
    assert [sample.value for sample in totals] == [2328.0, 2328.0]


def test_hud_keeps_the_higher_daily_step_total_after_a_lower_sample() -> None:
    app = create_app()
    earlier = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=8)
    later = earlier + timedelta(minutes=3)
    with TestClient(app) as client:
        first = client.post(
            "/api/v1/ingest/s26-batch",
            json=[
                {
                    "metric_type": "steps",
                    "value": 2328,
                    "unit": "steps",
                    "recorded_at": earlier.isoformat(),
                    "source": "galaxy_watch_9",
                }
            ],
        )
        second = client.post(
            "/api/v1/ingest/s26-batch",
            json=[
                {
                    "metric_type": "steps",
                    "value": 658,
                    "unit": "steps",
                    "recorded_at": later.isoformat(),
                    "source": "s26_phone",
                }
            ],
        )
        assert first.status_code == 200
        assert second.status_code == 200
        html = client.get("/").text
        assert 'data-telemetry-id="watch-steps-current">2,328' in html
        charts = client.get("/api/v1/vitals/charts").json()
        balloons = charts["heart_rate"]["step_day_balloons"]
        assert balloons
        assert balloons[-1]["steps"] == 2328


def test_hud_and_chart_take_the_higher_valid_daily_total_without_retaining_a_bad_peak() -> None:
    app = create_app()
    now = datetime.now(ZoneInfo(ZONE))
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    interval = (now.astimezone(UTC) - start) / 10

    with TestClient(app) as client:
        def ingest(index: int, value: int, source: str) -> None:
            response = client.post(
                "/api/v1/ingest/s26-batch",
                json=[{
                    "metric_type": "steps",
                    "value": value,
                    "unit": "steps",
                    "recorded_at": (start + index * interval).isoformat(),
                    "source": source,
                }],
            )
            assert response.status_code == 200

        def assert_steps(total: int) -> None:
            html = client.get("/").text
            assert f'data-telemetry-id="watch-steps-current">{total:,}<' in html
            charts = client.get("/api/v1/vitals/charts").json()
            assert charts["heart_rate"]["step_day_balloons"][-1]["steps"] == total

        ingest(1, 6963, "health_connect")  # Old app incorrectly mixed overlapping streams.
        ingest(2, 3057, "wear_os_daily")
        assert_steps(3057)
        ingest(3, 4374, "samsung_health_daily")
        ingest(4, 6963, "health_connect_daily")  # Samsung's own total replaces the mixed fallback.
        assert_steps(4374)
        ingest(6, 4800, "wear_os_daily")  # Walked without the phone.
        ingest(5, 4600, "wear_os_daily")  # An older watch message arrived late.
        ingest(7, 4550, "samsung_health_daily")  # A newer but still lagging phone sync.
        assert_steps(4800)
        ingest(8, 4900, "samsung_health_daily")
        assert_steps(4900)
        ingest(9, 4750, "samsung_health_daily")  # Phone corrected its own count; watch still leads.
        assert_steps(4800)
