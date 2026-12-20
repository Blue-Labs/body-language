"""Ablegrid FI2016LB scale source and the body-composition subscriber.

The scanner emits a canonical observation. The subscriber owns BIA, persistence,
and the HUD packets. HTTP ingest and the live BLE loop share that path.
"""

from uuid import UUID

from body_language.core.websocket_bus import ConnectionHub, TelemetryPacket
from body_language.db.repository import TelemetryRepository
from body_language.ingestion.contracts import (
    BodyCompositionPayload,
    Observation,
    TelemetryBus,
)
from body_language.ingestion.scale_bia import (
    BiologicalSex,
    BiometricProfile,
    FitdaysComparisonReport,
    calculate_bia_composition,
    compare_with_fitdays,
)
from body_language.ingestion.scale_ble_daemon import (
    AblegridScaleScannerDaemon,
    RawScaleBroadcast,
)

ABLEGRID_SOURCE = "ablegrid_fi2016lb"


def observation_from_scale_broadcast(
    profile_id: UUID,
    broadcast: RawScaleBroadcast,
    raw_hex: str,
    fitdays_body_fat_pct: float | None = None,
    fitdays_muscle_mass_kg: float | None = None,
    fitdays_water_pct: float | None = None,
) -> Observation:
    """Maps a decoded Ablegrid frame onto the body-composition contract."""
    return Observation(
        profile_id=profile_id,
        source=ABLEGRID_SOURCE,
        device_id=broadcast.device_mac.strip().upper(),
        recorded_at=broadcast.recorded_at,
        kind="body_composition",
        payload=BodyCompositionPayload(
            weight_kg=broadcast.weight_kg,
            impedance_ohms=broadcast.impedance_ohms,
            is_stabilized=broadcast.is_stabilized,
            rssi_dbm=broadcast.rssi_dbm,
            raw_hex=raw_hex,
            fitdays_body_fat_pct=fitdays_body_fat_pct,
            fitdays_muscle_mass_kg=fitdays_muscle_mass_kg,
            fitdays_water_pct=fitdays_water_pct,
        ),
    )


class BodyCompositionSubscriber:
    """Persists a weigh-in and projects it into the scale HUD packets."""

    def __init__(self, repository: TelemetryRepository, hub: ConnectionHub) -> None:
        self.repository = repository
        self.hub = hub
        self.last_comparison: FitdaysComparisonReport | None = None

    async def on_observation(self, observation: Observation) -> None:
        if observation.kind != "body_composition" or not isinstance(
            observation.payload, BodyCompositionPayload
        ):
            return
        self.last_comparison = await publish_body_composition(
            repository=self.repository,
            hub=self.hub,
            observation=observation,
        )


async def publish_body_composition(
    repository: TelemetryRepository,
    hub: ConnectionHub,
    observation: Observation,
) -> FitdaysComparisonReport:
    """Runs BIA, stores the row, and broadcasts weight, body fat, and BMR."""
    payload = observation.payload
    subject = await repository.load_hud_snapshot(observation.profile_id)
    sex_val: BiologicalSex = "female" if subject.biological_sex == "female" else "male"
    active_profile = BiometricProfile(
        height_cm=subject.height_cm,
        birth_date=subject.birth_date,
        biological_sex=sex_val,
    )
    bia = calculate_bia_composition(
        weight_kg=payload.weight_kg,
        impedance_ohms=payload.impedance_ohms or 500,
        profile=active_profile,
    )
    comparison = compare_with_fitdays(
        calculated=bia,
        fitdays_body_fat_pct=payload.fitdays_body_fat_pct,
        fitdays_muscle_mass_kg=payload.fitdays_muscle_mass_kg,
        fitdays_water_pct=payload.fitdays_water_pct,
    )
    broadcast = RawScaleBroadcast(
        device_mac=observation.device_id,
        rssi_dbm=payload.rssi_dbm if payload.rssi_dbm is not None else -75,
        weight_kg=payload.weight_kg,
        impedance_ohms=payload.impedance_ohms,
        is_stabilized=payload.is_stabilized,
        recorded_at=observation.recorded_at,
    )
    await repository.record_scale_reading(
        user_id=observation.profile_id,
        broadcast=broadcast,
        comparison=comparison,
        raw_hex=payload.raw_hex,
    )
    bia_extra = {
        "weight_kg": bia.weight_kg,
        "bmi": bia.bmi,
        "body_fat_pct": bia.body_fat_pct,
        "visceral_fat_rating": bia.visceral_fat_rating,
        "muscle_mass_kg": bia.muscle_mass_kg,
        "lean_body_mass_kg": bia.lean_body_mass_kg,
        "bmr_kcal": bia.bmr_kcal,
        "height_cm": active_profile.height_cm,
        "biological_sex": active_profile.biological_sex,
        "source": observation.source,
        "device_id": observation.device_id,
    }
    await hub.broadcast_to_profile(
        observation.profile_id,
        TelemetryPacket(
            event_type="telemetry_scalar",
            target_id="scale-weight-current",
            domain="scale",
            value=round(payload.weight_kg * 2.20462, 1),
            unit="lbs",
            recorded_at=observation.recorded_at,
            extra=bia_extra,
        ),
    )
    await hub.broadcast_to_profile(
        observation.profile_id,
        TelemetryPacket(
            event_type="telemetry_scalar",
            target_id="scale-bf-current",
            domain="scale_bf",
            value=f"{bia.body_fat_pct:.1f}%",
            recorded_at=observation.recorded_at,
            extra=bia_extra,
        ),
    )
    await hub.broadcast_to_profile(
        observation.profile_id,
        TelemetryPacket(
            event_type="telemetry_scalar",
            target_id="scale-bmr-current",
            domain="scale_bmr",
            value=f"{bia.bmr_kcal:,}",
            unit="kcal",
            recorded_at=observation.recorded_at,
            extra=bia_extra,
        ),
    )
    subject.scale_weight_kg = round(payload.weight_kg, 2)
    subject.height_cm = active_profile.height_cm
    subject.biological_sex = active_profile.biological_sex
    await hub.broadcast_to_profile(observation.profile_id, subject.height_packet())
    await hub.broadcast_to_profile(observation.profile_id, subject.bmi_packet())
    return comparison


class AblegridScaleSource:
    """Live BLE source. Stabilized frames leave as body-composition observations."""

    key = ABLEGRID_SOURCE

    def __init__(
        self,
        daemon: AblegridScaleScannerDaemon,
        bus: TelemetryBus,
        profile_id: UUID,
    ) -> None:
        self.daemon = daemon
        self.bus = bus
        self.profile_id = profile_id

    async def start(self) -> None:
        await self.daemon.start()

    async def stop(self) -> None:
        await self.daemon.stop()

    async def emit_broadcast(
        self,
        broadcast: RawScaleBroadcast,
        raw_hex: str,
        fitdays_body_fat_pct: float | None = None,
        fitdays_muscle_mass_kg: float | None = None,
        fitdays_water_pct: float | None = None,
        profile_id: UUID | None = None,
    ) -> None:
        await self.bus.emit(
            observation_from_scale_broadcast(
                profile_id=profile_id or self.profile_id,
                broadcast=broadcast,
                raw_hex=raw_hex,
                fitdays_body_fat_pct=fitdays_body_fat_pct,
                fitdays_muscle_mass_kg=fitdays_muscle_mass_kg,
                fitdays_water_pct=fitdays_water_pct,
            )
        )
