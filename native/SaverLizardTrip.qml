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
    readonly property var light: Scenes.LIGHT[place]
    readonly property string pictures: Scenes.PICTURES[place] ? "lizard/" + place + "/" : ""     // "": painted here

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
        at = all.things.glow || Trip.resting(world, "glow");       // the campfire shines on it, and flickers
        figure.fire = at ? Qt.vector4d((at.x - cam) * u, down + (at.y + 6) * u, 135 * u, at.s * at.s) : Qt.vector4d(0, 0, 1, 0);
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

    Image { visible: trip.pictures !== ""; anchors.bottom: parent.bottom; width: parent.width; height: Math.max(parent.height, 640 * trip.u)
            source: visible ? trip.pictures + "sky.jpg" : "" }
    Canvas { id: sky; visible: trip.pictures === ""; anchors.fill: parent; property string place: trip.place; onPlaceChanged: requestPaint()
             onPaint: { var c = getContext("2d"); c.clearRect(0, 0, width, height); Scenes.sky(c, place, width, height); } }
    Canvas { visible: trip.scene.sun === true && trip.pictures === ""; width: 150 * trip.u; height: width; x: (262 - 75) * trip.u; y: trip.down + (165 - 75) * trip.u
             onPaint: { var c = getContext("2d"); c.clearRect(0, 0, width, height); Scenes.sun(c, width); } }
    Item {
        id: clouds
        property real far: 0
        Repeater {
            model: [{ size: 105, pace: 0.5, from: 330 }, { size: 150, pace: 1, from: 150 }]
            Item {
                width: modelData.size * trip.u; height: width * 0.44
                x: ((modelData.from + clouds.far * trip.scene.clouds * modelData.pace) % (360 + 2 * modelData.size) - modelData.size) * trip.u
                y: trip.down + trip.scene.cloudy[1 - index] * trip.u
                Image { anchors.fill: parent; visible: trip.pictures !== ""; source: visible ? trip.pictures + "cloud.png" : ""; smooth: true }
                Canvas {
                    anchors.fill: parent
                    visible: trip.pictures === ""
                    readonly property string color: trip.scene.cloud
                    onColorChanged: requestPaint()
                    onPaint: { var c = getContext("2d"); c.clearRect(0, 0, width, height); Scenes.cloud(c, width, color); }
                }
            }
        }
    }
    // The land: two halves of each strip, which take turns.
    Repeater {
        id: land
        model: [{ strip: "far", part: 0, pace: 0.18 }, { strip: "far", part: 1, pace: 0.18 }, { strip: "mid", part: 0, pace: 0.45 }, { strip: "mid", part: 1, pace: 0.45 },
                { strip: "near", part: 0, pace: 1 }, { strip: "near", part: 1, pace: 1 }]
        Item {
            property real cam: 0
            readonly property var box: Scenes.STRIPS[modelData.strip]
            readonly property real gone: ((360 * modelData.part - cam * modelData.pace) % 720 + 720) % 720      // 0 to 720
            width: Math.ceil(360 * trip.u); height: Math.ceil((box[1] - box[0]) * trip.u)
            x: Math.round((gone > 360 ? gone - 720 : gone) * trip.u); y: trip.down + box[0] * trip.u
            visible: x < trip.width
            Image { anchors.fill: parent; source: trip.pictures ? trip.pictures + modelData.strip + "-" + modelData.part + ".png" : "" }
            Canvas {
                anchors.fill: parent
                visible: trip.pictures === ""
                readonly property string place: trip.place
                onPlaceChanged: requestPaint()
                onPaint: { var c = getContext("2d"), hill = Trip.PLANS[place].hill; c.clearRect(0, 0, width, height);
                           if (!trip.pictures) Scenes.strip(c, place, modelData.strip, modelData.part, 360 * trip.u, function (x) { return Trip.ground(hill, x); }); }
            }
        }
    }
    component Thing: Item {
        id: one
        property string picture
        property real angle: 0
        property real size: 1
        readonly property var look: Scenes.THINGS[picture] || [1, 1, 0, 0, false, null]
        width: look[0] * trip.u; height: look[1] * trip.u
        transform: [Scale { origin.x: one.look[2] * trip.u; origin.y: one.look[3] * trip.u; xScale: one.size; yScale: one.size },
                    Rotation { origin.x: one.look[2] * trip.u; origin.y: one.look[3] * trip.u; angle: one.angle }]
        Image { anchors.fill: parent; source: trip.pictures && one.picture ? trip.pictures + one.picture + ".png" : ""; smooth: true }
        Canvas {
            anchors.fill: parent
            visible: trip.pictures === ""
            readonly property string what: trip.pictures ? "" : one.picture
            onWhatChanged: requestPaint()
            onPaint: { var c = getContext("2d"); c.clearRect(0, 0, width, height); Scenes.thing(c, what, width); }
        }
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
        property vector3d from: Qt.vector3d(trip.light[0][0], trip.light[0][1], trip.light[0][2])
        property vector3d key: Qt.vector3d(trip.light[1][0], trip.light[1][1], trip.light[1][2])
        property vector3d shade: Qt.vector3d(trip.light[2][0], trip.light[2][1], trip.light[2][2])
        property vector4d fire              // where it is, how far it shines, how strong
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
            varying highp vec4 edge;        // pixels from the middle of the ribbon, its half width in pixels and in units, and units along it
            varying highp vec4 part_;       // what it is: 0 a limb, 1 body, 2 head, 3 jaw, 4 eye, 5 dark; way along it; how much shade it is in; tail to neck
            varying highp vec4 side_;       // the direction across the ribbon on the screen, and where it is there
            highp vec2 left(highp vec2 v) { return vec2(-v.y, v.x); }
            highp vec2 spine(highp float s) {       // 0: tip of the tail, 2: hip, 3: chest, 4: neck
                highp vec4 a = s - vec4(0.0, 1.0, 2.0, 3.0);
                highp float b = s - 4.0;
                a = max(vec4(0.0), 1.0 - a * a * 0.36); a *= a * a;
                b = max(0.0, 1.0 - b * b * 0.36); b *= b * b;
                highp vec2 tip = tail.zw + (tail.zw - tail.xy) * 0.35;
                return (a.x * tip + a.y * tail.xy + a.z * trunk.xy + a.w * trunk.zw + b * (face.xy + vec2(-3.5, 2.5))) / (dot(a, vec4(1.0)) + b);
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
                highp float from_ = part < 3.5 ? part * 12.0 : 84.0 + (part - 4.0) * 12.0;
                highp float way = (column - from_) / (part > 2.5 && part < 3.5 ? 47.0 : 11.0);      // 0 to 1 along the ribbon
                highp float halfway = sqrt(max(0.0, 1.0 - (2.0 * way - 1.0) * (2.0 * way - 1.0)));
                highp vec2 ahead = vec2(cos(face.z), sin(face.z));
                highp vec2 below = left(ahead);
                highp vec2 p; highp vec2 along; highp float wide; highp float units = way * 28.0;
                part_ = vec4(0.0, way, 1.0, 0.0);
                if (part < 1.5 || (part > 5.5 && part < 6.5) || (part > 7.5 && part < 8.5)) {       // arms and legs
                    highp float arm = part < 0.5 || part > 7.0 ? 1.0 : 0.0;
                    highp float near = part > 5.0 ? 1.0 : 0.0;
                    highp vec2 a = arm > 0.5 ? trunk.zw + vec2(1.5, 3.0) : trunk.xy + vec2(0.0, 1.0);
                    highp vec2 b = arm > 0.5 ? (near > 0.5 ? hands.xy : hands.zw) : (near > 0.5 ? feet.xy : feet.zw) + vec2(-2.0, -2.6);
                    highp vec2 m = joint(a, b, mix(14.0, 13.0, arm), mix(-1.0, 1.0, arm));
                    p = mix(mix(a, m, way), mix(m, b, way), way);
                    along = normalize(mix(m - a, b - m, way) + vec2(0.0001, 0.0));
                    highp float thigh = mix(7.4, 2.2, smoothstep(0.05, 0.75, way));
                    highp float upper = mix(4.0, 2.0, smoothstep(0.1, 0.7, way)) + 1.5 * smoothstep(0.80, 0.93, way);
                    wide = mix(thigh, upper, arm) * min(1.0, 2.6 * halfway + 0.25 * step(0.5, way) * arm);
                    part_ = vec4(arm * 0.1, way, mix(0.55, 1.0, near), 0.0);
                } else if (part < 2.5 || (part > 6.5 && part < 7.5)) {                              // feet
                    highp float near = part > 5.0 ? 1.0 : 0.0;
                    along = normalize(vec2(1.0, 0.06));
                    p = (near > 0.5 ? feet.xy : feet.zw) + vec2(way * 17.0 - 6.0, -2.2);
                    wide = mix(2.5, 1.9, way) * min(1.0, 2.4 * halfway + 0.3 * step(0.5, way));
                    units = way * 17.0;
                    part_ = vec4(0.2, way, mix(0.55, 1.0, near), 0.0);
                } else if (part < 3.5) {                                                            // tail and body
                    highp float s = -0.2 + 4.3 * way;
                    along = normalize(spine(s + 0.15) - spine(s - 0.15));
                    p = spine(s);
                    wide = (0.5 + 9.3 * smoothstep(-0.1, 2.25, s) * smoothstep(-0.9, 1.6, s) + 1.0 * smoothstep(1.9, 2.5, s) - 3.3 * smoothstep(2.7, 3.8, s)) * min(1.0, 9.0 * way);
                    units = s * 21.0;
                    part_ = vec4(1.0, way, 1.0, s);
                } else if (part < 4.5) {                                                            // the lower jaw and the throat
                    along = normalize(ahead - below * 0.10);
                    p = face.xy + along * (way * 33.0 - 11.0) + below * 5.4;
                    wide = 4.6 * halfway;
                    units = way * 33.0;
                    part_ = vec4(3.0, way, 0.86, 0.0);
                } else if (part < 5.5) {                                                            // head
                    along = ahead;
                    p = face.xy + ahead * (way * 38.0 - 14.0) + below * (2.6 * way - 1.2 * smoothstep(0.25, 0.5, way) * (1.0 - smoothstep(0.5, 0.75, way)));
                    highp float back = min(0.0, (way - 0.36) / 0.36);
                    wide = (way < 0.36 ? 9.4 * sqrt(max(0.0, 1.0 + back * back * back)) : mix(9.4, 4.7, smoothstep(0.36, 0.84, way))) * sqrt(clamp((1.0 - way) * 7.0, 0.0, 1.0));
                    units = way * 38.0;
                    part_ = vec4(2.0, way, 1.0, 0.0);
                } else if (part < 9.5) {                                                            // eye
                    along = ahead;
                    p = face.xy + ahead * (4.0 + (2.0 * way - 1.0) * 5.0) - below * 3.9;
                    wide = halfway * 5.0;
                    part_ = vec4(4.0, way, 1.0, 0.0);
                } else if (part < 10.5) {                                                           // nostril
                    along = normalize(ahead + below * 0.5);
                    p = face.xy + ahead * (20.2 + way * 1.9) - below * 0.6;
                    wide = 0.62 * halfway;
                    part_ = vec4(5.0, way, 1.0, 0.0);
                } else {                                                                            // mouth
                    highp vec2 a = face.xy + ahead * 23.0 + below * 4.3;
                    highp vec2 b = face.xy + ahead * 1.5 + below * 3.4;
                    highp vec2 m = face.xy + ahead * 11.0 + below * 7.4;
                    p = mix(mix(a, m, way), mix(m, b, way), way);
                    along = normalize(mix(m - a, b - m, way));
                    wide = 0.55 * min(1.0, 3.0 * halfway);
                    part_ = vec4(5.0, way, 1.0, 0.0);
                }
                // One pixel more on each side for a smooth edge, but not at the ends of a ribbon.
                highp float ends = way < 0.001 || way > 0.999 ? 0.0 : 1.0;
                highp vec2 across = left(along);
                highp float off = side * (wide * k.y * ends + ends);
                edge = vec4(off, wide * k.y * ends, wide, units);
                p = (p + across * off / k.y) * k;
                across.x *= sign(k.x);
                p = at.xy + vec2(p.x * at.z - p.y * at.w, p.x * at.w + p.y * at.z);
                side_ = vec4(across.x * at.z - across.y * at.w, across.x * at.w + across.y * at.z, p);
                gl_Position = qt_Matrix * vec4(p, 0.0, 1.0);
            }"
        fragmentShader: "
            varying highp vec4 edge;
            varying highp vec4 part_;
            varying highp vec4 side_;
            uniform highp vec4 face;
            uniform highp vec4 fire;
            uniform highp vec3 from;
            uniform highp vec3 key;
            uniform highp vec3 shade;
            uniform lowp vec4 skin;
            uniform lowp vec4 band;
            uniform lowp float qt_Opacity;
            void main() {
                highp float v = clamp(edge.x / max(edge.y, 1.0), -1.0, 1.0);       // -1 at the back, 1 at the belly
                highp float a = clamp(edge.y + 0.5 - abs(edge.x), 0.0, 1.0);
                highp float kind = part_.x;
                highp float way = part_.y;
                highp vec2 across = side_.xy;
                highp vec2 ahead = vec2(across.y, -across.x);
                highp vec3 n = vec3(across * v, sqrt(1.02 - v * v));
                highp vec3 c;
                highp float gloss = 0.16;
                highp vec3 pale = mix(skin.rgb, vec3(1.0, 0.93, 0.80), 0.66);
                highp vec3 dark = mix(skin.rgb * 0.50, band.rgb, 0.45);
                if (kind < 3.5) {
                    // scales: rows that are shifted against each other, each a little round
                    highp vec2 q = vec2(edge.w, asin(v * 0.98) * edge.z) / (kind > 1.5 ? 1.7 : kind > 0.5 ? 2.1 : 1.6);
                    q.x += 0.5 * mod(floor(q.y), 2.0);
                    highp vec2 cell = floor(q);
                    q = fract(q) - 0.5;
                    highp float chance = fract(sin(dot(cell, vec2(12.99, 78.23))) * 437.6);
                    c = mix(skin.rgb * 0.72, skin.rgb, smoothstep(-1.0, -0.2, v));
                    if (kind > 0.5 && kind < 1.5) {
                        highp float s = part_.w;
                        c = mix(c, pale, smoothstep(0.25, 0.80, v) * smoothstep(0.2, 1.8, s));
                        // bands that get broken toward the neck
                        highp float wave = sin(s * 9.6 + 0.9 * sin(v * 3.0 + s * 4.0)) + 0.35 * sin(s * 23.0 + v * 5.0);
                        highp float bands = smoothstep(0.15, 0.65, wave) * (1.0 - smoothstep(0.0, 0.55 + 0.4 * (1.0 - smoothstep(1.0, 2.0, s)), v));
                        c = mix(c, dark, bands * (0.90 - 0.35 * smoothstep(1.5, 3.2, s)));
                    } else if (kind > 2.5) {
                        c = pale * 0.95;
                    } else if (kind > 1.5) {
                        c = mix(c, pale, smoothstep(0.30, 0.85, v));
                        highp float stripe = smoothstep(0.22, 0.05, abs(v + 0.05 - 0.35 * (0.45 - way))) * (1.0 - smoothstep(0.34, 0.42, way));     // from the eye to the neck
                        c = mix(c, dark, 0.75 * stripe);
                        c = mix(c, dark, 0.35 * step(0.72, chance) * (1.0 - smoothstep(-0.1, 0.3, v)));
                    } else {
                        c = mix(c, dark, 0.45 * step(0.78, chance) * (1.0 - smoothstep(0.55, 0.8, way)));
                        // toes and fingers
                        highp float toes = kind > 0.15 ? smoothstep(0.66, 0.72, way) : kind > 0.05 ? smoothstep(0.90, 0.94, way) : 0.0;
                        highp float gap = abs(fract(v * 1.5) - 0.5) * 2.0;
                        a *= 1.0 - toes * smoothstep(0.62, 0.95, gap) * (kind > 0.15 ? 0.0 : 1.0);
                        c *= 1.0 - 0.30 * toes * smoothstep(0.65, 0.95, gap);
                    }
                    highp float bump = dot(q, q);
                    c *= (1.07 - 0.42 * bump) * (0.95 + 0.10 * chance);
                    n.xy += (across * q.y + ahead * q.x) * 0.34;
                } else if (kind < 4.5) {
                    // the eye: lids, a golden iris, an upright pupil, and the light in it
                    highp vec2 e = vec2(2.0 * way - 1.0, v * sqrt(max(0.0, 1.0 - (2.0 * way - 1.0) * (2.0 * way - 1.0))));
                    highp float r = length(e);
                    highp vec2 screen = across * e.y + ahead * e.x;
                    n = vec3(screen, sqrt(max(0.05, 1.0 - r * r)));
                    highp float open = 0.74 * face.w;
                    highp float lid = max(smoothstep(0.72, 0.80, r), smoothstep(open - 0.05, open + 0.05, abs(e.y + 0.05)));
                    highp vec3 iris = mix(vec3(1.0, 0.80, 0.30), vec3(0.62, 0.30, 0.06), smoothstep(0.15, 0.75, r));
                    iris *= 0.9 + 0.16 * sin(atan(e.y, e.x) * 22.0);
                    iris = mix(iris, vec3(0.03, 0.02, 0.03), smoothstep(1.12, 0.90, length(vec2((e.x - 0.06) / 0.27, e.y / 0.58))));
                    iris *= 0.55 + 0.45 * smoothstep(-0.75, -0.15, e.y);           // the upper lid shades it
                    c = mix(iris, mix(skin.rgb * 0.62, pale, 0.25 * smoothstep(0.8, 1.0, r)), lid);
                    c = mix(c, vec3(0.05, 0.03, 0.05), 0.7 * smoothstep(0.10, 0.0, abs(r - 0.76)) * step(0.3, face.w));
                    c = mix(c, band.rgb * 0.6, smoothstep(0.09, 0.03, abs(e.y + 0.02)) * step(face.w, 0.3) * step(r, 0.8));
                    highp vec2 spot = screen - vec2(0.27 * sign(from.x), -0.30);
                    c += (1.0 - lid) * (1.1 * smoothstep(0.17, 0.10, length(spot)) + 0.25 * smoothstep(0.55, 0.0, length(screen + vec2(0.2, -0.35))));
                    gloss = 0.05;
                } else {
                    c = band.rgb * 0.55;
                    gloss = 0.0;
                }
                n = normalize(n);
                highp vec3 to = normalize(from);
                highp vec3 light = shade * (0.78 - 0.30 * n.y) + key * max(0.0, dot(n, to) * 0.92 + 0.08);
                light += key * 0.45 * (1.0 - n.z) * (1.0 - n.z) * max(0.0, dot(n.xy, to.xy));       // a bright rim
                c = c * light * part_.z + key * gloss * pow(max(0.0, dot(n, normalize(to + vec3(0.0, 0.0, 1.0)))), 18.0);
                // the campfire
                highp vec2 way_ = fire.xy - side_.zw;
                highp float far = length(way_) / fire.z;
                highp float warm = fire.w * max(0.0, 1.0 - far) * max(0.0, dot(n, normalize(vec3(way_ / (fire.z * max(far, 0.05)), 0.45))) + 0.12);
                c += (skin.rgb * 0.55 + 0.35) * vec3(2.1, 0.92, 0.30) * warm * part_.z;
                a *= qt_Opacity;
                gl_FragColor = vec4(min(c, 1.0) * a, a);
            }"
    }
}
