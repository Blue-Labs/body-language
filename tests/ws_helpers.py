"""WebSocket test helpers."""


def drain_snapshot(ws) -> None:
    """Discard the reconnect snapshot that follows the presence roster."""
    while True:
        packet = ws.receive_json()
        if packet.get("target_id") == "snapshot-sync":
            return
