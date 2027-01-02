// Doorbell and camera pop-up: full-screen still images from a Home Assistant camera.
//
// Opens when a doorbell event entity fires (device_class doorbell, e.g. Ring's event.front_door_ding):
// wakes the screen (also at night), shows that door's camera refreshed every few seconds, and closes
// itself after DOORBELL_SECS. Camera tiles open the same view through Panel.showCamera().
// Live video: H.264 over RTSP plays on the i.MX6 hardware decoder (the same parts Brilliant's own
// UI used). The panel cannot decode H.265, so a camera needs an H.264 stream: CuboAI with its
// "H.264 transcode" option on (found automatically), a pair in CAMERA_LIVE, or what Home Assistant itself
// shows live (CameraLink.qml, which also has the camera's sound and talks back). Others show stills.
// Pinch or double-tap to zoom, drag to pan, double-tap again to reset.
//
// kiosk.env:
//   DOORBELL=1                 0 = no pop-ups (camera tiles still work)
//   DOORBELL_SECS=45           how long the pop-up stays open
//   DOORBELL_MOTION=0          1 = also pop up on camera motion events (device_class motion)
//   DOORBELL_CAMERAS=          explicit pairs, e.g. event.front_door_ding=camera.front_door_live_view,...
//                              (default: found automatically from the entity names)
//   DOORBELL_LOCKS=            doorbell=lock name pairs for the lock button (default: the same name)
//   CAMERA_LOCKS=              camera.x=lock.a+lock.b,... a button for each of these Home Assistant locks
//   CAMERA_POPUP=              binary_sensor.x=camera.y,... pop up when a sensor (e.g. a person) turns on
//   CAMERA_POPUP_PAUSE=120     seconds after a camera's view closed in which its sensors don't open it
//   CAMERA_LIVE=               camera.x=rtsp://host:port/path,... H.264 RTSP streams for live video
//   CAMERA_LIVE_ON=1           0 = stills only
//   CAMERA_TALK=0              1 = a button to hold and talk, for cameras with two-way audio
//   CAMERA_TALK_CAMERAS=       camera.x,... have two-way audio although Home Assistant does not know it
// Ring cameras: with the ring-mqtt add-on (the Brilliant Kiosk integration offers to set it up), stills
// come from its fresh "<Name> Snapshot" camera and live video from its RTSP stream. Without it, HA's
// Ring still is a frame of the last event, so its age is shown ("From yesterday 4:31 PM").
import QtQuick 2.15
import QtMultimedia 5.15
import "."

Rectangle {
    id: db
    color: "#000000"
    visible: active

    property bool active: false
    onActiveChanged: Panel.cameraOpen = active
    property string camera: ""
    property string title: ""
    property string subtitle: ""
    property bool enabled_: true
    property bool motion: false
    property int secs: 45
    property var manual: ({})          // DOORBELL_CAMERAS pairs
    property var lastSeen: ({})         // event entity -> last event timestamp handled
    property var locks: ({})            // CAMERA_LOCKS: camera -> [lock entities]
    property var sensors: ({})          // CAMERA_POPUP: sensor -> camera
    property var sensorWas: ({})        // sensor -> its last state
    property var closedAt: ({})         // camera -> when its view last closed
    property int pause: 120
    property int tick: 0
    property bool frontIsA: true
    property var liveMap: ({})          // CAMERA_LIVE pairs
    property bool liveOn: true
    property string live: ""            // RTSP url while a live stream is open
    // hasVideo stays false for a gst-pipeline source: count it live once frames arrive.
    readonly property bool decoding: live !== "" && video !== null
                                     && video.playbackState === MediaPlayer.PlayingState && video.frameWidth > 0
    // Player and output are made anew for every opening. A reused output keeps the last video's size, so
    // it would count as live before its first frame, and show the uninitialised texture (green).
    readonly property var video: videoLoader.item
    function startVideo() {
        idle = 0; lastPosition = -1;
        videoLoader.active = true;
        video.play(live === link.source ? linkPipeline(live, link.st.width, link.st.height)
                                        : pipeline(live, live === Ha.ring(camera).stream));
    }
    function stopVideo() {
        videoStart.stop(); videoRetry.stop();
        if (video) video.stop();
        videoLoader.active = false;
    }
    Timer { id: videoStart; interval: 50; onTriggered: db.startVideo() }   // the old player is gone by then
    // A battery camera can be too slow to wake up for the first try, and a stream can break off: try again
    // until the view closes. The stills go on meanwhile.
    Timer { id: videoRetry; interval: 2000; onTriggered: if (db.active && db.live) { db.stopVideo(); videoStart.start(); } }
    // Until the camera's first complete picture (a key frame) arrives, the video is empty or green. On a
    // slow network that can take 20 s. The still stays up until a copy of the video shows a real picture;
    // where no copy can be made, for 6 s. For 30 s at most: a view can be as green as an empty picture.
    property bool settled: false
    property double decodingSince: 0
    onDecodingChanged: { settled = false; decodingSince = Date.now(); if (decoding) settleTimer.restart(); else settleTimer.stop(); }
    Timer { id: settleTimer; interval: 250; onTriggered: db.checkPicture() }
    function checkPicture() {
        var checked = video;
        pictureCheck.check(checked, function (ready) {
            if (!decoding || video !== checked) return;
            var ms = Date.now() - decodingSince;
            if (!ready && ms < (ready === false ? 30000 : 6000)) { settleTimer.restart(); return; }
            console.log("doorbell: live picture " + (ready ? "ready" : "not confirmed") + " after " + ms + " ms");
            idle = 0;                    // the wait for this picture is over: it must not count as a stall
            settled = true;
            if (ready) hold();           // the stream can break off before watch() copies one
        });
    }
    readonly property bool playing: decoding && settled && !stalled

    // A stream can stop sending without ending: the last picture would stay, marked LIVE. After 4 s without
    // a new one it is marked with its age instead, and after 10 s (30 s for a camera that still has to wake up) the
    // stream is opened anew.
    property int idle: 0                // seconds without a new picture
    property int lastPosition: -1
    readonly property bool stalled: idle >= 4
    // The last live picture stays up while the stream is opened again: the still can be hours old. A still
    // taken after it takes its place.
    property double heldAt: 0           // ms: when that picture was copied, 0: none yet
    property double stillAt: 0          // ms: when the still on screen was taken
    property int heldSecs: 0
    readonly property bool holding: active && !playing && heldAt > 0 && heldAt >= stillAt
    Timer { interval: 1000; repeat: true; running: db.holding; triggeredOnStart: true
            onTriggered: db.heldSecs = Math.max(0, Math.round((Date.now() - db.heldAt) / 1000)) }
    function hold() { held.scheduleUpdate(); heldAt = Date.now(); }
    function watch() {
        if (playing && idle < 2) hold();
        if (video.position !== lastPosition) { lastPosition = video.position; idle = 0; return; }
        idle++;
        if (idle < (settled ? 10 : 30)) return;
        console.log("doorbell: live video stalled, opening it again");
        if (live === link.source) { idle = 0; link.again(); return; }
        stopVideo(); videoStart.start();
    }
    Timer { interval: 1000; repeat: true; running: db.active && db.live !== "" && db.video !== null; onTriggered: db.watch() }

    // With CAMERA_WIFI_FIRST=1 an i350 listens for Bluetooth devices less while live video is open: that takes
    // most of the Wi-Fi's speed (BluetoothScan in ha-kiosk-bridge.py, which goes back by itself without a call).
    readonly property bool streaming: active && live !== ""
    onStreamingChanged: if (!streaming) streamEnd.restart()
    // Not at once: a call of the timer below can be on its way, and the bridge could answer that one last.
    Timer { id: streamEnd; interval: 1000; onTriggered: db.tellBridge() }
    Timer { interval: 5000; repeat: true; running: db.streaming; triggeredOnStart: true; onTriggered: db.tellBridge() }
    function tellBridge() {
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () { Ha.answered(x); };
        x.open("POST", "http://127.0.0.1:8765/camera"); x.setRequestHeader("X-Kiosk", "1"); x.send(JSON.stringify({ open: streaming }));
    }

    function env(key, dflt) {
        var m = new RegExp("^\\s*" + key + "\\s*=\\s*\"?([^\"\\n]*)", "m").exec(Ha.readFile("/etc/ha-kiosk/kiosk.env"));
        return m ? m[1].trim() : dflt;
    }
    Component.onCompleted: {
        Panel.liveUrl = liveUrl;
        enabled_ = env("DOORBELL", "1") !== "0";
        motion = env("DOORBELL_MOTION", "0") === "1";
        secs = Math.max(10, parseInt(env("DOORBELL_SECS", "45")) || 45);
        var m = {};
        env("DOORBELL_CAMERAS", "").split(",").forEach(function (p) {
            var kv = p.split("="); if (kv.length === 2 && kv[0].trim() && kv[1].trim()) m[kv[0].trim()] = kv[1].trim();
        });
        manual = m;
        lockButton.pairs = lockButton.parsePairs(env("DOORBELL_LOCKS", ""));
        locks = pairsOf("CAMERA_LOCKS", env("CAMERA_LOCKS", ""), /^camera\.[a-z0-9_]+$/, /^lock\.[a-z0-9_]+$/);
        var s = pairsOf("CAMERA_POPUP", env("CAMERA_POPUP", ""), /^(?!event\.)[a-z_]+\.[a-z0-9_]+$/, /^camera\.[a-z0-9_]+$/);
        for (var id in s) s[id] = s[id][0];
        sensors = s;
        var wait = parseInt(env("CAMERA_POPUP_PAUSE", "120"));
        pause = isNaN(wait) ? 120 : Math.max(0, wait);
        Ha.want(JSON.stringify(Object.keys(s)));           // with the first entities, not the last
        rememberSensors();
        liveOn = env("CAMERA_LIVE_ON", "1") !== "0";
        var l = {};
        env("CAMERA_LIVE", "").split(",").forEach(function (p) {
            var i = p.indexOf("="); if (i > 0) l[p.slice(0, i).trim()] = p.slice(i + 1).trim();
        });
        liveMap = l;
    }

    // "a=b+c,d=e" as {a: [b, c], d: [e]}. A pair whose names are not of the right kind is left out.
    function pairsOf(setting, text, left, right) {
        var out = {};
        text.split(",").forEach(function (p) {
            if (!p.trim()) return;
            var kv = p.split("="), key = kv[0].trim();
            var to = kv.length === 2 ? kv[1].split("+").map(function (v) { return v.trim(); }) : [];
            if (left.test(key) && to.length && to.every(function (v) { return right.test(v); })) out[key] = to;
            else console.log("doorbell: " + setting + ": not understood: " + p.trim());
        });
        return out;
    }

    // ---- Sensors that open a camera (CAMERA_POPUP) ----
    function rememberSensors() {
        for (var id in sensors) sensorWas[id] = (Ha.get(id) || {}).state;
    }
    // Only a sensor seen going from off to on counts: not one that is on after a restart or a lost
    // connection. An open view is never replaced (somebody may be about to tap a lock on it), and
    // somebody who stays at the gate does not open it again and again.
    function sensorChanged(id, now) {
        var was = sensorWas[id], state = (Ha.get(id) || {}).state, cam = sensors[id];
        sensorWas[id] = state;
        if (was !== "off" || state !== "on" || active) return;
        var ago = now - closedAt[cam];                     // NaN: not open before
        if (ago >= 0 && ago < pause * 1000) return;
        open(cam, niceName(cam), niceName(id) + " · " + Qt.formatTime(new Date(now), "h:mm AP"), true);
    }

    // An H.264 RTSP stream for this camera, or "" (stills).
    function liveUrl(cam) {
        var url = safeUrl(findLiveUrl(cam));
        if (!url && findLiveUrl(cam)) console.log("doorbell: live address of " + cam + " refused: unexpected characters");
        return url;
    }
    // The address becomes part of a GStreamer pipeline description, where a space or a quote would
    // start something else: only a plain rtsp address is used. Other characters must be %-encoded.
    function safeUrl(url) {
        return /^rtsps?:\/\/[A-Za-z0-9._~:\/?#@$&*+,;=%\[\]-]+$/.test(url) ? url : "";
    }
    function findLiveUrl(cam) {
        if (!liveOn || !cam) return "";
        if (liveMap[cam]) return liveMap[cam];
        var a = (Ha.get(cam) || {}).attributes || {};
        var host = (/^https?:\/\/([^:\/]+)/.exec(Ha.baseUrl) || [])[1];
        if (a.h264_transcode === true && a.rtsp_port && a.uid && host)          // CuboAI
            return "rtsp://" + host + ":" + a.rtsp_port + "/cuboai_h264_" + a.uid;
        return Ha.ring(cam).stream;                                               // Ring via ring-mqtt
    }
    // The panel's hardware H.264 decoder, as ha-kiosk-ui.sh found it before the UI started: "v4l2" on
    // the i350 panels, otherwise the i.MX6 VPU.
    readonly property string decoder: Ha.readFile("/run/ha-kiosk/video-decoder").trim() === "v4l2" ? "v4l2" : "imx"
    // What follows h264parse for each decoder: [as decoded, scaled to 720x720].
    // imx, scaled: resize on the IPU (no CPU) before drawing. Ring's 1080x1080 frames crash the Qt
    // video sink (a width that is not a multiple of 16), so ring-mqtt streams are drawn at 720x720, as
    // RGB: in YUV the sink's first, uninitialised texture flashes green.
    // v4l2: the decoder's frames are in a tiled format (NV12_16L32S) that only v4l2convert (the
    // MediaTek MDP) reads, so the converter always follows; the two share frames as dmabufs, without a
    // copy. NV12 rather than BGRx: reading the converter's buffers is slow, and NV12 is under half the
    // bytes. Ring streams are drawn at 720x720 here too.
    // This decoder stops for good, without an error, when the size of the picture changes, and a Ring camera
    // can change it after its first seconds. So each range of sizes (lines) has a decoder of its own;
    // switchbin starts the one it needs.
    readonly property string v4l2Decoder: {
        var tops = [300, 400, 600, 900, 1200, 4096], from = 1, paths = "";
        for (var i = 0; i < tops.length; i++) {
            paths += " path" + i + "::element=\"v4l2h264dec capture-io-mode=dmabuf\""
                   + " path" + i + "::caps=\"video/x-h264,height=(int)[" + from + "," + tops[i] + "]\"";
            from = tops[i] + 1;
        }
        return "switchbin num-paths=" + tops.length + paths + " ! ";
    }
    readonly property var decoders: ({
        "imx": ["imxvpudec_h264 ! ",
                "imxvpudec_h264 ! imxipuvideotransform ! video/x-raw,width=720,height=720,format=BGRx ! "],
        "v4l2": [v4l2Decoder + "v4l2convert output-io-mode=dmabuf-import ! video/x-raw,format=NV12 ! ",
                 v4l2Decoder + "v4l2convert output-io-mode=dmabuf-import ! video/x-raw,format=NV12,width=720,height=720 ! "]
    })
    // No caps filter between rtspsrc and rtph264depay. With one, GStreamer adds a capsfilter for every pad
    // of rtspsrc, without a lock: when the video and audio pads appear at the same time, the video pad can
    // be linked twice, or not at all. rtph264depay accepts only H.264 video anyway.
    function pipeline(url, scale) {
        return "gst-pipeline: rtspsrc location=" + url + " protocols=tcp latency=200 name=s "
             + "s. ! rtph264depay ! h264parse "
             + "! " + decoders[decoder][scale ? 1 : 0]
             + "qtvideosink sync=false";
    }
    // The same for video that comes through Home Assistant (CameraLink.qml), which has no time stamps: without
    // them position, and so watch(), stands still. A width the video sink cannot take is scaled, as Ring's is.
    function linkPipeline(url, w, h) {
        var chain = decoders[decoder][w % 16 ? 1 : 0], to = Math.min(w, 720) & ~15;
        if (w % 16) chain = chain.replace("width=720,height=720", "width=" + to + ",height=" + Math.round(h * to / w / 2) * 2);
        return "gst-pipeline: tcpclientsrc host=127.0.0.1 port=" + url.split(":")[2] + " do-timestamp=true ! h264parse ! "
             + chain + "qtvideosink sync=false";
    }
    CameraLink { id: link; onSourceChanged: db.linked() }
    function linked() {
        if (!active || !link.video) return;
        stopVideo();
        live = link.tooLarge() ? "" : link.source;
        if (live) { console.log("doorbell: live from Home Assistant, " + link.st.width + "x" + link.st.height); videoStart.start(); }
    }
    function masked(url) { return url.replace(/\/\/([^:@\/]*):[^@\/]*@/, "//$1:***@"); }

    // Which camera belongs to an event entity: explicit pair, else the same name prefix
    // (event.front_door_ding -> camera.front_door_live_view / camera.front_door).
    function cameraFor(ev) {
        if (manual[ev]) return manual[ev];
        var base = ev.replace(/^event\./, "").replace(/_(ding|doorbell|press|ring|motion|person)$/, "");
        var tries = ["camera." + base + "_live_view", "camera." + base, "camera." + base + "_snapshot"];
        for (var i = 0; i < tries.length; i++) if (Ha.get(tries[i])) return tries[i];
        return "";
    }
    function kindOf(ev) {
        var s = Ha.get(ev); var dc = s && s.attributes.device_class;
        if (manual[ev]) return dc === "motion" ? "motion" : "doorbell";
        if (s && s.attributes.doorbell) return "";   // a panel passing on a press that pollRing() sees too
        return dc === "doorbell" ? "doorbell" : (dc === "motion" && motion ? "motion" : "");
    }
    function niceName(e) {
        var s = Ha.get(e); var n = (s && s.attributes.friendly_name) || e;
        return n.replace(/\s+(Ding|Doorbell|Motion|Live view)$/i, "");
    }

    function camUrl() {
        var s = Ha.get(Ha.stillEntity(camera)); var p = s && s.attributes.entity_picture;   // carries an access token
        return p ? Ha.baseUrl + p + (p.indexOf("?") >= 0 ? "&" : "?") + "_=" + tick : "";
    }
    function load() {
        tick++;
        if (tick % 3 === 0) Ha.keepWarm(camera);    // every ~9 s while open
        // Ring's still changes only now and then: loading the same one again takes from the video.
        if (stillAt > 0 && Ha.stillTaken(camera) === stillAt) return;
        var back = frontIsA ? imgB : imgA;
        back.source = camUrl();
    }
    function swapIfReady(img) {
        if (img.status === Image.Error) { console.log("doorbell: image failed for " + camera); Ha.stillFailed(camera); }
        if (img.status === Image.Ready) stillAt = Ha.stillTaken(camera);
        if (img.status === Image.Ready && img !== (frontIsA ? imgA : imgB)) frontIsA = (img === imgA);
    }
    function open(cam, t, sub, wake) {
        Panel.cancelPin();                           // it was for a lock of the view before
        if (active) closedAt[camera] = Date.now();
        camera = cam || ""; title = t; subtitle = sub;
        console.log("doorbell: showing " + cam + " (" + t + ", " + sub + ")");
        imgA.source = ""; imgB.source = ""; frontIsA = false; heldAt = 0; stillAt = 0;
        resetZoom();
        lockButton.reset();
        live = liveUrl(camera);
        stopVideo();
        if (live) { console.log("doorbell: live " + masked(live)); videoStart.start(); }
        active = true;
        link.start(camera, liveOn && !live);
        load();
        closeTimer.interval = secs * 1000; closeTimer.restart();
        if (wake) {                                  // same as a touch: the display manager wakes up
            var x = new XMLHttpRequest();
            x.onreadystatechange = function () { Ha.answered(x); };
            x.open("POST", "http://127.0.0.1:8765/wake"); x.setRequestHeader("X-Kiosk", "1"); x.send("{}");
        }
    }
    function close() {
        Panel.cancelPin();
        if (active) closedAt[camera] = Date.now();
        active = false; link.stop(); closeTimer.stop(); imgA.source = ""; imgB.source = "";
        stopVideo(); live = "";
    }
    function resetZoom() { stage.scale = 1; stage.x = 0; stage.y = 0; }
    function clampPan() {
        var mx = (stage.scale - 1) * db.width / 2, my = (stage.scale - 1) * db.height / 2;
        stage.x = Math.max(-mx, Math.min(mx, stage.x)); stage.y = Math.max(-my, Math.min(my, stage.y));
    }

    function rang(ev, cam, kind, t) {
        if (active && camera === cam) return;
        open(cam, niceName(ev), (kind === "motion" ? "Motion" : "Doorbell") + " · " + Qt.formatTime(new Date(t), "h:mm AP"), true);
    }
    Connections {
        target: Ha
        function onEntityUpdated(id) {
            if (!db.enabled_) return;
            if (db.sensors[id]) { db.sensorChanged(id, Date.now()); return; }
            if (id.indexOf("event.") !== 0) return;
            var kind = db.kindOf(id); if (!kind) return;
            var s = Ha.get(id); if (!s) return;
            var t = Date.parse(s.state);                       // event entities: state = time of the event
            if (isNaN(t) || Date.now() - t > 60000 || db.lastSeen[id] === s.state) return;
            db.lastSeen[id] = s.state;
            var cam = db.cameraFor(id);
            if (cam) { db.rang(id, cam, kind, t); return; }
            // No camera of that name: the Brilliant Kiosk integration knows which one is on the same device.
            Ha.send({ type: "brilliant_kiosk/camera", entity_id: id }, function (r) {
                if (r.success && r.result.camera) db.rang(id, r.result.camera, kind, t);
                else console.log("doorbell: no camera for " + id);
            });
        }
        function onStatesLoaded() { db.rememberSensors(); }
    }
    // Brilliant's own Ring integration (read through the bridge): doorbell presses and alarm mode.
    // The bridge has already woken the screen when a press arrives.
    property int ringSeq: -1
    function cameraForName(n) {
        var base = n.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
        var tries = ["camera." + base + "_live_view", "camera." + base, "camera." + base + "_snapshot"];
        for (var i = 0; i < tries.length; i++) if (Ha.get(tries[i])) return tries[i];
        return "";
    }
    function pollRing() {
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () {
            if (!Ha.answered(x) || x.status !== 200) return;
            var r; try { r = JSON.parse(x.responseText); } catch (e) { return; }
            Panel.ringAlarm = r.alarm;
            if (JSON.stringify(r.security || null) !== JSON.stringify(Panel.security)) Panel.security = r.security || null;
            if (JSON.stringify(r.locks || []) !== JSON.stringify(Panel.locks)) Panel.locks = r.locks || [];
            if (JSON.stringify(r.devices || []) !== JSON.stringify(Panel.ringDevices)) Panel.ringDevices = r.devices || [];
            if (db.ringSeq >= 0 && r.seq !== db.ringSeq && r.doorbell && db.enabled_) {
                var cam = Panel.cameraForName(r.doorbell.name);
                if (!(db.active && db.camera === cam))          // the HA event may have opened it already
                    db.open(cam, r.doorbell.name, "Doorbell · " + Qt.formatTime(new Date(r.doorbell.ts * 1000), "h:mm AP"), false);
                if (!cam) console.log("doorbell: no HA camera found for '" + r.doorbell.name + "'");
            }
            db.ringSeq = r.seq;
        };
        x.open("GET", "http://127.0.0.1:8765/ring"); x.send();
    }
    // The bridge says when its answer has changed (Panel.kindChanged). Only without that: every 1.5 s.
    Timer { interval: 1500; repeat: true; running: !Panel.told.security; triggeredOnStart: true; onTriggered: db.pollRing() }
    Connections { target: Panel; function onKindChanged(kind) { if (kind === "security") db.pollRing(); } }

    Connections {
        target: Panel
        function onPinUsed() { if (db.active) closeTimer.restart(); }
        function onShowCamera(entity, t) { db.open(entity, t || db.niceName(entity), "Camera", false); }
    }

    Timer { id: closeTimer; onTriggered: if (link.held) restart(); else db.close() }
    // Stills keep coming until live video is actually on screen (and again if it stops).
    Timer { interval: 3000; repeat: true; running: db.active && !db.playing; onTriggered: db.load() }

    // Everything that zooms and pans lives in the stage.
    Item {
        id: stage
        width: db.width; height: db.height
        transformOrigin: Item.Center
    // Drawn from its first frame on, behind the cover and the stills: the first picture an output draws
    // after it becomes visible is empty (green), so hiding it until it is ready would only delay that.
    Loader {
        id: videoLoader
        anchors.fill: parent
        active: false
        sourceComponent: Item {
            readonly property int playbackState: player.playbackState
            readonly property int position: player.position
            property bool stopping: false
            readonly property real frameWidth: vout.sourceRect.width
            function play(source) { player.source = source; player.play(); }
            function stop() { stopping = true; player.stop(); player.source = ""; }
            MediaPlayer {
                id: player
                autoLoad: false
                onError: { console.log("doorbell: live video error: " + errorString); videoRetry.restart(); }
                onPlaybackStateChanged: {
                    console.log("doorbell: live state " + playbackState);
                    // A stream that simply ends reports no error.
                    if (playbackState === MediaPlayer.StoppedState && !stopping) videoRetry.restart();
                }
            }
            VideoOutput {
                id: vout
                anchors.fill: parent
                source: player
                fillMode: VideoOutput.PreserveAspectFit
                onSourceRectChanged: console.log("doorbell: live video " + sourceRect.width + "x" + sourceRect.height)
            }
        }
    }
    PictureCheck { id: pictureCheck }
    // Copied on the GPU once a second. It is always drawn, behind the video until it is needed: what is not
    // drawn is not copied.
    ShaderEffectSource {
        id: held
        anchors.fill: parent
        z: db.holding ? 1 : -1
        sourceItem: videoLoader; live: false; hideSource: false
    }
    Rectangle { anchors.fill: parent; color: "#000000"; visible: !db.playing }
    Image {
        id: imgA
        anchors.centerIn: parent; width: parent.width; height: parent.height
        fillMode: Image.PreserveAspectFit; asynchronous: true; cache: false
        sourceSize.width: db.width
        visible: !db.playing && db.frontIsA && status === Image.Ready
        onStatusChanged: db.swapIfReady(imgA)
    }
    Image {
        id: imgB
        anchors.centerIn: parent; width: parent.width; height: parent.height
        fillMode: Image.PreserveAspectFit; asynchronous: true; cache: false
        sourceSize.width: db.width
        visible: !db.playing && !db.frontIsA && status === Image.Ready
        onStatusChanged: db.swapIfReady(imgB)
    }
    }
    Label {
        anchors.centerIn: parent; visible: !db.playing && !db.holding && imgA.status !== Image.Ready && imgB.status !== Image.Ready
        size: 16; color: Theme.textDim; text: db.camera ? "Loading camera…" : "No camera linked to this doorbell"
    }

    // Title bar (solid, no translucent overlay over the moving picture)
    Rectangle {
        anchors { left: parent.left; right: parent.right; top: parent.top }
        height: 76 * Theme.u; color: Theme.card
        Column {
            anchors { left: parent.left; leftMargin: 18 * Theme.u; verticalCenter: parent.verticalCenter }
            Label { size: 20; font.weight: Font.DemiBold; text: db.title }
            Label { size: 14; color: Theme.amber; text: db.subtitle }
        }
        Rectangle {
            anchors { right: parent.right; rightMargin: 12 * Theme.u; verticalCenter: parent.verticalCenter }
            width: 56 * Theme.u; height: width; radius: width / 2
            color: closeArea.pressed ? Theme.cardPressed : Theme.track
            Icon { anchors.centerIn: parent; size: 28; name: "close"; color: Theme.text }
            MouseArea { id: closeArea; anchors.fill: parent; onClicked: db.close() }
        }
    }
    // Age of an old still (solid)
    Rectangle {
        readonly property string age: db.holding ? "Reconnecting… last picture " + db.heldSecs + " s ago"
                                      : db.active && !db.playing ? link.notice || Ha.stillAge(db.camera, db.tick >= 0 ? Date.now() : 0) : ""
        visible: age !== ""
        anchors { left: parent.left; bottom: parent.bottom; margins: 14 * Theme.u }
        width: ageLbl.width + 20 * Theme.u; height: 30 * Theme.u; radius: height / 2; color: Theme.card
        Label { id: ageLbl; anchors.centerIn: parent; size: 13; font.weight: Font.DemiBold; text: parent.age; color: Theme.amber }
    }
    // Live badge (solid)
    Rectangle {
        visible: db.playing
        anchors { left: parent.left; bottom: parent.bottom; margins: 14 * Theme.u }
        width: liveLbl.width + 20 * Theme.u; height: 30 * Theme.u; radius: height / 2; color: "#c62828"
        Label { id: liveLbl; anchors.centerIn: parent; size: 13; font.weight: Font.DemiBold; text: "LIVE"; color: "#ffffff" }
    }
    // Pinch or double-tap to zoom, drag to pan; any touch keeps the view open longer.
    PinchArea {
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom; top: parent.top; topMargin: 76 * Theme.u }
        property real startScale: 1
        onPinchStarted: { startScale = stage.scale; closeTimer.restart() }
        onPinchUpdated: { stage.scale = Math.max(1, Math.min(4, startScale * pinch.scale)); db.clampPan() }
        onPinchFinished: if (stage.scale < 1.05) db.resetZoom()
        MouseArea {
            anchors.fill: parent
            property real px: 0; property real py: 0
            onPressed: { px = mouse.x; py = mouse.y; closeTimer.restart() }
            onPositionChanged: if (stage.scale > 1) {
                stage.x += mouse.x - px; stage.y += mouse.y - py; px = mouse.x; py = mouse.y; db.clampPan()
            }
            onDoubleClicked: {
                if (stage.scale > 1) { db.resetZoom(); return; }
                stage.scale = 2.5;                                   // zoom in on the tapped point
                stage.x = (db.width / 2 - mouse.x) * 1.5; stage.y = (db.height / 2 - mouse.y - 76 * Theme.u) * 1.5;
                db.clampPan();
            }
        }
    }
    Column {
        anchors { right: parent.right; bottom: parent.bottom; margins: 14 * Theme.u }
        spacing: 12 * Theme.u
        Bar {                                        // how loud the camera is
            visible: link.wantSound && link.st.volume !== undefined
            anchors.right: parent.right
            width: Math.min(280 * Theme.u, db.width - 28 * Theme.u)
            fill: Theme.blue
            value: (link.st.volume || 0) / 100
            onDraggingChanged: closeTimer.restart()
            onCommitted: function (v) { link.setVolume(v); }
        }
        CameraButtons { anchors.right: parent.right; camera: link; onUsed: closeTimer.restart() }
        Repeater {
            id: lockButtons
            model: db.active ? db.locks[db.camera] || [] : []
            EntityLockButton {
                anchors.right: parent.right
                entity: modelData; maxWidth: db.width - 28 * Theme.u
                onUsed: { closeTimer.restart(); db.forgetTaps(index); }
            }
        }
        LockButton {
            id: lockButton
            anchors.right: parent.right
            door: db.title; shown: db.active
            onUsed: { closeTimer.restart(); db.forgetTaps(-1); }
        }
    }
    // A first tap on one lock must not be left waiting while another one is used.
    function forgetTaps(but) {
        for (var i = 0; i < lockButtons.count; i++) if (i !== but && lockButtons.itemAt(i)) lockButtons.itemAt(i).confirm = false;
        if (but >= 0) lockButton.confirm = false;
    }
}
