"""UTC enforcement base models, Fernet Key Vault encryption, and key expiration evaluator."""

from datetime import UTC, datetime
from typing import Any, Literal

from cryptography.fernet import Fernet
from pydantic import BaseModel, ConfigDict, model_validator

type KeyState = Literal["valid", "expiring_soon", "expired"]


def ensure_utc(dt: datetime) -> datetime:
    """Coerces any datetime to timezone-aware UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class UTCModel(BaseModel):
    """Base Pydantic model that guarantees all datetime fields are normalized to UTC."""

    model_config = ConfigDict(populate_by_name=True)

    @model_validator(mode="after")
    def _normalize_datetimes_to_utc(self) -> Any:
        for field_name in self.__class__.model_fields:
            val = getattr(self, field_name, None)
            if isinstance(val, datetime):
                object.__setattr__(self, field_name, ensure_utc(val))
        return self


class CredentialVaultCrypto:
    """Encrypts and decrypts user device tokens and app-owner API keys at rest."""

    def __init__(self, master_key: str | bytes) -> None:
        key_bytes = master_key.encode("utf-8") if isinstance(master_key, str) else master_key
        self._fernet = Fernet(key_bytes)

    def encrypt_secret(self, plaintext: str) -> bytes:
        return self._fernet.encrypt(plaintext.encode("utf-8"))

    def decrypt_secret(self, token: bytes) -> str:
        return self._fernet.decrypt(token).decode("utf-8")


def encrypt_secret_text(master_key: str, plaintext: str) -> str:
    """Encrypts a secret string for storage in a write-only tunable."""
    return CredentialVaultCrypto(master_key).encrypt_secret(plaintext).decode("ascii")


def decrypt_secret_text(master_key: str, token: str) -> str | None:
    """Decrypts a write-only tunable secret, returning None when it cannot be read."""
    cleaned = token.strip()
    if not cleaned:
        return None
    try:
        return CredentialVaultCrypto(master_key).decrypt_secret(cleaned.encode("ascii"))
    except Exception:
        return None


class KeyHealthStatus(UTCModel):
    """Evaluated health and expiration countdown for a stored credential."""

    provider: str
    label: str
    state: KeyState
    days_left: int | None = None
    expires_at: datetime | None = None


def evaluate_key_health(
    provider: str,
    key_label: str,
    expires_at: datetime | None,
    warn_days: int = 7,
    now: datetime | None = None,
) -> KeyHealthStatus:
    """Evaluates whether an API key or OAuth token is valid, expiring soon, or expired."""
    if expires_at is None:
        return KeyHealthStatus(
            provider=provider,
            label=key_label,
            state="valid",
            days_left=None,
            expires_at=None,
        )

    ref_now = ensure_utc(now) if now else datetime.now(UTC)
    exp_utc = ensure_utc(expires_at)
    delta_seconds = (exp_utc - ref_now).total_seconds()
    days_left = int(delta_seconds // 86400)

    if delta_seconds <= 0:
        state: KeyState = "expired"
    elif days_left <= warn_days:
        state = "expiring_soon"
    else:
        state = "valid"

    return KeyHealthStatus(
        provider=provider,
        label=key_label,
        state=state,
        days_left=days_left,
        expires_at=exp_utc,
    )
