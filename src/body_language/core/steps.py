"""Reconcile cumulative daily step totals without adding overlapping counters."""

from dataclasses import dataclass
from datetime import datetime

SAMSUNG_DAILY = "samsung_health_daily"
CONNECT_DAILY = "health_connect_daily"
WATCH_DAILY = "wear_os_daily"
# Used only to protect explicit sources from collisions with old, ambiguous rows.
STEP_SOURCE_PRIORITY = {SAMSUNG_DAILY: 3, WATCH_DAILY: 2, CONNECT_DAILY: 1}


@dataclass(frozen=True, slots=True)
class StepReading:
    recorded_at: datetime
    value: float
    source: str

    @property
    def channel(self) -> str:
        return self.source if self.source in STEP_SOURCE_PRIORITY else ""

    @property
    def channel_order(self) -> tuple[float, datetime]:
        # Latest snapshot for known counters; retain legacy peaks where provenance is ambiguous.
        return (0.0 if self.channel else self.value), self.recorded_at


def step_channels(channels: set[str]) -> set[str]:
    trusted = channels - {""}
    if SAMSUNG_DAILY in trusted:
        trusted.discard(CONNECT_DAILY)
    return trusted or {""}


def best_step_reading(readings: dict[str, StepReading]) -> StepReading:
    """Choose the larger of the watch and the preferred phone total for this day."""
    return max(
        (readings[channel] for channel in step_channels(set(readings))),
        key=lambda item: (item.value, STEP_SOURCE_PRIORITY.get(item.source, 0), item.recorded_at),
    )
