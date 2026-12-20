"""7-day rolling HMAC-signed session tokens, TOTP verification, and RBAC sharing evaluator."""

import base64
import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

import pyotp
from pydantic import BaseModel

type AccessLevel = Literal["owner", "viewer", "denied"]
type AuthMethod = Literal["passkey", "totp", "google_oauth2", "dev_idp"]


class SessionClaims(BaseModel):
    """Validated claims inside the 7-day rolling HTTPOnly session token."""

    user_id: UUID
    email: str
    display_name: str
    is_app_owner: bool = False
    auth_method: AuthMethod
    issued_at: datetime
    expires_at: datetime
    mfa_verified: bool = True

    def is_expired(self, now: datetime | None = None) -> bool:
        ref = now.astimezone(UTC) if now else datetime.now(UTC)
        return ref >= self.expires_at.astimezone(UTC)

    def should_roll(self, ttl_days: int = 7, now: datetime | None = None) -> bool:
        """Returns True if more than 10% of the rolling window has elapsed."""
        ref = now.astimezone(UTC) if now else datetime.now(UTC)
        remaining = (self.expires_at.astimezone(UTC) - ref).total_seconds()
        total = ttl_days * 86400.0
        return 0 < remaining < (total * 0.90)


class RollingSessionManager:
    """Signs, verifies, and seamlessly rolls 7-day session cookies after Passkey/OTP auth."""

    COOKIE_NAME: str = "bluelabs_session"

    def __init__(self, master_key: str) -> None:
        self._secret = hashlib.sha256(master_key.encode("utf-8")).digest()

    def issue_token(
        self,
        user_id: UUID,
        email: str,
        display_name: str,
        auth_method: AuthMethod,
        is_app_owner: bool = False,
        ttl_days: int = 7,
        now: datetime | None = None,
    ) -> tuple[str, SessionClaims]:
        ref = now.astimezone(UTC) if now else datetime.now(UTC)
        claims = SessionClaims(
            user_id=user_id,
            email=email,
            display_name=display_name,
            is_app_owner=is_app_owner,
            auth_method=auth_method,
            issued_at=ref,
            expires_at=ref + timedelta(days=ttl_days),
            mfa_verified=True,
        )
        payload_bytes = claims.model_dump_json().encode("utf-8")
        b64_payload = base64.urlsafe_b64encode(payload_bytes).decode("ascii")
        sig = hmac.new(self._secret, b64_payload.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{b64_payload}.{sig}", claims

    def verify_token(self, token: str, now: datetime | None = None) -> SessionClaims:
        try:
            b64_payload, sig = token.split(".", 1)
        except ValueError as exc:
            raise ValueError("Malformed session token") from exc

        expected_sig = hmac.new(
            self._secret, b64_payload.encode("ascii"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            raise ValueError("Invalid session token signature")

        raw_json = base64.urlsafe_b64decode(b64_payload.encode("ascii"))
        claims = SessionClaims.model_validate_json(raw_json)
        if claims.is_expired(now=now):
            raise ValueError("Session token has expired")
        return claims

    def refresh_if_needed(
        self, token: str, ttl_days: int = 7, now: datetime | None = None
    ) -> tuple[str, SessionClaims, bool]:
        """Verifies token and issues a fresh 7-day rolling token if eligible."""
        claims = self.verify_token(token, now=now)
        if claims.should_roll(ttl_days=ttl_days, now=now):
            new_token, new_claims = self.issue_token(
                user_id=claims.user_id,
                email=claims.email,
                display_name=claims.display_name,
                auth_method=claims.auth_method,
                is_app_owner=claims.is_app_owner,
                ttl_days=ttl_days,
                now=now,
            )
            return new_token, new_claims, True
        return token, claims, False


class TOTPService:
    """RFC 6238 TOTP generator and verifier for authenticator apps."""

    @staticmethod
    def generate_secret() -> str:
        return pyotp.random_base32()

    @staticmethod
    def provisioning_uri(secret: str, email: str, issuer: str = "Body Language") -> str:
        totp = pyotp.TOTP(secret)
        return totp.provisioning_uri(name=email, issuer_name=issuer)

    @staticmethod
    def verify_code(secret: str, code: str, valid_window: int = 1) -> bool:
        totp = pyotp.TOTP(secret)
        return bool(totp.verify(code.strip(), valid_window=valid_window))


def evaluate_profile_access(
    actor_user_id: UUID,
    target_profile_id: UUID,
    required_scope: str,
    shared_scopes_map: dict[tuple[UUID, UUID], list[str]],
    requested_write: bool = False,
) -> AccessLevel:
    """Enforces strict read/write RBAC: Owners have R/W; family shares grant Read-Only per scope."""
    if actor_user_id == target_profile_id:
        return "owner"

    if requested_write:
        return "denied"

    granted_scopes = shared_scopes_map.get((target_profile_id, actor_user_id), [])
    if required_scope in granted_scopes:
        return "viewer"
    return "denied"
