// What falls, flies, or shines in the lizard's places: rain, snow, leaves, or stars (SaverLizard.qml, SaverLizardTrip.qml).
// It is moved by step(), so that all that moves is drawn together.
import QtQuick 2.15
import "."

Loader {
    id: field
    property string kind: ""                // none of them: nothing
    function step() { if (item) item.step(); }
    sourceComponent: ({ rain: rain, snow: snow, stars: stars, leaves: leaves })[kind] || null

    Component { id: rain; SaverRain { bare: true; driven: true; wind: -0.12 } }
    Component { id: snow; SaverSnow { bare: true; driven: true; wind: 0.1 } }
    // Stars that stand still and twinkle, in the upper part of the sky.
    Component { id: stars; SaverField { bare: true; driven: true; prefix: "SCREENSAVER_STARS_"; pace: 1; count: 90
        fly: "
        void fly(highp float light) {
            highp float near = random(light, 0.9);
            place = vec2(random(light, 0.1), 0.46 * random(light, 0.2)) * area;
            along = vec2(0.0, 1.0);
            radius = 2.2 + 3.0 * near * near;
            glow = 0.25 + 0.7 * abs(sin(6.2832 * (random(light, 0.4) + t * floor(4.0 + 9.0 * near) / 64.0)));
            if (distance(place, vec2(92.0, 150.0) * area.x / 360.0 + vec2(0.0, area.y - area.x * 1.77778)) < area.x * 0.1) glow = 0.0;   // not on the moon
        }" } }
    Component { id: leaves; SaverField { bare: true; driven: true; prefix: "SCREENSAVER_STARS_"; pace: 1; count: 16
        fly: "
        void fly(highp float light) {
            highp float near = random(light, 0.9);
            highp float way;
            highp float trip = begin(light, 9.0 + floor(8.0 * near), way);
            highp float turn = 6.2832 * (2.0 * way + random(light, 0.3));
            place.x = (1.2 * way - 0.1) * area.x;
            place.y = (0.25 + 0.65 * random(light, trip) + 0.05 * sin(turn)) * area.y;
            along = vec2(cos(turn * 1.5), sin(turn * 1.5));
            radius = 9.0 + 9.0 * near;
            wide = 0.45;
            glow = 1.0;
            hue = mix(vec3(0.80, 0.36, 0.16), vec3(0.93, 0.74, 0.25), random(light, 0.7));
        }" } }
}
