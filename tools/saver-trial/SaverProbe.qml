// Only for measuring (measure.py puts it into a copy of Screensaver.qml): tells the screensaver when
// /run/saver-trial/case.json has changed, and counts pictures when asked to. case.json: {"name": ..., "count": bool}
import QtQuick 2.15
import QtQuick.Window 2.15
import "."

Item {
    id: probe
    property bool active: false             // the screensaver is showing
    property string text: ""
    property var spec: ({})
    property int frames: 0
    property double since: 0
    property int leaving: 0                 // pictures still to be timed after the screensaver ended
    signal changed()

    function look() {
        var now = Ha.readFile("/run/saver-trial/case.json");
        if (now === "" || now === text) return;
        if (spec.count) console.log("saver-trial: " + spec.name + " frames " + frames + " ms " + (Date.now() - since));
        text = now; spec = JSON.parse(now);
        frames = 0; since = Date.now();
        changed();
        console.log("saver-trial: " + spec.name + " shows");
    }
    onActiveChanged: {
        if (active) look();
        else { console.log("saver-trial: left at " + Date.now()); leaving = 2; }
    }
    Timer { interval: 2000; repeat: true; running: probe.active; onTriggered: probe.look() }
    Connections {
        target: probe.Window.window
        enabled: probe.leaving > 0 || (probe.active && !!probe.spec.count)
        function onFrameSwapped() {
            probe.frames++;
            if (probe.leaving > 0) { probe.leaving--; console.log("saver-trial: shown at " + Date.now()); }
        }
    }
}
