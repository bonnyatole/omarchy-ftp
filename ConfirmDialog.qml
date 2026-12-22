import QtQuick
import qs.Commons
import qs.Commons as Commons
import "Model.js" as Model

// Modal yes/no question. Tab / arrows switch between the two buttons, Enter or
// Space presses the highlighted one, Escape or a click outside cancels.
// The highlighted button starts on the main action, or on Cancel when
// ask() is told so (irreversible actions such as Delete).
FocusScope {
    id: dlg

    property string message: ""
    property string confirmText: "OK"
    property bool danger: false
    property int choice: 1          // highlighted button: 0 = Cancel, 1 = main action
    property var callback: null
    signal closed()

    function ask(text, confirmLabel, isDanger, cb, cancelFirst) {
        message = text
        confirmText = confirmLabel
        danger = isDanger
        callback = cb
        choice = cancelFirst === true ? 0 : 1
        visible = true
        forceActiveFocus()
    }

    function accept() {
        var cb = callback
        callback = null
        visible = false
        closed()
        if (cb)
            cb()
    }

    function cancel() {
        callback = null
        visible = false
        closed()
    }

    visible: false
    anchors.fill: parent
    z: 100

    Keys.onPressed: function(event) {
        switch (event.key) {
        case Qt.Key_Escape:
            dlg.cancel()
            break
        case Qt.Key_Tab:
        case Qt.Key_Backtab:
        case Qt.Key_Left:
        case Qt.Key_Right:
            dlg.choice = 1 - dlg.choice
            break
        case Qt.Key_Return:
        case Qt.Key_Enter:
        case Qt.Key_Space:
            if (dlg.choice === 1) dlg.accept()
            else dlg.cancel()
            break
        default:
            return
        }
        event.accepted = true
    }

    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0, 0, 0, 0.55)
        MouseArea {
            anchors.fill: parent
            onClicked: dlg.cancel()
        }
    }

    Rectangle {
        id: card
        anchors.centerIn: parent
        width: Math.min(dlg.width - Style.space(48), Style.space(460))
        height: content.implicitHeight + Style.space(40)
        radius: Style.cornerRadius
        color: Commons.Color.background
        border.width: 1
        border.color: dlg.danger ? Commons.Color.urgent
                                 : Model.alpha(Commons.Color.foreground, 0.35)

        MouseArea { anchors.fill: parent }   // swallow clicks inside the card

        Column {
            id: content
            x: Style.space(20)
            y: Style.space(20)
            width: card.width - Style.space(40)
            spacing: Style.space(18)

            FtpText {
                width: parent.width
                text: dlg.message
                wrapMode: Text.Wrap
            }

            Row {
                anchors.right: parent.right
                spacing: Style.space(8)

                FtpButton {
                    text: "Cancel"
                    focused: dlg.visible && dlg.choice === 0
                    onClicked: dlg.cancel()
                }
                FtpButton {
                    text: dlg.confirmText
                    primary: !dlg.danger
                    danger: dlg.danger
                    focused: dlg.visible && dlg.choice === 1
                    onClicked: dlg.accept()
                }
            }
        }
    }
}
