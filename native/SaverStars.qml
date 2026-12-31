// Background of the screensaver: stars that fly toward the viewer from the middle of a black screen.
// What a background is: see Screensaver.qml.
// All stars are one drawing command: a GridMesh of one row with three columns for each star, which the
// vertex shader folds into small diamonds (inner corner, both sides, outer corner). With a trail, the inner
// corner stays back where the star was a moment ago. The strip between two stars has no area, so nothing is
// drawn there. The processor only sets the time (t) for each picture.
import QtQuick 2.15

Item {
    id: stars
    readonly property bool moving: true
    property bool running: true
    property int count: 120
    property int rate: 15               // pictures a second: what this costs the processor grows with it
    property real speed: 0.07           // how much of its way a star flies in a second
    property real trail: 0              // how long the trail is, in seconds of flight at speed 0.07; 0: none
    property color color: "white"       // white: some stars a little blue, some a little yellow
    property real t: 0                  // 0 to 64, then again from 0 without a jump
    property double last: 0
    property var refused: null          // the setting that was last reported as no color

    // What is none of the choices is the default, as the panel's settings in Home Assistant show it.
    function read(settings) {
        function pick(name, from, unset) {
            var one = settings.get("SCREENSAVER_STARS_" + name);
            return from[from.hasOwnProperty(one) ? one : unset];
        }
        trail = pick("TRAILS", { off: 0, short: 0.25, medium: 0.6, long: 1.5 }, "off");
        rate = pick("RATE", { "10": 10, "15": 15, "20": 20, "30": 30 }, "15");
        speed = pick("SPEED", { slow: 0.035, normal: 0.07, fast: 0.14 }, "normal");
        count = pick("COUNT", { few: 60, normal: 120, many: 300 }, "normal");
        var text = settings.get("SCREENSAVER_STARS_COLOR");
        if (text === null) text = "#ffffff";
        if (!/^#[0-9a-f]{6}$/i.test(text)) {
            if (text !== refused) console.log("screensaver: SCREENSAVER_STARS_COLOR is not a color, showing white: " + text.slice(0, 40));
            refused = text; text = "#ffffff";
        } else refused = null;
        color = text;
    }
    function ink(x, y) { return "#ffffff"; }

    function step() {
        var now = Date.now();
        t = (t + Math.min(250, Math.max(0, now - last)) / 1000 * speed) % 64;
        last = now;
    }
    onRunningChanged: last = Date.now()
    Component.onCompleted: { last = Date.now(); t = Math.random() * 64; }
    Timer { interval: 1000 / stars.rate; repeat: true; running: stars.running; onTriggered: stars.step() }

    Rectangle { anchors.fill: parent; color: "black" }
    ShaderEffect {
        anchors.fill: parent
        property real t: stars.t
        property real columns: 3 * stars.count - 1
        property size area: Qt.size(width, height)
        property real trail: stars.trail * 0.07
        property color color: stars.color
        mesh: GridMesh { resolution: Qt.size(3 * stars.count - 1, 1) }
        vertexShader: "
            uniform highp mat4 qt_Matrix;
            attribute highp vec4 qt_Vertex;
            attribute highp vec2 qt_MultiTexCoord0;
            uniform highp float t;
            uniform highp float columns;
            uniform highp vec2 area;
            uniform highp float trail;
            uniform lowp vec4 color;
            varying highp vec3 at;      // from the star's middle, in radiuses: outward, sideways; the inner corner's distance
            varying lowp vec4 tint;
            highp float random(highp float a, highp float b) {
                return fract(sin(a * 12.9898 + b * 78.233) * 4375.8545);
            }
            void main() {
                highp float column = floor(qt_MultiTexCoord0.x * columns + 0.5);
                highp float star = floor((column + 0.5) / 3.0);
                highp float corner = column - 3.0 * star;
                highp float way = t + random(star, 0.5);
                highp float flight = mod(floor(way), 64.0) + 1.0;   // a new place for each flight
                way = fract(way);                                   // 0: far away, 1: here
                highp float near = 1.0 / (1.0 - 0.94 * way);
                highp vec2 from = vec2(random(star, flight), random(star + 0.37, flight)) - 0.5;
                highp vec2 place = area * (0.5 + 0.55 * from * near);
                highp float radius = min(2.6 + 0.9 * near, 11.0);
                highp vec2 outward = normalize(from * area + 0.001);
                highp float before = 1.0 / (1.0 - 0.94 * max(0.0, way - trail));
                at.z = clamp(length(0.55 * from * area) * (near - before) / radius, 1.0, 24.0);
                at.xy = corner < 0.5 ? vec2(-at.z, 0.0) : corner > 1.5 ? vec2(1.0, 0.0)
                                                        : vec2(0.0, qt_Vertex.y > 0.0 ? 1.0 : -1.0);
                place += (outward * at.x + vec2(-outward.y, outward.x) * at.y) * radius;
                gl_Position = qt_Matrix * vec4(place, 0.0, 1.0);
                highp float light = smoothstep(0.0, 0.15, way) * (0.5 + 0.5 * way);
                highp float warm = random(star, 0.8);
                tint = vec4(mix(vec3(0.75, 0.85, 1.0), vec3(1.0, 0.93, 0.8), warm) * color.rgb, 1.0) * light;
            }"
        fragmentShader: "
            varying highp vec3 at;
            varying lowp vec4 tint;
            uniform lowp float qt_Opacity;
            void main() {
                highp float star = clamp(2.0 - 4.0 * dot(at.xy, at.xy), 0.0, 1.0);
                highp float left = at.x < 0.0 && at.z > 1.0 ? 1.0 + at.x / at.z : 0.0;      // of the trail: 1 at the star
                gl_FragColor = tint * (max(star, 0.7 * left * clamp(2.0 * (left - abs(at.y)), 0.0, 1.0)) * qt_Opacity);
            }"
    }
}
