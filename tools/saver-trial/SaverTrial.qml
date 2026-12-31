// Only for measuring (measure.py puts it into a copy of Screensaver.qml): shows the background that
// /run/saver-trial/case.json names, in place of the photos, and counts pictures when asked to.
// case.json: {"name": ..., "file": "" for the photos, "set": {property: value}, "count": bool, "cover": bool}
import QtQuick 2.15
import QtQuick.Window 2.15
import "."

Item {
    id: trial
    property bool active: false             // the screensaver is showing
    property string text: ""
    property var spec: ({ file: "" })
    readonly property bool on: active && !!spec.file
    readonly property bool cover: active && !!spec.cover      // the pages under it are not drawn
    property int frames: 0
    property double since: 0
    property int leaving: 0                 // pictures still to be timed after the screensaver ended
    signal changed()

    function look() {
        var now = Ha.readFile("/run/saver-trial/case.json");
        if (now === "" || now === text) return;
        if (spec.count) console.log("saver-trial: " + spec.name + " frames " + frames + " ms " + (Date.now() - since));
        text = now; spec = { file: "" }; spec = JSON.parse(now);      // the empty one unloads the last background
        frames = 0; since = Date.now();
        console.log("saver-trial: " + spec.name + " shows");
        changed();
    }
    onActiveChanged: {
        if (active) { look(); Qt.callLater(changed); }
        else { console.log("saver-trial: left at " + Date.now()); leaving = 2; }
    }
    Timer { interval: 2000; repeat: true; running: trial.active; onTriggered: trial.look() }
    Connections {
        target: trial.Window.window
        enabled: trial.leaving > 0 || (trial.active && !!trial.spec.count)
        function onFrameSwapped() {
            trial.frames++;
            if (trial.leaving > 0) { trial.leaving--; console.log("saver-trial: shown at " + Date.now()); }
        }
    }
    Loader {
        anchors.fill: parent
        active: trial.on
        source: trial.on ? trial.spec.file : ""
        onLoaded: { for (var key in trial.spec.set || {}) item[key] = trial.spec.set[key]; }
    }
}
