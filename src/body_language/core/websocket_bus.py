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


class PresenceMember(UTCModel):
    """Represents a live family/user viewer in the top-right presence avatar ring."""

    user_id: UUID
    display_name: str
    avatar_url: str | None = None
    viewing_profile_id: UUID
    role: Literal["owner", "viewer"]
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

    def active_presence(self, viewing_profile_id: UUID) -> list[PresenceMember]:
        """Returns deduplicated active viewers for a given profile."""
        seen: dict[UUID, PresenceMember] = {}
        for member in self._presence.values():
            if member.viewing_profile_id == viewing_profile_id:
                seen[member.user_id] = member
        return list(seen.values())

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
