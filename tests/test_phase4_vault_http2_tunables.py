"""Phase 4 unit tests: HTTP/2 AsyncClient configuration, Encrypted Key Vault API + Avatar Expiry Alerts,
and Hot-Reloadable Runtime Tunables API.
"""

import json
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from body_language import __version__
from body_language.main import create_app
from body_language.services.meal_vision import TwoPassMealVisionRouter
from tests.ws_helpers import drain_snapshot


def test_http2_client_builder_enabled() -> None:
    client = TwoPassMealVisionRouter.build_http_client()
    assert client is not None


def test_vault_key_storage_and_avatar_expiry_alerts() -> None:
    app = create_app()
    with TestClient(app) as client:
        # 1. Store an API key expiring in 3 days (within the 7-day warning window)
        soon_expiry = (datetime.now(UTC) + timedelta(days=3)).isoformat()
        res = client.post(
            "/api/v1/vault/keys",
            json={
                "provider": "claude",
                "key_label": "Author Claude Vision Key",
                "secret_plaintext": "sk-ant-api03-super-secret",
                "expires_at": soon_expiry,
                "warn_days_before": 7,
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["provider"] == "claude"
        assert len(body["active_alerts"]) == 1
        assert body["active_alerts"][0]["state"] == "expiring_soon"

        # 2. Verify health endpoint reflects 1 expiring key alert for the avatar badge
        health_res = client.get("/api/v1/vault/keys/health")
        assert health_res.status_code == 200
        assert health_res.json()["alert_count"] == 1


def test_runtime_tunables_hot_reload_endpoint() -> None:
    app = create_app()
    with TestClient(app) as client:
        res = client.patch(
            "/api/v1/tunables",
            json={"key": "ui.default_theme", "value": "black-cat"},
        )
        assert res.status_code == 200
        assert res.json()["value"] == "black-cat"

        # Subsequent dashboard render automatically uses the hot-reloaded default theme
        dash = client.get("/")
        assert 'data-theme="black-cat"' in dash.text


async def test_tunables_app_version_display_and_pg_notify_ws_propagation() -> None:
    pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
    pyproject_version = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))["project"][
        "version"
    ]
    assert __version__ == pyproject_version

    app = create_app()
    with TestClient(app) as client:
        # 1. Verify header renders tiny version under brand title and tunables includes app.version
        dash = client.get("/")
        assert dash.status_code == 200
        assert f'data-telemetry-id="app-version">v{pyproject_version}</small>' in dash.text

        tunables_res = client.get("/api/v1/tunables")
        assert tunables_res.status_code == 200
        items = {t["key"]: t["value"] for t in tunables_res.json()["tunables"]}
        assert items["app.version"] == pyproject_version

        # 2. Simulate PostgreSQL LISTEN/NOTIFY payload for ble.scale_rssi_min_dbm & app.version
        with client.websocket_connect("/ws/telemetry?user_name=David") as ws:
            _ = ws.receive_json()  # initial presence_roster
            drain_snapshot(ws)

            await app.state.tunables.handle_notify_payload(
                json.dumps(
                    {
                        "key": "ble.scale_rssi_min_dbm",
                        "category": "ble",
                        "value": -82,
                        "value_type": "int",
                        "description": "Minimum BLE RSSI threshold",
                        "updated_at": datetime.now(UTC).isoformat(),
                    }
                )
            )
            pkt_rssi = ws.receive_json()
            assert pkt_rssi["event_type"] == "tunable_updated"
            assert pkt_rssi["target_id"] == "tunable-ble.scale_rssi_min_dbm"
            assert pkt_rssi["value"] == -82
            assert app.state.scale_daemon.min_rssi_dbm == -82

            next_ver = f"{pyproject_version}-rc1"
            await app.state.tunables.handle_notify_payload(
                json.dumps(
                    {
                        "key": "app.version",
                        "category": "system",
                        "value": next_ver,
                        "value_type": "string",
                        "description": "Running Body Language application version",
                        "updated_at": datetime.now(UTC).isoformat(),
                    }
                )
            )
            pkt_tunable = ws.receive_json()
            pkt_version = ws.receive_json()
            assert pkt_tunable["event_type"] == "tunable_updated"
            assert pkt_tunable["target_id"] == "tunable-app.version"
            assert pkt_tunable["value"] == next_ver

            assert pkt_version["event_type"] == "app_version_changed"
            assert pkt_version["target_id"] == "app-version"
            assert pkt_version["value"] == next_ver
            assert pkt_version["extra"]["old_version"] == pyproject_version
            assert pkt_version["extra"]["new_version"] == next_ver
