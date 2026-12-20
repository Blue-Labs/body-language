# Workstation Keyboard Daemon & S26 Ultra Health Connect Gateway

Body Language correlates your metabolic telemetry (Dexcom G7 glucose + Galaxy Watch 9 heart rate/steps) with physical posture (`AT_KEYBOARD`, `FAT_ASS_IN_CHAIR`, `MOWING_LAWN`, `ACTIVE_WALKING`).

---

## 1. Linux Workstation Activity Daemon (`AT_KEYBOARD` vs `FAT_ASS_IN_CHAIR`)

To detect when you are actively typing vs. sitting idle in your chair without logging actual keystrokes (privacy-preserving count only), run a lightweight systemd user timer or background task that posts stroke counts to `/api/v1/ingest/context`:

```bash
curl -X POST https://bodylanguage.blue-labs.org/api/v1/ingest/context \
  -H "Content-Type: application/json" \
  -d '{
    "keyboard_strokes_per_min": 142,
    "workstation_idle_seconds": 0,
    "android_activity": "STILL",
    "source": "linux_workstation_daemon"
  }'
```

---

## 2. Samsung S26 Ultra (Watch 9 + GPS Geofence Webhook)

When you are away from home or outside mowing the lawn, your S26 Ultra pushes Health Connect batches (`heart_rate`, `spo2`, `steps`) and GPS coordinates to `/api/v1/ingest/s26-batch` and `/api/v1/ingest/context`.

If `lon`/`lat` falls inside your `Front Lawn` polygon while Watch 9 steps/HR are elevated, Body Language automatically classifies the posture as `MOWING_LAWN` and broadcasts the update over WebSockets to all connected HUD viewers.
