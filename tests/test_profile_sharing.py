"""Profile sharing, invited Google sign-in, and the viewed-profile selector."""

from urllib.parse import parse_qs, urlparse
from uuid import UUID

from fastapi.testclient import TestClient

from body_language.auth.oauth_google import GoogleIdentity, GoogleOAuthClient
from body_language.auth.session import RollingSessionManager
from body_language.db.repository import DEFAULT_PROFILE_ID
from body_language.main import create_app


def test_owner_can_share_and_revoke_a_person() -> None:
    app = create_app()
    with TestClient(app, follow_redirects=False) as client:
        created = client.post(
            "/api/v1/profile/shares",
            json={"email": "doctor.share@example.com", "display_name": "Dr Share"},
        )
        assert created.status_code == 200
        payload = created.json()
        assert payload["email"] == "doctor.share@example.com"
        listed = client.get("/api/v1/profile/shares")
        assert listed.status_code == 200
        outgoing = listed.json()["outgoing"]
        assert any(item["email"] == "doctor.share@example.com" for item in outgoing)
        dash = client.get("/")
        assert dash.status_code == 200
        assert 'id="profile-view-select"' in dash.text
        revoked = client.post(f"/api/v1/profile/shares/{payload['id']}/revoke")
        assert revoked.status_code == 200
        listed_after = client.get("/api/v1/profile/shares")
        assert all(
            item["email"] != "doctor.share@example.com" for item in listed_after.json()["outgoing"]
        )


def test_viewer_can_select_a_shared_profile() -> None:
    app = create_app()
    with TestClient(app, follow_redirects=False) as owner_client:
        created = owner_client.post(
            "/api/v1/profile/shares",
            json={"email": "viewer.share@example.com", "display_name": "Viewer Share"},
        )
        assert created.status_code == 200

    viewer = None
    for user in app.state.repository._memory_users.values():
        if user.email == "viewer.share@example.com":
            viewer = user
            break
    assert viewer is not None

    token, _claims = app.state.session_manager.issue_token(
        user_id=viewer.id,
        email=viewer.email,
        display_name=viewer.display_name,
        auth_method="google_oauth2",
        is_app_owner=False,
        ttl_days=7,
    )
    with TestClient(app, follow_redirects=False) as viewer_client:
        viewer_client.cookies.clear()
        viewer_client.cookies.set(RollingSessionManager.COOKIE_NAME, token)
        incoming = viewer_client.get("/api/v1/profile/shares")
        assert incoming.status_code == 200
        assert any(
            item["profile_id"] == str(DEFAULT_PROFILE_ID) for item in incoming.json()["incoming"]
        )
        dash = viewer_client.get("/")
        assert dash.status_code == 200
        assert "Mine" in dash.text
        assert "David" in dash.text
        switched = viewer_client.post(
            "/api/v1/profile/view",
            json={"profile_id": str(DEFAULT_PROFILE_ID)},
        )
        assert switched.status_code == 200
        chart = viewer_client.get("/api/v1/glucose/chart")
        assert chart.status_code == 200
        denied = viewer_client.post(
            "/api/v1/profile/view",
            json={"profile_id": str(UUID("00000000-0000-0000-0000-000000000099"))},
        )
        assert denied.status_code == 403


def test_invited_google_account_can_sign_in(monkeypatch) -> None:
    app = create_app()
    with TestClient(app, follow_redirects=False) as owner_client:
        created = owner_client.post(
            "/api/v1/profile/shares",
            json={"email": "invited.share@example.com", "display_name": "Invited Share"},
        )
        assert created.status_code == 200

    async def _fake_exchange(self, http_client, code, code_verifier):
        return GoogleIdentity(
            sub="google-sub-invited",
            email="invited.share@example.com",
            email_verified=True,
            display_name="Invited Share",
        )

    monkeypatch.setattr(GoogleOAuthClient, "exchange_code", _fake_exchange)
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        start = client.get("/auth/google/start?next=/")
        state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
        callback = client.get(f"/auth/google/callback?code=fake-code&state={state}")
        assert callback.status_code == 303
        assert callback.headers["location"] == "/"
        assert RollingSessionManager.COOKIE_NAME in callback.cookies
        dash = client.get("/")
        assert dash.status_code == 200
        assert "David" in dash.text


def test_unauthenticated_client_cannot_manage_shares() -> None:
    app = create_app()
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        listed = client.get("/api/v1/profile/shares")
        if app.state.auth_enforced:
            assert listed.status_code == 401
