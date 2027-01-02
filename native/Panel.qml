pragma Singleton
// This panel itself: its wired load (via the local bridge, no HA in the path), multi-touch
// gesture settings, and the "multi-finger gesture in progress" flag that suppresses taps.
//
// kiosk.env:
//   LOAD_ENTITY=light.kitchen_table   HA entity of this panel's load; tiles for it use local control
//   ROOM_SPEAKERS=media_player.kitchen  this room's speakers; three fingers up/down sets their volume
//   GESTURE_2_TAP=load.toggle         two-finger tap
//   GESTURE_3_TAP=…                   three-finger tap
//   GESTURE_<2|3>_SWIPE_<LEFT|RIGHT|UP|DOWN>=…   (two-finger up/down = dim the load unless set)
// Actions: load.toggle | load.on | load.off | page:<n> | <domain>.<service>[:<entity_id>]
import QtQuick 2.15
import "."

Item {
    id: panel
    readonly property string bridge: "http://127.0.0.1:8765/load"
    property bool available: false
    property bool wired: true            // false: the bridge says this panel has no load it can switch
    property int noLoad: 0               // how many times in a row it said so
    property bool on: false
    property real level: 0               // 0..1
    property bool dims: true             // false for an on/off load (the bridge reports has_level)
    property string name: ""
    property string loadEntity: ""
    property var gestures: ({})
    property bool multi: false           // a gesture with 2+ fingers is in progress
    // Change notifications from the bridge. GET /changes is a long poll: the bridge answers when a
    // counter changes. It replaces polling for the display's state and the settings files (main.qml),
    // this panel's load (below), and the alarm, the locks, and the doorbell (Doorbell.qml). `told` says
    // for each kind whether the bridge gets notifications for it. Kinds without notifications, and
    // every kind while the bridge does not answer, are polled on timers as before.
    property var told: ({})
    property var counts: ({})
    signal kindChanged(string kind)
    property var speakers: []            // ROOM_SPEAKERS: this room's speakers (3-finger volume)
    // House thermostat controller (CLIMATE_CONTROLLER), e.g. a Flair "structure" that drives the
    // thermostats: thermostat tiles send mode and setpoint to it, and only the fan to the thermostat.
    property string climateController: ""
    property var climateThermostats: []  // CLIMATE_THERMOSTATS (default: climate entities with fan modes)
    function isThermostat(e, attrs) {
        if (climateThermostats.length) return climateThermostats.indexOf(e) >= 0;
        return !!(attrs && attrs.fan_modes && attrs.fan_modes.length);
    }
    property var _volStart: ({})
    signal changed()
    signal goHome()                      // idle: pages scroll back to the top
    signal showCamera(string entity, string title)   // camera tile tapped: full-screen view
    property bool cameraOpen: false      // that view covers the screen: the tiles load nothing meanwhile
    property var liveUrl: function (entity) { return ""; }     // the address of its H.264 stream (Doorbell.qml)
    property bool sliding: false         // the pages are being swiped (main.qml): no picture begins to load (Picture.qml)
    property var locks: []               // [{name, state}] from Brilliant's Schlage integration
    property var ringAlarm: null
    signal showAlarm()                   // Disarm tapped: code pad (AlarmPad.qml)
    signal askPin(string title, var go)  // the PIN pad (PinPad.qml): go(pin) once the code was right
    signal cancelPin()                   // what it was asked for is gone from the screen
    signal pinUsed()                     // a key was pressed: the view behind the pad stays open
    // Runs go(pin) at once where no PIN is set, else after the right one was typed.
    function withPin(title, go) {
        if (!Ha.unlockPin) { go(""); return; }
        askPin(title, function (pin) {
            Ha.pinGiven = true;
            try { go(pin); } finally { Ha.pinGiven = false; }
        });
    }
    signal showSecurity()                // header summary tapped: open the Security tab
    signal showWeather()                 // Home sky tapped: full-screen weather (WeatherPage.qml)
    signal woke()                        // display came back from asleep/photos (sky flourish)
    property var ringDevices: []
    property var security: null          // {status, caps, reasons, disarm_unverified, lockout_until, last_disarm}         // [{name, kind: doorbell|camera, last_press}] from Brilliant's Ring link
    readonly property bool hasSecurity: !!ringAlarm || locks.length > 0 || ringDevices.length > 0
    // HA camera for a Brilliant/Ring device name ("Front Door" -> camera.front_door_live_view)
    function cameraForName(n) {
        var base = String(n || "").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
        var tries = ["camera." + base + "_live_view", "camera." + base, "camera." + base + "_snapshot"];
        for (var i = 0; i < tries.length; i++) if (Ha.get(tries[i])) return tries[i];
        return "";
    }
    // POST a command to the bridge; cb(result) with {ok, error}
    function bridgePost(path, body, cb) {
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () {
            if (!Ha.answered(x)) return;
            var r = { ok: false, error: "no reply from the panel service" };
            try { if (x.status === 200) r = JSON.parse(x.responseText); } catch (e) {}
            if (cb) cb(r);
        };
        x.open("POST", "http://127.0.0.1:8765" + path); x.setRequestHeader("X-Kiosk", "1"); x.send(JSON.stringify(body));
    }         // {name, mode, state} from Brilliant's Ring integration (Doorbell.qml)

    // Room speaker volume (0..1): the loudest of the room's speakers.
    function speakerVolume() {
        var v = 0;
        for (var i = 0; i < speakers.length; i++) {
            var s = Ha.get(speakers[i]);
            if (s && s.attributes.volume_level !== undefined) v = Math.max(v, s.attributes.volume_level);
        }
        return v;
    }
    function captureVolumes() {
        var m = {};
        for (var i = 0; i < speakers.length; i++) {
            var s = Ha.get(speakers[i]);
            m[speakers[i]] = s && s.attributes.volume_level !== undefined ? s.attributes.volume_level : 0;
        }
        _volStart = m;
    }
    // Move every room speaker by the same amount from where it started, keeping their balance.
    function setVolumeDelta(delta) {
        for (var e in _volStart)
            Ha.callService("media_player", "volume_set",
                           { volume_level: Math.round(Math.max(0, Math.min(1, _volStart[e] + delta)) * 100) / 100 }, e);
    }

    function _req(method, body, cb) {
        if (body && !wired) return;          // nothing to switch
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () {
            if (!Ha.answered(x)) return;
            if (x.status === 200) {
                var s = JSON.parse(x.responseText);
                wired = s.load !== false;
                noLoad = wired ? 0 : noLoad + 1;
                if (!wired) { available = false; return; }
                available = true; on = s.on; level = s.on ? s.brightness / 100 : 0; name = s.name || name;
                dims = s.has_level !== false;
                changed();
            } else {
                noLoad = 0;                  // the bridge or the bus is away: count again
                if (x.status === 0 || x.status >= 500) available = false;
            }
            if (cb) cb();
        };
        x.open(method, bridge);
        x.setRequestHeader("X-Kiosk", "1");
        x.send(body ? JSON.stringify(body) : null);
    }
    function refresh() { _req("GET"); }
    function listen() {
        var x = new XMLHttpRequest(), known = [];
        for (var k in counts) known.push(k + "=" + counts[k]);
        x.onreadystatechange = function () {
            if (!Ha.answered(x)) return;
            var r = null;
            try { if (x.status === 200) r = JSON.parse(x.responseText); } catch (e) {}
            if (!r || !r.counts || !r.told) {            // the bridge is away, or an older one
                if (Object.keys(told).length) told = {};
                listenAgain.interval = 5000; listenAgain.start();
                return;
            }
            var before = counts;
            counts = r.counts;
            if (JSON.stringify(r.told) !== JSON.stringify(told)) told = r.told;
            for (var kind in r.counts) if (before[kind] !== r.counts[kind]) kindChanged(kind);
            listenAgain.interval = 50; listenAgain.start();
        };
        x.open("GET", "http://127.0.0.1:8765/changes?" + known.join("&")); x.send();
    }
    Timer { id: listenAgain; onTriggered: panel.listen() }
    // The load is asked for at once when it has changed (a tap on the wall). A dimming is many changes,
    // and each of this panel's own commands comes back as one: those that follow within 0.3 s are asked
    // for together, once they have stopped coming.
    Timer { id: loadSoon; interval: 300; property bool more: false
            onTriggered: if (more) { more = false; panel.refresh(); } }
    function loadChanged() {
        if (loadSoon.running) loadSoon.more = true;
        else refresh();
        loadSoon.restart();
    }
    onKindChanged: if (kind === "load") loadChanged()
    // Tell the bridge about a gesture ("GESTURE_3_TAP" -> "3_tap") so HA automations can use it.
    function report(key) {
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () { Ha.answered(x); };
        x.open("POST", "http://127.0.0.1:8765/gesture");
        x.setRequestHeader("X-Kiosk", "1");
        x.send(JSON.stringify({ name: key.replace(/^GESTURE_/, "").toLowerCase() }));
    }
    function setLoad(body) { _req("POST", body); }
    function toggle() { setLoad({ toggle: true }); }
    function setLevel(v) { setLoad(v < 0.02 ? { on: false } : { brightness: Math.round(v * 100) }); }

    // Run a configured action string.
    function run(action, win) {
        if (!action) return false;
        if (action === "load.toggle") toggle();
        else if (action === "load.on") setLoad({ on: true });
        else if (action === "load.off") setLoad({ on: false });
        else if (action.indexOf("page:") === 0) win.current = parseInt(action.substr(5)) || 0;
        else {
            var m = /^([a-z_]+)\.([a-z_]+)(?::(.+))?$/.exec(action);
            if (!m) { console.log("gesture: bad action " + action); return false; }
            var call = function () { Ha.callService(m[1], m[2], null, m[3] || null); };
            if (Ha.unlocks(m[1], m[2])) withPin(((Ha.get(m[3]) || {}).attributes || {}).friendly_name || m[3] || "", call);
            else call();
        }
        console.log("gesture: " + action);
        return true;
    }

    Component.onCompleted: {
        var env = Ha.readFile("/etc/ha-kiosk/kiosk.env"), g = {}, re = /^\s*(GESTURE_[A-Z0-9_]+)\s*=\s*"?([^"\n#]*)"?/gm, m;
        while ((m = re.exec(env)) !== null) g[m[1]] = m[2].trim();
        if (g.GESTURE_2_TAP === undefined) g.GESTURE_2_TAP = "load.toggle";
        gestures = g;
        var le = /^\s*LOAD_ENTITY\s*=\s*"?([a-z_]+\.[A-Za-z0-9_]+)/m.exec(env);
        loadEntity = le ? le[1] : "";
        var sp = /^\s*ROOM_SPEAKERS\s*=\s*"?([^"\n#]*)/m.exec(env);
        speakers = sp ? sp[1].split(",").map(function (x) { return x.trim(); }).filter(function (x) { return x; }) : [];
        var cc = /^\s*CLIMATE_CONTROLLER\s*=\s*"?(climate\.[A-Za-z0-9_]+)/m.exec(env);
        climateController = cc ? cc[1] : "";
        var ct = /^\s*CLIMATE_THERMOSTATS\s*=\s*"?([^"\n#]*)/m.exec(env);
        climateThermostats = ct ? ct[1].split(",").map(function (x) { return x.trim(); }).filter(function (x) { return x; }) : [];
        Ha.want(JSON.stringify(speakers.concat(climateController)));   // used without being on a dashboard
        refresh();
        listen();
    }
    // Keep in step with changes made elsewhere (HA, the Brilliant app). After a restart the bus can answer
    // before the load is there, so only 40 answers without one (about 2 minutes) slow this down to once a
    // minute: an always-on load can still be made switchable in Brilliant's settings.
    // While the bridge gets notifications for the load (Panel.told), this timer only runs once a minute.
    Timer { interval: panel.noLoad < 40 && !panel.told.load ? 3000 : 60000; running: true; repeat: true; onTriggered: panel.refresh() }
}
