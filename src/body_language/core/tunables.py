"""Runtime database-driven Tunables Registry with Pydantic type coercion and PostgreSQL LISTEN/NOTIFY."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Literal

import asyncpg
from pydantic import Field

from body_language.core.crypto import UTCModel

type TunableValueType = Literal["int", "float", "bool", "string", "json"]
type TunableChangeCallback = Callable[["TunableEntry", Any, Any], Awaitable[None]]

SECRET_TUNABLE_KEYS = frozenset({"ai.gemini_api_key"})


def is_secret_tunable(key: str) -> bool:
    """Returns True when a tunable stores a write-only secret."""
    return key in SECRET_TUNABLE_KEYS


def public_tunable_value(entry: "TunableEntry") -> Any:
    """Returns a display-safe tunable value that never reveals stored secrets."""
    if is_secret_tunable(entry.key):
        return "Set" if str(entry.value or "").strip() else "Not set"
    return entry.coerced_value()


class TunableEntry(UTCModel):
    """Represents a single row in the PostgreSQL `tunables` meta table."""

    key: str = Field(..., min_length=3, max_length=120)
    category: str = Field(default="general", max_length=64)
    value: Any
    value_type: TunableValueType
    description: str = ""
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def coerced_value(self) -> Any:
        if self.value_type == "int":
            return int(self.value)
        if self.value_type == "float":
            return float(self.value)
        if self.value_type == "bool":
            if isinstance(self.value, bool):
                return self.value
            if isinstance(self.value, str):
                return self.value.strip().lower() in {"1", "true", "yes", "on"}
            return bool(self.value)
        if self.value_type == "string":
            return str(self.value)
        return self.value

    def public_value(self) -> Any:
        """Returns the value safe to show in the HUD, APIs, and WebSocket packets."""
        return public_tunable_value(self)


class TunablesRegistry:
    """In-memory hot cache backed by the PostgreSQL `tunables` table and `LISTEN tunables_updated`."""

    CHANNEL_NAME: str = "tunables_updated"

    def __init__(self) -> None:
        self._cache: dict[str, TunableEntry] = {}
        self._listeners: list[TunableChangeCallback] = []
        self._stop_event = asyncio.Event()
        self._listen_task: asyncio.Task[None] | None = None
        self._pending_tasks: set[asyncio.Task[Any]] = set()
        self.listener_status: Literal["idle", "listening", "disconnected", "stopped"] = "idle"

    def add_listener(self, callback: TunableChangeCallback) -> None:
        """Registers an async callback invoked whenever a tunable's coerced value changes."""
        self._listeners.append(callback)

    def seed_in_memory(self, entry: TunableEntry) -> None:
        entry.coerced_value()
        self._cache[entry.key] = entry

    def get(self, key: str, default: Any = None) -> Any:
        entry = self._cache.get(key)
        if entry is None:
            return default
        return entry.coerced_value()

    def all_entries(self) -> list[TunableEntry]:
        return list(self._cache.values())

    async def _notify_listeners(self, entry: TunableEntry, old_value: Any, new_value: Any) -> None:
        for callback in self._listeners:
            await callback(entry, old_value, new_value)

    async def apply_entry(
        self, entry: TunableEntry, trigger_callbacks: bool = True
    ) -> tuple[TunableEntry, bool]:
        """Updates the in-memory cache for `entry` and triggers listeners if the value changed."""
        new_coerced = entry.coerced_value()
        existing = self._cache.get(entry.key)
        old_coerced = existing.coerced_value() if existing is not None else None
        changed = existing is None or old_coerced != new_coerced
        self._cache[entry.key] = entry
        if changed and trigger_callbacks:
            await self._notify_listeners(entry, old_coerced, new_coerced)
        return entry, changed

    async def update_key(
        self,
        key: str,
        value: Any,
        now_utc: datetime | None = None,
        trigger_callbacks: bool = True,
    ) -> TunableEntry:
        """Updates an existing tunable key in memory and notifies registered listeners."""
        existing = self._cache.get(key)
        if existing is None:
            raise KeyError(f"Tunable '{key}' not found")
        ts = now_utc or datetime.now(UTC)
        updated = existing.model_copy(update={"value": value, "updated_at": ts})
        await self.apply_entry(updated, trigger_callbacks=trigger_callbacks)
        return updated

    async def handle_notify_payload(self, raw_payload: str) -> TunableEntry | None:
        """Parses a PostgreSQL `pg_notify('tunables_updated', row_to_json(NEW)::text)` payload
        and propagates any value change to registered listeners.
        """
        if not raw_payload or not raw_payload.strip():
            return None
        try:
            data = json.loads(raw_payload)
        except json.JSONDecodeError:
            return None

        if not isinstance(data, dict) or "key" not in data:
            return None

        key = str(data["key"])
        existing = self._cache.get(key)
        raw_vtype = str(data.get("value_type") or (existing.value_type if existing else "string"))
        if raw_vtype == "str":
            raw_vtype = "string"
        vtype: TunableValueType = (
            raw_vtype  # type: ignore[assignment]
            if raw_vtype in {"int", "float", "bool", "string", "json"}
            else "string"
        )
        raw_updated_at = data.get("updated_at")
        updated_at = (
            datetime.fromisoformat(raw_updated_at)
            if isinstance(raw_updated_at, str)
            else datetime.now(UTC)
        )
        entry = TunableEntry(
            key=key,
            category=str(data.get("category") or (existing.category if existing else "general")),
            value=data.get("value"),
            value_type=vtype,
            description=str(data.get("description") or (existing.description if existing else "")),
            updated_at=updated_at,
        )
        await self.apply_entry(entry, trigger_callbacks=True)
        return entry

    def _on_pg_notification(
        self,
        connection: Any,
        pid: int,
        channel: str,
        payload: str,
    ) -> None:
        """Synchronous callback invoked by asyncpg when `NOTIFY tunables_updated` arrives."""
        task = asyncio.create_task(self.handle_notify_payload(payload))
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)

    @staticmethod
    def _normalize_asyncpg_dsn(database_url: str) -> str:
        if database_url.startswith("postgresql+asyncpg://"):
            return "postgresql://" + database_url.removeprefix("postgresql+asyncpg://")
        return database_url

    async def _run_pg_listener_loop(self, database_url: str) -> None:
        """Maintains a dedicated asyncpg connection listening to `tunables_updated`."""
        dsn = self._normalize_asyncpg_dsn(database_url)
        while not self._stop_event.is_set():
            conn: asyncpg.Connection | None = None
            try:
                conn = await asyncpg.connect(dsn, timeout=5.0)
                await conn.add_listener(self.CHANNEL_NAME, self._on_pg_notification)
                self.listener_status = "listening"
                while not self._stop_event.is_set() and not conn.is_closed():
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=15.0)
                    except TimeoutError:
                        await conn.execute("SELECT 1")
            except asyncio.CancelledError:
                self.listener_status = "stopped"
                raise
            except Exception:
                self.listener_status = "disconnected"
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5.0)
                except TimeoutError:
                    pass
            finally:
                if conn is not None and not conn.is_closed():
                    try:
                        await conn.remove_listener(self.CHANNEL_NAME, self._on_pg_notification)
                    except Exception:
                        pass
                    try:
                        await conn.close()
                    except Exception:
                        pass
        self.listener_status = "stopped"

    async def start_pg_listener(self, database_url: str) -> None:
        """Starts the non-blocking PostgreSQL `LISTEN tunables_updated` background task."""
        if self._listen_task is not None and not self._listen_task.done():
            return
        self._stop_event.clear()
        self._listen_task = asyncio.create_task(self._run_pg_listener_loop(database_url))

    async def stop_pg_listener(self) -> None:
        """Stops the PostgreSQL `LISTEN tunables_updated` background task cleanly."""
        self._stop_event.set()
        if self._listen_task is not None:
            self._listen_task.cancel()
            try:
                await self._listen_task
            except asyncio.CancelledError:
                pass
            self._listen_task = None
        if self._pending_tasks:
            await asyncio.gather(*self._pending_tasks, return_exceptions=True)
        self.listener_status = "stopped"
