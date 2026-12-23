"""SQLAlchemy 2.0 Async ORM models for PostgreSQL + TimescaleDB + PostGIS."""

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from geoalchemy2 import Geometry
from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Double,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base for all Body Language database tables."""


class TunableModel(Base):
    """Runtime configuration table (`tunables`)."""

    __tablename__ = "tunables"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="general")
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    value_type: Mapped[str] = mapped_column(String(16), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class UserModel(Base):
    """Multi-tenant user profile with theme, color scheme, biometric constants, and unit preferences."""

    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_app_owner: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    height_cm: Mapped[float | None] = mapped_column(Double, nullable=True)
    birth_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    biological_sex: Mapped[str | None] = mapped_column(String(16), nullable=True)
    glycemic_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="normal", server_default="normal"
    )
    meal_memory_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=14, server_default="14"
    )
    nutrition_standard: Mapped[str] = mapped_column(
        String(16), nullable=False, default="auto", server_default="auto"
    )

    theme_name: Mapped[str] = mapped_column(String(32), nullable=False, default="future-medicine")
    color_scheme_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="device")

    unit_glucose: Mapped[str] = mapped_column(String(16), nullable=False, default="mg/dL")
    unit_weight: Mapped[str] = mapped_column(String(16), nullable=False, default="lbs")
    unit_temp: Mapped[str] = mapped_column(String(8), nullable=False, default="F")
    unit_distance: Mapped[str] = mapped_column(String(8), nullable=False, default="mi")

    totp_secret_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProfileShareModel(Base):
    """Family RBAC read-only sharing permissions."""

    __tablename__ = "profile_shares"
    __table_args__ = (UniqueConstraint("owner_user_id", "viewer_user_id"),)

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    owner_user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    viewer_user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PersonalAccessTokenModel(Base):
    """Hashed per-user personal access tokens for widgets and other non-browser clients."""

    __tablename__ = "personal_access_tokens"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProfileDeviceSettingsModel(Base):
    """Per-person Dexcom Share, watch, scale, and timezone settings."""

    __tablename__ = "profile_device_settings"

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    dexcom_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    dexcom_region: Mapped[str] = mapped_column(String(8), nullable=False, default="us")
    watch_mac: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    scale_mac: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="America/New_York")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VaultCredentialModel(Base):
    """Encrypted Key Vault for per-user device tokens and app-owner API keys."""

    __tablename__ = "vault_credentials"
    __table_args__ = (UniqueConstraint("user_id", "provider", "key_label"),)

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    key_label: Mapped[str] = mapped_column(String(120), nullable=False)
    encrypted_payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    warn_days_before: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    last_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class GeofenceModel(Base):
    """PostGIS 2D/3D Polygon Geofences."""

    __tablename__ = "geofences"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    activity_hint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    boundary: Mapped[Any] = mapped_column(Geometry("POLYGONZ", srid=4326), nullable=False)
    altitude_min_m: Mapped[float | None] = mapped_column(Double, nullable=True)
    altitude_max_m: Mapped[float | None] = mapped_column(Double, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TelemetryGlucoseModel(Base):
    """TimescaleDB Hypertable for Dexcom G7 glucose readings."""

    __tablename__ = "telemetry_glucose"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    value_mg_dl: Mapped[int] = mapped_column(Integer, nullable=False)
    trend_arrow: Mapped[str] = mapped_column(String(16), nullable=False)
    rate_of_change: Mapped[float | None] = mapped_column(Double, nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="dexcom_g7")


class TelemetryVitalModel(Base):
    """TimescaleDB Hypertable for Galaxy Watch 9 / S26 Ultra vitals."""

    __tablename__ = "telemetry_vitals"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    metric_type: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[float] = mapped_column(Double, nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="galaxy_watch_9")
    oxygen_interval: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    samsung_oxygen_uid: Mapped[str | None] = mapped_column(String(128))


class SamsungOxygenRevisionModel(Base):
    """Newest accepted SDK change for each Samsung oxygen record, including deletions."""

    __tablename__ = "samsung_oxygen_revisions"

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    uid: Mapped[str] = mapped_column(String(128), primary_key=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted: Mapped[bool] = mapped_column(Boolean, nullable=False)


class TelemetryScaleModel(Base):
    """TimescaleDB Hypertable for Ablegrid FI2016LB scale readings & Fitdays comparison."""

    __tablename__ = "telemetry_scale"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    weight_kg: Mapped[float] = mapped_column(Double, nullable=False)
    impedance_ohms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    calc_body_fat_pct: Mapped[float | None] = mapped_column(Double, nullable=True)
    calc_muscle_mass_kg: Mapped[float | None] = mapped_column(Double, nullable=True)
    calc_water_pct: Mapped[float | None] = mapped_column(Double, nullable=True)
    calc_bone_mass_kg: Mapped[float | None] = mapped_column(Double, nullable=True)
    calc_visceral_fat: Mapped[float | None] = mapped_column(Double, nullable=True)
    calc_bmr_kcal: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fitdays_body_fat_pct: Mapped[float | None] = mapped_column(Double, nullable=True)
    fitdays_muscle_mass_kg: Mapped[float | None] = mapped_column(Double, nullable=True)
    fitdays_water_pct: Mapped[float | None] = mapped_column(Double, nullable=True)
    raw_ble_hex: Mapped[str | None] = mapped_column(Text, nullable=True)


class TelemetryContextModel(Base):
    """TimescaleDB Hypertable for GPS location, keyboard activity, and semantic posture."""

    __tablename__ = "telemetry_context"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    location: Mapped[Any | None] = mapped_column(Geometry("POINTZ", srid=4326), nullable=True)
    matched_geofence_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("geofences.id", ondelete="SET NULL"), nullable=True
    )
    posture_state: Mapped[str] = mapped_column(String(32), nullable=False)
    keyboard_strokes_per_min: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(32), nullable=False)


class MealModel(Base):
    """AI Vision & manual meal logs with live adjustable `consumed_ratio`."""

    __tablename__ = "meals"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    image_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    classification: Mapped[str] = mapped_column(String(24), nullable=False)
    ai_model_used: Mapped[str] = mapped_column(String(64), nullable=False)
    base_calories: Mapped[int] = mapped_column(Integer, nullable=False)
    base_carbs_g: Mapped[float] = mapped_column(Double, nullable=False)
    base_protein_g: Mapped[float] = mapped_column(Double, nullable=False)
    base_fat_g: Mapped[float] = mapped_column(Double, nullable=False)
    consumed_ratio: Mapped[float] = mapped_column(Double, nullable=False, default=1.0)
    items_breakdown: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    glycemic_guidance: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    image_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    image_mime: Mapped[str | None] = mapped_column(String(64), nullable=True)
