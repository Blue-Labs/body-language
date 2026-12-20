"""Parsers for Ablegrid A-Scale X GATT notifications.

The advertisement is only a beacon. Fitdays / Icomon scales send the live
weight on service 0xFFB0 characteristic 0xFFB2, and the locked result on 0xFFB3.
"""

FFB0 = "0000ffb0-0000-1000-8000-00805f9b34fb"
FFB2 = "0000ffb2-0000-1000-8000-00805f9b34fb"
FFB3 = "0000ffb3-0000-1000-8000-00805f9b34fb"


def _plausible_kg(raw: int) -> float | None:
    """Accept grams, or grams with the 0x680000 prefix some Icomon scales set."""
    if raw >= 0x680000:
        raw -= 0x680000
    kilograms = raw / 1000.0
    if 10.0 < kilograms <= 300.0:
        return round(kilograms, 2)
    return None


def parse_fitdays_notification(data: bytes) -> tuple[float, bool] | None:
    """Return ``(weight_kg, is_stabilized)`` from an FFB2 or FFB3 notification.

    Bytes 6..8, or bytes 10..12 on the longer final frame, are a 24-bit
    big-endian gram count. Byte 4 is 0x02 or 0x04 when the display has locked,
    and frame type 0xA3 is the final result. Frame type 0xA1 is an idle/device
    handshake packet and never carries a weight measurement.
    """
    if len(data) < 9:
        return None

    frame_type = data[3]
    if frame_type == 0xA1:
        return None

    candidates = [int.from_bytes(data[6:9], byteorder="big") & 0x03FFFF]
    if len(data) >= 13:
        candidates.append(int.from_bytes(data[10:13], byteorder="big") & 0x03FFFF)

    weight_kg: float | None = None
    for raw in candidates:
        weight_kg = _plausible_kg(raw)
        if weight_kg is not None:
            break
    if weight_kg is None:
        return None

    state = data[4]
    is_stabilized = state in (0x02, 0x04) or frame_type in (0xA3, 0x02)
    return weight_kg, is_stabilized


def is_scale_idle_notification(data: bytes) -> bool:
    """True when the scale is awake and reporting no load (<= 10 kg or 0xA1 idle frame).

    The captured empty frame is type 0xA2, state 0x01, with the gram fields
    at zero, or type 0xA1 device greeting when connected with no load.
    Staying connected to those frames keeps the scale from sleeping.
    """
    if len(data) < 9:
        return False
    return parse_fitdays_notification(data) is None
