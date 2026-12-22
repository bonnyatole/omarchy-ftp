import QtQuick
import qs.Commons
import qs.Commons as Commons
import "Model.js" as Model

// First screen: where to connect. Remembers past connections (never passwords).
FocusScope {
    id: form

    property alias host: hostField.text
    property alias port: portField.text
    property alias user: userField.text
    property alias password: passField.text
    property string security: "ftps"     // "plain" | "ftps" | "ftps-insecure"
    property string error: ""
    property string hint: ""
    property bool ready: false           // helper process is up
    property bool busy: false
    property var history: []             // [{host, port, user, security}], most recent first
    signal connectRequested()
    signal releaseFocus()                // hand the keyboard back to the window's key handler
    signal historyRemove(var entry)      // forget one remembered connection

    // Keyboard focus ring, one "stop" per control, in Tab order:
    // 0 host, 1 port, 2 user, 3 password, 4-6 security choices, 7 Connect.
    // Text fields hold real focus; for buttons the window's key handler takes
    // over (Left/Right move between the choices, Enter or Space activates).
    property int stop: 0
    readonly property int stopCount: 8
    readonly property bool canConnect: ready && !busy && hostField.text.trim() !== ""

    // Drop-down list of past connections.
    property bool historyOpen: false
    property int historyIndex: 0

    function focusStop(i) {
        stop = i
        if (i === 0) hostField.forceActiveFocus()
        else if (i === 1) portField.forceActiveFocus()
        else if (i === 2) userField.forceActiveFocus()
        else if (i === 3) passField.forceActiveFocus()
        else releaseFocus()
    }

    function moveStop(step) {
        closeHistory()
        focusStop(Model.nextStop(stop, stopCount, step, function(i) { return i !== 7 || canConnect }))
    }

    function activateStop() {
        if (stop === 4) security = "ftps"
        else if (stop === 5) security = "ftps-insecure"
        else if (stop === 6) security = "plain"
        else if (stop === 7) tryConnect()
    }

    // With a remembered connection (or a pre-filled host) start on the password.
    function focusFirst() { focusStop(hostField.text === "" ? 0 : 3) }

    function clearPassword() { passField.text = "" }

    function tryConnect() {
        if (canConnect)
            connectRequested()
    }

    // Fill the form from one remembered connection.
    function applyEntry(e) {
        hostField.text = e.host
        portField.text = String(e.port)
        userField.text = e.user
        security = e.security
        passField.text = ""          // never keep a password typed for another server
    }

    function openHistory() {
        if (history.length === 0)
            return
        var p = hostField.mapToItem(form, 0, hostField.height)
        popup.x = column.x
        popup.y = p.y + Style.space(2)
        historyIndex = 0
        historyOpen = true
    }

    function closeHistory() { historyOpen = false }

    function toggleHistory() {
        if (historyOpen) closeHistory()
        else openHistory()
    }

    function chooseHistory() {
        if (historyIndex >= 0 && historyIndex < history.length) {
            applyEntry(history[historyIndex])
            closeHistory()
            focusStop(3)             // straight to the password
        }
    }

    // Keys while the list is open. Returns true if the key was used.
    function historyKey(key) {
        if (key === Qt.Key_Down) historyIndex = Math.min(history.length - 1, historyIndex + 1)
        else if (key === Qt.Key_Up) historyIndex = Math.max(0, historyIndex - 1)
        else if (key === Qt.Key_Return || key === Qt.Key_Enter) chooseHistory()
        else if (key === Qt.Key_Escape) closeHistory()
        else if (key === Qt.Key_Delete) { if (historyIndex < history.length) historyRemove(history[historyIndex]) }
        else return false
        return true
    }

    onHistoryChanged: historyIndex = Math.min(historyIndex, Math.max(0, history.length - 1))

    function accept() {
        if (historyOpen) chooseHistory()
        else tryConnect()
    }

    Column {
        id: column
        anchors.centerIn: parent
        width: Math.min(form.width - Style.space(32), Style.space(440))
        spacing: Style.space(12)

        FtpText {
            text: "Connect to an FTP server"
            strong: true
            font.pixelSize: Style.font.heading
        }

        Row {
            width: parent.width
            spacing: Style.space(10)

            FtpField {
                id: hostField
                width: parent.width - portField.width - parent.spacing
                label: "Host"
                placeholder: "ftp.example.com"
                dropdown: form.history.length > 0
                onActiveFocusChanged: if (activeFocus) form.stop = 0
                onAccepted: form.accept()
                onTabbed: function(step) { form.moveStop(step) }
                onDropdownClicked: { form.focusStop(0); form.toggleHistory() }
            }
            FtpField {
                id: portField
                width: Style.space(90)
                label: "Port"
                text: "21"
                onActiveFocusChanged: if (activeFocus) form.stop = 1
                onAccepted: form.accept()
                onTabbed: function(step) { form.moveStop(step) }
            }
        }

        FtpField {
            id: userField
            width: parent.width
            label: "User"
            placeholder: "anonymous"
            onActiveFocusChanged: if (activeFocus) form.stop = 2
            onAccepted: form.accept()
            onTabbed: function(step) { form.moveStop(step) }
        }

        FtpField {
            id: passField
            width: parent.width
            label: "Password"
            secret: true
            onActiveFocusChanged: if (activeFocus) form.stop = 3
            onAccepted: form.accept()
            onTabbed: function(step) { form.moveStop(step) }
        }

        FtpText {
            text: "Security   (Tab to get here, ← → to choose)"
            dim: true
            font.pixelSize: Style.font.bodySmall
        }

        Row {
            spacing: Style.space(8)

            FtpButton {
                text: "FTPS"
                active: form.security === "ftps"
                focused: form.stop === 4 && form.visible
                onClicked: { form.security = "ftps"; form.focusStop(4) }
            }
            FtpButton {
                text: "FTPS, any certificate"
                active: form.security === "ftps-insecure"
                focused: form.stop === 5 && form.visible
                onClicked: { form.security = "ftps-insecure"; form.focusStop(5) }
            }
            FtpButton {
                text: "Plain FTP"
                active: form.security === "plain"
                focused: form.stop === 6 && form.visible
                danger: true
                onClicked: { form.security = "plain"; form.focusStop(6) }
            }
        }

        FtpText {
            width: parent.width
            wrapMode: Text.Wrap
            dim: form.security !== "plain"
            urgent: form.security === "plain"
            font.pixelSize: Style.font.bodySmall
            text: form.security === "plain"
                ? "Plain FTP sends your password and files unencrypted. Use it only on a network you trust."
                : form.security === "ftps-insecure"
                ? "Encrypted, but the server's certificate is not checked, so the server's identity is not verified."
                : "Encrypted, and the server's certificate must be valid."
        }

        FtpText {
            width: parent.width
            visible: form.error !== ""
            wrapMode: Text.Wrap
            urgent: true
            text: form.error
        }

        FtpText {
            width: parent.width
            visible: form.hint !== ""
            wrapMode: Text.Wrap
            dim: true
            text: form.hint
        }

        FtpButton {
            text: form.busy ? "Connecting…" : (form.ready ? "Connect" : "Starting…")
            primary: true
            enabled: form.canConnect
            focused: form.stop === 7 && form.visible
            onClicked: { form.focusStop(7); form.tryConnect() }
        }
    }

    // The drop-down list, drawn over everything else.
    Rectangle {
        id: popup
        visible: form.historyOpen && form.history.length > 0
        z: 100
        width: column.width
        height: Math.min(form.history.length, 6) * Style.space(30) + Style.space(6)
        radius: Style.cornerRadius
        color: Commons.Color.background
        border.width: 1
        border.color: Commons.Color.accent

        ListView {
            id: historyList
            anchors.fill: parent
            anchors.margins: Style.space(3)
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            model: form.history
            currentIndex: form.historyIndex
            onCurrentIndexChanged: positionViewAtIndex(currentIndex, ListView.Contain)

            delegate: Rectangle {
                id: item
                required property var modelData
                required property int index
                width: historyList.width
                height: Style.space(30)
                radius: Style.cornerRadius / 2
                color: index === form.historyIndex ? Model.alpha(Commons.Color.accent, 0.28)
                     : itemMouse.containsMouse ? Model.alpha(Commons.Color.foreground, 0.08)
                     : "transparent"

                FtpText {
                    anchors.left: parent.left
                    anchors.leftMargin: Style.space(8)
                    anchors.right: secText.left
                    anchors.rightMargin: Style.space(8)
                    anchors.verticalCenter: parent.verticalCenter
                    elide: Text.ElideRight
                    text: Model.describeConnection(item.modelData)
                }
                FtpText {
                    id: secText
                    anchors.right: removeButton.left
                    anchors.rightMargin: Style.space(8)
                    anchors.verticalCenter: parent.verticalCenter
                    dim: true
                    font.pixelSize: Style.font.bodySmall
                    text: Model.securityLabel(item.modelData.security)
                }

                MouseArea {
                    id: itemMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    onClicked: { form.historyIndex = item.index; form.chooseHistory() }
                }

                Rectangle {
                    id: removeButton
                    anchors.right: parent.right
                    anchors.rightMargin: Style.space(4)
                    anchors.verticalCenter: parent.verticalCenter
                    width: Style.space(24)
                    height: Style.space(24)
                    radius: Style.cornerRadius / 2
                    color: removeMouse.containsMouse ? Model.alpha(Commons.Color.urgent, 0.25) : "transparent"

                    FtpText {
                        anchors.centerIn: parent
                        text: "×"
                        dim: !removeMouse.containsMouse
                        urgent: removeMouse.containsMouse
                    }
                    MouseArea {
                        id: removeMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        onClicked: form.historyRemove(item.modelData)
                    }
                }
            }
        }
    }
}
