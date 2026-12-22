import QtQuick
import qs.Commons
import qs.Commons as Commons
import "Model.js" as Model

// Modal single-line prompt (new folder, rename). Enter in the field accepts and
// Escape cancels. Tab goes field -> Cancel -> main button; Enter or Space then
// presses the highlighted button.
FocusScope {
    id: dlg

    property string title: ""
    property string confirmText: "OK"
    property var callback: null
    property int stop: 0            // 0 = text field, 1 = Cancel, 2 = main button
    signal closed()

    function ask(heading, initial, confirmLabel, cb) {
        title = heading
        confirmText = confirmLabel
        callback = cb
        field.text = initial
        stop = 0
        visible = true
        field.forceActiveFocus()
        field.selectAll()
    }

    function focusStop(i) {
        stop = i
        if (i === 0) {
            field.forceActiveFocus()
        } else {
            sink.forceActiveFocus()    // buttons: keys come to this dialog, not the text field
        }
    }

    function moveStop(step) { focusStop(((stop + step) % 3 + 3) % 3) }

    function accept() {
        var value = field.text.trim()
        if (value === "")
            return
        var cb = callback
        callback = null
        visible = false
        closed()
        if (cb)
            cb(value)
    }

    function cancel() {
        callback = null
        visible = false
        closed()
    }

    visible: false
    anchors.fill: parent
    z: 100

    Item { id: sink }

    Keys.onPressed: function(event) {
        switch (event.key) {
        case Qt.Key_Escape:
            dlg.cancel()
            break
        case Qt.Key_Tab:
            dlg.moveStop(1)
            break
        case Qt.Key_Backtab:
            dlg.moveStop(-1)
            break
        case Qt.Key_Left:
        case Qt.Key_Right:
            if (dlg.stop === 0) return
            dlg.focusStop(dlg.stop === 1 ? 2 : 1)
            break
        case Qt.Key_Return:
        case Qt.Key_Enter:
        case Qt.Key_Space:
            if (dlg.stop === 1) dlg.cancel()
            else if (dlg.stop === 2) dlg.accept()
            else return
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
        border.color: Model.alpha(Commons.Color.foreground, 0.35)

        MouseArea { anchors.fill: parent }

        Column {
            id: content
            x: Style.space(20)
            y: Style.space(20)
            width: card.width - Style.space(40)
            spacing: Style.space(14)

            FtpText {
                text: dlg.title
                strong: true
                font.pixelSize: Style.font.title
            }

            FtpField {
                id: field
                width: parent.width
                onAccepted: dlg.accept()
                onTabbed: function(step) { dlg.moveStop(step) }
            }

            Row {
                anchors.right: parent.right
                spacing: Style.space(8)

                FtpButton {
                    text: "Cancel"
                    focused: dlg.visible && dlg.stop === 1
                    onClicked: dlg.cancel()
                }
                FtpButton {
                    text: dlg.confirmText
                    primary: true
                    focused: dlg.visible && dlg.stop === 2
                    onClicked: dlg.accept()
                }
            }
        }
    }
}
