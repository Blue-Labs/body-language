#!/bin/bash
# Install or upgrade the Body Language glucose Plasma widget for the current user.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
PACKAGE_DIR="${PROJECT_ROOT}/plasma/org.blue_labs.bodylanguage.glucose"
PLUGIN_ID="org.blue_labs.bodylanguage.glucose"

if ! command -v kpackagetool6 >/dev/null; then
    echo "kpackagetool6 is required to install the Plasma widget." >&2
    exit 1
fi

if kpackagetool6 --type Plasma/Applet --show "${PLUGIN_ID}" >/dev/null 2>&1; then
    kpackagetool6 --type Plasma/Applet --upgrade "${PACKAGE_DIR}"
else
    kpackagetool6 --type Plasma/Applet --install "${PACKAGE_DIR}"
fi

echo "Installed ${PLUGIN_ID}"
echo "Generate a personal access token in Body Language Profile settings, then paste it into the widget."
echo "Add it from the panel widget picker: Body Language Glucose"
