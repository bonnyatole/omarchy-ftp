// Pure helpers for the FTP panel. No QML imports, so the path/selection logic
// can run under node for tests (see tests/model.test.js). Only alpha() needs
// the QML global `Qt`.

function joinPath(dir, name) {
    if (!dir || dir === "/")
        return "/" + name
    return dir.replace(/\/+$/, "") + "/" + name
}

function parentPath(path) {
    if (!path || path === "/")
        return "/"
    var p = path.replace(/\/+$/, "")
    var i = p.lastIndexOf("/")
    return i <= 0 ? "/" : p.substring(0, i)
}

function baseName(path) {
    var p = (path || "").replace(/\/+$/, "")
    return p.substring(p.lastIndexOf("/") + 1)
}

function formatSize(n) {
    if (n === undefined || n === null)
        return ""
    var units = ["B", "KB", "MB", "GB", "TB"]
    var v = Number(n)
    var u = 0
    while (v >= 1024 && u < units.length - 1) {
        v /= 1024
        u++
    }
    return (u === 0 ? String(v) : v.toFixed(v >= 100 ? 0 : 1)) + " " + units[u]
}

function formatTime(epoch) {
    if (epoch === undefined || epoch === null)
        return ""
    var d = new Date(epoch * 1000)
    function two(x) { return (x < 10 ? "0" : "") + x }
    return d.getFullYear() + "-" + two(d.getMonth() + 1) + "-" + two(d.getDate())
         + " " + two(d.getHours()) + ":" + two(d.getMinutes())
}

function alpha(c, a) {
    return Qt.rgba(c.r, c.g, c.b, a)
}

function parseObject(text) {
    try {
        var v = JSON.parse(text)
        return (v && typeof v === "object" && !Array.isArray(v)) ? v : {}
    } catch (e) {
        return {}
    }
}

function plural(n, one, many) {
    return n + " " + (n === 1 ? one : many)
}

// "10 minutes", "1 minute", "about 12 seconds" (for odd values set during tests).
function describeMinutes(m) {
    if (m >= 1) return plural(Math.round(m), "minute", "minutes")
    return "about " + plural(Math.max(1, Math.round(m * 60)), "second", "seconds")
}

// "Copied 2 items to /x." plus a warning when links / special files were left out.
function transferResult(verb, what, dest, skipped) {
    var text = verb + " " + what + " to " + dest + "."
    if (skipped > 0)
        text += " " + plural(skipped, "item was", "items were") + " skipped (links and special files are not transferred)."
    return text
}

function describeItems(items) {
    return items.length === 1 ? "\"" + items[0].name + "\"" : plural(items.length, "item", "items")
}

// ---- the ".." row ------------------------------------------------------------
// Every folder except the root starts with a synthetic ".." entry. It can be
// opened (goes up) but is never selected, copied, renamed or deleted.

function isParent(entry) {
    return !!entry && entry.parent === true
}

function withParent(path, entries) {
    if (!path || path === "/")
        return entries
    return [{ name: "..", type: "dir", size: 0, modified: null, parent: true }].concat(entries)
}

function realCount(entries) {
    var n = 0
    for (var i = 0; i < entries.length; i++)
        if (!isParent(entries[i]))
            n++
    return n
}

function indexOfName(entries, name) {
    for (var i = 0; i < entries.length; i++)
        if (entries[i].name === name && !isParent(entries[i]))
            return i
    return -1
}

// ---- selection ---------------------------------------------------------------

// Selections are plain objects; keys get a prefix so that names such as
// "__proto__" or "constructor" are ordinary entries.
function selKey(name) { return "n:" + name }
function isSelected(selection, name) { return Object.prototype.hasOwnProperty.call(selection, selKey(name)) && selection[selKey(name)] === true }
function selectionCount(selection) { return Object.keys(selection).length }

// Which layout is active, from `hyprctl devices -j`: the main keyboard's
// layout list (e.g. "it,us"), picking active_layout_index when present.
function keyboardLayout(devices) {
    var list = devices && Array.isArray(devices.keyboards) ? devices.keyboards : []
    var kb = null
    for (var i = 0; i < list.length; i++) {
        if (list[i] && list[i].main === true) { kb = list[i]; break }
    }
    if (!kb && list.length > 0) kb = list[0]
    if (!kb || typeof kb.layout !== "string")
        return ""
    var parts = kb.layout.split(",")
    var idx = typeof kb.active_layout_index === "number" ? kb.active_layout_index : 0
    return (parts[idx] !== undefined ? parts[idx] : parts[0]).trim()
}

// The word printed on the Delete key of a physical keyboard for that XKB layout.
// Best effort (keycaps differ by model); anything unknown falls back to "Del".
function deleteKeyLabel(layout) {
    var l = String(layout || "").trim().toLowerCase()
    var variant = ""
    var m = /^([^()]*)\(([^)]*)\)$/.exec(l)
    if (m) { l = m[1].trim(); variant = m[2].trim() }
    switch (l) {
    case "it": return "Canc"
    case "de": case "at": return "Entf"
    case "ch": return variant === "fr" ? "Suppr" : "Entf"
    case "fr": case "be": return "Suppr"
    case "es": case "latam": return "Supr"
    default: return "Del"
    }
}

// Items to act on: the selected entries, or the entry under the cursor.
function selectedItems(entries, selection, cursor) {
    var out = []
    for (var i = 0; i < entries.length; i++) {
        if (!isParent(entries[i]) && isSelected(selection, entries[i].name))
            out.push({ name: entries[i].name, type: entries[i].type, size: entries[i].size || 0 })
    }
    if (out.length === 0 && cursor >= 0 && cursor < entries.length && !isParent(entries[cursor])) {
        var e = entries[cursor]
        out.push({ name: e.name, type: e.type, size: e.size || 0 })
    }
    return out
}

function rangeSelection(entries, a, b) {
    var sel = {}
    if (entries.length === 0)
        return sel
    var lo = Math.max(0, Math.min(a < 0 ? b : a, b))
    var hi = Math.min(entries.length - 1, Math.max(a < 0 ? b : a, b))
    for (var i = lo; i <= hi; i++)
        if (!isParent(entries[i]))
            sel[selKey(entries[i].name)] = true
    return sel
}

function singleSelection(entries, index) {
    var sel = {}
    if (index >= 0 && index < entries.length && !isParent(entries[index]))
        sel[selKey(entries[index].name)] = true
    return sel
}

function allSelection(entries) {
    var sel = {}
    for (var i = 0; i < entries.length; i++)
        if (!isParent(entries[i]))
            sel[selKey(entries[i].name)] = true
    return sel
}

function toggled(selection, name) {
    var sel = {}
    for (var k in selection)
        sel[k] = selection[k]
    var key = selKey(name)
    if (sel[key] === true)
        delete sel[key]
    else
        sel[key] = true
    return sel
}

function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v))
}

function fraction(done, total) {
    return total > 0 ? clamp(done / total, 0, 1) : 0
}

// ---- connection history --------------------------------------------------------

function securityLabel(security) {
    return security === "plain" ? "plain FTP" : security === "ftps-insecure" ? "FTPS, any certificate" : "FTPS"
}

// "user@host" (":port" if not 21) for a remembered connection.
function describeConnection(e) {
    return (e.user ? e.user + "@" : "") + e.host + (e.port !== 21 ? ":" + e.port : "")
}

// ---- keyboard focus ring -------------------------------------------------------

// The next focus stop after `current` (going `step` = +1 or -1, wrapping),
// skipping stops for which isEnabled(i) is false. Stays put if none is enabled.
function nextStop(current, count, step, isEnabled) {
    for (var n = 1; n <= count; n++) {
        var i = (((current + step * n) % count) + count) % count
        if (isEnabled(i))
            return i
    }
    return current
}

if (typeof module !== "undefined")
    module.exports = { joinPath, parentPath, baseName, formatSize, formatTime, parseObject, plural,
                       describeItems, isParent, withParent, realCount, indexOfName, selectedItems,
                       describeMinutes, transferResult, keyboardLayout, deleteKeyLabel, selKey, isSelected, selectionCount, rangeSelection, singleSelection, allSelection, toggled, clamp, fraction,
                       securityLabel, describeConnection, nextStop }
