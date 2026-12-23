"""Shareable chart drill-down pages, periods, filters, and subject URLs."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from body_language.core.chart_explore import (
    ChartQuery,
    apply_glucose_query,
    dashboard_chart_path,
    parse_chart_query,
    parse_period,
    share_path,
)
from body_language.core.glucose_chart import (
    GlucoseSample,
    build_glucose_chart,
    default_glucose_settings,
)
from body_language.main import create_app

NOW = datetime(2026, 11, 11, 15, 0, tzinfo=UTC)


def test_period_tokens_and_default_windows() -> None:
    assert parse_period("1hr", "glucose") == "1hr"
    assert parse_period("1yr", "glucose") == "1yr"
    assert parse_period("nope", "glucose") == "24hr"
    assert parse_period(None, "spo2") == "1wk"
    assert parse_period(None, "body-fat") == "6mo"


def test_share_path_includes_subject_period_filter_and_sort() -> None:
    query = parse_chart_query(
        "glucose",
        subject="david",
        period="1wk",
        range_filter="out_of_range",
        context="postprandial",
        sort="value_desc",
        default_subject="david",
    )
    path = share_path(query)
    assert path.startswith("/charts/glucose?")
    assert "subject=david" in path
    assert "period=1wk" in path
    assert "range=out_of_range" in path
    assert "context=postprandial" in path
    assert "sort=value_desc" in path
    assert dashboard_chart_path("heart-rate", "david").startswith("/charts/heart-rate?")
    assert "subject=david" in dashboard_chart_path("heart-rate", "david")


def test_glucose_filter_and_sort_keep_shareable_query() -> None:
    chart = build_glucose_chart(
        samples=[
            GlucoseSample(recorded_at=NOW - timedelta(minutes=20), value_mg_dl=92),
            GlucoseSample(recorded_at=NOW - timedelta(minutes=10), value_mg_dl=188),
            GlucoseSample(recorded_at=NOW - timedelta(minutes=5), value_mg_dl=90),
        ],
        meal_times=[],
        birth_date=None,
        glycemic_status="normal",
        timezone_name="America/New_York",
        settings=default_glucose_settings(),
        now=NOW,
        chart_hours=1,
        sample_interval_minutes=1,
    )
    plotted, rows = apply_glucose_query(
        chart,
        ChartQuery(
            chart_id="glucose",
            subject="david",
            period="1hr",
            range_filter="out_of_range",
            context="all",
            sort="value_desc",
        ),
    )
    assert [dot.value_mg_dl for dot in plotted.dots] == [188]
    assert [row.value for row in rows] == [188.0]
    assert chart.chart_hours == 1
    assert chart.axis == "time"


def test_dashboard_charts_link_to_subject_drill_down_pages() -> None:
    app = create_app()
    with TestClient(app) as client:
        html = client.get("/").text
        assert 'href="/charts/glucose?subject=david&period=24hr' in html
        assert 'href="/charts/heart-rate?subject=david&period=24hr' in html
        assert 'href="/charts/spo2?subject=david&period=1wk' in html
        assert 'href="/charts/blood-pressure?subject=david&period=6mo' in html
        assert 'href="/charts/body-fat?subject=david&period=6mo' in html
        assert 'class="chart-drill"' in html


def test_chart_detail_page_and_api_honor_query_params() -> None:
    app = create_app()
    with TestClient(app) as client:
        page = client.get(
            "/charts/glucose",
            params={
                "subject": "david",
                "period": "6hr",
                "range": "in_range",
                "context": "fasting",
                "sort": "value_asc",
            },
        )
        assert page.status_code == 200
        html = page.text
        assert "Glucose // David" in html
        assert 'data-interactive-meals="true"' in html
        assert "Calories today" in html
        assert 'data-telemetry-id="glucose-calories-today"' in html
        assert 'data-period="1hr"' in html
        assert 'data-period="6hr"' in html
        assert 'data-period="1yr"' in html
        assert 'id="chart-subject"' in html
        assert "subject=david" in html
        assert "period=6hr" in html
        assert "range=in_range" in html
        assert "sort=value_asc" in html

        payload = client.get(
            "/api/v1/charts/glucose",
            params={
                "subject": "david",
                "period": "1hr",
                "range": "all",
                "sort": "time_desc",
            },
        ).json()
        assert payload["query"]["subject"] == "david"
        assert payload["query"]["period"] == "1hr"
        assert payload["glucose_chart"]["chart_hours"] == 1
        assert payload["share_path"].startswith("/charts/glucose?")
        assert "subject=david" in payload["share_path"]
        assert "period=1hr" in payload["share_path"]

        week = client.get("/api/v1/charts/heart-rate", params={"period": "1wk"}).json()
        assert week["query"]["period"] == "1wk"
        assert week["range_chart"]["window_label"] == "1 week"
        start = datetime.fromisoformat(week["range_chart"]["window_start"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(week["range_chart"]["window_end"].replace("Z", "+00:00"))
        assert timedelta(days=6, hours=23) <= (end - start) <= timedelta(days=7, minutes=1)


def test_unknown_chart_and_subject_return_404() -> None:
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/charts/not-a-chart").status_code == 404
        assert client.get("/api/v1/charts/glucose", params={"subject": "nobody"}).status_code == 404
