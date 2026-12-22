import QtQuick
import qs.Commons
import qs.Commons as Commons
import "Model.js" as Model

Rectangle {
    id: btn

    property string text: ""
    property bool primary: false   // filled with the accent colour
    property bool danger: false    // urgent colour (destructive action)
    property bool active: false    // toggled-on look (segmented choices)
    property bool focused: false   // keyboard focus ring (Tab navigation)
    signal clicked()

    readonly property color tone: danger ? Commons.Color.urgent : Commons.Color.accent

    implicitWidth: label.implicitWidth + Style.space(22)
    implicitHeight: Style.space(30)
    radius: Style.cornerRadius
    opacity: enabled ? 1 : 0.4
    color: (primary || active) ? Model.alpha(tone, mouse.pressed ? 0.75 : 0.9)
         : mouse.containsMouse ? Model.alpha(Commons.Color.foreground, 0.12)
         : Model.alpha(Commons.Color.foreground, 0.06)
    border.width: 1
    border.color: (primary || active) ? tone : Model.alpha(Commons.Color.foreground, 0.3)

    // Focus ring, drawn just outside the button.
    Rectangle {
        anchors.fill: parent
        anchors.margins: -3
        radius: btn.radius + 2
        color: "transparent"
        border.width: 2
        border.color: Commons.Color.foreground
        visible: btn.focused
    }

    FtpText {
        id: label
        anchors.centerIn: parent
        text: btn.text
        color: (btn.primary || btn.active) ? Commons.Color.background
             : btn.danger ? Commons.Color.urgent : Commons.Color.foreground
    }

    MouseArea {
        id: mouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: if (btn.enabled) btn.clicked()
    }
}
