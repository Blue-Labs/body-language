"""Async WebSocket Event Bus for surgical DOM updates, 3D uniforms, and Google Docs-style presence."""

import asyncio
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import WebSocket
from pydantic import Field

from body_language.core.crypto import KeyHealthStatus, UTCModel

type PacketEventType = Literal[
    "telemetry_scalar",
    "presence_roster",
    "key_expiry_alert",
    "three_uniform_update",
    "meal_adjusted",
    "tunable_updated",
    "app_version_changed",
]
type PresenceDeviceKind = Literal["desktop", "handheld"]

_HANDHELD_UA_MARKERS = (
    "iphone",
    "ipod",
    "ipad",
    "android",
    "mobile",
    "tablet",
    "webos",
    "blackberry",
)


def classify_presence_device(
    device: str | None,
    user_agent: str | None,
) -> PresenceDeviceKind:
    """Maps a client hint or User-Agent onto the desktop vs phone/tablet buckets."""
    hinted = (device or "").strip().lower()
    if hinted == "handheld":
        return "handheld"
    if hinted == "desktop":
        return "desktop"
    ua = (user_agent or "").lower()
    if any(marker in ua for marker in _HANDHELD_UA_MARKERS):
        return "handheld"
    return "desktop"


class PresenceMember(UTCModel):
    """Represents one live HUD WebSocket session for a family/user viewer."""

    user_id: UUID
    display_name: str
    avatar_url: str | None = None
    viewing_profile_id: UUID
    role: Literal["owner", "viewer"]
    device_kind: PresenceDeviceKind = "desktop"
    connected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class PresenceDeviceCounts(UTCModel):
    """Counts concurrent desktop and phone/tablet sessions for one viewer."""

    desktop: int = 0
    handheld: int = 0


class PresenceRosterEntry(UTCModel):
    """One unique viewer in the top-right presence ring, with device totals."""

    user_id: UUID
    display_name: str
    avatar_url: str | None = None
    viewing_profile_id: UUID
    role: Literal["owner", "viewer"]
    devices: PresenceDeviceCounts = Field(default_factory=PresenceDeviceCounts)
    connected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class TelemetryPacket(UTCModel):
    """Surgical event packet targeting a single `[data-telemetry-id]` element or Three.js uniform."""

    event_type: PacketEventType
    target_id: str | None = None
    domain: str | None = None
    value: Any = None
    unit: str | None = None
    status_class: str | None = None
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    extra: dict[str, Any] = Field(default_factory=dict)


class ConnectionHub:
    """Manages active WebSocket clients, profile presence rooms, and concurrent non-blocking broadcasts."""

    def __init__(self) -> None:
        self._sockets: dict[UUID, set[WebSocket]] = {}
        self._presence: dict[int, PresenceMember] = {}

    async def connect(self, websocket: WebSocket, member: PresenceMember) -> None:
        await websocket.accept()
        profile_id = member.viewing_profile_id
        self._sockets.setdefault(profile_id, set()).add(websocket)
        self._presence[id(websocket)] = member
        await self.broadcast_presence(profile_id)

    async def disconnect(self, websocket: WebSocket) -> None:
        member = self._presence.pop(id(websocket), None)
        if member is not None:
            profile_id = member.viewing_profile_id
            bucket = self._sockets.get(profile_id)
            if bucket and websocket in bucket:
                bucket.remove(websocket)
            await self.broadcast_presence(profile_id)

    def active_presence(self, viewing_profile_id: UUID) -> list[PresenceRosterEntry]:
        """Returns one roster entry per viewer, with desktop and handheld session counts."""
        grouped: dict[UUID, PresenceRosterEntry] = {}
        for member in self._presence.values():
            if member.viewing_profile_id != viewing_profile_id:
                continue
            entry = grouped.get(member.user_id)
            if entry is None:
                entry = PresenceRosterEntry(
                    user_id=member.user_id,
                    display_name=member.display_name,
                    avatar_url=member.avatar_url,
                    viewing_profile_id=member.viewing_profile_id,
                    role=member.role,
                    connected_at=member.connected_at,
                )
                grouped[member.user_id] = entry
            if member.device_kind == "handheld":
                entry.devices.handheld += 1
            else:
                entry.devices.desktop += 1
        return list(grouped.values())

    async def broadcast_presence(self, viewing_profile_id: UUID) -> None:
        roster = [m.model_dump(mode="json") for m in self.active_presence(viewing_profile_id)]
        packet = TelemetryPacket(
            event_type="presence_roster",
            target_id="presence-avatar-strip",
            value=roster,
        )
        await self.broadcast_to_profile(viewing_profile_id, packet)

    async def broadcast_to_profile(self, profile_id: UUID, packet: TelemetryPacket) -> None:
        """Concurrently fans out packet to all sockets in the profile room with a 1.5s timeout."""
        sockets = list(self._sockets.get(profile_id, set()))
        if not sockets:
            return
        payload = packet.model_dump_json()
        stale: list[WebSocket] = []

        async def _send_one(ws: WebSocket) -> None:
            try:
                await asyncio.wait_for(ws.send_text(payload), timeout=1.5)
            except Exception:
                stale.append(ws)

        await asyncio.gather(*(_send_one(ws) for ws in sockets))
        for ws in stale:
            await self.disconnect(ws)

    async def push_key_expiry_alerts(self, profile_id: UUID, alerts: list[KeyHealthStatus]) -> None:
        actionable = [a.model_dump(mode="json") for a in alerts if a.state != "valid"]
        packet = TelemetryPacket(
            event_type="key_expiry_alert",
            target_id="avatar-key-badge",
            value=actionable,
        )
        await self.broadcast_to_profile(profile_id, packet)
