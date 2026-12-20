"""Google OAuth2 / OpenID Connect authorization-code flow with PKCE."""

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from pydantic import BaseModel, Field

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
OAUTH_STATE_COOKIE = "bluelabs_oauth_state"
OAUTH_STATE_TTL = timedelta(minutes=10)
GOOGLE_SCOPES = "openid email profile"


class GoogleIdentity(BaseModel):
    """Verified Google account claims used to bind a Body Language user."""

    sub: str
    email: str
    email_verified: bool = False
    display_name: str
    avatar_url: str | None = None


class GoogleOAuthState(BaseModel):
    """CSRF state and PKCE verifier stored in a short-lived signed cookie."""

    state: str
    code_verifier: str
    next_path: str = "/"
    issued_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def is_expired(self, now: datetime | None = None) -> bool:
        ref = now.astimezone(UTC) if now else datetime.now(UTC)
        return ref >= self.issued_at.astimezone(UTC) + OAUTH_STATE_TTL


class GoogleOAuthClient:
    """Builds Google authorize URLs and exchanges callback codes for identity claims."""

    def __init__(self, client_id: str, client_secret: str, redirect_uri: str) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.redirect_uri)

    def create_pkce_pair(self) -> tuple[str, str]:
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        return verifier, challenge

    def authorization_url(self, state: str, code_challenge: str) -> str:
        query = urlencode(
            {
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "response_type": "code",
                "scope": GOOGLE_SCOPES,
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "access_type": "online",
                "prompt": "select_account",
            }
        )
        return f"{GOOGLE_AUTH_URL}?{query}"

    async def exchange_code(
        self,
        http_client: Any,
        code: str,
        code_verifier: str,
    ) -> GoogleIdentity:
        token_response = await http_client.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "code": code,
                "code_verifier": code_verifier,
                "grant_type": "authorization_code",
                "redirect_uri": self.redirect_uri,
            },
            headers={"Accept": "application/json"},
        )
        token_response.raise_for_status()
        token_payload = token_response.json()
        access_token = token_payload.get("access_token")
        if not access_token:
            raise ValueError("Google token response did not include an access token")

        userinfo_response = await http_client.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        userinfo_response.raise_for_status()
        return identity_from_userinfo(userinfo_response.json())


def identity_from_userinfo(payload: dict[str, Any]) -> GoogleIdentity:
    """Normalizes a Google userinfo payload into a verified identity."""
    email = str(payload.get("email") or "").strip().lower()
    sub = str(payload.get("sub") or "").strip()
    if not email or not sub:
        raise ValueError("Google userinfo is missing email or subject")
    verified = payload.get("email_verified")
    email_verified = verified is True or str(verified).lower() == "true"
    display_name = str(payload.get("name") or email.split("@", 1)[0]).strip()
    avatar = payload.get("picture")
    return GoogleIdentity(
        sub=sub,
        email=email,
        email_verified=email_verified,
        display_name=display_name,
        avatar_url=str(avatar) if avatar else None,
    )


def encode_oauth_state(secret: bytes, state: GoogleOAuthState) -> str:
    """Signs OAuth CSRF/PKCE state for the short-lived callback cookie."""
    payload = base64.urlsafe_b64encode(state.model_dump_json().encode("utf-8")).decode("ascii")
    signature = hmac.new(secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def decode_oauth_state(secret: bytes, token: str, now: datetime | None = None) -> GoogleOAuthState:
    """Verifies and parses the OAuth state cookie."""
    try:
        payload, signature = token.split(".", 1)
    except ValueError as exc:
        raise ValueError("Malformed OAuth state") from exc
    expected = hmac.new(secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise ValueError("Invalid OAuth state signature")
    raw = base64.urlsafe_b64decode(payload.encode("ascii"))
    state = GoogleOAuthState.model_validate_json(raw)
    if state.is_expired(now=now):
        raise ValueError("OAuth state has expired")
    return state


def new_oauth_state(next_path: str, code_verifier: str) -> GoogleOAuthState:
    """Creates a fresh CSRF state record for a Google login redirect."""
    safe_next = next_path if next_path.startswith("/") and not next_path.startswith("//") else "/"
    return GoogleOAuthState(
        state=secrets.token_urlsafe(32),
        code_verifier=code_verifier,
        next_path=safe_next,
        issued_at=datetime.now(UTC),
    )


def parse_allowed_emails(raw: str | None) -> set[str]:
    """Splits a comma-separated allow-list into lowercase emails."""
    if not raw:
        return set()
    return {item.strip().lower() for item in raw.split(",") if item.strip()}
