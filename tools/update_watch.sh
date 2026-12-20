#!/bin/bash
#
# update_watch.sh - Pair, connect, build, install, and grant permissions for the
#                   Galaxy Watch 9 Wear OS companion app (and optionally the S26 Ultra phone app).
#
# Key network note:
#   The Galaxy Watch 9 is on the "BlueLabs" Wi-Fi mesh (192.168.68.0/22, typically 192.168.68.86).
#   If this workstation's wlan0 is on "BlueLabs Starlink" (192.168.1.0/24), this script automatically
#   switches wlan0 to "BlueLabs" so Wireless ADB can reach 192.168.68.86.
#
# Usage:
#   ./tools/update_watch.sh [options]
#
# Options:
#   --ip <IP>                     Watch IP address (default: 192.168.68.86)
#   --port <PORT>                 Watch Wireless Debugging connect port (auto-discovered if omitted)
#   --pair <PAIR_PORT> <CODE>     Pair with the watch first using <IP>:<PAIR_PORT> and 6-digit <CODE>
#   --with-phone                  Also build and install the S26 Ultra phone app (:app:assembleDebug)
#   --skip-build                  Skip Gradle build and install the existing APK
#   --check-only                  Only connect and check watch permissions + recent logs (no build/install)
#   -h, --help                    Show this help message
#
# Examples:
#   ./tools/update_watch.sh
#   ./tools/update_watch.sh --port 43821
#   ./tools/update_watch.sh --pair 39589 432738 --port 43821
#   ./tools/update_watch.sh --with-phone
#

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
ANDROID_DIR="$PROJECT_ROOT/android"

WATCH_IP="${WATCH_IP:-192.168.68.86}"
WATCH_PORT="${WATCH_PORT:-}"
PAIR_PORT=""
PAIR_CODE=""
WITH_PHONE=false
SKIP_BUILD=false
CHECK_ONLY=false
WIFI_SSID="${WIFI_SSID:-BlueLabs}"
WIFI_SUBNET_PREFIX="192.168.68."
PACKAGE_NAME="org.blue_labs.bodylanguage"

WATCH_PERMISSIONS=(
    "android.permission.ACTIVITY_RECOGNITION"
    "android.permission.BODY_SENSORS"
    "android.permission.BODY_SENSORS_BACKGROUND"
    "android.permission.health.READ_HEART_RATE"
    "android.permission.health.READ_HEALTH_DATA_IN_BACKGROUND"
)

usage() {
    sed -n '2,29p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 0
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --ip)
            WATCH_IP="$2"
            shift 2
            ;;
        --port)
            WATCH_PORT="$2"
            shift 2
            ;;
        --pair)
            PAIR_PORT="$2"
            PAIR_CODE="$3"
            shift 3
            ;;
        --with-phone)
            WITH_PHONE=true
            shift
            ;;
        --skip-build)
            SKIP_BUILD=true
            shift
            ;;
        --check-only)
            CHECK_ONLY=true
            shift
            ;;
        -h|--help)
            usage
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage
            ;;
    esac
done

echo "==> [1/6] Checking Wi-Fi network for watch subnet ($WIFI_SUBNET_PREFIX*)..."
if ! ip -4 addr show dev wlan0 2>/dev/null | grep -q "$WIFI_SUBNET_PREFIX"; then
    echo "    wlan0 is not on $WIFI_SUBNET_PREFIX* — switching wlan0 to '$WIFI_SSID'..."
    nmcli connection up "$WIFI_SSID" >/dev/null
    sleep 2
fi
WLAN_IP="$(ip -4 -o addr show dev wlan0 | awk '{print $4}' | head -n1 || true)"
echo "    wlan0 IPv4: ${WLAN_IP:-unknown}"

if [[ "$CHECK_ONLY" == false && "$SKIP_BUILD" == false ]]; then
    echo "==> [2/6] Building Gradle target(s)..."
    GRADLE_TASKS=(":wear:assembleDebug")
    if [[ "$WITH_PHONE" == true ]]; then
        GRADLE_TASKS+=(":app:assembleDebug")
    fi
    (cd "$ANDROID_DIR" && ./gradlew "${GRADLE_TASKS[@]}")
else
    echo "==> [2/6] Skipping Gradle build."
fi

if [[ "$CHECK_ONLY" == false && "$WITH_PHONE" == true ]]; then
    PHONE_SERIAL="$(adb devices | awk '$2 == "device" && $1 !~ /:/ {print $1; exit}')"
    if [[ -n "$PHONE_SERIAL" ]]; then
        echo "    Installing phone APK onto $PHONE_SERIAL..."
        adb -s "$PHONE_SERIAL" install -r "$ANDROID_DIR/app/build/outputs/apk/debug/app-debug.apk"
        adb -s "$PHONE_SERIAL" shell am start -n "$PACKAGE_NAME/.MainActivity" >/dev/null || true
    else
        echo "    WARNING: --with-phone specified, but no USB phone device was found in 'adb devices'."
    fi
fi

if [[ -n "$PAIR_PORT" && -n "$PAIR_CODE" ]]; then
    echo "==> [3/6] Pairing with watch at $WATCH_IP:$PAIR_PORT (code: $PAIR_CODE)..."
    adb pair "$WATCH_IP:$PAIR_PORT" "$PAIR_CODE"
else
    echo "==> [3/6] Skipping ADB pairing (pass --pair <PAIR_PORT> <CODE> if watch needs re-pairing)."
fi

echo "==> [4/6] Connecting to watch at $WATCH_IP..."
EXISTING_SERIAL="$(adb devices | awk -v ip="$WATCH_IP:" '$1 ~ "^"ip && $2 == "device" {print $1; exit}')"

if [[ -n "$EXISTING_SERIAL" && -z "$WATCH_PORT" ]]; then
    WATCH_SERIAL="$EXISTING_SERIAL"
    echo "    Already connected to $WATCH_SERIAL"
else
    if [[ -z "$WATCH_PORT" ]]; then
        echo "    Auto-discovering open Wireless ADB port on $WATCH_IP (30000-49999)..."
        OPEN_PORTS="$(python3 - "$WATCH_IP" <<'PY'
import socket, sys
from concurrent.futures import ThreadPoolExecutor

ip = sys.argv[1]
def probe(port: int):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.25)
    try:
        if s.connect_ex((ip, port)) == 0:
            return port
    finally:
        s.close()
    return None

with ThreadPoolExecutor(max_workers=256) as ex:
    found = [p for p in ex.map(probe, range(30000, 50000)) if p is not None]
print(" ".join(str(p) for p in found))
PY
)"
        if [[ -z "$OPEN_PORTS" ]]; then
            echo "ERROR: Could not find an open Wireless Debugging port on $WATCH_IP." >&2
            echo "Note: Wear OS puts Wi-Fi / Wireless Debugging to sleep when the watch screen sleeps." >&2
            echo "Wake the watch screen and open Settings -> Developer options -> Wireless debugging, then re-run:" >&2
            echo "  ./tools/update_watch.sh --skip-build" >&2
            exit 1
        fi
        for candidate in $OPEN_PORTS; do
            if adb connect "$WATCH_IP:$candidate" | grep -qE "connected to|already connected"; then
                if adb -s "$WATCH_IP:$candidate" get-state >/dev/null 2>&1; then
                    WATCH_PORT="$candidate"
                    break
                fi
            fi
        done
        if [[ -z "$WATCH_PORT" ]]; then
            echo "ERROR: Open port(s) found on $WATCH_IP ($OPEN_PORTS), but 'adb connect' was rejected." >&2
            echo "The watch likely needs pairing first: open 'Pair new device' on the watch and run:" >&2
            echo "  ./tools/update_watch.sh --skip-build --pair <PAIR_PORT> <6_DIGIT_CODE>" >&2
            exit 1
        fi
    else
        adb connect "$WATCH_IP:$WATCH_PORT"
    fi
    WATCH_SERIAL="$WATCH_IP:$WATCH_PORT"
fi

echo "    Connected watch serial: $WATCH_SERIAL"

if [[ "$CHECK_ONLY" == false ]]; then
    echo "==> [5/6] Installing watch APK onto $WATCH_SERIAL..."
    adb -s "$WATCH_SERIAL" install -r "$ANDROID_DIR/wear/build/outputs/apk/debug/wear-debug.apk"
else
    echo "==> [5/6] Skipping APK install (--check-only)."
fi

echo "==> [6/6] Granting & verifying watch permissions on $WATCH_SERIAL..."
for perm in "${WATCH_PERMISSIONS[@]}"; do
    adb -s "$WATCH_SERIAL" shell pm grant "$PACKAGE_NAME" "$perm" 2>/dev/null || true
done

echo "    Runtime permission state on watch:"
adb -s "$WATCH_SERIAL" shell "dumpsys package $PACKAGE_NAME | grep -E 'ACTIVITY_RECOGNITION|BODY_SENSORS|READ_HEART_RATE|READ_HEALTH_DATA_IN_BACKGROUND'" || true

echo "    Waking WearMainActivity to register passive listener & flush sensors..."
adb -s "$WATCH_SERIAL" shell am start -n "$PACKAGE_NAME/.WearMainActivity" >/dev/null
sleep 3

echo "    Recent BodyLanguageWear logcat:"
timeout 5 adb -s "$WATCH_SERIAL" logcat -d -s BodyLanguageWear:I | tail -n 10 || true

# Disconnect the Wi-Fi ADB socket cleanly so when the watch screen sleeps,
# a half-open TCP connection does not block future local adb commands.
timeout 3 adb disconnect "$WATCH_SERIAL" >/dev/null 2>&1 || true

echo "Done! Watch ($WATCH_SERIAL) is updated, permissions granted, and streaming."
