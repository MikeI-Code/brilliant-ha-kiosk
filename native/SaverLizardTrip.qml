// Screensaver background: the lizard on a trip, seen from the side. It walks through a land that goes by, rides, and stops to do
// things (LizardTrip.js). The land, what it does, and what it rides go with the weather (LizardScenes.js).
// What a background is: see Screensaver.qml.
// Nothing is painted while the land moves: each strip and each thing is a picture that was painted once. The lizard is one drawing
// command, as in SaverLizard.qml: a GridMesh of one row, which the vertex shader folds into 12 ribbons.
import QtQuick 2.15
import "."
import "LizardTrip.js" as Trip
import "LizardScenes.js" as Scenes
import "LizardWalk.js" as Walk

Item {
    id: trip
    readonly property bool moving: true
    function read(settings) { }
    property string weatherEntity: ""       // set by Screensaver.qml
    property var weather: Ha.get(weatherEntity)
    property var sun: Ha.get("sun.sun")
    Connections {
        target: Ha
        function onEntityUpdated(id) { if (id === trip.weatherEntity || id === "sun.sun") trip.look(); }
        function onStatesLoaded() { trip.look(); }
    }
    onWeatherEntityChanged: look()
    function look() { weather = Ha.get(weatherEntity); sun = Ha.get("sun.sun"); }
    readonly property string mood: Scenes.scene(weather ? weather.state : "", sun ? sun.state : "")
    property int rate: Ha.usualRate
    property var world: null
    property double last: Date.now()

    readonly property real u: width / 360
    readonly property real down: height - 640 * u        // the ground stands at the lower edge
    property string place: mood                         // from the first step on, only the curtain changes it
    readonly property var scene: Scenes.SCENES[place]
    readonly property var set: Scenes.SETS[place]
    readonly property var skin: Walk.MOODS[place]

    function step() {
        var now = Date.now(), dt = Math.min(0.25, Math.max(0, (now - last) / 1000));
        last = now;
        go(dt);
    }
    function go(dt) {
        var passed = dt;
        if (!world) { if (width < 1) return; place = mood; world = Trip.start(place); }
        while (dt > 0) { Trip.step(world, Math.min(dt, 1 / 30)); dt -= 1 / 30; }
        var all = Trip.look(world), f = all.figure, cam = Math.round(world.cam * u) / u, i, at, item;
        for (i = 0; i < land.count; i++) land.itemAt(i).cam = cam;
        for (i = 0; i < stand.count; i++) stand.itemAt(i).cam = cam;
        for (i = 0; i < things.count; i++) {
            item = things.itemAt(i); at = all.things[item.what] || Trip.resting(world, item.what);
            item.visible = at !== null && at.s > 0.02 && at.x - cam > -140 && at.x - cam < 500;
            if (item.visible) { item.x = (at.x - cam - item.look[2]) * u; item.y = down + (at.y - item.look[3]) * u; item.angle = at.r; item.size = at.s; }
        }
        var k = Trip.K * u;
        figure.trunk = Qt.vector4d(f.hip[0], f.hip[1], f.chest[0], f.chest[1]);
        figure.face = Qt.vector4d(f.head[0], f.head[1], f.look, f.blink);
        figure.tail = Qt.vector4d(f.tail[0], f.tail[1], f.tail[2], f.tail[3]);
        figure.hands = Qt.vector4d(f.hands[0], f.hands[1], f.hands[2], f.hands[3]);
        figure.feet = Qt.vector4d(f.feet[0], f.feet[1], f.feet[2], f.feet[3]);
        figure.at = Qt.vector4d((f.x - cam) * u, down + f.y * u, Math.cos(f.turn), Math.sin(f.turn));
        figure.k = Qt.vector2d(k * f.face, k);
        clouds.far = (clouds.far + passed) % 1e6;
        field.step();
    }
    Timer { interval: 1000 / trip.rate; repeat: true; running: true; onTriggered: trip.step() }

    // Another weather: it gets dark, the new place is painted, and a new trip begins.
    onMoodChanged: if (world) dark.restart()
    SequentialAnimation {
        id: dark
        NumberAnimation { target: curtain; property: "opacity"; to: 1; duration: 500 }
        ScriptAction { script: { trip.place = trip.mood; trip.world = Trip.start(trip.place); } }
        PauseAnimation { duration: 400 }
        NumberAnimation { target: curtain; property: "opacity"; to: 0; duration: 900 }
    }

    Canvas { id: sky; anchors.fill: parent; property string place: trip.place; onPlaceChanged: requestPaint()
             onPaint: { var c = getContext("2d"); c.clearRect(0, 0, width, height); Scenes.sky(c, place, width, height); } }
    Canvas { visible: trip.scene.sun === true; width: 150 * trip.u; height: width; x: (262 - 75) * trip.u; y: trip.down + (165 - 75) * trip.u
             onPaint: { var c = getContext("2d"); c.clearRect(0, 0, width, height); Scenes.sun(c, width); } }
    Item {
        id: clouds
        property real far: 0
        Repeater {
            model: [{ size: 105, pace: 0.5, from: 330 }, { size: 150, pace: 1, from: 150 }]
            Canvas {
                readonly property string color: trip.scene.cloud
                onColorChanged: requestPaint()
                width: modelData.size * trip.u; height: width * 0.44
                x: ((modelData.from + clouds.far * trip.scene.clouds * modelData.pace) % (360 + 2 * modelData.size) - modelData.size) * trip.u
                y: trip.down + trip.scene.cloudy[1 - index] * trip.u
                onPaint: { var c = getContext("2d"); c.clearRect(0, 0, width, height); Scenes.cloud(c, width, color); }
            }
        }
    }
    // The land: two halves of each strip, which take turns.
    Repeater {
        id: land
        model: [{ strip: "far", part: 0, pace: 0.18 }, { strip: "far", part: 1, pace: 0.18 }, { strip: "mid", part: 0, pace: 0.45 }, { strip: "mid", part: 1, pace: 0.45 },
                { strip: "near", part: 0, pace: 1 }, { strip: "near", part: 1, pace: 1 }]
        Canvas {
            property real cam: 0
            readonly property var box: Scenes.STRIPS[modelData.strip]
            readonly property string place: trip.place
            onPlaceChanged: requestPaint()
            readonly property real gone: ((360 * modelData.part - cam * modelData.pace) % 720 + 720) % 720      // 0 to 720
            width: Math.ceil(360 * trip.u); height: Math.ceil((box[1] - box[0]) * trip.u)
            x: Math.round((gone > 360 ? gone - 720 : gone) * trip.u); y: trip.down + box[0] * trip.u
            visible: x < trip.width
            onPaint: { var c = getContext("2d"), hill = Trip.PLANS[place].hill; c.clearRect(0, 0, width, height);
                       Scenes.strip(c, place, modelData.strip, modelData.part, 360 * trip.u, function (x) { return Trip.ground(hill, x); }); }
        }
    }
    component Thing: Canvas {
        id: one
        property string picture
        property real angle: 0
        property real size: 1
        readonly property var look: Scenes.THINGS[picture] || [1, 1, 0, 0, false, null]
        onPictureChanged: requestPaint()
        width: look[0] * trip.u; height: look[1] * trip.u
        transform: [Scale { origin.x: one.look[2] * trip.u; origin.y: one.look[3] * trip.u; xScale: one.size; yScale: one.size },
                    Rotation { origin.x: one.look[2] * trip.u; origin.y: one.look[3] * trip.u; angle: one.angle }]
        onPaint: { var c = getContext("2d"); c.clearRect(0, 0, width, height); Scenes.thing(c, picture, width); }
    }
    // What stands at the two stops.
    Repeater {
        id: stand
        model: trip.set.stand.map(function (one, i) { return { picture: one[0], off: one[1] || 0, up: 0, stop: i }; })
                   .concat((trip.set.lie || []).map(function (one) { return { picture: one[0], off: one[1], up: one[2], stop: 0 }; }))
        Thing {
            property real cam: 0
            picture: modelData.picture
            z: look[4] ? 3 : 0
            readonly property real at: (trip.world, cam, trip.world ? Trip.stands(trip.world)[modelData.stop] : 0) + modelData.off - cam
            x: Math.round((at - look[2]) * trip.u); y: trip.down + (Trip.LINE + modelData.up - look[3]) * trip.u
            visible: at > -260 && at < 620
        }
    }
    // What moves: what it rides, its shadow, and the things of the stops.
    Repeater {
        id: things
        model: [{ what: "shade", picture: "shade" }, { what: "car", picture: trip.set.ride }]
                   .concat(Object.keys(trip.set.move).map(function (id) { return { what: id, picture: trip.set.move[id] }; }))
        Thing { readonly property string what: modelData.what; picture: modelData.picture; z: look[4] ? 3 : 1; visible: false }
    }
    LizardField { id: field; z: 4; anchors.fill: parent; kind: trip.scene.field || "" }
    Rectangle { id: curtain; z: 5; anchors.fill: parent; color: "black"; opacity: 0; visible: opacity > 0 }

    ShaderEffect {
        id: figure
        z: 2
        anchors.fill: parent
        property real columns: 179
        property vector4d trunk             // hip, chest
        property vector4d face              // head, where it looks to, eyes open
        property vector4d tail              // its middle, its tip
        property vector4d hands             // near, far
        property vector4d feet
        property vector4d at                // where 0, 0 is, and how it is turned
        property vector2d k                 // pixels for one unit: across (below 0: it looks to the left), and down
        property color skin: trip.skin.skin
        property color band: trip.skin.band
        mesh: GridMesh { resolution: Qt.size(figure.columns, 1) }
        vertexShader: "
            uniform highp mat4 qt_Matrix;
            attribute highp vec4 qt_Vertex;
            attribute highp vec2 qt_MultiTexCoord0;
            uniform highp float columns;
            uniform highp vec4 trunk;
            uniform highp vec4 face;
            uniform highp vec4 tail;
            uniform highp vec4 hands;
            uniform highp vec4 feet;
            uniform highp vec4 at;
            uniform highp vec2 k;
            uniform lowp vec4 skin;
            uniform lowp vec4 band;
            varying highp vec2 edge;        // pixels from the middle of the ribbon, and its half width there
            varying highp vec2 mark;        // along the back, and how much of its pattern is seen
            varying lowp vec3 tint;
            highp vec2 left(highp vec2 v) { return vec2(-v.y, v.x); }
            highp vec2 spine(highp float s) {       // 0: tip of the tail, 2: hip, 3: chest, 4: neck
                highp vec4 a = s - vec4(0.0, 1.0, 2.0, 3.0);
                highp float b = s - 4.0;
                a = max(vec4(0.0), 1.0 - a * a * 0.36); a *= a * a;
                b = max(0.0, 1.0 - b * b * 0.36); b *= b * b;
                return (a.x * tail.zw + a.y * tail.xy + a.z * trunk.xy + a.w * trunk.zw + b * (face.xy + vec2(-4.0, 5.0))) / (dot(a, vec4(1.0)) + b);
            }
            highp vec2 joint(highp vec2 a, highp vec2 b, highp float bone, highp float way) {     // the knee, or the elbow
                highp vec2 d = b - a;
                highp float far = max(length(d), 0.01);
                return (a + b) * 0.5 + left(d / far) * way * sqrt(max(0.0, bone * bone - far * far * 0.25)) * 1.25;
            }
            void main() {
                highp float column = floor(qt_MultiTexCoord0.x * columns + 0.5);
                highp float side = qt_Vertex.y > 0.0 ? 1.0 : -1.0;
                highp float part = column < 35.5 ? floor(column / 12.0 + 0.01) : column < 83.5 ? 3.0 : 4.0 + floor((column - 84.0) / 12.0 + 0.01);
                highp float from = part < 3.5 ? part * 12.0 : 84.0 + (part - 4.0) * 12.0;
                highp float way = (column - from) / (part > 2.5 && part < 3.5 ? 47.0 : 11.0);       // 0 to 1 along the ribbon
                highp float halfway = sqrt(max(0.0, 1.0 - (2.0 * way - 1.0) * (2.0 * way - 1.0)));
                highp vec2 ahead = vec2(cos(face.z), sin(face.z));
                highp vec2 below = left(ahead);
                highp vec2 p; highp vec2 along; highp float wide;
                mark = vec2(0.0);
                tint = skin.rgb;
                if (part < 1.5 || (part > 5.5 && part < 6.5) || (part > 7.5 && part < 8.5)) {       // arms and legs
                    highp float arm = part < 0.5 || part > 7.0 ? 1.0 : 0.0;
                    highp float near = part > 5.0 ? 1.0 : 0.0;
                    highp vec2 a = arm > 0.5 ? trunk.zw + vec2(2.0, 2.0) : trunk.xy + vec2(1.0, 2.0);
                    highp vec2 b = arm > 0.5 ? (near > 0.5 ? hands.xy : hands.zw) : (near > 0.5 ? feet.xy : feet.zw) + vec2(-1.0, -3.0);
                    highp vec2 m = joint(a, b, mix(13.5, 12.5, arm), mix(-1.0, 1.0, arm));
                    p = mix(mix(a, m, way), mix(m, b, way), way);
                    along = normalize(mix(m - a, b - m, way) + vec2(0.0001, 0.0));
                    wide = mix(mix(6.6, 3.3, way), mix(4.0, 3.1, way), arm) * min(1.0, 3.0 * halfway);
                    tint *= mix(0.70, 0.90, near);
                } else if (part < 2.5 || (part > 6.5 && part < 7.5)) {                              // feet
                    highp float near = part > 5.0 ? 1.0 : 0.0;
                    along = vec2(1.0, 0.0);
                    p = (near > 0.5 ? feet.xy : feet.zw) + vec2(way * 14.0 - 5.0, -2.6);
                    wide = 2.9 * halfway;
                    tint *= mix(0.70, 0.90, near);
                } else if (part < 3.5) {                                                            // tail and body
                    highp float s = -0.2 + 4.3 * way;
                    along = normalize(spine(s + 0.15) - spine(s - 0.15));
                    p = spine(s);
                    wide = (1.4 + 9.6 * smoothstep(0.1, 2.3, s) - 4.2 * smoothstep(2.9, 4.0, s)) * min(1.0, 7.0 * way);
                    mark = vec2(s, 1.0 - smoothstep(1.7, 2.3, s));
                } else if (part < 4.5) {                                                            // belly
                    highp float s = 1.9 + 1.75 * way;
                    along = normalize(spine(s + 0.15) - spine(s - 0.15));
                    p = spine(s) + left(along) * 4.6;
                    wide = 5.0 * halfway;
                    tint = mix(skin.rgb, vec3(1.0, 0.93, 0.78), 0.62);
                } else if (part < 5.5) {                                                            // head
                    along = ahead;
                    p = face.xy + ahead * (way * 34.0 - 13.0) + below * 2.0 * way;
                    highp float back = (way - 0.38) / 0.38;
                    wide = way < 0.38 ? 11.0 * sqrt(max(0.0, 1.0 - back * back)) : mix(11.0, 6.6, smoothstep(0.38, 0.85, way)) * sqrt(clamp((1.0 - way) * 5.0, 0.0, 1.0));
                } else if (part < 10.5) {                                                           // eye, and what is dark in it
                    highp float pupil = part > 9.5 ? 1.0 : 0.0;
                    highp float r = mix(5.2, 2.9, pupil);
                    along = ahead;
                    p = face.xy + ahead * (3.0 + 1.3 * pupil + (2.0 * way - 1.0) * r) - below * 4.6;
                    wide = halfway * r * face.w;
                    tint = mix(vec3(1.0, 0.97, 0.88), vec3(0.08, 0.07, 0.10), max(pupil, step(face.w, 0.3)));
                } else {                                                                            // smile
                    highp vec2 a = face.xy + ahead * 19.0 + below * 4.2;
                    highp vec2 b = face.xy + ahead * 4.5 + below * 4.0;
                    highp vec2 m = face.xy + ahead * 10.0 + below * 8.6;
                    p = mix(mix(a, m, way), mix(m, b, way), way);
                    along = normalize(mix(m - a, b - m, way));
                    wide = 0.85 * min(1.0, 3.0 * halfway);
                    tint = band.rgb;
                }
                // One pixel more on each side for a smooth edge, but not at the ends of a ribbon.
                highp float ends = way < 0.001 || way > 0.999 ? 0.0 : 1.0;
                highp float half_ = wide * k.y * ends;
                edge = vec2(side * (half_ + ends), half_);
                p = (p + left(along) * edge.x / k.y) * k;
                gl_Position = qt_Matrix * vec4(at.xy + vec2(p.x * at.z - p.y * at.w, p.x * at.w + p.y * at.z), 0.0, 1.0);
            }"
        fragmentShader: "
            varying highp vec2 edge;
            varying highp vec2 mark;
            varying lowp vec3 tint;
            uniform lowp vec4 band;
            uniform lowp float qt_Opacity;
            void main() {
                highp float in_ = abs(edge.x) / max(edge.y, 1.0);
                highp float ring = abs(fract(mark.x * 3.2) - 0.5) * 2.0;
                lowp vec3 c = mix(tint, band.rgb, clamp(6.0 * (ring - 0.55), 0.0, 1.0) * mark.y);
                c *= 1.06 - 0.16 * min(in_ * in_, 1.0);
                lowp float a = clamp(edge.y + 0.5 - abs(edge.x), 0.0, 1.0) * qt_Opacity;
                gl_FragColor = vec4(c * a, a);
            }"
    }
}
