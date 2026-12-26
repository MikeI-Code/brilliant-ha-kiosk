// BETA animated sky behind the home Hero (idea and palettes adapted from
// alexsto1an/ha-ani-weather-card, MIT). Opaque gradient chosen from the weather
// condition and the sun phase; one 3 s cross-fade when it changes. Particles
// (rain/snow/lightning) live in WeatherFx.qml behind a Loader so a missing
// QtQuick.Particles module only drops the motion, never the sky.
// kiosk.env: WEATHER_FX=off | sky | full (default sky; full is opt-in, ~1 CPU core in bad weather).
// With off, or in a theme without a sky, nothing is drawn, but a tap still opens the weather page.
import QtQuick 2.15
import "."
import "Style.mjs" as Style

Item {
    id: sky
    property string condition: ""
    property bool running: true           // pause motion when off-screen
    property real radius: Theme.radius
    property string phaseOverride: ""     // weather page preview of another hour: day | night | dawn | dusk
    property real fxSize: 1               // particle/sprite scale (bigger on the weather page)
    property bool touchable: true         // finger blows particles; a tap emits tapped()
    signal tapped()
    readonly property string set: {
        // kiosk.env only: no Home Assistant entity sets it, and overrides.env holds only what they set.
        var m = /^(off|sky|full)/i.exec(Ha.parseEnv(Ha.readFile("/etc/ha-kiosk/kiosk.env")).WEATHER_FX || "");
        return m ? m[1].toLowerCase() : "sky";
    }
    readonly property string mode: Theme.style.sky ? set : "off"

    // Sun phase from sun.sun: night below -6°, dawn/dusk within ±6°, else day.
    property var sun: Ha.get("sun.sun")
    Connections { target: Ha; function onEntityUpdated(id) { if (id === "sun.sun") sky.sun = Ha.get("sun.sun"); }
                             function onStatesLoaded() { sky.sun = Ha.get("sun.sun"); } }
    readonly property string phase: phaseOverride || livePhase
    readonly property string livePhase: Style.skyPhase(sun)
    readonly property var colors: Style.skyColors(condition, phase)

    // 'base' shows the current sky; 'fade' brings the next one in over 3 s, then hands it over.
    onColorsChanged: { fade.topColor = colors[0]; fade.bottomColor = colors[1]; fadeIn.restart(); }
    Component.onCompleted: { base.topColor = colors[0]; base.bottomColor = colors[1]; }

    component SkyLayer: Rectangle {
        property color topColor: "#0e1013"
        property color bottomColor: "#0e1013"
        anchors.fill: parent
        radius: sky.radius
        gradient: Gradient { GradientStop { position: 0; color: topColor } GradientStop { position: 1; color: bottomColor } }
    }
    SkyLayer { id: base; visible: sky.mode !== "off" }
    SkyLayer { id: fade; opacity: 0; visible: sky.mode !== "off" && opacity > 0 }
    SequentialAnimation {
        id: fadeIn
        NumberAnimation { target: fade; property: "opacity"; from: 0; to: 1; duration: 3000 }
        ScriptAction { script: { base.topColor = fade.topColor; base.bottomColor = fade.bottomColor; fade.opacity = 0; } }
    }

    Connections { target: Panel; function onWoke() { if (fxLoader.item && sky.running) fxLoader.item.burst(); } }
    MouseArea {
        anchors.fill: parent
        z: 3
        enabled: sky.touchable
        onPressed: if (fxLoader.item) fxLoader.item.pushAt(mouse.x - fxLoader.x, mouse.y - fxLoader.y)
        onPositionChanged: if (fxLoader.item) fxLoader.item.pushAt(mouse.x - fxLoader.x, mouse.y - fxLoader.y)
        onReleased: if (fxLoader.item) fxLoader.item.release()
        onCanceled: if (fxLoader.item) fxLoader.item.release()
        onClicked: sky.tapped()
    }
    Loader {
        id: fxLoader
        anchors { fill: parent; leftMargin: sky.radius / 2; rightMargin: sky.radius / 2 }
        z: 2
        active: sky.mode === "full"
        source: "WeatherFx.qml"
        onLoaded: {
            item.condition = Qt.binding(function () { return sky.condition; });
            item.running = Qt.binding(function () { return sky.running; });
            item.night = Qt.binding(function () { return sky.phase === "night"; });
            item.size = Qt.binding(function () { return sky.fxSize; });
        }
    }
}
