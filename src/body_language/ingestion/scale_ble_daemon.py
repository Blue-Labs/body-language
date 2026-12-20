"""Bleak 3.0+ BLE Advertisement Parser & Scanner Daemon for Ablegrid Smart Scale (Model FI2016LB / A-Scale X)."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import BleakError
from pydantic import Field

from body_language.core.crypto import UTCModel
from body_language.ingestion.scale_gatt import (
    FFB2,
    FFB3,
    is_scale_idle_notification,
    parse_fitdays_notification,
)

type ScaleScannerStatus = Literal["idle", "scanning", "no_adapter", "stopped", "error"]
type ScaleReadingCallback = Callable[["RawScaleBroadcast", str], Awaitable[None]]


class RawScaleBroadcast(UTCModel):
    """Decoded BLE advertisement payload from the Ablegrid FI2016LB (Fitdays/Icomon protocol)."""

    device_mac: str
    rssi_dbm: int
    weight_kg: float = Field(..., gt=0.0)
    impedance_ohms: int | None = None
    is_stabilized: bool = False
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


ASCALE_X_COMPANY_ID = 0x28AC


def parse_ascale_x_manufacturer_value(
    payload: bytes,
    device_mac: str = "00:00:00:00:00:00",
    rssi_dbm: int = -75,
) -> RawScaleBroadcast | None:
    """Decodes the A-Scale X advertisement BlueZ reports under company id 0x28AC.

    The value begins with the scale MAC, little-endian, then a status byte, the
    weight in 0.01 kg as a little-endian uint16, and the impedance in ohms.
    Bit 0 of the status byte is the stabilized lock. An in-progress frame
    captured from 10:96:1A:5F:2A:75 used status 0x00 and must not be committed.
    """
    if len(payload) < 11:
        return None

    weight_kg = round(int.from_bytes(payload[7:9], byteorder="little") / 100.0, 2)
    if weight_kg <= 10.0 or weight_kg > 300.0:
        return None

    raw_impedance = int.from_bytes(payload[9:11], byteorder="little")
    impedance_ohms = raw_impedance if 100 <= raw_impedance <= 1500 else None
    return RawScaleBroadcast(
        device_mac=device_mac,
        rssi_dbm=rssi_dbm,
        weight_kg=weight_kg,
        impedance_ohms=impedance_ohms,
        is_stabilized=bool(payload[6] & 0x01),
    )


def parse_ablegrid_fi2016lb_payload(
    manufacturer_bytes: bytes,
    device_mac: str = "00:00:00:00:00:00",
    rssi_dbm: int = -75,
) -> RawScaleBroadcast | None:
    """Decodes raw manufacturer data bytes from the Ablegrid FI2016LB (A-Scale X) BLE beacon.

    Frame layout (Fitdays / Icomon 10+ byte frame):
      - Bytes 0..1: Protocol / Frame header
      - Bytes 2..3: Weight in 0.01 kg units (uint16 big-endian)
      - Bytes 4..5: Bioelectrical Impedance in Ohms (uint16 big-endian, 0 when still measuring)
      - Byte 6: Status bitmask (Bit 0 = weight stabilized/locked)
    """
    if len(manufacturer_bytes) < 7 or manufacturer_bytes[0:2] != b"\xac\x02":
        return None

    raw_weight = int.from_bytes(manufacturer_bytes[2:4], byteorder="big")
    weight_kg = round(raw_weight / 100.0, 2)

    # Filter out non-human zero/noise readings
    if weight_kg <= 10.0 or weight_kg > 300.0:
        return None

    raw_impedance = int.from_bytes(manufacturer_bytes[4:6], byteorder="big")
    impedance_ohms = raw_impedance if 100 <= raw_impedance <= 1500 else None

    status_flag = manufacturer_bytes[6]
    is_stabilized = bool(status_flag & 0x01)

    return RawScaleBroadcast(
        device_mac=device_mac,
        rssi_dbm=rssi_dbm,
        weight_kg=weight_kg,
        impedance_ohms=impedance_ohms,
        is_stabilized=is_stabilized,
    )


def extract_ablegrid_frame_from_manufacturer_data(
    manufacturer_data: dict[int, bytes],
) -> bytes | None:
    """Reconstructs a canonical 7+ byte Ablegrid FI2016LB frame from BlueZ/Bleak manufacturer_data.

    BlueZ splits the first 2 bytes of BLE AD Type 0xFF into the integer key `company_id` (little-endian)
    and places the remaining bytes in the dict value. This helper supports both pre-framed payloads
    and split `(company_id, payload)` advertisements.
    """
    for company_id, payload in manufacturer_data.items():
        if (
            company_id == ASCALE_X_COMPANY_ID
            and parse_ascale_x_manufacturer_value(payload) is not None
        ):
            return bytes(payload)

        if len(payload) >= 7 and parse_ablegrid_fi2016lb_payload(payload) is not None:
            return bytes(payload)

        if len(payload) >= 5:
            le_framed = company_id.to_bytes(2, byteorder="little") + bytes(payload)
            if parse_ablegrid_fi2016lb_payload(le_framed) is not None:
                return le_framed

            be_framed = company_id.to_bytes(2, byteorder="big") + bytes(payload)
            if parse_ablegrid_fi2016lb_payload(be_framed) is not None:
                return be_framed

    return None


class AblegridScaleScannerDaemon:
    """Async Bleak BLE scanner daemon with stabilized weigh-in lock, impedance upgrade, and debounce."""

    def __init__(
        self,
        on_stabilized_reading: ScaleReadingCallback | None = None,
        target_mac: str = "",
        min_rssi_dbm: int = -90,
        debounce_seconds: float = 30.0,
        adapter: str = "",
    ) -> None:
        self.on_stabilized_reading = on_stabilized_reading
        self.target_mac = target_mac.strip().upper()
        self.min_rssi_dbm = min_rssi_dbm
        self.debounce_seconds = debounce_seconds
        self.adapter = adapter.strip()

        self.status: ScaleScannerStatus = "idle"
        self.last_reading: RawScaleBroadcast | None = None
        self.last_committed_at: datetime | None = None
        self.packets_seen: int = 0
        self.advertisements_seen: int = 0
        self.readings_committed: int = 0
        self.last_error: str | None = None
        self.recent_advertisements: list[dict[str, Any]] = []
        self.last_target_advertisement: dict[str, Any] | None = None
        self.last_seen_reading: RawScaleBroadcast | None = None

        self._stop_event = asyncio.Event()
        self._accepting = False
        self._scan_task: asyncio.Task[None] | None = None
        self._gatt_task: asyncio.Task[None] | None = None
        self._gatt_cooldown_until: datetime | None = None
        self._last_target_adv_at: datetime | None = None
        self._awaiting_scale_sleep: bool = False
        self._pending_tasks: set[asyncio.Task[Any]] = set()
        self.gatt_status = "idle"
        self.gatt_notifications: list[str] = []
        self.advertisement_listeners: list[Callable[[BLEDevice, AdvertisementData], None]] = []

    def should_commit_broadcast(
        self, broadcast: RawScaleBroadcast, now: datetime | None = None
    ) -> bool:
        """Determines whether a decoded scale broadcast should be committed as a weigh-in.

        Rules:
          1. Must match `target_mac` if configured.
          2. Must meet `min_rssi_dbm` signal threshold.
          3. Must have `is_stabilized == True` (weight locked on scale display).
          4. Within `debounce_seconds`, duplicate stabilized frames for the same weight (< 0.5 kg delta)
             are ignored UNLESS the new frame upgrades a previous no-impedance lock with a valid
             bioelectrical impedance reading (`impedance_ohms`).
        """
        if self.target_mac and broadcast.device_mac.strip().upper() != self.target_mac:
            return False

        if broadcast.rssi_dbm < self.min_rssi_dbm:
            return False

        if not broadcast.is_stabilized:
            return False

        ref_now = (now or broadcast.recorded_at).astimezone(UTC)
        if self.last_reading is not None and self.last_committed_at is not None:
            elapsed = (ref_now - self.last_committed_at.astimezone(UTC)).total_seconds()
            weight_delta = abs(broadcast.weight_kg - self.last_reading.weight_kg)
            is_impedance_upgrade = (
                self.last_reading.impedance_ohms is None and broadcast.impedance_ohms is not None
            )
            if (
                0.0 <= elapsed < self.debounce_seconds
                and weight_delta < 0.5
                and not is_impedance_upgrade
            ):
                return False

        return True

    async def process_raw_advertisement(
        self,
        manufacturer_bytes: bytes,
        device_mac: str = "00:00:00:00:00:00",
        rssi_dbm: int = -75,
        recorded_at: datetime | None = None,
    ) -> RawScaleBroadcast | None:
        """Parses, filters, debounces, and dispatches a raw BLE manufacturer payload."""
        self.packets_seen += 1
        parsed = parse_ascale_x_manufacturer_value(
            payload=manufacturer_bytes,
            device_mac=device_mac,
            rssi_dbm=rssi_dbm,
        )
        if parsed is None:
            parsed = parse_ablegrid_fi2016lb_payload(
                manufacturer_bytes=manufacturer_bytes,
                device_mac=device_mac,
                rssi_dbm=rssi_dbm,
            )
        if parsed is None:
            return None

        if not self.target_mac or parsed.device_mac.strip().upper() == self.target_mac:
            self.last_seen_reading = parsed

        if recorded_at is not None:
            parsed.recorded_at = recorded_at.astimezone(UTC)

        if not self.should_commit_broadcast(parsed, now=parsed.recorded_at):
            return None

        self.last_reading = parsed
        self.last_committed_at = parsed.recorded_at
        self.readings_committed += 1

        if self.on_stabilized_reading is not None:
            await self.on_stabilized_reading(parsed, manufacturer_bytes.hex())

        return parsed

    def _on_bleak_detection(self, device: BLEDevice, advertisement_data: AdvertisementData) -> None:
        """Synchronous callback invoked by BleakScanner on each BLE advertisement."""
        self.advertisements_seen += 1
        manufacturer = {
            f"{company_id:04x}": payload.hex()
            for company_id, payload in (advertisement_data.manufacturer_data or {}).items()
        }
        service_data = {
            uuid: payload.hex() for uuid, payload in (advertisement_data.service_data or {}).items()
        }
        notice = {
            "address": device.address,
            "name": device.name,
            "rssi": advertisement_data.rssi,
            "service_uuids": [str(item) for item in (advertisement_data.service_uuids or [])],
            "manufacturer_data": manufacturer,
            "service_data": service_data,
        }
        self.recent_advertisements.append(notice)
        del self.recent_advertisements[:-12]
        mac = (device.address or "").strip().upper()
        if self.target_mac and mac == self.target_mac:
            now_utc = datetime.now(UTC)
            if (
                self._last_target_adv_at is not None
                and (now_utc - self._last_target_adv_at).total_seconds() >= 25.0
            ):
                self._awaiting_scale_sleep = False
                self._gatt_cooldown_until = None
            self._last_target_adv_at = now_utc
            self.last_target_advertisement = notice
        for listener in self.advertisement_listeners:
            listener(device, advertisement_data)
        if not advertisement_data.manufacturer_data:
            return

        frame = extract_ablegrid_frame_from_manufacturer_data(advertisement_data.manufacturer_data)
        if frame is None:
            return

        rssi = advertisement_data.rssi if advertisement_data.rssi is not None else -75
        if self.target_mac and mac == self.target_mac and rssi >= self.min_rssi_dbm:
            self._schedule_gatt_session(mac)
        task = asyncio.create_task(
            self.process_raw_advertisement(
                manufacturer_bytes=frame,
                device_mac=mac,
                rssi_dbm=rssi,
            )
        )
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)

    async def _run_scanner_loop(self) -> None:
        """Runs the continuous passive/active BleakScanner loop until stopped or adapter unavailable."""
        while not self._stop_event.is_set():
            scanner: BleakScanner | None = None
            stalled = False
            try:
                # LE only, and report duplicate advertisements. A combined BR/EDR+LE
                # scan, or an HCI duplicate filter, makes this Realtek dongle drop
                # every LE report. bluetoothctl `transport le` after `clear` is the
                # session that actually sees the A-Scale X.
                bluez_args: dict[str, Any] = {
                    "filters": {
                        "Transport": "le",
                        "DuplicateData": True,
                    }
                }
                if self.adapter:
                    bluez_args["adapter"] = self.adapter
                scanner = BleakScanner(
                    detection_callback=self._on_bleak_detection,
                    bluez=bluez_args,
                )
                await scanner.start()
                self.status = "scanning"
                self.last_error = None
                seen_at_start = self.advertisements_seen
                while not self._stop_event.is_set():
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=20.0)
                    except TimeoutError:
                        # This dongle drops discovery while the scan task is still
                        # waiting. Silence means BlueZ stopped delivering reports.
                        if self.advertisements_seen == seen_at_start:
                            stalled = True
                            break
                        seen_at_start = self.advertisements_seen
                    else:
                        break
            except (BleakError, OSError) as exc:
                self.status = "no_adapter"
                self.last_error = str(exc)
                if self._stop_event.is_set():
                    return
            except asyncio.CancelledError:
                self.status = "stopped"
                raise
            except Exception as exc:
                self.status = "error"
                self.last_error = str(exc)
                return
            finally:
                if scanner is not None:
                    try:
                        await scanner.stop()
                    except BleakError, OSError:
                        pass
            if self._stop_event.is_set():
                self.status = "stopped"
                return
            if stalled:
                self.last_error = "discovery stalled; restarting scan"
            await asyncio.sleep(1.0)

    def _schedule_gatt_session(self, mac: str) -> None:
        """Open one GATT session when the target scale is advertising with weight > 10 kg."""
        if not self._accepting or self._awaiting_scale_sleep:
            return
        if self._gatt_task is not None and not self._gatt_task.done():
            return
        if self._gatt_cooldown_until is not None and datetime.now(UTC) < self._gatt_cooldown_until:
            return
        self._gatt_task = asyncio.create_task(self._run_gatt_session(mac))

    async def _pause_scan(self) -> None:
        if self._scan_task is None or self._scan_task.done():
            return
        self._stop_event.set()
        try:
            await self._scan_task
        except asyncio.CancelledError:
            pass
        self._scan_task = None

    async def _handle_gatt_payload(self, mac: str, data: bytes) -> bool:
        self.gatt_notifications.append(data.hex())
        del self.gatt_notifications[:-20]
        parsed_fields = parse_fitdays_notification(data)
        if parsed_fields is None:
            return False
        weight_kg, is_stabilized = parsed_fields
        parsed = RawScaleBroadcast(
            device_mac=mac,
            rssi_dbm=-70,
            weight_kg=weight_kg,
            impedance_ohms=None,
            is_stabilized=is_stabilized,
        )
        self.last_seen_reading = parsed
        if not is_stabilized or not self.should_commit_broadcast(parsed):
            return False
        self.last_reading = parsed
        self.last_committed_at = parsed.recorded_at
        self.readings_committed += 1
        if self.on_stabilized_reading is not None:
            await self.on_stabilized_reading(parsed, data.hex())
        return True

    async def _run_gatt_session(self, mac: str) -> None:
        """Stop discovery, connect, and read FFB2/FFB3 until the weight locks."""
        await self._pause_scan()
        self.gatt_status = "connecting"
        self.status = "scanning"
        try:
            async with BleakClient(mac, timeout=20.0) as client:
                queue: asyncio.Queue[bytes] = asyncio.Queue()

                def _on_notify(_characteristic: object, data: bytearray) -> None:
                    queue.put_nowait(bytes(data))

                await client.start_notify(FFB2, _on_notify)
                try:
                    await client.start_notify(FFB3, _on_notify)
                except BleakError:
                    pass
                self.gatt_status = "listening"
                deadline = asyncio.get_running_loop().time() + 35.0
                idle_since: float | None = None
                while self._accepting and asyncio.get_running_loop().time() < deadline:
                    try:
                        payload = await asyncio.wait_for(queue.get(), timeout=2.0)
                    except TimeoutError:
                        if idle_since is None:
                            idle_since = asyncio.get_running_loop().time()
                        if asyncio.get_running_loop().time() - idle_since >= 2.0:
                            self.gatt_status = "idle"
                            return
                        continue
                    if is_scale_idle_notification(payload):
                        self.gatt_notifications.append(payload.hex())
                        del self.gatt_notifications[:-20]
                        if idle_since is None:
                            idle_since = asyncio.get_running_loop().time()
                        if asyncio.get_running_loop().time() - idle_since >= 2.0:
                            self.gatt_status = "idle"
                            return
                        continue
                    idle_since = None
                    if await self._handle_gatt_payload(mac, payload):
                        self.gatt_status = "locked"
                        return
            self.gatt_status = "idle"
        except (BleakError, OSError, asyncio.TimeoutError) as exc:
            self.gatt_status = "error"
            self.last_error = str(exc)
        finally:
            if self.gatt_status == "locked":
                self._awaiting_scale_sleep = True
                cooldown = timedelta(seconds=90)
            elif self.gatt_status == "error":
                cooldown = timedelta(seconds=20)
            else:
                self._awaiting_scale_sleep = True
                cooldown = timedelta(minutes=3)
            self._gatt_cooldown_until = datetime.now(UTC) + cooldown
            if self._accepting:
                await self.start()

    async def start(self) -> None:
        """Starts the non-blocking BLE scale scanner background task."""
        self._accepting = True
        if self._scan_task is not None and not self._scan_task.done():
            return
        self._stop_event.clear()
        self._scan_task = asyncio.create_task(self._run_scanner_loop())

    async def set_adapter(self, adapter: str) -> None:
        """Points the scanner at a BlueZ adapter and rebinds if a scan is already running."""
        new_adapter = adapter.strip()
        if new_adapter == self.adapter:
            return
        was_running = self._scan_task is not None and not self._scan_task.done()
        self.adapter = new_adapter
        if was_running:
            await self.stop()
            await self.start()

    async def stop(self) -> None:
        """Stops the BLE scale scanner background task and awaits any in-flight callbacks."""
        self._accepting = False
        self._stop_event.set()
        if self._gatt_task is not None:
            self._gatt_task.cancel()
            try:
                await self._gatt_task
            except asyncio.CancelledError:
                pass
            self._gatt_task = None
        if self._scan_task is not None:
            self._scan_task.cancel()
            try:
                await self._scan_task
            except asyncio.CancelledError:
                pass
            self._scan_task = None
        if self._pending_tasks:
            await asyncio.gather(*self._pending_tasks, return_exceptions=True)
        if self.status == "scanning":
            self.status = "stopped"

    def snapshot_status(self) -> dict[str, Any]:
        """Returns diagnostic telemetry for the BLE scale scanner daemon."""
        return {
            "status": self.status,
            "adapter": self.adapter or None,
            "target_mac": self.target_mac or None,
            "min_rssi_dbm": self.min_rssi_dbm,
            "debounce_seconds": self.debounce_seconds,
            "packets_seen": self.packets_seen,
            "advertisements_seen": self.advertisements_seen,
            "recent_advertisements": self.recent_advertisements,
            "readings_committed": self.readings_committed,
            "last_committed_at": (
                self.last_committed_at.isoformat() if self.last_committed_at else None
            ),
            "last_weight_kg": (self.last_reading.weight_kg if self.last_reading else None),
            "last_seen_weight_kg": (
                self.last_seen_reading.weight_kg if self.last_seen_reading else None
            ),
            "last_seen_impedance_ohms": (
                self.last_seen_reading.impedance_ohms if self.last_seen_reading else None
            ),
            "last_seen_stabilized": (
                self.last_seen_reading.is_stabilized if self.last_seen_reading else None
            ),
            "last_target_advertisement": self.last_target_advertisement,
            "gatt_status": self.gatt_status,
            "gatt_notifications": self.gatt_notifications,
            "last_error": self.last_error,
        }
