// The time on the screensaver, without the date (SaverDate.qml). SCREENSAVER_CLOCK=0 hides it.
// What a widget of the foreground is: see SaverForeground.qml. SCREENSAVER_CLOCK_FORM:
//   large     in large, thin numbers            small    half as large
//   giant     as wide as the screen allows      stacked  the hour above the minutes
//   analog    a face with two hands             tiny     very small, in the corner of the screen
import QtQuick 2.15
import "."

Item {
    id: clock
    readonly property string key: "CLOCK"
    readonly property string home: "bottom_outer_left"
    readonly property var forms: ["large", "small", "giant", "stacked", "analog", "tiny"]
    property string form: "large"
    property bool active: false
    property bool on: true
    readonly property bool has: on
    readonly property bool snug: form === "tiny"
    property color ink: "#ffffff"
    property string side: "left"
    property real room: 0
    property date now: new Date()
    function read(settings) { on = settings.on("SCREENSAVER_CLOCK"); }

    readonly property bool analog: form === "analog"
    readonly property real giant: room > 0 ? 98 * room / (full.advanceWidth * Theme.u) : 64
    readonly property var widths: form === "giant" ? undefined : [analog ? face.width : time.implicitWidth]
    implicitHeight: analog ? face.height + 10 * Theme.u : time.implicitHeight
    // Always as large as four digits allow, so that it does not change at ten and at one o'clock.
    TextMetrics { id: full; font.family: Theme.font; font.weight: Theme.clockWeight; font.pixelSize: 100; text: "00:00" }

    Label {
        id: time
        visible: !clock.analog
        width: parent.width; elide: Text.ElideNone
        horizontalAlignment: clock.side === "right" ? Text.AlignRight : clock.side === "center" ? Text.AlignHCenter : Text.AlignLeft
        size: ({ small: 32, giant: clock.giant, stacked: 84, tiny: 12 })[clock.form] || 64
        font.weight: clock.form === "tiny" ? Font.Normal : Theme.clockWeight
        lineHeight: clock.form === "stacked" ? 0.76 : 1
        bottomPadding: clock.form === "stacked" ? 20 * Theme.u : 0      // which the line height takes from the last line too
        color: clock.ink
        text: Qt.formatTime(clock.now, clock.form === "stacked" ? "h\nmm AP" : "h:mm AP").replace(/\s*[AP]M$/i, "")
    }

    // Two hands and no third for the seconds, so it is drawn once a minute like the others.
    Rectangle {
        id: face
        visible: clock.analog
        x: clock.side === "right" ? parent.width - width : clock.side === "center" ? (parent.width - width) / 2 : 0
        width: 150 * Theme.u; height: width; radius: width / 2; antialiasing: true
        color: "transparent"; border.color: clock.ink; border.width: 2 * Theme.u
        component Hand: Rectangle {
            property real way: 0                         // in degrees from the top
            x: (face.width - width) / 2; y: face.height / 2 - height
            radius: width / 2; antialiasing: true; color: clock.ink
            transformOrigin: Item.Bottom; rotation: way
        }
        Repeater {
            model: 4
            Item {
                anchors.fill: parent; rotation: index * 90
                Rectangle { x: (parent.width - width) / 2; y: 8 * Theme.u; width: 2 * Theme.u; height: 9 * Theme.u; color: clock.ink; antialiasing: true }
            }
        }
        Hand { width: 5 * Theme.u; height: face.height * 0.27; way: (clock.now.getHours() % 12) * 30 + clock.now.getMinutes() / 2 }
        Hand { width: 3 * Theme.u; height: face.height * 0.39; way: clock.now.getMinutes() * 6 }
    }
}
