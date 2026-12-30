// One color, or a gradient of up to four, as CSS draws it: turned to its direction, and as long as it
// takes to reach the corners.
import QtQuick 2.15

Item {
    id: fill
    property var colors: ["#000000"]
    property real angle: 180             // degrees, as in CSS: 180 = top to bottom
    clip: true
    // The stop'th of the gradient's four stops: the last color fills those there is no color for.
    function stopColor(stop) { return colors.length ? colors[Math.min(stop, colors.length - 1)] : "black"; }
    function stopPlace(stop) { return colors.length > 1 ? Math.min(1, stop / (colors.length - 1)) : stop / 3; }

    Rectangle {
        readonly property real sin: Math.abs(Math.sin(fill.angle * Math.PI / 180))
        readonly property real cos: Math.abs(Math.cos(fill.angle * Math.PI / 180))
        anchors.centerIn: parent
        width: fill.width * cos + fill.height * sin + 2
        height: fill.width * sin + fill.height * cos
        rotation: fill.angle - 180
        gradient: Gradient {
            GradientStop { position: fill.stopPlace(0); color: fill.stopColor(0) }
            GradientStop { position: fill.stopPlace(1); color: fill.stopColor(1) }
            GradientStop { position: fill.stopPlace(2); color: fill.stopColor(2) }
            GradientStop { position: fill.stopPlace(3); color: fill.stopColor(3) }
        }
    }
}
