"""Phase 5 unit tests: HUD snapshot persistence across page reloads, multi-vital context fanout,
and admin test-data purge endpoint.
"""

import ast
import json
import struct
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from body_language.db.repository import DashboardSnapshot
from body_language.main import create_app
from tests.ws_helpers import drain_snapshot


def test_all_python_imports_are_strictly_at_top_of_file() -> None:
    """Enforces project rule: no `import` or `from ... import` statements inside functions/classes."""
    src_root = Path(__file__).parent.parent / "src" / "body_language"
    for py_file in src_root.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                for child in ast.walk(node):
                    assert not isinstance(child, (ast.Import, ast.ImportFrom)), (
                        f"Non-top-level import found in {py_file} inside {node.name} at line {child.lineno}"
                    )


def test_context_ingest_updates_hud_snapshot_and_persists_across_page_reload() -> None:
    app = create_app()
    with TestClient(app) as client:
        # 1. Post context update with heart rate and steps
        res = client.post(
            "/api/v1/ingest/context",
            json={
                "watch_steps_last_5m": 215,
                "watch_heart_rate_bpm": 138.0,
                "source": "test_curl",
            },
        )
        assert res.status_code == 200
        assert res.json()["posture_state"] == "EXERCISING"

        # 2. Reload `/` and verify the HTML renders the updated HR and posture.
        # Last-5-minute cadence is not the daily step total.
        dash = client.get("/")
        assert dash.status_code == 200
        html = dash.text
        assert "138 bpm" in html
        assert 'data-telemetry-id="watch-steps-current">215' not in html
        assert "EXERCISING" in html

        # 3. Purge test data and verify HUD snapshot resets cleanly
        purge_res = client.post(
            "/api/v1/admin/purge-test-data",
            json={"source_filter": "test_curl"},
        )
        assert purge_res.status_code == 200
        assert purge_res.json()["purged"] is True

        dash_after = client.get("/")
        assert "68 bpm" in dash_after.text
        assert "AT_KEYBOARD" in dash_after.text


def test_scale_ble_ingest_updates_bmr_snapshot_and_broadcasts_packet() -> None:
    app = create_app()
    frame = bytes([0xAC, 0x02, 0x20, 0x3A, 0x01, 0xEF, 0x01])
    with TestClient(app) as client:
        with client.websocket_connect("/ws/telemetry?user_name=David") as ws:
            # Consume initial presence_roster packet and the reconnect snapshot
            _ = ws.receive_json()
            drain_snapshot(ws)

            res = client.post(
                "/api/v1/ingest/scale-ble",
                json={"manufacturer_hex": frame.hex()},
            )
            assert res.status_code == 200
            bmr_kcal = res.json()["bia_comparison"]["calculated"]["bmr_kcal"]
            expected_bmr_str = f"{bmr_kcal:,}"

            packets = [ws.receive_json() for _ in range(5)]
            bmr_pkt = next(p for p in packets if p["target_id"] == "scale-bmr-current")
            bmi_pkt = next(p for p in packets if p["target_id"] == "scale-bmi-current")
            assert bmi_pkt["domain"] == "scale_bmi"
            assert bmr_pkt["domain"] == "scale_bmr"
            assert bmr_pkt["value"] == expected_bmr_str
            assert bmr_pkt["unit"] == "kcal"

        dash = client.get("/")
        assert dash.status_code == 200
        assert (
            f'data-telemetry-id="scale-bmr-current">{expected_bmr_str} kcal</strong>' in dash.text
        )


def test_anatomical_digital_twin_glb_assets_and_live_telemetry_contract() -> None:
    """Verifies Male & Female .glb models (body with morph targets, heart, pancreas),
    SSR viewport hydration attributes, and live profile/scale WebSocket uniform packets.
    """
    app = create_app()
    with TestClient(app) as client:
        # 1. Verify SSR viewport data attributes, GLTFLoader importmap, and CC BY 4.0 attribution
        dash = client.get("/")
        assert dash.status_code == 200
        html = dash.text
        assert '"three/addons/": "https://cdn.jsdelivr.net/npm/three@0.187.0/examples/jsm/"' in html
        assert 'id="three-twin-viewport"' in html
        assert 'data-biological-sex="male"' in html
        assert 'data-height-cm="180.0"' in html
        assert "NIH HuBMAP Common Coordinate Framework (CC BY 4.0)" in html

        # 2. Verify all 6 static .glb files serve over HTTP, have valid glTF 2.0 headers,
        # stay within triangle budgets, and include morph targets on body.glb
        budgets = {"body": 15000, "heart": 5000, "pancreas": 4000}
        for sex in ("male", "female"):
            for organ, max_tris in budgets.items():
                resp = client.get(f"/static/models/{sex}/{organ}.glb")
                assert resp.status_code == 200
                raw = resp.content
                magic, version, total_len = struct.unpack_from("<III", raw, 0)
                assert magic == 0x46546C67  # "glTF"
                assert version == 2
                assert total_len == len(raw)

                json_len, json_type = struct.unpack_from("<II", raw, 12)
                assert json_type == 0x4E4F534A  # "JSON"
                gltf = json.loads(raw[20 : 20 + json_len].decode("utf-8"))
                mesh = gltf["meshes"][0]
                prim = mesh["primitives"][0]
                idx_accessor = gltf["accessors"][prim["indices"]]
                tri_count = idx_accessor["count"] // 3
                assert 10 <= tri_count <= max_tris

                if organ == "body":
                    assert mesh["extras"]["targetNames"] == [
                        "Fat_Mass",
                        "Visceral_Abdomen",
                        "Muscle_Mass",
                    ]
                    assert len(prim["targets"]) == 3

        # 3. Verify live profile update (male -> female, 166.5 cm) broadcasts "profile" packet
        # and subsequent scale ingest broadcasts numeric BIA extra fields
        frame = bytes([0xAC, 0x02, 0x19, 0x64, 0x01, 0xF4, 0x01])  # 65.00 kg, 500 Ohms
        with client.websocket_connect("/ws/telemetry?user_name=David") as ws:
            _ = ws.receive_json()  # initial presence_roster
            drain_snapshot(ws)

            pref_res = client.post(
                "/api/v1/profile/preferences",
                json={
                    "theme_name": "future-medicine",
                    "color_scheme_mode": "device",
                    "unit_glucose": "mg/dL",
                    "unit_weight": "lbs",
                    "biological_sex": "female",
                    "height_cm": 166.5,
                },
            )
            assert pref_res.status_code == 200
            prof_pkt = ws.receive_json()
            assert prof_pkt["domain"] == "profile"
            assert prof_pkt["extra"]["biological_sex"] == "female"
            assert prof_pkt["extra"]["height_cm"] == 166.5
            height_pkt = ws.receive_json()
            bmi_after_height = ws.receive_json()
            assert height_pkt["target_id"] == "scale-height-current"
            assert height_pkt["extra"]["height_cm"] == 166.5
            assert bmi_after_height["target_id"] == "scale-bmi-current"

            scale_res = client.post(
                "/api/v1/ingest/scale-ble",
                json={"manufacturer_hex": frame.hex()},
            )
            assert scale_res.status_code == 200
            scale_packets = [ws.receive_json() for _ in range(5)]
            weight_pkt = next(p for p in scale_packets if p["domain"] == "scale")
            assert weight_pkt["extra"]["weight_kg"] == 65.0
            assert weight_pkt["extra"]["biological_sex"] == "female"
            assert weight_pkt["extra"]["height_cm"] == 166.5
            assert "body_fat_pct" in weight_pkt["extra"]
            assert "visceral_fat_rating" in weight_pkt["extra"]
            assert "muscle_mass_kg" in weight_pkt["extra"]

        dash_female = client.get("/")
        assert 'data-biological-sex="female"' in dash_female.text
        assert 'data-height-cm="166.5"' in dash_female.text
        assert 'data-weight-kg="65.0"' in dash_female.text


def test_reconnect_snapshot_covers_tracked_readouts() -> None:
    packets = {packet.target_id: packet for packet in DashboardSnapshot().hud_packets()}
    assert packets["glucose-current"].domain == "glucose"
    assert packets["glucose-current"].extra["value_mg_dl"] == 104
    assert packets["watch-hr-current"].unit == "bpm"
    assert packets["watch-spo2-current"].value == "98%"
    assert packets["watch-bp-current"].value == "—"
    assert packets["watch-bp-current"].unit == "mmHg"
    assert packets["watch-steps-current"].value == "0"
    assert packets["context-posture-current"].value == "AT_KEYBOARD"
    assert packets["scale-weight-current"].extra["weight_kg"] == 82.46
    assert packets["scale-bf-current"].domain == "scale_bf"
    assert packets["scale-bmr-current"].unit == "kcal"
    assert packets["scale-bmr-current"].value == "1,825"
    assert packets["scale-height-current"].value == "180"
    assert packets["scale-height-current"].unit == "cm"
    assert packets["scale-bmi-current"].value == "25.5"
    assert packets["profile-biometrics"].extra["height_cm"] == 180.0
    assert "snapshot-sync" in packets


def test_steps_reset_at_local_midnight() -> None:
    yesterday = DashboardSnapshot(
        watch_steps_display="951",
        watch_steps_recorded_at=datetime(2026, 11, 11, 4, 40, tzinfo=UTC),
    )
    just_after_midnight = datetime(2026, 11, 11, 5, 18, tzinfo=UTC)
    assert yesterday.steps_today("America/New_York", just_after_midnight) == "0"

    today = DashboardSnapshot(
        watch_steps_display="12",
        watch_steps_recorded_at=datetime(2026, 11, 11, 5, 10, tzinfo=UTC),
    )
    assert today.steps_today("America/New_York", just_after_midnight) == "12"
