"""Manual bathroom-scale weigh-in for profiles without a smart scale."""

from fastapi.testclient import TestClient

from body_language.auth.session import RollingSessionManager
from body_language.db.repository import DEFAULT_PROFILE_ID
from body_language.main import create_app


def test_dashboard_includes_weigh_myself_menu() -> None:
    app = create_app()
    with TestClient(app) as client:
        html = client.get("/").text
        assert "Weigh myself" in html
        assert 'id="modal-weigh-in"' in html
        assert 'id="weigh-weight-input"' in html


def test_manual_weigh_in_updates_owner_hud() -> None:
    app = create_app()
    with TestClient(app) as client:
        saved = client.post("/api/v1/scale/weigh-in", json={"weight": 181.8, "unit": "lbs"})
        assert saved.status_code == 200
        payload = saved.json()
        assert payload["weight_lbs"] == 181.8
        html = client.get("/").text
        assert 'data-telemetry-id="scale-weight-current">181.8 lbs<' in html
        assert 'data-telemetry-id="scale-height-current">180 cm<' in html
        assert 'data-telemetry-id="scale-bmi-current">25.5<' in html


def test_manual_weigh_in_rejects_impossible_weight() -> None:
    app = create_app()
    with TestClient(app) as client:
        rejected = client.post("/api/v1/scale/weigh-in", json={"weight": 12, "unit": "lbs"})
        assert rejected.status_code == 422


def test_manual_weigh_in_stays_on_the_signed_in_profile() -> None:
    app = create_app()
    with TestClient(app) as owner_client:
        created = owner_client.post(
            "/api/v1/profile/shares",
            json={"email": "sister.weigh@example.com", "display_name": "Sister"},
        )
        assert created.status_code == 200

    sister = None
    for user in app.state.repository._memory_users.values():
        if user.email == "sister.weigh@example.com":
            sister = user
            break
    assert sister is not None

    token, _claims = app.state.session_manager.issue_token(
        user_id=sister.id,
        email=sister.email,
        display_name=sister.display_name,
        auth_method="google_oauth2",
        is_app_owner=False,
        ttl_days=7,
    )
    owner_before = app.state.repository.snapshot.scale_weight_kg
    with TestClient(app, follow_redirects=False) as sister_client:
        sister_client.cookies.clear()
        sister_client.cookies.set(RollingSessionManager.COOKIE_NAME, token)
        saved = sister_client.post("/api/v1/scale/weigh-in", json={"weight": 64.2, "unit": "kg"})
        assert saved.status_code == 200
        assert saved.json()["weight_kg"] == 64.2
        html = sister_client.get("/").text
        assert "141.5 lbs" in html or "141.6 lbs" in html
    assert app.state.repository.snapshot.scale_weight_kg == owner_before
    assert sister.id != DEFAULT_PROFILE_ID


def test_manual_weigh_in_uses_saved_height_to_show_bmi() -> None:
    app = create_app()
    with TestClient(app) as owner_client:
        created = owner_client.post(
            "/api/v1/profile/shares",
            json={"email": "lily.bmi@example.com", "display_name": "Lily"},
        )
        assert created.status_code == 200

    lily = None
    for user in app.state.repository._memory_users.values():
        if user.email == "lily.bmi@example.com":
            lily = user
            break
    assert lily is not None

    token, _claims = app.state.session_manager.issue_token(
        user_id=lily.id,
        email=lily.email,
        display_name=lily.display_name,
        auth_method="google_oauth2",
        is_app_owner=False,
        ttl_days=7,
    )
    owner_height_before = app.state.repository.snapshot.height_cm
    with TestClient(app, follow_redirects=False) as lily_client:
        lily_client.cookies.clear()
        lily_client.cookies.set(RollingSessionManager.COOKIE_NAME, token)
        saved_profile = lily_client.post(
            "/api/v1/profile/preferences",
            json={
                "theme_name": "future-medicine",
                "color_scheme_mode": "device",
                "unit_glucose": "mg/dL",
                "unit_weight": "lbs",
                "biological_sex": "female",
                "height_cm": 167,
            },
        )
        assert saved_profile.status_code == 200
        saved = lily_client.post("/api/v1/scale/weigh-in", json={"weight": 72.57, "unit": "kg"})
        assert saved.status_code == 200
        payload = saved.json()
        assert payload["height_cm"] == 167
        assert payload["bmi"] == 26.0
        html = lily_client.get("/").text
        assert 'data-telemetry-id="scale-height-current">167 cm<' in html
        assert 'data-telemetry-id="scale-bmi-current">26.0<' in html
        assert 'data-height-cm="167' in html
        assert 'data-biological-sex="female"' in html
    assert app.state.repository.snapshot.height_cm == owner_height_before
