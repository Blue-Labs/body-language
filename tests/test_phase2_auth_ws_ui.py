"""Phase 2 unit tests: 7-day rolling Passkey/OTP sessions, RBAC sharing, WebSocket presence, and UI shell."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pyotp
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from body_language.auth.session import (
    RollingSessionManager,
    TOTPService,
    evaluate_profile_access,
)
from body_language.main import create_app
from tests.ws_helpers import drain_snapshot


# ---------------------------------------------------------------------------
# 1. 7-Day Rolling Session Token & TOTP Verification Tests
# ---------------------------------------------------------------------------
def test_rolling_session_token_lifecycle() -> None:
    master_key = Fernet.generate_key().decode("utf-8")
    mgr = RollingSessionManager(master_key=master_key)
    uid = uuid4()
    t0 = datetime(2026, 11, 1, 12, 0, 0, tzinfo=UTC)

    token, claims = mgr.issue_token(
        user_id=uid,
        email="david@blue-labs.org",
        display_name="David",
        auth_method="passkey",
        is_app_owner=True,
        ttl_days=7,
        now=t0,
    )
    assert claims.user_id == uid
    assert (claims.expires_at - t0).days == 7

    # 2 hours later (< 10% of 7 days elapsed) -> should NOT roll yet
    _, _, rolled_early = mgr.refresh_if_needed(token, ttl_days=7, now=t0 + timedelta(hours=2))
    assert rolled_early is False

    # 2 days later (> 10% of 7 days elapsed) -> seamlessly rolls to fresh 7-day window
    t_day2 = t0 + timedelta(days=2)
    new_token, new_claims, rolled_day2 = mgr.refresh_if_needed(token, ttl_days=7, now=t_day2)
    assert rolled_day2 is True
    assert new_token != token
    assert (new_claims.expires_at - t_day2).days == 7

    # Expired after 8 days
    with pytest.raises(ValueError, match="expired"):
        mgr.verify_token(token, now=t0 + timedelta(days=8))


def test_totp_generation_and_verification() -> None:
    secret = TOTPService.generate_secret()
    uri = TOTPService.provisioning_uri(secret, "david@blue-labs.org")
    assert "otpauth://totp/" in uri

    current_code = pyotp.TOTP(secret).now()
    assert TOTPService.verify_code(secret, current_code) is True
    assert TOTPService.verify_code(secret, "000000") is False


# ---------------------------------------------------------------------------
# 2. Multi-Tenant Family RBAC Sharing Tests
# ---------------------------------------------------------------------------
def test_profile_rbac_owner_vs_family_viewer() -> None:
    david_id = uuid4()
    family_viewer_id = uuid4()
    stranger_id = uuid4()

    shares = {
        (david_id, family_viewer_id): ["glucose", "vitals", "scale"],
    }

    # Owner has full read/write
    assert (
        evaluate_profile_access(david_id, david_id, "glucose", shares, requested_write=True)
        == "owner"
    )

    # Family member has read-only access to shared scopes
    assert (
        evaluate_profile_access(
            family_viewer_id, david_id, "glucose", shares, requested_write=False
        )
        == "viewer"
    )

    # Family member is denied write access to David's profile
    assert (
        evaluate_profile_access(family_viewer_id, david_id, "glucose", shares, requested_write=True)
        == "denied"
    )

    # Unshared stranger is denied
    assert (
        evaluate_profile_access(stranger_id, david_id, "glucose", shares, requested_write=False)
        == "denied"
    )


# ---------------------------------------------------------------------------
# 3. FastAPI Master Layout, Themes, Kebab Overlays & WebSocket Presence Tests
# ---------------------------------------------------------------------------
def test_dashboard_master_layout_and_theme_semantics() -> None:
    app = create_app()
    with TestClient(app) as client:
        res = client.get("/")
        assert res.status_code == 200
        html = res.text

        # Verify structural layout tags, tri-dot indicator, presence strip, and OKLCH themes
        assert 'data-theme="future-medicine"' in html
        assert 'id="global-tri-dot"' in html
        assert 'data-telemetry-id="presence-avatar-strip"' in html
        assert 'data-user-id="' in html
        assert 'data-presence-self="true"' in html
        assert 'class="kebab-trigger"' in html
        assert 'id="account-menu"' in html
        assert ">Account</button>" in html
        assert ">Settings</button>" in html
        assert ">Security</button>" in html
        assert ">Sharing</button>" in html
        assert '<dialog id="modal-account" class="hud-overlay">' in html
        assert '<dialog id="modal-settings" class="hud-overlay">' in html
        assert '<dialog id="modal-security" class="hud-overlay">' in html
        assert '<dialog id="modal-sharing" class="hud-overlay">' in html
        assert 'id="profile-view-select"' in html


def test_websocket_presence_roster_and_ping() -> None:
    app = create_app()
    with TestClient(app) as client:
        with client.websocket_connect("/ws/telemetry?user_name=David") as ws:
            # First packet upon connection is the live presence_roster broadcast
            initial_packet = ws.receive_json()
            assert initial_packet["event_type"] == "presence_roster"
            assert initial_packet["target_id"] == "presence-avatar-strip"
            assert initial_packet["value"][0]["display_name"] == "David"
            assert initial_packet["value"][0]["devices"]["desktop"] == 1
            drain_snapshot(ws)

            # Send ping and verify targeted scalar packet response
            ws.send_json({"action": "ping"})
            pong = ws.receive_json()
            assert pong["event_type"] == "telemetry_scalar"
            assert pong["target_id"] == "ws-connection-state"
            assert pong["value"] == "LIVE"


def test_presence_roster_groups_same_user_desktop_and_handheld() -> None:
    app = create_app()
    with TestClient(app) as client:
        with client.websocket_connect("/ws/telemetry?device=desktop") as desktop:
            first = desktop.receive_json()
            assert first["event_type"] == "presence_roster"
            assert len(first["value"]) == 1
            assert first["value"][0]["devices"] == {"desktop": 1, "handheld": 0}
            drain_snapshot(desktop)
            with client.websocket_connect("/ws/telemetry?device=handheld") as handheld:
                handheld_roster = handheld.receive_json()
                drain_snapshot(handheld)
                updated = desktop.receive_json()
                assert handheld_roster["event_type"] == "presence_roster"
                assert updated["event_type"] == "presence_roster"
                assert len(updated["value"]) == 1
                assert updated["value"][0]["devices"] == {"desktop": 1, "handheld": 1}
                assert updated["value"][0]["user_id"] == first["value"][0]["user_id"]


def test_presence_roster_counts_duplicate_desktop_sessions() -> None:
    app = create_app()
    with TestClient(app) as client:
        with client.websocket_connect("/ws/telemetry?device=desktop") as first:
            roster = first.receive_json()
            drain_snapshot(first)
            with client.websocket_connect("/ws/telemetry?device=desktop") as second:
                second.receive_json()
                drain_snapshot(second)
                updated = first.receive_json()
                assert len(updated["value"]) == 1
                assert updated["value"][0]["devices"] == {"desktop": 2, "handheld": 0}
                assert roster["value"][0]["user_id"] == updated["value"][0]["user_id"]
