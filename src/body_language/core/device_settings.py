"""Per-person device and Dexcom Share settings."""

from uuid import UUID

from pydantic import Field

from body_language.core.crypto import UTCModel

DEXCOM_REGIONS = frozenset({"us", "ous", "jp"})


class ProfileDeviceSettings(UTCModel):
    """Device pairing and Dexcom Share options for one signed-in person."""

    user_id: UUID
    dexcom_enabled: bool = True
    dexcom_region: str = "us"
    watch_mac: str = ""
    scale_mac: str = ""
    timezone: str = "America/New_York"


class ProfileDeviceSettingsUpdate(UTCModel):
    """Write payload for a person's Security device panel."""

    dexcom_enabled: bool = True
    dexcom_region: str = Field(default="us", min_length=2, max_length=8)
    watch_mac: str = Field(default="", max_length=32)
    scale_mac: str = Field(default="", max_length=32)
    timezone: str = Field(default="America/New_York", min_length=1, max_length=64)
    dexcom_username: str | None = Field(default=None, max_length=255)
    dexcom_password: str | None = Field(default=None, max_length=255)


def normalize_mac(value: str | None) -> str:
    """Returns an uppercase BLE MAC, or empty when unset."""
    return (value or "").strip().upper()


def normalize_dexcom_region(value: str | None) -> str:
    """Keeps Dexcom Share on a supported region."""
    region = (value or "us").strip().lower()
    return region if region in DEXCOM_REGIONS else "us"
