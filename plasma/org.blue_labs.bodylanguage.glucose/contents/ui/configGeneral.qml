import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kcmutils as KCM

KCM.SimpleKCM {
    property alias cfg_serverUrl: serverUrlField.text
    property alias cfg_apiToken: apiTokenField.text
    property alias cfg_refreshSeconds: refreshSpin.value
    property alias cfg_glucoseUnit: unitCombo.currentText
    property alias cfg_hideValue: hideValueCheck.checked

    Kirigami.FormLayout {
        QQC2.TextField {
            id: serverUrlField
            Kirigami.FormData.label: "Server URL:"
        }
        QQC2.TextField {
            id: apiTokenField
            Kirigami.FormData.label: "Access token:"
            echoMode: TextInput.Password
        }
        QQC2.SpinBox {
            id: refreshSpin
            Kirigami.FormData.label: "Refresh seconds:"
            from: 15
            to: 300
        }
        QQC2.ComboBox {
            id: unitCombo
            Kirigami.FormData.label: "Glucose unit:"
            model: ["mg/dL", "mmol/L"]
        }
        QQC2.CheckBox {
            id: hideValueCheck
            Kirigami.FormData.label: "Privacy:"
            text: "Hide the number until hover"
        }
    }
}
