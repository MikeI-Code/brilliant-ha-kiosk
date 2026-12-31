// A gradient that is never still: its colors turn into each other while they move. A draft with three looks:
//   "bands"  straight bands that turn, and grow wide and narrow
//   "waves"  the same bands, bent like cloth in the wind
//   "areas"  five large, soft areas that wander and blend into each other
// One drawing command. The colors are worked out at the corners of a grid, not for each pixel, so a pixel costs
// no more than its noise. Every color on the screen is a mix of the ones that were chosen.
import QtQuick 2.15

Item {
    id: drift
    property bool running: true
    property var colors: ["#0b1d3a", "#1f5f8b", "#6a3d7c"]
    property real angle: 180            // degrees, as in CSS: 180 = top to bottom ("bands" and "waves")
    property string look: "areas"
    property int rate: 15               // pictures a second; 0: as many as the screen shows. 5 is too slow to the eye.
    property real speed: 1
    property real levels: 255           // steps of each color that the noise hides; 0: no noise
    property real readable: 4.5         // least contrast of the texts
    property real textTop: 0.8          // the texts are below this, 0 to 1 from the top
    property real t: 0                  // seconds of the way, 0 to 3120, then again from 0 without a jump
    property double last: 0

    function step() {
        var now = Date.now();
        t = (t + Math.min(2000, Math.max(0, now - last)) / 1000 * speed) % 3120;
        last = now;
    }
    onRunningChanged: last = Date.now()
    Component.onCompleted: last = Date.now()
    Timer { interval: 1000 / Math.max(1, drift.rate); repeat: true
            running: drift.running && drift.rate > 0 && drift.colors.length > 1; onTriggered: drift.step() }
    NumberAnimation on t { running: drift.running && drift.rate === 0 && drift.colors.length > 1; loops: Animation.Infinite
                           from: 0; to: 3120; duration: 3120000 / drift.speed }

    // A whole number of rounds in the 3120 seconds, so that the end meets the start. 78 rounds: 40 s each.
    function round(rounds) { return 2 * Math.PI * ((rounds * t / 3120) % 1); }

    // The chosen colors in a ring: 0 is the first, 1 the second, and after the last comes the first again.
    function channels(i) { return [1, 3, 5].map(function (k) { return parseInt(colors[i % colors.length].substr(k, 2), 16) / 255; }); }
    function ring(at) {
        if (!colors.length) return Qt.rgba(0, 0, 0, 1);
        at = ((at % colors.length) + colors.length) % colors.length;
        var one = channels(Math.floor(at)), two = channels(Math.floor(at) + 1), f = at % 1;
        f = f * f * (3 - 2 * f);
        return Qt.rgba(one[0] + (two[0] - one[0]) * f, one[1] + (two[1] - one[1]) * f, one[2] + (two[2] - one[2]) * f, 1);
    }

    // Any mix of the colors can come under a text at some time. So the texts keep one ink, and where they stand
    // all colors are made darker (white ink) or lighter (black ink), only as much as that ink needs.
    readonly property var writing: write()
    function ink(text) { return writing.ink; }
    function luminance(c) {
        function linear(v) { return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
        return 0.2126 * linear(c[0]) + 0.7152 * linear(c[1]) + 0.0722 * linear(c[2]);
    }
    function mixes() {
        var parts = 6, all = [], given = colors.map(function (c, i) { return channels(i); });
        (function share(i, left, sum) {
            var last = i === given.length - 1;
            for (var n = last ? left : 0; n <= left; n++) {
                var next = sum.map(function (v, k) { return v + given[i][k] * n / parts; });
                if (last) all.push(next); else share(i + 1, left - n, next);
            }
        })(0, parts, [0, 0, 0]);
        return all;
    }
    function contrast(all, to, shade) {
        return Math.min.apply(null, all.map(function (c) {
            var light = luminance(c.map(function (v) { return v + (to - v) * shade; }));
            return to ? (light + 0.05) / 0.05 : 1.05 / (light + 0.05);
        }));
    }
    function write() {
        if (colors.length < 2) return { ink: "#ffffff", to: 0, shade: 0 };
        var all = mixes();
        function need(to) {
            for (var s = 0; s < 1; s += 0.02) if (contrast(all, to, s) >= readable) return s;
            return 1;
        }
        var dark = need(0), light = need(1);
        var white = dark < light || (dark === light && contrast(all, 0, 0) >= contrast(all, 1, 0));
        return white ? { ink: "#ffffff", to: 0, shade: dark } : { ink: "#000000", to: 1, shade: light };
    }

    ShaderEffect {
        id: effect
        anchors.fill: parent
        blending: false
        mesh: GridMesh { resolution: Qt.size(24, 40) }
        readonly property bool areas: drift.look === "areas"
        property real levels: drift.levels
        property vector3d shade: Qt.vector3d(drift.writing.to, drift.writing.shade, drift.textTop)
        property real tall: width > 0 ? height / width : 1

        // "bands" and "waves": where in the ring of colors a place is.
        property real count: Math.max(2, drift.colors.length)
        property real bend: drift.look === "waves" ? 1 : 0
        property vector3d place: {
            var a = drift.angle * Math.PI / 180 + 0.7 * Math.sin(drift.round(47));
            var x = Math.sin(a), y = -Math.cos(a) * tall, across = Math.abs(x) + Math.abs(y);
            var wide = (count - 1) * (0.8 + 0.3 * Math.sin(drift.round(61))) / across;
            return Qt.vector3d(x * wide, y * wide, (count * drift.t * 40 / 3120 - (x + y) * wide / 2) % count);
        }
        property vector4d phase: Qt.vector4d(drift.round(83), drift.round(59), drift.round(97), drift.round(71))

        // "areas": where the middle of each is, and its color. In "bands" and "waves" the first four are the ring itself.
        function middle(x, y, a, b) { return Qt.vector2d(x + 0.35 * Math.sin(drift.round(a) + 9 * x), y + 0.28 * Math.cos(drift.round(b) + 9 * y)); }
        property vector2d at0: middle(0.15, 0.1, 83, 61)
        property vector2d at1: middle(0.9, 0.3, -67, 89)
        property vector2d at2: middle(0.45, 0.5, 91, -73)
        property vector2d at3: middle(0.1, 0.8, -71, -83)
        property vector2d at4: middle(0.85, 0.95, 97, 67)
        function hue(i) { return drift.ring(areas ? i + drift.colors.length * drift.t * 40 / 3120 : i); }
        property color color0: hue(0)
        property color color1: hue(1)
        property color color2: hue(2)
        property color color3: hue(3)
        property color color4: hue(4)

        readonly property string start: "
            uniform highp mat4 qt_Matrix;
            attribute highp vec4 qt_Vertex;
            attribute highp vec2 qt_MultiTexCoord0;
            uniform highp vec3 shade;
            uniform highp float tall;
            uniform lowp vec4 color0;
            uniform lowp vec4 color1;
            uniform lowp vec4 color2;
            uniform lowp vec4 color3;
            varying highp vec3 color;
            void finish(highp vec3 c) {
                color = mix(c, vec3(shade.x), shade.y * smoothstep(shade.z - 0.3, shade.z, qt_MultiTexCoord0.y));
                gl_Position = qt_Matrix * qt_Vertex;
            }"
        readonly property string bands: "
            uniform highp vec3 place;
            uniform highp vec4 phase;
            uniform highp float count;
            uniform highp float bend;
            highp float share(highp float way, highp float i) {
                highp float d = abs(mod(way - i + count * 0.5, count) - count * 0.5);
                return 1.0 - smoothstep(0.0, 1.0, d);
            }
            void main() {
                highp vec2 p = qt_MultiTexCoord0;
                p += bend * 0.16 * sin(vec2(5.0, 4.0) * p.yx + phase.xy);
                p += bend * 0.10 * sin(vec2(8.0, 7.0) * p.yx + phase.zw);
                highp float way = dot(place.xy, p) + place.z;
                highp vec3 c = color0.rgb * share(way, 0.0) + color1.rgb * share(way, 1.0);
                if (count > 2.5) c += color2.rgb * share(way, 2.0);
                if (count > 3.5) c += color3.rgb * share(way, 3.0);
                finish(c);
            }"
        readonly property string spots: "
            uniform lowp vec4 color4;
            uniform highp vec2 at0;
            uniform highp vec2 at1;
            uniform highp vec2 at2;
            uniform highp vec2 at3;
            uniform highp vec2 at4;
            highp vec4 area(highp vec2 at, lowp vec4 c) {
                highp vec2 d = (qt_MultiTexCoord0 - at) * vec2(1.0, tall);
                return vec4(c.rgb, 1.0) * exp(-6.0 * dot(d, d));
            }
            void main() {
                highp vec4 sum = area(at0, color0) + area(at1, color1) + area(at2, color2) + area(at3, color3) + area(at4, color4);
                finish(sum.rgb / sum.a);
            }"
        vertexShader: start + (areas ? spots : bands)
        // The noise belongs to the screen: it stands still while the colors move through it.
        fragmentShader: "
            varying highp vec3 color;
            uniform highp float levels;
            void main() {
                highp vec3 c = color;
                if (levels > 0.0) {
                    highp float n = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
                    c = floor(c * levels + fract(vec3(n, n + 0.33, n + 0.67))) / levels;
                }
                gl_FragColor = vec4(c, 1.0);
            }"
    }
}
