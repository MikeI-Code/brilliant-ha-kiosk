// What the starfield, the rain, and the snow have in common: many small lights that fly over a black screen.
// Each of them is a SaverField with a name for its settings, a pace, and fly(), which places one light.
// What a background is: see Screensaver.qml.
// All lights are one drawing command: a GridMesh of one row with three columns for each light, which the
// vertex shader folds into small diamonds (inner corner, both sides, outer corner). With a tail, the inner
// corner stays back. The strip between two lights has no area, so nothing is drawn there. The processor only
// sets the time (t) for each picture.
import QtQuick 2.15
import "."

Item {
    id: field
    property string prefix              // of its settings, such as SCREENSAVER_STARS_
    property real pace                  // the normal speed: how much of its way a light flies in a second
    property string plain: "#ffffff"    // its color where none is set
    property real extra: 0              // for fly(), such as the wind
    // The part of the vertex shader that places a light. It is given `light`, a number for each, and t (0 to 64), and sets
    //   place    its middle in pixels           along    where it flies to, of length 1
    //   radius   in pixels                      wide     how wide it is, as a part of its length
    //   tail     in radiuses, 1 for none; -1 draws a ring
    //   glow     0 (not seen) to 1              hue      is multiplied with the color
    property string fly

    readonly property bool moving: true
    property bool bare: false           // nothing behind the lights: something else is there (SaverLizard.qml)
    property bool driven: false         // step() is called from outside, so that all that moves is drawn together
    property int count: 120
    property int rate: Ha.usualRate     // pictures a second: what this costs the processor grows with it
    property real speed: pace
    property color color: plain
    property real t: Math.random() * 64 // 0 to 64, then again from 0. fly() must have no jump there
    property double last: Date.now()
    property var refused: null          // the setting that was last reported as no color

    // What is none of the choices is the default, as the panel's settings in Home Assistant show it.
    function pick(settings, name, from, unset) {
        var one = settings.get(prefix + name);
        return from[from.hasOwnProperty(one) ? one : unset];
    }
    function read(settings) {
        rate = pick(settings, "RATE", { "10": 10, "15": 15, "20": 20, "30": 30 }, Ha.usualRate);
        speed = pace * pick(settings, "SPEED", { slow: 0.5, normal: 1, fast: 2 }, "normal");
        count = pick(settings, "COUNT", { few: 60, normal: 120, many: 300 }, "normal");
        var text = settings.get(prefix + "COLOR");
        if (text === null) text = plain;
        if (!/^#[0-9a-f]{6}$/i.test(text)) {
            if (text !== refused) console.log("screensaver: " + prefix + "COLOR is not a color, showing " + plain + ": " + text.slice(0, 40));
            refused = text; text = plain;
        } else refused = null;
        color = text;
        readOwn(settings);
    }
    function readOwn(settings) { }      // for the settings that only one of them has

    function step() {
        var now = Date.now();
        t = (t + Math.min(250, Math.max(0, now - last)) / 1000 * speed) % 64;
        last = now;
    }
    Timer { interval: 1000 / field.rate; repeat: true; running: !field.driven; onTriggered: field.step() }

    Rectangle { anchors.fill: parent; color: "black"; visible: !field.bare }
    ShaderEffect {
        id: effect
        anchors.fill: parent
        z: 1
        property real t: field.t
        property real columns: 3 * field.count - 1
        property size area: Qt.size(width, height)
        property real extra: field.extra
        property color color: field.color
        mesh: GridMesh { resolution: Qt.size(effect.columns, 1) }
        vertexShader: "
            uniform highp mat4 qt_Matrix;
            attribute highp vec4 qt_Vertex;
            attribute highp vec2 qt_MultiTexCoord0;
            uniform highp float t;
            uniform highp float columns;
            uniform highp vec2 area;
            uniform highp float extra;
            uniform lowp vec4 color;
            varying highp vec3 at;      // from the light's middle, in radiuses: along, sideways; and the tail
            varying lowp vec4 tint;
            highp vec2 place;
            highp vec2 along;
            highp float radius;
            highp float wide;
            highp float tail;
            highp float glow;
            highp vec3 hue;
            highp float random(highp float a, highp float b) {
                return fract(sin(a * 12.9898 + b * 78.233) * 4375.8545);
            }
            // Leaves how far a light is on its way (0 to 1), and gives the number of this way, for a new place each
            // time. `ways` is how many there are while t goes from 0 to 64: a whole number, or the end of t is a jump.
            // Without mod(), which gives n for mod(n, n) where the graphics chip rounds down.
            highp float begin(highp float light, highp float ways, out highp float way) {
                way = t * ways / 64.0 + random(light, 0.5);
                highp float number = floor(way);
                way = fract(way);
                return number < ways - 0.5 ? number : number - ways;
            }
            " + field.fly + "
            void main() {
                highp float column = floor(qt_MultiTexCoord0.x * columns + 0.5);
                highp float light = floor((column + 0.5) / 3.0);
                highp float corner = column - 3.0 * light;
                wide = 1.0; tail = 1.0; hue = vec3(1.0);
                fly(light);
                at.z = tail;
                at.xy = corner < 0.5 ? vec2(-abs(tail), 0.0) : corner > 1.5 ? vec2(1.0, 0.0)
                                                             : vec2(0.0, qt_Vertex.y > 0.0 ? 1.0 : -1.0);
                place += (along * at.x + vec2(-along.y, along.x) * at.y * wide) * radius;
                gl_Position = qt_Matrix * vec4(place, 0.0, 1.0);
                tint = vec4(hue * color.rgb, 1.0) * glow;
            }"
        fragmentShader: "
            varying highp vec3 at;
            varying lowp vec4 tint;
            uniform lowp float qt_Opacity;
            void main() {
                highp float far = dot(at.xy, at.xy);
                highp float dot_ = clamp(2.0 - 4.0 * far, 0.0, 1.0);
                highp float left = at.x < 0.0 && at.z > 1.0 ? 1.0 + at.x / at.z : 0.0;      // of the tail: 1 at the light
                if (at.z < 0.0) dot_ *= clamp(6.0 * far - 0.8, 0.0, 1.0);
                gl_FragColor = tint * (max(dot_, 0.7 * left * clamp(2.0 * (left - abs(at.y)), 0.0, 1.0)) * qt_Opacity);
            }"
    }
}
