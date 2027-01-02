pragma Singleton
// Home Assistant websocket client: auth, state cache, live updates, service calls.
import QtQuick 2.15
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
    signal callFailed(int id, string message) // a service call was rejected by HA; message is for the screen
    signal callDone(int id)                   // a service call was carried out

    // Qt keeps about 25 KB of every XMLHttpRequest that failed until it is aborted, also after it has
    // ended. So every request goes through one of these two.
    function readUrl(url) {
        var x = new XMLHttpRequest(), text = "";
        try { x.open("GET", url, false); x.send(); if (x.status === 200 || x.status === 0) text = x.responseText; }
        catch (e) {}
        x.abort();
        return text;
    }
    // For onreadystatechange: has the answer come? A failed one is let go once the caller has read it.
    function answered(x) {
        if (x.readyState !== XMLHttpRequest.DONE) return false;
        if (x.status !== 200) Qt.callLater(function () { x.abort(); });
        return true;
    }
    function readFile(path) { return readUrl("file://" + path); }
    // The settings of the panel as they are now: get(KEY) is null where it is not set, on(KEY) is for a switch that
    // is on unless a file says otherwise. From overrides.env (Home Assistant) before kiosk.env, the last line of
    // a file, whole with its spaces, less one pair of quotes around it. Read once for all that are asked for.
    function settings() {
        function parse(text, off) {
            var re = /^([A-Z0-9_]+)=(.*)$/gm, m, found = {};
            while ((m = re.exec(text)) !== null) {
                found[m[1]] = m[2].trim().replace(/^(["'])(.*)\1$/, "$2");
                if (/^["']?(0|off|false|no)\b/i.test(m[2])) off[m[1]] = true;
            }
            return found;
        }
        // In kiosk.env any line that says off counts, as SCREENSAVER_WEATHER always did.
        var off = {}, over = parse(readFile("/var/lib/ha-kiosk/overrides.env"), {}), env = parse(readFile("/etc/ha-kiosk/kiosk.env"), off);
        return {
            get: function (key) { return over[key] !== undefined ? over[key] : env[key] !== undefined ? env[key] : null; },
            on: function (key) { return over[key] !== undefined ? !/^(0|off|false|no)\b/i.test(over[key]) : !off[key]; }
        };
    }
    function setting(key) { return settings().get(key); }
    // Pictures a second of a moving screensaver background where none are set: 30 on a 2nd generation panel (i350),
    // and 15 on a 1st generation one (i.MX6), which gets warmer. ha-kiosk-ui.sh writes which it is.
    readonly property int usualRate: readFile("/run/ha-kiosk/video-decoder").trim() === "v4l2" ? 30 : 15

    function start() {
        if (sock.active) return;
        var env = readFile("/etc/ha-kiosk/kiosk.env");
        var m = env.match(/^\s*HA_URL\s*=\s*"?(https?:\/\/[^\/\s"]+)/m);
        baseUrl = m ? m[1] : "";
        unlockPin = pinIsSet(env);
        token = readFile("/etc/ha-kiosk/token").trim().replace(/[^A-Za-z0-9._-]/g, "");
        console.log("ha: base=" + baseUrl + " token=" + (token ? "yes" : "MISSING"));
        if (baseUrl && token) sock.active = true; else status = "not_configured";
    }

    // ---- The PIN for unlocking (UNLOCK_SECRET_PIN) ----
    // With one set, a call that unlocks goes out only from Panel.withPin(), once the bridge has taken the
    // code. The check is in callService(), so no button or gesture can miss it.
    property bool unlockPin: false
    property bool pinGiven: false
    function pinIsSet(env) {             // the last line counts: kiosk.env can be several files put together
        var re = /^[ \t]*UNLOCK_SECRET_PIN[ \t]*=[ \t]*["']?([^"'\r\n]*)/gm, m, last = "";
        while ((m = re.exec(env)) !== null) last = m[1].trim();
        return last !== "";
    }
    function unlocks(domain, service) {
        return String(domain).toLowerCase() === "lock" && String(service).toLowerCase() !== "lock";
    }

    // ---- Detecting a lost connection ----
    // If Home Assistant's host loses power or the network fails, the socket is not closed, and Qt can keep
    // reporting it as open for many minutes. Any message proves that the connection works. Without one:
    //  * In the background, checked every 30 s: a ping after 1 minute, a reconnect after 2 minutes.
    //  * After a service call: a ping after 3 s, "waiting" after 5 s, a reconnect after 20 s. The ping is
    //    needed because a script can take longer than that to finish.
    //  * When the screen wakes (checkNow): a ping at once, "waiting" after 2 s, a reconnect after 17 s.
    //  * While connecting and signing in: a reconnect after 75 s. No ping, because Home Assistant rejects a
    //    sign-in when it gets any other message first. Qt itself ends an attempt to open the connection
    //    after 60 s, but it does not limit the time for the sign-in.
    // "waiting" shows a banner (main.qml), so a busy Home Assistant has time to reply before we reconnect.
    property bool waiting: false         // a ping was not answered yet
    property int _quietChecks: 0         // background checks since the last message
    property bool _pinged: false         // since the last message, by a service call or a wake
    property bool current: false         // the initial states of this connection have been received
    function _received() {
        _quietChecks = 0; _pinged = false; waiting = false;
        replyTimer.stop();
    }
    function _checkConnection() {
        _quietChecks++;
        if (_quietChecks === 3) send({ type: "ping" });
        else if (_quietChecks === 4) waiting = true;
        else if (_quietChecks >= 5) _timedOut();
    }
    function _expectReply(ms) {
        replyTimer.interval = ms;
        replyTimer.restart();
    }
    function _noReply() {
        if (waiting) return _timedOut();
        if (_pinged) waiting = true;
        else { _pinged = true; send({ type: "ping" }); }
        _expectReply(waiting ? 15000 : 2000);
    }
    // Is the connection still working? Asked only if no message has arrived for a while.
    function checkNow() {
        if (connected && _quietChecks > 0 && !replyTimer.running) _noReply();
    }
    function _timedOut() {
        console.log("ha: no reply, reconnecting");
        _connectionLost();
        sock.active = false;
    }
    // Resets the state of a connection that was closed, failed, or timed out, and schedules a reconnect.
    function _connectionLost() {
        var wasConnected = connected;
        _received();
        connected = false; current = false;
        _pending = {}; _svc = {}; _subs = {};
        nextGroup.stop();
        if (status !== "auth_failed") status = downSince || wasConnected ? "reconnecting" : "connecting";
        if (!downSince) downSince = Date.now();
        reconnect.restart();
    }

    function get(entityId) {
        _used[entityId] = true;
        return states[entityId] || null;
    }
    // May this picture be asked for now? Home Assistant counts asking for the picture of a camera or player that
    // it does not have as a failed sign-in, and can block the panel's address for it (http: ip_ban_enabled).
    // After a restart it is without most of them for a while, and lists them as `restored` until they are back.
    // So: only once it has named the entity on this connection. Any other address may always be asked for.
    function mayAsk(url) {
        var named = /\/api\/[a-z_]+_proxy\/([a-z0-9_]+\.[a-z0-9_]+)/.exec(url);
        return !named || (current && _seen[named[1]] === true && !states[named[1]].attributes.restored);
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
            current = true;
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
    function ringBase(entityId) {
        var s = get(entityId); var n = (s && s.attributes.friendly_name) || "";
        return n.replace(/\s+(Live view|Last recording|Snapshot|Ding|Doorbell|Motion)$/i, "").trim();
    }
    function ring(entityId) {
        var c = _ring[entityId];
        if (c && Date.now() - c.at < 60000) return c;
        var base = ringBase(entityId).toLowerCase(), still = "", stream = "", activity = "";
        if (base) for (var id in states) {
            var a = states[id].attributes || {}, n = String(a.friendly_name || "").toLowerCase();
            // only once it has taken a picture (no timestamp yet: HA's still, with its age, meanwhile)
            if (n === base + " snapshot" && id.indexOf("camera.") === 0 && id !== entityId) { if (a.timestamp) still = id; }
            else if (n === base + " info" && id.indexOf("sensor.") === 0 && a.stream_Source) stream = String(a.stream_Source);
            else if (n === base + " last activity" && id.indexOf("sensor.") === 0) activity = id;
        }
        var host = (/^https?:\/\/([^:\/]+)/.exec(baseUrl) || [])[1];
        if (stream && host) stream = stream.replace(/^(rtsp:\/\/(?:[^@\/]*@)?)[^:\/]+/, "$1" + host);
        else stream = "";
        c = { at: Date.now(), still: still, stream: stream, activity: activity };
        _ring[entityId] = c;
        return c;
    }
    // The entity whose picture is freshest for this camera: ring-mqtt's snapshot camera when there is one.
    function stillEntity(entityId) { return ring(entityId).still || entityId; }
    // When the still was taken (ms), or 0 when unknown: ring-mqtt's snapshot timestamp, else Ring's
    // "Last activity" sensor (HA's Ring still is a frame of that event).
    function stillTime(entityId) {
        var r = ring(entityId);
        var s = r.still ? get(r.still) : null;
        if (s && s.attributes.timestamp) return Number(s.attributes.timestamp) * 1000;
        var act = r.activity ? get(r.activity) : null;
        var t = act ? Date.parse(act.state) : NaN;
        return isNaN(t) ? 0 : t;
    }
    // The same for a still that has just arrived. Only Ring's are old ones.
    function stillTaken(entityId) {
        var r = ring(entityId);
        return r.still || r.stream || r.activity ? stillTime(entityId) : Date.now();
    }
    // "From 4:31 PM", "From yesterday 4:31 PM", "From Mon 4:31 PM"; "" when fresh (under 5 minutes) or unknown.
    // `taken`: of a still that is not Home Assistant's.
    function stillAge(entityId, now, taken) {
        var t = taken || stillTime(entityId);
        if (!t || now - t < 300000) return "";
        var d = new Date(t), today = new Date(now); today.setHours(0, 0, 0, 0);
        var time = Qt.formatTime(d, "h:mm AP");
        if (t >= today.getTime()) return "From " + time;
        if (t >= today.getTime() - 86400000) return "From yesterday " + time;
        if (t >= today.getTime() - 6 * 86400000) return "From " + Qt.formatDate(d, "ddd") + " " + time;
        return "From " + Qt.formatDate(d, "MMM d") + " " + time;
    }

    // Some cameras (e.g. CuboAI) only return a still while their live stream is running.
    // For a camera whose still failed, keep HA's HLS stream alive while it is on screen:
    // ask for the stream once, then fetch only the small playlist (never the video), which
    // resets HA's 30 s idle timer. The panel decodes nothing.
    property var _warm: ({})             // entity -> playlist url ("" while asking)
    // Not a Ring camera: a stream does not bring its still back. It would only run unseen, take the network
    // from the video someone watches, and drain the camera's battery.
    function stillFailed(entityId) {
        if (ring(entityId).stream || entityId in _warm) return;
        _warm[entityId] = ""; keepWarm(entityId);
    }
    function keepWarm(entityId) {
        if (!(entityId in _warm)) return;
        var s = get(entityId);
        if (!s || !((s.attributes.supported_features || 0) & 2)) return;   // no STREAM support
        var url = _warm[entityId];
        if (url) {
            var x = new XMLHttpRequest();
            x.onreadystatechange = function () {
                if (answered(x) && x.status !== 200) _warm[entityId] = "";  // expired: re-ask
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
    // sayOnFail: what the screen says when HA rejects it, instead of HA's own, often technical, words.
    function callService(domain, service, data, entityId, cb, sayOnFail) {
        if (unlockPin && !pinGiven && unlocks(domain, service)) {
            callFailed(-1, "Couldn't do that: unlocking needs the PIN");
            return -1;
        }
        var msg = { type: "call_service", domain: domain, service: service };
        if (data) msg.service_data = data;
        if (entityId) msg.target = typeof entityId === "object" && entityId.length === undefined
                                   ? entityId : { entity_id: entityId };
        if (cb) msg.return_response = true;
        var id = send(msg, cb);
        if (id < 0) callFailed(-1, "Couldn't do that: Not connected to Home Assistant");
        else {
            _svc[id] = { call: domain + "." + service, target: msg.target, data: data, say: sayOnFail || "" };
            if (!replyTimer.running) _expectReply(3000);
        }
        return id;
    }

    // A failed call for the log. Of its data only what was to be played: a lock's holds its code.
    function _described(svc) {
        var played = svc.call === "media_player.play_media" && svc.data ? " (" + svc.data.media_content_id + ")" : "";
        return svc.call + " " + JSON.stringify(svc.target || {}) + played;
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
                var days = [], byDay = {};
                (tw || []).forEach(function (e) {
                    var k = String(e.datetime).slice(0, 10), d = byDay[k];
                    if (!d) { d = byDay[k] = { datetime: e.datetime, condition: e.condition, temperature: e.temperature,
                                                templow: undefined, precipitation_probability: e.precipitation_probability };
                              days.push(d); }
                    if (e.is_daytime === false) d.templow = e.temperature;
                    else { d.temperature = e.temperature; d.condition = e.condition; }
                });
                cb(days);
            });
        });
    }

    function _handle(m) {
        _received();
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
            else if (!m.success) console.log("ha: call failed: " + (svc ? _described(svc) + ": " : "") + JSON.stringify(m.error));
            if (svc && !m.success) callFailed(m.id, svc.say || "Couldn't do that: " + ((m.error && m.error.message) || "Request failed"));
            else if (svc) callDone(m.id);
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
                ha._connectionLost();
            }
        }
    }
    Timer { interval: 30000; running: ha.connected; repeat: true; onTriggered: ha._checkConnection() }
    Timer { id: replyTimer; onTriggered: ha._noReply() }
    Timer { id: signIn; interval: 75000; running: sock.active && !ha.connected; onTriggered: ha._timedOut() }
    Timer { id: nextGroup; interval: 4000; onTriggered: ha._next() }
    Timer {
        id: reconnect
        interval: 5000
        onTriggered: {
            sock.active = false;   // after an error it is closed only now, and that starts this timer again
            stop();                // or it would close the new connection in 5 s, and so on
            sock.active = true;
        }
    }
}
