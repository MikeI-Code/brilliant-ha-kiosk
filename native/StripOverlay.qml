// Brief popup while a physical slider strip is touched: every strip's name and level, the one in
// use highlighted (SLIDER_OVERLAY=0 turns it off). Events come from slider_worker.py through the
// bridge: GET /strips is held open until something happens, so waiting costs nothing.
// Opaque and without fades on purpose: blending over the page is slow on this GPU.
import QtQuick 2.15
import "."

Rectangle {
    id: so
    property bool shown: false
    property int active: 0               // strip number in use
    property bool failed: false          // its last command was rejected
    property var strips: []              // [{strip, label, entity | gang}] left to right
    property var levels: ({})            // wired loads as the bridge read them: strip -> {on, level, dims}
    property var live: ({})              // strip -> level being set by the finger (ahead of HA)
    property var rows: []                // what is drawn: [{label, on, level, dims, known}]
    property int seq: -1

    visible: shown
    width: Math.max(1, strips.length) * 80 * Theme.u + 24 * Theme.u
    height: col.height + 32 * Theme.u
    radius: 24 * Theme.u
    color: Theme.card
    border.color: Theme.border; border.width: Math.max(1, Theme.u)

    function row(s) {
        var r = { label: s.label, on: false, level: 0, dims: true, known: false };
        if (s.entity) {
            var st = Ha.get(s.entity), a = st ? st.attributes : {};
            if (a.friendly_name) r.label = a.friendly_name;
            var m = a.supported_color_modes;
            r.dims = !(m && m.length === 1 && m[0] === "onoff");
            r.known = !!st && (st.state === "on" || st.state === "off");
            r.on = !!st && st.state === "on";
            r.level = !r.on ? 0 : (a.brightness !== undefined && a.brightness !== null ? a.brightness / 255 : 1);
        } else if (levels[s.strip]) {
            var l = levels[s.strip];
            r.known = true; r.on = l.on; r.dims = l.dims; r.level = l.on ? l.level / 1000 : 0;
        }
        if (live[s.strip] !== undefined) {
            r.known = true; r.level = live[s.strip] / 1000; r.on = r.level > 0;
        }
        return r;
    }
    function rebuild() { rows = strips.map(row); }

    function show(e) {
        if (e.kind === "slide") live[e.strip] = e.level;
        else if (e.kind !== "touch") delete live[e.strip];   // tapped: back to the real state
        failed = e.kind === "error";
        active = e.strip; levels = e.levels || {};
        if (JSON.stringify(strips) !== JSON.stringify(e.strips)) strips = e.strips;
        rebuild();
        shown = true; hide.restart();
    }
    Timer { id: hide; interval: 2500; onTriggered: { so.shown = false; so.live = {}; } }
    Connections { target: Ha
        function onEntityUpdated(id) {
            if (so.shown && so.strips.some(function (s) { return s.entity === id; })) so.rebuild(); } }

    function poll() {
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () {
            if (x.readyState !== XMLHttpRequest.DONE) return;
            var r = null;
            try { if (x.status === 200) r = JSON.parse(x.responseText); } catch (e) {}
            if (!r) return retry.restart();
            // The first answer only says where we are: never replay a touch from before the UI started.
            if (so.seq >= 0 && r.seq !== so.seq && r.event) so.show(r.event);
            so.seq = r.seq;
            Qt.callLater(so.poll);
        };
        x.open("GET", "http://127.0.0.1:8765/strips?after=" + seq); x.send();
    }
    Timer { id: retry; interval: 3000; onTriggered: so.poll() }
    // Sliders can also be set later, from Home Assistant: look again while there is nothing to show.
    Timer { id: look; interval: 30000; onTriggered: so.start() }
    Component.onCompleted: start()
    function start() {
        var conf = Ha.settings();
        var off = /^(0|off|false|no)$/i.test(conf.SLIDER_OVERLAY || "");
        if (!off && Object.keys(conf).some(function (k) { return /^SLIDER_TARGET_[1-9]$/.test(k) && conf[k] !== ""; })) poll();
        else look.restart();
    }

    Row {
        id: col
        anchors.centerIn: parent
        Repeater {
            model: so.strips.length
            Column {
                id: cell
                readonly property var r: so.rows[index] || ({ label: "", on: false, level: 0, dims: true, known: false })
                readonly property bool current: !!so.strips[index] && so.strips[index].strip === so.active
                width: 80 * Theme.u; spacing: 8 * Theme.u
                Label {
                    width: parent.width; horizontalAlignment: Text.AlignHCenter
                    size: 16; font.weight: Font.DemiBold
                    color: cell.current && so.failed ? Theme.red : cell.r.on ? Theme.amber : Theme.textDim
                    text: cell.current && so.failed ? "Failed" : !cell.r.known ? "—" : !cell.r.on ? "Off"
                        : cell.r.dims ? Math.max(1, Math.round(cell.r.level * 100)) + "%" : "On"
                }
                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: 48 * Theme.u; height: 150 * Theme.u; radius: 14 * Theme.u
                    color: Theme.track
                    border.color: cell.current ? Theme.text : Theme.track; border.width: 2 * Theme.u
                    Rectangle {
                        anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: 4 * Theme.u }
                        readonly property real full: parent.height - 8 * Theme.u
                        height: Math.max(2 * radius, full * (cell.r.dims ? Math.min(1, cell.r.level) : 1))
                        radius: 10 * Theme.u; visible: cell.r.on
                        color: Theme.amber
                    }
                }
                Label {
                    width: parent.width - 6 * Theme.u; anchors.horizontalCenter: parent.horizontalCenter
                    horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; maximumLineCount: 2
                    size: 13; color: cell.current ? Theme.text : Theme.textDim
                    text: cell.r.label
                }
            }
        }
    }
}
