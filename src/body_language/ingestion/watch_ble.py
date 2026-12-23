"""Galaxy Watch 9 heart-rate source.

The shared LE scan finds the watch. A short GATT session then subscribes to
the standard Heart Rate Measurement characteristic (0x2A37).
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import BleakError

from body_language.core.websocket_bus import ConnectionHub, TelemetryPacket
from body_language.db.repository import TelemetryRepository
from body_language.ingestion.contracts import Observation, TelemetryBus, VitalPayload
from body_language.ingestion.scale_ble_daemon import AblegridScaleScannerDaemon

WATCH_SOURCE = "galaxy_watch_9"
HEART_RATE_SERVICE = "0000180d-0000-1000-8000-00805f9b34fb"
HEART_RATE_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb"

_HUD_TARGETS: dict[str, tuple[str, str, str | None]] = {
    "heart_rate": ("watch-hr-current", "heart_rate", "bpm"),
    "spo2": ("watch-spo2-current", "spo2", "%"),
    "steps": ("watch-steps-current", "steps", None),
}


def advertises_heart_rate(advertisement: AdvertisementData) -> bool:
    """True when the advertisement includes the standard Heart Rate service."""
    identifiers = [str(item).lower() for item in (advertisement.service_uuids or [])]
    identifiers.extend(str(item).lower() for item in (advertisement.service_data or {}))
    return any(item == HEART_RATE_SERVICE or item.endswith("180d") for item in identifiers)


def parse_heart_rate_measurement(data: bytes) -> int | None:
    """Bluetooth Heart Rate Measurement (0x2A37). Flags bit 0 selects uint8 or uint16."""
    if len(data) < 2:
        return None
    if data[0] & 0x01:
        if len(data) < 3:
            return None
        bpm = int.from_bytes(data[1:3], byteorder="little")
    else:
        bpm = data[1]
    if 25 <= bpm <= 240:
        return bpm
    return None


class VitalSubscriber:
    """Persists heart rate, SpO2, and steps, then updates the watch card and the twin."""

    def __init__(self, repository: TelemetryRepository, hub: ConnectionHub) -> None:
        self.repository = repository
        self.hub = hub

    async def on_observation(self, observation: Observation) -> None:
        if not isinstance(observation.payload, VitalPayload):
            return
        metric = observation.payload.metric
        await self.repository.record_vital(
            user_id=observation.profile_id,
            metric_type=metric,
            value=observation.payload.value,
            unit=observation.payload.unit,
            recorded_at=observation.recorded_at,
            source=observation.source,
        )
        snap = await self.repository.load_hud_snapshot(observation.profile_id)
        if metric in {"blood_pressure_systolic", "blood_pressure_diastolic"}:
            recorded = snap.watch_bp_recorded_at
            if recorded != observation.recorded_at:
                return
            await self.hub.broadcast_to_profile(
                observation.profile_id,
                TelemetryPacket(
                    event_type="telemetry_scalar",
                    target_id="watch-bp-current",
                    domain="blood_pressure",
                    value=snap.watch_bp_display,
                    unit="mmHg",
                    recorded_at=recorded,
                    extra={"source": observation.source, "device_id": observation.device_id},
                ),
            )
            return
        target = _HUD_TARGETS.get(metric)
        if target is None:
            return
        target_id, domain, unit = target
        value: object = round(observation.payload.value)
        if metric == "steps":
            settings = await self.repository.load_device_settings(observation.profile_id)
            timezone_name = settings.timezone or "America/New_York"
            value = snap.steps_today(timezone_name)
        await self.hub.broadcast_to_profile(
            observation.profile_id,
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id=target_id,
                domain=domain,
                value=value,
                unit=unit,
                recorded_at=snap.watch_steps_recorded_at if metric == "steps" else observation.recorded_at,
                extra={
                    "source": snap.watch_steps_source if metric == "steps" else observation.source,
                    "device_id": observation.device_id,
                },
            ),
        )


class GalaxyWatchSource:
    """Connects to the Watch 9 when the shared scan sees it and reads heart rate."""

    key = WATCH_SOURCE

    def __init__(
        self,
        daemon: AblegridScaleScannerDaemon,
        bus: TelemetryBus,
        profile_id: UUID,
        target_mac: str = "66:C3:D3:F6:B4:EA",
        enabled: bool = True,
        profile_for_mac: Callable[[str], Awaitable[UUID | None]] | None = None,
    ) -> None:
        self.daemon = daemon
        self.bus = bus
        self.profile_id = profile_id
        self.profile_for_mac = profile_for_mac
        self.target_mac = target_mac.strip().upper()
        self.enabled = enabled
        self.status = "idle"
        self.last_error: str | None = None
        self.last_bpm: int | None = None
        self.last_seen_at: datetime | None = None
        self.last_name: str | None = None
        self.advertised_services: list[str] = []
        self.notifications: list[str] = []
        self._task: asyncio.Task[None] | None = None
        self._cooldown_until: datetime | None = None

    def matches(self, device: BLEDevice) -> bool:
        mac = (device.address or "").strip().upper()
        name = (device.name or "").lower()
        if self.target_mac and mac == self.target_mac:
            return True
        return "galaxy watch" in name

    def on_advertisement(self, device: BLEDevice, advertisement: AdvertisementData) -> None:
        if not self.enabled:
            return
        broadcasting = advertises_heart_rate(advertisement)
        # Heart for Bluetooth keeps the watch radio but often uses a fresh
        # random address and a name other than "Galaxy Watch".
        if not broadcasting and not self.matches(device):
            return
        self.last_seen_at = datetime.now(UTC)
        self.last_name = device.name
        self.advertised_services = [
            str(item).lower() for item in (advertisement.service_uuids or [])
        ]
        # The Watch 9 always advertises, but Samsung does not expose 0x180D until
        # a broadcast app is running. Connecting on the idle advertisement pauses
        # the scale scan and then fails.
        if not broadcasting:
            if self.status not in {"connecting", "listening"}:
                self.status = "waiting_for_broadcast"
            return
        if self._task is not None and not self._task.done():
            return
        if self._cooldown_until is not None and datetime.now(UTC) < self._cooldown_until:
            return
        scale_busy = self.daemon._gatt_task is not None and not self.daemon._gatt_task.done()
        if scale_busy:
            return
        self._task = asyncio.create_task(self._session((device.address or "").upper()))

    async def _session(self, mac: str) -> None:
        self.status = "connecting"
        await self.daemon._pause_scan()
        try:
            async with BleakClient(mac, timeout=20.0) as client:
                queue: asyncio.Queue[bytes] = asyncio.Queue()

                def _on_hr(_characteristic: object, data: bytearray) -> None:
                    queue.put_nowait(bytes(data))

                await client.start_notify(HEART_RATE_MEASUREMENT, _on_hr)
                self.status = "listening"
                deadline = asyncio.get_running_loop().time() + 90.0
                while asyncio.get_running_loop().time() < deadline:
                    try:
                        payload = await asyncio.wait_for(queue.get(), timeout=2.0)
                    except TimeoutError:
                        continue
                    self.notifications.append(payload.hex())
                    del self.notifications[:-20]
                    bpm = parse_heart_rate_measurement(payload)
                    if bpm is None:
                        continue
                    self.last_bpm = bpm
                    profile_id = self.profile_id
                    if self.profile_for_mac is not None:
                        resolved = await self.profile_for_mac(mac)
                        if resolved is not None:
                            profile_id = resolved
                    await self.bus.emit(
                        Observation(
                            profile_id=profile_id,
                            source=WATCH_SOURCE,
                            device_id=mac,
                            recorded_at=datetime.now(UTC),
                            kind="heart_rate",
                            payload=VitalPayload(
                                metric="heart_rate",
                                value=float(bpm),
                                unit="bpm",
                            ),
                        )
                    )
            self.status = "idle"
        except (BleakError, OSError, TimeoutError) as exc:
            self.status = "error"
            self.last_error = str(exc)
            if "not found" in self.last_error.lower():
                self._cooldown_until = datetime.now(UTC) + timedelta(minutes=10)
        finally:
            if self._cooldown_until is None or self._cooldown_until <= datetime.now(UTC):
                self._cooldown_until = datetime.now(UTC) + timedelta(seconds=20)
            if self.daemon._accepting:
                await self.daemon.start()

    def snapshot_status(self) -> dict[str, object]:
        return {
            "status": self.status,
            "enabled": self.enabled,
            "target_mac": self.target_mac or None,
            "last_name": self.last_name,
            "last_seen_at": self.last_seen_at.isoformat() if self.last_seen_at else None,
            "advertised_services": self.advertised_services,
            "last_bpm": self.last_bpm,
            "last_error": self.last_error,
            "notifications": self.notifications,
        }
