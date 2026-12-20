"""Phase 3 unit tests: Two-pass AI meal vision & portion slider, Ablegrid BLE parser,
Dexcom Clarity CSV parser, and 2D/3D Polygon Geofence & Posture classifier.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from bleak.backends.scanner import AdvertisementData
from fastapi.testclient import TestClient

from body_language.core.websocket_bus import ConnectionHub
from body_language.db.repository import DEFAULT_PROFILE_ID, TelemetryRepository
from body_language.ingestion.context_geofence import (
    ContextTelemetryPayload,
    GeofencePolygon,
    classify_posture_and_geofence,
)
from body_language.ingestion.contracts import TelemetryBus
from body_language.ingestion.dexcom_poller import (
    DexcomSharePoller,
    arrow_for_rate,
    arrow_for_trend,
    parse_dexcom_clarity_csv,
    publish_glucose_reading,
    rate_for_arrow,
)
from body_language.ingestion.scale_ble_daemon import (
    ASCALE_X_COMPANY_ID,
    AblegridScaleScannerDaemon,
    RawScaleBroadcast,
    extract_ablegrid_frame_from_manufacturer_data,
    parse_ablegrid_fi2016lb_payload,
    parse_ascale_x_manufacturer_value,
)
from body_language.ingestion.scale_gatt import (
    is_scale_idle_notification,
    parse_fitdays_notification,
)
from body_language.ingestion.scale_source import (
    AblegridScaleSource,
    BodyCompositionSubscriber,
)
from body_language.ingestion.watch_ble import (
    advertises_heart_rate,
    parse_heart_rate_measurement,
)
from body_language.main import create_app


# ---------------------------------------------------------------------------
# 1. Two-Pass AI Meal Vision & Portion Ratio Adjustment Tests
# ---------------------------------------------------------------------------
def test_meal_vision_and_live_portion_adjustment() -> None:
    app = create_app()
    with TestClient(app) as client:
        # 1. Analyze food photo
        res = client.post(
            "/api/v1/meals/analyze",
            json={
                "image_b64": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
                "hint_classification": "FOOD_PHOTO",
            },
        )
        assert res.status_code == 200
        data = res.json()
        meal_id = data["meal_id"]
        base_cals = data["base_totals"]["calories"]
        assert base_cals == 575  # 380 (Salmon) + 195 (Rice)

        # 2. User only ate 50% of the meal -> effective macros scale by 0.5
        patch_half = client.patch(
            f"/api/v1/meals/{meal_id}/portion",
            json={"consumed_ratio": 0.5},
        )
        assert patch_half.status_code == 200
        eff_half = patch_half.json()["effective_macros"]
        assert eff_half["effective_calories"] == round(base_cals * 0.5)

        # 3. User didn't eat the rice at all and ate 100% of the salmon
        patch_no_rice = client.patch(
            f"/api/v1/meals/{meal_id}/portion",
            json={
                "consumed_ratio": 1.0,
                "item_inclusions": {"Steamed Jasmine Rice": False},
            },
        )
        assert patch_no_rice.status_code == 200
        eff_salmon_only = patch_no_rice.json()["effective_macros"]
        assert eff_salmon_only["effective_calories"] == 380
        assert eff_salmon_only["effective_carbs_g"] == 0.0


# ---------------------------------------------------------------------------
# 2. Ablegrid FI2016LB BLE Advertisement Parser & Endpoint Tests
# ---------------------------------------------------------------------------
def test_ablegrid_ble_payload_decoder_and_endpoint() -> None:
    # Construct a 7-byte Fitdays/Icomon frame:
    # Header: 0xAC 0x02 | Weight: 82.50 kg (8250 = 0x203A) | Impedance: 495 Ohms (0x01EF) | Stabilized: 0x01
    frame = bytes([0xAC, 0x02, 0x20, 0x3A, 0x01, 0xEF, 0x01])
    parsed = parse_ablegrid_fi2016lb_payload(frame, device_mac="AA:BB:CC:DD:EE:FF", rssi_dbm=-68)
    assert parsed is not None
    assert parsed.weight_kg == 82.50
    assert parsed.impedance_ohms == 495
    assert parsed.is_stabilized is True

    app = create_app()
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/ingest/scale-ble",
            json={
                "manufacturer_hex": frame.hex(),
                "fitdays_body_fat_pct": 19.2,
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["ble_broadcast"]["weight_kg"] == 82.5
        assert body["bia_comparison"]["fitdays_body_fat_pct"] == 19.2
        assert body["bia_comparison"]["delta_body_fat_pct"] is not None

        status_res = client.get("/api/v1/ingest/scale-ble/status")
        assert status_res.status_code == 200
        status_body = status_res.json()
        assert "status" in status_body
        assert status_body["adapter"] is None


async def test_ablegrid_scale_scanner_daemon_debounce_and_impedance_upgrade() -> None:
    committed: list[tuple[RawScaleBroadcast, str]] = []

    async def _on_reading(bcast: RawScaleBroadcast, raw_hex: str) -> None:
        committed.append((bcast, raw_hex))

    daemon = AblegridScaleScannerDaemon(
        on_stabilized_reading=_on_reading,
        target_mac="AA:BB:CC:DD:EE:FF",
        min_rssi_dbm=-85,
        debounce_seconds=30.0,
    )
    t0 = datetime(2026, 11, 2, 18, 0, 0, tzinfo=UTC)

    # 1. Unstabilized frame (status = 0x00) -> ignored
    unstabilized = bytes([0xAC, 0x02, 0x20, 0x3A, 0x00, 0x00, 0x00])
    r1 = await daemon.process_raw_advertisement(
        unstabilized, device_mac="AA:BB:CC:DD:EE:FF", rssi_dbm=-70, recorded_at=t0
    )
    assert r1 is None
    assert len(committed) == 0

    # 2. Stabilized weight lock without impedance yet (status = 0x01, impedance = 0) -> committed
    locked_no_imp = bytes([0xAC, 0x02, 0x20, 0x3A, 0x00, 0x00, 0x01])
    r2 = await daemon.process_raw_advertisement(
        locked_no_imp,
        device_mac="AA:BB:CC:DD:EE:FF",
        rssi_dbm=-70,
        recorded_at=t0 + timedelta(seconds=2),
    )
    assert r2 is not None
    assert r2.impedance_ohms is None
    assert len(committed) == 1

    # 3. Duplicate no-impedance frame 1s later -> debounced
    r3 = await daemon.process_raw_advertisement(
        locked_no_imp,
        device_mac="AA:BB:CC:DD:EE:FF",
        rssi_dbm=-70,
        recorded_at=t0 + timedelta(seconds=3),
    )
    assert r3 is None
    assert len(committed) == 1

    # 4. Stabilized frame WITH impedance (495 Ohms) 2s later -> allowed as impedance upgrade!
    locked_with_imp = bytes([0xAC, 0x02, 0x20, 0x3A, 0x01, 0xEF, 0x01])
    r4 = await daemon.process_raw_advertisement(
        locked_with_imp,
        device_mac="AA:BB:CC:DD:EE:FF",
        rssi_dbm=-70,
        recorded_at=t0 + timedelta(seconds=4),
    )
    assert r4 is not None
    assert r4.impedance_ohms == 495
    assert len(committed) == 2

    # 5. Repeated stabilized + impedance frame 3s later -> debounced
    r5 = await daemon.process_raw_advertisement(
        locked_with_imp,
        device_mac="AA:BB:CC:DD:EE:FF",
        rssi_dbm=-70,
        recorded_at=t0 + timedelta(seconds=7),
    )
    assert r5 is None
    assert len(committed) == 2

    # 6. Verify BlueZ split (company_id, payload) reconstruction
    company_id = int.from_bytes(locked_with_imp[:2], byteorder="little")
    reconstructed = extract_ablegrid_frame_from_manufacturer_data({company_id: locked_with_imp[2:]})
    assert reconstructed == locked_with_imp


def test_ascale_x_manufacturer_value_matches_captured_broadcast() -> None:
    """The live A-Scale X frame from 10:96:1A:5F:2A:75, company id 0x28AC.

    Status 0x00 is an in-progress advertisement, so it must not count as locked.
    """
    payload = bytes.fromhex("752a5f1a961000711e5a040507")
    parsed = parse_ascale_x_manufacturer_value(
        payload, device_mac="10:96:1A:5F:2A:75", rssi_dbm=-74
    )
    assert parsed is not None
    assert parsed.weight_kg == 77.93
    assert parsed.impedance_ohms == 1114
    assert parsed.is_stabilized is False

    framed = extract_ablegrid_frame_from_manufacturer_data({ASCALE_X_COMPANY_ID: payload})
    assert framed == payload


def test_fitdays_notification_decodes_locked_weight() -> None:
    """83.00 kg is 83000 grams, big-endian, with byte 4 marking the display lock."""
    frame = bytearray(20)
    frame[4] = 0x02
    frame[6:9] = (83000).to_bytes(3, byteorder="big")
    parsed = parse_fitdays_notification(bytes(frame))
    assert parsed == (83.0, True)


def test_empty_fitdays_frame_is_idle() -> None:
    frame = bytes.fromhex("6f0700a2010000000000000000000000000023")
    assert parse_fitdays_notification(frame) is None
    assert is_scale_idle_notification(frame) is True

    # 0xA1 device handshake frame sent when waking with no load must not parse as 154.11 kg
    a1_greeting = bytes.fromhex("fa0800a100711e5a000705000000000000000016")
    assert parse_fitdays_notification(a1_greeting) is None
    assert is_scale_idle_notification(a1_greeting) is True

    # Load <= 10.0 kg (e.g., 10,000 grams = 10.0 kg or 1,500 grams = 1.5 kg) must be ignored as idle
    ten_kg_frame = bytearray(20)
    ten_kg_frame[3] = 0xA2
    ten_kg_frame[4] = 0x02
    ten_kg_frame[6:9] = (10000).to_bytes(3, byteorder="big")
    assert parse_fitdays_notification(bytes(ten_kg_frame)) is None
    assert is_scale_idle_notification(bytes(ten_kg_frame)) is True


async def test_gatt_session_gates_on_weight_above_10kg_and_waits_for_sleep() -> None:
    daemon = AblegridScaleScannerDaemon(target_mac="10:96:1A:5F:2A:75", min_rssi_dbm=-90)
    daemon._accepting = True
    scheduled_macs: list[str] = []

    def _fake_schedule(mac: str) -> None:
        if not daemon._accepting or daemon._awaiting_scale_sleep:
            return
        scheduled_macs.append(mac)

    daemon._schedule_gatt_session = _fake_schedule  # type: ignore[method-assign]
    device = SimpleNamespace(address="10:96:1A:5F:2A:75", name="A-Scale X")

    # 1. Advertisement with no manufacturer data -> does not schedule GATT
    adv_empty = AdvertisementData("A-Scale X", {}, {}, [], None, -70, ())
    daemon._on_bleak_detection(device, adv_empty)  # type: ignore[arg-type]
    assert scheduled_macs == []

    # 2. Advertisement with weight <= 10.0 kg (10.00 kg = 1000 = 0x03E8) -> does not schedule GATT
    payload_10kg = bytes.fromhex("752a5f1a961000e80300000507")
    adv_10kg = AdvertisementData(
        "A-Scale X", {ASCALE_X_COMPANY_ID: payload_10kg}, {}, [], None, -70, ()
    )
    daemon._on_bleak_detection(device, adv_10kg)  # type: ignore[arg-type]
    assert scheduled_macs == []

    # 3. Advertisement with weight > 10.0 kg -> schedules GATT
    payload_active = bytes.fromhex("752a5f1a961000711e5a040507")
    adv_active = AdvertisementData(
        "A-Scale X", {ASCALE_X_COMPANY_ID: payload_active}, {}, [], None, -70, ()
    )
    daemon._on_bleak_detection(device, adv_active)  # type: ignore[arg-type]
    assert scheduled_macs == ["10:96:1A:5F:2A:75"]

    # 4. While awaiting scale sleep, continuous advertisements (< 25s gap) do not re-trigger GATT
    daemon._awaiting_scale_sleep = True
    daemon._on_bleak_detection(device, adv_active)  # type: ignore[arg-type]
    assert len(scheduled_macs) == 1

    # 5. After >= 25s of silence (scale slept and woke up again), GATT is allowed again
    daemon._last_target_adv_at = datetime.now(UTC) - timedelta(seconds=30)
    daemon._on_bleak_detection(device, adv_active)  # type: ignore[arg-type]
    assert len(scheduled_macs) == 2


def test_heart_rate_service_must_be_advertised() -> None:
    idle = AdvertisementData(
        "Galaxy Watch9 (H0KF)",
        {},
        {},
        ["0000180a-0000-1000-8000-00805f9b34fb"],
        None,
        -70,
        (),
    )
    broadcasting = AdvertisementData(
        "Galaxy Watch9 (H0KF)",
        {},
        {},
        ["0000180d-0000-1000-8000-00805f9b34fb"],
        None,
        -70,
        (),
    )
    assert advertises_heart_rate(idle) is False
    assert advertises_heart_rate(broadcasting) is True


def test_heart_rate_measurement_uint8_and_uint16() -> None:
    assert parse_heart_rate_measurement(bytes([0x00, 72])) == 72
    assert parse_heart_rate_measurement(bytes([0x01, 0x5A, 0x00])) == 90
    assert parse_heart_rate_measurement(bytes([0x00, 10])) is None


async def test_scale_source_emits_body_composition_observation() -> None:
    """A stabilized frame reaches subscribers as a canonical observation, not a BLE frame."""
    packets: list[object] = []

    class _Hub:
        async def broadcast_to_profile(self, profile_id: object, packet: object) -> None:
            packets.append(packet)

    repository = TelemetryRepository(session_factory=None)
    bus = TelemetryBus()
    subscriber = BodyCompositionSubscriber(repository, _Hub())  # type: ignore[arg-type]
    bus.subscribe(subscriber)
    daemon = AblegridScaleScannerDaemon(adapter="hci1", debounce_seconds=30.0)
    source = AblegridScaleSource(daemon, bus, DEFAULT_PROFILE_ID)
    frame = bytes([0xAC, 0x02, 0x20, 0x3A, 0x01, 0xEF, 0x01])
    parsed = parse_ablegrid_fi2016lb_payload(frame, device_mac="aa:bb:cc:dd:ee:ff", rssi_dbm=-60)
    assert parsed is not None

    await source.emit_broadcast(parsed, frame.hex())

    assert subscriber.last_comparison is not None
    assert repository.snapshot.scale_weight_kg == 82.5
    domains = [getattr(packet, "domain", None) for packet in packets]
    assert domains == ["scale", "scale_bf", "scale_bmr", "profile", "scale_bmi"]
    assert packets[0].extra["source"] == "ablegrid_fi2016lb"  # type: ignore[attr-defined]
    assert packets[0].extra["device_id"] == "AA:BB:CC:DD:EE:FF"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# 3. Geofence Polygon & Posture Classification ("At Keyboard" vs "Mowing" vs "Fat Ass in Chair")
# ---------------------------------------------------------------------------
def test_geofence_and_posture_classification() -> None:
    lawn_fence = GeofencePolygon(
        label="Front Lawn",
        activity_hint="yard_work",
        vertices_lon_lat=[
            (-84.3890, 33.7500),
            (-84.3870, 33.7500),
            (-84.3870, 33.7480),
            (-84.3890, 33.7480),
        ],
    )

    # Case A: Actively typing at Linux workstation
    typing_event = classify_posture_and_geofence(
        ContextTelemetryPayload(keyboard_strokes_per_min=110, android_activity="STILL"),
        [lawn_fence],
    )
    assert typing_event.posture_state == "AT_KEYBOARD"

    # Case B: Inside Front Lawn polygon with elevated steps & heart rate -> MOWING_LAWN
    mowing_event = classify_posture_and_geofence(
        ContextTelemetryPayload(
            lon=-84.3880,
            lat=33.7490,
            watch_steps_last_5m=85,
            watch_heart_rate_bpm=112.0,
        ),
        [lawn_fence],
    )
    assert mowing_event.posture_state == "MOWING_LAWN"
    assert mowing_event.matched_geofence_label == "Front Lawn"

    # Case C: Sedentary in chair, zero typing, zero steps -> FAT_ASS_IN_CHAIR
    chair_event = classify_posture_and_geofence(
        ContextTelemetryPayload(
            keyboard_strokes_per_min=0,
            watch_steps_last_5m=0,
            android_activity="STILL",
        ),
        [lawn_fence],
    )
    assert chair_event.posture_state == "FAT_ASS_IN_CHAIR"


# ---------------------------------------------------------------------------
# 4. Dexcom Clarity CSV Historical Importer Test
# ---------------------------------------------------------------------------
def test_dexcom_share_trend_arrow_and_rate() -> None:
    assert arrow_for_trend("FortyFiveUp") == "↗"
    assert arrow_for_trend("Flat") == "→"
    assert rate_for_arrow("↗") == 1.0
    assert arrow_for_trend("NotATrend") == "?"
    assert arrow_for_rate(2.4) == "↑"
    assert arrow_for_rate(0.2) == "→"


def test_dexcom_clarity_csv_parser() -> None:
    sample_csv = (
        "Index,Timestamp (YYYY-MM-DDThh:mm:ss),Event Type,Glucose Value (mg/dL),Rate of Change (mg/dL/min)\n"
        "1,2026-11-01T14:00:00,EGV,112,0.2\n"
        "2,2026-11-01T14:05:00,EGV,135,2.4\n"
        "3,2026-11-01T14:10:00,Calibration,,\n"
    )
    uid = uuid4()
    readings = parse_dexcom_clarity_csv(sample_csv, uid)
    assert len(readings) == 2
    assert readings[0].value_mg_dl == 112
    assert readings[0].trend_arrow == "→"
    assert readings[1].value_mg_dl == 135
    assert readings[1].trend_arrow == "↑"


async def test_dexcom_poller_backfills_recent_gap_and_guards_against_delayed_reads() -> None:
    repo = TelemetryRepository()
    hub = ConnectionHub()
    now = datetime.now(UTC).replace(microsecond=0)
    t1 = now - timedelta(minutes=10)
    t2 = now - timedelta(minutes=5)
    t3 = now

    poller = DexcomSharePoller(
        repository=repo,
        hub=hub,
        profile_id=DEFAULT_PROFILE_ID,
        credentials=lambda: ("user", "pass"),
    )
    poller._fetch = lambda u, p, minutes=1440, max_count=288: [  # type: ignore[method-assign]
        SimpleNamespace(datetime=t1, value=105, trend_direction="Flat"),
        SimpleNamespace(datetime=t2, value=112, trend_direction="Flat"),
        SimpleNamespace(datetime=t3, value=119, trend_direction="Flat"),
    ]
    await poller.poll_once()
    assert poller.status == "ok"
    assert poller.last_mg_dl == 119
    assert repo.snapshot.glucose_mg_dl == 119
    assert repo.snapshot.glucose_recorded_at == t3

    # A 3-hour-delayed Health Connect glucose point must not overwrite the live HUD reading
    delayed = now - timedelta(hours=3)
    await publish_glucose_reading(
        repository=repo,
        hub=hub,
        profile_id=DEFAULT_PROFILE_ID,
        value_mg_dl=98,
        trend_arrow="↘",
        rate_of_change=-1.2,
        recorded_at=delayed,
        source="dexcom_g7",
    )
    assert repo.snapshot.glucose_mg_dl == 119
    assert repo.snapshot.glucose_recorded_at == t3
    samples = dict(await repo.load_glucose_samples(DEFAULT_PROFILE_ID, now - timedelta(hours=4)))
    assert samples[delayed] == 98
    assert samples[t1] == 105
    assert samples[t2] == 112
    assert samples[t3] == 119
