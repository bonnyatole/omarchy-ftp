import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui as Ui
import "Model.js" as Model

// Two-pane FTP client, an `overlay` plugin like the clipboard history: a dimmed
// full-screen layer with a centred card (80% x 75% of the screen). The shell calls
// open(payloadJson), close() and toggle(). The plugin stays loaded while hidden
// (keepLoaded), so the connection and running transfers survive Esc.
//
// All network and file-system work happens in ftp_helper.py (one JSON message
// per line over stdin/stdout); this file is only the user interface.
Item {
    id: root

    property bool opened: false           // the overlay is on screen

    // Auto-close: after this many minutes with the overlay hidden and nothing running,
    // the whole session ends exactly like Ctrl+Q (silently; the password is forgotten).
    // Change the number here.
    property real idleCloseMinutes: 10

    readonly property string helperPath:
        decodeURIComponent(String(Qt.resolvedUrl("ftp_helper.py"))).replace(/^file:\/\//, "")

    // ---- toolbar buttons, and the F-key that runs each one ---------------------
    // The buttons are only clicked or run with their F-key: Tab never lands on them.
    // Copy and Move always go to the folder that is open in the *other* pane;
    // the other actions work on the pane that is selected.
    readonly property var toolbarActions: [
        { id: "copy",       label: "Copy",       fkey: "F1", key: Qt.Key_F1 },
        { id: "move",       label: "Move",       fkey: "F2", key: Qt.Key_F2 },
        { id: "mkdir",      label: "New folder", fkey: "F3", key: Qt.Key_F3 },
        { id: "rename",     label: "Rename",     fkey: "F4", key: Qt.Key_F4 },
        { id: "refresh",    label: "Refresh",    fkey: "F5", key: Qt.Key_F5 },
        { id: "hidden",     label: "Hidden",     fkey: "F6", key: Qt.Key_F6 },
        { id: "disconnect", label: "Disconnect", fkey: "F7", key: Qt.Key_F7 },
        { id: "delete",     label: "Delete",     fkey: "",   key: Qt.Key_Delete }   // no F-key; shown apart, on the right
    ]
    readonly property var fkeyActions: toolbarActions.filter(function(a) { return a.id !== "delete" })

    // Name printed on the physical Delete key of the active keyboard layout
    // ("Canc" on Italian, "Entf" on German ...). Looked up from Hyprland; "Del" if unknown.
    property string deleteKeyName: "Del"
    function probeKeyboard() {
        if (!keyboardProbe.running)
            keyboardProbe.running = true
    }
    Process {
        id: keyboardProbe
        command: ["hyprctl", "devices", "-j"]
        running: false
        stdout: StdioCollector {
            onStreamFinished: {
                var layout = Model.keyboardLayout(Model.parseObject(text))
                if (layout !== "")      // keep the last known name if the probe gave nothing usable
                    root.deleteKeyName = Model.deleteKeyLabel(layout)
            }
        }
    }

    // ---- state ----------------------------------------------------------------
    property string view: "login"        // "login" | "browser"
    property bool closing: false
    property bool helperReady: false
    property bool connected: false
    property bool connecting: false
    property int inflight: 0
    readonly property bool busy: inflight > 0
    readonly property bool dialogOpen: confirm.visible || prompt.visible

    property string activeSide: "local"    // pane that the actions apply to
    property bool showHidden: false
    property var xfer: ({ active: false })
    property string statusText: ""
    property bool statusError: false
    property string loginError: ""
    property string loginHint: ""

    property string localPath: ""
    property var localEntries: []
    property var localSel: ({})
    property int localCursor: -1
    property int localAnchor: -1

    property string remotePath: ""
    property var remoteEntries: []
    property var remoteSel: ({})
    property int remoteCursor: -1
    property int remoteAnchor: -1

    // =========================================================================
    // shell contract: open(payloadJson) / close() / toggle()
    // =========================================================================

    // Optional payload: {"host":..,"port":..,"user":..,"security":..} pre-fills the form.
    // A password is deliberately not accepted from a payload.
    //
    // Showing and hiding never ends the session: the plugin stays loaded
    // (keepLoaded in the manifest), so the connection, the folders and a running
    // transfer survive until you Disconnect or Quit (Ctrl+Q).
    function open(payloadJson) {
        probeKeyboard()
        var p = Model.parseObject(payloadJson)
        closing = false
        if (view === "login" && !connected && !connecting) {
            if (typeof p.host === "string") login.host = p.host
            if (p.port !== undefined) login.port = String(p.port)
            if (typeof p.user === "string") login.user = p.user
            if (p.security === "plain" || p.security === "ftps" || p.security === "ftps-insecure")
                login.security = p.security
        }
        if (!helper.running) {
            helperReady = false
            helper.running = true
        }
        opened = true
        Qt.callLater(function() {
            focusSink.forceActiveFocus()
            if (view === "login")
                login.focusFirst()
        })
    }

    // Hide only: the session goes on in the background.
    function close() {
        opened = false
    }

    function toggle() {
        if (opened) close()
        else open("{}")
    }

    // The idle timer ran out while the overlay was hidden: end the session like Ctrl+Q,
    // without any notification. A question that was waiting for an answer counts as
    // Cancel (nothing had been transferred yet when it was asked).
    function autoClose() {
        if (opened || busy || xfer.active)
            return
        closing = true
        teardown()
    }

    Timer {
        id: idleTimer
        interval: Math.max(1, Math.round(root.idleCloseMinutes * 60000))
        repeat: false
        // Starts when the overlay is hidden, or when the last transfer / request ends
        // while hidden; stops (and starts over later) as soon as the overlay is shown.
        running: !root.opened && !root.busy && !root.xfer.active && helper.running
        onTriggered: root.autoClose()
    }

    // Ctrl+Q: with a transfer running ask first (Cancel is the default). If confirmed the
    // transfer is cancelled, the helper removes the partial files, and only then the
    // session ends (a guard timer ends it anyway if the server does not answer).
    property bool quitPending: false
    function requestQuit() {
        if (!xfer.active) {
            quit()
            return
        }
        confirm.ask("A transfer is still running.\n\nQuit anyway? It will be cancelled and the "
                    + "partly copied files removed.", "Quit", true, function() {
            if (!xfer.active) {
                quit()
                return
            }
            quitPending = true
            quitGuard.restart()
            say("Cancelling the transfer\u2026", false)
            cancelTransfer()
        }, true)
    }
    Timer {
        id: quitGuard
        interval: 10000
        onTriggered: if (root.quitPending) root.quit()
    }

    // Really end the session (Ctrl+Q), then hide.
    function quit() {
        quitPending = false
        quitGuard.stop()
        closing = true
        teardown()
        close()
    }

    // Desktop notification, only when the overlay is hidden (the user is not looking).
    property string lastNotification: ""
    property var notifyQueue: []
    Process {
        id: notifier
        onExited: root.flushNotifications()
    }
    function notifyIfHidden(title, body) {
        if (opened)
            return
        lastNotification = title + ": " + body
        notifyQueue.push([title, body])
        if (notifier && !notifier.running)
            flushNotifications()
    }
    function flushNotifications() {
        if (notifyQueue.length === 0 || !notifier)
            return
        var n = notifyQueue.shift()
        notifier.command = ["notify-send", "-a", "FTP Client", n[0], n[1]]
        notifier.running = true
    }

    function teardown() {
        if (confirm.visible) confirm.cancel()
        if (prompt.visible) prompt.cancel()
        helper.running = false
        pending = ({})
        inflight = 0
        connecting = false
        connected = false
        helperReady = false
        view = "login"
        login.clearPassword()
        xfer = ({ active: false })
        remotePath = ""
        remoteEntries = []
        remoteSel = ({})
        activeSide = "local"
    }

    // =========================================================================
    // helper process
    // =========================================================================

    Process {
        id: helper
        command: ["python3", "-I", "-B", root.helperPath]
        running: false
        stdinEnabled: true
        stdout: SplitParser {
            onRead: function(line) { root.onHelperLine(line) }
        }
        stderr: SplitParser {
            onRead: function(line) { console.warn("[ftp helper] " + line) }
        }
        onExited: function(exitCode, exitStatus) { root.onHelperExited(exitCode) }
    }

    property int nextId: 1
    property var pending: ({})

    function request(cmd, params, callback) {
        if (!helper.running)
            return -1
        var msg = params || {}
        msg.id = nextId++
        msg.cmd = cmd
        pending[msg.id] = callback || null
        inflight++
        helper.write(JSON.stringify(msg) + "\n")
        return msg.id
    }

    function onHelperLine(line) {
        var m
        try {
            m = JSON.parse(line)
        } catch (e) {
            console.warn("[ftp] unreadable helper output")
            return
        }
        if (m.event) {
            handleEvent(m)
            return
        }
        var cb = pending[m.id]
        delete pending[m.id]
        inflight = Math.max(0, inflight - 1)
        if (cb)
            cb(m)
    }

    function handleEvent(m) {
        if (m.event === "ready") {
            helperReady = true
            refresh("local", "~")
            loadHistory(true)
        } else if (m.event === "progress") {
            xfer = { active: true, op: m.op, file: m.file, fileDone: m.file_done,
                     fileSize: m.file_size, bytesDone: m.bytes_done, bytesTotal: m.bytes_total,
                     filesDone: m.files_done, filesTotal: m.files_total }
        } else if (m.event === "disconnected") {
            connectionLost(m.reason)
        }
    }

    // Past connections for the login screen. At start-up (`prefill`) the most
    // recent one fills the form and the cursor goes to the password.
    function loadHistory(prefill) {
        request("history", {}, function(m) {
            if (!m.ok)
                return
            login.history = m.result.entries
            if (prefill && view === "login" && login.host.trim() === "" && m.result.entries.length > 0) {
                login.applyEntry(m.result.entries[0])
                login.focusFirst()
            }
        })
    }

    function forgetConnection(entry) {
        request("history_remove", entry, function(m) {
            if (m.ok)
                login.history = m.result.entries
        })
    }

    function onHelperExited(code) {
        if (closing)
            return
        helperReady = false
        connected = false
        connecting = false
        inflight = 0
        pending = ({})
        xfer = ({ active: false })      // the process that was transferring is gone
        quitPending = false
        quitGuard.stop()
        remotePath = ""
        remoteEntries = []
        remoteSel = ({})
        view = "login"
        loginError = "The FTP helper stopped (exit code " + code + "). Is python3 installed?"
    }

    function connectionLost(reason) {
        var wasUpload = xfer.active && xfer.op === "upload"
        var partial = wasUpload
            ? "The upload was interrupted: an incomplete temporary file (.omarchy-ftp-\u2026.part) may remain on the server."
            : ""
        connected = false
        connecting = false
        view = "login"
        xfer = ({ active: false })
        remotePath = ""
        remoteEntries = []
        remoteSel = ({})
        notifyIfHidden("FTP connection lost", String(reason) + (partial !== "" ? " " + partial : ""))
        loginError = "Connection lost: " + reason
        loginHint = partial
        loadHistory(false)
        login.focusFirst()
    }

    function cancelTransfer() {
        if (helper.running)
            helper.write("{\"cmd\":\"cancel\"}\n")
    }

    // =========================================================================
    // connect / disconnect
    // =========================================================================

    function connectNow() {
        if (connecting || !helperReady)
            return
        loginError = ""
        loginHint = ""
        connecting = true
        request("connect", {
            host: login.host.trim(),
            port: parseInt(login.port) || 21,
            user: login.user,
            password: login.password,
            security: login.security
        }, function(m) {
            connecting = false
            if (!m.ok) {
                loginError = m.error
                if (m.code === "tls_verify")
                    loginHint = "The certificate could not be verified. If you trust this server, choose “FTPS, any certificate”."
                else if (m.code === "connect_failed" && login.security !== "plain")
                    loginHint = "Check host and port. If the server does not support FTPS, choose Plain FTP (only on a trusted network)."
                return
            }
            login.clearPassword()
            connected = true
            view = "browser"
            activeSide = "remote"
            refresh("remote", m.result.cwd)
            loadHistory(false)
            say("Connected" + (m.result.secure ? " (encrypted)" : " (not encrypted)"))
            focusSink.forceActiveFocus()
        })
    }

    function disconnectNow() {
        request("disconnect", {}, null)
        connected = false
        view = "login"
        remotePath = ""
        remoteEntries = []
        remoteSel = ({})
        loginError = ""
        loginHint = ""
        loadHistory(false)
        login.focusFirst()
    }

    // =========================================================================
    // pane state helpers
    // =========================================================================

    function otherSide(side) { return side === "local" ? "remote" : "local" }
    function entriesOf(side) { return side === "local" ? localEntries : remoteEntries }
    function pathOf(side) { return side === "local" ? localPath : remotePath }
    function selOf(side) { return side === "local" ? localSel : remoteSel }
    function cursorOf(side) { return side === "local" ? localCursor : remoteCursor }
    function anchorOf(side) { return side === "local" ? localAnchor : remoteAnchor }
    function setSel(side, v) { if (side === "local") localSel = v; else remoteSel = v }
    function setCursor(side, v) { if (side === "local") localCursor = v; else remoteCursor = v }
    function setAnchor(side, v) { if (side === "local") localAnchor = v; else remoteAnchor = v }
    function itemsOf(side) { return Model.selectedItems(entriesOf(side), selOf(side), cursorOf(side)) }

    function say(text, isError) {
        statusText = text
        statusError = isError === true
    }

    function fail(m) {
        say(m.error || "Something went wrong", true)
    }

    function noSelection() {
        say("Select something first (the \"..\" row cannot be used).", true)
    }

    // Show a listing. Every folder except the root gets a ".." row on top; the
    // cursor starts on `focusName` if given (e.g. the folder we just left), else on "..".
    function applyListing(side, res, focusName) {
        var list = Model.withParent(res.path, res.entries)
        var at = focusName ? Model.indexOfName(list, focusName) : -1
        var cursor = list.length === 0 ? -1 : (at >= 0 ? at : 0)
        if (side === "local") {
            localPath = res.path
            localEntries = list
            localSel = ({})
            localCursor = cursor
            localAnchor = cursor
        } else {
            remotePath = res.path
            remoteEntries = list
            remoteSel = ({})
            remoteCursor = cursor
            remoteAnchor = cursor
        }
    }

    // refresh(side)           reload the current folder, keeping the cursor on the same item
    // refresh(side, path)     go to `path`
    // refresh(side, path, n)  go to `path` with the cursor on the entry named n
    function refresh(side, path, focusName) {
        var name = focusName
        if (name === undefined && path === undefined) {
            var list = entriesOf(side)
            var cur = cursorOf(side)
            if (cur >= 0 && cur < list.length && !Model.isParent(list[cur]))
                name = list[cur].name
        }
        request("list", {
            side: side,
            path: path !== undefined ? path : pathOf(side),
            hidden: showHidden
        }, function(m) {
            if (!m.ok) {
                fail(m)
                return
            }
            applyListing(side, m.result, name)
        })
    }

    function refreshBoth() {
        refresh("local")
        if (connected)
            refresh("remote")
    }

    function openEntry(side, index) {
        var list = entriesOf(side)
        if (busy) {
            say("Please wait\u2026")
            return
        }
        if (index < 0 || index >= list.length)
            return
        var e = list[index]
        if (Model.isParent(e))
            goUp(side)
        else if (e.type === "dir")
            refresh(side, Model.joinPath(pathOf(side), e.name))
        else
            say("\"" + e.name + "\" is a file. Use F1 to copy it to the other pane.")
    }

    function goUp(side) {
        var cur = pathOf(side)
        if (busy || cur === "" || cur === "/")
            return
        refresh(side, Model.parentPath(cur), Model.baseName(cur))
    }

    function paneClicked(side, index, modifiers) {
        activeSide = side
        focusSink.forceActiveFocus()
        var list = entriesOf(side)
        if (index < 0 || index >= list.length)
            return
        if (Model.isParent(list[index])) {
            setSel(side, ({}))
            setAnchor(side, index)
        } else if (modifiers & Qt.ControlModifier) {
            setSel(side, Model.toggled(selOf(side), list[index].name))
            setAnchor(side, index)
        } else if (modifiers & Qt.ShiftModifier) {
            setSel(side, Model.rangeSelection(list, anchorOf(side), index))
        } else {
            setSel(side, Model.singleSelection(list, index))
            setAnchor(side, index)
        }
        setCursor(side, index)
    }

    function moveCursor(delta, extend) {
        var side = activeSide
        var list = entriesOf(side)
        if (list.length === 0)
            return
        var cur = cursorOf(side)
        var next = Model.clamp(cur < 0 ? 0 : cur + delta, 0, list.length - 1)
        setCursor(side, next)
        if (extend) {
            setSel(side, Model.rangeSelection(list, anchorOf(side), next))
        } else {
            setSel(side, Model.singleSelection(list, next))
            setAnchor(side, next)
        }
    }

    function toggleCursor() {
        var side = activeSide
        var list = entriesOf(side)
        var cur = cursorOf(side)
        if (cur >= 0 && cur < list.length && !Model.isParent(list[cur]))
            setSel(side, Model.toggled(selOf(side), list[cur].name))
    }

    function selectAll() {
        setSel(activeSide, Model.allSelection(entriesOf(activeSide)))
    }

    function toggleHidden() {
        showHidden = !showHidden
        refreshBoth()
    }

    // =========================================================================
    // active pane and toolbar actions
    // =========================================================================

    function actionEnabled(id) {
        if (view !== "browser")
            return false
        return id === "disconnect" || !busy
    }

    function focusPane(side) { activeSide = side }
    function togglePane() { activeSide = otherSide(activeSide) }

    function runAction(id) {
        switch (id) {
        case "copy":       transferSelection("copy"); break
        case "move":       transferSelection("move"); break
        case "mkdir":      makeFolder(); break
        case "rename":     renameSelection(); break
        case "delete":     deleteSelection(); break
        case "refresh":    refreshBoth(); break
        case "hidden":     toggleHidden(); break
        case "disconnect": disconnectNow(); break
        }
    }

    // =========================================================================
    // copy / move to the other pane
    // =========================================================================

    function transferSelection(mode) {
        if (busy)
            return
        var side = activeSide
        var items = itemsOf(side)
        if (items.length === 0) {
            noSelection()
            return
        }
        runTransfer({ side: side, dir: pathOf(side), items: items, mode: mode }, false)
    }

    // End of a transfer: show the result, and tell the user if they are not looking.
    function finish(text, isError) {
        say(text, isError)
        notifyIfHidden(isError ? "FTP transfer problem" : "FTP transfer finished", text)
    }

    function startTransfer(op) {
        xfer = { active: true, op: op, file: "", fileDone: 0, fileSize: 0,
                 bytesDone: 0, bytesTotal: 0, filesDone: 0, filesTotal: 0 }
    }

    // Send c.items (from c.side, folder c.dir) into the folder open in the other pane.
    function runTransfer(c, overwrite) {
        var dest = otherSide(c.side)
        var destDir = pathOf(dest)
        if (destDir === "") {
            say("The other pane has no folder open.", true)
            return
        }

        var onReply = function(m) {
            xfer = ({ active: false })
            if (quitPending) {          // Ctrl+Q was confirmed during this transfer
                quit()
                return
            }
            if (!m.ok) {
                if (m.code === "exists") {
                    notifyIfHidden("FTP needs your answer",
                                   "Some items already exist in the destination. If you do not answer, the request "
                                   + "is cancelled after " + Model.describeMinutes(idleCloseMinutes) + ".")
                    var names = m.conflicts.slice(0, 3).join(", ") + (m.conflicts.length > 3 ? ", \u2026" : "")
                    confirm.ask(Model.plural(m.conflicts.length, "item already exists", "items already exist")
                                + " in the destination (" + names + ").\n\nOverwrite?",
                                "Overwrite", true, function() { runTransfer(c, true) })
                    return
                }
                if (m.code === "cancelled")
                    finish("Cancelled.", true)
                else
                    finish(m.error || "Transfer failed", true)
                refreshBoth()
                return
            }
            var r = m.result
            // Move = copy, then delete the originals. Only delete when every item
            // arrived (links and special files are skipped, never moved).
            if (c.mode === "move") {
                if (r.skipped > 0) {
                    finish(Model.plural(r.skipped, "item was", "items were") + " skipped, so the originals were kept.", true)
                    refreshBoth()
                    return
                }
                request("delete", { side: c.side, dir: c.dir, items: c.items }, function(d) {
                    if (d.ok)
                        finish("Moved " + Model.describeItems(c.items) + " to " + destDir + ".", false)
                    else
                        finish(d.error || "Something went wrong", true)
                    refreshBoth()
                })
                return
            }
            finish(Model.transferResult("Copied", Model.describeItems(c.items), destDir, r.skipped), r.skipped > 0)
            refreshBoth()
        }

        if (dest === "remote") {
            startTransfer("upload")
            request("upload", { local_dir: c.dir, remote_dir: destDir, items: c.items,
                                overwrite: overwrite }, onReply)
        } else {
            startTransfer("download")
            request("download", { remote_dir: c.dir, local_dir: destDir, items: c.items,
                                  overwrite: overwrite }, onReply)
        }
    }

    // =========================================================================
    // delete, rename, new folder
    // =========================================================================

    function deleteSelection() {
        if (busy)
            return
        var side = activeSide
        var items = itemsOf(side)
        if (items.length === 0) {
            noSelection()
            return
        }
        var where = side === "remote" ? "from the server" : "from this computer"
        confirm.ask("Permanently delete " + Model.describeItems(items) + " " + where
                    + "? This cannot be undone.", "Delete", true, function() {
            request("delete", { side: side, dir: pathOf(side), items: items }, function(m) {
                if (m.ok)
                    say("Deleted " + Model.describeItems(items) + ".")
                else
                    fail(m)
                refresh(side)
            })
        }, true)                       // Cancel is highlighted first: Delete cannot be undone
    }

    function renameSelection() {
        if (busy)
            return
        var side = activeSide
        var items = itemsOf(side)
        if (items.length !== 1) {
            say("Select exactly one item to rename.", true)
            return
        }
        var oldName = items[0].name
        prompt.ask("Rename \"" + oldName + "\"", oldName, "Rename", function(newName) {
            request("rename", { side: side, dir: pathOf(side), old: oldName, new: newName }, function(m) {
                if (!m.ok)
                    fail(m)
                refresh(side, undefined, m.ok ? newName : oldName)
            })
        }, true)   // Cancel is the highlighted choice: Enter right after the key press must not delete
    }

    function makeFolder() {
        if (busy)
            return
        var side = activeSide
        prompt.ask("New folder in " + (side === "remote" ? "the server" : "this computer"),
                   "", "Create", function(name) {
            request("mkdir", { side: side, dir: pathOf(side), name: name }, function(m) {
                if (!m.ok)
                    fail(m)
                refresh(side, undefined, m.ok ? name : undefined)
            })
        })
    }

    // =========================================================================
    // keyboard
    // =========================================================================

    // Login screen: Tab / Shift+Tab walk host, port, user, password, the three
    // security choices and Connect. Left/Right choose a security mode, Down opens
    // the list of past connections, Enter or Space activates a button.
    function handleLoginKey(event, shift) {
        var handled = true
        switch (event.key) {
        case Qt.Key_Tab:
            login.moveStop(shift ? -1 : 1)
            break
        case Qt.Key_Backtab:
            login.moveStop(-1)
            break
        case Qt.Key_Down:
            if ((login.stop === 0 || login.stop === 2) && login.history.length > 0) login.openHistory()
            else handled = false
            break
        case Qt.Key_Left:
            if (login.stop >= 4 && login.stop <= 6) login.focusStop(Math.max(4, login.stop - 1))
            else handled = false
            break
        case Qt.Key_Right:
            if (login.stop >= 4 && login.stop <= 6) login.focusStop(Math.min(6, login.stop + 1))
            else handled = false
            break
        case Qt.Key_Return:
        case Qt.Key_Enter:
        case Qt.Key_Space:
            if (login.stop >= 4) login.activateStop()
            else handled = false
            break
        default:
            handled = false
        }
        if (handled)
            event.accepted = true
    }

    function handleKey(event) {
        if (dialogOpen)
            return                      // the dialog handles its own keys (Esc = Cancel)
        if (event.key === Qt.Key_Escape) {
            event.accepted = true
            if (view === "login" && login.historyOpen)
                login.closeHistory()
            else
                close()                 // hide only: connection and transfers keep running
            return
        }
        if (event.key === Qt.Key_Q && (event.modifiers & Qt.ControlModifier)) {
            event.accepted = true
            requestQuit()
            return
        }
        if (event.key === Qt.Key_F8 && view === "browser") {
            event.accepted = true
            if (xfer.active === true)
                cancelTransfer()
            return
        }

        var ctrl = (event.modifiers & Qt.ControlModifier) !== 0
        var shift = (event.modifiers & Qt.ShiftModifier) !== 0

        if (view === "login") {
            if (login.historyOpen && login.historyKey(event.key)) {
                event.accepted = true
                return
            }
            handleLoginKey(event, shift)
            return
        }

        // Delete and F1..F7 run the toolbar buttons.
        for (var i = 0; i < toolbarActions.length; i++) {
            if (event.key === toolbarActions[i].key) {
                event.accepted = true
                if (!shift && actionEnabled(toolbarActions[i].id))
                    runAction(toolbarActions[i].id)
                return
            }
        }

        var handled = true

        switch (event.key) {
        case Qt.Key_Tab:
        case Qt.Key_Backtab:   togglePane(); break      // only two stops: left and right
        case Qt.Key_Left:      focusPane("local"); break
        case Qt.Key_Right:     focusPane("remote"); break
        case Qt.Key_Up:        moveCursor(-1, shift); break
        case Qt.Key_Down:      moveCursor(1, shift); break
        case Qt.Key_PageUp:    moveCursor(-10, shift); break
        case Qt.Key_PageDown:  moveCursor(10, shift); break
        case Qt.Key_Home:      moveCursor(-1000000, shift); break
        case Qt.Key_End:       moveCursor(1000000, shift); break
        case Qt.Key_Return:
        case Qt.Key_Enter:     openEntry(activeSide, cursorOf(activeSide)); break
        case Qt.Key_Space:     toggleCursor(); break
        case Qt.Key_Backspace: goUp(activeSide); break
        case Qt.Key_A:         if (ctrl) selectAll(); else handled = false; break
        case Qt.Key_C:         if (ctrl) transferSelection("copy"); else handled = false; break
        case Qt.Key_X:         if (ctrl) transferSelection("move"); else handled = false; break
        case Qt.Key_N:         if (ctrl && shift) makeFolder(); else handled = false; break
        case Qt.Key_R:         if (ctrl) refreshBoth(); else handled = false; break
        case Qt.Key_H:         if (ctrl) toggleHidden(); else handled = false; break
        default:               handled = false
        }
        if (handled)
            event.accepted = true
    }

    // =========================================================================
    // user interface
    // =========================================================================

    // The dimmed full-screen layer; clicking outside the card hides it.
    Ui.OverlayWindow {
        id: overlay
        shown: root.opened

        Rectangle {
            anchors.fill: parent
            color: Commons.Color.menu.scrim
        }

        MouseArea {
            anchors.fill: parent
            onClicked: root.close()
        }

        Rectangle {
            id: card
            anchors.centerIn: parent
            // 80% x 75% of the screen, but never smaller than a usable two-pane view
            width: Math.min(overlay.width - Style.gapsOut * 2, Math.max(Style.space(760), Math.round(overlay.width * 0.8)))
            height: Math.min(overlay.height - Style.gapsOut * 2, Math.max(Style.space(480), Math.round(overlay.height * 0.75)))
            radius: Style.cornerRadius
            color: Commons.Color.menu.background
            border.width: Math.max(1, Style.space(2))
            border.color: Commons.Color.menu.border

            MouseArea { anchors.fill: parent }   // clicks inside the card do not hide it

            FocusScope {
                id: keyRoot
                anchors.fill: parent
                focus: true
                Keys.onPressed: function(event) { root.handleKey(event) }

                // Holds the keyboard focus whenever no text field needs it. Without it,
                // focusing this scope would land on the (hidden) login text fields, which
                // swallow Enter and Space before handleKey() sees them.
                Item { id: focusSink; focus: true }

                LoginForm {
                    id: login
                    anchors.fill: parent
                    visible: root.view === "login"
                    ready: root.helperReady
                    busy: root.connecting
                    error: root.loginError
                    hint: root.loginHint
                    onConnectRequested: root.connectNow()
                    onReleaseFocus: focusSink.forceActiveFocus()
                    onHistoryRemove: function(entry) { root.forgetConnection(entry) }
                }

                Item {
                    id: browser
                    anchors.fill: parent
                    visible: root.view === "browser"

                    readonly property real pad: Style.space(10)

                    Item {
                        id: toolbar
                        x: browser.pad
                        y: browser.pad
                        width: browser.width - 2 * browser.pad
                        height: Math.max(fkeyRow.height, deleteButton.height)

                        // F-keys in a row anchored on the left ...
                        Flow {
                            id: fkeyRow
                            anchors.left: parent.left
                            anchors.right: deleteButton.left
                            anchors.rightMargin: Style.space(16)
                            spacing: Style.space(8)

                            Repeater {
                                model: root.fkeyActions

                                FtpButton {
                                    required property var modelData
                                    required property int index

                                    text: modelData.fkey + "  " + modelData.label
                                    active: modelData.id === "hidden" && root.showHidden
                                    enabled: root.actionEnabled(modelData.id)
                                    onClicked: {
                                        focusSink.forceActiveFocus()
                                        root.runAction(modelData.id)
                                    }
                                }
                            }
                        }

                        // ... and Delete (red, no F-key) alone on the right.
                        FtpButton {
                            id: deleteButton
                            anchors.right: parent.right
                            anchors.top: parent.top
                            text: root.deleteKeyName + "  Delete"
                            danger: true
                            primary: true
                            enabled: root.actionEnabled("delete")
                            onClicked: {
                                focusSink.forceActiveFocus()
                                root.runAction("delete")
                            }
                        }
                    }

                    FilePane {
                        id: localPane
                        anchors.left: parent.left
                        anchors.leftMargin: browser.pad
                        anchors.top: toolbar.bottom
                        anchors.topMargin: browser.pad
                        anchors.bottom: bottomBar.top
                        anchors.bottomMargin: browser.pad
                        width: (browser.width - 3 * browser.pad) / 2
                        title: "This computer"
                        path: root.localPath
                        entries: root.localEntries
                        selection: root.localSel
                        cursor: root.localCursor
                        active: root.activeSide === "local"
                        focused: root.view === "browser" && !root.dialogOpen && root.activeSide === "local"
                        loading: root.busy
                        onRowClicked: function(index, modifiers) { root.paneClicked("local", index, modifiers) }
                        onRowActivated: function(index) { root.openEntry("local", index) }
                    }

                    FilePane {
                        id: remotePane
                        anchors.right: parent.right
                        anchors.rightMargin: browser.pad
                        anchors.top: toolbar.bottom
                        anchors.topMargin: browser.pad
                        anchors.bottom: bottomBar.top
                        anchors.bottomMargin: browser.pad
                        width: (browser.width - 3 * browser.pad) / 2
                        title: "Server"
                        path: root.remotePath
                        entries: root.remoteEntries
                        selection: root.remoteSel
                        cursor: root.remoteCursor
                        active: root.activeSide === "remote"
                        focused: root.view === "browser" && !root.dialogOpen && root.activeSide === "remote"
                        loading: root.busy
                        onRowClicked: function(index, modifiers) { root.paneClicked("remote", index, modifiers) }
                        onRowActivated: function(index) { root.openEntry("remote", index) }
                    }

                    Item {
                        id: bottomBar
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        anchors.margins: browser.pad
                        height: root.xfer.active ? Style.space(64) : Style.space(22)

                        Item {
                            id: xferBar
                            visible: root.xfer.active === true
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            height: Style.space(38)

                            FtpButton {
                                id: cancelButton
                                anchors.right: parent.right
                                anchors.top: parent.top
                                height: Style.space(28)
                                text: "Cancel  F8"
                                danger: true
                                onClicked: root.cancelTransfer()
                            }

                            FtpText {
                                anchors.left: parent.left
                                anchors.right: cancelButton.left
                                anchors.rightMargin: Style.space(10)
                                anchors.top: parent.top
                                elide: Text.ElideMiddle
                                text: (root.xfer.op === "upload" ? "Uploading " : "Downloading ")
                                      + (root.xfer.file || "…") + "   ("
                                      + root.xfer.filesDone + "/" + root.xfer.filesTotal + " files, "
                                      + Model.formatSize(root.xfer.bytesDone) + " of "
                                      + Model.formatSize(root.xfer.bytesTotal) + ")"
                            }

                            Rectangle {
                                anchors.left: parent.left
                                anchors.right: cancelButton.left
                                anchors.rightMargin: Style.space(10)
                                anchors.bottom: parent.bottom
                                anchors.bottomMargin: Style.space(4)
                                height: Style.space(8)
                                radius: height / 2
                                color: Model.alpha(Commons.Color.foreground, 0.15)

                                Rectangle {
                                    width: parent.width * Model.fraction(root.xfer.bytesDone, root.xfer.bytesTotal)
                                    height: parent.height
                                    radius: parent.radius
                                    color: Commons.Color.accent
                                }
                            }
                        }

                        FtpText {
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.bottom: parent.bottom
                            height: Style.space(20)
                            verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight
                            urgent: root.statusError
                            dim: !root.statusError
                            font.pixelSize: Style.font.bodySmall
                            text: root.statusText !== "" ? root.statusText
                                  : "Tab: switch pane   Enter: open   Backspace: up   Space: select   F1 / F2: copy / move   " + root.deleteKeyName + ": delete   Esc: hide   Ctrl+Q: quit"
                        }
                    }
                }

                ConfirmDialog {
                    id: confirm
                    onClosed: focusSink.forceActiveFocus()
                }

                PromptDialog {
                    id: prompt
                    onClosed: focusSink.forceActiveFocus()
                }
            }
        }
    }
}
