"""FastAPI application factory, lifespan HTTP/2 client & PostgreSQL repository, WebSocket hub, and Phase 1-5 API routes."""

import hashlib
import inspect
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID, uuid4

import uvicorn
from cryptography.fernet import Fernet
from fastapi import (
    Body,
    FastAPI,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.exc import SQLAlchemyError

try:
    import httpx2 as httpx
except ImportError:
    import httpx  # type: ignore[no-redef]

from body_language import __version__
from body_language.auth.fake_idp import (
    FAKE_IDP_ACCOUNTS,
    fake_idp_account,
    fake_idp_request_allowed,
)
from body_language.auth.gate import (
    apply_session_cookie,
    clear_session_cookie,
    is_public_http_request,
    read_bearer_token,
    read_session_claims,
    request_is_https,
    safe_local_next_path,
    wants_html_response,
    websocket_session_claims,
)
from body_language.auth.oauth_google import (
    OAUTH_STATE_COOKIE,
    GoogleOAuthClient,
    decode_oauth_state,
    encode_oauth_state,
    new_oauth_state,
    parse_allowed_emails,
)
from body_language.auth.pat import INGEST_WRITE_SCOPE, pat_allows_request
from body_language.auth.session import RollingSessionManager, TOTPService
from body_language.auth.webauthn_passkey import PasskeyService
from body_language.core.chart_explore import (
    CHARTS,
    PERIOD_LABELS,
    ChartExploreView,
    ChartId,
    ChartQuery,
    ChartSubject,
    dashboard_chart_path,
    explore_view,
    parse_chart_id,
    parse_chart_query,
    period_hours,
    period_window,
    sample_interval_minutes,
    share_path,
)
from body_language.core.config import get_bootstrap_settings
from body_language.core.crypto import (
    CredentialVaultCrypto,
    UTCModel,
    decrypt_secret_text,
    encrypt_secret_text,
)
from body_language.core.device_settings import (
    ProfileDeviceSettings,
    ProfileDeviceSettingsUpdate,
    normalize_dexcom_region,
)
from body_language.core.glucose_chart import (
    GlucoseChartView,
    GlucoseSample,
    build_glucose_chart,
    chart_json,
    chart_meal_from_record,
    glucose_tunable_entries,
    meal_history_since,
    settings_from_tunables,
)
from body_language.core.oxygen import OxygenInterval, SamsungOxygenRecord
from body_language.core.tunables import TunableEntry, TunablesRegistry, is_secret_tunable
from body_language.core.units import convert_glucose, convert_weight_from_kg
from body_language.core.vital_ranges import (
    ContextSample,
    TimedSample,
    VitalChartsView,
    build_vital_charts,
    embed_json,
    step_history_since,
    vital_tunable_entries,
)
from body_language.core.vital_ranges import settings_from_tunables as vital_settings_from_tunables
from body_language.core.websocket_bus import (
    ConnectionHub,
    PresenceMember,
    TelemetryPacket,
    classify_presence_device,
)
from body_language.db.repository import (
    DEFAULT_OWNER_EMAIL,
    DEFAULT_PROFILE_ID,
    VIEW_PROFILE_COOKIE,
    TelemetryRepository,
)
from body_language.db.session import build_async_engine, build_session_factory
from body_language.ingestion.context_geofence import (
    ContextTelemetryPayload,
    GeofencePolygon,
    classify_posture_and_geofence,
)
from body_language.ingestion.contracts import Observation, TelemetryBus, VitalPayload
from body_language.ingestion.dexcom_poller import (
    DexcomShareFleet,
    arrow_for_rate,
    publish_glucose_reading,
)
from body_language.ingestion.scale_ble_daemon import (
    AblegridScaleScannerDaemon,
    RawScaleBroadcast,
    parse_ablegrid_fi2016lb_payload,
)
from body_language.ingestion.scale_source import (
    AblegridScaleSource,
    BodyCompositionSubscriber,
)
from body_language.ingestion.watch_ble import GalaxyWatchSource, VitalSubscriber
from body_language.services.key_vault_service import KeyVaultManager, VaultKeyCreatePayload
from body_language.services.meal_gemini import (
    DEFAULT_GEMINI_MODEL,
    GeminiMealClient,
    MealChatTurn,
    MealConversation,
    apply_gemini_update,
    conversation_view,
    decode_meal_image,
    meal_from_gemini_payload,
    strip_image_payload,
)
from body_language.services.meal_memory import (
    SWAP_OPTIONS_BY_ID,
    apply_swap_preset,
    build_meal_memory,
    format_pantry_prompt,
    scale_item_quantity,
    serialize_swap_groups,
)
from body_language.services.meal_vision import (
    ImageClassification,
    MealAnalysisResult,
    MealItemBreakdown,
    TwoPassMealVisionRouter,
)

WEB_DIR = Path(__file__).parent / "web"
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"


class ProfilePreferencesUpdate(BaseModel):
    """Pydantic payload for updating user theme, color mode, measurement units, and profile biometrics."""

    theme_name: str = Field(
        default="future-medicine", pattern="^(future-medicine|black-cat|forestry)$"
    )
    color_scheme_mode: str = Field(default="device", pattern="^(light|dark|device)$")
    unit_glucose: str = Field(default="mg/dL", pattern="^(mg/dL|mmol/L)$")
    unit_weight: str = Field(default="lbs", pattern="^(lbs|kg)$")
    biological_sex: str | None = Field(default=None, pattern="^(male|female)$")
    height_cm: float | None = Field(default=None, gt=50.0, lt=260.0)
    birth_date: date | None = None
    glycemic_status: str | None = Field(default=None, pattern="^(normal|prediabetes|diabetic)$")
    meal_memory_days: int | None = Field(default=None, ge=0, le=90)
    nutrition_standard: str | None = Field(default=None, pattern="^(auto|USDA|CFIA)$")


class PersonalAccessTokenCreate(BaseModel):
    """Payload for issuing a personal access token from Profile settings."""

    label: str = Field(default="Plasma taskbar", min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=lambda: ["glucose:read"])


class ProfileShareCreate(BaseModel):
    """Payload for sharing the signed-in user's profile with another person."""

    email: str = Field(min_length=3, max_length=255)
    display_name: str | None = Field(default=None, max_length=120)


class ProfileViewUpdate(BaseModel):
    """Payload for choosing whose shared profile the HUD should display."""

    profile_id: UUID


class TunableUpdatePayload(BaseModel):
    """Pydantic payload for updating a hot-reloadable runtime tunable."""

    key: str
    value: Any


class MealAnalyzeRequest(BaseModel):
    """Payload for two-pass AI meal analysis."""

    image_b64: str
    hint_classification: ImageClassification | None = None


class MealStartRequest(BaseModel):
    """Payload for starting a conversational Gemini meal from a photo."""

    image_b64: str


class MealReplyRequest(BaseModel):
    """Payload for answering a meal-logger follow-up question."""

    text: str = Field(min_length=1, max_length=500)


class MealPortionUpdateRequest(BaseModel):
    """Payload for live meal portion slider & per-item toggle adjustments."""

    consumed_ratio: float = Field(..., ge=0.0, le=3.0)
    item_inclusions: dict[str, bool] | None = None


class MealItemEditRequest(BaseModel):
    """Payload for direct tap-based item edits without a chat round trip."""

    index: int | None = Field(default=None, ge=0)
    quantity: float | None = Field(default=None, ge=0.0, le=50.0)
    included: bool | None = None
    swap_preset: str | None = Field(default=None, max_length=64)
    add_staple_key: str | None = Field(default=None, max_length=120)
    add_preset: str | None = Field(default=None, max_length=64)
    remove: bool = False


class S26VitalBatchItem(UTCModel):
    """Single vital reading from S26 Ultra Health Connect (Watch 9)."""

    metric_type: str = Field(
        ...,
        pattern="^(heart_rate|spo2|steps|skin_temp|body_temp|glucose|blood_pressure_systolic|blood_pressure_diastolic)$",
    )
    value: float
    unit: str
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: str = "galaxy_watch_9"
    trend_arrow: str | None = None
    rate_of_change: float | None = None
    oxygen_interval: OxygenInterval | None = None

    @model_validator(mode="after")
    def _valid_oxygen_interval(self) -> "S26VitalBatchItem":
        bounds = self.oxygen_interval
        if bounds is not None and (
            self.metric_type != "spo2"
            or self.unit != "%"
            or not bounds.start <= self.recorded_at <= bounds.end
            or not bounds.minimum <= self.value <= bounds.maximum
        ):
            raise ValueError("Oxygen intervals require an SpO2 percentage within the time and value bounds")
        return self


class ManualWeighInRequest(BaseModel):
    """Payload for typing a weight from a bathroom scale."""

    weight: float = Field(..., gt=0.0, lt=800.0)
    unit: str = Field(default="lbs", pattern="^(lbs|kg)$")


class ScaleHexIngestRequest(BaseModel):
    """Hex-encoded manufacturer data from Ablegrid FI2016LB scale for direct ingestion."""

    manufacturer_hex: str
    device_mac: str = "AA:BB:CC:11:22:33"
    rssi_dbm: int = -72
    fitdays_body_fat_pct: float | None = None
    fitdays_muscle_mass_kg: float | None = None
    fitdays_water_pct: float | None = None


class GlucoseCurrentView(BaseModel):
    """Compact current glucose payload for the Plasma taskbar widget."""

    value_mg_dl: int
    value_mmol_l: float
    trend_arrow: str
    rate_of_change: float
    display: str
    recorded_at: datetime | None = None
    age_seconds: int | None = None
    stale: bool
    in_range: bool | None = None
    status_label: str
    tir_today_pct: int | None = None
    tir_24h_pct: int | None = None
    unit: str = "mg/dL"


class PurgeTelemetryRequest(BaseModel):
    """Payload for purging test telemetry data by UTC cutoff timestamp and/or source tag."""

    before_utc: datetime | None = None
    source_filter: str | None = None


def create_app(master_key_override: str | None = None) -> FastAPI:
    tunables = TunablesRegistry()
    seed_entries = [
        TunableEntry(
            key="app.version",
            category="system",
            value=__version__,
            value_type="string",
            description="Running Body Language application version",
        ),
        TunableEntry(
            key="ui.default_theme",
            category="ui",
            value="future-medicine",
            value_type="string",
            description="Default OKLCH theme",
        ),
        TunableEntry(
            key="auth.session_rolling_ttl_days",
            category="security",
            value=7,
            value_type="int",
            description="7-day rolling Passkey/OTP session window",
        ),
        TunableEntry(
            key="keys.expiry_warning_days",
            category="security",
            value=7,
            value_type="int",
            description="Days before key expiration to trigger top-right avatar alert badge",
        ),
        TunableEntry(
            key="ai.gemini_api_key",
            category="ai",
            value="",
            value_type="string",
            description="Write-only Gemini API key for the meal logger. The stored value is never displayed.",
        ),
        TunableEntry(
            key="vision.local_ollama_url",
            category="ai",
            value="http://127.0.0.1:11434",
            value_type="string",
            description="Local RTX 3090 Ollama endpoint",
        ),
        TunableEntry(
            key="vision.local_model_name",
            category="ai",
            value="qwen2.5vl:7b",
            value_type="string",
            description="Local RTX 3090 Vision model",
        ),
        TunableEntry(
            key="ble.adapter",
            category="ble",
            value="",
            value_type="string",
            description="BlueZ adapter name for the Ablegrid scanner. Empty uses the default controller, which on scott is the Realtek Bluetooth 5.4 dongle.",
        ),
        TunableEntry(
            key="ble.scale_enabled",
            category="ble",
            value=True,
            value_type="bool",
            description="Enable background Bleak BLE scanner for Ablegrid FI2016LB scale",
        ),
        TunableEntry(
            key="ble.scale_target_mac",
            category="ble",
            value="",
            value_type="string",
            description="Optional MAC address filter for Ablegrid FI2016LB scale",
        ),
        TunableEntry(
            key="ble.scale_rssi_min_dbm",
            category="ble",
            value=-90,
            value_type="int",
            description="Minimum BLE RSSI threshold (dBm) for Ablegrid scale advertisements",
        ),
        TunableEntry(
            key="ble.watch_enabled",
            category="ble",
            value=True,
            value_type="bool",
            description="Connect to the Galaxy Watch 9 and read the standard heart-rate service",
        ),
        TunableEntry(
            key="ble.watch_target_mac",
            category="ble",
            value="66:C3:D3:F6:B4:EA",
            value_type="string",
            description="Galaxy Watch 9 public address seen as Galaxy Watch9 (H0KF)",
        ),
        TunableEntry(
            key="dexcom.enabled",
            category="ingestion",
            value=True,
            value_type="bool",
            description="Poll Dexcom Share for the G7 glucose reading",
        ),
        TunableEntry(
            key="dexcom.poll_seconds",
            category="ingestion",
            value=300,
            value_type="int",
            description="Seconds between Dexcom Share polls",
        ),
        TunableEntry(
            key="profile.timezone",
            category="profile",
            value="America/New_York",
            value_type="string",
            description="Local timezone used for day boundaries such as the step counter",
        ),
        TunableEntry(
            key="dexcom.region",
            category="ingestion",
            value="us",
            value_type="string",
            description="Dexcom Share region: us, ous, or jp",
        ),
        TunableEntry(
            key="ble.scale_debounce_seconds",
            category="ble",
            value=30,
            value_type="int",
            description="Cooldown window in seconds after locking a stabilized scale weigh-in",
        ),
    ]
    seed_entries.extend(glucose_tunable_entries())
    seed_entries.extend(vital_tunable_entries())
    for seed in seed_entries:
        tunables.seed_in_memory(seed)

    ws_hub = ConnectionHub()
    passkey_service = PasskeyService()
    meal_router = TwoPassMealVisionRouter()
    meals_store: dict[UUID, MealAnalysisResult] = {}
    meal_conversations: dict[UUID, MealConversation] = {}
    geofences_store: list[GeofencePolygon] = [
        GeofencePolygon(
            label="Front Lawn",
            activity_hint="yard_work",
            vertices_lon_lat=[
                (-84.3890, 33.7500),
                (-84.3870, 33.7500),
                (-84.3870, 33.7480),
                (-84.3890, 33.7480),
            ],
        )
    ]

    dexcom_username: str | None = None
    dexcom_password: str | None = None
    google_client_id: str | None = None
    google_client_secret: str | None = None
    google_redirect_uri = "https://bodylanguage.blue-labs.org/auth/google/callback"
    gemini_api_key: str | None = None
    gemini_model = DEFAULT_GEMINI_MODEL
    fake_idp_enabled = False
    allowed_emails = parse_allowed_emails("david.ford@blue-labs.org,david@blue-labs.org")
    try:
        get_bootstrap_settings.cache_clear()
        settings = get_bootstrap_settings()
        effective_master_key = master_key_override or settings.master_key
        effective_database_url: str | None = settings.database_url
        dexcom_username = settings.dexcom_username
        dexcom_password = settings.dexcom_password
        google_client_id = settings.google_client_id
        google_client_secret = settings.google_client_secret
        google_redirect_uri = settings.google_redirect_uri
        gemini_api_key = settings.gemini_api_key
        gemini_model = settings.gemini_model or DEFAULT_GEMINI_MODEL
        fake_idp_enabled = bool(settings.fake_idp)
        allowed_emails = parse_allowed_emails(settings.auth_allowed_emails) or allowed_emails
        db_engine = build_async_engine(settings.database_url)
        session_factory = build_session_factory(db_engine)
    except Exception:
        effective_master_key = master_key_override or Fernet.generate_key().decode("utf-8")
        effective_database_url = None
        db_engine = None
        session_factory = None

    session_mgr = RollingSessionManager(effective_master_key)
    google_oauth = GoogleOAuthClient(
        client_id=google_client_id or "",
        client_secret=google_client_secret or "",
        redirect_uri=google_redirect_uri,
    )
    auth_enforced = google_oauth.configured or fake_idp_enabled
    oauth_cookie_secret = hashlib.sha256(effective_master_key.encode("utf-8")).digest()

    key_vault = KeyVaultManager(master_key=effective_master_key)
    repository = TelemetryRepository(session_factory=session_factory)

    def dexcom_credentials_for(profile_id: UUID) -> tuple[str, str] | None:
        username = key_vault.secret_for(profile_id, "dexcom", "username")
        password = key_vault.secret_for(profile_id, "dexcom", "password")
        if profile_id == DEFAULT_PROFILE_ID:
            username = username or dexcom_username
            password = password or dexcom_password
        if username and password:
            return username, password
        return None

    dexcom_fleet = DexcomShareFleet(
        repository=repository,
        hub=ws_hub,
        poll_seconds=int(tunables.get("dexcom.poll_seconds", 300)),
    )

    telemetry_bus = TelemetryBus()
    body_composition_subscriber = BodyCompositionSubscriber(repository, ws_hub)
    vital_subscriber = VitalSubscriber(repository, ws_hub)
    telemetry_bus.subscribe(body_composition_subscriber)
    telemetry_bus.subscribe(vital_subscriber)

    async def profile_id_for_scale_mac(device_mac: str) -> UUID:
        matched = await repository.find_user_id_by_scale_mac(device_mac)
        return matched or DEFAULT_PROFILE_ID

    async def profile_id_for_watch_mac(device_mac: str) -> UUID | None:
        return await repository.find_user_id_by_watch_mac(device_mac)

    async def refresh_dexcom_fleet() -> None:
        profile_ids = set(key_vault.user_ids_for_provider("dexcom"))
        if dexcom_credentials_for(DEFAULT_PROFILE_ID) is not None:
            profile_ids.add(DEFAULT_PROFILE_ID)
        dexcom_fleet.poll_seconds = int(tunables.get("dexcom.poll_seconds", 300))
        for profile_id in profile_ids:
            settings = await repository.load_device_settings(profile_id)
            enabled = settings.dexcom_enabled
            region = settings.dexcom_region
            if (
                profile_id == DEFAULT_PROFILE_ID
                and profile_id not in key_vault.user_ids_for_provider("dexcom")
            ):
                enabled = bool(tunables.get("dexcom.enabled", True))
                region = str(tunables.get("dexcom.region", region))

            def _credentials(bound_id: UUID = profile_id) -> tuple[str, str] | None:
                return dexcom_credentials_for(bound_id)

            await dexcom_fleet.upsert(
                profile_id,
                credentials=_credentials,
                region=normalize_dexcom_region(region),
                enabled=enabled and dexcom_credentials_for(profile_id) is not None,
            )

    async def _on_daemon_scale_reading(parsed: RawScaleBroadcast, raw_hex: str) -> None:
        profile_id = await profile_id_for_scale_mac(parsed.device_mac)
        await scale_source.emit_broadcast(parsed, raw_hex, profile_id=profile_id)

    scale_daemon = AblegridScaleScannerDaemon(
        on_stabilized_reading=_on_daemon_scale_reading,
        target_mac=str(tunables.get("ble.scale_target_mac", "")),
        min_rssi_dbm=int(tunables.get("ble.scale_rssi_min_dbm", -90)),
        debounce_seconds=float(tunables.get("ble.scale_debounce_seconds", 30)),
        adapter=str(tunables.get("ble.adapter", "")),
    )
    scale_source = AblegridScaleSource(
        daemon=scale_daemon,
        bus=telemetry_bus,
        profile_id=DEFAULT_PROFILE_ID,
    )
    watch_source = GalaxyWatchSource(
        daemon=scale_daemon,
        bus=telemetry_bus,
        profile_id=DEFAULT_PROFILE_ID,
        target_mac=str(tunables.get("ble.watch_target_mac", "66:C3:D3:F6:B4:EA")),
        enabled=bool(tunables.get("ble.watch_enabled", True)),
        profile_for_mac=profile_id_for_watch_mac,
    )
    scale_daemon.advertisement_listeners.append(watch_source.on_advertisement)

    async def _on_tunable_changed(entry: TunableEntry, old_value: Any, new_value: Any) -> None:
        if entry.key == "ble.scale_target_mac":
            scale_daemon.target_mac = str(new_value).strip().upper()
        elif entry.key == "ble.scale_rssi_min_dbm":
            scale_daemon.min_rssi_dbm = int(new_value)
        elif entry.key == "ble.scale_debounce_seconds":
            scale_daemon.debounce_seconds = float(new_value)
        elif entry.key == "ble.adapter":
            await scale_daemon.set_adapter(str(new_value))
        elif entry.key == "ble.watch_target_mac":
            watch_source.target_mac = str(new_value).strip().upper()
        elif entry.key == "ble.watch_enabled":
            watch_source.enabled = bool(new_value)
        elif entry.key in {"dexcom.enabled", "dexcom.poll_seconds", "dexcom.region"}:
            await refresh_dexcom_fleet()
        elif entry.key == "ble.scale_enabled":
            if new_value:
                await scale_source.start()
            else:
                await scale_source.stop()
        elif entry.key == "vision.local_ollama_url":
            meal_router.local_ollama_url = str(new_value).rstrip("/")
        elif entry.key == "vision.local_model_name":
            meal_router.local_model = str(new_value)
        elif entry.key == "keys.expiry_warning_days":
            statuses = key_vault.evaluate_user_keys(
                DEFAULT_PROFILE_ID, default_warn_days=int(new_value)
            )
            await ws_hub.push_key_expiry_alerts(DEFAULT_PROFILE_ID, statuses)

        public_new = entry.public_value() if is_secret_tunable(entry.key) else new_value
        public_old = None if is_secret_tunable(entry.key) else old_value
        await ws_hub.broadcast_to_profile(
            DEFAULT_PROFILE_ID,
            TelemetryPacket(
                event_type="tunable_updated",
                target_id=f"tunable-{entry.key}",
                value=public_new,
                extra={"key": entry.key, "old_value": public_old},
            ),
        )
        if entry.key == "app.version":
            await ws_hub.broadcast_to_profile(
                DEFAULT_PROFILE_ID,
                TelemetryPacket(
                    event_type="app_version_changed",
                    target_id="app-version",
                    value=str(new_value),
                    extra={
                        "old_version": str(old_value) if old_value is not None else None,
                        "new_version": str(new_value),
                    },
                ),
            )

    tunables.add_listener(_on_tunable_changed)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db_ok = await repository.verify_and_seed_default_user(
            tunables=tunables, app_version=__version__
        )
        if db_ok and effective_database_url:
            await tunables.start_pg_listener(effective_database_url)
        scale_daemon.target_mac = str(tunables.get("ble.scale_target_mac", "")).strip().upper()
        scale_daemon.min_rssi_dbm = int(tunables.get("ble.scale_rssi_min_dbm", -90))
        scale_daemon.debounce_seconds = float(tunables.get("ble.scale_debounce_seconds", 30))
        scale_daemon.adapter = str(tunables.get("ble.adapter", ""))
        watch_source.target_mac = str(tunables.get("ble.watch_target_mac", "")).strip().upper()
        watch_source.enabled = bool(tunables.get("ble.watch_enabled", True))
        for record in await repository.list_vault_credentials():
            key_vault.adopt(record)
        await refresh_dexcom_fleet()
        if tunables.get("ble.scale_enabled", True):
            await scale_source.start()
        async with httpx.AsyncClient(http2=True, timeout=12.0) as http_client:
            app.state.http_client = http_client
            app.state.tunables = tunables
            app.state.ws_hub = ws_hub
            app.state.passkey_service = passkey_service
            app.state.meal_router = meal_router
            app.state.meals_store = meals_store
            app.state.meal_conversations = meal_conversations
            app.state.gemini_api_key = gemini_api_key
            app.state.gemini_model = gemini_model
            app.state.geofences_store = geofences_store
            app.state.key_vault = key_vault
            app.state.repository = repository
            app.state.scale_daemon = scale_daemon
            app.state.session_manager = session_mgr
            app.state.google_oauth = google_oauth
            app.state.auth_enforced = auth_enforced
            app.state.fake_idp_enabled = fake_idp_enabled
            yield
        await tunables.stop_pg_listener()
        await dexcom_fleet.stop()
        await scale_source.stop()
        if db_engine is not None:
            await db_engine.dispose()

    app = FastAPI(
        title="Body Language",
        version=__version__,
        lifespan=lifespan,
    )

    app.state.http_client = None
    app.state.tunables = tunables
    app.state.ws_hub = ws_hub
    app.state.passkey_service = passkey_service
    app.state.meal_router = meal_router
    app.state.meals_store = meals_store
    app.state.meal_conversations = meal_conversations
    app.state.gemini_api_key = gemini_api_key
    app.state.gemini_model = gemini_model
    app.state.gemini_meals = None
    app.state.geofences_store = geofences_store
    app.state.key_vault = key_vault
    app.state.repository = repository
    app.state.scale_daemon = scale_daemon
    app.state.session_manager = session_mgr
    app.state.google_oauth = google_oauth
    app.state.auth_enforced = auth_enforced
    app.state.fake_idp_enabled = fake_idp_enabled
    app.state.auth_allowed_emails = allowed_emails
    app.state.oauth_cookie_secret = oauth_cookie_secret

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    @app.middleware("http")
    async def enforce_google_session(request: Request, call_next):
        if not app.state.auth_enforced or is_public_http_request(request.url.path, request.method):
            return await call_next(request)
        claims = read_session_claims(request.cookies, app.state.session_manager)
        if claims is None:
            bearer = read_bearer_token(request.headers.get("authorization"))
            if bearer:
                pat = await app.state.repository.authenticate_personal_access_token(bearer)
                if pat is not None and pat_allows_request(
                    request.url.path, request.method, pat.scopes
                ):
                    request.state.pat = pat
                    await app.state.repository.touch_personal_access_token(pat.id)
                    return await call_next(request)
        if claims is None:
            if wants_html_response(request):
                next_path = request.url.path
                if request.url.query:
                    next_path = f"{next_path}?{request.url.query}"
                return RedirectResponse(
                    url=f"/login?next={quote(next_path, safe='/')}",
                    status_code=303,
                )
            return JSONResponse({"detail": "Authentication required"}, status_code=401)
        request.state.session = claims
        ttl_days = int(app.state.tunables.get("auth.session_rolling_ttl_days", 7))
        token = request.cookies.get(RollingSessionManager.COOKIE_NAME, "")
        new_token, _, rolled = app.state.session_manager.refresh_if_needed(token, ttl_days=ttl_days)
        response = await call_next(request)
        if rolled:
            apply_session_cookie(response, new_token, ttl_days, request_is_https(request))
        return response

    async def resolve_google_user(identity_email: str, google_sub: str):
        user = await app.state.repository.find_user_by_google_sub(google_sub)
        if user is not None:
            return user
        user = await app.state.repository.find_user_by_email(identity_email)
        if user is not None:
            return user
        if identity_email in app.state.auth_allowed_emails:
            return await app.state.repository.find_user_by_email(DEFAULT_OWNER_EMAIL)
        return None

    async def current_glucose_chart(
        moment: datetime | None = None,
        profile_id: UUID = DEFAULT_PROFILE_ID,
        subject: ChartSubject | None = None,
        chart_hours: int | None = None,
        interval_minutes: int | None = None,
    ) -> GlucoseChartView:
        moment = moment or datetime.now(UTC)
        settings = settings_from_tunables(app.state.tunables)
        hours = chart_hours if chart_hours is not None else settings.chart_hours
        horizon = max(hours, 24)
        since = moment - timedelta(hours=horizon, minutes=settings.postprandial_window_minutes)
        timezone_name = await timezone_for_profile(profile_id)
        window_start = moment - timedelta(hours=hours)
        meal_since = min(since, meal_history_since(window_start, timezone_name))
        raw_samples = await app.state.repository.load_glucose_samples(profile_id, since)
        stored_meals = await app.state.repository.load_chart_meals(profile_id, meal_since)
        snap = app.state.repository.snapshot
        birth_date = subject.birth_date if subject is not None else snap.birth_date
        glycemic_status = subject.glycemic_status if subject is not None else snap.glycemic_status
        return build_glucose_chart(
            samples=[
                GlucoseSample(recorded_at=recorded_at, value_mg_dl=value)
                for recorded_at, value in raw_samples
            ],
            meal_times=[meal.recorded_at for meal in stored_meals],
            meals=[
                chart_meal_from_record(
                    meal_id=meal.meal_id,
                    recorded_at=meal.recorded_at,
                    has_image=meal.has_image,
                    classification=meal.classification,
                    consumed_ratio=meal.consumed_ratio,
                    base_calories=meal.base_calories,
                    base_carbs_g=meal.base_carbs_g,
                    base_protein_g=meal.base_protein_g,
                    base_fat_g=meal.base_fat_g,
                    items_breakdown=meal.items_breakdown,
                    notes=meal.notes,
                    glycemic_guidance=meal.glycemic_guidance,
                )
                for meal in stored_meals
            ],
            birth_date=birth_date,
            glycemic_status=glycemic_status,
            timezone_name=timezone_name,
            settings=settings,
            now=moment,
            chart_hours=chart_hours,
            sample_interval_minutes=interval_minutes,
        )

    async def current_vital_charts(
        moment: datetime | None = None,
        profile_id: UUID = DEFAULT_PROFILE_ID,
        subject: ChartSubject | None = None,
        window: timedelta | None = None,
        interval_minutes: int | None = None,
        window_label: str | None = None,
    ) -> VitalChartsView:
        moment = moment or datetime.now(UTC)
        settings = vital_settings_from_tunables(app.state.tunables)
        if window is None:
            vital_since = moment - timedelta(hours=max(settings.chart_hours, 24))
            fat_since = moment - timedelta(days=settings.body_fat_chart_days)
            bp_since = moment - timedelta(days=settings.bp_chart_days)
            spo2_since = moment - timedelta(days=30)
        else:
            vital_since = moment - window
            fat_since = vital_since
            bp_since = vital_since
            spo2_since = vital_since
        timezone_name = await timezone_for_profile(profile_id)
        step_since = step_history_since(
            vital_since,
            settings.heart_rate_lookback_minutes,
            timezone_name,
        )
        heart_rows = await app.state.repository.load_vital_samples(
            profile_id, "heart_rate", vital_since
        )
        step_rows = await app.state.repository.load_sourced_vital_samples(profile_id, "steps", step_since)
        spo2_rows = await app.state.repository.load_oxygen_samples(profile_id, spo2_since)
        bp_systolic_rows = await app.state.repository.load_vital_samples(
            profile_id, "blood_pressure_systolic", bp_since
        )
        bp_diastolic_rows = await app.state.repository.load_vital_samples(
            profile_id, "blood_pressure_diastolic", bp_since
        )
        fat_rows = await app.state.repository.load_body_fat_samples(profile_id, fat_since)
        context_rows = await app.state.repository.load_context_samples(profile_id, step_since)
        snap = app.state.repository.snapshot
        birth_date = subject.birth_date if subject is not None else snap.birth_date
        biological_sex = subject.biological_sex if subject is not None else snap.biological_sex
        return build_vital_charts(
            heart_rate=[TimedSample(recorded_at=when, value=value) for when, value in heart_rows],
            spo2=[
                TimedSample(recorded_at=when, value=value, oxygen_interval=bounds)
                for when, value, bounds in spo2_rows
            ],
            blood_pressure_systolic=[
                TimedSample(recorded_at=when, value=value) for when, value in bp_systolic_rows
            ],
            blood_pressure_diastolic=[
                TimedSample(recorded_at=when, value=value) for when, value in bp_diastolic_rows
            ],
            body_fat=[TimedSample(recorded_at=when, value=value) for when, value in fat_rows],
            steps=[TimedSample(recorded_at=when, value=value, source=source) for when, value, source in step_rows],
            context=[
                ContextSample(recorded_at=when, posture=posture) for when, posture in context_rows
            ],
            birth_date=birth_date,
            biological_sex=biological_sex,
            timezone_name=timezone_name,
            settings=settings,
            now=moment,
            window=window,
            sample_interval_minutes=interval_minutes,
            window_label=window_label,
        )

    def actor_user_id(request: Request) -> UUID:
        claims = getattr(request.state, "session", None)
        if claims is not None:
            return claims.user_id
        pat = getattr(request.state, "pat", None)
        if pat is not None:
            return pat.user_id
        return DEFAULT_PROFILE_ID

    async def resolve_view_profile_id(request: Request) -> UUID:
        actor_id = actor_user_id(request)
        requested = request.query_params.get("profile") or request.cookies.get(VIEW_PROFILE_COOKIE)
        if not requested:
            return actor_id
        try:
            profile_id = UUID(str(requested))
        except ValueError:
            return actor_id
        if await app.state.repository.can_view_profile(actor_id, profile_id):
            return profile_id
        return actor_id

    async def default_chart_subject(request: Request | None = None) -> ChartSubject:
        actor_id = actor_user_id(request) if request is not None else DEFAULT_PROFILE_ID
        view_id = await resolve_view_profile_id(request) if request is not None else actor_id
        subject = await app.state.repository.resolve_chart_subject(str(view_id), actor_id)
        if subject is None:
            subject = await app.state.repository.resolve_chart_subject(None, actor_id)
        if subject is None:
            raise HTTPException(status_code=404, detail="No chart subject is available")
        return subject

    async def resolve_chart_subject_or_404(
        token: str | None, request: Request | None = None
    ) -> ChartSubject:
        actor_id = actor_user_id(request) if request is not None else DEFAULT_PROFILE_ID
        subject = await app.state.repository.resolve_chart_subject(token, actor_id)
        if subject is None:
            raise HTTPException(status_code=404, detail="Unknown chart subject")
        if not await app.state.repository.can_view_profile(actor_id, subject.id):
            raise HTTPException(status_code=404, detail="Unknown chart subject")
        return subject

    async def build_chart_explore(
        chart_id: ChartId,
        query: ChartQuery,
        subject: ChartSubject,
        actor_id: UUID | None = None,
    ) -> ChartExploreView:
        spec = CHARTS[chart_id]
        window = period_window(query.period)
        interval = sample_interval_minutes(query.period, sparse=spec.sparse)
        subjects = await app.state.repository.list_chart_subjects(actor_id)
        moment = datetime.now(UTC)
        if spec.kind == "glucose":
            chart = await current_glucose_chart(
                moment,
                profile_id=subject.id,
                subject=subject,
                chart_hours=period_hours(query.period),
                interval_minutes=interval,
            )
            view = explore_view(
                query=query,
                subject=subject,
                subjects=subjects,
                glucose_chart=chart,
            )
        else:
            charts = await current_vital_charts(
                moment,
                profile_id=subject.id,
                subject=subject,
                window=window,
                interval_minutes=interval,
                window_label=PERIOD_LABELS[query.period],
            )
            selected = {
                "heart-rate": charts.heart_rate,
                "spo2": charts.spo2,
                "blood-pressure": charts.blood_pressure,
                "body-fat": charts.body_fat,
            }[chart_id]
            view = explore_view(
                query=query,
                subject=subject,
                subjects=subjects,
                range_chart=selected,
            )
        canonical = query.model_copy(update={"subject": subject.slug})
        return view.model_copy(update={"query": canonical, "share_path": share_path(canonical)})

    @app.get("/privacy/delete", response_class=HTMLResponse)
    async def privacy_delete_page(request: Request) -> Response:
        response = templates.TemplateResponse(
            request=request,
            name="privacy_delete.html.j2",
            context={
                "theme_name": app.state.tunables.get("ui.default_theme", "future-medicine"),
                "color_scheme_mode": "device",
            },
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/privacy", response_class=HTMLResponse)
    async def privacy_page(request: Request) -> Response:
        response = templates.TemplateResponse(
            request=request,
            name="privacy.html.j2",
            context={
                "theme_name": app.state.tunables.get("ui.default_theme", "future-medicine"),
                "color_scheme_mode": "device",
            },
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request, next: str = "/", error: str | None = None) -> Response:
        if app.state.auth_enforced:
            claims = read_session_claims(request.cookies, app.state.session_manager)
            if claims is not None:
                return RedirectResponse(url=safe_local_next_path(next), status_code=303)
        error_messages = {
            "denied": "That Google account is not allowed to open this HUD.",
            "oauth": "Google sign-in failed. Try again.",
            "unverified": "Google did not verify that email address.",
            "config": "Google sign-in is not configured on this server.",
            "dev": "That local test account is not available.",
        }
        fake_ready = fake_idp_request_allowed(app.state.fake_idp_enabled, request.url.hostname)
        response = templates.TemplateResponse(
            request=request,
            name="login.html.j2",
            context={
                "theme_name": app.state.tunables.get("ui.default_theme", "future-medicine"),
                "color_scheme_mode": "device",
                "google_ready": app.state.google_oauth.configured,
                "fake_idp_ready": fake_ready,
                "fake_idp_accounts": FAKE_IDP_ACCOUNTS if fake_ready else (),
                "next_path": safe_local_next_path(next),
                "error": error_messages.get(error or "", error),
            },
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/logout")
    async def logout(request: Request) -> Response:
        response = RedirectResponse(url="/login", status_code=303)
        clear_session_cookie(response, request_is_https(request))
        return response

    @app.get("/auth/google/start")
    async def google_oauth_start(request: Request, next: str = "/") -> Response:
        if not app.state.google_oauth.configured:
            return RedirectResponse(url="/login?error=config", status_code=303)
        verifier, challenge = app.state.google_oauth.create_pkce_pair()
        oauth_state = new_oauth_state(next, verifier)
        response = RedirectResponse(
            url=app.state.google_oauth.authorization_url(oauth_state.state, challenge),
            status_code=303,
        )
        response.set_cookie(
            key=OAUTH_STATE_COOKIE,
            value=encode_oauth_state(app.state.oauth_cookie_secret, oauth_state),
            max_age=600,
            httponly=True,
            secure=request_is_https(request),
            samesite="lax",
            path="/",
        )
        return response

    @app.get("/auth/google/callback")
    async def google_oauth_callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
    ) -> Response:
        if error or not code or not state:
            return RedirectResponse(url="/login?error=oauth", status_code=303)
        raw_state = request.cookies.get(OAUTH_STATE_COOKIE)
        if not raw_state:
            return RedirectResponse(url="/login?error=oauth", status_code=303)
        try:
            oauth_state = decode_oauth_state(app.state.oauth_cookie_secret, raw_state)
        except ValueError:
            return RedirectResponse(url="/login?error=oauth", status_code=303)
        if oauth_state.state != state:
            return RedirectResponse(url="/login?error=oauth", status_code=303)
        http_client = app.state.http_client
        if http_client is None:
            return RedirectResponse(url="/login?error=oauth", status_code=303)
        try:
            identity = await app.state.google_oauth.exchange_code(
                http_client, code, oauth_state.code_verifier
            )
        except Exception:
            return RedirectResponse(url="/login?error=oauth", status_code=303)
        if not identity.email_verified:
            return RedirectResponse(url="/login?error=unverified", status_code=303)
        user = await resolve_google_user(identity.email, identity.sub)
        if user is None:
            return RedirectResponse(url="/login?error=denied", status_code=303)
        if user.google_sub and user.google_sub != identity.sub:
            return RedirectResponse(url="/login?error=denied", status_code=303)
        bound = await app.state.repository.bind_google_identity(
            user_id=user.id,
            google_sub=identity.sub,
            email=user.email,
            display_name=user.display_name or identity.display_name,
            avatar_url=identity.avatar_url,
        )
        signed_in = bound or user
        ttl_days = int(app.state.tunables.get("auth.session_rolling_ttl_days", 7))
        token, _claims = app.state.session_manager.issue_token(
            user_id=signed_in.id,
            email=signed_in.email,
            display_name=signed_in.display_name,
            auth_method="google_oauth2",
            is_app_owner=signed_in.is_app_owner,
            ttl_days=ttl_days,
        )
        response = RedirectResponse(
            url=safe_local_next_path(oauth_state.next_path), status_code=303
        )
        apply_session_cookie(response, token, ttl_days, request_is_https(request))
        response.delete_cookie(OAUTH_STATE_COOKIE, path="/")
        return response

    @app.post("/auth/dev/login")
    async def fake_idp_login(
        request: Request,
        email: str = Form(...),
        next: str = Form(default="/"),
    ) -> Response:
        if not fake_idp_request_allowed(app.state.fake_idp_enabled, request.url.hostname):
            return RedirectResponse(url="/login?error=dev", status_code=303)
        account = fake_idp_account(email)
        if account is None:
            return RedirectResponse(url="/login?error=dev", status_code=303)
        user = await app.state.repository.find_user_by_email(account.email)
        if user is None:
            if account.is_app_owner:
                user = await app.state.repository.find_user_by_email(DEFAULT_OWNER_EMAIL)
            else:
                user = await app.state.repository.ensure_user_by_email(
                    account.email, account.display_name
                )
        if user is None:
            return RedirectResponse(url="/login?error=dev", status_code=303)
        ttl_days = int(app.state.tunables.get("auth.session_rolling_ttl_days", 7))
        token, _claims = app.state.session_manager.issue_token(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            auth_method="dev_idp",
            is_app_owner=user.is_app_owner,
            ttl_days=ttl_days,
        )
        next_path = safe_local_next_path(next)
        response = RedirectResponse(url=next_path, status_code=303)
        apply_session_cookie(response, token, ttl_days, request_is_https(request))
        return response

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> Response:
        default_theme = app.state.tunables.get("ui.default_theme", "future-medicine")
        current_version = str(app.state.tunables.get("app.version", __version__))
        actor_id = actor_user_id(request)
        view_profile_id = await resolve_view_profile_id(request)
        statuses = app.state.key_vault.evaluate_user_keys(actor_id)
        expiring_count = sum(1 for s in statuses if s.state != "valid")
        snap = await app.state.repository.load_hud_snapshot(view_profile_id)
        local_tz = await timezone_for_profile(view_profile_id)
        chart_moment = datetime.now(UTC)
        chart_subject = await default_chart_subject(request)
        glucose_chart = await current_glucose_chart(
            chart_moment, profile_id=view_profile_id, subject=chart_subject
        )
        vital_charts = await current_vital_charts(
            chart_moment, profile_id=view_profile_id, subject=chart_subject
        )
        session_claims = getattr(request.state, "session", None)
        session_user = None
        if session_claims is not None:
            session_user = await app.state.repository.find_user_by_id(session_claims.user_id)
        elif not app.state.auth_enforced:
            session_user = await app.state.repository.find_user_by_id(DEFAULT_PROFILE_ID)
        view_profiles = await app.state.repository.list_viewable_profiles(actor_id)
        account_user = session_user
        account_snap = await app.state.repository.load_hud_snapshot(actor_id)
        response = templates.TemplateResponse(
            request=request,
            name="dashboard.html.j2",
            context={
                "app_version": current_version,
                "theme_name": default_theme,
                "color_scheme_mode": "device",
                "user_display_name": (
                    session_claims.display_name
                    if session_claims is not None
                    else chart_subject.display_name
                ),
                "user_email": (
                    session_claims.email
                    if session_claims is not None
                    else (account_user.email if account_user else "")
                ),
                "user_avatar_url": session_user.avatar_url if session_user is not None else None,
                "user_id": str(actor_id),
                "view_profile_id": str(view_profile_id),
                "view_profiles": [profile.model_dump(mode="json") for profile in view_profiles],
                "chart_subject": chart_subject.slug,
                "chart_links": {
                    chart_id: dashboard_chart_path(chart_id, chart_subject.slug)
                    for chart_id in CHARTS
                },
                "nav_current": "hud",
                "expiring_keys_count": expiring_count,
                "initial_glucose": snap.glucose_display,
                "initial_hr": snap.watch_hr_display,
                "initial_spo2": snap.watch_spo2_display,
                "initial_steps": snap.steps_today(local_tz),
                "initial_bp": snap.watch_bp_display,
                "initial_weight": snap.scale_weight_display,
                "initial_bf": snap.scale_bf_display,
                "initial_bmr": snap.scale_bmr_display,
                "initial_height": snap.height_display(),
                "initial_bmi": snap.bmi_display(),
                "initial_posture": snap.posture_display,
                "user_biological_sex": account_snap.biological_sex,
                "user_height_cm": account_snap.height_cm,
                "twin_biological_sex": snap.biological_sex,
                "twin_height_cm": snap.height_cm,
                "user_birth_date": account_snap.birth_date.isoformat(),
                "user_glycemic_status": account_snap.glycemic_status,
                "user_meal_memory_days": account_snap.meal_memory_days,
                "user_nutrition_standard": account_snap.nutrition_standard,
                "glucose_chart": glucose_chart.model_dump(mode="json"),
                "glucose_chart_json": chart_json(glucose_chart),
                "vital_charts": vital_charts.model_dump(mode="json"),
                "heart_rate_chart_json": embed_json(vital_charts.heart_rate),
                "spo2_chart_json": embed_json(vital_charts.spo2),
                "blood_pressure_chart_json": embed_json(vital_charts.blood_pressure),
                "body_fat_chart_json": embed_json(vital_charts.body_fat),
                "initial_weight_kg": snap.scale_weight_kg,
                "initial_bf_pct": snap.scale_bf_pct,
                "initial_visceral_fat": snap.scale_visceral_fat,
                "initial_muscle_mass_kg": snap.scale_muscle_mass_kg,
                "initial_glucose_mg_dl": snap.glucose_mg_dl,
                "initial_glucose_roc": snap.glucose_rate_of_change,
                "initial_hr_bpm": snap.watch_hr_bpm,
                "tunables_list": app.state.tunables.all_entries(),
                "is_app_owner": (
                    bool(session_claims.is_app_owner)
                    if session_claims is not None
                    else not app.state.auth_enforced
                ),
            },
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/v1/health")
    async def health_check() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": str(app.state.tunables.get("app.version", __version__)),
            "http2_enabled": True,
            "db_connected": app.state.repository.db_available,
            "tunables_listener": app.state.tunables.listener_status,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }

    @app.get("/api/v1/glucose/chart")
    async def get_glucose_chart(request: Request) -> GlucoseChartView:
        view_profile_id = await resolve_view_profile_id(request)
        subject = await default_chart_subject(request)
        return await current_glucose_chart(profile_id=view_profile_id, subject=subject)

    def session_user_id(request: Request) -> UUID:
        claims = getattr(request.state, "session", None)
        if claims is not None:
            return claims.user_id
        if not app.state.auth_enforced:
            return DEFAULT_PROFILE_ID
        raise HTTPException(status_code=401, detail="Authentication required")

    async def timezone_for_profile(profile_id: UUID) -> str:
        settings = await app.state.repository.load_device_settings(profile_id)
        if settings.timezone:
            return settings.timezone
        return str(app.state.tunables.get("profile.timezone", "America/New_York"))

    async def ingest_profile_id(request: Request) -> UUID:
        bearer = read_bearer_token(request.headers.get("authorization"))
        if bearer:
            pat = await app.state.repository.authenticate_personal_access_token(bearer)
            if pat is None or INGEST_WRITE_SCOPE not in pat.scopes:
                raise HTTPException(status_code=401, detail="Device ingest token required")
            await app.state.repository.touch_personal_access_token(pat.id)
            return pat.user_id
        claims = getattr(request.state, "session", None)
        if claims is None:
            claims = read_session_claims(request.cookies, app.state.session_manager)
        if claims is not None:
            return claims.user_id
        if not app.state.auth_enforced:
            return DEFAULT_PROFILE_ID
        raise HTTPException(status_code=401, detail="Device ingest token required")

    def require_app_owner(request: Request) -> None:
        if not app.state.auth_enforced:
            return
        claims = getattr(request.state, "session", None)
        if claims is None or not claims.is_app_owner:
            raise HTTPException(status_code=403, detail="Only the app owner can do this")

    def request_profile_id(request: Request) -> UUID:
        claims = getattr(request.state, "session", None)
        if claims is not None:
            return claims.user_id
        pat = getattr(request.state, "pat", None)
        if pat is not None:
            return pat.user_id
        return DEFAULT_PROFILE_ID

    @app.get("/api/v1/glucose/current")
    async def get_glucose_current(request: Request) -> GlucoseCurrentView:
        view_profile_id = await resolve_view_profile_id(request)
        snap = await app.state.repository.load_hud_snapshot(view_profile_id)
        subject = await default_chart_subject(request)
        chart = await current_glucose_chart(profile_id=view_profile_id, subject=subject)
        recorded = snap.glucose_recorded_at
        age_seconds = None
        stale = True
        if recorded is not None:
            age_seconds = max(0, int((datetime.now(UTC) - recorded).total_seconds()))
            stale = age_seconds > 15 * 60
        trend_arrow = "→"
        display_parts = snap.glucose_display.rsplit(" ", 1)
        if len(display_parts) == 2:
            trend_arrow = display_parts[1]
        last_dot = chart.dots[-1] if chart.dots else None
        return GlucoseCurrentView(
            value_mg_dl=snap.glucose_mg_dl,
            value_mmol_l=float(convert_glucose(snap.glucose_mg_dl, "mmol/L")),
            trend_arrow=trend_arrow,
            rate_of_change=snap.glucose_rate_of_change,
            display=snap.glucose_display,
            recorded_at=recorded,
            age_seconds=age_seconds,
            stale=stale,
            in_range=last_dot.in_range if last_dot is not None else None,
            status_label=chart.status_label,
            tir_today_pct=chart.tir_today_pct,
            tir_24h_pct=chart.tir_24h_pct,
        )

    @app.get("/api/v1/vitals/charts")
    async def get_vital_charts(request: Request) -> VitalChartsView:
        view_profile_id = await resolve_view_profile_id(request)
        subject = await default_chart_subject(request)
        return await current_vital_charts(profile_id=view_profile_id, subject=subject)

    async def chart_query_from_request(
        request: Request,
        chart_id: str,
        subject: str | None,
        period: str | None,
        range_filter: str | None,
        context: str | None,
        sort: str | None,
    ) -> tuple[ChartId, ChartQuery, ChartSubject]:
        parsed_id = parse_chart_id(chart_id)
        if parsed_id is None:
            raise HTTPException(status_code=404, detail="Unknown chart")
        if not subject:
            subject = str(await resolve_view_profile_id(request))
        resolved = await resolve_chart_subject_or_404(subject, request)
        query = parse_chart_query(
            parsed_id,
            subject=resolved.slug,
            period=period,
            range_filter=range_filter,
            context=context,
            sort=sort,
            default_subject=resolved.slug,
        )
        return parsed_id, query, resolved

    @app.get("/charts/{chart_id}", response_class=HTMLResponse)
    async def chart_detail_page(
        request: Request,
        chart_id: str,
        subject: str | None = None,
        period: str | None = None,
        range_filter: str | None = Query(default=None, alias="range"),
        context: str | None = None,
        sort: str | None = None,
    ) -> Response:
        parsed_id, query, resolved = await chart_query_from_request(
            request, chart_id, subject, period, range_filter, context, sort
        )
        actor_id = actor_user_id(request)
        explore = await build_chart_explore(parsed_id, query, resolved, actor_id)
        default_theme = app.state.tunables.get("ui.default_theme", "future-medicine")
        current_version = str(app.state.tunables.get("app.version", __version__))
        statuses = app.state.key_vault.evaluate_user_keys(actor_id)
        expiring_count = sum(1 for s in statuses if s.state != "valid")
        account_snap = await app.state.repository.load_hud_snapshot(actor_id)
        if explore.glucose_chart is not None:
            embedded_chart = chart_json(explore.glucose_chart)
        elif explore.range_chart is not None:
            embedded_chart = embed_json(explore.range_chart)
        else:
            embedded_chart = "{}"
        chart_viewer = None
        if getattr(request.state, "session", None) is not None:
            chart_viewer = await app.state.repository.find_user_by_id(request.state.session.user_id)
        elif not app.state.auth_enforced:
            chart_viewer = await app.state.repository.find_user_by_id(DEFAULT_PROFILE_ID)
        chart_viewer_avatar = chart_viewer.avatar_url if chart_viewer is not None else None
        response = templates.TemplateResponse(
            request=request,
            name="chart_detail.html.j2",
            context={
                "app_version": current_version,
                "theme_name": default_theme,
                "color_scheme_mode": "device",
                "user_display_name": (
                    request.state.session.display_name
                    if getattr(request.state, "session", None) is not None
                    else resolved.display_name
                ),
                "user_avatar_url": chart_viewer_avatar,
                "user_id": str(actor_id),
                "user_email": (
                    request.state.session.email
                    if getattr(request.state, "session", None) is not None
                    else ""
                ),
                "view_profile_id": str(resolved.id),
                "view_profiles": [
                    profile.model_dump(mode="json")
                    for profile in await app.state.repository.list_viewable_profiles(actor_id)
                ],
                "expiring_keys_count": expiring_count,
                "nav_current": "chart",
                "user_biological_sex": account_snap.biological_sex,
                "user_height_cm": account_snap.height_cm,
                "user_birth_date": account_snap.birth_date.isoformat(),
                "user_glycemic_status": account_snap.glycemic_status,
                "user_meal_memory_days": account_snap.meal_memory_days,
                "user_nutrition_standard": account_snap.nutrition_standard,
                "explore": explore.model_dump(mode="json"),
                "explore_json": explore.model_dump_json().replace("<", "\\u003c"),
                "chart_embed_json": embedded_chart,
            },
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/setup", response_class=HTMLResponse)
    async def setup_page(request: Request) -> Response:
        actor_id = actor_user_id(request)
        default_theme = app.state.tunables.get("ui.default_theme", "future-medicine")
        current_version = str(app.state.tunables.get("app.version", __version__))
        statuses = app.state.key_vault.evaluate_user_keys(actor_id)
        session_claims = getattr(request.state, "session", None)
        session_user = None
        if session_claims is not None:
            session_user = await app.state.repository.find_user_by_id(session_claims.user_id)
        elif not app.state.auth_enforced:
            session_user = await app.state.repository.find_user_by_id(DEFAULT_PROFILE_ID)
        account_snap = await app.state.repository.load_hud_snapshot(actor_id)
        response = templates.TemplateResponse(
            request=request,
            name="setup.html.j2",
            context={
                "app_version": current_version,
                "theme_name": default_theme,
                "color_scheme_mode": "device",
                "user_display_name": (
                    session_claims.display_name
                    if session_claims is not None
                    else (session_user.display_name if session_user is not None else "Operator")
                ),
                "user_email": (
                    session_claims.email
                    if session_claims is not None
                    else (session_user.email if session_user is not None else "")
                ),
                "user_avatar_url": session_user.avatar_url if session_user is not None else None,
                "user_id": str(actor_id),
                "view_profile_id": str(actor_id),
                "view_profiles": [
                    profile.model_dump(mode="json")
                    for profile in await app.state.repository.list_viewable_profiles(actor_id)
                ],
                "expiring_keys_count": sum(1 for s in statuses if s.state != "valid"),
                "nav_current": "setup",
                "user_biological_sex": account_snap.biological_sex,
                "user_height_cm": account_snap.height_cm,
                "user_birth_date": account_snap.birth_date.isoformat(),
                "user_glycemic_status": account_snap.glycemic_status,
                "user_meal_memory_days": account_snap.meal_memory_days,
                "user_nutrition_standard": account_snap.nutrition_standard,
            },
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/v1/charts/{chart_id}")
    async def get_chart_explore(
        request: Request,
        chart_id: str,
        subject: str | None = None,
        period: str | None = None,
        range_filter: str | None = Query(default=None, alias="range"),
        context: str | None = None,
        sort: str | None = None,
    ) -> ChartExploreView:
        parsed_id, query, resolved = await chart_query_from_request(
            request, chart_id, subject, period, range_filter, context, sort
        )
        return await build_chart_explore(parsed_id, query, resolved, actor_user_id(request))

    @app.get("/api/v1/profile/tokens")
    async def list_personal_access_tokens(request: Request) -> dict[str, Any]:
        user_id = session_user_id(request)
        records = await app.state.repository.list_personal_access_tokens(user_id)
        return {
            "tokens": [
                {
                    "id": str(record.id),
                    "label": record.label,
                    "token_prefix": record.token_prefix,
                    "scopes": list(record.scopes),
                    "created_at": record.created_at.isoformat(),
                    "last_used_at": (
                        record.last_used_at.isoformat() if record.last_used_at else None
                    ),
                }
                for record in records
            ]
        }

    @app.post("/api/v1/profile/tokens")
    async def create_personal_access_token(
        request: Request, payload: PersonalAccessTokenCreate
    ) -> dict[str, Any]:
        user_id = session_user_id(request)
        issued = await app.state.repository.create_personal_access_token(
            user_id, payload.label, payload.scopes
        )
        record = issued.record
        return {
            "id": str(record.id),
            "label": record.label,
            "token": issued.token,
            "token_prefix": record.token_prefix,
            "scopes": list(record.scopes),
            "created_at": record.created_at.isoformat(),
        }

    @app.post("/api/v1/profile/tokens/{token_id}/revoke")
    async def revoke_personal_access_token(request: Request, token_id: UUID) -> dict[str, Any]:
        user_id = session_user_id(request)
        revoked = await app.state.repository.revoke_personal_access_token(user_id, token_id)
        if not revoked:
            raise HTTPException(status_code=404, detail="Token not found")
        return {"revoked": True, "id": str(token_id)}

    @app.get("/api/v1/profile/shares")
    async def list_profile_shares(request: Request) -> dict[str, Any]:
        user_id = session_user_id(request)
        outgoing = await app.state.repository.list_outgoing_shares(user_id)
        incoming = await app.state.repository.list_incoming_shares(user_id)
        return {
            "outgoing": [
                {
                    "id": str(record.id),
                    "email": record.viewer_email,
                    "display_name": record.viewer_display_name,
                    "signed_in": record.viewer_signed_in,
                    "created_at": record.created_at.isoformat(),
                }
                for record in outgoing
            ],
            "incoming": [
                {
                    "id": str(record.id),
                    "profile_id": str(record.owner_user_id),
                    "email": record.owner_email,
                    "display_name": record.owner_display_name,
                    "created_at": record.created_at.isoformat(),
                }
                for record in incoming
            ],
        }

    @app.post("/api/v1/profile/shares")
    async def create_profile_share(request: Request, payload: ProfileShareCreate) -> dict[str, Any]:
        user_id = session_user_id(request)
        email = payload.email.strip().lower()
        if "@" not in email:
            raise HTTPException(status_code=400, detail="A valid email is required")
        try:
            record = await app.state.repository.create_profile_share(
                user_id, email, payload.display_name
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "id": str(record.id),
            "email": record.viewer_email,
            "display_name": record.viewer_display_name,
            "signed_in": record.viewer_signed_in,
            "created_at": record.created_at.isoformat(),
        }

    @app.post("/api/v1/profile/shares/{share_id}/revoke")
    async def revoke_profile_share(request: Request, share_id: UUID) -> dict[str, Any]:
        user_id = session_user_id(request)
        revoked = await app.state.repository.revoke_profile_share(user_id, share_id)
        if not revoked:
            raise HTTPException(status_code=404, detail="Share not found")
        return {"revoked": True, "id": str(share_id)}

    @app.post("/api/v1/profile/view")
    async def update_view_profile(request: Request, payload: ProfileViewUpdate) -> Response:
        user_id = session_user_id(request)
        if not await app.state.repository.can_view_profile(user_id, payload.profile_id):
            raise HTTPException(status_code=403, detail="That profile is not shared with you")
        response = JSONResponse(
            {
                "view_profile_id": str(payload.profile_id),
                "updated_at_utc": datetime.now(UTC).isoformat(),
            }
        )
        response.set_cookie(
            key=VIEW_PROFILE_COOKIE,
            value=str(payload.profile_id),
            max_age=7 * 86400,
            httponly=False,
            secure=request_is_https(request),
            samesite="lax",
            path="/",
        )
        return response

    @app.post("/api/v1/profile/preferences")
    async def update_preferences(
        request: Request, payload: ProfilePreferencesUpdate
    ) -> dict[str, Any]:
        profile_changed = any(
            (
                payload.biological_sex is not None,
                payload.height_cm is not None,
                payload.birth_date is not None,
                payload.glycemic_status is not None,
                payload.meal_memory_days is not None,
                payload.nutrition_standard is not None,
            )
        )
        if profile_changed:
            actor_id = session_user_id(request)
            await app.state.repository.update_user_biometrics(
                actor_id,
                biological_sex=payload.biological_sex,
                height_cm=payload.height_cm,
                birth_date=payload.birth_date,
                glycemic_status=payload.glycemic_status,
                meal_memory_days=payload.meal_memory_days,
                nutrition_standard=payload.nutrition_standard,
            )
            snap = await app.state.repository.load_hud_snapshot(actor_id)
            await app.state.ws_hub.broadcast_to_profile(
                actor_id,
                TelemetryPacket(
                    event_type="three_uniform_update",
                    domain="profile",
                    value={
                        "biological_sex": snap.biological_sex,
                        "height_cm": snap.height_cm,
                    },
                    extra={
                        "biological_sex": snap.biological_sex,
                        "height_cm": snap.height_cm,
                        "birth_date": snap.birth_date.isoformat(),
                        "glycemic_status": snap.glycemic_status,
                    },
                ),
            )
            await app.state.ws_hub.broadcast_to_profile(actor_id, snap.height_packet())
            await app.state.ws_hub.broadcast_to_profile(actor_id, snap.bmi_packet())
        return {
            "updated": True,
            "preferences": payload.model_dump(mode="json"),
            "updated_at_utc": datetime.now(UTC).isoformat(),
        }

    @app.get("/api/v1/profile/devices")
    async def get_profile_devices(request: Request) -> dict[str, Any]:
        user_id = session_user_id(request)
        settings = await app.state.repository.load_device_settings(user_id)
        username = app.state.key_vault.secret_for(user_id, "dexcom", "username")
        password = app.state.key_vault.secret_for(user_id, "dexcom", "password")
        if user_id == DEFAULT_PROFILE_ID:
            username = username or dexcom_username
            password = password or dexcom_password
        return {
            "dexcom_enabled": settings.dexcom_enabled,
            "dexcom_region": settings.dexcom_region,
            "dexcom_username_set": bool(username),
            "dexcom_password_set": bool(password),
            "watch_mac": settings.watch_mac,
            "scale_mac": settings.scale_mac,
            "timezone": settings.timezone,
            "dexcom_status": dexcom_fleet.snapshot_status(user_id),
        }

    @app.put("/api/v1/profile/devices")
    async def update_profile_devices(
        request: Request, payload: ProfileDeviceSettingsUpdate
    ) -> dict[str, Any]:
        user_id = session_user_id(request)
        await app.state.repository.save_device_settings(
            ProfileDeviceSettings(
                user_id=user_id,
                dexcom_enabled=payload.dexcom_enabled,
                dexcom_region=normalize_dexcom_region(payload.dexcom_region),
                watch_mac=payload.watch_mac,
                scale_mac=payload.scale_mac,
                timezone=payload.timezone,
            )
        )
        username = (payload.dexcom_username or "").strip()
        password = (payload.dexcom_password or "").strip()
        if username:
            record = app.state.key_vault.upsert_secret(user_id, "dexcom", "username", username)
            await app.state.repository.save_vault_credential(record)
        if password:
            record = app.state.key_vault.upsert_secret(user_id, "dexcom", "password", password)
            await app.state.repository.save_vault_credential(record)
        await refresh_dexcom_fleet()
        return await get_profile_devices(request)

    @app.post("/api/v1/vault/keys")
    async def store_vault_key(request: Request, payload: VaultKeyCreatePayload) -> dict[str, Any]:
        user_id = session_user_id(request)
        record = app.state.key_vault.store_key(user_id, payload)
        await app.state.repository.save_vault_credential(record)
        warn_days = app.state.tunables.get("keys.expiry_warning_days", 7)
        statuses = app.state.key_vault.evaluate_user_keys(user_id, default_warn_days=warn_days)
        await app.state.ws_hub.push_key_expiry_alerts(user_id, statuses)
        return {
            "key_id": str(record.id),
            "provider": record.provider,
            "key_label": record.key_label,
            "issued_at": record.issued_at.isoformat(),
            "expires_at": record.expires_at.isoformat() if record.expires_at else None,
            "active_alerts": [s.model_dump(mode="json") for s in statuses if s.state != "valid"],
        }

    @app.get("/api/v1/vault/keys/health")
    async def get_vault_keys_health(request: Request) -> dict[str, Any]:
        user_id = session_user_id(request)
        warn_days = app.state.tunables.get("keys.expiry_warning_days", 7)
        statuses = app.state.key_vault.evaluate_user_keys(user_id, default_warn_days=warn_days)
        return {
            "keys": [s.model_dump(mode="json") for s in statuses],
            "alert_count": sum(1 for s in statuses if s.state != "valid"),
        }

    @app.get("/api/v1/tunables")
    async def list_runtime_tunables() -> dict[str, Any]:
        return {
            "listener_status": app.state.tunables.listener_status,
            "tunables": [
                {
                    "key": e.key,
                    "category": e.category,
                    "value": e.public_value(),
                    "value_type": e.value_type,
                    "description": e.description,
                    "secret": is_secret_tunable(e.key),
                    "updated_at": e.updated_at.isoformat(),
                }
                for e in app.state.tunables.all_entries()
            ],
        }

    @app.patch("/api/v1/tunables")
    async def update_runtime_tunable(
        request: Request, payload: TunableUpdatePayload
    ) -> dict[str, Any]:
        existing = app.state.tunables._cache.get(payload.key)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Tunable '{payload.key}' not found")
        require_app_owner(request)
        stored_value = payload.value
        if is_secret_tunable(payload.key):
            plaintext = str(payload.value or "").strip()
            if len(plaintext) < 8:
                raise HTTPException(status_code=400, detail="Gemini API key is too short")
            stored_value = encrypt_secret_text(effective_master_key, plaintext)
        now_utc = datetime.now(UTC)
        updated = await app.state.tunables.update_key(
            key=payload.key,
            value=stored_value,
            now_utc=now_utc,
            trigger_callbacks=True,
        )
        coerced = updated.coerced_value()
        await app.state.repository.save_tunable(
            key=payload.key,
            value=coerced,
            updated_at=now_utc,
            category=updated.category,
            value_type=updated.value_type,
            description=updated.description,
        )
        return {
            "key": payload.key,
            "value": updated.public_value(),
            "updated_at": updated.updated_at.isoformat(),
        }

    @app.post("/api/v1/auth/passkey/challenge")
    async def create_passkey_challenge(email: str = "david@blue-labs.org") -> dict[str, Any]:
        challenge = app.state.passkey_service.create_challenge(uuid4(), email)
        return challenge.model_dump()

    @app.post("/api/v1/auth/totp/verify")
    async def verify_totp_and_issue_session(
        request: Request,
        secret: str,
        code: str,
        response: Response,
    ) -> dict[str, Any]:
        claims = getattr(request.state, "session", None)
        if claims is None:
            claims = read_session_claims(request.cookies, app.state.session_manager)
        if claims is None:
            raise HTTPException(status_code=401, detail="Authentication required")
        stored = await app.state.repository.load_totp_secret_encrypted(claims.user_id)
        enrolled = None
        if stored:
            try:
                enrolled = CredentialVaultCrypto(effective_master_key).decrypt_secret(stored)
            except Exception:
                enrolled = None
        if not enrolled or not TOTPService.verify_code(enrolled, code):
            response.status_code = 401
            return {"authenticated": False, "detail": "Invalid OTP code"}

        ttl_days = int(app.state.tunables.get("auth.session_rolling_ttl_days", 7))
        token, refreshed = app.state.session_manager.issue_token(
            user_id=claims.user_id,
            email=claims.email,
            display_name=claims.display_name,
            auth_method="totp",
            is_app_owner=claims.is_app_owner,
            ttl_days=ttl_days,
        )
        apply_session_cookie(response, token, ttl_days, request_is_https(request))
        return {"authenticated": True, "expires_at": refreshed.expires_at.isoformat()}

    def resolve_gemini_client() -> GeminiMealClient | None:
        injected = getattr(app.state, "gemini_meals", None)
        if injected is not None:
            return injected
        stored = str(app.state.tunables.get("ai.gemini_api_key", "") or "")
        api_key = decrypt_secret_text(effective_master_key, stored) or app.state.gemini_api_key
        if not api_key:
            return None
        return GeminiMealClient(api_key, app.state.gemini_model)

    @app.get("/api/v1/meals/ready")
    async def meal_logger_ready() -> dict[str, Any]:
        return {"gemini_configured": resolve_gemini_client() is not None}

    async def meal_user_context(
        request: Request,
    ) -> tuple[str, int, str, dict[str, Any], str]:
        user_id = session_user_id(request)
        snap = await app.state.repository.load_hud_snapshot(user_id)
        recent = await app.state.repository.load_recent_meals(
            user_id, days=snap.meal_memory_days
        )
        memory = build_meal_memory(recent)
        pantry_prompt = format_pantry_prompt(
            memory["staples"],
            nutrition_standard=snap.nutrition_standard,
        )
        return (
            snap.glycemic_status,
            snap.meal_memory_days,
            snap.nutrition_standard,
            memory,
            pantry_prompt,
        )

    async def call_meal_converse(
        client: Any,
        image_b64: str,
        mime_type: str,
        turns: list[MealChatTurn],
        glycemic_status: str,
        pantry_prompt: str,
    ) -> dict[str, Any]:
        params = inspect.signature(client.converse).parameters
        kwargs: dict[str, Any] = {
            "http_client": app.state.http_client,
            "glycemic_status": glycemic_status,
        }
        if "pantry_prompt" in params:
            kwargs["pantry_prompt"] = pantry_prompt
        return await client.converse(image_b64, mime_type, turns, **kwargs)

    @app.get("/api/v1/meals/memory")
    async def get_meal_memory(request: Request) -> dict[str, Any]:
        _, memory_days, nutrition_standard, memory, _ = await meal_user_context(request)
        return {
            "meal_memory_days": memory_days,
            "nutrition_standard": nutrition_standard,
            "usual_meals": memory["usual_meals"],
            "staples": memory["staples"],
            "swap_groups": serialize_swap_groups(nutrition_standard),
        }

    @app.post("/api/v1/meals/clone/{source_meal_id}")
    async def clone_recent_meal(
        request: Request, source_meal_id: UUID
    ) -> dict[str, Any]:
        user_id = session_user_id(request)
        stored = await app.state.repository.load_meal_by_id(user_id, source_meal_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="Saved meal not found")
        items: list[MealItemBreakdown] = []
        for raw in stored.items_breakdown:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "").strip()
            if not name:
                continue
            qty_raw = raw.get("quantity")
            qty = float(qty_raw) if qty_raw is not None and float(qty_raw) > 0 else 1.0
            gl_raw = raw.get("glycemic_load")
            item_gl = None if gl_raw is None else max(0.0, float(gl_raw))
            items.append(
                MealItemBreakdown(
                    name=name,
                    estimated_grams=max(0.0, float(raw.get("estimated_grams") or 0.0)),
                    calories=max(0, int(round(float(raw.get("calories") or 0)))),
                    carbs_g=max(0.0, float(raw.get("carbs_g") or 0.0)),
                    protein_g=max(0.0, float(raw.get("protein_g") or 0.0)),
                    fat_g=max(0.0, float(raw.get("fat_g") or 0.0)),
                    included=bool(raw.get("included", True)),
                    quantity=round(qty, 2),
                    unit=str(raw["unit"]).strip() if raw.get("unit") else None,
                    glycemic_load=item_gl,
                    category=str(raw["category"]).strip() if raw.get("category") else None,
                    variant=str(raw["variant"]).strip() if raw.get("variant") else None,
                )
            )
        if not items:
            raise HTTPException(status_code=400, detail="Saved meal has no items to clone")
        guidance = stored.glycemic_guidance or {}
        load_raw = guidance.get("glycemic_load")
        hours_raw = guidance.get("elevated_glucose_hours")
        meal = MealAnalysisResult(
            meal_id=uuid4(),
            classification="MANUAL",
            ai_model_used="memory:clone",
            consumed_ratio=1.0,
            items=items,
            notes=stored.notes,
            glycemic_load=None if load_raw is None else float(load_raw),
            glycemic_load_band=guidance.get("glycemic_load_band"),
            ingest_order=list(guidance.get("ingest_order") or []),
            elevated_glucose_hours=None if hours_raw is None else float(hours_raw),
            glycemic_summary=guidance.get("glycemic_summary"),
        )
        msg = "Loaded from your usual meal. Adjust any item below, then tap Save meal."
        conversation = MealConversation(
            meal=meal,
            owner_user_id=user_id,
            image_b64="",
            mime_type="image/jpeg",
            turns=[MealChatTurn(role="assistant", text=msg)],
            choices=[],
            needs_followup=False,
            saved=False,
            assistant_message=msg,
        )
        app.state.meal_conversations[meal.meal_id] = conversation
        return conversation_view(conversation)

    @app.post("/api/v1/meals/start")
    async def start_meal_conversation(
        request: Request, payload: MealStartRequest
    ) -> dict[str, Any]:
        client = resolve_gemini_client()
        if client is None:
            raise HTTPException(
                status_code=503,
                detail="Set the Gemini API key in Runtime Tunables to use the meal logger.",
            )
        image_b64, mime_type = strip_image_payload(payload.image_b64)
        glycemic_status, _, _, _, pantry_prompt = await meal_user_context(request)
        try:
            gemini_payload = await call_meal_converse(
                client,
                image_b64,
                mime_type,
                [],
                glycemic_status=glycemic_status,
                pantry_prompt=pantry_prompt,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail="Gemini could not read that photo."
            ) from exc
        try:
            meal = meal_from_gemini_payload(
                gemini_payload, getattr(client, "model", app.state.gemini_model)
            )
            conversation = MealConversation(
                meal=meal,
                owner_user_id=session_user_id(request),
                image_b64=image_b64,
                mime_type=mime_type,
            )
            apply_gemini_update(
                conversation,
                gemini_payload,
                getattr(client, "model", app.state.gemini_model),
            )
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail="Gemini could not read that photo."
            ) from exc
        app.state.meal_conversations[conversation.meal.meal_id] = conversation
        return conversation_view(conversation)

    @app.post("/api/v1/meals/{meal_id}/reply")
    async def reply_meal_conversation(
        request: Request, meal_id: UUID, payload: MealReplyRequest
    ) -> dict[str, Any]:
        conversation = app.state.meal_conversations.get(meal_id)
        if conversation is None or conversation.owner_user_id != session_user_id(request):
            raise HTTPException(status_code=404, detail="Meal conversation not found")
        if conversation.saved:
            raise HTTPException(status_code=409, detail="Meal is already saved")
        if not conversation.image_b64:
            raise HTTPException(
                status_code=400,
                detail="Use the item controls to adjust a cloned meal, or take a photo for chat.",
            )
        client = resolve_gemini_client()
        if client is None:
            raise HTTPException(
                status_code=503,
                detail="Set the Gemini API key in Runtime Tunables to use the meal logger.",
            )
        conversation.turns.append(MealChatTurn(role="user", text=payload.text.strip()))
        glycemic_status, _, _, _, pantry_prompt = await meal_user_context(request)
        try:
            gemini_payload = await call_meal_converse(
                client,
                conversation.image_b64,
                conversation.mime_type,
                conversation.turns,
                glycemic_status=glycemic_status,
                pantry_prompt=pantry_prompt,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail="Gemini could not update that meal."
            ) from exc
        try:
            apply_gemini_update(
                conversation,
                gemini_payload,
                getattr(client, "model", app.state.gemini_model),
            )
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail="Gemini could not update that meal."
            ) from exc
        return conversation_view(conversation)

    @app.patch("/api/v1/meals/{meal_id}/items")
    async def edit_meal_items(
        request: Request, meal_id: UUID, payload: MealItemEditRequest
    ) -> dict[str, Any]:
        conversation = app.state.meal_conversations.get(meal_id)
        if conversation is None or conversation.owner_user_id != session_user_id(request):
            raise HTTPException(status_code=404, detail="Meal conversation not found")
        if conversation.saved:
            raise HTTPException(status_code=409, detail="Meal is already saved")
        _, _, nutrition_standard, memory, _ = await meal_user_context(request)
        items = list(conversation.meal.items)

        if payload.add_staple_key:
            staple = next(
                (entry for entry in memory["staples"] if entry["key"] == payload.add_staple_key),
                None,
            )
            if staple is None:
                raise HTTPException(status_code=404, detail="Saved staple not found")
            items.append(
                MealItemBreakdown(
                    name=str(staple["name"]),
                    estimated_grams=float(staple["per_unit_grams"]),
                    calories=int(staple["per_unit_calories"]),
                    carbs_g=float(staple["per_unit_carbs_g"]),
                    protein_g=float(staple["per_unit_protein_g"]),
                    fat_g=float(staple["per_unit_fat_g"]),
                    included=True,
                    quantity=1.0,
                    unit=str(staple.get("unit") or "serving"),
                    glycemic_load=staple.get("per_unit_glycemic_load"),
                    category=staple.get("category"),
                    variant=staple.get("variant"),
                )
            )
        elif payload.add_preset:
            option = SWAP_OPTIONS_BY_ID.get(payload.add_preset)
            if option is None:
                raise HTTPException(status_code=400, detail="Unknown preset item")
            vals = option.for_standard(nutrition_standard)
            items.append(
                MealItemBreakdown(
                    name=vals["name"],
                    estimated_grams=float(vals["estimated_grams"]),
                    calories=int(vals["calories"]),
                    carbs_g=float(vals["carbs_g"]),
                    protein_g=float(vals["protein_g"]),
                    fat_g=float(vals["fat_g"]),
                    included=True,
                    quantity=1.0,
                    unit=vals["unit"],
                    glycemic_load=float(vals["glycemic_load"]),
                    category=vals["group"],
                    variant=vals["id"],
                )
            )
        else:
            if payload.index is None or payload.index >= len(items):
                raise HTTPException(status_code=404, detail="Meal item not found")
            target = items[payload.index]
            if payload.remove:
                items.pop(payload.index)
            else:
                if payload.swap_preset is not None:
                    try:
                        target = apply_swap_preset(
                            target,
                            payload.swap_preset,
                            nutrition_standard=nutrition_standard,
                        )
                    except ValueError as exc:
                        raise HTTPException(status_code=400, detail=str(exc)) from exc
                if payload.quantity is not None:
                    target = scale_item_quantity(target, payload.quantity)
                if payload.included is not None:
                    target = target.model_copy(update={"included": payload.included})
                items[payload.index] = target

        conversation.meal.items = items
        return conversation_view(conversation)

    @app.post("/api/v1/meals/{meal_id}/save")
    async def save_meal_conversation(request: Request, meal_id: UUID) -> dict[str, Any]:
        conversation = app.state.meal_conversations.get(meal_id)
        if conversation is None or conversation.owner_user_id != session_user_id(request):
            raise HTTPException(status_code=404, detail="Meal conversation not found")
        if conversation.saved:
            raise HTTPException(status_code=409, detail="Meal is already saved")
        conversation.saved = True
        conversation.needs_followup = False
        app.state.meals_store[meal_id] = conversation.meal
        decoded = decode_meal_image(conversation.image_b64)
        await app.state.repository.save_meal(
            session_user_id(request),
            conversation.meal,
            image_bytes=None if decoded is None else decoded[0],
            image_mime=None if decoded is None else decoded[1],
        )
        conversation.image_b64 = ""
        await app.state.ws_hub.broadcast_to_profile(
            session_user_id(request),
            TelemetryPacket(
                event_type="meal_adjusted",
                target_id="meal-effective-macros",
                value=conversation.meal.effective_macros(),
            ),
        )
        return conversation_view(conversation)

    @app.post("/api/v1/meals/analyze")
    async def analyze_meal_photo(request: Request, payload: MealAnalyzeRequest) -> dict[str, Any]:
        image_b64, _mime_type = strip_image_payload(payload.image_b64)
        result: MealAnalysisResult = await app.state.meal_router.analyze_image(
            image_b64=image_b64,
            hint_classification=payload.hint_classification,
            http_client=app.state.http_client,
        )
        app.state.meals_store[result.meal_id] = result
        decoded = decode_meal_image(payload.image_b64)
        await app.state.repository.save_meal(
            session_user_id(request),
            result,
            image_bytes=None if decoded is None else decoded[0],
            image_mime=None if decoded is None else decoded[1],
        )
        return {
            "meal_id": str(result.meal_id),
            "classification": result.classification,
            "ai_model_used": result.ai_model_used,
            "base_totals": result.base_totals,
            "effective_macros": result.effective_macros(),
            "items": [i.model_dump() for i in result.items],
            **result.glycemic_guidance(),
        }

    @app.patch("/api/v1/meals/{meal_id}/portion")
    async def adjust_meal_portion(
        request: Request, meal_id: UUID, payload: MealPortionUpdateRequest
    ) -> dict[str, Any]:
        user_id = session_user_id(request)
        meal: MealAnalysisResult | None = None
        conversation = app.state.meal_conversations.get(meal_id)
        if conversation is not None:
            if conversation.owner_user_id != user_id:
                raise HTTPException(status_code=404, detail="Meal record not found")
            meal = conversation.meal
        elif (
            meal_id in app.state.meals_store
            and await app.state.repository.load_meal_by_id(user_id, meal_id) is not None
        ):
            meal = app.state.meals_store.get(meal_id)
        if meal is None:
            raise HTTPException(status_code=404, detail="Meal record not found")

        effective = meal.adjust_portion(
            new_ratio=payload.consumed_ratio,
            item_inclusion_map=payload.item_inclusions,
        )
        await app.state.repository.save_meal(user_id, meal)
        await app.state.ws_hub.broadcast_to_profile(
            session_user_id(request),
            TelemetryPacket(
                event_type="meal_adjusted",
                target_id="meal-effective-macros",
                value=effective,
            ),
        )
        return {"meal_id": str(meal_id), "effective_macros": effective}

    @app.get("/api/v1/meals/{meal_id}/photo")
    async def get_meal_photo(request: Request, meal_id: UUID) -> Response:
        photo = await app.state.repository.load_meal_photo(meal_id)
        if photo is None:
            raise HTTPException(status_code=404, detail="Meal photo not found")
        owner_id, image_bytes, mime_type = photo
        if not await app.state.repository.can_view_profile(actor_user_id(request), owner_id):
            raise HTTPException(status_code=404, detail="Meal photo not found")
        return Response(
            content=image_bytes,
            media_type=mime_type,
            headers={
                "Cache-Control": "private, max-age=3600",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.post("/api/v1/ingest/context")
    async def ingest_context_and_posture(
        request: Request,
        payload: ContextTelemetryPayload,
    ) -> dict[str, Any]:
        profile_id = await ingest_profile_id(request)
        resolved = classify_posture_and_geofence(
            payload=payload,
            geofences=app.state.geofences_store,
        )
        await app.state.repository.record_context(
            user_id=profile_id,
            payload=payload,
            resolved=resolved,
        )
        await app.state.ws_hub.broadcast_to_profile(
            profile_id,
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id="context-posture-current",
                domain="context",
                value=resolved.posture_state,
                recorded_at=payload.recorded_at,
            ),
        )
        if payload.watch_heart_rate_bpm is not None:
            await app.state.ws_hub.broadcast_to_profile(
                profile_id,
                TelemetryPacket(
                    event_type="telemetry_scalar",
                    target_id="watch-hr-current",
                    domain="heart_rate",
                    value=round(payload.watch_heart_rate_bpm),
                    unit="bpm",
                    recorded_at=payload.recorded_at,
                ),
            )
        return resolved.model_dump(mode="json")

    @app.get("/api/v1/ingest/dexcom/status")
    async def get_dexcom_status(request: Request) -> dict[str, Any]:
        profile_id = await resolve_view_profile_id(request)
        return dexcom_fleet.snapshot_status(profile_id)

    @app.get("/api/v1/ingest/watch-ble/status")
    async def get_watch_ble_status() -> dict[str, Any]:
        return watch_source.snapshot_status()

    @app.get("/api/v1/ingest/scale-ble/status")
    async def get_scale_ble_daemon_status() -> dict[str, Any]:
        return app.state.scale_daemon.snapshot_status()

    @app.post("/api/v1/scale/weigh-in")
    async def record_manual_weigh_in(
        request: Request, payload: ManualWeighInRequest
    ) -> dict[str, Any]:
        user_id = session_user_id(request)
        weight_kg = payload.weight if payload.unit == "kg" else payload.weight / 2.20462262185
        if not 20.0 <= weight_kg <= 300.0:
            raise HTTPException(
                status_code=422,
                detail="Enter a weight between 44 and 661 lbs, or 20 and 300 kg.",
            )
        stored = await app.state.repository.record_manual_weight(user_id, weight_kg)
        display_value = (
            convert_weight_from_kg(stored["weight_kg"], "kg")
            if payload.unit == "kg"
            else stored["weight_lbs"]
        )
        snap = await app.state.repository.load_hud_snapshot(user_id)
        await app.state.ws_hub.broadcast_to_profile(
            user_id,
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id="scale-weight-current",
                domain="scale",
                value=stored["weight_lbs"],
                unit="lbs",
                extra={
                    "weight_kg": stored["weight_kg"],
                    "height_cm": snap.height_cm,
                    "bmi": snap.bmi_value(),
                    "biological_sex": snap.biological_sex,
                    "source": "manual",
                },
            ),
        )
        await app.state.ws_hub.broadcast_to_profile(user_id, snap.height_packet())
        await app.state.ws_hub.broadcast_to_profile(user_id, snap.bmi_packet())
        return {
            "weight_kg": stored["weight_kg"],
            "weight_lbs": stored["weight_lbs"],
            "height_cm": snap.height_cm,
            "bmi": snap.bmi_value(),
            "display": f"{display_value} {payload.unit}",
            "recorded_at": stored["recorded_at"],
        }

    @app.post("/api/v1/ingest/scale-ble")
    async def ingest_scale_ble_advertisement(
        request: Request,
        payload: ScaleHexIngestRequest,
    ) -> dict[str, Any]:
        raw_bytes = bytes.fromhex(payload.manufacturer_hex)
        parsed = parse_ablegrid_fi2016lb_payload(
            manufacturer_bytes=raw_bytes,
            device_mac=payload.device_mac,
            rssi_dbm=payload.rssi_dbm,
        )
        if parsed is None:
            raise HTTPException(status_code=422, detail="Unrecognized or invalid scale payload")

        token_profile = await ingest_profile_id(request)
        matched = await app.state.repository.find_user_id_by_scale_mac(payload.device_mac)
        profile_id = matched or token_profile
        await scale_source.emit_broadcast(
            broadcast=parsed,
            raw_hex=payload.manufacturer_hex,
            fitdays_body_fat_pct=payload.fitdays_body_fat_pct,
            fitdays_muscle_mass_kg=payload.fitdays_muscle_mass_kg,
            fitdays_water_pct=payload.fitdays_water_pct,
            profile_id=profile_id,
        )
        comparison = body_composition_subscriber.last_comparison
        if comparison is None:
            raise HTTPException(status_code=422, detail="Scale observation was not accepted")
        return {
            "ble_broadcast": parsed.model_dump(mode="json"),
            "bia_comparison": comparison.model_dump(mode="json"),
        }

    @app.post("/api/v1/ingest/samsung-oxygen")
    async def ingest_samsung_oxygen(
        request: Request,
        records: Annotated[list[SamsungOxygenRecord], Body(max_length=50)],
    ) -> dict[str, Any]:
        profile_id = await ingest_profile_id(request)
        try:
            count = await app.state.repository.reconcile_samsung_oxygen(profile_id, records)
        except (ConnectionError, SQLAlchemyError) as error:
            raise HTTPException(status_code=503, detail="Unable to store Samsung oxygen changes") from error
        return {"reconciled": True, "ingested_count": count}

    @app.post("/api/v1/ingest/s26-batch")
    async def ingest_s26_watch_vitals(
        request: Request,
        items: list[S26VitalBatchItem],
        history: bool = Query(default=False),
    ) -> dict[str, Any]:
        profile_id = await ingest_profile_id(request)
        if not history and any(item.oxygen_interval is not None for item in items):
            raise HTTPException(status_code=422, detail="Oxygen intervals require a history batch")
        glucose_items = sorted(
            (item for item in items if item.metric_type == "glucose"),
            key=lambda item: item.recorded_at,
        )
        prepared_glucose: list[tuple[datetime, int, str, float, str]] = []
        previous_glucose: tuple[datetime, float] | None = None
        for item in glucose_items:
            mg_dl = item.value * 18.0182 if item.unit == "mmol/L" else item.value
            mg_dl_int = int(round(mg_dl))
            if not 20 <= mg_dl_int <= 600:
                continue
            rate = item.rate_of_change
            if rate is None and previous_glucose is not None:
                minutes = (item.recorded_at - previous_glucose[0]).total_seconds() / 60.0
                if 1.0 <= minutes <= 20.0:
                    rate = round((mg_dl_int - previous_glucose[1]) / minutes, 2)
            if rate is None:
                rate = 0.0
            arrow = item.trend_arrow or arrow_for_rate(rate)
            prepared_glucose.append((item.recorded_at, mg_dl_int, arrow, float(rate), item.source))
            previous_glucose = (item.recorded_at, float(mg_dl_int))
        if history:
            oxygen_items = {item.recorded_at: item for item in items if item.metric_type == "spo2"}
            stored = await app.state.repository.record_history_batch(
                profile_id,
                glucose=prepared_glucose,
                vitals=[
                    (item.recorded_at, item.metric_type, item.value, item.unit, item.source)
                    for item in items
                    if item.metric_type != "glucose"
                ],
                oxygen_intervals={
                    when: item.oxygen_interval
                    for when, item in oxygen_items.items()
                    if item.oxygen_interval is not None
                },
            )
            return {"ingested_count": stored, "history": True}
        for recorded_at, mg_dl_int, arrow, rate, source in prepared_glucose:
            await publish_glucose_reading(
                repository=app.state.repository,
                hub=app.state.ws_hub,
                profile_id=profile_id,
                value_mg_dl=mg_dl_int,
                trend_arrow=arrow,
                rate_of_change=rate,
                recorded_at=recorded_at,
                source=source,
            )
        for item in items:
            if item.metric_type == "glucose":
                continue
            await telemetry_bus.emit(
                Observation(
                    profile_id=profile_id,
                    source=item.source,
                    device_id=item.source,
                    recorded_at=item.recorded_at,
                    kind=item.metric_type,
                    payload=VitalPayload(
                        metric=item.metric_type,
                        value=item.value,
                        unit=item.unit,
                    ),
                )
            )
        return {"ingested_count": len(items)}

    @app.post("/api/v1/admin/purge-test-data")
    async def purge_test_data(request: Request, payload: PurgeTelemetryRequest) -> dict[str, Any]:
        require_app_owner(request)
        deleted_counts = await app.state.repository.purge_telemetry(
            before_utc=payload.before_utc,
            source_filter=payload.source_filter,
        )
        app.state.meals_store.clear()
        return {
            "purged": True,
            "deleted_counts": deleted_counts,
            "purged_at_utc": datetime.now(UTC).isoformat(),
        }

    @app.websocket("/ws/telemetry")
    async def telemetry_websocket(
        websocket: WebSocket,
        user_name: str = "David",
        profile_id: UUID | None = None,
        device: str | None = None,
    ) -> None:
        session_claims = None
        if app.state.auth_enforced:
            session_claims = websocket_session_claims(websocket, app.state.session_manager)
            if session_claims is None:
                await websocket.close(code=4401)
                return
            user_name = session_claims.display_name
        actor_id = session_claims.user_id if session_claims is not None else DEFAULT_PROFILE_ID
        cookie_profile = websocket.cookies.get(VIEW_PROFILE_COOKIE)
        requested_profile = profile_id
        if requested_profile is None and cookie_profile:
            try:
                requested_profile = UUID(cookie_profile)
            except ValueError:
                requested_profile = None
        target_profile = requested_profile or actor_id
        if not await app.state.repository.can_view_profile(actor_id, target_profile):
            target_profile = actor_id
        presence_user_id = actor_id
        presence_user = await app.state.repository.find_user_by_id(presence_user_id)
        member = PresenceMember(
            user_id=actor_id,
            display_name=user_name,
            avatar_url=presence_user.avatar_url if presence_user is not None else None,
            viewing_profile_id=target_profile,
            role="owner" if actor_id == target_profile else "viewer",
            device_kind=classify_presence_device(device, websocket.headers.get("user-agent")),
        )
        await app.state.ws_hub.connect(websocket, member)
        local_tz = str(app.state.tunables.get("profile.timezone", "America/New_York"))
        view_snapshot = await app.state.repository.load_hud_snapshot(target_profile)
        for packet in view_snapshot.hud_packets(local_tz):
            await websocket.send_text(packet.model_dump_json())
        try:
            while True:
                raw_msg = await websocket.receive_json()
                if raw_msg.get("action") == "ping":
                    await websocket.send_text(
                        TelemetryPacket(
                            event_type="telemetry_scalar",
                            target_id="ws-connection-state",
                            value="LIVE",
                            extra={
                                "app_version": str(
                                    app.state.tunables.get("app.version", __version__)
                                )
                            },
                        ).model_dump_json()
                    )
        except WebSocketDisconnect:
            await app.state.ws_hub.disconnect(websocket)

    return app


app = create_app()


def run() -> None:
    settings = get_bootstrap_settings()
    uvicorn.run(
        "body_language.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )
