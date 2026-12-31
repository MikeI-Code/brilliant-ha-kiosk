// For comparison only: the starfield of SaverStars.qml as one small picture for each star, moved in JavaScript.
// All share one texture, and none has an opacity of its own, so that Qt can draw them with one command.
import QtQuick 2.15

Item {
    id: stars
    property bool running: true
    property int count: 120
    property int rate: 20
    property real speed: 0.07
    property var from: []
    property double last: 0
    function fresh(way) { return { x: Math.random() - 0.5, y: Math.random() - 0.5, way: way }; }
    function step() {
        var now = Date.now(), by = Math.min(250, now - last) / 1000 * speed, w = width, h = height;
        last = now;
        for (var i = 0; i < from.length; i++) {
            var s = from[i], item = all.itemAt(i);
            s.way += by;
            if (s.way >= 1) s = from[i] = fresh(0);
            var near = 1 / (1 - 0.94 * s.way);
            item.x = w * (0.5 + 0.55 * s.x * near) - 8;
            item.y = h * (0.5 + 0.55 * s.y * near) - 8;
            item.scale = Math.min(1.6 + 0.55 * near, 8) / 8;
        }
    }
    Component.onCompleted: {
        var list = [];
        for (var i = 0; i < count; i++) list.push(fresh(Math.random()));
        from = list; last = Date.now(); step();
    }
    Repeater { id: all; model: stars.count; Image { source: "star.png"; width: 16; height: 16 } }
    Timer { interval: 1000 / Math.max(1, stars.rate); repeat: true
            running: stars.running && stars.rate > 0; onTriggered: stars.step() }
    NumberAnimation { target: stars; property: "tick"; running: stars.running && stars.rate === 0
                      from: 0; to: 1; duration: 1000; loops: Animation.Infinite }
    property real tick: 0
    onTickChanged: step()
}
