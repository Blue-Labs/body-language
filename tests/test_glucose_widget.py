"""Compact glucose endpoint and personal access token authentication."""

from fastapi.testclient import TestClient

from body_language.auth.pat import (
    generate_personal_access_token,
    hash_personal_access_token,
    pat_allows_request,
)
from body_language.main import create_app


def test_pat_hash_and_glucose_scope() -> None:
    token = generate_personal_access_token()
    assert token.startswith("blpat_")
    assert hash_personal_access_token(token) != token
    assert pat_allows_request("/api/v1/glucose/current", "GET", ["glucose:read"]) is True
    assert pat_allows_request("/api/v1/glucose/chart", "GET", ["glucose:read"]) is False


def test_glucose_current_requires_session_or_pat() -> None:
    app = create_app()
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        denied = client.get("/api/v1/glucose/current")
        if app.state.auth_enforced:
            assert denied.status_code == 401
        else:
            assert denied.status_code == 200


def test_profile_can_issue_pat_for_glucose_current_only() -> None:
    app = create_app()
    with TestClient(app, follow_redirects=False) as client:
        created = client.post(
            "/api/v1/profile/tokens",
            json={"label": "Plasma taskbar", "scopes": ["glucose:read"]},
        )
        assert created.status_code == 200
        payload = created.json()
        token = payload["token"]
        assert token.startswith("blpat_")
        assert payload["token_prefix"] == token[:12]
        listed = client.get("/api/v1/profile/tokens")
        assert listed.status_code == 200
        listed_payload = listed.json()
        assert listed_payload["tokens"]
        assert "token" not in listed_payload["tokens"][0]
        assert "token_hash" not in listed_payload["tokens"][0]

        client.cookies.clear()
        current = client.get(
            "/api/v1/glucose/current",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert current.status_code == 200
        body = current.json()
        assert "value_mg_dl" in body
        assert "trend_arrow" in body
        assert "stale" in body
        chart = client.get(
            "/api/v1/glucose/chart",
            headers={"Authorization": f"Bearer {token}"},
        )
        manage = client.post(
            "/api/v1/profile/tokens",
            json={"label": "Should fail"},
            headers={"Authorization": f"Bearer {token}"},
        )
        if app.state.auth_enforced:
            assert chart.status_code == 401
            assert manage.status_code == 401


def test_revoked_pat_cannot_read_glucose() -> None:
    app = create_app()
    with TestClient(app, follow_redirects=False) as client:
        created = client.post("/api/v1/profile/tokens", json={"label": "Temp widget"})
        token = created.json()["token"]
        token_id = created.json()["id"]
        revoked = client.post(f"/api/v1/profile/tokens/{token_id}/revoke")
        assert revoked.status_code == 200
        client.cookies.clear()
        denied = client.get(
            "/api/v1/glucose/current",
            headers={"Authorization": f"Bearer {token}"},
        )
        if app.state.auth_enforced:
            assert denied.status_code == 401


def test_unauthenticated_client_cannot_issue_pat() -> None:
    app = create_app()
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.clear()
        created = client.post("/api/v1/profile/tokens", json={"label": "Nope"})
        if app.state.auth_enforced:
            assert created.status_code == 401
