from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from body_language.core.oxygen import SAMSUNG_OXYGEN_SOURCE, SamsungOxygenRecord
from body_language.db.repository import DEFAULT_PROFILE_ID, TelemetryRepository
from body_language.main import create_app

_ENDPOINT = "/api/v1/ingest/samsung-oxygen"


def _point(at: datetime, value: int = 93) -> dict:
    return {
        "recorded_at": at.isoformat(),
        "value": value,
        "oxygen_interval": {
            "start": (at - timedelta(seconds=30)).isoformat(),
            "end": (at + timedelta(seconds=30)).isoformat(),
            "minimum": 86,
            "maximum": 98,
        },
    }


def test_samsung_changes_replace_intervals_and_preserve_spots(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BLUELABS_DATABASE_URL", "")
    monkeypatch.setenv("BLUELABS_DEXCOM_USERNAME", "")
    monkeypatch.setenv("BLUELABS_DEXCOM_PASSWORD", "")
    now = datetime.now(UTC).replace(microsecond=0)
    first = now - timedelta(minutes=45)
    second = first + timedelta(minutes=5)
    spot = second + timedelta(minutes=5)
    initial = {"uid": "session", "changed_at": now.isoformat(), "intervals": [_point(first)]}
    update = initial | {
        "changed_at": (now + timedelta(seconds=1)).isoformat(),
        "intervals": [_point(second), _point(spot)],
    }
    deleted = update | {"deleted": True, "intervals": []}
    app = create_app()
    with TestClient(app) as client:
        live = {"metric_type": "spo2", "unit": "%", "recorded_at": spot.isoformat(), "value": 99}
        legacy = live | _point(first) | {"source": SAMSUNG_OXYGEN_SOURCE}
        assert client.post("/api/v1/ingest/s26-batch", json=[live]).status_code == 200
        assert client.post("/api/v1/ingest/s26-batch?history=true", json=[legacy]).status_code == 200

        def chart_values() -> list[tuple[int, bool]]:
            return [
                (dot["value"], dot["oxygen_interval"] is not None)
                for dot in client.get("/api/v1/vitals/charts").json()["spo2"]["dots"]
            ]

        for _ in range(2):
            assert client.post(_ENDPOINT, json=[initial]).json() == {
                "reconciled": True, "ingested_count": 1,
            }
        assert chart_values() == [(93, True), (99, False)]
        assert client.post(_ENDPOINT, json=[update]).status_code == 200
        assert client.post(_ENDPOINT, json=[initial]).json()["ingested_count"] == 0
        updated_dots = client.get("/api/v1/vitals/charts").json()["spo2"]["dots"]
        assert datetime.fromisoformat(updated_dots[0]["recorded_at"]) == second
        assert chart_values() == [(93, True), (99, False)]
        assert client.post(_ENDPOINT, json=[deleted]).status_code == 200
        assert client.post(_ENDPOINT, json=[update]).json()["ingested_count"] == 0
        assert chart_values() == [(99, False)]
        assert app.state.repository.snapshot.watch_spo2_display == "99%"
        assert client.post(_ENDPOINT, json=[deleted | {"intervals": [_point(first)]}]).status_code == 422


@pytest.mark.asyncio
async def test_samsung_source_uid_is_scoped_to_each_profile_and_not_to_measurement_age() -> None:
    repo = TelemetryRepository()
    now = datetime.now(UTC)
    old = now - timedelta(days=14)
    other = uuid4()
    record = SamsungOxygenRecord.model_validate({
        "uid": "same-sdk-id", "changed_at": now, "intervals": [_point(old)],
    })
    for profile in (DEFAULT_PROFILE_ID, other):
        assert await repo.reconcile_samsung_oxygen(profile, [record]) == 1
    tombstone = record.model_copy(update={"intervals": [], "deleted": True})
    await repo.reconcile_samsung_oxygen(DEFAULT_PROFILE_ID, [tombstone])
    assert await repo.load_oxygen_samples(DEFAULT_PROFILE_ID, old) == []
    assert len(await repo.load_oxygen_samples(other, old)) == 1


@pytest.mark.asyncio
async def test_spot_spo2_cannot_hide_samsung_interval_in_memory() -> None:
    repo = TelemetryRepository()
    now = datetime.now(UTC).replace(microsecond=0)
    midpoint = now - timedelta(minutes=20)
    record = SamsungOxygenRecord.model_validate({
        "uid": "sleep-interval", "changed_at": now, "intervals": [_point(midpoint, 93)],
    })
    assert await repo.reconcile_samsung_oxygen(DEFAULT_PROFILE_ID, [record]) == 1
    await repo.record_vital(
        DEFAULT_PROFILE_ID, "spo2", 99.0, "%", midpoint, source="galaxy_watch_9"
    )
    await repo.record_history_batch(
        DEFAULT_PROFILE_ID,
        glucose=[],
        vitals=[(midpoint, "spo2", 98.0, "%", "s26_ultra")],
    )
    samples = await repo.load_oxygen_samples(DEFAULT_PROFILE_ID, midpoint - timedelta(minutes=1))
    assert len(samples) == 1
    recorded_at, value, interval = samples[0]
    assert recorded_at == midpoint
    assert value == 93.0
    assert interval is not None


@pytest.mark.asyncio
async def test_out_of_window_spot_keeps_overlapping_samsung_interval() -> None:
    repo = TelemetryRepository()
    now = datetime.now(UTC).replace(microsecond=0)
    midpoint = now - timedelta(minutes=20)
    await repo.record_vital(
        DEFAULT_PROFILE_ID, "spo2", 99.0, "%", midpoint, source="galaxy_watch_9"
    )
    record = SamsungOxygenRecord.model_validate({
        "uid": "overlap-interval", "changed_at": now, "intervals": [_point(midpoint, 93)],
    })
    assert await repo.reconcile_samsung_oxygen(DEFAULT_PROFILE_ID, [record]) == 1
    samples = await repo.load_oxygen_samples(
        DEFAULT_PROFILE_ID, midpoint + timedelta(seconds=10)
    )
    assert len(samples) == 1
    recorded_at, value, interval = samples[0]
    assert recorded_at == midpoint
    assert value == 93.0
    assert interval is not None
