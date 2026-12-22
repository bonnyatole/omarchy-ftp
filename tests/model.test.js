// Run with: node tests/model.test.js
const assert = require("assert")
const M = require("../Model.js")

assert.strictEqual(M.joinPath("/", "a"), "/a")
assert.strictEqual(M.joinPath("/x/y", "a b"), "/x/y/a b")
assert.strictEqual(M.joinPath("/x/y/", "a"), "/x/y/a")
assert.strictEqual(M.parentPath("/"), "/")
assert.strictEqual(M.parentPath("/a"), "/")
assert.strictEqual(M.parentPath("/a/b/c"), "/a/b")
assert.strictEqual(M.parentPath("/a/b/"), "/a")

assert.strictEqual(M.formatSize(0), "0 B")
assert.strictEqual(M.formatSize(1023), "1023 B")
assert.strictEqual(M.formatSize(1536), "1.5 KB")
assert.strictEqual(M.formatSize(5 * 1024 * 1024), "5.0 MB")
assert.strictEqual(M.formatSize(300 * 1024 * 1024), "300 MB")
assert.strictEqual(M.formatSize(null), "")
assert.strictEqual(M.formatTime(null), "")
assert.match(M.formatTime(1700000000), /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/)

assert.deepStrictEqual(M.parseObject('{"host":"h"}'), { host: "h" })
assert.deepStrictEqual(M.parseObject("nonsense"), {})
assert.deepStrictEqual(M.parseObject("[1]"), {})
assert.deepStrictEqual(M.parseObject("null"), {})
assert.deepStrictEqual(M.parseObject(undefined), {})

const S = (...names) => Object.fromEntries(names.map(n => [M.selKey(n), true]))
const list = [
    { name: "d", type: "dir", size: 0 },
    { name: "a.txt", type: "file", size: 5 },
    { name: "b.txt", type: "file", size: 7 },
    { name: "c.txt", type: "file", size: 9 },
]
assert.deepStrictEqual(M.rangeSelection(list, 1, 3), S("a.txt", "b.txt", "c.txt"))
assert.deepStrictEqual(M.rangeSelection(list, 3, 2), S("b.txt", "c.txt"))
assert.deepStrictEqual(M.rangeSelection(list, -1, 2), S("b.txt"))
assert.deepStrictEqual(M.rangeSelection([], 0, 0), {})
assert.deepStrictEqual(M.singleSelection(list, 2), S("b.txt"))
assert.deepStrictEqual(M.singleSelection(list, 9), {})
assert.strictEqual(Object.keys(M.allSelection(list)).length, 4)

const sel = S("a.txt")
const t = M.toggled(sel, "b.txt")
assert.deepStrictEqual(t, S("a.txt", "b.txt"))
assert.deepStrictEqual(sel, S("a.txt"))               // original untouched
assert.deepStrictEqual(M.toggled(t, "a.txt"), S("b.txt"))

assert.deepStrictEqual(M.selectedItems(list, S("b.txt", "d"), 3).map(i => i.name), ["d", "b.txt"])
assert.deepStrictEqual(M.selectedItems(list, {}, 3), [{ name: "c.txt", type: "file", size: 9 }])
assert.deepStrictEqual(M.selectedItems(list, {}, -1), [])
assert.deepStrictEqual(M.selectedItems(list, S("gone"), -1), [])

assert.strictEqual(M.describeItems([{ name: "x" }]), '"x"')
assert.strictEqual(M.describeItems([{ name: "x" }, { name: "y" }]), "2 items")
assert.strictEqual(M.fraction(5, 10), 0.5)
assert.strictEqual(M.fraction(5, 0), 0)
assert.strictEqual(M.fraction(15, 10), 1)


// ---- the ".." row ----
assert.strictEqual(M.baseName("/a/b/c"), "c")
assert.strictEqual(M.baseName("/a/b/"), "b")
assert.strictEqual(M.baseName("/"), "")
assert.strictEqual(M.withParent("/", list), list)                     // no ".." at the root
const wp = M.withParent("/home/u", list)
assert.strictEqual(wp.length, 5)
assert.deepStrictEqual([wp[0].name, wp[0].type, wp[0].parent], ["..", "dir", true])
assert.strictEqual(list.length, 4)                                    // original untouched
assert.strictEqual(M.realCount(wp), 4)
assert.strictEqual(M.indexOfName(wp, "b.txt"), 3)
assert.strictEqual(M.indexOfName(wp, ".."), -1)
assert.strictEqual(M.isParent(wp[0]), true)
assert.strictEqual(M.isParent(wp[1]), false)
assert.strictEqual(M.isParent(null), false)
// ".." is never part of a selection or an action
assert.deepStrictEqual(M.selectedItems(wp, {}, 0), [])                // cursor on ".."
assert.deepStrictEqual(M.selectedItems(wp, S(".."), -1), [])
assert.deepStrictEqual(M.selectedItems(wp, {}, 2).map(i => i.name), ["a.txt"])
assert.deepStrictEqual(M.singleSelection(wp, 0), {})
assert.deepStrictEqual(M.rangeSelection(wp, 0, 2), S("d", "a.txt"))
assert.strictEqual(Object.keys(M.allSelection(wp)).length, 4)
assert.strictEqual(M.allSelection(wp)[M.selKey("..")], undefined)

// ---- focus ring ----
const on = () => true
assert.strictEqual(M.nextStop(0, 5, 1, on), 1)
assert.strictEqual(M.nextStop(4, 5, 1, on), 0)                        // wraps forward
assert.strictEqual(M.nextStop(0, 5, -1, on), 4)                       // wraps backward
assert.strictEqual(M.nextStop(1, 5, 1, i => i !== 2), 3)              // skips disabled
assert.strictEqual(M.nextStop(3, 5, -1, i => i !== 2), 1)
assert.strictEqual(M.nextStop(2, 5, 1, () => false), 2)               // nothing enabled: stay
assert.strictEqual(M.nextStop(2, 1, 1, on), 0)

// ---- connection history ----
assert.strictEqual(M.describeConnection({ host: "h", port: 21, user: "u" }), "u@h")
assert.strictEqual(M.describeConnection({ host: "h", port: 2121, user: "" }), "h:2121")
assert.strictEqual(M.securityLabel("plain"), "plain FTP")
assert.strictEqual(M.securityLabel("ftps"), "FTPS")
assert.strictEqual(M.securityLabel("ftps-insecure"), "FTPS, any certificate")

console.log("Model.js: all tests passed")

// ---- selection with hostile names ----
for (const bad of ["__proto__", "constructor", "toString", "hasOwnProperty"]) {
    const t2 = M.toggled({}, bad)
    assert.strictEqual(M.isSelected(t2, bad), true, bad)
    assert.strictEqual(M.selectionCount(t2), 1)
    assert.strictEqual(M.isSelected({}, bad), false, bad)
    assert.strictEqual(M.isSelected(M.toggled(t2, bad), bad), false)
    const items = [{ name: bad, type: "file", size: 1 }, { name: "x", type: "file", size: 1 }]
    assert.deepStrictEqual(M.selectedItems(items, M.singleSelection(items, 0), -1).map(i => i.name), [bad])
    assert.deepStrictEqual(M.selectedItems(items, M.allSelection(items), -1).map(i => i.name), [bad, "x"])
}

// ---- Delete key label by keyboard layout ----
assert.strictEqual(M.deleteKeyLabel("it"), "Canc")
assert.strictEqual(M.deleteKeyLabel("IT"), "Canc")
assert.strictEqual(M.deleteKeyLabel("de"), "Entf")
assert.strictEqual(M.deleteKeyLabel("ch"), "Entf")
assert.strictEqual(M.deleteKeyLabel("ch(fr)"), "Suppr")
assert.strictEqual(M.deleteKeyLabel("fr"), "Suppr")
assert.strictEqual(M.deleteKeyLabel("es"), "Supr")
assert.strictEqual(M.deleteKeyLabel("latam"), "Supr")
assert.strictEqual(M.deleteKeyLabel("us"), "Del")
assert.strictEqual(M.deleteKeyLabel(""), "Del")
assert.strictEqual(M.deleteKeyLabel(undefined), "Del")
const dev = { keyboards: [
    { name: "power-button", layout: "us", main: false },
    { name: "kbd", layout: "it,us", main: true, active_keymap: "English (US)" } ] }
assert.strictEqual(M.keyboardLayout(dev), "it")                       // main keyboard, first entry
assert.strictEqual(M.keyboardLayout({ keyboards: [{ layout: "de,it", active_layout_index: 1 }] }), "it")
assert.strictEqual(M.keyboardLayout({ keyboards: [{ layout: "fr" }] }), "fr")
assert.strictEqual(M.keyboardLayout({}), "")
assert.strictEqual(M.keyboardLayout(null), "")
assert.strictEqual(M.deleteKeyLabel(M.keyboardLayout({ keyboards: [{ layout: "it", main: true }] })), "Canc")

assert.strictEqual(M.describeMinutes(10), "10 minutes")
assert.strictEqual(M.describeMinutes(1), "1 minute")
assert.strictEqual(M.describeMinutes(0.2), "about 12 seconds")
assert.strictEqual(M.describeMinutes(0.001), "about 1 second")

assert.strictEqual(M.transferResult("Copied", "3 items", "/x", 0), "Copied 3 items to /x.")
assert.strictEqual(M.transferResult("Copied", "3 items", "/x", undefined), "Copied 3 items to /x.")
assert.strictEqual(M.transferResult("Copied", "3 items", "/x", 1),
    "Copied 3 items to /x. 1 item was skipped (links and special files are not transferred).")
assert.strictEqual(M.transferResult("Copied", "3 items", "/x", 2).indexOf("2 items were skipped") > 0, true)
