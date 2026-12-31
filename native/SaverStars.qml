// Screensaver background: stars that fly toward the viewer from the middle of a black screen (SaverField.qml).
import QtQuick 2.15

SaverField {
    id: stars
    prefix: "SCREENSAVER_STARS_"
    pace: 0.07
    property real trail: 0              // how long the trail is, as a part of the star's way; 0: none
    extra: trail
    function readOwn(settings) {
        trail = pick(settings, "TRAILS", { off: 0, short: 0.0175, medium: 0.042, long: 0.105 }, "off");
    }

    // With the color white, some stars are a little blue and some a little yellow.
    fly: "
            void fly(highp float light) {
                highp float way;                                    // 0: far away, 1: here
                highp float flight = begin(light, 64.0, way) + 1.0;
                highp float near = 1.0 / (1.0 - 0.94 * way);
                highp vec2 from = vec2(random(light, flight), random(light + 0.37, flight)) - 0.5;
                place = area * (0.5 + 0.55 * from * near);
                radius = min(2.6 + 0.9 * near, 11.0);
                along = normalize(from * area + 0.001);
                highp float before = 1.0 / (1.0 - 0.94 * max(0.0, way - extra));
                tail = clamp(length(0.55 * from * area) * (near - before) / radius, 1.0, 24.0);
                glow = smoothstep(0.0, 0.15, way) * (0.5 + 0.5 * way);
                hue = mix(vec3(0.75, 0.85, 1.0), vec3(1.0, 0.93, 0.8), random(light, 0.8));
            }"
}
