// A gradient that slowly sways around its own direction while its colors slide back and forth.
// It starts as the still gradient. One drawing command; the processor only sets one line (place) for each picture.
// The clock and weather keep one ink all the time: the sway is made smaller until that ink is readable
// on every color that can come under them.
import QtQuick 2.15

Item {
    id: drift
    property bool running: true
    property var colors: ["#0b1d3a", "#1f5f8b", "#6a3d7c"]
    property real angle: 180            // degrees, as in CSS: 180 = top to bottom
    property int rate: 2                // pictures a second; 0: as many as the screen shows. At 2 no place on
                                        // the screen changes by more than about 1 of 255 from one to the next.
    property real speed: 1              // 1: a sway there and back in 4 minutes, a slide in 6.5
    property real swing: 40             // degrees to each side
    property real slide: 0.18           // of the gradient's length, to each side
    property string way: "shader"       // or "turn": Qt's own gradient, turned (for comparison)
    property real levels: 255           // steps of each color that the noise hides; 0: no noise
    property real readable: 4.5         // least contrast of the texts
    property var texts: [[0.03, 0.82, 0.5, 0.98], [0.5, 0.82, 0.97, 0.98]]     // left, top, right, bottom
    property real t: 0                  // seconds of the way, 0 to 3120, then again from 0 without a jump
    property double last: 0

    // How much of swing and slide is used, 0 to 1.
    readonly property real amount: width > 0 && height > 0 && colors.length > 1 ? most() : 0
    readonly property real turned: angle + amount * swing * Math.sin(2 * Math.PI * t / 240)
    readonly property real slid: amount * slide * Math.sin(2 * Math.PI * t / 390)

    function step() {
        var now = Date.now();
        t = (t + Math.min(2000, Math.max(0, now - last)) / 1000 * speed) % 3120;
        last = now;
    }
    onRunningChanged: last = Date.now()
    Component.onCompleted: last = Date.now()
    Timer { interval: 1000 / Math.max(1, drift.rate); repeat: true
            running: drift.running && drift.rate > 0 && drift.amount > 0; onTriggered: drift.step() }
    NumberAnimation on t { running: drift.running && drift.rate === 0 && drift.amount > 0; loops: Animation.Infinite
                           from: 0; to: 3120; duration: 3120000 / drift.speed }

    // The gradient's way at a place (0 to 1, from the top left) is x * line.x + y * line.y + line.z.
    function line(degrees, slid) {
        var a = degrees * Math.PI / 180, sin = Math.sin(a), cos = Math.cos(a);
        var across = Math.abs(width * sin) + Math.abs(height * cos), x = width * sin / across, y = -height * cos / across;
        return Qt.vector3d(x, y, 0.5 - (x + y) / 2 + slid);
    }
    function luminance(way) {
        var at = Math.max(0, Math.min(1, way)) * (colors.length - 1), i = Math.min(Math.floor(at), colors.length - 2), light = 0;
        [0.2126, 0.7152, 0.0722].forEach(function (share, k) {
            var one = parseInt(colors[i].substr(1 + 2 * k, 2), 16), two = parseInt(colors[i + 1].substr(1 + 2 * k, 2), 16);
            var c = (one + (two - one) * (at - i)) / 255;
            light += share * (c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
        });
        return light;
    }
    // The least contrast of white and of black on all that comes under a text with this much of the movement.
    function contrasts(text, amount) {
        var from = 2, to = -1;
        for (var k = -8; k <= 8; k++) {
            var l = line(angle + amount * swing * k / 8, 0);
            for (var c = 0; c < 4; c++) {
                var way = text[c & 1 ? 2 : 0] * l.x + text[c & 2 ? 3 : 1] * l.y + l.z;
                from = Math.min(from, way); to = Math.max(to, way);
            }
        }
        from -= amount * slide; to += amount * slide;
        var ways = [from, to];          // between two stops the brightness only rises or only falls
        for (var s = 0; s < colors.length; s++) if (s / (colors.length - 1) > from && s / (colors.length - 1) < to) ways.push(s / (colors.length - 1));
        var lights = ways.map(luminance);
        return { white: 1.05 / (Math.max.apply(null, lights) + 0.05), black: (Math.min.apply(null, lights) + 0.05) / 0.05 };
    }
    function most() {
        var least = 1;
        texts.forEach(function (text) {
            // A gradient that is hard to write on when it stands still may lose a tenth of its contrast.
            function best(amount) { var c = contrasts(text, amount); return Math.max(c.white, c.black); }
            var enough = Math.min(readable, 0.9 * best(0)), low = 0, high = 1;
            if (best(1) >= enough) return;
            for (var i = 0; i < 7; i++) { var mid = (low + high) / 2; if (best(mid) >= enough) low = mid; else high = mid; }
            least = Math.min(least, low);
        });
        return least;
    }
    // The ink of the text at this place in the list, the same for the whole movement.
    function ink(text) {
        if (colors.length < 2) return "#ffffff";
        var c = contrasts(texts[text], amount);
        return c.white >= c.black ? "#ffffff" : "#000000";
    }
    function color(stop) { return colors.length ? colors[Math.min(stop, colors.length - 1)] : "black"; }

    Loader { anchors.fill: parent; sourceComponent: drift.way === "turn" ? turn : shader }

    Component {
        id: shader
        ShaderEffect {
            blending: false
            property vector3d place: drift.line(drift.turned, drift.slid)
            property real stretches: Math.max(1, drift.colors.length - 1)
            property real levels: drift.levels
            property color color0: drift.color(0)
            property color color1: drift.color(1)
            property color color2: drift.color(2)
            property color color3: drift.color(3)
            vertexShader: "
                uniform highp mat4 qt_Matrix;
                attribute highp vec4 qt_Vertex;
                attribute highp vec2 qt_MultiTexCoord0;
                uniform highp vec3 place;
                uniform highp float stretches;
                varying highp float way;
                void main() {
                    way = (dot(place.xy, qt_MultiTexCoord0) + place.z) * stretches;
                    gl_Position = qt_Matrix * qt_Vertex;
                }"
            // The noise belongs to the screen, not to the gradient: it stands still while the colors move through it.
            fragmentShader: "
                varying highp float way;
                uniform highp float levels;
                uniform lowp vec4 color0;
                uniform lowp vec4 color1;
                uniform lowp vec4 color2;
                uniform lowp vec4 color3;
                void main() {
                    highp vec3 c = mix(color0.rgb, color1.rgb, clamp(way, 0.0, 1.0));
                    c = mix(c, color2.rgb, clamp(way - 1.0, 0.0, 1.0));
                    c = mix(c, color3.rgb, clamp(way - 2.0, 0.0, 1.0));
                    if (levels > 0.0) {
                        highp float n = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
                        c = floor(c * levels + fract(vec3(n, n + 0.33, n + 0.67))) / levels;
                    }
                    gl_FragColor = vec4(c, 1.0);
                }"
        }
    }
    // Three times as long as the gradient, with its last colors on both ends. Only turned, stretched, and moved, so that
    // Qt does not make its corners again.
    Component {
        id: turn
        Item {
            Rectangle {
                id: bar
                readonly property real across: Math.abs(drift.width * Math.sin(drift.turned * Math.PI / 180))
                                               + Math.abs(drift.height * Math.cos(drift.turned * Math.PI / 180))
                function stop(i) { return (1 + Math.min(1, i / Math.max(1, drift.colors.length - 1))) / 3; }
                anchors.centerIn: parent
                width: 2 * Math.max(drift.width, drift.height); height: 3 * drift.height
                transform: [
                    Scale { origin.x: bar.width / 2; origin.y: bar.height / 2; yScale: bar.across / Math.max(1, drift.height) },
                    Translate { y: -drift.slid * bar.across },
                    Rotation { origin.x: bar.width / 2; origin.y: bar.height / 2; angle: drift.turned - 180 }
                ]
                gradient: Gradient {
                    GradientStop { position: bar.stop(0); color: drift.color(0) }
                    GradientStop { position: bar.stop(1); color: drift.color(1) }
                    GradientStop { position: bar.stop(2); color: drift.color(2) }
                    GradientStop { position: bar.stop(3); color: drift.color(3) }
                }
            }
        }
    }
}
