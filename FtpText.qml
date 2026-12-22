import QtQuick
import qs.Commons
import qs.Commons as Commons
import "Model.js" as Model

// Text with the shell's font and palette.
Text {
    // Server-supplied strings (file names, errors) must never be parsed as HTML.
    textFormat: Text.PlainText
    property bool dim: false
    property bool strong: false
    property bool urgent: false

    color: urgent ? Commons.Color.urgent
         : dim ? Model.alpha(Commons.Color.foreground, 0.65)
         : Commons.Color.foreground
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    font.bold: strong
}
