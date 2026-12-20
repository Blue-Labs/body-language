"""Google OAuth2 login, session lockdown, and PKCE/state helpers."""

from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from body_language.auth.oauth_google import (
    GoogleIdentity,
    GoogleOAuthClient,
    decode_oauth_state,
    encode_oauth_state,
    identity_from_userinfo,
    new_oauth_state,
)
from body_language.auth.session import RollingSessionManager
from body_language.db.repository import DEFAULT_PROFILE_ID
from body_language.main import create_app
from tests.ws_helpers import drain_snapshot


def test_pkce_and_google_authorization_url() -> None:
    client = GoogleOAuthClient(
        client_id="example.apps.googleusercontent.com",
        client_secret="secret",
        redirect_uri="https://bodylanguage.blue-labs.org/auth/google/callback",
    )
    verifier, challenge = client.create_pkce_pair()
    assert verifier
    assert challenge
    url = client.authorization_url("state-token", challenge)
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    assert parsed.netloc == "accounts.google.com"
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["https://bodylanguage.blue-labs.org/auth/google/callback"]
    assert query["scope"] == ["openid email profile"]


def test_oauth_state_cookie_round_trip() -> None:
    secret = b"0" * 32
    state = new_oauth_state("/charts/glucose", "verifier-1")
    token = encode_oauth_state(secret, state)
    restored = decode_oauth_state(secret, token)
    assert restored.state == state.state
    assert restored.code_verifier == "verifier-1"
    assert restored.next_path == "/charts/glucose"


def test_google_userinfo_requires_email_and_subject() -> None:
    identity = identity_from_userinfo(
        {
            "sub": "google-sub-1",
            "email": "David.Ford@blue-labs.org",
            "email_verified": True,
            "name": "David Ford",
            "picture": "https://example.test/avatar.png",
        }
    )
    assert identity.email == "david.ford@blue-labs.org"
    assert identity.email_verified is True
    assert identity.display_name == "David Ford"


def test_unauthenticated_hud_and_api_are_locked_when_google_is_configured() -> None:
    app = create_app()
    assert app.state.auth_enforced is True
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        dash = client.get("/")
        assert dash.status_code == 303
        assert dash.headers["location"].startswith("/login")
        api = client.get("/api/v1/glucose/chart")
        assert api.status_code == 401
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        privacy = client.get("/privacy")
        assert privacy.status_code == 200
        assert "Body Language privacy policy" in privacy.text
        assert "Health Connect" in privacy.text
        assert 'href="/privacy/delete"' in privacy.text
        delete_page = client.get("/privacy/delete")
        assert delete_page.status_code == 200
        assert "Delete Body Language data" in delete_page.text
        assert "admin@blue-labs.org" in delete_page.text
        login = client.get("/login")
        assert login.status_code == 200
        assert "Sign in with Google" in login.text
        assert 'href="/privacy"' in login.text


def test_google_callback_issues_session_for_owner(monkeypatch) -> None:
    app = create_app()
    assert app.state.auth_enforced is True

    async def _fake_exchange(self, http_client, code, code_verifier):
        return GoogleIdentity(
            sub="google-sub-owner",
            email="david.ford@blue-labs.org",
            email_verified=True,
            display_name="David",
        )

    monkeypatch.setattr(GoogleOAuthClient, "exchange_code", _fake_exchange)

    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        start = client.get("/auth/google/start?next=/")
        assert start.status_code == 303
        assert "accounts.google.com" in start.headers["location"]
        state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
        callback = client.get(f"/auth/google/callback?code=fake-code&state={state}")
        assert callback.status_code == 303
        assert callback.headers["location"] == "/"
        assert RollingSessionManager.COOKIE_NAME in callback.cookies
        dash = client.get("/")
        assert dash.status_code == 200
        assert "Dexcom G7" in dash.text


def test_unknown_google_account_is_denied(monkeypatch) -> None:
    app = create_app()
    assert app.state.auth_enforced is True

    async def _fake_exchange(self, http_client, code, code_verifier):
        return GoogleIdentity(
            sub="google-sub-stranger",
            email="stranger@example.com",
            email_verified=True,
            display_name="Stranger",
        )

    monkeypatch.setattr(GoogleOAuthClient, "exchange_code", _fake_exchange)

    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        start = client.get("/auth/google/start")
        state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
        callback = client.get(f"/auth/google/callback?code=fake-code&state={state}")
        assert callback.status_code == 303
        assert callback.headers["location"] == "/login?error=denied"


def test_presence_roster_includes_google_avatar_url() -> None:
    app = create_app()
    owner = app.state.repository._memory_users[DEFAULT_PROFILE_ID]
    owner.avatar_url = "https://lh3.googleusercontent.com/a/test-avatar"
    with TestClient(app) as client:
        with client.websocket_connect("/ws/telemetry?user_name=David") as ws:
            initial_packet = ws.receive_json()
            assert initial_packet["event_type"] == "presence_roster"
            assert initial_packet["value"][0]["avatar_url"] == owner.avatar_url
            drain_snapshot(ws)
        dash = client.get("/")
        assert dash.status_code == 200
        assert owner.avatar_url in dash.text
        assert 'referrerpolicy="no-referrer"' in dash.text
