// The open camera's live video, sound, and talking back, over Home Assistant's WebRTC (ha-kiosk-camera.py, which
// the bridge runs while a view needs it). Doorbell.qml plays the video and CameraButtons.qml shows the buttons.
// It works for every camera that Home Assistant itself can show live. A camera whose stream the panel plays from
// its address (ring-mqtt, CuboAI, CAMERA_LIVE) only connects here once its sound or the microphone is asked for.
import QtQuick 2.15
import "."

Item {
    id: link
    property string camera: ""
    property bool video: false                         // show its video too
    property bool webrtc: false                        // Home Assistant offers WebRTC for it,
    property bool direct: false                        // from its own integration, not from go2rtc
    property bool twoWay: false                        // and can send sound to it
    property bool speaker: false                       // the Brilliant Kiosk integration can, through its speaker
    property string cubo: ""                           // a CuboAI camera's device id: its own integration can
    property bool mayTalk: false                       // CAMERA_TALK, ALLOW_MIC and SECURITY_ACCESS of this panel

    property int opening: 0                            // counts the views: an answer for an older one is dropped
    property int view: 0                               // the program's number at the bridge, 0: none runs
    property bool starting: false
    property var st: ({})                              // what the program says (View.state there)
    property bool wantSound: false
    property bool held: false                          // the talk button is
    property int press: 0                              // counts them: the requests of two can change places

    readonly property string source: view && st.port ? "tcp://127.0.0.1:" + st.port : ""
    readonly property bool talking: !!st.talking
    readonly property bool canTalk: mayTalk && (view && st.state === "live" ? !!st.talk : twoWay || speaker || cubo !== "")
    readonly property bool canHear: webrtc && !(view && st.state === "live" && !st.sound && !soundWait.running)
    readonly property string notice: !video ? "" : st.error === "no_h264" ? "No live video: the camera sends no H.264"
                                     : tooLarge() ? "No live video: " + st.width + "×" + st.height + " is too large" : ""
    // What the first generation's decoder takes.
    function tooLarge() {
        return Ha.readFile("/run/ha-kiosk/video-decoder").trim() !== "v4l2" && (st.width > 1920 || st.height > 1456);
    }

    function start(cam, wantVideo) {
        stop();
        camera = cam; video = wantVideo;
        if (!cam) return;
        var a = (Ha.get(cam) || {}).attributes || {}, baby = a.uid && a.device_id && a.rtsp_port ? a.device_id : "";
        var mine = ++opening, left = baby ? 4 : 3;
        function known(what) {
            if (mine !== opening) return;
            for (var k in what) link[k] = what[k];
            if (--left === 0 && video && webrtc) open();
        }
        Ha.send({ type: "camera/capabilities", entity_id: cam }, function (r) {
            var types = (r.success && r.result.frontend_stream_types) || [];
            known({ webrtc: types.indexOf("web_rtc") >= 0, direct: types.indexOf("hls") < 0,
                    twoWay: twoWay || !!(r.success && r.result.two_way_audio) });
        });
        // An error where that integration is not there, or older.
        Ha.send({ type: "brilliant_kiosk/camera", entity_id: cam }, function (r) {
            known({ speaker: !!(r.success && r.result.speaker) });
        });
        // Asked about a camera that is not there, an integration that can talk says so; an older one doesn't know
        // the question. Nothing is opened.
        if (baby) Ha.send({ type: "cuboai/talk", device_id: "", sample_rate: 16000, dry_run: true }, function (r) {
            known({ cubo: !r.success && r.error && r.error.code === "not_found" ? baby : "" });
        });
        call("POST", "/view", { ask: cam }, function (a) {
            known(a ? { mayTalk: a.talk, twoWay: twoWay || a.two_way } : {});
        });
    }
    function stop() {
        opening++;
        retry.stop();
        if (view) call("POST", "/view", { id: view, open: false });
        view = 0; starting = false; st = {};
        webrtc = direct = twoWay = speaker = mayTalk = wantSound = held = false; cubo = "";
    }

    function call(method, path, what, cb) {
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () {
            if (!Ha.answered(x)) return;
            var a = null;
            if (x.status === 200) try { a = JSON.parse(x.responseText); } catch (e) {}
            if (cb) cb(a);
        };
        x.open(method, "http://127.0.0.1:8765" + path);
        x.setRequestHeader("X-Kiosk", "1");
        x.send(what ? JSON.stringify(what) : undefined);
    }
    function open() {
        if (view || starting) return;
        starting = true;
        var mine = opening;
        call("POST", "/view", { open: true, camera: camera, video: video, native: direct, two_way: twoWay,
                                speaker: speaker, cubo: cubo },
             function (a) {
            if (mine !== opening) {                    // closed meanwhile
                if (a && a.id) call("POST", "/view", { id: a.id, open: false });
                return;
            }
            starting = false;
            if (!a || !a.id) { retry.restart(); return; }
            st = {}; view = a.id;
            follow(view, -1);
            if (held) order({ talk: true, press: press });
        });
    }
    function follow(id, seq) {
        call("GET", "/view?id=" + id + "&after=" + seq, null, function (a) {
            if (id !== view) return;
            if (!a || a.state === "ended") { ended(); return; }
            if (a.seq !== seq) changed(a);
            if (id === view) follow(id, a.seq);
        });
    }
    function changed(now) {
        var was = st;
        st = now;
        if (now.state === "live" && was.state !== "live") soundWait.restart();
        if (now.sound && !!now.on !== wantSound) order({ sound: wantSound });
        // A press that came before the camera was there.
        if (held && now.talk && !was.talk && !now.talking) order({ talk: true, press: press });
        // Talking through the integration goes on without the connection, so nothing is opened anew under it.
        if (now.state === "failed" && now.error === "lost" && !held) retry.restart();
    }
    function ended() {
        view = 0; st = {};
        if (video || wantSound || held) retry.restart();
    }
    // A battery camera can be too slow to wake up for the first try, and a connection can break off.
    Timer { id: retry; interval: 5000; onTriggered: link.again() }
    function again() {
        if (view) call("POST", "/view", { id: view, open: false });
        view = 0; st = {};
        open();
    }
    Timer { id: soundWait; interval: 5000 }            // the sound can come after the picture

    function order(what) {
        what.id = view;
        call("POST", "/view", what);
    }
    function setVolume(v) {
        order({ volume: Math.round(v * 100) });
    }
    function listen(on) {
        wantSound = on;
        if (view) order({ sound: on }); else if (on) open();
    }
    // After the first press the camera's sound comes on: an answer is expected.
    function talk(on) {
        if (on) { press++; wantSound = wantSound || webrtc; }
        held = on;
        if (!view) { if (on) open(); return; }
        if (on && st.sound && !st.on) order({ sound: true });
        order({ talk: on, press: press });
    }
}
