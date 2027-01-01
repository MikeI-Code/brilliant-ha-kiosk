pragma Singleton
// This panel itself: its wired load (via the local bridge, no HA in the path), multi-touch
// gesture settings, and the "multi-finger gesture in progress" flag that suppresses taps.
//
// kiosk.env:
//   LOAD_ENTITY=light.kitchen_table   HA entity of this panel's load; tiles for it use local control
//   LOAD_ENTITIES=light.a,light.b     on a panel with several wired loads: the HA entity of each, in
//                                     gang order (an empty entry skips one); tiles for all use local control.
//                                     Without LOAD_ENTITY the first of them is this panel's load
//   ROOM_SPEAKERS=media_player.kitchen  this room's speakers; three fingers up/down sets their volume
//   GESTURE_LIGHTS=light.a,light.b    the lights the load.* actions and the two-finger dim are about, up to
//                                     eight: wired loads of this panel (local control) or any HA light.
//                                     Empty: every load in LOAD_ENTITIES, else the panel's own load
//   GESTURE_2_TAP=load.toggle         two-finger tap
//   GESTURE_3_TAP=…                   three-finger tap
//   GESTURE_<2|3>_SWIPE_<LEFT|RIGHT|UP|DOWN>=…   (two-finger up/down = dim the lights unless set)
// Actions: load.toggle | load.on | load.off | page:<n> | <domain>.<service>[:<entity_id>]
import QtQuick 2.15
import "."

Item {
    id: panel
    readonly property string loadUrl: "http://127.0.0.1:8765/load"
    // The panel's own load: the bridge's (BRIDGE_LOAD), or the gang LOAD_ENTITY has in LOAD_ENTITIES.
    readonly property string bridge: ownN >= 0 ? loadUrl + "?n=" + ownN : loadUrl
    property bool available: false
    property bool wired: true            // false: the bridge says this panel has no load it can switch
    property int noLoad: 0               // how many times in a row it said so
    property bool on: false
    property real level: 0               // 0..1
    property bool dims: true             // false for an on/off load (the bridge reports has_level)
    property string name: ""
    property string loadEntity: ""
    property var loadEntities: []        // LOAD_ENTITIES: by gang number, "" where none is given
    readonly property int ownN: loadEntity ? loadEntities.indexOf(loadEntity) : -1    // its gang there, or -1
    // The other loads in LOAD_ENTITIES, and what is known of each by its entity:
    // {wired, none, available, on, level, dims, name} (none: answers in a row without a load).
    readonly property var others: loadEntities.filter(function (e, i, all) { return e && e !== loadEntity && all.indexOf(e) === i; })
    property var loads: ({})
    property int _looks: 0
    // Is `entity` a wired load of this panel, switched through the bridge? The panel's own load is
    // `loadEntity`, which is "" where the settings name none.
    function isLoad(entity) { return entity === loadEntity || others.indexOf(entity) >= 0; }
    // What is known of it: {available, on, level, dims, name}, or null.
    function loadState(entity) {
        if (entity === loadEntity) return { available: available, on: on, level: level, dims: dims, name: name };
        return isLoad(entity) ? loads[entity] || null : null;
    }
    property var gestures: ({})
    property bool multi: false           // a gesture with 2+ fingers is in progress
    // Change notifications from the bridge. GET /changes is a long poll: the bridge answers when a
    // counter changes. It replaces polling for the display's state and the settings files (main.qml),
    // this panel's loads (below), and the alarm, the locks, and the doorbell (Doorbell.qml). `told` says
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
    // The same for one of the others. Its answer is kept in `loads`.
    function _other(entity) {
        return loads[entity] || { wired: true, none: 0, available: false, on: false, level: 0, dims: true, name: "" };
    }
    function _reqOther(method, body, entity) {
        if (body && !_other(entity).wired) return;               // nothing to switch
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () {
            if (!Ha.answered(x)) return;
            var was = _other(entity), now = { wired: was.wired, none: 0, available: false,
                                              on: was.on, level: was.level, dims: was.dims, name: was.name };
            if (x.status === 200) {
                var s = JSON.parse(x.responseText);
                now.wired = now.available = s.load !== false;
                if (now.wired) { now.on = s.on; now.level = s.on ? s.brightness / 100 : 0; now.dims = s.has_level !== false; now.name = s.name || was.name; }
                else { now.none = was.none + 1; now.on = false; now.level = 0; }
            } else if (x.status > 0 && x.status < 500) return;   // nothing is known from that
            if (JSON.stringify(now) === JSON.stringify(was)) return;     // tiles are not told of nothing
            var all = {};
            for (var e in loads) all[e] = loads[e];
            all[entity] = now;
            loads = all;
        };
        x.open(method, loadUrl + "?n=" + loadEntities.indexOf(entity));
        x.setRequestHeader("X-Kiosk", "1");
        x.send(body ? JSON.stringify(body) : null);
    }
    function refresh() { _req("GET"); refreshOthers(); }      // every wired load of this panel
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
    // One that has no load to switch is asked once a minute after a while, like the panel's own. While the
    // bridge gets notifications (Panel.told), this runs on a change or once a minute, and asks for all.
    function refreshOthers() {
        _looks++;
        others.forEach(function (e) {
            if (told.load || !loads[e] || loads[e].none < 40 || _looks % 20 === 0) _reqOther("GET", null, e);
        });
    }
    // Tell the bridge about a gesture ("GESTURE_3_TAP" -> "3_tap") so HA automations can use it.
    function report(key) {
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () { Ha.answered(x); };
        x.open("POST", "http://127.0.0.1:8765/gesture");
        x.setRequestHeader("X-Kiosk", "1");
        x.send(JSON.stringify({ name: key.replace(/^GESTURE_/, "").toLowerCase() }));
    }
    // `entity` is one that isLoad() knows.
    function setLoad(body, entity) { if (entity === loadEntity) _req("POST", body); else _reqOther("POST", body, entity); }
    function toggle(entity) { setLoad({ toggle: true }, entity); }
    function _pct(v) { return v < 0.02 ? 0 : Math.round(v * 100); }      // a level of 0..1 as it is sent: below 2 % is off
    function setLevel(v, entity) { var pct = _pct(v); setLoad(pct ? { brightness: pct } : { on: false }, entity); }
    // The same for a light, or a list of them, that goes through Home Assistant.
    function setHaLevel(v, entity) {
        var pct = _pct(v);
        return pct ? Ha.callService("light", "turn_on", { brightness_pct: pct }, entity)
                   : Ha.callService("light", "turn_off", null, entity);
    }
    // Its level, 0..1. One that is on and has no level is fully on.
    function haLevel(on, attrs) {
        var b = attrs.brightness;
        return !on ? 0 : b !== undefined && b !== null ? b / 255 : 1;
    }
    // Can a Home Assistant light dim? By its attributes: an on/off light has no level (#31).
    function haDims(attrs) {
        var m = attrs.supported_color_modes;
        return !(m && m.length === 1 && m[0] === "onoff");
    }

    // ---- the lights the two-finger gestures are about (GESTURE_LIGHTS)
    property var gestureLights: []       // entity ids; []: the panel's wired loads
    readonly property var gestureTargets: {
        var ids = gestureLights.length ? gestureLights : loadEntities.filter(function (e, i, all) { return e && all.indexOf(e) === i; });
        return ids.length ? ids : [loadEntity];                  // a one-load panel, as ever
    }
    readonly property bool lightsLocal: gestureTargets.every(function (e) { return isLoad(e); })   // none goes through HA
    property var _dimStart: ({})         // entity -> its level when the slide began
    property var _dimSent: ({})          // entity -> the percentage it was sent last
    function _targetLevel(entity) {      // 0..1, 0 when off; -1 when it cannot be controlled now
        if (isLoad(entity)) { var s = loadState(entity); return s && s.available ? (s.on ? s.level : 0) : -1; }
        var h = Ha.connected ? Ha.get(entity) : null;            // away: what is known of it is old
        if (!h || h.state === "unavailable" || h.state === "unknown") return -1;
        return haLevel(h.state === "on", h.attributes);
    }
    function lightsName() {
        if (gestureTargets.length > 1) return "Lights";
        var e = gestureTargets[0], s = isLoad(e) ? loadState(e) : (Ha.get(e) || {}).attributes;
        return (s && (s.name || s.friendly_name)) || "Light";
    }
    // A slide begins: false when no light can be reached. One that cannot be is left out of it.
    function captureLights() {
        var m = {};
        gestureTargets.forEach(function (e) { var v = _targetLevel(e); if (v >= 0) m[e] = v; });
        _dimStart = m; _dimSent = {};
        return Object.keys(m).length > 0;
    }
    // Where each light is once the fingers have moved by `by` (1: from off to full): entity -> 0..1. Each
    // goes from its own start, and all of them reach full, or off, at the same point of the slide: where
    // the one with the longest way to go gets there. One light alone just follows the fingers.
    function _slid(by) {
        var up = by > 0, way = 0, m = {}, e;
        for (e in _dimStart) way = Math.max(way, up ? 1 - _dimStart[e] : _dimStart[e]);          // the longest way to go
        var t = way > 0 ? Math.min(1, Math.abs(by) / way) : 1;
        var least = !up && way * (1 - t) >= 0.02 ? 0.02 : 0;     // below 2 % is off: none goes off before the others
        for (e in _dimStart) {
            var from = _dimStart[e], v = up ? from + (1 - from) * t : from * (1 - t);
            m[e] = from < 0.02 ? v : Math.max(least, v);
        }
        return m;
    }
    function lightsAt(by) {              // what the screen shows during a slide: their average
        var m = _slid(by), ids = Object.keys(m);
        return ids.reduce(function (sum, e) { return sum + m[e]; }, 0) / ids.length;
    }
    function slideLights(by) {
        var m = _slid(by), ha = {};      // percentage -> the Home Assistant lights that go there: one call for all of them
        for (var e in m) {
            var pct = _pct(m[e]);
            if (_dimSent[e] === pct) continue;                   // nothing new to tell it
            _dimSent[e] = pct;
            if (isLoad(e)) { setLevel(m[e], e); continue; }
            var h = Ha.get(e);
            if (!h || haDims(h.attributes)) (ha[pct] = ha[pct] || []).push(e);
            else if (pct > 0 !== (h.state === "on")) Ha.callService("light", pct ? "turn_on" : "turn_off", null, e);
        }
        for (var p in ha) setHaLevel(p / 100, ha[p]);
    }
    function setLights(on) {
        var ha = [];                     // while Home Assistant is away it is asked all the same, for its message on the screen
        gestureTargets.forEach(function (e) {
            if (isLoad(e)) setLoad({ on: on }, e);
            else if (!Ha.connected || _targetLevel(e) >= 0) ha.push(e);
        });
        if (ha.length) Ha.callService("light", on ? "turn_on" : "turn_off", null, ha);
    }
    function toggleLights() {
        var e = gestureTargets[0];
        if (gestureTargets.length === 1 && isLoad(e)) toggle(e);   // the bridge asks the load itself: never out of date
        else setLights(!gestureTargets.some(function (e) { return _targetLevel(e) > 0; }));      // any on: all off
    }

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
            var call = function () { Ha.callService(m[1], m[2], null, m[3] || null); };
            if (Ha.unlocks(m[1], m[2])) withPin(((Ha.get(m[3]) || {}).attributes || {}).friendly_name || m[3] || "", call);
            else call();
        }
        console.log("gesture: " + action);
        return true;
    }

    // What a settings file says for `key`, or null. Its last line counts: kiosk.env can be several
    // files put together.
    function _last(text, key) {
        var re = new RegExp("^[ \\t]*" + key + "[ \\t]*=[ \\t]*[\"']?([^\"'\\n#]*)", "gm"), found = null, f;
        while ((f = re.exec(text)) !== null) found = f[1];
        return found;
    }
    // The light entity ids in a comma-separated list, each once. With `gaps` an entry that is none
    // stays as "", so that the others keep their place (LOAD_ENTITIES).
    function _lights(text, gaps) {
        return (text || "").split(",").map(function (x) { x = x.trim(); return /^light\.[a-z0-9_]+$/.test(x) ? x : ""; })
            .filter(function (x, i, all) { return gaps || (x && all.indexOf(x) === i); });
    }
    Component.onCompleted: {
        var env = Ha.readFile("/etc/ha-kiosk/kiosk.env"), g = {}, re = /^\s*(GESTURE_[A-Z0-9_]+)\s*=\s*"?([^"\n#]*)"?/gm, m;
        while ((m = re.exec(env)) !== null) g[m[1]] = m[2].trim();
        if (g.GESTURE_2_TAP === undefined) g.GESTURE_2_TAP = "load.toggle";
        gestures = g;
        var le = /^\s*LOAD_ENTITY\s*=\s*"?([a-z_]+\.[A-Za-z0-9_]+)/m.exec(env);
        loadEntities = _lights(_last(env, "LOAD_ENTITIES"), true);
        loadEntity = le ? le[1] : loadEntities.filter(function (e) { return e; })[0] || "";
        // Home Assistant can set this one ("Lights gestures"): it writes it to overrides.env, where a
        // value wins over kiosk.env. Changing it there restarts the screen.
        var gl = _last(Ha.readFile("/var/lib/ha-kiosk/overrides.env"), "GESTURE_LIGHTS");
        gestureLights = _lights(gl !== null ? gl : _last(env, "GESTURE_LIGHTS")).slice(0, 8);
        var sp = /^\s*ROOM_SPEAKERS\s*=\s*"?([^"\n#]*)/m.exec(env);
        speakers = sp ? sp[1].split(",").map(function (x) { return x.trim(); }).filter(function (x) { return x; }) : [];
        var cc = /^\s*CLIMATE_CONTROLLER\s*=\s*"?(climate\.[A-Za-z0-9_]+)/m.exec(env);
        climateController = cc ? cc[1] : "";
        var ct = /^\s*CLIMATE_THERMOSTATS\s*=\s*"?([^"\n#]*)/m.exec(env);
        climateThermostats = ct ? ct[1].split(",").map(function (x) { return x.trim(); }).filter(function (x) { return x; }) : [];
        Ha.want(JSON.stringify(speakers.concat(climateController)));   // used without being on a dashboard
        Ha.want(JSON.stringify(gestureLights));
        refresh();
        listen();
    }
    // Keep in step with changes made elsewhere (HA, the Brilliant app). After a restart the bus can answer
    // before the load is there, so only 40 answers without one (about 2 minutes) slow this down to once a
    // minute: an always-on load can still be made switchable in Brilliant's settings.
    // While the bridge gets notifications for the load (Panel.told), this timer only runs once a minute.
    Timer { interval: panel.noLoad < 40 && !panel.told.load ? 3000 : 60000; running: true; repeat: true; onTriggered: panel.refresh() }
    // It asks for the other loads too. Where only the panel's own has nothing to switch, they stay at 3 seconds.
    Timer { interval: 3000; running: panel.others.length > 0 && panel.noLoad >= 40 && !panel.told.load; repeat: true; onTriggered: panel.refreshOthers() }
}
