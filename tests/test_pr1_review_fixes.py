"""Regression coverage for PR #1 Bugbot auth, ingest, and HUD findings."""

from datetime import UTC, datetime
from uuid import uuid4

import pyotp
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from body_language.auth.gate import safe_local_next_path
from body_language.auth.session import RollingSessionManager, TOTPService
from body_language.core.crypto import CredentialVaultCrypto
from body_language.core.device_settings import ProfileDeviceSettings
from body_language.db.repository import DEFAULT_PROFILE_ID, TelemetryRepository
from body_language.main import create_app


def _issue_session(app, user, *, is_app_owner: bool) -> str:
    token, _claims = app.state.session_manager.issue_token(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        auth_method="google_oauth2",
        is_app_owner=is_app_owner,
        ttl_days=7,
    )
    return token


def _memory_user(app, email: str):
    return next(user for user in app.state.repository._memory_users.values() if user.email == email)


def test_safe_local_next_path_rejects_protocol_relative_urls() -> None:
    assert safe_local_next_path("/charts/glucose") == "/charts/glucose"
    assert safe_local_next_path("//example.com") == "/"
    assert safe_local_next_path("/\\example.com") == "/"
    assert safe_local_next_path("https://example.com") == "/"


def test_login_redirect_rejects_protocol_relative_next() -> None:
    app = create_app()
    with TestClient(app, follow_redirects=False) as client:
        response = client.get("/login?next=//example.com")
        if app.state.auth_enforced:
            assert response.status_code == 303
            assert response.headers["location"] == "/"
        else:
            assert response.status_code == 200
            assert "example.com" not in response.text


def test_totp_verify_cannot_mint_an_owner_session() -> None:
    app = create_app()
    secret = TOTPService.generate_secret()
    code = pyotp.TOTP(secret).now()
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        response = client.post(
            "/api/v1/auth/totp/verify",
            params={"secret": secret, "code": code},
        )
        assert response.status_code == 401
        cookie = client.cookies.get(RollingSessionManager.COOKIE_NAME)
        assert cookie is None


def test_unenrolled_totp_does_not_elevate_a_viewer() -> None:
    app = create_app()
    with TestClient(app) as owner:
        created = owner.post(
            "/api/v1/profile/shares",
            json={"email": "viewer.totp@example.com", "display_name": "Viewer TOTP"},
        )
        assert created.status_code == 200
    viewer = _memory_user(app, "viewer.totp@example.com")
    secret = TOTPService.generate_secret()
    code = pyotp.TOTP(secret).now()
    token = _issue_session(app, viewer, is_app_owner=False)
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        client.cookies.set(RollingSessionManager.COOKIE_NAME, token)
        response = client.post(
            "/api/v1/auth/totp/verify",
            params={"secret": secret, "code": code},
        )
        assert response.status_code == 401
        claims = app.state.session_manager.verify_token(
            client.cookies.get(RollingSessionManager.COOKIE_NAME)
        )
        assert claims.user_id == viewer.id
        assert claims.is_app_owner is False


def test_unauthenticated_ingest_is_rejected_when_auth_is_enforced() -> None:
    app = create_app()
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        response = client.post(
            "/api/v1/ingest/s26-batch",
            json=[
                {
                    "metric_type": "heart_rate",
                    "value": 71,
                    "unit": "bpm",
                    "source": "test_unauth_ingest",
                }
            ],
        )
        if app.state.auth_enforced:
            assert response.status_code == 401
        else:
            assert response.status_code == 200


def test_session_ingest_writes_the_signed_in_profile() -> None:
    app = create_app()
    with TestClient(app) as owner:
        created = owner.post(
            "/api/v1/profile/shares",
            json={"email": "ingest.session@example.com", "display_name": "Ingest Session"},
        )
        assert created.status_code == 200
    viewer = _memory_user(app, "ingest.session@example.com")
    token = _issue_session(app, viewer, is_app_owner=False)
    owner_hr_before = app.state.repository.snapshot.watch_hr_bpm
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        client.cookies.set(RollingSessionManager.COOKIE_NAME, token)
        posted = client.post(
            "/api/v1/ingest/s26-batch",
            json=[
                {
                    "metric_type": "heart_rate",
                    "value": 133,
                    "unit": "bpm",
                    "source": "test_session_ingest",
                }
            ],
        )
        assert posted.status_code == 200
    assert app.state.repository.snapshot.watch_hr_bpm == owner_hr_before


def test_non_owner_cannot_purge_or_change_tunables() -> None:
    app = create_app()
    with TestClient(app) as owner:
        created = owner.post(
            "/api/v1/profile/shares",
            json={"email": "viewer.admin@example.com", "display_name": "Viewer Admin"},
        )
        assert created.status_code == 200
    viewer = _memory_user(app, "viewer.admin@example.com")
    token = _issue_session(app, viewer, is_app_owner=False)
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        client.cookies.set(RollingSessionManager.COOKIE_NAME, token)
        purge = client.post(
            "/api/v1/admin/purge-test-data",
            json={"source_filter": "test_curl"},
        )
        tunables = client.patch(
            "/api/v1/tunables",
            json={"key": "ui.default_theme", "value": "black-cat"},
        )
        if app.state.auth_enforced:
            assert purge.status_code == 403
            assert tunables.status_code == 403
        else:
            assert purge.status_code == 200
            assert tunables.status_code == 200


def test_non_owner_glucose_does_not_overwrite_owner_hud() -> None:
    app = create_app()
    with TestClient(app) as owner:
        created = owner.post(
            "/api/v1/profile/shares",
            json={"email": "glucose.session@example.com", "display_name": "Glucose Session"},
        )
        assert created.status_code == 200
        posted = owner.post(
            "/api/v1/ingest/s26-batch",
            json=[
                {
                    "metric_type": "glucose",
                    "value": 110,
                    "unit": "mg/dL",
                    "source": "test_owner_glucose",
                }
            ],
        )
        assert posted.status_code == 200
    viewer = _memory_user(app, "glucose.session@example.com")
    token = _issue_session(app, viewer, is_app_owner=False)
    owner_glucose_before = app.state.repository.snapshot.glucose_mg_dl
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        client.cookies.set(RollingSessionManager.COOKIE_NAME, token)
        posted = client.post(
            "/api/v1/ingest/s26-batch",
            json=[
                {
                    "metric_type": "glucose",
                    "value": 188,
                    "unit": "mg/dL",
                    "source": "test_viewer_glucose",
                }
            ],
        )
        assert posted.status_code == 200
        history = client.post(
            "/api/v1/ingest/s26-batch?history=true",
            json=[
                {
                    "metric_type": "heart_rate",
                    "value": 141,
                    "unit": "bpm",
                    "source": "test_viewer_history",
                }
            ],
        )
        assert history.status_code == 200
    assert app.state.repository.snapshot.glucose_mg_dl == owner_glucose_before
    assert app.state.repository.snapshot.watch_hr_bpm != 141


def test_enrolled_totp_reissues_the_same_user_session() -> None:
    master_key = Fernet.generate_key().decode("utf-8")
    app = create_app(master_key_override=master_key)
    owner = app.state.repository._memory_users[DEFAULT_PROFILE_ID]
    secret = TOTPService.generate_secret()
    blob = CredentialVaultCrypto(master_key).encrypt_secret(secret)

    async def _load(_user_id):
        return blob

    app.state.repository.load_totp_secret_encrypted = _load
    code = pyotp.TOTP(secret).now()
    token = _issue_session(app, owner, is_app_owner=True)
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        client.cookies.set(RollingSessionManager.COOKIE_NAME, token)
        response = client.post(
            "/api/v1/auth/totp/verify",
            params={"secret": "CALLERSECRET", "code": code},
        )
        assert response.status_code == 200
        assert response.json()["authenticated"] is True
        raw_cookie = response.cookies[RollingSessionManager.COOKIE_NAME].strip('"')
        claims = app.state.session_manager.verify_token(raw_cookie)
        assert claims.user_id == DEFAULT_PROFILE_ID
        assert claims.is_app_owner is True
        assert claims.auth_method == "totp"


async def test_shared_step_memory_uses_profile_local_day() -> None:
    """Step peaks follow the profile timezone, including around UTC midnight."""
    repository = TelemetryRepository(session_factory=None)
    after_local_midnight = uuid4()
    same_local_evening = uuid4()
    await repository.save_device_settings(
        ProfileDeviceSettings(user_id=after_local_midnight, timezone="America/New_York")
    )
    await repository.save_device_settings(
        ProfileDeviceSettings(user_id=same_local_evening, timezone="America/New_York")
    )
    # 11:00 PM EST Nov 10 and 12:30 AM EST Nov 11 share the same UTC calendar day.
    await repository.record_vital(
        after_local_midnight,
        "steps",
        8000,
        "count",
        datetime(2026, 11, 11, 4, 0, tzinfo=UTC),
    )
    await repository.record_vital(
        after_local_midnight,
        "steps",
        20,
        "count",
        datetime(2026, 11, 11, 5, 30, tzinfo=UTC),
    )
    remembered = repository._memory_profile_vitals[(after_local_midnight, "steps")]
    assert remembered[1] == 20.0

    # 6:00 PM EST and 8:00 PM EST Nov 10 span a UTC date change on the same local day.
    await repository.record_vital(
        same_local_evening,
        "steps",
        4000,
        "count",
        datetime(2026, 11, 10, 23, 0, tzinfo=UTC),
    )
    await repository.record_vital(
        same_local_evening,
        "steps",
        3000,
        "count",
        datetime(2026, 11, 11, 1, 0, tzinfo=UTC),
    )
    remembered = repository._memory_profile_vitals[(same_local_evening, "steps")]
    assert remembered[1] == 4000.0
