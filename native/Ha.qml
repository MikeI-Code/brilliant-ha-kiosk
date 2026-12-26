pragma Singleton
// Home Assistant websocket client: auth, state cache, live updates, service calls.
import QtQuick 2.15
import "RingStill.mjs" as RingStill
import "WeatherNote.mjs" as WeatherNote
import QtWebSockets 1.1

Item {
    id: ha

    property string baseUrl: ""          // e.g. http://192.168.1.10:8123
    property string token: ""
    property bool connected: false
    property string status: "connecting"   // connecting | connected | reconnecting | auth_failed | not_configured
    property double downSince: 0           // ms when the connection was lost (for the banner)
    property var _svc: ({})                // ids of call_service requests, to report failures
    property var states: ({})            // entity_id -> state object (mutated in place; use signals)
    // Bumped whenever the whole state list is (re)loaded, e.g. after HA restarts: bindings that look
    // entities up by name depend on it, since the in-place updates above notify nothing.
    property int rev: 0
    property var _pending: ({})
    property int _nextId: 1

    signal entityUpdated(string entityId)
    signal statesLoaded()
    signal lovelaceUpdated(string urlPath)   // a dashboard was saved in HA
    signal callFailed(int id, string message) // a service call was rejected by HA

    function readUrl(url) {
        var x = new XMLHttpRequest();
        try { x.open("GET", url, false); x.send(); return (x.status === 200 || x.status === 0) ? x.responseText : ""; }
        catch (e) { return ""; }
    }
    function readFile(path) { return readUrl("file://" + path); }

    // ---- The panel's settings: kiosk.env, and overrides.env (what Home Assistant changed) ----
    // The one reader of the UI. The rules are those of parse_env in ha-kiosk-common.py, which
    // every service reads the same two files with; keep the two in step (tests/test_kiosk_qml_env.py
    // runs this function against that one). A line is KEY=value with no spaces around the "=";
    // blanks around the line and around the value are dropped; one pair of matching quotes around
    // the value is removed; "#" starts a comment only at the start of a line and is an ordinary
    // character inside a value; "export KEY=value" is not a setting; a value with a quote, a
    // backtick, "$", a backslash or a control character in it, or over 1024 characters, drops its
    // line; the last good assignment of a key wins. Lines end at "\n" only.
    function parseEnv(text) {
        // What Python's str.strip() removes (not String.trim(): that one also takes U+FEFF and
        // leaves U+001C to U+001F and U+0085).
        var blanks = /^[\t\n\v\f\r\x1c-\x1f \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\t\n\v\f\r\x1c-\x1f \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+$/g;
        var bad = /[\x22\x27\x60$\\\x00-\x1f\x7f-\x9f\u2028\u2029\ufffd]/;   // BAD_VALUE: " ' ` $ \, control characters, damaged bytes
        var pair = /[\ud800-\udbff][\udc00-\udfff]/g;              // one character, counted once
        var out = {}, lines = String(text).split("\n");
        for (var i = 0; i < lines.length; i++) {
            var line = lines[i].replace(blanks, "");
            if (line === "" || line.charAt(0) === "#") continue;
            var m = /^([A-Z][A-Z0-9_]*)=([\s\S]*)$/.exec(line);
            if (!m) continue;
            var val = m[2].replace(blanks, ""), q = val.charAt(0);
            if (val.length >= 2 && q === val.charAt(val.length - 1) && (q === "\"" || q === "'")) val = val.slice(1, -1);
            if (bad.test(val) || val.replace(pair, "_").length > 1024) continue;
            out[m[1]] = val;
        }
        return out;
    }
    // kiosk.env with overrides.env on top, read afresh at every call: the caller decides when
    // (a setting changed from Home Assistant must not wait for a cache).
    function settings() {
        var out = parseEnv(readFile("/etc/ha-kiosk/kiosk.env")), over = parseEnv(readFile("/var/lib/ha-kiosk/overrides.env"));
        for (var k in over) out[k] = over[k];
        return out;
    }
    // One setting, or dflt where neither file sets it (a setting set to nothing is "").
    function setting(key, dflt) {
        var v = settings()[key];
        return v === undefined ? dflt : v;
    }

    function start() {
        if (sock.active) return;
        // kiosk.env only: where Home Assistant is belongs to the settings file, never to what
        // was set over MQTT.
        var m = /^https?:\/\/[^\/\s"]+/.exec(parseEnv(readFile("/etc/ha-kiosk/kiosk.env")).HA_URL || "");
        baseUrl = m ? m[0] : "";
        token = readFile("/etc/ha-kiosk/token").trim().replace(/[^A-Za-z0-9._-]/g, "");
        console.log("ha: base=" + baseUrl + " token=" + (token ? "yes" : "MISSING"));
        if (baseUrl && token) sock.active = true; else status = "not_configured";
    }

    function get(entityId) {
        _used[entityId] = true;
        return states[entityId] || null;
    }
    // Entities the screens will ask for: every entity id in a layout (as JSON text).
    function want(text) {
        var more = [];
        (text.match(/"[a-z0-9_]+\.[a-z0-9_]+"/g) || []).forEach(function (id) {
            id = id.slice(1, -1);
            _used[id] = true;
            if (_entityId.test(id) && !_asked[id]) more.push(id);
        });
        // The dashboard was changed while the rest is still on its way: not to be waited for.
        if (connected && !loaded && more.length) _subscribe({ include: { entities: more } }, more, false, null);
    }

    // ---- Following Home Assistant's entities ----
    // Every entity is followed, but a panel that asks for all at once cannot keep up while Home
    // Assistant starts, and is cut off (over 1024 messages waiting for 10 s). So:
    //  * subscribe_entities sends an entity in full once, and after that only what changed in it.
    //  * What the screens show comes first, with what is looked up without being on a dashboard: the
    //    sun (Sky.qml), cameras and ring-mqtt's sensors (ring, cameraFor), covers and locks (whether
    //    a button is asked for twice), doorbell events.
    //  * The rest follows in groups, each a few seconds after the last one came, and only once Home
    //    Assistant has started. Until then the states known before the connection was lost stay.
    // A state has entity_id, state and attributes; a change makes a new object, so bindings see it.
    property var _used: ({})             // ids that were asked for, found or not
    property var _asked: ({})            // ids subscribed to by name on this connection
    property var _seen: ({})             // ids Home Assistant has sent on this connection
    property var _subs: ({})             // id of a subscription -> what takes its events
    property var _groups: []             // filters of the groups still to be asked for
    property bool _all: false            // no groups: one subscription for everything
    property bool _starting: false       // Home Assistant is
    property bool loaded: false          // every group has come
    signal allLoaded()
    readonly property var _entityId: /^[a-z0-9]+(_[a-z0-9]+)*\.[a-z0-9]+(_[a-z0-9]+)*$/   // as Home Assistant checks it
    readonly property var _soon: ["sun", "weather", "camera", "event", "cover", "lock", "alarm_control_panel"]
    readonly property var _ringMqtt: ["sensor.*_info", "sensor.*_last_activity"]
    readonly property var _later: [
        { domains: ["light", "fan", "climate", "humidifier", "media_player", "person"] },
        { domains: ["scene", "script", "button", "input_button", "automation"] },
        { domains: ["binary_sensor"] },
        { entity_globs: ["sensor.[a-f]*"] }, { entity_globs: ["sensor.[g-o]*"] }, { entity_globs: ["sensor.[!a-o]*"] },
        { entity_globs: ["switch.[a-f]*"] }, { entity_globs: ["switch.[g-o]*"] }, { entity_globs: ["switch.[!a-o]*"] },
        { domains: ["number"] }, { domains: ["select"] }, { domains: ["text"] }]

    function _first() {
        var ids = Object.keys(_used).filter(function (id) { return _entityId.test(id); });
        _subscribe({ include: { domains: _soon, entity_globs: _ringMqtt, entities: ids } }, ids, true, function () {
            ids.forEach(function (id) { if (!_seen[id]) delete states[id]; });   // gone meanwhile
            _ring = ({});
            rev++;
            statesLoaded();
            var not = { domains: _soon.slice(), entities: ids };
            _groups = _all ? [] : _later.map(function (g) {
                not.domains = not.domains.concat(g.domains || g.entity_globs[0].split(".")[0]);
                return { include: g, exclude: { entities: ids } };
            });
            if (!_all) _groups.push({ exclude: not });                           // whatever else there is
            _whenStarted(false);
        });
    }
    // Go on with the groups once Home Assistant has started, and a while later where it was still
    // starting: that is when most of its entities come.
    function _whenStarted(waited) {
        send({ type: "get_config" }, function (r) {
            var started = !r.success || r.result.state === "RUNNING";
            nextGroup.interval = started ? (waited ? 20000 : 4000) : 10000;
            _starting = !started;
            nextGroup.restart();
        });
    }
    function _next() {
        if (_starting) return _whenStarted(true);
        nextGroup.interval = 4000;
        if (_groups.length) return _subscribe(_groups.shift(), [], false, function () { nextGroup.restart(); });
        for (var id in states) if (!_seen[id]) { delete states[id]; entityUpdated(id); }
        loaded = true;
        _ring = ({});
        rev++;
        console.log("ha: all " + Object.keys(states).length + " entities loaded");
        allLoaded();
    }
    // Follow the entities of a filter (Home Assistant's include/exclude); ids: those it names.
    // cb() is called when their states have come; quiet: they are not reported one by one.
    function _subscribe(filter, ids, quiet, cb) {
        filter.type = "subscribe_entities";
        ids.forEach(function (id) { _asked[id] = true; });
        var sub = send(filter, function (r) {
            if (r.success) return;
            // Not taken: follow everything at once rather than leave something out.
            console.log("ha: entities not followed: " + JSON.stringify(r.error));
            delete _subs[sub];
            if (!_all) { _all = true; _groups = []; _subscribe({}, [], quiet, cb); }
        });
        _subs[sub] = function (event) {
            _take(event, quiet);
            quiet = false;
            if (cb) { var done = cb; cb = null; done(); }
        };
    }
    // One event of subscribe_entities: a = entities in full, c = what changed ("+") or went ("-"),
    // r = entities that are gone; s = state, a = attributes.
    function _take(event, quiet) {
        var id, ids = [];
        for (id in event.a || {}) {
            states[id] = { entity_id: id, state: event.a[id].s, attributes: event.a[id].a || {} };
            _seen[id] = true;
            ids.push(id);
        }
        for (id in event.c || {}) {
            var old = states[id], plus = event.c[id]["+"] || {}, minus = event.c[id]["-"] || {};
            if (!old) continue;
            var attributes = Object.assign({}, old.attributes, plus.a);
            (minus.a || []).forEach(function (name) { delete attributes[name]; });
            states[id] = { entity_id: id, state: plus.s === undefined ? old.state : plus.s, attributes: attributes };
            ids.push(id);
        }
        (event.r || []).forEach(function (gone) { delete states[gone]; delete _seen[gone]; ids.push(gone); });
        if (!quiet) ids.forEach(function (changed) { entityUpdated(changed); });
    }

    // ---- Ring cameras through the ring-mqtt add-on (set up by the Brilliant Kiosk integration) ----
    // HA's own Ring camera only serves a frame of the last recorded event. ring-mqtt adds, per camera,
    // "<Name> Snapshot" (a camera taking fresh stills) and "<Name> Info" (whose stream_Source is an
    // RTSP live stream). Matched by name; the stream host is rewritten to HA's host, since ring-mqtt
    // names its internal add-on hostname.
    property var _ring: ({})             // camera entity -> { at, still, stream, base }
    function ring(entityId) {
        var c = _ring[entityId];
        if (c && Date.now() - c.at < 60000) return c;
        var found = RingStill.ring(states, entityId), stream = found.stream;
        var host = (/^https?:\/\/([^:\/]+)/.exec(baseUrl) || [])[1];
        if (stream && host) stream = stream.replace(/^(rtsp:\/\/(?:[^@\/]*@)?)[^:\/]+/, "$1" + host);
        else stream = "";
        c = { at: Date.now(), still: found.still, stream: stream, activity: found.activity };
        _ring[entityId] = c;
        return c;
    }
    // The entity whose picture is freshest for this camera: ring-mqtt's snapshot camera when there is one.
    function stillEntity(entityId) { return ring(entityId).still || entityId; }
    // "From 4:31 PM", "From yesterday 4:31 PM", "From Mon 4:31 PM"; "" when fresh (under 5 minutes) or unknown.
    function stillAge(entityId, now) { return RingStill.age(states, ring(entityId), now); }

    // Some cameras (e.g. CuboAI) only return a still while their live stream is running.
    // For a camera whose still failed, keep HA's HLS stream alive while it is on screen:
    // ask for the stream once, then fetch only the small playlist (never the video), which
    // resets HA's 30 s idle timer. The panel decodes nothing.
    property var _warm: ({})             // entity -> playlist url ("" while asking)
    function stillFailed(entityId) { if (!(entityId in _warm)) { _warm[entityId] = ""; keepWarm(entityId); } }
    function keepWarm(entityId) {
        if (!(entityId in _warm)) return;
        var s = get(entityId);
        if (!s || !((s.attributes.supported_features || 0) & 2)) return;   // no STREAM support
        var url = _warm[entityId];
        if (url) {
            var x = new XMLHttpRequest();
            x.onreadystatechange = function () {
                if (x.readyState === XMLHttpRequest.DONE && x.status !== 200) _warm[entityId] = "";  // expired: re-ask
            };
            x.open("GET", baseUrl + url); x.send();
            return;
        }
        send({ type: "camera/stream", entity_id: entityId, format: "hls" }, function (r) {
            if (r.success && r.result && r.result.url) _warm[entityId] = r.result.url;
            else console.log("ha: no stream for " + entityId + ": " + JSON.stringify(r.error));
        });
    }

    function send(msg, cb) {
        if (sock.status !== WebSocket.Open) return -1;
        msg.id = _nextId++;
        if (cb) _pending[msg.id] = cb;
        sock.sendTextMessage(JSON.stringify(msg));
        return msg.id;
    }

    // entityId: an entity id, a list of them, or a whole target ({area_id: "kitchen"}).
    function callService(domain, service, data, entityId, cb) {
        var msg = { type: "call_service", domain: domain, service: service };
        if (data) msg.service_data = data;
        if (entityId) msg.target = typeof entityId === "object" && entityId.length === undefined
                                   ? entityId : { entity_id: entityId };
        if (cb) msg.return_response = true;
        var id = send(msg, cb);
        if (id < 0) callFailed(-1, "Not connected to Home Assistant");
        else _svc[id] = true;
        return id;
    }

    // Background forecast fetch: no "Couldn't do that" toast on failure. cb(list) gets [] on failure.
    // type "daily" falls back to "twice_daily" (e.g. NWS), merged into one entry per day with
    // temperature = daytime high and templow = night low.
    function getForecast(entityId, type, cb) {
        if (!entityId) return cb([]);    // no weather entity (yet): HA logs an error for an empty target
        function req(t, done) {
            var id = send({ type: "call_service", domain: "weather", service: "get_forecasts",
                            service_data: { type: t }, target: { entity_id: entityId }, return_response: true },
                          function (r) {
                              var f = r.success && r.result && r.result.response && r.result.response[entityId];
                              done(f ? f.forecast || [] : null);
                          });
            if (id < 0) done(null);
        }
        req(type, function (list) {
            if (list || type !== "daily") return cb(list || []);
            req("twice_daily", function (tw) {
                cb(WeatherNote.byDay(tw || []));
            });
        });
    }

    function _handle(m) {
        if (m.type === "auth_required") {
            sock.sendTextMessage(JSON.stringify({ type: "auth", access_token: token }));
        } else if (m.type === "auth_ok") {
            connected = true; status = "connected"; downSince = 0;
            console.log("ha: connected, HA " + m.ha_version);
            // Waiting messages may come together, as a list (sock below).
            send({ type: "supported_features", features: { coalesce_messages: 1 } });
            _seen = {}; _asked = {}; _groups = []; _all = false; _starting = false; loaded = false;
            _first();
            send({ type: "subscribe_events", event_type: "lovelace_updated" }, function (r) {
                if (!r.success) console.log("ha: no live layout updates (token user must be an admin)");
            });
        } else if (m.type === "auth_invalid") {
            console.log("ha: auth invalid: " + m.message);
            status = "auth_failed";
        } else if (m.type === "event" && _subs[m.id]) {
            _subs[m.id](m.event);
        } else if (m.type === "event" && m.event && m.event.event_type === "lovelace_updated") {
            lovelaceUpdated((m.event.data && m.event.data.url_path) || "");
        } else if (m.type === "result") {
            var cb = _pending[m.id];
            var svc = _svc[m.id]; delete _svc[m.id];
            if (cb) { delete _pending[m.id]; cb(m); }
            else if (!m.success) console.log("ha: call failed: " + JSON.stringify(m.error));
            if (svc && !m.success) callFailed(m.id, (m.error && m.error.message) || "Request failed");
        }
    }

    WebSocket {
        id: sock
        active: false
        url: ha.baseUrl.replace(/^http/, "ws") + "/api/websocket"
        onTextMessageReceived: function (message) {
            var m = JSON.parse(message);
            if (Array.isArray(m)) m.forEach(ha._handle); else ha._handle(m);
        }
        onStatusChanged: {
            if (status === WebSocket.Error || status === WebSocket.Closed) {
                if (ha.connected || status === WebSocket.Error)
                    console.log("ha: socket " + (status === WebSocket.Error ? "error: " + errorString : "closed"));
                ha.connected = false;
                ha._pending = {}; ha._svc = {}; ha._subs = {};
                nextGroup.stop();
                if (ha.status !== "auth_failed") ha.status = ha.downSince ? "reconnecting" : "connecting";
                if (!ha.downSince) ha.downSince = Date.now();
                reconnect.restart();
            }
        }
    }
    Timer { id: nextGroup; interval: 4000; onTriggered: ha._next() }
    Timer { id: reconnect; interval: 5000; onTriggered: { sock.active = false; sock.active = true; } }
}
