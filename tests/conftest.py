"""Shared pytest fixtures. Auto-issue a session cookie when Google auth is enforced."""

import pytest
from fastapi.testclient import TestClient

from body_language.auth.session import RollingSessionManager
from body_language.db.repository import DEFAULT_OWNER_EMAIL, DEFAULT_PROFILE_ID


def issue_owner_session_cookie(app) -> str:
    """Returns a signed owner session token for the given FastAPI app."""
    token, _claims = app.state.session_manager.issue_token(
        user_id=DEFAULT_PROFILE_ID,
        email=DEFAULT_OWNER_EMAIL,
        display_name="David",
        auth_method="google_oauth2",
        is_app_owner=True,
        ttl_days=int(app.state.tunables.get("auth.session_rolling_ttl_days", 7)),
    )
    return token


@pytest.fixture(autouse=True)
def authenticate_test_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    """Attach an owner session to TestClient when the HUD is locked behind Google login."""
    original_init = TestClient.__init__

    def _init_with_session(self, app, *args, **kwargs):
        original_init(self, app, *args, **kwargs)
        if getattr(app.state, "auth_enforced", False):
            self.cookies.set(
                RollingSessionManager.COOKIE_NAME,
                issue_owner_session_cookie(app),
            )

    monkeypatch.setattr(TestClient, "__init__", _init_with_session)
