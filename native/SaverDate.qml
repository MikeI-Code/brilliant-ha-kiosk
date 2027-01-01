// The date on the screensaver. SCREENSAVER_DATE=0 hides it.
// What a widget of the foreground is: see SaverForeground.qml. SCREENSAVER_DATE_FORM:
//   long      Wednesday, December 30            short    Wed, Dec 30
//   weekday   the weekday in large letters, and the day under it
//   tiny_mdy  12/30/26, very small, in the corner of the screen
//   tiny_dmy  30/12/26, the same
import QtQuick 2.15
import "."

Item {
    id: date
    readonly property string key: "DATE"
    readonly property string home: "bottom_outer_left"
    readonly property var forms: ["long", "short", "weekday", "tiny_mdy", "tiny_dmy"]
    property string form: "long"
    property bool active: false
    property bool on: true
    readonly property bool has: on
    readonly property bool joins: true
    readonly property bool snug: form === "tiny_mdy" || form === "tiny_dmy"
    property color ink: "#ffffff"
    property color faint: ink
    property string side: "left"
    property int step: 0
    property int lines: 0
    property date now: new Date()
    function read(settings) { on = settings.on("SCREENSAVER_DATE"); }

    readonly property string text: Qt.formatDate(now, ({ short: "ddd, MMM d", weekday: "MMMM d", tiny_mdy: "MM/dd/yy", tiny_dmy: "dd/MM/yy" })[form] || "dddd, MMMM d")
    readonly property int footLines: snug ? 0 : form === "long" && step > 1 ? 2 : 1
    readonly property real head: form === "weekday" ? name.implicitWidth : 0
    readonly property var small: form === "long" ? [whole.advanceWidth, whole.advanceWidth, Math.max(day.advanceWidth, month.advanceWidth)] : [whole.advanceWidth]
    readonly property var feet: snug ? undefined : small
    readonly property var widths: small.map(function (w) { return Math.max(w, head); })
    implicitHeight: column.implicitHeight
    TextMetrics { id: whole; font: line.font; text: date.text }
    TextMetrics { id: day; font: line.font; text: Qt.formatDate(date.now, "dddd") }
    TextMetrics { id: month; font: line.font; text: Qt.formatDate(date.now, "MMMM d") }

    readonly property int align: side === "right" ? Text.AlignRight : side === "center" ? Text.AlignHCenter : Text.AlignLeft
    Column {
        id: column
        width: parent.width
        Label { id: name; visible: date.form === "weekday"; width: parent.width; horizontalAlignment: date.align; elide: Text.ElideNone
                size: 32; font.weight: Theme.clockWeight; color: date.ink; text: day.text }
        Label { id: line; width: parent.width; horizontalAlignment: date.align; elide: Text.ElideNone
                size: date.snug ? 12 : 16; color: date.snug ? date.ink : date.faint
                // Empty lines keep the time above it level with the temperature beside it.
                text: (date.footLines === 2 ? day.text + "\n" + month.text : date.text)
                      + (date.snug ? "" : "\n".repeat(Math.max(0, date.lines - date.footLines))) }
    }
}
