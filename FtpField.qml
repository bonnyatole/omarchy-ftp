import QtQuick
import qs.Commons
import qs.Commons as Commons
import "Model.js" as Model

// Labelled single-line text field (optionally with a drop-down arrow).
FocusScope {
    id: field

    property string label: ""
    property alias text: input.text
    property string placeholder: ""
    property bool secret: false
    property bool dropdown: false       // show a small arrow at the right edge
    signal accepted()
    signal dropdownClicked()
    signal tabbed(int step)             // Tab (+1) or Shift+Tab (-1) pressed in the field

    function selectAll() { input.selectAll() }

    implicitHeight: column.implicitHeight

    Column {
        id: column
        width: parent.width
        spacing: Style.space(4)

        FtpText {
            visible: field.label !== ""
            text: field.label
            dim: true
            font.pixelSize: Style.font.bodySmall
        }

        Rectangle {
            width: parent.width
            height: Style.space(32)
            radius: Style.cornerRadius
            color: Model.alpha(Commons.Color.foreground, 0.06)
            border.width: input.activeFocus ? 2 : 1
            border.color: input.activeFocus ? Commons.Color.accent
                                            : Model.alpha(Commons.Color.foreground, 0.3)

            Rectangle {
                id: arrow
                visible: field.dropdown
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                width: Style.space(28)
                radius: Style.cornerRadius
                color: arrowMouse.containsMouse ? Model.alpha(Commons.Color.foreground, 0.15) : "transparent"

                FtpText {
                    anchors.centerIn: parent
                    text: "\u25BE"
                    strong: true
                }
                MouseArea {
                    id: arrowMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: field.dropdownClicked()
                }
            }

            TextInput {
                id: input
                anchors.fill: parent
                anchors.leftMargin: Style.space(8)
                anchors.rightMargin: Style.space(8) + (field.dropdown ? Style.space(26) : 0)
                verticalAlignment: TextInput.AlignVCenter
                focus: true
                clip: true
                selectByMouse: true
                color: Commons.Color.foreground
                selectionColor: Commons.Color.accent
                selectedTextColor: Commons.Color.background
                font.family: Style.font.family
                font.pixelSize: Style.font.body
                echoMode: field.secret ? TextInput.Password : TextInput.Normal
                inputMethodHints: field.secret ? (Qt.ImhSensitiveData | Qt.ImhNoPredictiveText)
                                               : Qt.ImhNoPredictiveText
                Keys.onTabPressed: function(event) { event.accepted = true; field.tabbed(1) }
                Keys.onBacktabPressed: function(event) { event.accepted = true; field.tabbed(-1) }
                onAccepted: field.accepted()

                FtpText {
                    anchors.verticalCenter: parent.verticalCenter
                    visible: input.text.length === 0
                    text: field.placeholder
                    dim: true
                }
            }
        }
    }
}
