// Horizontal drag bar (brightness / volume). Emits committed(value 0..1) on release, but only
// after a real drag, so a brush can't set a level. A plain tap emits tapped() instead, which the
// tile treats like a tap on the card (e.g. a light toggles), so the whole tile answers taps.
import QtQuick 2.15
import "."
import "Style.mjs" as Style

Rectangle {
    id: bar
    property real value: 0              // 0..1 from HA
    property color fill: Theme.amber
    property bool dragging: drag.pressed
    property real _live: 0
    // After release, keep showing where the finger left the bar until HA reports the new value
    // (or 3 s pass), so the fill doesn't snap back to the old level and then forward again.
    property bool holding: false
    readonly property real shown: (dragging || holding) ? _live : value
    onValueChanged: holding = false
    Timer { id: holdTimer; interval: 3000; onTriggered: bar.holding = false }
    signal committed(real v)
    signal tapped()

    height: 40 * Theme.u + Theme.grow(12)
    radius: Theme.corner(10)
    color: Theme.track

    Rectangle {
        id: level
        anchors { left: parent.left; top: parent.top; bottom: parent.bottom }
        width: Math.max(parent.radius * 2, parent.width * bar.shown)
        radius: parent.radius
        color: Qt.rgba(bar.fill.r, bar.fill.g, bar.fill.b, 0.9)
        visible: bar.shown > 0
    }
    Label {
        id: percent
        anchors { right: parent.right; rightMargin: 10 * Theme.u; verticalCenter: parent.verticalCenter }
        size: 12
        color: Theme.text
        text: Math.round(bar.shown * 100) + "%"
    }
    // Where the bar is behind the number, in a color that shows on it, if the bar has the color of the text.
    Item {
        anchors { left: parent.left; top: parent.top; bottom: parent.bottom }
        width: level.visible ? level.width : 0
        clip: true
        visible: !Qt.colorEqual(ink, Theme.text)
        readonly property color ink: Style.inkOn(String(bar.fill), String(Theme.text))
        Label { x: percent.x; y: percent.y; size: 12; color: parent.ink; text: percent.text }
    }
    MouseArea {
        id: drag
        anchors.fill: parent
        preventStealing: true
        property real x0: 0
        property bool moved: false
        function at(x) { return Math.max(0, Math.min(1, x / bar.width)); }
        onPressed: { x0 = mouse.x; moved = false; bar._live = at(mouse.x); }
        onPositionChanged: {
            bar._live = at(mouse.x);
            if (Math.abs(mouse.x - x0) > 8 * Theme.u) moved = true;
        }
        // Only a real drag changes the level; a plain tap is passed on to the tile.
        onReleased: {
            if (Panel.multi) return;
            if (moved) { bar.holding = true; holdTimer.restart(); bar.committed(bar._live); }
            else bar.tapped();
        }
    }
}
