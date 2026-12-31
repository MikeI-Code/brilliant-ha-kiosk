// Screensaver background: rain on a black screen, with splashes and, now and then, soft lightning (SaverField.qml).
import QtQuick 2.15

SaverField {
    id: rain
    prefix: "SCREENSAVER_RAIN_"
    pace: 0.5
    usual: 30
    plain: "#a9c8f0"
    property real wind: 0               // how far a drop goes sideways, as a part of how far it falls; below 0: to the left
    extra: wind
    function readOwn(settings) {
        wind = pick(settings, "WIND", { calm: 0, light_left: -0.12, light_right: 0.12, strong_left: -0.35, strong_right: 0.35 }, "calm");
    }

    // Four fifths of a drop's way are its fall, and the rest is its splash. Near drops are faster, larger, and
    // brighter, and land lower on the screen.
    fly: "
            void fly(highp float light) {
                highp float near = random(light, 0.9);
                near = 0.3 + 0.7 * near * near;
                highp float way;
                highp float fall = begin(light, 64.0 + floor(40.0 * near), way);
                highp float ground = area.y * (0.88 + 0.11 * near);
                highp float fallen = min(way / 0.8, 1.0) * (ground + 0.1 * area.y);
                highp float reach = extra * (ground + 0.1 * area.y);
                place.x = random(light, fall) * (area.x + abs(reach)) - max(reach, 0.0) + extra * fallen;
                place.y = fallen - 0.1 * area.y;
                glow = 0.25 + 0.75 * near;
                if (way < 0.8) {
                    along = normalize(vec2(extra, 1.0));
                    radius = 1.8 + 1.6 * near;
                    tail = 0.09 * area.y * near / radius;
                } else {
                    highp float splash = (way - 0.8) / 0.2;
                    along = vec2(1.0, 0.0);
                    radius = (8.0 + 30.0 * near) * (0.35 + 0.65 * splash);
                    wide = 0.4;
                    tail = -1.0;
                    glow = min(1.0, 1.6 * glow) * (1.0 - splash * splash);
                }
            }"

    Rectangle { id: sky; anchors.fill: parent; color: "#8fa6d8"; opacity: 0; visible: opacity > 0 }
    SequentialAnimation {
        id: lightning
        NumberAnimation { target: sky; property: "opacity"; to: 0.3; duration: 90 }
        NumberAnimation { target: sky; property: "opacity"; to: 0.08; duration: 160 }
        NumberAnimation { target: sky; property: "opacity"; to: 0.22; duration: 90 }
        NumberAnimation { target: sky; property: "opacity"; to: 0; duration: 700; easing.type: Easing.OutQuad }
    }
    // A timer, and no pause in the animation: an animation that waits still asks for every picture.
    Timer {
        interval: 30000 + Math.random() * 60000; running: true; repeat: true
        onTriggered: { lightning.start(); interval = 30000 + Math.random() * 60000; }
    }
}
