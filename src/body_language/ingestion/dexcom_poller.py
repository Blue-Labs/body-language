"""Dexcom G7 Ingestion Service supporting live pydexcom polling and Clarity CSV historical imports."""

import asyncio
import csv
import io
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field
from pydexcom import Dexcom
from pydexcom.errors import DexcomError

from body_language.core.crypto import UTCModel
from body_language.core.units import convert_glucose
from body_language.core.websocket_bus import ConnectionHub, TelemetryPacket
from body_language.db.repository import TelemetryRepository

DEXCOM_HTTP_TIMEOUT_SECONDS = 20.0
DEXCOM_POLL_TIMEOUT_SECONDS = 30.0


class _TimeoutDexcom(Dexcom):
    """Dexcom Share client that enforces a per-request HTTP timeout on its requests.Session."""

    def _get_session(self) -> None:
        raw_request = self._session.request

        def _request_with_timeout(method: str, url: str, **kwargs: Any) -> Any:
            kwargs.setdefault("timeout", DEXCOM_HTTP_TIMEOUT_SECONDS)
            return raw_request(method, url, **kwargs)

        if not getattr(self._session, "_bluelabs_timeout_wrapped", False):
            self._session.request = _request_with_timeout  # type: ignore[method-assign]
            self._session._bluelabs_timeout_wrapped = True  # type: ignore[attr-defined]
        super()._get_session()


type TrendArrowSymbol = Literal["↑↑", "↑", "↗", "→", "↘", "↓", "↓↓", "?"]

DEXCOM_TREND_MAP: dict[str, TrendArrowSymbol] = {
    "DoubleUp": "↑↑",
    "SingleUp": "↑",
    "FortyFiveUp": "↗",
    "Flat": "→",
    "FortyFiveDown": "↘",
    "SingleDown": "↓",
    "DoubleDown": "↓↓",
}


class NormalizedGlucoseReading(UTCModel):
    """Canonical UTC glucose reading ready for TimescaleDB insertion and WebSocket dispatch."""

    time: datetime
    user_id: UUID
    value_mg_dl: int = Field(..., ge=20, le=600)
    value_mmol_l: float
    trend_arrow: TrendArrowSymbol = "→"
    source: str = "dexcom_g7"


def parse_dexcom_clarity_csv(csv_content: str, user_id: UUID) -> list[NormalizedGlucoseReading]:
    """Parses an exported Dexcom Clarity CSV into canonical UTC NormalizedGlucoseReading objects."""
    reader = csv.DictReader(io.StringIO(csv_content))
    readings: list[NormalizedGlucoseReading] = []

    for row in reader:
        event_type = (row.get("Event Type") or "").strip()
        if event_type != "EGV":
            continue

        raw_ts = (row.get("Timestamp (YYYY-MM-DDThh:mm:ss)") or "").strip()
        raw_val = (row.get("Glucose Value (mg/dL)") or "").strip()
        raw_rate = (row.get("Rate of Change (mg/dL/min)") or "").strip()

        if not raw_ts or not raw_val:
            continue

        # Handle "Low" / "High" Clarity strings
        if raw_val.lower() == "low":
            mg_dl = 39
        elif raw_val.lower() == "high":
            mg_dl = 401
        else:
            try:
                mg_dl = int(float(raw_val))
            except ValueError:
                continue

        dt = datetime.fromisoformat(raw_ts)
        mmol_l = convert_glucose(mg_dl, "mmol/L")

        arrow: TrendArrowSymbol = "→"
        if raw_rate:
            try:
                rate = float(raw_rate)
                if rate >= 3.0:
                    arrow = "↑↑"
                elif rate >= 2.0:
                    arrow = "↑"
                elif rate >= 1.0:
                    arrow = "↗"
                elif rate <= -3.0:
                    arrow = "↓↓"
                elif rate <= -2.0:
                    arrow = "↓"
                elif rate <= -1.0:
                    arrow = "↘"
            except ValueError:
                pass

        readings.append(
            NormalizedGlucoseReading(
                time=dt,
                user_id=user_id,
                value_mg_dl=mg_dl,
                value_mmol_l=mmol_l,
                trend_arrow=arrow,
                source="dexcom_clarity_csv",
            )
        )

    return readings


TREND_RATE_MGDL_PER_MIN: dict[str, float] = {
    "↑↑": 3.0,
    "↑": 2.0,
    "↗": 1.0,
    "→": 0.0,
    "↘": -1.0,
    "↓": -2.0,
    "↓↓": -3.0,
    "?": 0.0,
}


def arrow_for_trend(direction: str) -> TrendArrowSymbol:
    """Maps a Dexcom Share trend name onto the HUD arrow."""
    return DEXCOM_TREND_MAP.get(direction, "?")


def rate_for_arrow(arrow: str) -> float:
    """Approximate mg/dL per minute when Share does not send a numeric rate."""
    return TREND_RATE_MGDL_PER_MIN.get(arrow, 0.0)


def arrow_for_rate(rate: float) -> TrendArrowSymbol:
    """Maps a mg/dL-per-minute slope onto the HUD arrow."""
    if rate >= 3.0:
        return "↑↑"
    if rate >= 2.0:
        return "↑"
    if rate >= 1.0:
        return "↗"
    if rate <= -3.0:
        return "↓↓"
    if rate <= -2.0:
        return "↓"
    if rate <= -1.0:
        return "↘"
    return "→"


async def publish_glucose_reading(
    repository: TelemetryRepository,
    hub: ConnectionHub,
    profile_id: UUID,
    value_mg_dl: int,
    trend_arrow: str,
    rate_of_change: float,
    recorded_at: datetime,
    source: str = "dexcom_g7",
) -> None:
    """Stores one glucose reading and updates the glucose card and the twin if not older than current."""
    recorded = (
        recorded_at.astimezone(UTC) if recorded_at.tzinfo else recorded_at.replace(tzinfo=UTC)
    )
    snap = await repository.load_hud_snapshot(profile_id)
    current = snap.glucose_recorded_at
    is_newest = current is None or recorded >= current
    await repository.record_glucose(
        user_id=profile_id,
        value_mg_dl=value_mg_dl,
        trend_arrow=trend_arrow,
        rate_of_change=rate_of_change,
        recorded_at=recorded,
        source=source,
    )
    if is_newest:
        await hub.broadcast_to_profile(
            profile_id,
            TelemetryPacket(
                event_type="telemetry_scalar",
                target_id="glucose-current",
                domain="glucose",
                value=f"{value_mg_dl} mg/dL {trend_arrow}",
                recorded_at=recorded,
                extra={
                    "value_mg_dl": value_mg_dl,
                    "rate_of_change": rate_of_change,
                    "trend_arrow": trend_arrow,
                    "source": source,
                },
            ),
        )


class DexcomSharePoller:
    """Polls Dexcom Share for G7 readings, backfilling any recent gap and updating the glucose card."""

    def __init__(
        self,
        repository: TelemetryRepository,
        hub: ConnectionHub,
        profile_id: UUID,
        credentials: Callable[[], tuple[str, str] | None],
        poll_seconds: int = 300,
        region: str = "us",
        enabled: bool = True,
    ) -> None:
        self.repository = repository
        self.hub = hub
        self.profile_id = profile_id
        self.credentials = credentials
        self.poll_seconds = poll_seconds
        self.region = region
        self.enabled = enabled
        self.status = "idle"
        self.last_error: str | None = None
        self.last_mg_dl: int | None = None
        self.last_arrow: str | None = None
        self.last_recorded_at: datetime | None = None
        self._task: asyncio.Task[None] | None = None
        self._previous: tuple[datetime, int] | None = None
        self._client: _TimeoutDexcom | None = None
        self._client_creds: tuple[str, str, str] | None = None

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None
        self.status = "stopped"

    def _window_for_next_poll(self) -> tuple[int, int]:
        if self.last_recorded_at is None:
            return 1440, 288
        elapsed_minutes = max(
            1,
            int((datetime.now(UTC) - self.last_recorded_at).total_seconds() // 60),
        )
        minutes = min(1440, max(30, elapsed_minutes + 15))
        max_count = min(288, max(6, minutes // 5 + 3))
        return minutes, max_count

    async def poll_once(self) -> None:
        if not self.enabled:
            self.status = "disabled"
            return
        creds = self.credentials()
        if creds is None:
            self.status = "credentials_missing"
            self.last_error = "Dexcom Share username and password are not in the vault"
            return
        username, password = creds
        minutes, max_count = self._window_for_next_poll()
        try:
            fetched = await asyncio.wait_for(
                asyncio.to_thread(self._fetch, username, password, minutes, max_count),
                timeout=DEXCOM_POLL_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            self._client = None
            self.status = "error"
            self.last_error = (
                f"Dexcom Share poll timed out after {int(DEXCOM_POLL_TIMEOUT_SECONDS)}s"
            )
            return
        except (DexcomError, OSError) as exc:
            self._client = None
            self.status = "error"
            self.last_error = str(exc)
            return
        if fetched is None:
            readings: list[Any] = []
        elif isinstance(fetched, list):
            readings = fetched
        else:
            readings = [fetched]
        if not readings:
            self.status = "no_recent_reading"
            self.last_error = None
            return

        prepared: list[tuple[datetime, int, str, float, str]] = []
        for item in readings:
            arrow = arrow_for_trend(item.trend_direction)
            recorded_at = item.datetime.astimezone(UTC)
            rate = self._rate(recorded_at, int(item.value), arrow)
            prepared.append((recorded_at, int(item.value), arrow, rate, "dexcom_g7"))
            self._previous = (recorded_at, int(item.value))

        if len(prepared) > 1:
            await self.repository.record_history_batch(
                self.profile_id,
                glucose=prepared[:-1],
                vitals=[],
            )
        latest_at, latest_val, latest_arrow, latest_rate, latest_source = prepared[-1]
        await publish_glucose_reading(
            repository=self.repository,
            hub=self.hub,
            profile_id=self.profile_id,
            value_mg_dl=latest_val,
            trend_arrow=latest_arrow,
            rate_of_change=latest_rate,
            recorded_at=latest_at,
            source=latest_source,
        )
        self.last_mg_dl = latest_val
        self.last_arrow = latest_arrow
        self.last_recorded_at = latest_at
        self.last_error = None
        age = (datetime.now(UTC) - latest_at).total_seconds()
        self.status = "stale" if age > 15 * 60 else "ok"

    def _fetch(
        self,
        username: str,
        password: str,
        minutes: int = 1440,
        max_count: int = 288,
    ) -> list[Any]:
        target_creds = (username, password, self.region)
        if self._client is None or self._client_creds != target_creds:
            self._client = _TimeoutDexcom(
                username=username,
                password=password,
                region=self.region,
            )
            self._client_creds = target_creds
        try:
            readings = self._client.get_glucose_readings(
                minutes=minutes,
                max_count=max_count,
            )
        except Exception:
            self._client = _TimeoutDexcom(
                username=username,
                password=password,
                region=self.region,
            )
            self._client_creds = target_creds
            readings = self._client.get_glucose_readings(
                minutes=minutes,
                max_count=max_count,
            )
        return list(reversed(readings))

    def _rate(self, recorded_at: datetime, value: int, arrow: str) -> float:
        if self._previous is None:
            return rate_for_arrow(arrow)
        previous_at, previous_value = self._previous
        minutes = (recorded_at - previous_at).total_seconds() / 60.0
        if minutes < 1.0 or minutes > 20.0:
            return rate_for_arrow(arrow)
        return round((value - previous_value) / minutes, 2)

    async def _loop(self) -> None:
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.status = "error"
                self.last_error = str(exc)
            await asyncio.sleep(max(30, int(self.poll_seconds)))

    def snapshot_status(self) -> dict[str, object]:
        return {
            "status": self.status,
            "enabled": self.enabled,
            "region": self.region,
            "poll_seconds": self.poll_seconds,
            "last_mg_dl": self.last_mg_dl,
            "last_arrow": self.last_arrow,
            "last_recorded_at": (
                self.last_recorded_at.isoformat() if self.last_recorded_at else None
            ),
            "last_error": self.last_error,
        }


class DexcomShareFleet:
    """Runs one Dexcom Share poller per person who stored credentials."""

    def __init__(
        self,
        repository: TelemetryRepository,
        hub: ConnectionHub,
        poll_seconds: int = 300,
    ) -> None:
        self.repository = repository
        self.hub = hub
        self.poll_seconds = poll_seconds
        self._pollers: dict[UUID, DexcomSharePoller] = {}

    def poller_for(self, profile_id: UUID) -> DexcomSharePoller | None:
        return self._pollers.get(profile_id)

    def snapshot_status(self, profile_id: UUID) -> dict[str, object]:
        poller = self._pollers.get(profile_id)
        if poller is None:
            return {
                "status": "credentials_missing",
                "enabled": False,
                "region": "us",
                "poll_seconds": self.poll_seconds,
                "last_mg_dl": None,
                "last_arrow": None,
                "last_recorded_at": None,
                "last_error": "Dexcom Share username and password are not in Security",
            }
        return poller.snapshot_status()

    async def upsert(
        self,
        profile_id: UUID,
        credentials: Callable[[], tuple[str, str] | None],
        region: str,
        enabled: bool,
    ) -> None:
        poller = self._pollers.get(profile_id)
        if poller is None:
            poller = DexcomSharePoller(
                repository=self.repository,
                hub=self.hub,
                profile_id=profile_id,
                credentials=credentials,
                poll_seconds=self.poll_seconds,
                region=region,
                enabled=enabled,
            )
            self._pollers[profile_id] = poller
        else:
            poller.credentials = credentials
            poller.region = region
            poller.enabled = enabled
            poller.poll_seconds = self.poll_seconds
        if enabled:
            await poller.start()
        else:
            await poller.stop()
            poller.status = "disabled"

    async def stop(self) -> None:
        for poller in list(self._pollers.values()):
            await poller.stop()
