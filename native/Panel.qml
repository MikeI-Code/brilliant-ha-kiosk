pragma Singleton
// This panel itself: its wired load (via the local bridge, no HA in the path), multi-touch
// gesture settings, and the "multi-finger gesture in progress" flag that suppresses taps.
//
// kiosk.env:
//   LOAD_ENTITY=light.kitchen_table   HA entity of this panel's load; tiles for it use local control,
//                                     and the load.* gesture actions are about it
//   LOAD_ENTITIES=light.a,light.b     on a panel with several wired loads: the HA entity of each, in
//                                     gang order (an empty entry skips one); tiles for all use local control
//   ROOM_SPEAKERS=media_player.kitchen  this room's speakers; three fingers up/down sets their volume
//   GESTURE_LIGHTS=light.a,light.b    the lights the load.* actions and the two-finger dim are about:
//                                     wired loads of this panel (local control) or any HA light.
//                                     Empty: every load in LOAD_ENTITIES, else the panel's own load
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
    property bool on: false
    property real level: 0               // 0..1
    property string name: ""
    property string loadEntity: ""
    property var loadEntities: []        // LOAD_ENTITIES: by gangbox number, "" where none is given
    property int ownN: -1                // the gangbox LOAD_ENTITY is (-1: the bridge's own load)
    property var states: ({})            // gangbox number -> {available, on, level, name}
    // The gangbox number a tile for `entity` controls locally; -2 when it is no load of this panel.
    function loadOf(entity) {
        if (!entity) return -2;
        var i = loadEntities.indexOf(entity);
        return i >= 0 ? i : (entity === loadEntity ? ownN : -2);
    }
    property var gestures: ({})
    property bool multi: false           // a gesture with 2+ fingers is in progress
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
    property var locks: []               // [{name, state}] from Brilliant's Schlage integration
    property var ringAlarm: null
    signal showAlarm()                   // Disarm tapped: code pad (AlarmPad.qml)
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
            if (x.readyState !== XMLHttpRequest.DONE) return;
            var r = { ok: false, error: "no reply from the panel service" };
            try { if (x.status === 200) r = JSON.parse(x.responseText); } catch (e) {}
            if (cb) cb(r);
        };
        x.open("POST", "http://127.0.0.1:8765" + path); x.send(JSON.stringify(body));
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

    // One request about wired load `n` (left out: the panel's own, ownN). Its answer is kept in
    // `states`, and for the panel's own load also in available / on / level / name.
    function _req(method, body, cb, n) {
        if (n === undefined) n = ownN;
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () {
            if (x.readyState !== XMLHttpRequest.DONE) return;
            var all = {}, k, was = states[n] || {};
            for (k in states) all[k] = states[k];
            if (x.status === 200) {
                var s = JSON.parse(x.responseText);
                all[n] = { available: true, on: s.on, level: s.on ? s.brightness / 100 : 0,
                           dims: s.has_level !== false, name: s.name || was.name || "" };
            } else if (x.status === 0 || x.status >= 500) {
                all[n] = { available: false, on: !!was.on, level: was.level || 0,
                           dims: was.dims !== false, name: was.name || "" };
            }
            if (all[n] !== undefined) {
                states = all;
                if (n === ownN) {
                    available = all[n].available;
                    if (available) { on = all[n].on; level = all[n].level; name = all[n].name || name; changed(); }
                }
            }
            if (cb) cb();
        };
        x.open(method, n >= 0 ? bridge + "?n=" + n : bridge);
        x.send(body ? JSON.stringify(body) : null);
    }
    function refresh() {
        _req("GET");
        for (var i = 0; i < loadEntities.length; i++) if (loadEntities[i] && i !== ownN) _req("GET", null, null, i);
    }
    // Tell the bridge about a gesture ("GESTURE_3_TAP" -> "3_tap") so HA automations can use it.
    function report(key) {
        var x = new XMLHttpRequest();
        x.open("POST", "http://127.0.0.1:8765/gesture");
        x.send(JSON.stringify({ name: key.replace(/^GESTURE_/, "").toLowerCase() }));
    }
    // ---- the lights the gestures are about (GESTURE_LIGHTS)
    property var gestureLights: []       // entity ids; [] = the panel's own loads
    property var _dimStart: ({})
    // [{entity, n}]: n is the gangbox for a load of this panel (local control), -2 for an HA light.
    function gestureTargets() {
        var ids = gestureLights.length ? gestureLights : loadEntities.filter(function (e) { return e; }), out = [];
        for (var i = 0; i < ids.length; i++) out.push({ entity: ids[i], n: loadOf(ids[i]) });
        if (!out.length) out.push({ entity: loadEntity, n: ownN });      // one-load panel, as ever
        return out;
    }
    function _targetLevel(t) {           // 0..1, 0 when off; -1 when it cannot be controlled now
        if (t.n > -2) { var s = states[t.n]; return s && s.available ? (s.on ? s.level : 0) : -1; }
        var h = Ha.get(t.entity);
        if (!h || h.state === "unavailable" || h.state === "unknown") return -1;
        if (h.state !== "on") return 0;
        var b = h.attributes.brightness;
        return b !== undefined && b !== null ? b / 255 : 1;
    }
    function _targetSet(t, v) {          // v 0..1; below 2 % is off
        if (t.n > -2) setLevel(v, t.n);
        else if (v < 0.02) Ha.callService("light", "turn_off", null, t.entity);
        else Ha.callService("light", "turn_on", { brightness_pct: Math.round(v * 100) }, t.entity);
    }
    // Asked when a gesture begins: a property would not notice a Home Assistant light's state arriving.
    function lightsReady() {
        var t = gestureTargets();
        for (var i = 0; i < t.length; i++) if (_targetLevel(t[i]) >= 0) return true;
        return false;
    }
    function lightsLevel() {             // the brightest of them
        var t = gestureTargets(), v = 0;
        for (var i = 0; i < t.length; i++) v = Math.max(v, _targetLevel(t[i]));
        return v;
    }
    function captureLights() {
        var t = gestureTargets(), m = {};
        for (var i = 0; i < t.length; i++) { var v = _targetLevel(t[i]); if (v >= 0) m[i] = v; }
        _dimStart = m;
    }
    // Move every gesture light by the same amount from where it started, keeping their balance.
    function setLightsDelta(delta) {
        var t = gestureTargets();
        for (var i in _dimStart) _targetSet(t[i], Math.max(0, Math.min(1, _dimStart[i] + delta)));
    }
    function setLights(on) {
        var t = gestureTargets();
        for (var i = 0; i < t.length; i++) {
            if (t[i].n > -2) setLoad({ on: on }, t[i].n);
            else Ha.callService("light", on ? "turn_on" : "turn_off", null, t[i].entity);
        }
    }
    readonly property string lightsName: gestureTargets().length > 1 ? "Lights" : (name || "Light")
    function toggleLights() {
        var t = gestureTargets();
        if (t.length === 1 && t[0].n > -2) toggle(t[0].n);   // the bridge asks the load itself: never out of date
        else setLights(lightsLevel() <= 0);                  // any on: all off
    }

    function setLoad(body, n) { _req("POST", body, null, n); }
    function toggle(n) { setLoad({ toggle: true }, n); }
    function setLevel(v, n) { setLoad(v < 0.02 ? { on: false } : { brightness: Math.round(v * 100) }, n); }

    // Run a configured action string.
    function run(action, win) {
        if (!action) return false;
        if (action === "load.toggle") toggleLights();
        else if (action === "load.on") setLights(true);
        else if (action === "load.off") setLights(false);
        else if (action.indexOf("page:") === 0) win.current = parseInt(action.substr(5)) || 0;
        else {
            var m = /^([a-z_]+)\.([a-z_]+)(?::(.+))?$/.exec(action);
            if (!m) { console.log("gesture: bad action " + action); return false; }
            Ha.callService(m[1], m[2], null, m[3] || null);
        }
        console.log("gesture: " + action);
        return true;
    }

    // What a setting says before a "#" (no entity id or action has one): notes behind it always worked here.
    function _bare(v) { return String(v || "").split("#")[0].trim(); }
    Component.onCompleted: {
        // kiosk.env only: no Home Assistant entity sets these, and overrides.env holds only what they set.
        var conf = Ha.parseEnv(Ha.readFile("/etc/ha-kiosk/kiosk.env")), g = {};
        for (var k in conf) if (/^GESTURE_[A-Z0-9_]+$/.test(k)) g[k] = _bare(conf[k]);
        if (g.GESTURE_2_TAP === undefined) g.GESTURE_2_TAP = "load.toggle";
        gestures = g;
        var le = /^[a-z_]+\.[A-Za-z0-9_]+/.exec(conf.LOAD_ENTITY || "");
        loadEntity = le ? le[0] : "";
        var ls = conf.LOAD_ENTITIES;
        loadEntities = ls !== undefined ? ls.split(",").map(function (x) { x = x.trim(); return /^light\.[A-Za-z0-9_]+$/.test(x) ? x : ""; }) : [];
        ownN = loadEntity ? loadEntities.indexOf(loadEntity) : -1;
        // Home Assistant sets this one ("Lights gestures"), so overrides.env counts for it.
        gestureLights = Ha.setting("GESTURE_LIGHTS", "").split(",").map(function (x) { return x.trim(); })
            .filter(function (x) { return /^light\.[A-Za-z0-9_]+$/.test(x); });
        speakers = _bare(conf.ROOM_SPEAKERS).split(",").map(function (x) { return x.trim(); }).filter(function (x) { return x; });
        var cc = /^climate\.[A-Za-z0-9_]+/.exec(conf.CLIMATE_CONTROLLER || "");
        climateController = cc ? cc[0] : "";
        climateThermostats = _bare(conf.CLIMATE_THERMOSTATS).split(",").map(function (x) { return x.trim(); }).filter(function (x) { return x; });
        refresh();
    }
    // Keep in step with changes made elsewhere (HA, the Brilliant app).
    Timer { interval: 3000; running: true; repeat: true; onTriggered: panel.refresh() }
}
