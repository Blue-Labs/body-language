# Galaxy Watch 9 Wireless ADB, Updates & Permission Management Guide

This document covers how to pair, connect, update, and manage permissions for the **Body Language** Wear OS companion app (`android/wear`) on the Galaxy Watch 9.

---

## 1. Network Requirement (`BlueLabs` Wi-Fi Subnet)

The Galaxy Watch 9 connects to the **`BlueLabs`** Wi-Fi mesh (`192.168.68.0/22`) and is typically assigned:

* **Watch IP Address:** `192.168.68.86`

> **Important:** If the Linux workstation's `wlan0` interface is connected to `BlueLabs Starlink` (`192.168.1.0/24`), packets to `192.168.68.86` will not route to the watch.
> Always ensure `wlan0` is on the **`BlueLabs`** Wi-Fi connection before using Wireless ADB (`./tools/update_watch.sh` checks and switches `wlan0` automatically via `nmcli connection up BlueLabs`).

---

## 2. One-Command Update Script (`./tools/update_watch.sh`)

Use `./tools/update_watch.sh` to handle the entire workflow—switching Wi-Fi to `BlueLabs`, auto-discovering the watch's open Wireless Debugging port, optionally pairing, building `:wear:assembleDebug`, installing the APK, granting all 5 health/sensor permissions via `pm grant`, waking the listener, and verifying `BodyLanguageWear` logs:

```bash
# Standard build + install + permission grant + verification (auto-discovers port on 192.168.68.86)
./tools/update_watch.sh

# Also build and install the S26 Ultra phone app (:app:assembleDebug) in the same run
./tools/update_watch.sh --with-phone

# If the watch needs pairing again (from "Pair new device" on the watch):
./tools/update_watch.sh --pair <PAIR_PORT> <6_DIGIT_CODE>

# If you already know the connect port:
./tools/update_watch.sh --port 43821

# Only check permissions and recent watch logs without rebuilding:
./tools/update_watch.sh --check-only
```

---

## 3. How Wireless Debugging Ports Work on the Watch

On the watch under **Settings → Developer options → Wireless debugging**:

1. **Main Wireless Debugging Screen (Connect Port):**
   * Shows the IP and port under *IP address & port* (e.g., `192.168.68.86:43821`).
   * This port changes whenever Wireless Debugging or Wi-Fi is toggled off/on. `./tools/update_watch.sh` automatically scans `192.168.68.86` (`30000–49999`) to find the active connect port if `--port` is omitted.
2. **Pair New Device Screen (Pairing Port + 6-Digit Code):**
   * Tapping **Pair new device** opens a temporary dialog with a **different port** (e.g., `192.168.68.86:39589`) and a 6-digit pairing code.
   * Keep that dialog open on the watch while running:
     ```bash
     ./tools/update_watch.sh --pair 39589 432738
     ```

---

## 4. Managing Watch App Permissions from the Phone (Instead of the Watch Screen)

You do **not** have to navigate the tiny watch settings screen to manage permissions. You have three easier ways:

### Option A: Via the Samsung Galaxy Wearable App on Your S26 Ultra
1. Open the **Galaxy Wearable** app on your phone (or tap **Manage Watch App Permissions (Phone)** inside the Body Language phone app).
2. Go to **Watch settings → Apps → App list → Body Language → Permissions**.
3. Toggle on:
   * **Physical activity** (`Allow`)
   * **Health / Sensors (Heart rate)** (`Allow all the time`)

### Option B: Via the Body Language Phone App (`MainActivity`)
* **Watch Status Line:** Shows live watch permission status (`Steps ✓ HR ✓ BG ✓`) and the latest heart rate BPM / step count received from the watch.
* **Ping / Sync Watch:** Sends a `/watch_command` (`sync_status`) message over the Wearable Data Layer to wake the watch service, re-register `StepPassiveListenerService`, flush sensors, and push fresh status back to the phone.
* **Manage Watch App Permissions (Phone):** Opens the Galaxy Wearable app on your phone **and** tells the watch to open its Body Language **App Permissions** settings screen directly.

### Option C: Automatically via `./tools/update_watch.sh`
Every run of `./tools/update_watch.sh` runs `adb shell pm grant` for all required Wear OS 5/6 permissions:
* `android.permission.ACTIVITY_RECOGNITION`
* `android.permission.BODY_SENSORS`
* `android.permission.BODY_SENSORS_BACKGROUND`
* `android.permission.health.READ_HEART_RATE`
* `android.permission.health.READ_HEALTH_DATA_IN_BACKGROUND`
