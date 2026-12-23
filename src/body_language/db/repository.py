"""Async PostgreSQL + TimescaleDB + PostGIS Repository with automatic graceful fallback
when running unit tests without a live PostgreSQL instance, plus timestamp/source purge helpers.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from pydantic import Field, PrivateAttr
from sqlalchemy import and_, case, delete, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import defer

from body_language.auth.pat import (
    generate_personal_access_token,
    hash_personal_access_token,
    normalize_pat_scopes,
    personal_access_token_prefix,
)
from body_language.core.chart_explore import ChartSubject, subject_slug
from body_language.core.crypto import UTCModel, ensure_utc
from body_language.core.device_settings import (
    ProfileDeviceSettings,
    normalize_dexcom_region,
    normalize_mac,
)
from body_language.core.oxygen import SAMSUNG_OXYGEN_SOURCE, OxygenInterval, SamsungOxygenRecord
from body_language.core.steps import STEP_SOURCE_PRIORITY, StepReading, best_step_reading
from body_language.core.tunables import TunableEntry, TunablesRegistry
from body_language.core.websocket_bus import TelemetryPacket
from body_language.db.models import (
    MealModel,
    PersonalAccessTokenModel,
    ProfileDeviceSettingsModel,
    ProfileShareModel,
    SamsungOxygenRevisionModel,
    TelemetryContextModel,
    TelemetryGlucoseModel,
    TelemetryScaleModel,
    TelemetryVitalModel,
    TunableModel,
    UserModel,
    VaultCredentialModel,
)
from body_language.ingestion.context_geofence import ContextTelemetryPayload, ResolvedContextEvent
from body_language.ingestion.scale_bia import FitdaysComparisonReport, body_mass_index
from body_language.ingestion.scale_ble_daemon import RawScaleBroadcast
from body_language.services.key_vault_service import StoredVaultCredential
from body_language.services.meal_vision import MealAnalysisResult

DEFAULT_PROFILE_ID = UUID("00000000-0000-0000-0000-000000000001")
DEFAULT_OWNER_EMAIL = "david.ford@blue-labs.org"
_GLUCOSE_MEMORY_RETENTION = timedelta(days=4)
_VITAL_MEMORY_RETENTION = timedelta(days=4)
_BODY_FAT_MEMORY_RETENTION = timedelta(days=400)
_GLYCEMIC_STATUSES = {"normal", "prediabetes", "diabetic"}
_NUTRITION_STANDARDS = {"auto", "USDA", "CFIA"}
DEFAULT_SHARE_SCOPES = ["glucose", "vitals", "scale", "context"]
VIEW_PROFILE_COOKIE = "bluelabs_view_profile"


def _step_source_priority(source_column: Any) -> Any:
    return case(STEP_SOURCE_PRIORITY, value=source_column, else_=0)


class StoredMeal(UTCModel):
    """Saved meal log used by the glucose chart and photo endpoint."""

    meal_id: UUID
    user_id: UUID
    recorded_at: datetime
    classification: str
    consumed_ratio: float
    base_calories: int
    base_carbs_g: float
    base_protein_g: float
    base_fat_g: float
    items_breakdown: list[dict[str, Any]]
    notes: str | None = None
    glycemic_guidance: dict[str, Any] = Field(default_factory=dict)
    has_image: bool = False
    image_mime: str | None = None


class AuthenticatedUser(UTCModel):
    """Signed-in Body Language user resolved from Google identity claims."""

    id: UUID
    email: str
    display_name: str
    is_app_owner: bool = False
    google_sub: str | None = None
    avatar_url: str | None = None


class PersonalAccessTokenRecord(UTCModel):
    """Stored personal access token metadata. The raw secret is never persisted."""

    id: UUID
    user_id: UUID
    label: str
    token_prefix: str
    token_hash: str
    scopes: list[str]
    created_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


class IssuedPersonalAccessToken(UTCModel):
    """Newly created PAT, including the one-time plaintext secret."""

    record: PersonalAccessTokenRecord
    token: str


class ProfileShareRecord(UTCModel):
    """A read-only grant from one profile owner to one viewer."""

    id: UUID
    owner_user_id: UUID
    viewer_user_id: UUID
    scopes: list[str]
    created_at: datetime
    owner_email: str = ""
    owner_display_name: str = ""
    viewer_email: str = ""
    viewer_display_name: str = ""
    viewer_signed_in: bool = False


class ViewableProfile(UTCModel):
    """A profile the signed-in user may inspect: their own, or one shared with them."""

    id: UUID
    label: str
    slug: str
    is_self: bool = False


class DashboardSnapshot(UTCModel):
    """Latest telemetry snapshot used to populate the HUD on initial page load or refresh."""

    glucose_display: str = "104 mg/dL →"
    glucose_recorded_at: datetime | None = None
    watch_hr_display: str = "68 bpm"
    watch_hr_recorded_at: datetime | None = None
    watch_spo2_display: str = "98%"
    watch_spo2_recorded_at: datetime | None = None
    watch_steps_display: str = "4,820"
    watch_steps_recorded_at: datetime | None = None
    watch_steps_source: str = ""
    _step_readings: dict[str, StepReading] = PrivateAttr(default_factory=dict)
    watch_bp_display: str = "—"
    watch_bp_recorded_at: datetime | None = None
    bp_systolic: int | None = None
    bp_diastolic: int | None = None
    bp_systolic_at: datetime | None = None
    bp_diastolic_at: datetime | None = None
    scale_weight_display: str = "181.8 lbs"
    scale_bf_display: str = "18.4%"
    scale_bmr_display: str = "1,825 kcal"
    posture_display: str = "AT_KEYBOARD"

    # Numeric biometric & telemetry state for 3D Holographic Digital Twin hydration
    biological_sex: str = "male"
    height_cm: float = 180.0
    birth_date: date = date(1980, 1, 1)
    glycemic_status: str = "normal"
    meal_memory_days: int = 14
    nutrition_standard: str = "auto"
    scale_weight_kg: float = 82.46
    scale_bf_pct: float = 18.4
    scale_visceral_fat: float = 8.5
    scale_muscle_mass_kg: float = 36.2
    glucose_mg_dl: int = 104
    glucose_rate_of_change: float = 0.0
    watch_hr_bpm: float = 68.0

    def height_display(self) -> str:
        """Profile height for the scale card, or an em dash when height is unset."""
        if self.height_cm <= 50.0:
            return "—"
        if abs(self.height_cm - round(self.height_cm)) < 0.05:
            return f"{int(round(self.height_cm))} cm"
        return f"{self.height_cm:.1f} cm"

    def bmi_value(self) -> float | None:
        """BMI from the latest weight and the profile height."""
        return body_mass_index(self.scale_weight_kg, self.height_cm)

    def bmi_display(self) -> str:
        """BMI readout for the scale card."""
        value = self.bmi_value()
        return f"{value:.1f}" if value is not None else "—"

    def height_packet(self) -> TelemetryPacket:
        return TelemetryPacket(
            event_type="telemetry_scalar",
            target_id="scale-height-current",
            domain="profile",
            value=self.height_display().removesuffix(" cm") if self.height_cm > 50.0 else "—",
            unit="cm" if self.height_cm > 50.0 else None,
            extra={"height_cm": self.height_cm, "biological_sex": self.biological_sex},
        )

    def bmi_packet(self) -> TelemetryPacket:
        bmi = self.bmi_value()
        return TelemetryPacket(
            event_type="telemetry_scalar",
            target_id="scale-bmi-current",
            domain="scale_bmi",
            value=self.bmi_display(),
            extra={
                "bmi": bmi,
                "weight_kg": self.scale_weight_kg,
                "height_cm": self.height_cm,
                "biological_sex": self.biological_sex,
            },
        )

    def steps_today(
        self,
        timezone_name: str = "America/New_York",
        now: datetime | None = None,
    ) -> str:
        """Step total since local midnight. Yesterday's last sample does not carry over."""
        recorded = self.watch_steps_recorded_at
        if recorded is None:
            return "0"
        try:
            zone = ZoneInfo(timezone_name)
        except Exception:
            zone = ZoneInfo("America/New_York")
        moment = (now or datetime.now(UTC)).astimezone(zone)
        if recorded.astimezone(zone).date() != moment.date():
            return "0"
        return self.watch_steps_display

    def note_daily_steps(
        self,
        value: float,
        recorded_at: datetime,
        timezone_name: str = "America/New_York",
        now: datetime | None = None,
        *,
        source: str = "",
    ) -> None:
        """Projects today's preferred cumulative step total."""
        recorded = ensure_utc(recorded_at)
        try:
            zone = ZoneInfo(timezone_name)
        except Exception:
            zone = ZoneInfo("America/New_York")
        moment = (now or datetime.now(UTC)).astimezone(zone)
        if recorded.astimezone(zone).date() != moment.date():
            return
        if (
            self.watch_steps_recorded_at is not None
            and self.watch_steps_recorded_at.astimezone(zone).date() != moment.date()
        ):
            self._step_readings.clear()
        incoming = StepReading(recorded, value, source)
        current = self._step_readings.get(incoming.channel)
        if current is None or incoming.channel_order >= current.channel_order:
            self._step_readings[incoming.channel] = incoming
        best = best_step_reading(self._step_readings)
        self.watch_steps_display = f"{int(round(best.value)):,}"
        self.watch_steps_recorded_at = best.recorded_at
        self.watch_steps_source = best.source

    def _bp_packet(self) -> TelemetryPacket:
        packet = TelemetryPacket(
            event_type="telemetry_scalar",
            target_id="watch-bp-current",
            domain="blood_pressure",
            value=self.watch_bp_display,
            unit="mmHg",
        )
        if self.watch_bp_recorded_at is not None:
            packet.recorded_at = self.watch_bp_recorded_at
        return packet

    def hud_packets(
        self,
        timezone_name: str = "America/New_York",
        now: datetime | None = None,
    ) -> list[TelemetryPacket]:
        """Current tracked readings, in the same shape live updates use."""
        scale_extra = {
            "weight_kg": self.scale_weight_kg,
            "bmi": self.bmi_value(),
            "body_fat_pct": self.scale_bf_pct,
            "visceral_fat_rating": self.scale_visceral_fat,
            "muscle_mass_kg": self.scale_muscle_mass_kg,
            "height_cm": self.height_cm,
            "biological_sex": self.biological_sex,
        }
        glucose = TelemetryPacket(
            event_type="telemetry_scalar",
            target_id="glucose-current",
            domain="glucose",
            value=self.glucose_display,
            extra={
                "value_mg_dl": self.glucose_mg_dl,
                "rate_of_change": self.glucose_rate_of_change,
                "source": "dexcom_g7",
            },
        )
        if self.glucose_recorded_at is not None:
            glucose.recorded_at = self.glucose_recorded_at
        return [
            glucose,
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id="watch-hr-current",
                domain="heart_rate",
                value=round(self.watch_hr_bpm),
                unit="bpm",
            ),
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id="watch-spo2-current",
                domain="spo2",
                value=self.watch_spo2_display,
            ),
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id="watch-steps-current",
                domain="steps",
                value=self.steps_today(timezone_name, now),
            ),
            self._bp_packet(),
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id="context-posture-current",
                domain="context",
                value=self.posture_display,
            ),
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id="scale-weight-current",
                domain="scale",
                value=(
                    round(self.scale_weight_kg * 2.20462, 1)
                    if self.scale_weight_kg > 0
                    else self.scale_weight_display
                ),
                unit="lbs" if self.scale_weight_kg > 0 else None,
                extra=scale_extra,
            ),
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id="scale-bf-current",
                domain="scale_bf",
                value=self.scale_bf_display,
                extra=scale_extra,
            ),
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id="scale-bmr-current",
                domain="scale_bmr",
                value=self.scale_bmr_display.removesuffix(" kcal"),
                unit="kcal",
                extra=scale_extra,
            ),
            self.height_packet(),
            self.bmi_packet(),
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id="profile-biometrics",
                domain="profile",
                value=self.biological_sex,
                extra={
                    "biological_sex": self.biological_sex,
                    "height_cm": self.height_cm,
                    "birth_date": self.birth_date.isoformat(),
                    "glycemic_status": self.glycemic_status,
                },
            ),
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id="snapshot-sync",
                value="ready",
            ),
        ]


class TelemetryRepository:
    """Handles async persistence to PostgreSQL/TimescaleDB and maintains a hot HUD state snapshot."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession] | None = None) -> None:
        self._session_factory = session_factory
        self.db_available: bool = False
        self.snapshot = DashboardSnapshot()
        self._memory_users: dict[UUID, AuthenticatedUser] = {
            DEFAULT_PROFILE_ID: AuthenticatedUser(
                id=DEFAULT_PROFILE_ID,
                email=DEFAULT_OWNER_EMAIL,
                display_name="David",
                is_app_owner=True,
            )
        }
        self._memory_pats: dict[UUID, PersonalAccessTokenRecord] = {}
        self._memory_shares: dict[UUID, ProfileShareRecord] = {}
        self._memory_device_settings: dict[UUID, ProfileDeviceSettings] = {}
        self._memory_scale: dict[UUID, dict[str, Any]] = {}
        self._memory_biometrics: dict[UUID, dict[str, Any]] = {}
        self._glucose_points: dict[datetime, int] = {}
        self._meal_ratios: dict[tuple[UUID, datetime], float] = {}
        self._memory_meals: dict[UUID, StoredMeal] = {}
        self._memory_meal_images: dict[UUID, tuple[bytes, str]] = {}
        self._vital_points: dict[tuple[UUID, str, datetime], tuple[float, str, OxygenInterval | None]] = {}
        self._body_fat_points: dict[datetime, float] = {}
        self._context_points: dict[datetime, str] = {}
        self._projected_at: dict[str, datetime] = {}
        self._memory_profile_glucose: dict[UUID, tuple[datetime, int, str, float]] = {}
        self._memory_profile_vitals: dict[tuple[UUID, str], tuple[datetime, float, str]] = {}
        self._memory_samsung_oxygen: dict[tuple[UUID, str], SamsungOxygenRecord] = {}

    def _remember_glucose(self, recorded_at: datetime, value_mg_dl: int) -> None:
        self._glucose_points[recorded_at] = int(value_mg_dl)
        cutoff = max(self._glucose_points) - _GLUCOSE_MEMORY_RETENTION
        for moment in [item for item in self._glucose_points if item < cutoff]:
            del self._glucose_points[moment]

    def _remember_vital(
        self,
        metric_type: str,
        recorded_at: datetime,
        value: float,
        *,
        source: str = "",
        user_id: UUID = DEFAULT_PROFILE_ID,
        oxygen_interval: OxygenInterval | None = None,
    ) -> None:
        key = (user_id, metric_type, recorded_at)
        current = self._vital_points.get(key)
        if metric_type == "steps" and current is not None and (
            STEP_SOURCE_PRIORITY.get(source, 0) < STEP_SOURCE_PRIORITY.get(current[1], 0)
        ):
            return
        if metric_type == "spo2" and oxygen_interval is None:
            if current is not None and current[2] is not None:
                return
            samsung = self._memory_samsung_points(user_id, recorded_at - timedelta(days=1))
            existing_samsung = samsung.get(recorded_at)
            if existing_samsung is not None and existing_samsung[2] is not None:
                return
        self._vital_points[key] = (float(value), source, oxygen_interval)
        newest = max(key[2] for key in self._vital_points)
        cutoff = newest - _VITAL_MEMORY_RETENTION
        stale = [key for key in self._vital_points if key[2] < cutoff]
        for key in stale:
            del self._vital_points[key]

    def _remember_context(self, recorded_at: datetime, posture: str) -> None:
        self._context_points[recorded_at] = posture
        cutoff = max(self._context_points) - _VITAL_MEMORY_RETENTION
        for moment in [item for item in self._context_points if item < cutoff]:
            del self._context_points[moment]

    def _remember_body_fat(self, recorded_at: datetime, body_fat_pct: float) -> None:
        self._body_fat_points[recorded_at] = float(body_fat_pct)
        cutoff = max(self._body_fat_points) - _BODY_FAT_MEMORY_RETENTION
        for moment in [item for item in self._body_fat_points if item < cutoff]:
            del self._body_fat_points[moment]

    def _remember_meal(
        self, user_id: UUID, recorded_at: datetime, consumed_ratio: float
    ) -> None:
        self._meal_ratios[(user_id, recorded_at)] = float(consumed_ratio)
        latest = max(moment for _owner, moment in self._meal_ratios)
        cutoff = latest - _GLUCOSE_MEMORY_RETENTION
        for key in [item for item in self._meal_ratios if item[1] < cutoff]:
            del self._meal_ratios[key]

    async def verify_and_seed_default_user(
        self,
        tunables: TunablesRegistry | None = None,
        app_version: str = "0.5.0",
    ) -> bool:
        """Checks PostgreSQL connectivity, seeds the default operator (`David`), and syncs `tunables`."""
        if self._session_factory is None:
            self.db_available = False
            return False
        try:
            async with self._session_factory() as session:
                await session.execute(text("SELECT 1"))
                stmt = (
                    pg_insert(UserModel)
                    .values(
                        id=DEFAULT_PROFILE_ID,
                        email="david.ford@blue-labs.org",
                        display_name="David",
                        is_app_owner=True,
                        height_cm=180.0,
                        birth_date=date(1980, 1, 1),
                        biological_sex="male",
                        theme_name="future-medicine",
                        color_scheme_mode="device",
                        created_at=datetime.now(UTC),
                    )
                    .on_conflict_do_nothing(index_elements=["id"])
                )
                await session.execute(stmt)
                await session.commit()
            self.db_available = True
            if tunables is not None:
                await self.sync_tunables_with_db(tunables=tunables, app_version=app_version)
            await self.refresh_snapshot_from_db()
            return True
        except Exception:
            self.db_available = False
            return False

    async def sync_tunables_with_db(
        self, tunables: TunablesRegistry, app_version: str = "0.5.0"
    ) -> None:
        """Seeds missing tunables into PostgreSQL, updates `app.version`, and loads all DB tunables."""
        if not self.db_available or self._session_factory is None:
            return
        try:
            now_utc = datetime.now(UTC)
            async with self._session_factory() as session:
                for entry in tunables.all_entries():
                    coerced = entry.coerced_value()
                    if entry.key == "app.version":
                        stmt = (
                            pg_insert(TunableModel)
                            .values(
                                key="app.version",
                                category="system",
                                value=app_version,
                                value_type="string",
                                description=entry.description
                                or "Running Body Language application version",
                                updated_at=now_utc,
                            )
                            .on_conflict_do_update(
                                index_elements=["key"],
                                set_={"value": app_version, "updated_at": now_utc},
                            )
                        )
                    else:
                        stmt = (
                            pg_insert(TunableModel)
                            .values(
                                key=entry.key,
                                category=entry.category,
                                value=coerced,
                                value_type=entry.value_type,
                                description=entry.description,
                                updated_at=entry.updated_at,
                            )
                            .on_conflict_do_nothing(index_elements=["key"])
                        )
                    await session.execute(stmt)
                await session.commit()

                rows = (await session.execute(select(TunableModel))).scalars().all()
                for row in rows:
                    vtype = row.value_type if row.value_type != "str" else "string"
                    db_entry = TunableEntry(
                        key=row.key,
                        category=row.category,
                        value=row.value,
                        value_type=vtype,  # type: ignore[arg-type]
                        description=row.description or "",
                        updated_at=row.updated_at,
                    )
                    await tunables.apply_entry(db_entry, trigger_callbacks=False)
        except Exception:
            pass

    async def refresh_snapshot_from_db(self) -> DashboardSnapshot:
        """Loads the most recent telemetry rows from PostgreSQL to hydrate the HUD snapshot."""
        if not self.db_available or self._session_factory is None:
            return self.snapshot
        await self.load_device_settings(DEFAULT_PROFILE_ID)
        try:
            async with self._session_factory() as session:
                # 0. User Biometric Profile Constants
                u_row = (
                    await session.execute(
                        select(UserModel).where(UserModel.id == DEFAULT_PROFILE_ID).limit(1)
                    )
                ).scalar_one_or_none()
                if u_row:
                    if u_row.biological_sex in {"male", "female"}:
                        self.snapshot.biological_sex = u_row.biological_sex
                    if u_row.height_cm is not None:
                        self.snapshot.height_cm = float(u_row.height_cm)
                    if u_row.birth_date is not None:
                        self.snapshot.birth_date = u_row.birth_date
                    if u_row.glycemic_status in _GLYCEMIC_STATUSES:
                        self.snapshot.glycemic_status = u_row.glycemic_status
                    if u_row.meal_memory_days is not None:
                        self.snapshot.meal_memory_days = max(0, min(90, int(u_row.meal_memory_days)))
                    if u_row.nutrition_standard in _NUTRITION_STANDARDS:
                        self.snapshot.nutrition_standard = u_row.nutrition_standard

                # 1. Latest Glucose
                g_row = (
                    await session.execute(
                        select(TelemetryGlucoseModel)
                        .where(TelemetryGlucoseModel.user_id == DEFAULT_PROFILE_ID)
                        .order_by(TelemetryGlucoseModel.time.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if g_row:
                    self.snapshot.glucose_display = f"{g_row.value_mg_dl} mg/dL {g_row.trend_arrow}"
                    self.snapshot.glucose_recorded_at = g_row.time
                    self.snapshot.glucose_mg_dl = int(g_row.value_mg_dl)
                    if g_row.rate_of_change is not None:
                        self.snapshot.glucose_rate_of_change = float(g_row.rate_of_change)

                # 2. Latest Watch Vitals (HR, SpO2, Steps)
                for metric in ("heart_rate", "spo2"):
                    v_row = (
                        await session.execute(
                            select(TelemetryVitalModel)
                            .where(
                                TelemetryVitalModel.user_id == DEFAULT_PROFILE_ID,
                                TelemetryVitalModel.metric_type == metric,
                            )
                            .order_by(TelemetryVitalModel.time.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if v_row:
                        if metric == "heart_rate":
                            self.snapshot.watch_hr_display = f"{round(v_row.value)} bpm"
                            self.snapshot.watch_hr_bpm = round(float(v_row.value), 1)
                        elif metric == "spo2":
                            self.snapshot.watch_spo2_display = f"{round(v_row.value)}%"
                settings = self._memory_device_settings.get(DEFAULT_PROFILE_ID)
                await self._load_hud_steps(
                    session, self.snapshot, DEFAULT_PROFILE_ID,
                    settings.timezone if settings and settings.timezone else "America/New_York",
                )

                bp_rows: dict[str, TelemetryVitalModel] = {}
                for metric in ("blood_pressure_systolic", "blood_pressure_diastolic"):
                    bp_row = (
                        await session.execute(
                            select(TelemetryVitalModel)
                            .where(
                                TelemetryVitalModel.user_id == DEFAULT_PROFILE_ID,
                                TelemetryVitalModel.metric_type == metric,
                            )
                            .order_by(TelemetryVitalModel.time.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if bp_row is not None:
                        bp_rows[metric] = bp_row
                systolic = bp_rows.get("blood_pressure_systolic")
                diastolic = bp_rows.get("blood_pressure_diastolic")
                if (
                    systolic is not None
                    and diastolic is not None
                    and systolic.time == diastolic.time
                ):
                    self.snapshot.bp_systolic = int(round(systolic.value))
                    self.snapshot.bp_diastolic = int(round(diastolic.value))
                    self.snapshot.bp_systolic_at = systolic.time
                    self.snapshot.bp_diastolic_at = diastolic.time
                    self.snapshot.watch_bp_display = (
                        f"{self.snapshot.bp_systolic}/{self.snapshot.bp_diastolic}"
                    )
                    self.snapshot.watch_bp_recorded_at = systolic.time

                # 3. Latest Scale Reading
                s_row = (
                    await session.execute(
                        select(TelemetryScaleModel)
                        .where(TelemetryScaleModel.user_id == DEFAULT_PROFILE_ID)
                        .order_by(TelemetryScaleModel.time.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if s_row:
                    self._apply_scale_row(self.snapshot, s_row)

                # 4. Latest Context/Posture
                c_row = (
                    await session.execute(
                        select(TelemetryContextModel)
                        .where(TelemetryContextModel.user_id == DEFAULT_PROFILE_ID)
                        .order_by(TelemetryContextModel.time.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if c_row:
                    self.snapshot.posture_display = c_row.posture_state
        except Exception:
            pass
        return self.snapshot

    async def update_user_biometrics(
        self,
        user_id: UUID,
        biological_sex: str | None = None,
        height_cm: float | None = None,
        birth_date: date | None = None,
        glycemic_status: str | None = None,
        meal_memory_days: int | None = None,
        nutrition_standard: str | None = None,
    ) -> None:
        remembered = self._memory_biometrics.setdefault(user_id, {})
        if biological_sex in {"male", "female"}:
            remembered["biological_sex"] = biological_sex
        if height_cm is not None:
            remembered["height_cm"] = round(float(height_cm), 2)
        if birth_date is not None:
            remembered["birth_date"] = birth_date
        if glycemic_status in _GLYCEMIC_STATUSES:
            remembered["glycemic_status"] = glycemic_status
        if meal_memory_days is not None:
            remembered["meal_memory_days"] = max(0, min(90, int(meal_memory_days)))
        if nutrition_standard in _NUTRITION_STANDARDS:
            remembered["nutrition_standard"] = nutrition_standard

        if user_id == DEFAULT_PROFILE_ID:
            if biological_sex in {"male", "female"}:
                self.snapshot.biological_sex = biological_sex
            if height_cm is not None:
                self.snapshot.height_cm = round(float(height_cm), 2)
            if birth_date is not None:
                self.snapshot.birth_date = birth_date
            if glycemic_status in _GLYCEMIC_STATUSES:
                self.snapshot.glycemic_status = glycemic_status
            if meal_memory_days is not None:
                self.snapshot.meal_memory_days = max(0, min(90, int(meal_memory_days)))
            if nutrition_standard in _NUTRITION_STANDARDS:
                self.snapshot.nutrition_standard = nutrition_standard

        if not self.db_available or self._session_factory is None:
            return
        values: dict[str, Any] = {}
        if biological_sex in {"male", "female"}:
            values["biological_sex"] = biological_sex
        if height_cm is not None:
            values["height_cm"] = float(height_cm)
        if birth_date is not None:
            values["birth_date"] = birth_date
        if glycemic_status in _GLYCEMIC_STATUSES:
            values["glycemic_status"] = glycemic_status
        if meal_memory_days is not None:
            values["meal_memory_days"] = max(0, min(90, int(meal_memory_days)))
        if nutrition_standard in _NUTRITION_STANDARDS:
            values["nutrition_standard"] = nutrition_standard
        if not values:
            return
        try:
            async with self._session_factory() as session:
                stmt = update(UserModel).where(UserModel.id == user_id).values(**values)
                await session.execute(stmt)
                await session.commit()
        except Exception:
            pass

    def _memory_user_by_email(self, email: str) -> AuthenticatedUser | None:
        needle = email.strip().lower()
        for user in self._memory_users.values():
            if user.email.lower() == needle:
                return user
        return None

    def _memory_user_by_sub(self, google_sub: str) -> AuthenticatedUser | None:
        for user in self._memory_users.values():
            if user.google_sub == google_sub:
                return user
        return None

    def _user_from_row(self, row: UserModel) -> AuthenticatedUser:
        return AuthenticatedUser(
            id=row.id,
            email=row.email,
            display_name=row.display_name,
            is_app_owner=bool(row.is_app_owner),
            google_sub=row.google_sub,
            avatar_url=row.avatar_url,
        )

    async def load_totp_secret_encrypted(self, user_id: UUID) -> bytes | None:
        """Returns the stored TOTP secret ciphertext for a user, if enrolled."""
        if not self.db_available or self._session_factory is None:
            return None
        try:
            async with self._session_factory() as session:
                row = (
                    await session.execute(
                        select(UserModel.totp_secret_encrypted)
                        .where(UserModel.id == user_id)
                        .limit(1)
                    )
                ).scalar_one_or_none()
                return bytes(row) if row else None
        except Exception:
            return None

    async def find_user_by_id(self, user_id: UUID) -> AuthenticatedUser | None:
        """Looks up a signed-in user by profile UUID."""
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    row = (
                        await session.execute(
                            select(UserModel).where(UserModel.id == user_id).limit(1)
                        )
                    ).scalar_one_or_none()
                    if row is not None:
                        found = self._user_from_row(row)
                        self._memory_users[found.id] = found
                        return found
            except Exception:
                pass
        return self._memory_users.get(user_id)

    async def find_user_by_google_sub(self, google_sub: str) -> AuthenticatedUser | None:
        """Looks up a user previously bound to a Google subject identifier."""
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    row = (
                        await session.execute(
                            select(UserModel).where(UserModel.google_sub == google_sub).limit(1)
                        )
                    ).scalar_one_or_none()
                    if row is not None:
                        return self._user_from_row(row)
            except Exception:
                pass
        return self._memory_user_by_sub(google_sub)

    async def find_user_by_email(self, email: str) -> AuthenticatedUser | None:
        """Looks up a user by lowercase email address."""
        needle = email.strip().lower()
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    row = (
                        await session.execute(
                            select(UserModel).where(UserModel.email == needle).limit(1)
                        )
                    ).scalar_one_or_none()
                    if row is None:
                        rows = (await session.execute(select(UserModel))).scalars().all()
                        row = next((item for item in rows if item.email.lower() == needle), None)
                    if row is not None:
                        return self._user_from_row(row)
            except Exception:
                pass
        return self._memory_user_by_email(needle)

    async def ensure_user_by_email(
        self, email: str, display_name: str | None = None
    ) -> AuthenticatedUser:
        """Finds or creates a user row so a share can be granted before first Google sign-in."""
        needle = email.strip().lower()
        existing = await self.find_user_by_email(needle)
        if existing is not None:
            return existing
        created = AuthenticatedUser(
            id=uuid4(),
            email=needle,
            display_name=(display_name or needle.split("@", 1)[0]).strip() or needle,
        )
        self._memory_users[created.id] = created
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    session.add(
                        UserModel(
                            id=created.id,
                            email=created.email,
                            display_name=created.display_name,
                            is_app_owner=False,
                            created_at=datetime.now(UTC),
                        )
                    )
                    await session.commit()
            except Exception:
                pass
        return created

    def _share_from_row(
        self,
        row: ProfileShareModel,
        owner: UserModel | AuthenticatedUser | None = None,
        viewer: UserModel | AuthenticatedUser | None = None,
    ) -> ProfileShareRecord:
        return ProfileShareRecord(
            id=row.id,
            owner_user_id=row.owner_user_id,
            viewer_user_id=row.viewer_user_id,
            scopes=list(row.scopes or DEFAULT_SHARE_SCOPES),
            created_at=row.created_at,
            owner_email=getattr(owner, "email", "") or "",
            owner_display_name=getattr(owner, "display_name", "") or "",
            viewer_email=getattr(viewer, "email", "") or "",
            viewer_display_name=getattr(viewer, "display_name", "") or "",
            viewer_signed_in=bool(getattr(viewer, "google_sub", None)),
        )

    async def create_profile_share(
        self,
        owner_user_id: UUID,
        viewer_email: str,
        display_name: str | None = None,
    ) -> ProfileShareRecord:
        """Shares the owner's profile with a person identified by email."""
        viewer = await self.ensure_user_by_email(viewer_email, display_name)
        if viewer.id == owner_user_id:
            raise ValueError("Cannot share a profile with yourself")
        owner = await self.find_user_by_id(owner_user_id)
        for existing in await self.list_outgoing_shares(owner_user_id):
            if existing.viewer_user_id == viewer.id:
                return existing
        record = ProfileShareRecord(
            id=uuid4(),
            owner_user_id=owner_user_id,
            viewer_user_id=viewer.id,
            scopes=list(DEFAULT_SHARE_SCOPES),
            created_at=datetime.now(UTC),
            owner_email=owner.email if owner is not None else "",
            owner_display_name=owner.display_name if owner is not None else "",
            viewer_email=viewer.email,
            viewer_display_name=viewer.display_name,
            viewer_signed_in=bool(viewer.google_sub),
        )
        self._memory_shares[record.id] = record
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    session.add(
                        ProfileShareModel(
                            id=record.id,
                            owner_user_id=record.owner_user_id,
                            viewer_user_id=record.viewer_user_id,
                            scopes=record.scopes,
                            created_at=record.created_at,
                        )
                    )
                    await session.commit()
            except Exception:
                pass
        return record

    async def list_outgoing_shares(self, owner_user_id: UUID) -> list[ProfileShareRecord]:
        """Lists people the owner currently shares with."""
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    rows = (
                        (
                            await session.execute(
                                select(ProfileShareModel).where(
                                    ProfileShareModel.owner_user_id == owner_user_id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    records: list[ProfileShareRecord] = []
                    for row in rows:
                        owner = (
                            await session.execute(
                                select(UserModel).where(UserModel.id == row.owner_user_id).limit(1)
                            )
                        ).scalar_one_or_none()
                        viewer = (
                            await session.execute(
                                select(UserModel).where(UserModel.id == row.viewer_user_id).limit(1)
                            )
                        ).scalar_one_or_none()
                        record = self._share_from_row(row, owner, viewer)
                        self._memory_shares[record.id] = record
                        records.append(record)
                    records.sort(key=lambda item: item.viewer_display_name.lower())
                    return records
            except Exception:
                pass
        records = [
            record
            for record in self._memory_shares.values()
            if record.owner_user_id == owner_user_id
        ]
        records.sort(key=lambda item: item.viewer_display_name.lower())
        return records

    async def list_incoming_shares(self, viewer_user_id: UUID) -> list[ProfileShareRecord]:
        """Lists profiles other people have shared with this viewer."""
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    rows = (
                        (
                            await session.execute(
                                select(ProfileShareModel).where(
                                    ProfileShareModel.viewer_user_id == viewer_user_id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    records: list[ProfileShareRecord] = []
                    for row in rows:
                        owner = (
                            await session.execute(
                                select(UserModel).where(UserModel.id == row.owner_user_id).limit(1)
                            )
                        ).scalar_one_or_none()
                        viewer = (
                            await session.execute(
                                select(UserModel).where(UserModel.id == row.viewer_user_id).limit(1)
                            )
                        ).scalar_one_or_none()
                        record = self._share_from_row(row, owner, viewer)
                        self._memory_shares[record.id] = record
                        records.append(record)
                    records.sort(key=lambda item: item.owner_display_name.lower())
                    return records
            except Exception:
                pass
        records = [
            record
            for record in self._memory_shares.values()
            if record.viewer_user_id == viewer_user_id
        ]
        records.sort(key=lambda item: item.owner_display_name.lower())
        return records

    async def revoke_profile_share(self, owner_user_id: UUID, share_id: UUID) -> bool:
        """Removes a share owned by the given user."""
        memory = self._memory_shares.get(share_id)
        revoked = False
        if memory is not None and memory.owner_user_id == owner_user_id:
            del self._memory_shares[share_id]
            revoked = True
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    result = await session.execute(
                        delete(ProfileShareModel).where(
                            ProfileShareModel.id == share_id,
                            ProfileShareModel.owner_user_id == owner_user_id,
                        )
                    )
                    await session.commit()
                    if result.rowcount:
                        revoked = True
            except Exception:
                pass
        return revoked

    async def can_view_profile(self, actor_user_id: UUID, profile_id: UUID) -> bool:
        """Returns True when the actor owns the profile or has an incoming share."""
        if actor_user_id == profile_id:
            return True
        for record in await self.list_incoming_shares(actor_user_id):
            if record.owner_user_id == profile_id:
                return True
        return False

    async def list_viewable_profiles(self, actor_user_id: UUID) -> list[ViewableProfile]:
        """Returns Mine plus every profile shared with the actor."""
        actor = await self.find_user_by_id(actor_user_id)
        own_name = actor.display_name if actor is not None else "Mine"
        profiles = [
            ViewableProfile(
                id=actor_user_id,
                label="Mine",
                slug=subject_slug(own_name),
                is_self=True,
            )
        ]
        for record in await self.list_incoming_shares(actor_user_id):
            profiles.append(
                ViewableProfile(
                    id=record.owner_user_id,
                    label=record.owner_display_name or record.owner_email or "Shared profile",
                    slug=subject_slug(record.owner_display_name or "shared"),
                    is_self=False,
                )
            )
        return profiles

    def _blank_snapshot(self, user: AuthenticatedUser | None = None) -> DashboardSnapshot:
        snap = DashboardSnapshot(
            glucose_display="—",
            watch_hr_display="—",
            watch_spo2_display="—",
            watch_steps_display="0",
            watch_bp_display="—",
            scale_weight_display="—",
            scale_bf_display="—",
            scale_bmr_display="—",
            posture_display="—",
            glucose_mg_dl=0,
            glucose_rate_of_change=0.0,
            watch_hr_bpm=0.0,
            scale_weight_kg=0.0,
            scale_bf_pct=0.0,
            scale_visceral_fat=0.0,
            scale_muscle_mass_kg=0.0,
        )
        if user is not None:
            snap.biological_sex = "male"
            self._apply_memory_biometrics(snap, user.id)
        self._apply_memory_scale(snap, user.id if user is not None else DEFAULT_PROFILE_ID)
        return snap

    async def load_hud_snapshot(self, profile_id: UUID) -> DashboardSnapshot:
        """Returns the live owner snapshot, or the latest stored readout for another profile."""
        if profile_id == DEFAULT_PROFILE_ID:
            return self.snapshot
        user = await self.find_user_by_id(profile_id)
        snap = self._blank_snapshot(user)
        if not self.db_available or self._session_factory is None:
            await self._apply_memory_telemetry(snap, profile_id)
            return snap
        try:
            async with self._session_factory() as session:
                u_row = (
                    await session.execute(
                        select(UserModel).where(UserModel.id == profile_id).limit(1)
                    )
                ).scalar_one_or_none()
                if u_row:
                    if u_row.biological_sex in {"male", "female"}:
                        snap.biological_sex = u_row.biological_sex
                    if u_row.height_cm is not None:
                        snap.height_cm = float(u_row.height_cm)
                    if u_row.birth_date is not None:
                        snap.birth_date = u_row.birth_date
                    if u_row.glycemic_status in _GLYCEMIC_STATUSES:
                        snap.glycemic_status = u_row.glycemic_status
                    if u_row.meal_memory_days is not None:
                        snap.meal_memory_days = max(0, min(90, int(u_row.meal_memory_days)))
                    if u_row.nutrition_standard in _NUTRITION_STANDARDS:
                        snap.nutrition_standard = u_row.nutrition_standard
                self._apply_memory_biometrics(snap, profile_id)
                g_row = (
                    await session.execute(
                        select(TelemetryGlucoseModel)
                        .where(TelemetryGlucoseModel.user_id == profile_id)
                        .order_by(TelemetryGlucoseModel.time.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if g_row:
                    snap.glucose_display = f"{g_row.value_mg_dl} mg/dL {g_row.trend_arrow}"
                    snap.glucose_recorded_at = g_row.time
                    snap.glucose_mg_dl = int(g_row.value_mg_dl)
                    if g_row.rate_of_change is not None:
                        snap.glucose_rate_of_change = float(g_row.rate_of_change)
                s_row = (
                    await session.execute(
                        select(TelemetryScaleModel)
                        .where(TelemetryScaleModel.user_id == profile_id)
                        .order_by(TelemetryScaleModel.time.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if s_row:
                    self._apply_scale_row(snap, s_row)
                settings = await self.load_device_settings(profile_id)
                timezone_name = settings.timezone or "America/New_York"
                await self._load_hud_steps(session, snap, profile_id, timezone_name)
                for metric, attr in [
                    ("heart_rate", "watch_hr_display"),
                    ("spo2", "watch_spo2_display"),
                ]:
                    v_row = (
                        await session.execute(
                            select(TelemetryVitalModel)
                            .where(
                                TelemetryVitalModel.user_id == profile_id,
                                TelemetryVitalModel.metric_type == metric,
                            )
                            .order_by(TelemetryVitalModel.time.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if v_row:
                        if metric == "heart_rate":
                            snap.watch_hr_display = f"{round(v_row.value)} bpm"
                            snap.watch_hr_bpm = round(float(v_row.value), 1)
                            snap.watch_hr_recorded_at = v_row.time
                        elif metric == "spo2":
                            snap.watch_spo2_display = f"{round(v_row.value)}%"
                            snap.watch_spo2_recorded_at = v_row.time
                bp_rows: dict[str, TelemetryVitalModel] = {}
                for metric in ("blood_pressure_systolic", "blood_pressure_diastolic"):
                    bp_row = (
                        await session.execute(
                            select(TelemetryVitalModel)
                            .where(
                                TelemetryVitalModel.user_id == profile_id,
                                TelemetryVitalModel.metric_type == metric,
                            )
                            .order_by(TelemetryVitalModel.time.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if bp_row is not None:
                        bp_rows[metric] = bp_row
                systolic = bp_rows.get("blood_pressure_systolic")
                diastolic = bp_rows.get("blood_pressure_diastolic")
                if (
                    systolic is not None
                    and diastolic is not None
                    and systolic.time == diastolic.time
                ):
                    snap.bp_systolic = int(round(systolic.value))
                    snap.bp_diastolic = int(round(diastolic.value))
                    snap.bp_systolic_at = systolic.time
                    snap.bp_diastolic_at = diastolic.time
                    snap.watch_bp_display = f"{snap.bp_systolic}/{snap.bp_diastolic}"
                    snap.watch_bp_recorded_at = systolic.time
                c_row = (
                    await session.execute(
                        select(TelemetryContextModel)
                        .where(TelemetryContextModel.user_id == profile_id)
                        .order_by(TelemetryContextModel.time.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if c_row:
                    snap.posture_display = c_row.posture_state
        except Exception:
            self._apply_memory_scale(snap, profile_id)
        if snap.scale_weight_kg <= 0:
            self._apply_memory_scale(snap, profile_id)
        await self._apply_memory_telemetry(snap, profile_id)
        return snap

    async def _load_hud_steps(
        self, session: AsyncSession, snap: DashboardSnapshot, profile_id: UUID, timezone_name: str
    ) -> None:
        try:
            zone = ZoneInfo(timezone_name)
        except Exception:
            zone = ZoneInfo("America/New_York")
        now = datetime.now(UTC)
        start = now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
        priority = _step_source_priority(TelemetryVitalModel.source)
        rows = (
            await session.execute(
                select(TelemetryVitalModel)
                .where(
                    TelemetryVitalModel.user_id == profile_id,
                    TelemetryVitalModel.metric_type == "steps",
                    TelemetryVitalModel.time >= start.astimezone(UTC),
                    TelemetryVitalModel.time < (start + timedelta(days=1)).astimezone(UTC),
                )
                .distinct(priority)
                .order_by(
                    priority,
                    case((priority == 0, TelemetryVitalModel.value), else_=0).desc(),
                    TelemetryVitalModel.time.desc(),
                )
            )
        ).scalars()
        for row in rows:
            snap.note_daily_steps(row.value, row.time, timezone_name, now, source=row.source)

    async def _apply_memory_telemetry(self, snap: DashboardSnapshot, profile_id: UUID) -> None:
        """Fills a non-owner snapshot from this process's latest in-memory readings."""
        glucose = self._memory_profile_glucose.get(profile_id)
        if glucose is not None and (
            snap.glucose_recorded_at is None or glucose[0] >= snap.glucose_recorded_at
        ):
            recorded, value_mg_dl, trend_arrow, rate_of_change = glucose
            snap.glucose_display = f"{value_mg_dl} mg/dL {trend_arrow}"
            snap.glucose_recorded_at = recorded
            snap.glucose_mg_dl = int(value_mg_dl)
            snap.glucose_rate_of_change = float(rate_of_change)
        heart = self._memory_profile_vitals.get((profile_id, "heart_rate"))
        if heart is not None and (
            snap.watch_hr_recorded_at is None or heart[0] >= snap.watch_hr_recorded_at
        ):
            snap.watch_hr_display = f"{round(heart[1])} bpm"
            snap.watch_hr_bpm = round(float(heart[1]), 1)
            snap.watch_hr_recorded_at = heart[0]
        spo2 = self._memory_profile_vitals.get((profile_id, "spo2"))
        if spo2 is not None and (
            snap.watch_spo2_recorded_at is None or spo2[0] >= snap.watch_spo2_recorded_at
        ):
            snap.watch_spo2_display = f"{round(spo2[1])}%"
            snap.watch_spo2_recorded_at = spo2[0]
        settings = await self.load_device_settings(profile_id)
        timezone_name = settings.timezone or "America/New_York"
        for channel in ("steps", *STEP_SOURCE_PRIORITY):
            steps = self._memory_profile_vitals.get((profile_id, channel))
            if steps is not None:
                snap.note_daily_steps(steps[1], steps[0], timezone_name, source=steps[2])
        systolic = self._memory_profile_vitals.get((profile_id, "blood_pressure_systolic"))
        diastolic = self._memory_profile_vitals.get((profile_id, "blood_pressure_diastolic"))
        if (
            systolic is not None
            and diastolic is not None
            and systolic[0] == diastolic[0]
            and (snap.watch_bp_recorded_at is None or systolic[0] >= snap.watch_bp_recorded_at)
        ):
            snap.bp_systolic = int(round(systolic[1]))
            snap.bp_diastolic = int(round(diastolic[1]))
            snap.bp_systolic_at = systolic[0]
            snap.bp_diastolic_at = diastolic[0]
            snap.watch_bp_display = f"{snap.bp_systolic}/{snap.bp_diastolic}"
            snap.watch_bp_recorded_at = systolic[0]

    def _remember_profile_glucose(
        self,
        user_id: UUID,
        recorded_at: datetime,
        value_mg_dl: int,
        trend_arrow: str,
        rate_of_change: float,
    ) -> None:
        current = self._memory_profile_glucose.get(user_id)
        if current is not None and recorded_at < current[0]:
            return
        self._memory_profile_glucose[user_id] = (
            recorded_at,
            int(value_mg_dl),
            trend_arrow,
            float(rate_of_change),
        )

    def _remember_profile_vital(
        self,
        user_id: UUID,
        metric_type: str,
        recorded_at: datetime,
        value: float,
        timezone_name: str = "America/New_York",
        source: str = "",
    ) -> None:
        incoming = StepReading(recorded_at, value, source)
        key = (user_id, (incoming.channel or metric_type) if metric_type == "steps" else metric_type)
        current = self._memory_profile_vitals.get(key)
        if metric_type == "steps" and current is not None:
            try:
                zone = ZoneInfo(timezone_name)
            except Exception:
                zone = ZoneInfo("America/New_York")
            current_day = current[0].astimezone(zone).date()
            new_day = recorded_at.astimezone(zone).date()
            if new_day < current_day:
                return
            if new_day == current_day and incoming.channel_order < StepReading(*current).channel_order:
                return
        elif current is not None and recorded_at < current[0]:
            return
        self._memory_profile_vitals[key] = (recorded_at, float(value), source)

    def _pat_from_row(self, row: PersonalAccessTokenModel) -> PersonalAccessTokenRecord:
        return PersonalAccessTokenRecord(
            id=row.id,
            user_id=row.user_id,
            label=row.label,
            token_prefix=row.token_prefix,
            token_hash=row.token_hash,
            scopes=list(row.scopes or []),
            created_at=row.created_at,
            last_used_at=row.last_used_at,
            revoked_at=row.revoked_at,
        )

    async def create_personal_access_token(
        self,
        user_id: UUID,
        label: str,
        scopes: list[str] | None = None,
    ) -> IssuedPersonalAccessToken:
        """Creates a hashed PAT and returns the plaintext secret once."""
        token = generate_personal_access_token()
        record = PersonalAccessTokenRecord(
            id=uuid4(),
            user_id=user_id,
            label=label.strip() or "Personal access token",
            token_prefix=personal_access_token_prefix(token),
            token_hash=hash_personal_access_token(token),
            scopes=normalize_pat_scopes(scopes),
            created_at=datetime.now(UTC),
        )
        self._memory_pats[record.id] = record
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    session.add(
                        PersonalAccessTokenModel(
                            id=record.id,
                            user_id=record.user_id,
                            label=record.label,
                            token_prefix=record.token_prefix,
                            token_hash=record.token_hash,
                            scopes=record.scopes,
                            created_at=record.created_at,
                        )
                    )
                    await session.commit()
            except Exception:
                pass
        return IssuedPersonalAccessToken(record=record, token=token)

    async def list_personal_access_tokens(self, user_id: UUID) -> list[PersonalAccessTokenRecord]:
        """Lists active personal access tokens for a user."""
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    rows = (
                        (
                            await session.execute(
                                select(PersonalAccessTokenModel)
                                .where(
                                    PersonalAccessTokenModel.user_id == user_id,
                                    PersonalAccessTokenModel.revoked_at.is_(None),
                                )
                                .order_by(PersonalAccessTokenModel.created_at.desc())
                            )
                        )
                        .scalars()
                        .all()
                    )
                    records = [self._pat_from_row(row) for row in rows]
                    for record in records:
                        self._memory_pats[record.id] = record
                    return records
            except Exception:
                pass
        records = [
            record
            for record in self._memory_pats.values()
            if record.user_id == user_id and record.revoked_at is None
        ]
        records.sort(key=lambda item: item.created_at, reverse=True)
        return records

    async def authenticate_personal_access_token(
        self, token: str
    ) -> PersonalAccessTokenRecord | None:
        """Resolves a presented PAT to an active stored record."""
        token_hash = hash_personal_access_token(token)
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    row = (
                        await session.execute(
                            select(PersonalAccessTokenModel)
                            .where(
                                PersonalAccessTokenModel.token_hash == token_hash,
                                PersonalAccessTokenModel.revoked_at.is_(None),
                            )
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if row is not None:
                        record = self._pat_from_row(row)
                        self._memory_pats[record.id] = record
                        return record
                    return None
            except Exception:
                pass
        for record in self._memory_pats.values():
            if record.token_hash == token_hash and record.revoked_at is None:
                return record
        return None

    async def touch_personal_access_token(self, token_id: UUID) -> None:
        """Records the last successful use of a personal access token."""
        used_at = datetime.now(UTC)
        memory = self._memory_pats.get(token_id)
        if memory is not None:
            memory.last_used_at = used_at
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    await session.execute(
                        update(PersonalAccessTokenModel)
                        .where(PersonalAccessTokenModel.id == token_id)
                        .values(last_used_at=used_at)
                    )
                    await session.commit()
            except Exception:
                pass

    async def revoke_personal_access_token(self, user_id: UUID, token_id: UUID) -> bool:
        """Revokes a PAT owned by the given user. Returns True when a token was revoked."""
        revoked_at = datetime.now(UTC)
        memory = self._memory_pats.get(token_id)
        revoked = False
        if memory is not None and memory.user_id == user_id and memory.revoked_at is None:
            memory.revoked_at = revoked_at
            revoked = True
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    result = await session.execute(
                        update(PersonalAccessTokenModel)
                        .where(
                            PersonalAccessTokenModel.id == token_id,
                            PersonalAccessTokenModel.user_id == user_id,
                            PersonalAccessTokenModel.revoked_at.is_(None),
                        )
                        .values(revoked_at=revoked_at)
                    )
                    await session.commit()
                    if result.rowcount:
                        revoked = True
            except Exception:
                pass
        return revoked

    async def bind_google_identity(
        self,
        user_id: UUID,
        google_sub: str,
        email: str,
        display_name: str,
        avatar_url: str | None,
    ) -> AuthenticatedUser | None:
        """Stores the Google subject, avatar, and display name on an existing user."""
        memory_user = self._memory_users.get(user_id)
        if memory_user is not None:
            memory_user.google_sub = google_sub
            memory_user.email = email
            memory_user.display_name = display_name or memory_user.display_name
            memory_user.avatar_url = avatar_url
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    stmt = (
                        update(UserModel)
                        .where(UserModel.id == user_id)
                        .values(
                            google_sub=google_sub,
                            avatar_url=avatar_url,
                            display_name=display_name,
                        )
                    )
                    await session.execute(stmt)
                    await session.commit()
                    row = (
                        await session.execute(
                            select(UserModel).where(UserModel.id == user_id).limit(1)
                        )
                    ).scalar_one_or_none()
                    if row is not None:
                        bound = self._user_from_row(row)
                        self._memory_users[bound.id] = bound
                        return bound
            except Exception:
                pass
        return self._memory_users.get(user_id)

    def _snapshot_subject(self) -> ChartSubject:
        return ChartSubject(
            id=DEFAULT_PROFILE_ID,
            slug="david",
            display_name="David",
            birth_date=self.snapshot.birth_date,
            biological_sex=self.snapshot.biological_sex,
            glycemic_status=self.snapshot.glycemic_status,
            height_cm=self.snapshot.height_cm,
        )

    def _subject_from_user(self, row: UserModel) -> ChartSubject:
        birth = row.birth_date or self.snapshot.birth_date
        sex = row.biological_sex if row.biological_sex in {"male", "female"} else "male"
        status = row.glycemic_status if row.glycemic_status in _GLYCEMIC_STATUSES else "normal"
        height = float(row.height_cm) if row.height_cm is not None else self.snapshot.height_cm
        if row.id == DEFAULT_PROFILE_ID:
            birth = self.snapshot.birth_date
            sex = self.snapshot.biological_sex
            status = self.snapshot.glycemic_status
            height = self.snapshot.height_cm
        return ChartSubject(
            id=row.id,
            slug=subject_slug(row.display_name),
            display_name=row.display_name,
            birth_date=birth,
            biological_sex=sex,
            glycemic_status=status,
            height_cm=height,
        )

    def _dedupe_subject_slugs(self, subjects: list[ChartSubject]) -> list[ChartSubject]:
        seen: dict[str, int] = {}
        unique: list[ChartSubject] = []
        for subject in subjects:
            count = seen.get(subject.slug, 0)
            seen[subject.slug] = count + 1
            if count == 0:
                unique.append(subject)
                continue
            unique.append(
                subject.model_copy(update={"slug": f"{subject.slug}-{str(subject.id)[:8]}"})
            )
        return unique

    async def list_chart_subjects(self, actor_id: UUID | None = None) -> list[ChartSubject]:
        fallback = [self._snapshot_subject()]
        if actor_id is not None:
            viewable_ids = {profile.id for profile in await self.list_viewable_profiles(actor_id)}
        else:
            viewable_ids = None
        if not self.db_available or self._session_factory is None:
            subjects = []
            memory_users = list(self._memory_users.values())
            for user in memory_users:
                if viewable_ids is not None and user.id not in viewable_ids:
                    continue
                subjects.append(
                    ChartSubject(
                        id=user.id,
                        slug=subject_slug(user.display_name),
                        display_name=user.display_name,
                        birth_date=self.snapshot.birth_date,
                        biological_sex=self.snapshot.biological_sex,
                        glycemic_status=self.snapshot.glycemic_status,
                        height_cm=self.snapshot.height_cm,
                    )
                )
            return self._dedupe_subject_slugs(subjects) or fallback
        try:
            async with self._session_factory() as session:
                rows = (
                    (
                        await session.execute(
                            select(UserModel).order_by(UserModel.display_name.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
        except Exception:
            return fallback
        if not rows:
            return fallback
        subjects = [
            self._subject_from_user(row)
            for row in rows
            if viewable_ids is None or row.id in viewable_ids
        ]
        return self._dedupe_subject_slugs(subjects) or fallback

    async def resolve_chart_subject(
        self, token: str | None, actor_id: UUID | None = None
    ) -> ChartSubject | None:
        subjects = await self.list_chart_subjects(actor_id)
        if not subjects:
            return None
        needle = (token or "").strip()
        if not needle:
            if actor_id is not None:
                for subject in subjects:
                    if subject.id == actor_id:
                        return subject
            for subject in subjects:
                if subject.id == DEFAULT_PROFILE_ID:
                    return subject
            return subjects[0]
        lowered = needle.lower()
        for subject in subjects:
            if lowered in {subject.slug, str(subject.id).lower(), subject.display_name.lower()}:
                return subject
        return None

    async def record_glucose(
        self,
        user_id: UUID,
        value_mg_dl: int,
        trend_arrow: str,
        rate_of_change: float,
        recorded_at: datetime,
        source: str = "dexcom_g7",
    ) -> None:
        recorded = ensure_utc(recorded_at)
        self._remember_profile_glucose(
            user_id, recorded, int(value_mg_dl), trend_arrow, float(rate_of_change)
        )
        if user_id == DEFAULT_PROFILE_ID:
            current = self.snapshot.glucose_recorded_at
            if current is None or recorded >= current:
                self.snapshot.glucose_display = f"{value_mg_dl} mg/dL {trend_arrow}"
                self.snapshot.glucose_recorded_at = recorded
                self.snapshot.glucose_mg_dl = int(value_mg_dl)
                self.snapshot.glucose_rate_of_change = float(rate_of_change)
            self._remember_glucose(recorded, int(value_mg_dl))
        if not self.db_available or self._session_factory is None:
            return
        try:
            async with self._session_factory() as session:
                stmt = (
                    pg_insert(TelemetryGlucoseModel)
                    .values(
                        time=recorded,
                        user_id=user_id,
                        value_mg_dl=value_mg_dl,
                        trend_arrow=trend_arrow,
                        rate_of_change=rate_of_change,
                        source=source,
                    )
                    .on_conflict_do_update(
                        index_elements=["time", "user_id"],
                        set_={
                            "value_mg_dl": value_mg_dl,
                            "trend_arrow": trend_arrow,
                            "rate_of_change": rate_of_change,
                            "source": source,
                        },
                    )
                )
                await session.execute(stmt)
                await session.commit()
        except Exception:
            pass

    async def record_vital(
        self,
        user_id: UUID,
        metric_type: str,
        value: float,
        unit: str,
        recorded_at: datetime,
        source: str = "galaxy_watch_9",
    ) -> None:
        recorded = ensure_utc(recorded_at)
        settings = await self.load_device_settings(user_id)
        timezone_name = settings.timezone or "America/New_York"
        wrote_db = False
        if (
            metric_type == "spo2"
            and self.db_available
            and self._session_factory is not None
        ):
            try:
                async with self._session_factory() as session:
                    stmt = (
                        pg_insert(TelemetryVitalModel)
                        .values(
                            time=recorded,
                            user_id=user_id,
                            metric_type=metric_type,
                            value=value,
                            unit=unit,
                            source=source,
                        )
                        .on_conflict_do_update(
                            index_elements=["time", "user_id", "metric_type"],
                            set_={
                                "value": value,
                                "unit": unit,
                                "source": source,
                                "oxygen_interval": None,
                                "samsung_oxygen_uid": None,
                            },
                            where=and_(
                                TelemetryVitalModel.samsung_oxygen_uid.is_(None),
                                TelemetryVitalModel.oxygen_interval.is_(None),
                            ),
                        )
                    )
                    await session.execute(stmt)
                    stored = (
                        await session.execute(
                            select(
                                TelemetryVitalModel.samsung_oxygen_uid,
                                TelemetryVitalModel.oxygen_interval,
                            ).where(
                                TelemetryVitalModel.user_id == user_id,
                                TelemetryVitalModel.metric_type == "spo2",
                                TelemetryVitalModel.time == recorded,
                            )
                        )
                    ).one_or_none()
                    await session.commit()
                    wrote_db = True
                    if stored is not None and (stored[0] is not None or stored[1] is not None):
                        return
            except Exception:
                wrote_db = False
        self._remember_profile_vital(user_id, metric_type, recorded, float(value), timezone_name, source)
        if metric_type in {"steps", "spo2"}:
            self._remember_vital(metric_type, recorded, value, source=source, user_id=user_id)
        if user_id == DEFAULT_PROFILE_ID:
            if metric_type == "heart_rate":
                self.snapshot.watch_hr_display = f"{round(value)} bpm"
                self.snapshot.watch_hr_bpm = round(float(value), 1)
                self._remember_vital("heart_rate", recorded, float(value))
            elif metric_type == "spo2":
                self.snapshot.watch_spo2_display = f"{round(value)}%"
            elif metric_type == "steps":
                self.snapshot.note_daily_steps(value, recorded, timezone_name, source=source)
            elif metric_type in {"blood_pressure_systolic", "blood_pressure_diastolic"}:
                self._note_blood_pressure(metric_type, value, recorded)
            self._projected_at[metric_type] = recorded

        if wrote_db or not self.db_available or self._session_factory is None:
            return
        try:
            async with self._session_factory() as session:
                stmt = (
                    pg_insert(TelemetryVitalModel)
                    .values(
                        time=recorded,
                        user_id=user_id,
                        metric_type=metric_type,
                        value=value,
                        unit=unit,
                        source=source,
                    )
                    .on_conflict_do_update(
                        index_elements=["time", "user_id", "metric_type"],
                        set_={
                            "value": value,
                            "unit": unit,
                            "source": source,
                            "oxygen_interval": None,
                            "samsung_oxygen_uid": None,
                        },
                        where=(
                            (
                                _step_source_priority(TelemetryVitalModel.source)
                                <= STEP_SOURCE_PRIORITY.get(source, 0)
                            )
                            if metric_type == "steps"
                            else and_(
                                TelemetryVitalModel.samsung_oxygen_uid.is_(None),
                                TelemetryVitalModel.oxygen_interval.is_(None),
                            )
                        ),
                    )
                )
                await session.execute(stmt)
                await session.commit()
        except Exception:
            pass

    async def record_history_batch(
        self,
        user_id: UUID,
        *,
        glucose: list[tuple[datetime, int, str, float, str]],
        vitals: list[tuple[datetime, str, float, str, str]],
        oxygen_intervals: dict[datetime, OxygenInterval] | None = None,
    ) -> int:
        """Stores an imported history batch. The live card keeps the newest reading it already has."""
        glucose_cutoff = datetime.now(UTC) - _GLUCOSE_MEMORY_RETENTION
        vital_cutoff = datetime.now(UTC) - _VITAL_MEMORY_RETENTION
        glucose_rows: dict[datetime, dict[str, Any]] = {}
        for recorded_at, value_mg_dl, trend_arrow, rate_of_change, source in glucose:
            recorded = ensure_utc(recorded_at)
            glucose_rows[recorded] = {
                "time": recorded,
                "user_id": user_id,
                "value_mg_dl": int(value_mg_dl),
                "trend_arrow": trend_arrow[:16],
                "rate_of_change": float(rate_of_change),
                "source": source[:32],
            }
        vital_rows: dict[tuple[datetime, str], dict[str, Any]] = {}
        for recorded_at, metric_type, value, unit, source in vitals:
            recorded = ensure_utc(recorded_at)
            interval = (oxygen_intervals or {}).get(recorded) if metric_type == "spo2" else None
            key = (recorded, metric_type)
            existing = vital_rows.get(key)
            if (
                existing is not None
                and metric_type == "steps"
                and STEP_SOURCE_PRIORITY.get(source, 0)
                < STEP_SOURCE_PRIORITY.get(str(existing["source"]), 0)
            ):
                continue
            vital_rows[key] = {
                "time": recorded,
                "user_id": user_id,
                "metric_type": metric_type,
                "value": float(value),
                "unit": unit[:16],
                "source": source[:32],
                "oxygen_interval": interval.model_dump(mode="json") if interval is not None else None,
            }
        for row in sorted(glucose_rows.values(), key=lambda item: item["time"]):
            self._remember_profile_glucose(
                user_id,
                row["time"],
                int(row["value_mg_dl"]),
                str(row["trend_arrow"]),
                float(row["rate_of_change"]),
            )
        settings = await self.load_device_settings(user_id)
        timezone_name = settings.timezone or "America/New_York"
        for row in sorted(vital_rows.values(), key=lambda item: item["time"]):
            metric_type = str(row["metric_type"])
            source = str(row["source"])
            self._remember_profile_vital(
                user_id,
                metric_type,
                row["time"],
                float(row["value"]),
                timezone_name,
                source,
            )
            if metric_type == "spo2" and row["time"] >= vital_cutoff:
                self._remember_vital(
                    metric_type, row["time"], row["value"], source=source, user_id=user_id,
                    oxygen_interval=(oxygen_intervals or {}).get(row["time"]),
                )
            if metric_type == "steps":
                if row["time"] >= vital_cutoff:
                    self._remember_vital(
                        metric_type, row["time"], row["value"], source=source, user_id=user_id
                    )
                if user_id == DEFAULT_PROFILE_ID and source in STEP_SOURCE_PRIORITY:
                    self.snapshot.note_daily_steps(
                        row["value"], row["time"], timezone_name, source=source
                    )
        if user_id == DEFAULT_PROFILE_ID:
            for row in sorted(glucose_rows.values(), key=lambda item: item["time"]):
                recorded = row["time"]
                if recorded >= glucose_cutoff:
                    self._remember_glucose(recorded, int(row["value_mg_dl"]))
                current = self.snapshot.glucose_recorded_at
                if current is not None and recorded < current:
                    continue
                self.snapshot.glucose_display = f"{row['value_mg_dl']} mg/dL {row['trend_arrow']}"
                self.snapshot.glucose_recorded_at = recorded
                self.snapshot.glucose_mg_dl = int(row["value_mg_dl"])
                self.snapshot.glucose_rate_of_change = float(row["rate_of_change"])
            for row in sorted(vital_rows.values(), key=lambda item: item["time"]):
                recorded = row["time"]
                metric_type = str(row["metric_type"])
                if recorded >= vital_cutoff and metric_type not in {"steps", "spo2"}:
                    self._remember_vital(metric_type, recorded, float(row["value"]))
                self._project_history_vital(metric_type, float(row["value"]), recorded)
        if self.db_available and self._session_factory is not None and (glucose_rows or vital_rows):
            try:
                async with self._session_factory() as session:
                    if glucose_rows:
                        glucose_stmt = pg_insert(TelemetryGlucoseModel).values(
                            list(glucose_rows.values())
                        )
                        glucose_stmt = glucose_stmt.on_conflict_do_update(
                            index_elements=["time", "user_id"],
                            set_={
                                "value_mg_dl": glucose_stmt.excluded.value_mg_dl,
                                "trend_arrow": glucose_stmt.excluded.trend_arrow,
                                "rate_of_change": glucose_stmt.excluded.rate_of_change,
                                "source": glucose_stmt.excluded.source,
                            },
                        )
                        await session.execute(glucose_stmt)
                    if vital_rows:
                        vital_stmt = pg_insert(TelemetryVitalModel).values(
                            list(vital_rows.values())
                        )
                        vital_stmt = vital_stmt.on_conflict_do_update(
                            index_elements=["time", "user_id", "metric_type"],
                            set_={
                                "value": vital_stmt.excluded.value,
                                "unit": vital_stmt.excluded.unit,
                                "source": vital_stmt.excluded.source,
                                "oxygen_interval": vital_stmt.excluded.oxygen_interval,
                                "samsung_oxygen_uid": None,
                            },
                            where=(
                                or_(
                                    vital_stmt.excluded.metric_type != "steps",
                                    _step_source_priority(vital_stmt.excluded.source)
                                    >= _step_source_priority(TelemetryVitalModel.source),
                                )
                                & or_(
                                    vital_stmt.excluded.metric_type != "spo2",
                                    and_(
                                        TelemetryVitalModel.samsung_oxygen_uid.is_(None),
                                        or_(
                                            vital_stmt.excluded.oxygen_interval.is_not(None),
                                            TelemetryVitalModel.oxygen_interval.is_(None),
                                        ),
                                    ),
                                )
                            ),
                        )
                        await session.execute(vital_stmt)
                        dropped_spo2 = False
                        for row in vital_rows.values():
                            if str(row["metric_type"]) != "spo2" or row["oxygen_interval"] is not None:
                                continue
                            stored = (
                                await session.execute(
                                    select(
                                        TelemetryVitalModel.samsung_oxygen_uid,
                                        TelemetryVitalModel.oxygen_interval,
                                    ).where(
                                        TelemetryVitalModel.user_id == user_id,
                                        TelemetryVitalModel.metric_type == "spo2",
                                        TelemetryVitalModel.time == row["time"],
                                    )
                                )
                            ).one_or_none()
                            if stored is None or (stored[0] is None and stored[1] is None):
                                continue
                            key = (user_id, "spo2", row["time"])
                            cached = self._vital_points.get(key)
                            if cached is not None and cached[2] is None:
                                del self._vital_points[key]
                            dropped_spo2 = True
                        if dropped_spo2:
                            latest = (await session.execute(
                                select(
                                    TelemetryVitalModel.time,
                                    TelemetryVitalModel.value,
                                    TelemetryVitalModel.source,
                                )
                                .where(
                                    TelemetryVitalModel.user_id == user_id,
                                    TelemetryVitalModel.metric_type == "spo2",
                                )
                                .order_by(TelemetryVitalModel.time.desc())
                                .limit(1)
                            )).one_or_none()
                            self._refresh_samsung_oxygen_projection(user_id, latest)
                    await session.commit()
            except Exception:
                if oxygen_intervals:
                    raise
        return len(glucose_rows) + len(vital_rows)

    async def reconcile_samsung_oxygen(
        self, user_id: UUID, records: list[SamsungOxygenRecord]
    ) -> int:
        """Replace an entire Samsung series by UID; retries and stale updates cannot undo deletes."""
        revisions: dict[str, SamsungOxygenRecord] = {}
        for record in records:
            current = revisions.get(record.uid)
            if current is None or record.revision >= current.revision:
                revisions[record.uid] = record
        if not revisions:
            return 0
        if self._session_factory is None:
            return self._reconcile_memory_samsung_oxygen(user_id, revisions)
        if not self.db_available:
            raise ConnectionError("The telemetry database is unavailable")
        vital = TelemetryVitalModel
        rev = SamsungOxygenRevisionModel
        ingested = 0
        async with self._session_factory() as session:
            for uid, record in sorted(revisions.items()):
                claim = pg_insert(rev).values(
                    user_id=user_id, uid=uid, changed_at=record.changed_at, deleted=record.deleted
                )
                claim = claim.on_conflict_do_update(
                    index_elements=["user_id", "uid"],
                    set_={"changed_at": claim.excluded.changed_at, "deleted": claim.excluded.deleted},
                    where=(
                        (claim.excluded.changed_at > rev.changed_at)
                        | ((claim.excluded.changed_at == rev.changed_at) & rev.deleted.is_(False))
                    ),
                ).returning(rev.uid)
                if await session.scalar(claim) is None:
                    continue
                await session.execute(
                    delete(vital).where(
                        vital.user_id == user_id,
                        vital.source == SAMSUNG_OXYGEN_SOURCE,
                        vital.metric_type == "spo2",
                        vital.samsung_oxygen_uid == uid,
                    )
                )
                points = sorted(record.intervals, key=lambda point: point.recorded_at)
                stored_points = 0
                for chunk_start in range(0, len(points), 400):
                    store = pg_insert(vital).values([
                        {
                            "time": point.recorded_at,
                            "user_id": user_id,
                            "metric_type": "spo2",
                            "value": point.value,
                            "unit": "%",
                            "source": SAMSUNG_OXYGEN_SOURCE,
                            "oxygen_interval": point.oxygen_interval.model_dump(mode="json"),
                            "samsung_oxygen_uid": uid,
                        }
                        for point in points[chunk_start:chunk_start + 400]
                    ])
                    written = (
                        await session.execute(
                            store.on_conflict_do_update(
                                index_elements=["time", "user_id", "metric_type"],
                                set_={
                                    "value": store.excluded.value,
                                    "oxygen_interval": store.excluded.oxygen_interval,
                                    "samsung_oxygen_uid": uid,
                                    "source": SAMSUNG_OXYGEN_SOURCE,
                                },
                                # Keep Health Connect spots; refresh this UID or adopt a legacy Samsung row.
                                where=(
                                    (vital.samsung_oxygen_uid == uid)
                                    | (
                                        (vital.source == SAMSUNG_OXYGEN_SOURCE)
                                        & vital.samsung_oxygen_uid.is_(None)
                                    )
                                ),
                            ).returning(vital.time)
                        )
                    ).all()
                    stored_points += len(written)
                ingested += stored_points
            latest = (await session.execute(
                select(vital.time, vital.value, vital.source)
                .where(vital.user_id == user_id, vital.metric_type == "spo2")
                .order_by(vital.time.desc())
                .limit(1)
            )).one_or_none()
            await session.commit()
        for key, (_, source, _) in list(self._vital_points.items()):
            if key[:2] == (user_id, "spo2") and source == SAMSUNG_OXYGEN_SOURCE:
                del self._vital_points[key]
        self._refresh_samsung_oxygen_projection(user_id, latest)
        return ingested

    def _reconcile_memory_samsung_oxygen(
        self, user_id: UUID, revisions: dict[str, SamsungOxygenRecord]
    ) -> int:
        ingested = 0
        for uid, record in sorted(revisions.items()):
            key = (user_id, uid)
            previous = self._memory_samsung_oxygen.get(key)
            if previous is not None and record.revision < previous.revision:
                continue
            stale_points = [] if previous is None else previous.intervals
            self._memory_samsung_oxygen[key] = record
            for point in [*stale_points, *record.intervals]:
                legacy_key = (user_id, "spo2", point.recorded_at)
                legacy = self._vital_points.get(legacy_key)
                if legacy is not None and legacy[1] == SAMSUNG_OXYGEN_SOURCE:
                    del self._vital_points[legacy_key]
            ingested += len(record.intervals)
        points = self._memory_samsung_points(user_id, datetime.min.replace(tzinfo=UTC))
        latest = max(
            (
                (when, value, source)
                for (profile, metric, when), (value, source, _) in self._vital_points.items()
                if profile == user_id and metric == "spo2"
            ),
            key=lambda row: row[0],
            default=None,
        )
        if points and (latest is None or max(points) > latest[0]):
            moment = max(points)
            latest = moment, points[moment][0], SAMSUNG_OXYGEN_SOURCE
        self._refresh_samsung_oxygen_projection(user_id, latest)
        return ingested

    def _memory_samsung_points(
        self, user_id: UUID, since: datetime
    ) -> dict[datetime, tuple[float, str, OxygenInterval | None]]:
        points: dict[datetime, tuple[float, str, OxygenInterval | None]] = {}
        for (profile, _), record in self._memory_samsung_oxygen.items():
            if profile != user_id:
                continue
            for point in record.intervals:
                if point.oxygen_interval.end < since:
                    continue
                existing = self._vital_points.get((user_id, "spo2", point.recorded_at))
                if (
                    existing is not None
                    and existing[1] != SAMSUNG_OXYGEN_SOURCE
                    and existing[2] is None
                    and point.recorded_at >= since
                ):
                    continue
                points[point.recorded_at] = (
                    point.value, SAMSUNG_OXYGEN_SOURCE, point.oxygen_interval
                )
        return points

    def _refresh_samsung_oxygen_projection(self, user_id: UUID, latest: Any) -> None:
        key = (user_id, "spo2")
        if latest is None:
            self._memory_profile_vitals.pop(key, None)
            if user_id == DEFAULT_PROFILE_ID:
                self._projected_at.pop("spo2", None)
                self.snapshot.watch_spo2_display = "—"
                self.snapshot.watch_spo2_recorded_at = None
            return
        moment, value, source = latest
        self._memory_profile_vitals[key] = (moment, value, source)
        if user_id == DEFAULT_PROFILE_ID:
            self._projected_at["spo2"] = moment
            self.snapshot.watch_spo2_display = f"{round(value)}%"
            self.snapshot.watch_spo2_recorded_at = moment

    def _note_blood_pressure(self, metric_type: str, value: float, recorded_at: datetime) -> None:
        recorded = ensure_utc(recorded_at)
        self._remember_vital(metric_type, recorded, float(value))
        current = self.snapshot.watch_bp_recorded_at
        if current is not None and recorded < current:
            return
        rounded = int(round(value))
        if metric_type == "blood_pressure_systolic":
            self.snapshot.bp_systolic = rounded
            self.snapshot.bp_systolic_at = recorded
        else:
            self.snapshot.bp_diastolic = rounded
            self.snapshot.bp_diastolic_at = recorded
        systolic_at = self.snapshot.bp_systolic_at
        diastolic_at = self.snapshot.bp_diastolic_at
        if (
            self.snapshot.bp_systolic is None
            or self.snapshot.bp_diastolic is None
            or systolic_at != diastolic_at
        ):
            return
        self.snapshot.watch_bp_display = f"{self.snapshot.bp_systolic}/{self.snapshot.bp_diastolic}"
        self.snapshot.watch_bp_recorded_at = recorded
        self._projected_at["blood_pressure"] = recorded

    def _project_history_vital(self, metric_type: str, value: float, recorded_at: datetime) -> None:
        if metric_type in {"blood_pressure_systolic", "blood_pressure_diastolic"}:
            self._note_blood_pressure(metric_type, value, recorded_at)
            return
        if metric_type not in {"heart_rate", "spo2"}:
            return
        current = self._projected_at.get(metric_type)
        if current is not None and recorded_at < current:
            return
        if metric_type == "heart_rate":
            self.snapshot.watch_hr_display = f"{round(value)} bpm"
            self.snapshot.watch_hr_bpm = round(float(value), 1)
        else:
            self.snapshot.watch_spo2_display = f"{round(value)}%"
        self._projected_at[metric_type] = recorded_at

    async def record_context(
        self,
        user_id: UUID,
        payload: ContextTelemetryPayload,
        resolved: ResolvedContextEvent,
    ) -> None:
        if user_id == DEFAULT_PROFILE_ID:
            self.snapshot.posture_display = resolved.posture_state
            self._remember_context(ensure_utc(resolved.recorded_at), resolved.posture_state)
        if payload.watch_heart_rate_bpm is not None:
            await self.record_vital(
                user_id=user_id,
                metric_type="heart_rate",
                value=payload.watch_heart_rate_bpm,
                unit="bpm",
                recorded_at=payload.recorded_at,
                source=payload.source,
            )
        if not self.db_available or self._session_factory is None:
            return
        try:
            wkt_point: str | None = None
            if payload.lon is not None and payload.lat is not None:
                alt = payload.altitude_m or 0.0
                wkt_point = f"SRID=4326;POINTZ({payload.lon} {payload.lat} {alt})"

            async with self._session_factory() as session:
                stmt = (
                    pg_insert(TelemetryContextModel)
                    .values(
                        time=resolved.recorded_at,
                        user_id=user_id,
                        location=wkt_point,
                        matched_geofence_id=None,
                        posture_state=resolved.posture_state,
                        keyboard_strokes_per_min=resolved.keyboard_strokes_per_min,
                        source=resolved.source,
                    )
                    .on_conflict_do_update(
                        index_elements=["time", "user_id"],
                        set_={
                            "posture_state": resolved.posture_state,
                            "keyboard_strokes_per_min": resolved.keyboard_strokes_per_min,
                            "source": resolved.source,
                        },
                    )
                )
                await session.execute(stmt)
                await session.commit()
        except Exception:
            pass

    async def record_scale_reading(
        self,
        user_id: UUID,
        broadcast: RawScaleBroadcast,
        comparison: FitdaysComparisonReport,
        raw_hex: str,
    ) -> None:
        calc = comparison.calculated
        if user_id == DEFAULT_PROFILE_ID:
            lbs = round(broadcast.weight_kg * 2.20462, 1)
            self.snapshot.scale_weight_display = f"{lbs} lbs"
            self.snapshot.scale_bf_display = f"{calc.body_fat_pct:.1f}%"
            self.snapshot.scale_bmr_display = f"{calc.bmr_kcal:,} kcal"
            self.snapshot.scale_weight_kg = round(broadcast.weight_kg, 2)
            self.snapshot.scale_bf_pct = round(calc.body_fat_pct, 1)
            self.snapshot.scale_visceral_fat = round(calc.visceral_fat_rating, 1)
            self.snapshot.scale_muscle_mass_kg = round(calc.muscle_mass_kg, 2)
            if calc.body_fat_pct is not None:
                self._remember_body_fat(ensure_utc(broadcast.recorded_at), float(calc.body_fat_pct))
        self._memory_scale[user_id] = {
            "weight_kg": round(broadcast.weight_kg, 2),
            "body_fat_pct": calc.body_fat_pct,
            "bmr_kcal": calc.bmr_kcal,
            "visceral_fat": calc.visceral_fat_rating,
            "muscle_mass_kg": calc.muscle_mass_kg,
        }

        if not self.db_available or self._session_factory is None:
            return
        try:
            calc = comparison.calculated
            async with self._session_factory() as session:
                stmt = (
                    pg_insert(TelemetryScaleModel)
                    .values(
                        time=broadcast.recorded_at,
                        user_id=user_id,
                        weight_kg=broadcast.weight_kg,
                        impedance_ohms=broadcast.impedance_ohms,
                        calc_body_fat_pct=calc.body_fat_pct,
                        calc_muscle_mass_kg=calc.muscle_mass_kg,
                        calc_water_pct=calc.body_water_pct,
                        calc_bone_mass_kg=calc.bone_mass_kg,
                        calc_visceral_fat=calc.visceral_fat_rating,
                        calc_bmr_kcal=calc.bmr_kcal,
                        fitdays_body_fat_pct=comparison.fitdays_body_fat_pct,
                        fitdays_muscle_mass_kg=comparison.fitdays_muscle_mass_kg,
                        fitdays_water_pct=comparison.fitdays_water_pct,
                        raw_ble_hex=raw_hex,
                    )
                    .on_conflict_do_nothing(index_elements=["time", "user_id"])
                )
                await session.execute(stmt)
                await session.commit()
        except Exception:
            pass

    def _apply_scale_row(self, snap: DashboardSnapshot, row: TelemetryScaleModel) -> None:
        """Copies a stored scale row onto a HUD snapshot."""
        lbs = round(float(row.weight_kg) * 2.20462, 1)
        snap.scale_weight_display = f"{lbs} lbs"
        snap.scale_weight_kg = round(float(row.weight_kg), 2)
        if row.calc_body_fat_pct is not None:
            snap.scale_bf_display = f"{row.calc_body_fat_pct:.1f}%"
            snap.scale_bf_pct = round(float(row.calc_body_fat_pct), 1)
        if row.calc_visceral_fat is not None:
            snap.scale_visceral_fat = round(float(row.calc_visceral_fat), 1)
        if row.calc_muscle_mass_kg is not None:
            snap.scale_muscle_mass_kg = round(float(row.calc_muscle_mass_kg), 2)
        if row.calc_bmr_kcal is not None:
            snap.scale_bmr_display = f"{int(round(row.calc_bmr_kcal)):,} kcal"

    def _apply_memory_biometrics(self, snap: DashboardSnapshot, user_id: UUID) -> None:
        """Hydrates height, sex, birthday, and glycemic status from the in-memory profile cache."""
        remembered = self._memory_biometrics.get(user_id)
        if not remembered:
            return
        sex = remembered.get("biological_sex")
        if sex in {"male", "female"}:
            snap.biological_sex = str(sex)
        if remembered.get("height_cm") is not None:
            snap.height_cm = round(float(remembered["height_cm"]), 2)
        birth = remembered.get("birth_date")
        if isinstance(birth, date):
            snap.birth_date = birth
        status = remembered.get("glycemic_status")
        if status in _GLYCEMIC_STATUSES:
            snap.glycemic_status = str(status)
        memory_days = remembered.get("meal_memory_days")
        if memory_days is not None:
            snap.meal_memory_days = max(0, min(90, int(memory_days)))
        standard = remembered.get("nutrition_standard")
        if standard in _NUTRITION_STANDARDS:
            snap.nutrition_standard = str(standard)

    def _apply_memory_scale(self, snap: DashboardSnapshot, user_id: UUID) -> None:
        """Hydrates a snapshot from the in-memory weigh-in cache."""
        remembered = self._memory_scale.get(user_id)
        if not remembered:
            return
        weight_kg = float(remembered["weight_kg"])
        lbs = round(weight_kg * 2.20462, 1)
        snap.scale_weight_display = f"{lbs} lbs"
        snap.scale_weight_kg = round(weight_kg, 2)
        body_fat = remembered.get("body_fat_pct")
        if body_fat is not None:
            snap.scale_bf_display = f"{float(body_fat):.1f}%"
            snap.scale_bf_pct = round(float(body_fat), 1)
        if remembered.get("visceral_fat") is not None:
            snap.scale_visceral_fat = round(float(remembered["visceral_fat"]), 1)
        if remembered.get("muscle_mass_kg") is not None:
            snap.scale_muscle_mass_kg = round(float(remembered["muscle_mass_kg"]), 2)
        if remembered.get("bmr_kcal") is not None:
            snap.scale_bmr_display = f"{int(round(float(remembered['bmr_kcal']))):,} kcal"

    async def record_manual_weight(
        self,
        user_id: UUID,
        weight_kg: float,
        recorded_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Stores a bathroom-scale or typed weigh-in with no BIA impedance."""
        moment = ensure_utc(recorded_at or datetime.now(UTC))
        weight = round(float(weight_kg), 2)
        lbs = round(weight * 2.20462, 1)
        self._memory_scale[user_id] = {
            "weight_kg": weight,
            "body_fat_pct": None,
            "bmr_kcal": None,
            "visceral_fat": None,
            "muscle_mass_kg": None,
        }
        if user_id == DEFAULT_PROFILE_ID:
            self.snapshot.scale_weight_display = f"{lbs} lbs"
            self.snapshot.scale_weight_kg = weight
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    stmt = (
                        pg_insert(TelemetryScaleModel)
                        .values(
                            time=moment,
                            user_id=user_id,
                            weight_kg=weight,
                            impedance_ohms=None,
                            calc_body_fat_pct=None,
                            calc_muscle_mass_kg=None,
                            calc_water_pct=None,
                            calc_bone_mass_kg=None,
                            calc_visceral_fat=None,
                            calc_bmr_kcal=None,
                            raw_ble_hex="manual",
                        )
                        .on_conflict_do_nothing(index_elements=["time", "user_id"])
                    )
                    await session.execute(stmt)
                    await session.commit()
            except Exception:
                pass
        return {
            "weight_kg": weight,
            "weight_lbs": lbs,
            "display": f"{lbs} lbs",
            "recorded_at": moment.isoformat(),
        }

    async def load_glucose_samples(
        self, user_id: UUID, since: datetime
    ) -> list[tuple[datetime, int]]:
        """Glucose points since `since`, with this process's readings winning on a timestamp clash."""
        since_utc = ensure_utc(since)
        merged: dict[datetime, int] = {}
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    rows = (
                        await session.execute(
                            select(
                                TelemetryGlucoseModel.time,
                                TelemetryGlucoseModel.value_mg_dl,
                            )
                            .where(
                                TelemetryGlucoseModel.user_id == user_id,
                                TelemetryGlucoseModel.time >= since_utc,
                            )
                            .order_by(TelemetryGlucoseModel.time.asc())
                        )
                    ).all()
                    for recorded_at, value_mg_dl in rows:
                        merged[ensure_utc(recorded_at)] = int(value_mg_dl)
            except Exception:
                pass
        if user_id == DEFAULT_PROFILE_ID:
            for recorded_at, value_mg_dl in self._glucose_points.items():
                if recorded_at >= since_utc:
                    merged[recorded_at] = value_mg_dl
        return sorted(merged.items(), key=lambda item: item[0])

    async def load_meal_times(self, user_id: UUID, since: datetime) -> list[datetime]:
        """Meal times with a consumed portion, so a zeroed meal stops counting as postprandial."""
        meals = await self.load_chart_meals(user_id, since)
        return [meal.recorded_at for meal in meals]

    def _stored_meal_from_row(self, row: MealModel) -> StoredMeal:
        return StoredMeal(
            meal_id=row.id,
            user_id=row.user_id,
            recorded_at=ensure_utc(row.recorded_at),
            classification=row.classification,
            consumed_ratio=float(row.consumed_ratio),
            base_calories=int(row.base_calories),
            base_carbs_g=float(row.base_carbs_g),
            base_protein_g=float(row.base_protein_g),
            base_fat_g=float(row.base_fat_g),
            items_breakdown=list(row.items_breakdown or []),
            notes=row.notes,
            glycemic_guidance=dict(row.glycemic_guidance or {}),
            has_image=bool(row.image_mime),
            image_mime=row.image_mime,
        )

    async def load_chart_meals(self, user_id: UUID, since: datetime) -> list[StoredMeal]:
        """Meals with a consumed portion, including macros and whether a photo was kept."""
        since_utc = ensure_utc(since)
        found: dict[UUID, StoredMeal] = {}
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    rows = (
                        (
                            await session.execute(
                                select(MealModel)
                                .options(defer(MealModel.image_bytes))
                                .where(
                                    MealModel.user_id == user_id,
                                    MealModel.recorded_at >= since_utc,
                                    MealModel.consumed_ratio > 0,
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for row in rows:
                        found[row.id] = self._stored_meal_from_row(row)
            except Exception:
                try:
                    async with self._session_factory() as session:
                        rows = (
                            await session.execute(
                                select(
                                    MealModel.id,
                                    MealModel.user_id,
                                    MealModel.recorded_at,
                                    MealModel.classification,
                                    MealModel.consumed_ratio,
                                    MealModel.base_calories,
                                    MealModel.base_carbs_g,
                                    MealModel.base_protein_g,
                                    MealModel.base_fat_g,
                                    MealModel.items_breakdown,
                                    MealModel.notes,
                                    MealModel.glycemic_guidance,
                                ).where(
                                    MealModel.user_id == user_id,
                                    MealModel.recorded_at >= since_utc,
                                    MealModel.consumed_ratio > 0,
                                )
                            )
                        ).all()
                        for row in rows:
                            found[row.id] = StoredMeal(
                                meal_id=row.id,
                                user_id=row.user_id,
                                recorded_at=ensure_utc(row.recorded_at),
                                classification=row.classification,
                                consumed_ratio=float(row.consumed_ratio),
                                base_calories=int(row.base_calories),
                                base_carbs_g=float(row.base_carbs_g),
                                base_protein_g=float(row.base_protein_g),
                                base_fat_g=float(row.base_fat_g),
                                items_breakdown=list(row.items_breakdown or []),
                                notes=row.notes,
                                glycemic_guidance=dict(row.glycemic_guidance or {}),
                            )
                except Exception:
                    pass
        if user_id == DEFAULT_PROFILE_ID or not self.db_available:
            for meal in self._memory_meals.values():
                if meal.user_id != user_id:
                    continue
                if meal.recorded_at < since_utc:
                    continue
                if meal.consumed_ratio > 0:
                    found[meal.meal_id] = meal
                else:
                    found.pop(meal.meal_id, None)
        for (owner_id, recorded_at), consumed_ratio in self._meal_ratios.items():
            if owner_id != user_id:
                continue
            if recorded_at < since_utc:
                continue
            known = any(meal.recorded_at == recorded_at for meal in found.values())
            if consumed_ratio > 0 and not known:
                meal_id = uuid5(NAMESPACE_URL, f"meal:{user_id}:{recorded_at.isoformat()}")
                found[meal_id] = StoredMeal(
                    meal_id=meal_id,
                    user_id=user_id,
                    recorded_at=recorded_at,
                    classification="MANUAL",
                    consumed_ratio=consumed_ratio,
                    base_calories=0,
                    base_carbs_g=0.0,
                    base_protein_g=0.0,
                    base_fat_g=0.0,
                    items_breakdown=[],
                )
            elif consumed_ratio <= 0:
                for meal_id, meal in list(found.items()):
                    if meal.recorded_at == recorded_at:
                        found.pop(meal_id, None)
        return sorted(found.values(), key=lambda meal: meal.recorded_at)

    async def load_recent_meals(self, user_id: UUID, days: int = 14) -> list[StoredMeal]:
        """Returns saved meals for `user_id` within the last `days` days, newest first."""
        if days <= 0:
            return []
        since = datetime.now(UTC) - timedelta(days=days)
        meals = await self.load_chart_meals(user_id, since)
        return sorted(meals, key=lambda meal: meal.recorded_at, reverse=True)

    async def load_meal_by_id(self, user_id: UUID, meal_id: UUID) -> StoredMeal | None:
        """Loads a single saved meal belonging to `user_id`."""
        memory = self._memory_meals.get(meal_id)
        if memory is not None and memory.user_id == user_id:
            return memory
        if not self.db_available or self._session_factory is None:
            return None
        try:
            async with self._session_factory() as session:
                row = (
                    await session.execute(
                        select(MealModel)
                        .options(defer(MealModel.image_bytes))
                        .where(MealModel.id == meal_id, MealModel.user_id == user_id)
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if row is None:
                    return None
                return self._stored_meal_from_row(row)
        except Exception:
            return None

    async def load_meal_photo(self, meal_id: UUID) -> tuple[UUID, bytes, str] | None:
        """Returns the owner, bytes, and MIME type for a saved meal photo."""
        memory = self._memory_meal_images.get(meal_id)
        meal = self._memory_meals.get(meal_id)
        if memory is not None and meal is not None:
            return meal.user_id, memory[0], memory[1]
        if not self.db_available or self._session_factory is None:
            return None
        try:
            async with self._session_factory() as session:
                row = await session.get(MealModel, meal_id)
                if row is None or not row.image_bytes:
                    return None
                mime = row.image_mime or "image/jpeg"
                return row.user_id, bytes(row.image_bytes), mime
        except Exception:
            return None

    async def load_vital_samples(
        self, user_id: UUID, metric_type: str, since: datetime
    ) -> list[tuple[datetime, float]]:
        return [
            (recorded, value)
            for recorded, value, _ in await self.load_sourced_vital_samples(user_id, metric_type, since)
        ]

    async def load_sourced_vital_samples(
        self, user_id: UUID, metric_type: str, since: datetime
    ) -> list[tuple[datetime, float, str]]:
        return [
            (recorded, value, source)
            for recorded, value, source, _ in await self._load_vital_points(user_id, metric_type, since)
        ]

    async def load_oxygen_samples(
        self, user_id: UUID, since: datetime
    ) -> list[tuple[datetime, float, OxygenInterval | None]]:
        return [
            (recorded, value, interval)
            for recorded, value, _, interval in await self._load_vital_points(user_id, "spo2", since)
        ]

    async def _load_vital_points(
        self, user_id: UUID, metric_type: str, since: datetime
    ) -> list[tuple[datetime, float, str, OxygenInterval | None]]:
        since_utc = ensure_utc(since)
        merged = self._memory_samsung_points(user_id, since_utc) if metric_type == "spo2" else {}
        samsung_times = set(merged)
        load_since = since_utc - timedelta(days=1) if metric_type == "spo2" else since_utc
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    rows = (
                        await session.execute(
                            select(
                                TelemetryVitalModel.time,
                                TelemetryVitalModel.value,
                                TelemetryVitalModel.source,
                                TelemetryVitalModel.oxygen_interval,
                                TelemetryVitalModel.samsung_oxygen_uid,
                            )
                            .where(
                                TelemetryVitalModel.user_id == user_id,
                                TelemetryVitalModel.metric_type == metric_type,
                                TelemetryVitalModel.time >= load_since,
                            )
                            .order_by(TelemetryVitalModel.time.asc())
                        )
                    ).all()
                    for recorded_at, value, source, interval, uid in rows:
                        recorded = ensure_utc(recorded_at)
                        parsed = (
                            OxygenInterval.model_validate(interval) if interval is not None else None
                        )
                        if recorded < since_utc and (parsed is None or parsed.end < since_utc):
                            continue
                        merged[recorded] = (float(value), source, parsed)
                        if uid is not None:
                            samsung_times.add(recorded)
            except Exception:
                pass
        for (profile, metric, recorded_at), (value, source, interval) in self._vital_points.items():
            if profile != user_id or metric != metric_type:
                continue
            if recorded_at < since_utc and (
                interval is None or interval.end < since_utc
            ):
                continue
            if source == SAMSUNG_OXYGEN_SOURCE and recorded_at in samsung_times:
                continue
            current = merged.get(recorded_at)
            if metric_type == "steps" and current is not None and (
                STEP_SOURCE_PRIORITY.get(source, 0) < STEP_SOURCE_PRIORITY.get(current[1], 0)
            ):
                continue
            if (
                metric_type == "spo2"
                and current is not None
                and interval is None
                and (current[2] is not None or recorded_at in samsung_times)
            ):
                continue
            merged[recorded_at] = (value, source, interval)
        return [(recorded, *point) for recorded, point in sorted(merged.items())]

    async def load_context_samples(
        self, user_id: UUID, since: datetime
    ) -> list[tuple[datetime, str]]:
        since_utc = ensure_utc(since)
        merged: dict[datetime, str] = {}
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    rows = (
                        await session.execute(
                            select(TelemetryContextModel.time, TelemetryContextModel.posture_state)
                            .where(
                                TelemetryContextModel.user_id == user_id,
                                TelemetryContextModel.time >= since_utc,
                            )
                            .order_by(TelemetryContextModel.time.asc())
                        )
                    ).all()
                    for recorded_at, posture in rows:
                        merged[ensure_utc(recorded_at)] = str(posture)
            except Exception:
                pass
        if user_id == DEFAULT_PROFILE_ID:
            for recorded_at, posture in self._context_points.items():
                if recorded_at >= since_utc:
                    merged[recorded_at] = posture
        return sorted(merged.items(), key=lambda item: item[0])

    async def load_body_fat_samples(
        self, user_id: UUID, since: datetime
    ) -> list[tuple[datetime, float]]:
        since_utc = ensure_utc(since)
        merged: dict[datetime, float] = {}
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    rows = (
                        await session.execute(
                            select(TelemetryScaleModel.time, TelemetryScaleModel.calc_body_fat_pct)
                            .where(
                                TelemetryScaleModel.user_id == user_id,
                                TelemetryScaleModel.time >= since_utc,
                                TelemetryScaleModel.calc_body_fat_pct.is_not(None),
                            )
                            .order_by(TelemetryScaleModel.time.asc())
                        )
                    ).all()
                    for recorded_at, value in rows:
                        if value is not None:
                            merged[ensure_utc(recorded_at)] = float(value)
            except Exception:
                pass
        if user_id == DEFAULT_PROFILE_ID:
            for recorded_at, value in self._body_fat_points.items():
                if recorded_at >= since_utc:
                    merged[recorded_at] = value
        return sorted(merged.items(), key=lambda item: item[0])

    async def save_meal(
        self,
        user_id: UUID,
        meal: MealAnalysisResult,
        image_bytes: bytes | None = None,
        image_mime: str | None = None,
    ) -> None:
        recorded_at = ensure_utc(meal.recorded_at)
        self._remember_meal(user_id, recorded_at, float(meal.consumed_ratio))
        existing = self._memory_meals.get(meal.meal_id)
        kept_image = image_bytes is not None or (
            existing.has_image if existing is not None else False
        )
        if image_bytes:
            mime = image_mime or "image/jpeg"
            self._memory_meal_images[meal.meal_id] = (image_bytes, mime)
            while len(self._memory_meal_images) > 32:
                oldest_id = next(iter(self._memory_meal_images))
                del self._memory_meal_images[oldest_id]
                stale = self._memory_meals.get(oldest_id)
                if stale is not None and not self.db_available:
                    self._memory_meals[oldest_id] = stale.model_copy(
                        update={"has_image": False, "image_mime": None}
                    )
            kept_image = True
        elif existing is not None and existing.has_image:
            kept_image = True
        base = meal.base_totals
        stored = StoredMeal(
            meal_id=meal.meal_id,
            user_id=user_id,
            recorded_at=recorded_at,
            classification=meal.classification,
            consumed_ratio=float(meal.consumed_ratio),
            base_calories=int(base["calories"]),
            base_carbs_g=float(base["carbs_g"]),
            base_protein_g=float(base["protein_g"]),
            base_fat_g=float(base["fat_g"]),
            items_breakdown=[i.model_dump() for i in meal.items],
            notes=meal.notes,
            glycemic_guidance=meal.glycemic_guidance(),
            has_image=kept_image,
            image_mime=(
                image_mime
                or (existing.image_mime if existing is not None else None)
                or ("image/jpeg" if kept_image else None)
            ),
        )
        self._memory_meals[meal.meal_id] = stored
        if not self.db_available or self._session_factory is None:
            return
        try:
            values: dict[str, Any] = {
                "id": meal.meal_id,
                "user_id": user_id,
                "recorded_at": meal.recorded_at,
                "classification": meal.classification,
                "ai_model_used": meal.ai_model_used,
                "base_calories": int(base["calories"]),
                "base_carbs_g": float(base["carbs_g"]),
                "base_protein_g": float(base["protein_g"]),
                "base_fat_g": float(base["fat_g"]),
                "consumed_ratio": meal.consumed_ratio,
                "items_breakdown": [i.model_dump() for i in meal.items],
                "notes": meal.notes,
                "glycemic_guidance": meal.glycemic_guidance(),
            }
            update_fields: dict[str, Any] = {
                "consumed_ratio": meal.consumed_ratio,
                "items_breakdown": [i.model_dump() for i in meal.items],
                "glycemic_guidance": meal.glycemic_guidance(),
                "base_calories": int(base["calories"]),
                "base_carbs_g": float(base["carbs_g"]),
                "base_protein_g": float(base["protein_g"]),
                "base_fat_g": float(base["fat_g"]),
            }
            if image_bytes:
                values["image_bytes"] = image_bytes
                values["image_mime"] = image_mime or "image/jpeg"
                values["image_path"] = f"meal:{meal.meal_id}"
                update_fields["image_bytes"] = image_bytes
                update_fields["image_mime"] = image_mime or "image/jpeg"
                update_fields["image_path"] = f"meal:{meal.meal_id}"
            async with self._session_factory() as session:
                stmt = (
                    pg_insert(MealModel)
                    .values(**values)
                    .on_conflict_do_update(
                        index_elements=["id"],
                        set_=update_fields,
                        where=MealModel.user_id == user_id,
                    )
                )
                await session.execute(stmt)
                await session.commit()
        except Exception:
            pass

    async def list_vault_credentials(self) -> list[StoredVaultCredential]:
        if not self.db_available or self._session_factory is None:
            return []
        try:
            async with self._session_factory() as session:
                rows = (await session.execute(select(VaultCredentialModel))).scalars().all()
            return [
                StoredVaultCredential(
                    id=row.id,
                    user_id=row.user_id,
                    provider=row.provider,
                    key_label=row.key_label,
                    encrypted_payload=row.encrypted_payload,
                    issued_at=row.issued_at,
                    expires_at=row.expires_at,
                    warn_days_before=row.warn_days_before,
                )
                for row in rows
            ]
        except Exception:
            return []

    async def save_vault_credential(self, cred: StoredVaultCredential) -> None:
        if not self.db_available or self._session_factory is None:
            return
        try:
            async with self._session_factory() as session:
                stmt = (
                    pg_insert(VaultCredentialModel)
                    .values(
                        id=cred.id,
                        user_id=cred.user_id,
                        provider=cred.provider,
                        key_label=cred.key_label,
                        encrypted_payload=cred.encrypted_payload,
                        issued_at=cred.issued_at,
                        expires_at=cred.expires_at,
                        warn_days_before=cred.warn_days_before,
                    )
                    .on_conflict_do_update(
                        constraint="vault_credentials_user_id_provider_key_label_key",
                        set_={
                            "encrypted_payload": cred.encrypted_payload,
                            "issued_at": cred.issued_at,
                            "expires_at": cred.expires_at,
                            "warn_days_before": cred.warn_days_before,
                        },
                    )
                )
                await session.execute(stmt)
                await session.commit()
        except Exception:
            pass

    def _default_device_settings(self, user_id: UUID) -> ProfileDeviceSettings:
        return ProfileDeviceSettings(user_id=user_id)

    async def load_device_settings(self, user_id: UUID) -> ProfileDeviceSettings:
        """Loads one person's device settings, creating defaults when none exist."""
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    row = await session.get(ProfileDeviceSettingsModel, user_id)
                    if row is not None:
                        settings = ProfileDeviceSettings(
                            user_id=row.user_id,
                            dexcom_enabled=bool(row.dexcom_enabled),
                            dexcom_region=normalize_dexcom_region(row.dexcom_region),
                            watch_mac=normalize_mac(row.watch_mac),
                            scale_mac=normalize_mac(row.scale_mac),
                            timezone=row.timezone or "America/New_York",
                        )
                        self._memory_device_settings[user_id] = settings
                        return settings
            except Exception:
                pass
        return self._memory_device_settings.get(user_id) or self._default_device_settings(user_id)

    async def save_device_settings(self, settings: ProfileDeviceSettings) -> ProfileDeviceSettings:
        """Persists one person's device settings."""
        cleaned = ProfileDeviceSettings(
            user_id=settings.user_id,
            dexcom_enabled=bool(settings.dexcom_enabled),
            dexcom_region=normalize_dexcom_region(settings.dexcom_region),
            watch_mac=normalize_mac(settings.watch_mac),
            scale_mac=normalize_mac(settings.scale_mac),
            timezone=(settings.timezone or "America/New_York").strip() or "America/New_York",
        )
        self._memory_device_settings[cleaned.user_id] = cleaned
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    stmt = (
                        pg_insert(ProfileDeviceSettingsModel)
                        .values(
                            user_id=cleaned.user_id,
                            dexcom_enabled=cleaned.dexcom_enabled,
                            dexcom_region=cleaned.dexcom_region,
                            watch_mac=cleaned.watch_mac,
                            scale_mac=cleaned.scale_mac,
                            timezone=cleaned.timezone,
                            updated_at=datetime.now(UTC),
                        )
                        .on_conflict_do_update(
                            index_elements=["user_id"],
                            set_={
                                "dexcom_enabled": cleaned.dexcom_enabled,
                                "dexcom_region": cleaned.dexcom_region,
                                "watch_mac": cleaned.watch_mac,
                                "scale_mac": cleaned.scale_mac,
                                "timezone": cleaned.timezone,
                                "updated_at": datetime.now(UTC),
                            },
                        )
                    )
                    await session.execute(stmt)
                    await session.commit()
            except Exception:
                pass
        return cleaned

    async def find_user_id_by_scale_mac(self, device_mac: str) -> UUID | None:
        """Returns the person who claimed this scale MAC, if anyone did."""
        needle = normalize_mac(device_mac)
        if not needle:
            return None
        for user_id, settings in self._memory_device_settings.items():
            if settings.scale_mac == needle:
                return user_id
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    row = (
                        await session.execute(
                            select(ProfileDeviceSettingsModel).where(
                                ProfileDeviceSettingsModel.scale_mac == needle
                            )
                        )
                    ).scalar_one_or_none()
                    if row is not None:
                        return row.user_id
            except Exception:
                pass
        return None

    async def find_user_id_by_watch_mac(self, device_mac: str) -> UUID | None:
        """Returns the person who claimed this watch MAC, if anyone did."""
        needle = normalize_mac(device_mac)
        if not needle:
            return None
        for user_id, settings in self._memory_device_settings.items():
            if settings.watch_mac == needle:
                return user_id
        if self.db_available and self._session_factory is not None:
            try:
                async with self._session_factory() as session:
                    row = (
                        await session.execute(
                            select(ProfileDeviceSettingsModel).where(
                                ProfileDeviceSettingsModel.watch_mac == needle
                            )
                        )
                    ).scalar_one_or_none()
                    if row is not None:
                        return row.user_id
            except Exception:
                pass
        return None

    async def save_tunable(
        self,
        key: str,
        value: Any,
        updated_at: datetime,
        category: str = "general",
        value_type: str = "string",
        description: str = "",
    ) -> None:
        if not self.db_available or self._session_factory is None:
            return
        try:
            async with self._session_factory() as session:
                stmt = (
                    pg_insert(TunableModel)
                    .values(
                        key=key,
                        category=category,
                        value=value,
                        value_type=value_type,
                        description=description,
                        updated_at=updated_at,
                    )
                    .on_conflict_do_update(
                        index_elements=["key"],
                        set_={"value": value, "updated_at": updated_at},
                    )
                )
                await session.execute(stmt)
                await session.commit()
        except Exception:
            pass

    async def purge_telemetry(
        self,
        before_utc: datetime | None = None,
        source_filter: str | None = None,
    ) -> dict[str, int]:
        """Purges test telemetry data by cutoff UTC timestamp and/or `source` tag, and resets HUD snapshot."""
        prev_sex = self.snapshot.biological_sex
        prev_height = self.snapshot.height_cm
        prev_birth = self.snapshot.birth_date
        prev_status = self.snapshot.glycemic_status
        prev_memory_days = self.snapshot.meal_memory_days
        prev_standard = self.snapshot.nutrition_standard
        self._glucose_points.clear()
        self._meal_ratios.clear()
        self._memory_meals.clear()
        self._memory_meal_images.clear()
        self._vital_points.clear()
        self._memory_samsung_oxygen.clear()
        self._memory_profile_glucose.clear()
        self._memory_profile_vitals.clear()
        self._body_fat_points.clear()
        self._context_points.clear()
        self.snapshot = DashboardSnapshot(
            biological_sex=prev_sex,
            height_cm=prev_height,
            birth_date=prev_birth,
            glycemic_status=prev_status,
            meal_memory_days=prev_memory_days,
            nutrition_standard=prev_standard,
        )
        counts = {
            "telemetry_glucose": 0,
            "telemetry_vitals": 0,
            "telemetry_scale": 0,
            "telemetry_context": 0,
            "meals": 0,
            "samsung_oxygen_revisions": 0,
        }
        if not self.db_available or self._session_factory is None:
            return counts

        cutoff = before_utc or datetime.now(UTC)
        try:
            async with self._session_factory() as session:
                # 1. Glucose
                g_stmt = delete(TelemetryGlucoseModel).where(TelemetryGlucoseModel.time <= cutoff)
                if source_filter:
                    g_stmt = g_stmt.where(TelemetryGlucoseModel.source == source_filter)
                counts["telemetry_glucose"] = (await session.execute(g_stmt)).rowcount or 0

                # 2. Vitals
                v_stmt = delete(TelemetryVitalModel).where(TelemetryVitalModel.time <= cutoff)
                if source_filter:
                    v_stmt = v_stmt.where(TelemetryVitalModel.source == source_filter)
                counts["telemetry_vitals"] = (await session.execute(v_stmt)).rowcount or 0

                # 3. Scale
                s_stmt = delete(TelemetryScaleModel).where(TelemetryScaleModel.time <= cutoff)
                counts["telemetry_scale"] = (await session.execute(s_stmt)).rowcount or 0

                # 4. Context
                c_stmt = delete(TelemetryContextModel).where(TelemetryContextModel.time <= cutoff)
                if source_filter:
                    c_stmt = c_stmt.where(TelemetryContextModel.source == source_filter)
                counts["telemetry_context"] = (await session.execute(c_stmt)).rowcount or 0

                # 5. Meals
                m_stmt = delete(MealModel).where(MealModel.recorded_at <= cutoff)
                counts["meals"] = (await session.execute(m_stmt)).rowcount or 0

                # 6. Drop old upsert revisions whose intervals are gone; keep tombstones
                if source_filter is None or source_filter == SAMSUNG_OXYGEN_SOURCE:
                    remaining_interval = (
                        select(TelemetryVitalModel.time)
                        .where(
                            TelemetryVitalModel.user_id == SamsungOxygenRevisionModel.user_id,
                            TelemetryVitalModel.samsung_oxygen_uid
                            == SamsungOxygenRevisionModel.uid,
                        )
                        .exists()
                    )
                    r_stmt = delete(SamsungOxygenRevisionModel).where(
                        SamsungOxygenRevisionModel.deleted.is_(False),
                        SamsungOxygenRevisionModel.changed_at <= cutoff,
                        ~remaining_interval,
                    )
                    counts["samsung_oxygen_revisions"] = (
                        await session.execute(r_stmt)
                    ).rowcount or 0

                await session.commit()
        except Exception:
            pass
        return counts
