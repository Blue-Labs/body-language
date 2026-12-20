"""Phase 1 unit tests: UTC enforcement, Fernet Key Vault, BIA scale equations, units, and tunables."""

from datetime import UTC, date, datetime, timedelta, timezone

from cryptography.fernet import Fernet

from body_language.core.crypto import (
    CredentialVaultCrypto,
    UTCModel,
    evaluate_key_health,
)
from body_language.core.tunables import TunableEntry, TunablesRegistry
from body_language.core.units import (
    convert_glucose,
    convert_temp_from_c,
    convert_weight_from_kg,
)
from body_language.ingestion.scale_bia import (
    BiometricProfile,
    calculate_bia_composition,
    compare_with_fitdays,
)


class SampleTimestampPayload(UTCModel):
    recorded_at: datetime


def test_utc_model_coerces_naive_and_offset_datetimes() -> None:
    naive = datetime(2026, 11, 2, 12, 30, 0)
    m1 = SampleTimestampPayload(recorded_at=naive)
    assert m1.recorded_at.tzinfo == UTC

    est = timezone(timedelta(hours=-5))
    offset_dt = datetime(2026, 11, 2, 7, 30, 0, tzinfo=est)
    m2 = SampleTimestampPayload(recorded_at=offset_dt)
    assert m2.recorded_at.tzinfo == UTC
    assert m2.recorded_at.hour == 12


def test_credential_vault_encrypt_decrypt_and_expiry() -> None:
    key = Fernet.generate_key().decode("utf-8")
    vault = CredentialVaultCrypto(key)
    token = vault.encrypt_secret("super-secret-dexcom-token")
    assert vault.decrypt_secret(token) == "super-secret-dexcom-token"

    now = datetime(2026, 11, 2, 12, 0, 0, tzinfo=UTC)
    soon = evaluate_key_health("dexcom", "G7 Token", now + timedelta(days=4), warn_days=7, now=now)
    assert soon.state == "expiring_soon"
    assert soon.days_left == 4

    expired = evaluate_key_health(
        "claude", "Vision Key", now - timedelta(hours=2), warn_days=7, now=now
    )
    assert expired.state == "expired"


def test_unit_conversions() -> None:
    assert convert_glucose(180.0, "mmol/L") == 10.0
    assert convert_glucose(104.0, "mg/dL") == 104.0
    assert convert_weight_from_kg(82.5, "lbs") == 181.9
    assert convert_temp_from_c(37.0, "F") == 98.6


def test_tunables_registry_coercion() -> None:
    reg = TunablesRegistry()
    reg.seed_in_memory(
        TunableEntry(
            key="dexcom.poll_seconds",
            category="ingestion",
            value="300",
            value_type="int",
        )
    )
    assert reg.get("dexcom.poll_seconds") == 300


def test_bia_scale_math_and_fitdays_comparator() -> None:
    profile = BiometricProfile(
        height_cm=180.0,
        birth_date=date(1980, 1, 1),
        biological_sex="male",
    )
    res = calculate_bia_composition(
        weight_kg=82.5,
        impedance_ohms=495,
        profile=profile,
    )
    assert 10.0 <= res.body_fat_pct <= 35.0
    assert res.bmr_kcal > 1400

    comp = compare_with_fitdays(res, fitdays_body_fat_pct=19.0)
    assert comp.delta_body_fat_pct == round(res.body_fat_pct - 19.0, 2)
