"""Posture classification (Workstation Keyboard Daemon + S26 Ultra Telemetry) and Polygon Geofence Engine."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from body_language.core.crypto import UTCModel

type PostureState = Literal[
    "AT_KEYBOARD",
    "FAT_ASS_IN_CHAIR",
    "ACTIVE_WALKING",
    "MOWING_LAWN",
    "EXERCISING",
    "DRIVING",
    "SLEEPING",
]


class GeofencePolygon(BaseModel):
    """2D/3D Polygon boundary (lon, lat vertices) with optional altitude bounds and activity hint."""

    id: UUID = Field(default_factory=uuid4)
    label: str
    activity_hint: str | None = None
    # List of (longitude, latitude) tuples forming a closed or open ring
    vertices_lon_lat: list[tuple[float, float]] = Field(..., min_length=3)
    altitude_min_m: float | None = None
    altitude_max_m: float | None = None

    def contains_point(self, lon: float, lat: float, altitude_m: float | None = None) -> bool:
        """Ray-casting point-in-polygon algorithm with optional 3D altitude check."""
        if altitude_m is not None:
            if self.altitude_min_m is not None and altitude_m < self.altitude_min_m:
                return False
            if self.altitude_max_m is not None and altitude_m > self.altitude_max_m:
                return False

        pts = self.vertices_lon_lat
        n = len(pts)
        inside = False
        p1x, p1y = pts[0]
        for i in range(1, n + 1):
            p2x, p2y = pts[i % n]
            if lat > min(p1y, p2y):
                if lat <= max(p1y, p2y):
                    if lon <= max(p1x, p2x):
                        if p1y != p2y:
                            xinters = (lat - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
                        if p1x == p2x or lon <= xinters:
                            inside = not inside
            p1x, p1y = p2x, p2y
        return inside


class ContextTelemetryPayload(UTCModel):
    """Incoming context telemetry from either the Linux workstation daemon or S26 Ultra gateway."""

    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    lon: float | None = None
    lat: float | None = None
    altitude_m: float | None = None
    keyboard_strokes_per_min: int = Field(default=0, ge=0)
    workstation_idle_seconds: int = Field(default=0, ge=0)
    watch_steps_last_5m: int = Field(default=0, ge=0)
    watch_heart_rate_bpm: float | None = None
    android_activity: Literal["STILL", "WALKING", "RUNNING", "ON_BICYCLE", "IN_VEHICLE"] = "STILL"
    source: str = "s26_ultra_gateway"


class ResolvedContextEvent(UTCModel):
    """Classified posture and matched geofence ready for TimescaleDB and 3D HUD visualization."""

    recorded_at: datetime
    posture_state: PostureState
    matched_geofence_id: UUID | None = None
    matched_geofence_label: str | None = None
    keyboard_strokes_per_min: int = 0
    source: str


def classify_posture_and_geofence(
    payload: ContextTelemetryPayload,
    geofences: list[GeofencePolygon],
) -> ResolvedContextEvent:
    """Correlates workstation typing, Watch 9 HR/steps, and GPS geofences into a semantic PostureState."""
    matched_fence: GeofencePolygon | None = None
    if payload.lon is not None and payload.lat is not None:
        for fence in geofences:
            if fence.contains_point(payload.lon, payload.lat, payload.altitude_m):
                matched_fence = fence
                break

    # 1. Actively typing at workstation
    if payload.keyboard_strokes_per_min > 5:
        posture: PostureState = "AT_KEYBOARD"
    # 2. In Yard/Lawn geofence with elevated movement/HR -> MOWING_LAWN
    elif (
        matched_fence
        and matched_fence.activity_hint == "yard_work"
        and (payload.watch_steps_last_5m > 30 or (payload.watch_heart_rate_bpm or 0) > 95)
    ):
        posture = "MOWING_LAWN"
    # 3. Vehicle transit
    elif payload.android_activity == "IN_VEHICLE":
        posture = "DRIVING"
    # 4. High exertion / exercise
    elif payload.android_activity in {"RUNNING", "ON_BICYCLE"} or (
        payload.watch_heart_rate_bpm and payload.watch_heart_rate_bpm >= 130
    ):
        posture = "EXERCISING"
    # 5. Walking
    elif payload.android_activity == "WALKING" or payload.watch_steps_last_5m >= 25:
        posture = "ACTIVE_WALKING"
    # 6. Sedentary at desk/home without typing ("fat ass in chair")
    else:
        posture = "FAT_ASS_IN_CHAIR"

    return ResolvedContextEvent(
        recorded_at=payload.recorded_at,
        posture_state=posture,
        matched_geofence_id=matched_fence.id if matched_fence else None,
        matched_geofence_label=matched_fence.label if matched_fence else None,
        keyboard_strokes_per_min=payload.keyboard_strokes_per_min,
        source=payload.source,
    )
