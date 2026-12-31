// The drop shadow of a text of the screensaver, for SCREENSAVER_SHADE=shadow: put it into the Label or Icon and
// give it the item's `shadow`. The text once more, a little lower and to the right, with a soft edge. One more
// drawing command for each text, and none while there is no shadow.
import QtQuick 2.15
import "."

Text {
    property color shadow: "transparent"
    readonly property bool shown: shadow.a > 0
    z: -1
    x: Theme.u; y: Theme.u
    width: parent.width; height: parent.height
    visible: shown
    text: shown ? parent.text : ""
    font: parent.font
    textFormat: parent.textFormat; wrapMode: parent.wrapMode; elide: parent.elide; lineHeight: parent.lineHeight
    maximumLineCount: parent.maximumLineCount
    horizontalAlignment: parent.horizontalAlignment
    renderType: Text.QtRendering
    color: shadow
    style: Text.Outline
    styleColor: Qt.rgba(shadow.r, shadow.g, shadow.b, shadow.a / 2)
}
