"""Encrypted Key Vault CRUD manager and Avatar Key Expiration Monitor."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import Field

from body_language.core.crypto import (
    CredentialVaultCrypto,
    KeyHealthStatus,
    UTCModel,
    evaluate_key_health,
)


class StoredVaultCredential(UTCModel):
    """In-memory / DB-mapped representation of an encrypted user or system API key."""

    id: UUID = Field(default_factory=uuid4)
    user_id: UUID
    provider: str = Field(..., min_length=2, max_length=64)
    key_label: str = Field(..., min_length=2, max_length=120)
    encrypted_payload: bytes
    issued_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime | None = None
    warn_days_before: int = Field(default=7, ge=1, le=90)


class VaultKeyCreatePayload(UTCModel):
    """Pydantic request model for storing or rotating a device/service/API key from the UI."""

    provider: str = Field(..., min_length=2, max_length=64)
    key_label: str = Field(..., min_length=2, max_length=120)
    secret_plaintext: str = Field(..., min_length=1)
    expires_at: datetime | None = None
    warn_days_before: int = Field(default=7, ge=1, le=90)


class KeyVaultManager:
    """Manages encrypted per-user device tokens and app-owner API keys (Claude, Gemini, Maps, Dexcom)."""

    def __init__(self, master_key: str) -> None:
        self._crypto = CredentialVaultCrypto(master_key=master_key)
        self._records: dict[UUID, StoredVaultCredential] = {}

    def upsert_secret(
        self,
        user_id: UUID,
        provider: str,
        key_label: str,
        secret_plaintext: str,
    ) -> StoredVaultCredential:
        """Stores or replaces one labeled secret for a person."""
        for record in self._records.values():
            if (
                record.user_id == user_id
                and record.provider == provider
                and record.key_label == key_label
            ):
                return self.rotate_key(record.id, user_id, secret_plaintext)
        return self.store_key(
            user_id,
            VaultKeyCreatePayload(
                provider=provider,
                key_label=key_label,
                secret_plaintext=secret_plaintext,
            ),
        )

    def store_key(
        self,
        user_id: UUID,
        payload: VaultKeyCreatePayload,
    ) -> StoredVaultCredential:
        encrypted = self._crypto.encrypt_secret(payload.secret_plaintext)
        record = StoredVaultCredential(
            user_id=user_id,
            provider=payload.provider,
            key_label=payload.key_label,
            encrypted_payload=encrypted,
            expires_at=payload.expires_at,
            warn_days_before=payload.warn_days_before,
        )
        self._records[record.id] = record
        return record

    def rotate_key(
        self,
        key_id: UUID,
        user_id: UUID,
        new_plaintext: str,
        new_expires_at: datetime | None = None,
    ) -> StoredVaultCredential:
        record = self._records.get(key_id)
        if record is None or record.user_id != user_id:
            raise KeyError(f"Vault key {key_id} not found for user")
        record.encrypted_payload = self._crypto.encrypt_secret(new_plaintext)
        record.issued_at = datetime.now(UTC)
        record.expires_at = new_expires_at
        return record

    def adopt(self, record: StoredVaultCredential) -> None:
        """Loads a credential that was already encrypted and stored."""
        self._records[record.id] = record

    def user_ids_for_provider(self, provider: str) -> list[UUID]:
        """Returns user ids that have at least one stored secret for a provider."""
        found: list[UUID] = []
        seen: set[UUID] = set()
        for record in self._records.values():
            if record.provider == provider and record.user_id not in seen:
                seen.add(record.user_id)
                found.append(record.user_id)
        return found

    def secret_for(self, user_id: UUID, provider: str, key_label: str) -> str | None:
        for record in self._records.values():
            if (
                record.user_id == user_id
                and record.provider == provider
                and record.key_label == key_label
            ):
                return self._crypto.decrypt_secret(record.encrypted_payload)
        return None

    def decrypt_key(self, key_id: UUID, user_id: UUID) -> str:
        record = self._records.get(key_id)
        if record is None or record.user_id != user_id:
            raise KeyError(f"Vault key {key_id} not found for user")
        return self._crypto.decrypt_secret(record.encrypted_payload)

    def evaluate_user_keys(
        self,
        user_id: UUID,
        default_warn_days: int = 7,
        now: datetime | None = None,
    ) -> list[KeyHealthStatus]:
        """Evaluates all keys belonging to `user_id` and returns their health/expiry statuses."""
        statuses: list[KeyHealthStatus] = []
        for rec in self._records.values():
            if rec.user_id == user_id:
                status = evaluate_key_health(
                    provider=rec.provider,
                    key_label=rec.key_label,
                    expires_at=rec.expires_at,
                    warn_days=rec.warn_days_before or default_warn_days,
                    now=now,
                )
                statuses.append(status)
        return statuses
