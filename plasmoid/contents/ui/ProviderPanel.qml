import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents3
ColumnLayout {
    id: root
    property string title: ""
    property var provider: ({})
    property string selectedAccount: ""
    property string piAccount: ""
    signal accountSelected(string email)
    readonly property var resets: provider.global_resets || ({})
    readonly property bool quotaUnavailable: provider.available === false && used("weekly") < 0 && used("current") < 0
    spacing: Kirigami.Units.smallSpacing
    Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.preferredWidth: 1; Layout.alignment: Qt.AlignTop
    function quota(name) { return provider[name] || {}; }
    function used(name) { return typeof quota(name).used === "number" ? quota(name).used : -1; }
    property QtObject resetIndicator: ResetIndicator { resets: root.resets }
    PlasmaComponents3.Label {
        text: root.title; font.bold: true; horizontalAlignment: Text.AlignHCenter; Layout.fillWidth: true
    }
    PlasmaComponents3.ComboBox {
        objectName: "accountSelector"
        visible: (root.provider.accounts || []).length > 0
        model: root.provider.accounts || []
        currentIndex: model.indexOf(root.selectedAccount)
        onActivated: function(index) { root.accountSelected(model[index]); }
        Accessible.name: i18n("%1 account", root.title)
        Layout.fillWidth: true; Layout.minimumWidth: 0
    }
    PlasmaComponents3.Label {
        objectName: "piAccount"
        visible: root.piAccount.length > 0
        text: i18n("Pi uses: %1", root.piAccount)
        color: root.piAccount === root.selectedAccount ? Kirigami.Theme.textColor : "#fdbc4b"
        opacity: 0.72; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideMiddle; Layout.fillWidth: true
    }
    PlasmaComponents3.Label {
        objectName: "quotaError"
        visible: root.quotaUnavailable
        text: root.provider.error || i18n("No quota data returned.")
        color: "#fdbc4b"; wrapMode: Text.WordWrap; Layout.fillWidth: true
    }
    RingGauge {
        objectName: "quotaGauge"
        visible: !root.quotaUnavailable
        Layout.alignment: Qt.AlignHCenter
        Layout.preferredWidth: Kirigami.Units.iconSizes.huge; Layout.preferredHeight: Layout.preferredWidth
        percent: root.used("weekly"); innerPercent: root.used("current")
        centerText: root.quota("weekly").days || "?"
        centerColor: root.resetIndicator.announced ? "#80f0ff" : Kirigami.Theme.textColor
        accentColor: root.quota("weekly").color || ""; innerAccentColor: root.quota("current").color || ""
    }
    PlasmaComponents3.Label {
        visible: !root.quotaUnavailable
        text: root.quota("weekly").reset_label || "--"; opacity: 0.72
        horizontalAlignment: Text.AlignHCenter; Layout.fillWidth: true
    }
    Repeater {
        model: root.quotaUnavailable ? [] : provider.rows || (root.used("current") < 0 ? [{"key": "weekly", "title": i18n("Week")}] : [{"key": "current", "title": i18n("5h")}, {"key": "weekly", "title": i18n("Week")}])
        ColumnLayout {
            readonly property var quotaData: modelData.data || root.quota(modelData.key)
            readonly property real used: typeof quotaData.used === "number" ? quotaData.used : -1
            spacing: Kirigami.Units.smallSpacing / 2; Layout.fillWidth: true
            RowLayout {
                Layout.fillWidth: true
                PlasmaComponents3.Label { text: modelData.title; font.bold: true; Layout.fillWidth: true }
                PlasmaComponents3.Label {
                    text: used < 0 ? "--" : i18n("%1 used", Math.round(used) + "%"); opacity: used < 0 ? 0.55 : 1
                }
            }
            Rectangle {
                Layout.fillWidth: true; Layout.preferredHeight: Math.max(5, Kirigami.Units.smallSpacing)
                radius: height / 2
                color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.16)
                Rectangle {
                    anchors { left: parent.left; top: parent.top; bottom: parent.bottom }
                    width: parent.width * Math.max(0, Math.min(100, used)) / 100; radius: parent.radius
                    color: quotaData.color || Kirigami.Theme.disabledTextColor; visible: used >= 0
                }
            }
            RowLayout {
                Layout.fillWidth: true
                PlasmaComponents3.Label {
                    text: quotaData.pace || "--"; opacity: 0.78; elide: Text.ElideRight
                    font.pixelSize: Math.max(9, Kirigami.Theme.defaultFont.pixelSize * 0.86); Layout.fillWidth: true
                }
                PlasmaComponents3.Label {
                    text: quotaData.reset_label || "--"; opacity: 0.7
                    font.pixelSize: Math.max(9, Kirigami.Theme.defaultFont.pixelSize * 0.86)
                }
            }
        }
    }
    PlasmaComponents3.Label {
        visible: Boolean(root.provider.stale); text: root.provider.stale || ""; color: "#fdbc4b"
        horizontalAlignment: Text.AlignRight; Layout.fillWidth: true
        font.pixelSize: Math.max(9, Kirigami.Theme.defaultFont.pixelSize * 0.86)
    }
    PlasmaComponents3.Label {
        visible: Boolean(root.provider.observed_reset)
        text: root.provider.observed_reset || ""; opacity: 0.72; wrapMode: Text.WordWrap; Layout.fillWidth: true
    }
    PlasmaComponents3.Label {
        visible: Boolean(root.provider.banked)
        text: i18n("Banked: %1", root.provider.banked || ""); opacity: 0.72; wrapMode: Text.WordWrap; Layout.fillWidth: true
    }
    ColumnLayout {
        visible: Boolean(root.provider.account || root.resets.next || root.resets.banked || root.resets.error)
        spacing: Kirigami.Units.smallSpacing; Layout.fillWidth: true; Layout.topMargin: Kirigami.Units.largeSpacing
        PlasmaComponents3.Label {
            visible: Boolean(root.provider.account) && !(root.provider.accounts || []).length
            text: i18n("Account: %1", root.provider.account || "")
            opacity: 0.72; wrapMode: Text.WordWrap; Layout.fillWidth: true
        }
        Repeater {
            model: ["next", "banked"]
            PlasmaComponents3.Label {
                visible: Boolean(root.resets[modelData]) && (modelData !== "next" || !resetIndicator.unavailable)
                text: modelData === "next" ? resetIndicator.message
                    : i18n("Banked: %1", root.resets.banked || "")
                opacity: 0.72; wrapMode: Text.WordWrap; Layout.fillWidth: true
            }
        }
        PlasmaComponents3.Label {
            visible: resetIndicator.unavailable
            text: resetIndicator.message; color: "#fdbc4b"; wrapMode: Text.WordWrap; Layout.fillWidth: true
        }
    }
}
