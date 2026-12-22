pragma ComponentBehavior: Bound
import QtQuick
import qs.Commons
import qs.Commons as Commons
import "Model.js" as Model

// One column of the two-pane browser (local or remote). Every folder except the
// root starts with a ".." row that goes up one level.
Rectangle {
    id: pane

    property string title: ""
    property string path: ""
    property var entries: []
    property var selection: ({})
    property int cursor: -1
    property bool active: false     // actions apply to this pane
    property bool focused: false    // the keyboard focus ring is on this pane
    property bool loading: false

    signal rowClicked(int index, int modifiers)
    signal rowActivated(int index)

    readonly property int selectedCount: Model.selectionCount(selection)
    readonly property int itemCount: Model.realCount(entries)

    radius: Style.cornerRadius
    color: Model.alpha(Commons.Color.foreground, 0.03)
    border.width: focused ? 2 : 1
    border.color: focused ? Commons.Color.accent
                : active ? Model.alpha(Commons.Color.accent, 0.5)
                : Model.alpha(Commons.Color.foreground, 0.25)

    onCursorChanged: if (cursor >= 0) list.positionViewAtIndex(cursor, ListView.Contain)

    Item {
        id: header
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Style.space(8)
        height: Style.space(26)

        FtpText {
            id: titleText
            anchors.verticalCenter: parent.verticalCenter
            text: pane.title
            strong: true
        }

        FtpText {
            anchors.left: titleText.right
            anchors.leftMargin: Style.space(10)
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: pane.path
            dim: true
            elide: Text.ElideLeft
            horizontalAlignment: Text.AlignRight
        }
    }

    Rectangle {
        id: divider
        anchors.top: header.bottom
        anchors.topMargin: Style.space(4)
        anchors.left: parent.left
        anchors.right: parent.right
        height: 1
        color: Model.alpha(Commons.Color.foreground, 0.15)
    }

    ListView {
        id: list
        anchors.top: divider.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: footerText.top
        anchors.margins: Style.space(2)
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        model: pane.entries

        delegate: Rectangle {
            id: row

            required property var modelData
            required property int index

            readonly property bool isParent: modelData.parent === true
            readonly property bool isDir: modelData.type === "dir"
            readonly property bool selected: !isParent && Model.isSelected(pane.selection, modelData.name)

            width: list.width
            height: Style.space(24)
            radius: Style.cornerRadius / 2
            color: selected ? Model.alpha(Commons.Color.accent, 0.28)
                 : mouse.containsMouse ? Model.alpha(Commons.Color.foreground, 0.07)
                 : "transparent"
            border.width: (pane.active && index === pane.cursor) ? 1 : 0
            border.color: Commons.Color.accent

            FtpText {
                anchors.left: parent.left
                anchors.leftMargin: Style.space(8)
                anchors.right: sizeText.left
                anchors.rightMargin: Style.space(8)
                anchors.verticalCenter: parent.verticalCenter
                text: row.isParent ? ".." : row.modelData.name + (row.isDir ? "/" : "")
                color: row.isDir ? Commons.Color.accent : Commons.Color.foreground
                strong: row.isDir
                elide: Text.ElideRight
            }

            FtpText {
                id: sizeText
                anchors.right: dateText.left
                anchors.rightMargin: Style.space(8)
                anchors.verticalCenter: parent.verticalCenter
                width: Style.space(70)
                horizontalAlignment: Text.AlignRight
                dim: true
                text: row.isDir ? "" : Model.formatSize(row.modelData.size)
            }

            FtpText {
                id: dateText
                anchors.right: parent.right
                anchors.rightMargin: Style.space(8)
                anchors.verticalCenter: parent.verticalCenter
                width: Style.space(115)
                dim: true
                text: Model.formatTime(row.modelData.modified)
            }

            MouseArea {
                id: mouse
                anchors.fill: parent
                hoverEnabled: true
                onClicked: function(event) { pane.rowClicked(row.index, event.modifiers) }
                onDoubleClicked: pane.rowActivated(row.index)
            }
        }

        // Shown below the ".." row (if any) when the folder has nothing in it.
        FtpText {
            anchors.horizontalCenter: parent.horizontalCenter
            y: Style.space(40)
            visible: pane.itemCount === 0
            dim: true
            text: pane.loading ? "Loading…" : "Empty folder"
        }
    }

    FtpText {
        id: footerText
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: Style.space(8)
        height: Style.space(20)
        dim: true
        font.pixelSize: Style.font.bodySmall
        text: Model.plural(pane.itemCount, "item", "items")
              + (pane.selectedCount > 0 ? ", " + pane.selectedCount + " selected" : "")
    }
}
