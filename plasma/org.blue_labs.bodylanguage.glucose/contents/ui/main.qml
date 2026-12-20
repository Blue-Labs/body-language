pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasmoid

PlasmoidItem {
    id: root

    property int valueMgDl: 0
    property real valueMmol: 0
    property string trendArrow: "→"
    property string displayText: "—"
    property bool stale: true
    property bool inRange: true
    property string statusLabel: ""
    property int tirToday: -1
    property int ageSeconds: -1
    property string errorText: ""
    property bool hovered: false
    property string localToken: ""
    property string localServerUrl: ""

    readonly property string serverUrl: {
        const configured = (Plasmoid.configuration.serverUrl || "").replace(/\/$/, "")
        if (configured.length > 0) {
            return configured
        }
        return root.localServerUrl || "https://bodylanguage.blue-labs.org"
    }
    readonly property string apiToken: Plasmoid.configuration.apiToken || root.localToken
    readonly property int refreshSeconds: Math.max(15, Plasmoid.configuration.refreshSeconds || 30)
    readonly property bool useMmol: Plasmoid.configuration.glucoseUnit === "mmol/L"
    readonly property bool hideValue: Plasmoid.configuration.hideValue
    readonly property string compactLabel: {
        if (root.errorText && root.valueMgDl === 0) {
            return "BG —"
        }
        if (root.hideValue && !root.hovered) {
            return "BG"
        }
        if (root.useMmol) {
            return root.valueMmol.toFixed(1) + " " + root.trendArrow
        }
        return root.valueMgDl + " " + root.trendArrow
    }
    readonly property color readingColor: {
        if (root.errorText) {
            return Kirigami.Theme.disabledTextColor
        }
        if (root.stale) {
            return Kirigami.Theme.disabledTextColor
        }
        if (root.valueMgDl > 0 && root.valueMgDl < 70) {
            return Kirigami.Theme.negativeTextColor
        }
        if (!root.inRange) {
            return Kirigami.Theme.neutralTextColor
        }
        return Kirigami.Theme.positiveTextColor
    }

    Plasmoid.backgroundHints: PlasmaCore.Types.DefaultBackground
    preferredRepresentation: compactRepresentation
    toolTipMainText: "Body Language Glucose"
    toolTipSubText: root.errorText || (root.displayText + (root.stale ? " · stale" : ""))

    compactRepresentation: MouseArea {
        id: compactRoot
        Layout.minimumWidth: compactLabelItem.implicitWidth + Kirigami.Units.smallSpacing * 2
        Layout.preferredWidth: Layout.minimumWidth
        hoverEnabled: true
        onContainsMouseChanged: root.hovered = containsMouse
        onClicked: root.expanded = !root.expanded

        Text {
            id: compactLabelItem
            anchors.centerIn: parent
            text: root.compactLabel
            color: root.readingColor
            font.bold: true
            font.pixelSize: Math.max(12, compactRoot.height * 0.55)
        }
    }

    fullRepresentation: ColumnLayout {
        Layout.minimumWidth: Kirigami.Units.gridUnit * 14
        Layout.minimumHeight: Kirigami.Units.gridUnit * 10
        spacing: Kirigami.Units.smallSpacing

        Text {
            Layout.fillWidth: true
            text: "Dexcom G7"
            color: Kirigami.Theme.textColor
            font.bold: true
        }
        Text {
            Layout.fillWidth: true
            text: root.useMmol ? (root.valueMmol.toFixed(1) + " mmol/L " + root.trendArrow)
                               : (root.valueMgDl + " mg/dL " + root.trendArrow)
            color: root.readingColor
            font.pixelSize: Kirigami.Units.gridUnit * 2
            font.bold: true
        }
        Text {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            color: Kirigami.Theme.textColor
            text: root.errorText ? root.errorText
                 : ((root.stale ? "Stale reading" : "Live reading")
                    + (root.ageSeconds >= 0 ? " · " + Math.round(root.ageSeconds / 60) + " min ago" : "")
                    + (root.statusLabel ? " · " + root.statusLabel : "")
                    + (root.tirToday >= 0 ? " · TIR today " + root.tirToday + "%" : ""))
        }
        Text {
            Layout.fillWidth: true
            text: "Open Body Language"
            color: Kirigami.Theme.linkColor
            font.underline: true
            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: Qt.openUrlExternally(root.serverUrl)
            }
        }
    }

    function loadLocalConfig() {
        const xhr = new XMLHttpRequest()
        xhr.open("GET", "file:///home/david/.config/body-language/glucose-widget.json")
        xhr.onreadystatechange = function() {
            if (xhr.readyState !== XMLHttpRequest.DONE) {
                return
            }
            if (xhr.status !== 200 && xhr.status !== 0) {
                return
            }
            try {
                const payload = JSON.parse(xhr.responseText)
                if (payload.api_token) {
                    root.localToken = payload.api_token
                }
                if (payload.server_url) {
                    root.localServerUrl = payload.server_url
                }
                root.refreshReading()
            } catch (err) {
                root.refreshReading()
            }
        }
        xhr.send()
    }

    function refreshReading() {
        if (!root.apiToken) {
            root.errorText = "Generate a personal access token in Body Language settings"
            return
        }
        const xhr = new XMLHttpRequest()
        xhr.open("GET", root.serverUrl + "/api/v1/glucose/current")
        xhr.setRequestHeader("Authorization", "Bearer " + root.apiToken)
        xhr.setRequestHeader("Accept", "application/json")
        xhr.onreadystatechange = function() {
            if (xhr.readyState !== XMLHttpRequest.DONE) {
                return
            }
            if (xhr.status !== 200) {
                root.errorText = "Glucose unavailable (" + xhr.status + ")"
                return
            }
            try {
                const payload = JSON.parse(xhr.responseText)
                root.valueMgDl = payload.value_mg_dl
                root.valueMmol = payload.value_mmol_l
                root.trendArrow = payload.trend_arrow || "→"
                root.displayText = payload.display || root.compactLabel
                root.stale = !!payload.stale
                root.inRange = payload.in_range !== false
                root.statusLabel = payload.status_label || ""
                root.tirToday = payload.tir_today_pct === null ? -1 : payload.tir_today_pct
                root.ageSeconds = payload.age_seconds === null ? -1 : payload.age_seconds
                root.errorText = ""
            } catch (err) {
                root.errorText = "Bad glucose payload"
            }
        }
        xhr.send()
    }

    Timer {
        interval: root.refreshSeconds * 1000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: root.refreshReading()
    }

    Component.onCompleted: root.loadLocalConfig()
    onApiTokenChanged: root.refreshReading()
    onServerUrlChanged: root.refreshReading()
}
