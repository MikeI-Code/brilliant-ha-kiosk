// The clock of the screensaver: the time, and the date under it. SCREENSAVER_CLOCK=0 hides it.
// What an item of the foreground is: see SaverForeground.qml.
import QtQuick 2.15
import "."

Item {
    id: clock
    readonly property string key: "CLOCK"
    readonly property string home: "bottom_outer_left"
    readonly property var forms: ["large"]
    property string form: "large"
    property bool active: false
    property bool on: true
    readonly property bool has: on
    property color ink: "#ffffff"
    property color faint: ink
    property color shadow: "transparent"
    property string side: "left"
    property int step: 0
    property int lines: 0
    function read(settings) { on = settings.on("SCREENSAVER_CLOCK"); }

    property date now: minute.now
    Minute { id: minute; running: clock.active && clock.on }

    readonly property int footLines: step > 1 ? 2 : 1
    readonly property var feet: [whole.advanceWidth, whole.advanceWidth, Math.max(day.advanceWidth, month.advanceWidth)]
    readonly property var widths: feet.map(function (w) { return Math.max(w, time.implicitWidth); })
    implicitHeight: column.implicitHeight
    TextMetrics { id: whole; font: date.font; text: Qt.formatDate(clock.now, "dddd, MMMM d") }
    TextMetrics { id: day; font: date.font; text: Qt.formatDate(clock.now, "dddd") }
    TextMetrics { id: month; font: date.font; text: Qt.formatDate(clock.now, "MMMM d") }

    readonly property int align: side === "right" ? Text.AlignRight : side === "center" ? Text.AlignHCenter : Text.AlignLeft
    Column {
        id: column
        width: parent.width
        Label { id: time; width: parent.width; horizontalAlignment: clock.align; elide: Text.ElideNone
                size: 64; font.weight: Theme.clockWeight; color: clock.ink
                text: Qt.formatTime(clock.now, "h:mm AP").replace(/\s*[AP]M$/i, "")
                SaverShadow { shadow: clock.shadow } }
        Label { id: date; width: parent.width; horizontalAlignment: clock.align; elide: Text.ElideNone
                size: 16; color: clock.faint
                // Empty lines keep the time level with the temperature beside it.
                text: (clock.footLines === 2 ? day.text + "\n" + month.text : whole.text) + "\n".repeat(Math.max(0, clock.lines - clock.footLines))
                SaverShadow { shadow: clock.shadow } }
    }
}
