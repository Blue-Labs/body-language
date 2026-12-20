"""Canonical telemetry contract between device sources and subscribers.

A source plugin speaks its own protocol and emits one Observation. Subscribers
persist, project HUD packets, or drive the twin. They never see a vendor frame.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import Field

from body_language.core.crypto import UTCModel

type ObservationKind = Literal[
    "glucose",
    "heart_rate",
    "spo2",
    "steps",
    "body_composition",
    "context",
    "skin_temp",
    "body_temp",
    "blood_pressure_systolic",
    "blood_pressure_diastolic",
]


class BodyCompositionPayload(UTCModel):
    """Stabilized weigh-in in canonical units. Display conversion happens later."""

    weight_kg: float = Field(..., gt=0.0)
    impedance_ohms: int | None = None
    is_stabilized: bool = True
    rssi_dbm: int | None = None
    raw_hex: str = ""
    fitdays_body_fat_pct: float | None = None
    fitdays_muscle_mass_kg: float | None = None
    fitdays_water_pct: float | None = None


class VitalPayload(UTCModel):
    """One watch or phone vital in the unit the HUD already stores."""

    metric: Literal[
        "heart_rate",
        "spo2",
        "steps",
        "skin_temp",
        "body_temp",
        "blood_pressure_systolic",
        "blood_pressure_diastolic",
    ]
    value: float
    unit: str


class Observation(UTCModel):
    """One measurement from one physical device, independent of how it was transported."""

    profile_id: UUID
    source: str
    device_id: str
    recorded_at: datetime
    ingested_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    kind: ObservationKind
    payload: BodyCompositionPayload | VitalPayload


class TelemetrySubscriber(Protocol):
    """Downstream consumer of canonical observations."""

    async def on_observation(self, observation: Observation) -> None:
        """Handle one observation. Implementations ignore kinds they do not own."""


EmitObservation = Callable[[Observation], Awaitable[None]]


class TelemetryBus:
    """Ordered fan-out from sources to subscribers. Persistence subscribers register first."""

    def __init__(self) -> None:
        self._subscribers: list[TelemetrySubscriber] = []

    def subscribe(self, subscriber: TelemetrySubscriber) -> None:
        self._subscribers.append(subscriber)

    async def emit(self, observation: Observation) -> None:
        for subscriber in self._subscribers:
            await subscriber.on_observation(observation)
