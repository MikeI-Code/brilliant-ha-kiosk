// Screensaver background: a lizard that runs over the whole screen, seen from above, as if it held on to the glass.
// Behind it is a place for each kind of weather (LizardScenes.js), and the lizard's color and temper go with it
// (LizardWalk.js). What a background is: see Screensaver.qml.
// All of the lizard is one drawing command: a GridMesh of one row, which the vertex shader folds into 25 ribbons
// (tongue, 4 legs, 16 toes, body, 2 eyes, 2 pupils). Each ribbon starts and ends in a single point, so nothing is seen between them.
// A strip is drawn in its order, so the body lies over the legs, and the eyes over the body. No picture is loaded.
import QtQuick 2.15
import "."
import "LizardWalk.js" as Walk
import "LizardScenes.js" as Scenes

Item {
    id: lizard
    readonly property bool moving: true
    function read(settings) { }
    property bool bare: false               // no place behind it: something else is there (SaverPhotosLizard.qml)
    property string weatherEntity: ""       // set by Screensaver.qml
    property var weather: Ha.get(weatherEntity)
    property var sun: Ha.get("sun.sun")
    Connections {
        target: Ha
        function onEntityUpdated(id) { if (id === lizard.weatherEntity || id === "sun.sun") lizard.look(); }
        function onStatesLoaded() { lizard.look(); }
    }
    onWeatherEntityChanged: look()
    function look() { weather = Ha.get(weatherEntity); sun = Ha.get("sun.sun"); }
    readonly property string mood: Scenes.scene(weather ? weather.state : "", sun ? sun.state : "")
    property int rate: 30
    property int half: 15                   // while it rests and something else moves
    property int still: 5                   // while it rests and only the clouds and the sun do
    readonly property var now: Walk.MOODS[mood]
    property var walk: null
    property bool going: false
    property real last: Date.now()

    function step() {
        var time = Date.now(), dt = Math.min(0.25, Math.max(0, (time - last) / 1000));
        last = time;
        if (!walk) { if (width < 1) return; walk = Walk.start(width, height); scene.name = mood; }
        Walk.step(walk, now, dt, Math.random);
        var at = Walk.points(walk);
        effect.xa = Qt.vector4d(at[0][0], at[0][1], at[0][2], at[0][3]); effect.xb = Qt.vector4d(at[1][0], at[1][1], at[1][2], at[1][3]);
        effect.ya = Qt.vector4d(at[2][0], at[2][1], at[2][2], at[2][3]); effect.yb = Qt.vector4d(at[3][0], at[3][1], at[3][2], at[3][3]);
        effect.pose = Qt.vector4d(walk.gone, walk.lift, walk.blink, walk.tongue);
        going = walk.moving || walk.lift > 0;
        if (!bare) scene.step(dt);
    }
    Timer { interval: 1000 / (lizard.going ? lizard.rate : scene.busy ? lizard.half : lizard.still); repeat: true; running: true; onTriggered: lizard.step() }

    // What is behind it. The place is painted once into a picture; only the small parts on it move.
    Item {
        id: scene
        anchors.fill: parent
        visible: !lizard.bare
        clip: true
        readonly property real u: width / 360
        readonly property real down: height - 640 * u        // the ground stands at the lower edge
        property string name: lizard.mood                   // from the first step on, only the curtain changes it
        readonly property var now: Scenes.SCENES[name]
        readonly property bool busy: visible && (now.field !== undefined || now.mills === true)
        property real far: 40                                // how far the clouds have gone, in units
        property real wind: 0                                // how far the large windmill has turned, in degrees

        function step(dt) {
            far = (far + dt * now.clouds) % 752400;             // whole rounds of both clouds: 570 and 660 units
            if (rays.visible) rays.rotation = (rays.rotation + dt * 4) % 360;
            if (now.mills) wind = (wind + dt * 95) % 1440;
            if (field.item) field.item.step();
        }
        // Another weather: it gets dark, the new place is painted, and it gets light again. The lizard stays.
        Connections { target: lizard; function onMoodChanged() { if (lizard.walk && !lizard.bare) dark.restart(); } }
        SequentialAnimation {
            id: dark
            NumberAnimation { target: curtain; property: "opacity"; to: 1; duration: 500 }
            ScriptAction { script: scene.name = lizard.mood }
            PauseAnimation { duration: 400 }
            NumberAnimation { target: curtain; property: "opacity"; to: 0; duration: 900 }
        }
        onNameChanged: place.requestPaint()

        Canvas { id: place; anchors.fill: parent; onPaint: { var c = getContext("2d"); c.clearRect(0, 0, width, height); Scenes.paint(c, scene.name, width, height); } }
        Canvas { id: rays; visible: scene.now.sun === true; width: 150 * scene.u; height: width; x: (262 - 75) * scene.u; y: scene.down + (165 - 75) * scene.u
                 onPaint: { var c = getContext("2d"); c.clearRect(0, 0, width, height); Scenes.sun(c, width); } }
        Repeater {
            model: [{ size: 105, pace: 0.5, from: 330 }, { size: 150, pace: 1, from: 150 }]
            Canvas {
                readonly property string color: scene.now.cloud
                onColorChanged: requestPaint()
                width: modelData.size * scene.u; height: width * 0.44
                x: ((modelData.from + scene.far * modelData.pace) % (360 + 2 * modelData.size) - modelData.size) * scene.u
                y: scene.down + scene.now.cloudy[1 - index] * scene.u
                onPaint: { var c = getContext("2d"); c.clearRect(0, 0, width, height); Scenes.cloud(c, width, color); }
            }
        }
        Repeater {
            model: Scenes.MILLS
            Canvas {
                visible: scene.now.mills === true
                width: 2 * modelData[2] * scene.u; height: width
                x: (modelData[0] - modelData[2]) * scene.u; y: scene.down + (modelData[1] - modelData[2]) * scene.u
                rotation: scene.wind * (1 + 0.25 * index)
                onPaint: { var c = getContext("2d"); c.clearRect(0, 0, width, height); Scenes.wings(c, width); }
            }
        }
        Loader {
            id: field
            anchors.fill: parent
            active: !lizard.bare
            sourceComponent: ({ rain: rain, snow: snow, stars: stars, leaves: leaves })[scene.now.field] || null
        }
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
        Rectangle { id: curtain; anchors.fill: parent; color: "black"; opacity: 0; visible: opacity > 0 }
    }
    ShaderEffect {
        id: effect
        anchors.fill: parent
        property real columns: 239
        property real u: width / 360
        property vector4d xa
        property vector4d xb
        property vector4d ya
        property vector4d yb
        property vector4d pose              // the legs' round (0 to 1), push-up, eyes open, tongue out
        property color skin: lizard.now.skin
        property color band: lizard.now.band
        Behavior on skin { ColorAnimation { duration: 900 } }
        Behavior on band { ColorAnimation { duration: 900 } }
        mesh: GridMesh { resolution: Qt.size(effect.columns, 1) }
        vertexShader: "
            uniform highp mat4 qt_Matrix;
            attribute highp vec4 qt_Vertex;
            attribute highp vec2 qt_MultiTexCoord0;
            uniform highp float columns;
            uniform highp float u;
            uniform highp vec4 xa;
            uniform highp vec4 xb;
            uniform highp vec4 ya;
            uniform highp vec4 yb;
            uniform highp vec4 pose;
            uniform lowp vec4 skin;
            uniform lowp vec4 band;
            varying highp vec2 edge;        // pixels from the middle of the ribbon, and its half width there
            varying highp vec2 mark;        // along the back, and how much of its pattern is seen
            varying lowp vec3 tint;
            highp vec2 spine(highp float s) {       // 0: nose, 7: end of the tail
                highp vec4 a = s - vec4(0.0, 1.0, 2.0, 3.0);
                highp vec4 b = s - vec4(4.0, 5.0, 6.0, 7.0);
                a = max(vec4(0.0), 1.0 - a * a * 0.33); a *= a * a;
                b = max(vec4(0.0), 1.0 - b * b * 0.33); b *= b * b;
                return vec2(dot(a, xa) + dot(b, xb), dot(a, ya) + dot(b, yb)) / (dot(a, vec4(1.0)) + dot(b, vec4(1.0)));
            }
            highp vec2 ahead(highp float s) { return normalize(spine(s - 0.3) - spine(s + 0.3)); }
            highp vec2 left(highp vec2 v) { return vec2(-v.y, v.x); }
            highp float bump(highp float s, highp float at, highp float wide) { highp float d = (s - at) / wide; return exp(-d * d); }
            void main() {
                highp float column = floor(qt_MultiTexCoord0.x * columns + 0.5);
                highp float side = qt_Vertex.y > 0.0 ? 1.0 : -1.0;
                highp float part = column < 168.0 ? floor(column / 8.0) : column < 208.0 ? 21.0 : floor((column - 208.0) / 8.0) + 22.0;
                highp float from = part < 21.5 ? part * 8.0 : 208.0 + (part - 22.0) * 8.0;
                highp float last = part > 20.5 && part < 21.5 ? 39.0 : 7.0;
                highp float way = (column - from) / last;           // 0 to 1 along the ribbon
                highp float big = u * (1.0 + 0.07 * pose.y);        // a push-up, seen from above
                highp float halfway = sin(3.14159 * way);
                highp vec2 at; highp vec2 along; highp float wide;
                mark = vec2(0.0);
                tint = skin.rgb;
                if (part < 0.5) {                                   // tongue
                    along = ahead(0.3);
                    at = spine(0.0) + along * way * 16.0 * u * pose.w;
                    wide = 1.3 * u * pose.w;
                    tint = vec3(0.90, 0.42, 0.50);
                } else if (part < 20.5) {                           // legs, and the toes at the end of each
                    highp float leg = part < 4.5 ? part - 1.0 : floor((part - 5.0) / 4.0);
                    highp float hind = leg < 1.5 ? 0.0 : 1.0;
                    highp float hand = leg - 2.0 * hind < 0.5 ? 1.0 : -1.0;
                    highp float s = mix(1.55, 3.55, hind);
                    highp vec2 front = ahead(s);
                    highp vec2 out_ = left(front) * hand;
                    // A foot stands still on the glass for half of a round while the body goes on, and then it swings ahead.
                    highp float round = fract(pose.x + (hind * hand > 0.0 || (hind < 0.5 && hand < 0.0) ? 0.5 : 0.0));
                    highp float reach = round < 0.5 ? 1.0 - 4.0 * round : -1.0 + 4.0 * (round - 0.5);
                    highp vec2 hip = spine(s) + out_ * 5.0 * big;
                    highp vec2 foot = spine(s) + out_ * 27.0 * big + front * (mix(8.0, -6.0, hind) + 16.0 * reach) * u;
                    highp vec2 knee = (hip + foot) * 0.5 + front * mix(-9.0, 9.0, hind) * u + out_ * 5.0 * u;
                    if (part < 4.5) {
                        at = mix(mix(hip, knee, way), mix(knee, foot, way), way);
                        along = normalize(mix(knee - hip, foot - knee, way));
                        wide = mix(6.0, 3.6, way) * min(1.0, 2.5 * halfway) * big;
                    } else {
                        highp float turn = (part - 5.0 - 4.0 * leg - 1.5) * 0.62;
                        highp vec2 point = normalize(out_ + front * 0.7);
                        along = point * cos(turn) + left(point) * sin(turn);
                        at = foot + along * (way * 10.5 - 1.5) * u;
                        wide = (1.3 + 1.0 * way) * min(1.0, 2.5 * halfway) * u;
                    }
                    tint *= 0.84;
                } else if (part < 21.5) {                           // body
                    highp float s = -0.25 + 7.25 * way * (0.3 + 0.7 * way);   // more of them at the head
                    along = ahead(s);
                    at = spine(s);
                    wide = 9.0 * bump(s, 0.55, 0.62) + 12.5 * bump(s, 2.5, 1.15) + 6.5 * max(0.0, 1.0 - s / 7.0);
                    wide *= sqrt(clamp((s + 0.25) * 2.4, 0.0, 1.0)) * min(1.0, 8.0 * (1.0 - way)) * big;
                    mark = vec2(s, smoothstep(0.9, 1.5, s));
                } else {                                            // eyes, and what is dark in them
                    highp float pupil = part > 23.5 ? 1.0 : 0.0;
                    highp float hand = part - 22.0 - 2.0 * pupil < 0.5 ? 1.0 : -1.0;
                    highp float r = mix(4.6, 2.5, pupil) * big;
                    along = ahead(0.5);
                    at = spine(0.5) + left(along) * hand * 9.5 * big + along * (-cos(3.14159 * way) * r + pupil * u);
                    wide = halfway * r * pose.z;
                    tint = mix(vec3(0.96, 0.87, 0.55), vec3(0.08, 0.07, 0.10), pupil);
                }
                // One pixel more on each side for a smooth edge, but not at the ends of a ribbon.
                highp float ends = way < 0.001 || way > 0.999 ? 0.0 : 1.0;
                highp float half_ = wide * ends;
                edge = vec2(side * (half_ + ends), half_);
                gl_Position = qt_Matrix * vec4(at + left(along) * edge.x, 0.0, 1.0);
            }"
        fragmentShader: "
            varying highp vec2 edge;
            varying highp vec2 mark;
            varying lowp vec3 tint;
            uniform lowp vec4 band;
            uniform lowp float qt_Opacity;
            void main() {
                highp float in_ = abs(edge.x) / max(edge.y, 1.0);
                highp float ring = abs(fract(mark.x * 1.7 + 0.25 * in_) - 0.5) * 2.0;
                lowp vec3 c = mix(tint, band.rgb, clamp(6.0 * (ring - 0.62), 0.0, 1.0) * mark.y);
                c *= 1.08 - 0.28 * in_ * in_;
                lowp float a = clamp(edge.y + 0.5 - abs(edge.x), 0.0, 1.0) * qt_Opacity;
                gl_FragColor = vec4(c * a, a);
            }"
    }
}
