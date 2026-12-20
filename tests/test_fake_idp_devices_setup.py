"""Local fake IdP login, per-person device settings, and the hookup guide."""

from fastapi.testclient import TestClient

from body_language.auth.session import RollingSessionManager
from body_language.core.config import get_bootstrap_settings
from body_language.db.repository import DEFAULT_PROFILE_ID
from body_language.main import create_app


def _enable_fake_idp(monkeypatch) -> None:
    monkeypatch.setenv("BLUELABS_FAKE_IDP", "true")
    get_bootstrap_settings.cache_clear()


def test_fake_idp_login_opens_the_owner_hud(monkeypatch) -> None:
    _enable_fake_idp(monkeypatch)
    app = create_app()
    assert app.state.fake_idp_enabled is True
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        login = client.get("/login")
        assert login.status_code == 200
        assert "Local test sign-in" in login.text
        assert "Sign in as David" in login.text
        signed_in = client.post(
            "/auth/dev/login",
            data={"email": "david.ford@blue-labs.org", "next": "/"},
        )
        assert signed_in.status_code == 303
        assert signed_in.headers["location"] == "/"
        assert RollingSessionManager.COOKIE_NAME in signed_in.cookies
        dash = client.get("/")
        assert dash.status_code == 200
        assert "Dexcom G7" in dash.text
        assert "Hook up devices" in dash.text


def test_fake_idp_can_sign_in_a_second_local_person(monkeypatch) -> None:
    _enable_fake_idp(monkeypatch)
    app = create_app()
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        signed_in = client.post(
            "/auth/dev/login",
            data={"email": "tester@localhost.invalid", "next": "/setup"},
        )
        assert signed_in.status_code == 303
        assert signed_in.headers["location"] == "/setup"
        setup = client.get("/setup")
        assert setup.status_code == 200
        assert "How to hook up your devices" in setup.text
        devices = client.get("/api/v1/profile/devices")
        assert devices.status_code == 200
        assert devices.json()["dexcom_username_set"] is False


def test_fake_idp_stays_off_for_the_public_host(monkeypatch) -> None:
    _enable_fake_idp(monkeypatch)
    app = create_app()
    with TestClient(
        app, base_url="https://bodylanguage.blue-labs.org", follow_redirects=False
    ) as client:
        client.cookies.clear()
        login = client.get("/login")
        assert login.status_code == 200
        assert "Local test sign-in" not in login.text
        denied = client.post(
            "/auth/dev/login",
            data={"email": "david.ford@blue-labs.org", "next": "/"},
        )
        assert denied.status_code == 303
        assert denied.headers["location"] == "/login?error=dev"


def test_device_settings_keep_dexcom_secrets_off_the_wire() -> None:
    app = create_app()
    with TestClient(app) as client:
        saved = client.put(
            "/api/v1/profile/devices",
            json={
                "dexcom_enabled": True,
                "dexcom_region": "us",
                "watch_mac": "aa:bb:cc:dd:ee:ff",
                "scale_mac": "11:22:33:44:55:66",
                "timezone": "America/New_York",
                "dexcom_username": "share-user",
                "dexcom_password": "share-secret",
            },
        )
        assert saved.status_code == 200
        body = saved.json()
        assert body["dexcom_username_set"] is True
        assert body["dexcom_password_set"] is True
        assert "share-secret" not in saved.text
        assert "share-user" not in saved.text
        assert body["watch_mac"] == "AA:BB:CC:DD:EE:FF"
        loaded = client.get("/api/v1/profile/devices").json()
        assert loaded["scale_mac"] == "11:22:33:44:55:66"
        assert (
            app.state.key_vault.secret_for(DEFAULT_PROFILE_ID, "dexcom", "password")
            == "share-secret"
        )


def test_ingest_token_writes_to_the_token_owner() -> None:
    app = create_app()
    with TestClient(app) as owner:
        tester = app.state.repository._memory_users.get(DEFAULT_PROFILE_ID)
        assert tester is not None
        created = owner.post(
            "/api/v1/profile/tokens",
            json={"label": "Phone ingest", "scopes": ["ingest:write"]},
        )
        assert created.status_code == 200
        token = created.json()["token"]
        posted = owner.post(
            "/api/v1/ingest/s26-batch",
            headers={"Authorization": f"Bearer {token}"},
            json=[
                {
                    "metric_type": "heart_rate",
                    "value": 77,
                    "unit": "bpm",
                    "source": "test_ingest_token",
                }
            ],
        )
        assert posted.status_code == 200
        assert posted.json()["ingested_count"] == 1


def test_setup_page_explains_dexcom_samsung_watch_and_scale() -> None:
    app = create_app()
    with TestClient(app) as client:
        page = client.get("/setup")
        assert page.status_code == 200
        html = page.text
        assert "How to hook up your devices" in html
        assert "Dexcom G7 Share" in html
        assert "Samsung Health" in html
        assert "Galaxy Watch" in html
        assert "Pixel 10 and Google Health" in html
        assert "Google Health" in html
        assert "Ablegrid scale" in html
        assert "Weigh myself" in html
        assert "Generate phone ingest token" in html
        assert "higher daily step total" in html
