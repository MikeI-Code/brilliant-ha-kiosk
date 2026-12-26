// Native Home Assistant panel UI for the Brilliant control (Qt Quick, no browser).
// Run: QML_XHR_ALLOW_FILE_READ=1 qmlscene /etc/ha-kiosk/native/main.qml
// Reads: /etc/ha-kiosk/kiosk.env (HA_URL), /etc/ha-kiosk/token, ./layout.json,
//        /run/ha-kiosk-display/state and night (from ha-kiosk-display.sh).
import QtQuick 2.15
import QtQuick.Window 2.15
import "."
import "LovelaceLayout.mjs" as LovelaceLayout

Window {
    id: win
    visible: true
    visibility: Window.FullScreen
    color: Theme.bg

    property var layout: ({ pages: [] })
    property int current: 0
    property string displayState: "awake"

    // Opt-in Capture screen (KIOSK_CAPTURE=1, ha-kiosk-capture on 127.0.0.1:10721). Appended as a
    // synthetic last tab; win.layout.pages itself is left untouched for other code.
    property bool captureEnabled: false
    // CAPTURE_HIDE_TAB=1: no such tab. Its page is never made and the service never asked for its state;
    // live view goes on, as it needs neither. Changing it in Home Assistant restarts the UI.
    readonly property bool captureTabWanted: Ha.setting("CAPTURE_HIDE_TAB", "0") !== "1"
    readonly property string captureApi: "http://127.0.0.1:10721"
    // Security tab: appears by itself when Brilliant reports Ring/Schlage devices (SECURITY_TAB=0 hides it).
    // Latched once shown so the tab bar doesn't rebuild if a poll misses.
    property bool securityEnabled: false
    // kiosk.env only: no Home Assistant entity sets it, and overrides.env holds only what they set.
    readonly property bool securityAllowed: !/^(0|off|false|no)\b/i.test(Ha.parseEnv(Ha.readFile("/etc/ha-kiosk/kiosk.env")).SECURITY_TAB || "")
    // SECURITY_HIDE_TAB=1, from Home Assistant: no such tab either, and its page is never made. The alarm's
    // state on Home and the doorbell do not need it. Changing it there restarts the UI.
    readonly property bool securityTabWanted: Ha.setting("SECURITY_HIDE_TAB", "0") !== "1"
    Connections { target: Panel; function onHasSecurityChanged() { if (Panel.hasSecurity && win.securityAllowed && win.securityTabWanted) win.securityEnabled = true; } }
    readonly property int securityIndex: securityEnabled ? (layout.pages || []).length : -1
    readonly property var allPages: (layout.pages || [])
        .concat(securityEnabled ? [{ type: "security", title: "Security", icon: "shield-home" }] : [])
        .concat(captureEnabled ? [{ type: "capture", title: "Capture", icon: "microphone" }] : [])
    readonly property int captureIndex: captureEnabled ? (layout.pages || []).length + (securityEnabled ? 1 : 0) : -1
    Connections { target: Panel; function onShowSecurity() { if (win.securityIndex >= 0) win.current = win.securityIndex; } }
    property double captureProbeStart: 0
    function captureStatus(cb) {
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () {
            if (x.readyState !== XMLHttpRequest.DONE) return;
            var s = null;
            if (x.status === 200) { try { s = JSON.parse(x.responseText); } catch (e) {} }
            cb(s);
        };
        x.open("GET", captureApi + "/status");
        x.send();
    }
    // Startup discovery: retry every 10 s until the service answers or 2 minutes pass.
    Timer {
        id: captureProbe; interval: 10000; repeat: true; triggeredOnStart: true
        onTriggered: {
            if (Date.now() - win.captureProbeStart > 120000) { stop(); return; }
            win.captureStatus(function (s) {
                if (!s) return;
                captureProbe.stop();
                if (s.enabled) { win.captureEnabled = true; console.log("native: capture enabled" + (s.video ? " (video)" : "")); }
            });
        }
    }
    // HA-started recording while awake: bring the Capture tab forward (the page itself polls only
    // while on screen, so this light 3 s check runs only while awake and on another tab).
    Timer {
        interval: 3000; repeat: true
        running: win.captureEnabled && win.displayState === "awake" && win.current !== win.captureIndex
        onTriggered: win.captureStatus(function (s) {
            if (!s || s.state !== "recording" || s.source !== "ha") return;
            win.current = win.captureIndex; idleHome.restart();
        })
    }

    // Live view of this panel's camera for Home Assistant (CAPTURE_LIVE_VIEW=1; the UI must be
    // restarted when that changes, which Home Assistant's "Camera live view" switch does: it
    // writes the setting to overrides.env, where a value wins over kiosk.env, as it does for
    // the service). ha-kiosk-capture writes "<state> <ends> <blocked_until> <viewers>"
    // to /run/ha-kiosk-capture/live. The bar further down is shown for "starting", "live" and
    // "stuck" (the camera did not stop) on every tab and above every overlay. The service starts
    // the camera only after this UI has told it that the bar is up on a screen the display service
    // reports as awake (POST /live/seen, once a second), and stops it within 3 s of the last one.
    readonly property bool liveEnabled: Ha.setting("CAPTURE_LIVE_VIEW", "0") === "1"
    property string liveState: ""
    property bool liveSound: false           // the viewing has the microphone too
    property double liveEnds: 0              // epoch seconds: when the time limit ends the viewing
    property double liveNow: 0               // ms, set at every read of the file
    property double liveSeenAt: 0
    property double liveStopAt: 0            // ms: Stop was tapped and the camera is not yet off
    property double liveStopSent: 0
    property double liveStoppedAt: 0
    readonly property bool liveOn: liveState === "starting" || liveState === "live" || liveState === "stuck"
    function liveCall(path) {
        var x = new XMLHttpRequest();
        x.open("POST", captureApi + path); x.setRequestHeader("X-Kiosk-Live", "1"); x.send("");
    }
    Timer {
        // Also mid-swipe, unlike the other file reads: the bar and its confirmation must not wait for a finger.
        interval: 500; repeat: true; running: win.liveEnabled; triggeredOnStart: true
        onTriggered: {
            var p = Ha.readFile("/run/ha-kiosk-capture/live").trim().split(" ");
            win.liveState = p[0] || ""; win.liveEnds = parseFloat(p[1]) || 0; win.liveSound = p[4] === "sound"; win.liveNow = Date.now();
            var announced = win.liveState === "starting" || win.liveState === "live";
            if (announced && win.displayState === "awake" && win.liveNow - win.liveSeenAt >= 1000) {
                win.liveSeenAt = win.liveNow; win.liveCall("/live/seen");
            }
            if (!announced) win.liveSeenAt = 0;                   // the next viewing confirms at once
            if (win.liveStopAt > 0) {
                if (!win.liveOn) { win.liveStoppedAt = win.liveNow; win.liveStopAt = 0; }
                else if (win.liveNow - win.liveStopSent >= 1000) {   // Stop is one request: say it again until it took
                    win.liveStopSent = win.liveNow; win.liveCall("/live/block");
                }
            }
        }
    }

    // Layout source: the HA dashboard named by LAYOUT_DASHBOARD in kiosk.env (edited in HA's UI),
    // cached in /var/lib/ha-kiosk for offline boots; otherwise ./layout.json.
    property string layoutDashboard: ""
    property string layoutJson: ""
    readonly property string cachePath: "/var/lib/ha-kiosk/layout-cache.json"

    function setLayout(txt, from) {
        if (!txt || txt === layoutJson) return false;
        try { var l = JSON.parse(txt); } catch (e) { console.log("native: bad layout from " + from + ": " + e); return false; }
        if (!l.pages || l.pages.length === 0) return false;
        Ha.want(txt);                    // before what shows them is made
        layoutJson = txt; layout = l;
        if (current >= l.pages.length + (captureEnabled ? 1 : 0)) current = 0;
        console.log("native: layout from " + from + ", " + l.pages.length + " pages");
        return true;
    }
    property bool layoutUnnamed: false
    function fetchLayout() {
        if (!layoutDashboard) return;
        Ha.send({ type: "lovelace/config", url_path: layoutDashboard }, function (r) {
            if (!r.success) { console.log("native: dashboard '" + layoutDashboard + "': " + JSON.stringify(r.error)); return; }
            var unnamed = false;
            var l = LovelaceLayout.convert(r.result, function (e) {
                var s = Ha.get(e); if (!s) unnamed = true;
                return (s && s.attributes.friendly_name) || e; });
            layoutUnnamed = unnamed;
            if (setLayout(JSON.stringify(l), "HA dashboard '" + layoutDashboard + "'")) {
                var x = new XMLHttpRequest();   // cache it (needs QML_XHR_ALLOW_FILE_WRITE=1)
                try { x.open("PUT", "file://" + cachePath); x.send(layoutJson); } catch (e) { console.log("native: cache write failed: " + e); }
            }
        });
    }
    Connections {
        target: Ha
        function onStatesLoaded() { win.fetchLayout(); }
        // Something new on the dashboard may have been put there before its name was known here.
        function onAllLoaded() { if (win.layoutUnnamed) win.fetchLayout(); }
        function onLovelaceUpdated(p) { if (p === win.layoutDashboard) win.fetchLayout(); }
    }

    // The theme chosen in Home Assistant, read again every few seconds: a change shows without a restart.
    function readTheme(conf) {
        var theme = conf.UI_THEME || "default", custom = conf.UI_STYLE || "";
        if (Theme.theme !== theme) Theme.theme = theme;
        if (Theme.custom !== custom) Theme.custom = custom;
    }

    Component.onCompleted: {
        readTheme(Ha.settings());
        Theme.u = Math.max(1, Math.min(width, height) / 360);
        // kiosk.env only, as SECURITY_TAB above.
        var m = /^[A-Za-z0-9_-]+/.exec(Ha.parseEnv(Ha.readFile("/etc/ha-kiosk/kiosk.env")).LAYOUT_DASHBOARD || "");
        layoutDashboard = m ? m[0] : "";
        if (!(layoutDashboard && setLayout(Ha.readFile(cachePath), "cache")))
            setLayout(Ha.readUrl(Qt.resolvedUrl("layout.json")), "layout.json");
        console.log("native: u=" + Theme.u + (layoutDashboard ? ", layout dashboard: " + layoutDashboard : ""));
        Ha.start();
        if (captureTabWanted) { captureProbeStart = Date.now(); captureProbe.start(); }
    }

    // Declared here, not next to what uses them: everything drawn is inside the scene item below.
    property double now: Date.now()
    // TAB_LABELS: auto (names hidden at TEXT_SCALE 1.25 and up, icons only), on, off.
    property string tabLabelsMode: "auto"
    readonly property bool tabLabels: tabLabelsMode === "on" || (tabLabelsMode === "auto" && Theme.textScale < 1.25)
    // After waking from night/dim, go back to Home.
    onCurrentChanged: if (pages.currentIndex !== current) pages.currentIndex = current
    property string _prevDisplay: "awake"
    // The photos are up behind a dark screen: ha-kiosk-display.sh lights them when someone moves.
    // A tap opens the controls instead, so it takes them away before the screen lights.
    property bool covered: false
    property bool tapped: false
    onDisplayStateChanged: {
        if (displayState === "asleep" || displayState === "photos") { current = 0; Panel.goHome(); }
        else if (displayState === "awake" && _prevDisplay !== "awake") wakeFx.restart();
        if (displayState !== "asleep") { covered = false; tapped = false; }
        _prevDisplay = displayState;
    }

    // Red night tint (NIGHT_TINT=1, off by default; "Night red tint" on the panel's device in HA).
    // While it is night (ha-kiosk-display.sh keeps /run/ha-kiosk-display/night: its clock, or the
    // Home Assistant entity of NIGHT_SOURCE=entity) everything this window draws goes through one
    // colour matrix: (1 - s) of the pixel as it is, plus s of its brightness (Rec. 601) as red
    // alone, with s = NIGHT_TINT_STRENGTH / 100 (10-100, default 100 = red only). Brightness, not
    // the red channel: blue and green things stay readable, and white stays the brightest.
    // Off, the layer is disabled and the scene item is drawn straight to the window as before:
    // no texture, no second pass.
    property bool nightTint: false
    property real nightTintStrength: 1
    property bool night: false
    readonly property bool tintOn: nightTint && night
    readonly property matrix4x4 tintMatrix: Qt.matrix4x4(
        1 - nightTintStrength + 0.299 * nightTintStrength, 0.587 * nightTintStrength, 0.114 * nightTintStrength, 0,
        0, 1 - nightTintStrength, 0, 0,
        0, 0, 1 - nightTintStrength, 0,
        0, 0, 0, 1)

    // Everything drawn: pages, tab bar, pop-ups, screensaver and the "Camera live" bar.
    Item {
        id: scene
        anchors.fill: parent
        layer.enabled: win.tintOn
        layer.effect: ShaderEffect {
            property matrix4x4 tint: win.tintMatrix
            fragmentShader: "varying highp vec2 qt_TexCoord0;"
                + "uniform sampler2D source;"
                + "uniform lowp float qt_Opacity;"
                + "uniform mediump mat4 tint;"
                + "void main() { gl_FragColor = (tint * texture2D(source, qt_TexCoord0)) * qt_Opacity; }"
        }
        // The window's own background is not in the layer: tinted, the item brings its own.
        Rectangle { anchors.fill: parent; color: Theme.bg; visible: win.tintOn }
        GradientFill { anchors.fill: parent; visible: colors.length > 1; colors: Theme.style.colors; angle: Theme.style.angle }

        // Pages side by side: swipe left/right (or tap a tab) to switch. All pages stay loaded
        // (large cacheBuffer), so switching is instant. Vertical drags still scroll the page.
        ListView {
            id: pages
            anchors { left: parent.left; right: parent.right; top: parent.top; bottom: tabs.top }
            orientation: ListView.Horizontal
            snapMode: ListView.SnapOneItem
            highlightRangeMode: ListView.StrictlyEnforceRange
            preferredHighlightBegin: 0; preferredHighlightEnd: width
            highlightMoveDuration: 220
            boundsBehavior: Flickable.StopAtBounds
            flickDeceleration: 6000
            cacheBuffer: width * 12
            clip: true
            opacity: Ha.connected ? 1 : 0.6        // stale data while offline (the panel's own light still works)
            interactive: win.displayState !== "asleep" && win.displayState !== "photos" && !Panel.multi
            model: win.allPages
            onCurrentIndexChanged: if (currentIndex >= 0 && currentIndex !== win.current) win.current = currentIndex
            delegate: Loader {
                width: pages.width; height: pages.height
                // Draw only pages that are (partly) on screen; off-screen pages stay loaded but cost nothing.
                visible: x + width > pages.contentX && x < pages.contentX + pages.width
                asynchronous: index !== 0
                sourceComponent: modelData.type === "security" ? securityPage : modelData.type === "capture" ? capturePage
                    : (modelData.type === "music" || modelData.type === "sonos") ? musicPage : gridPage
                property var spec: modelData
            }
            Component { id: gridPage
                Page { spec: parent.spec; weatherEntity: win.layout.weather || ""; insideEntity: win.layout.insideTemp || "" } }
            Component { id: musicPage
                MusicPage { speakers: parent.spec.speakers || [] } }
            Component { id: securityPage
                SecurityPage {} }
            Component { id: capturePage
                CapturePage { previewAllowed: win.current === win.captureIndex && win.displayState === "awake" } }
        }

        // Connection banner: what is wrong and for how long. Sits above the tab bar, clear of the clock.
        Timer { interval: 1000; running: !Ha.connected; repeat: true; onTriggered: win.now = Date.now() }
        // Heartbeat for ha-kiosk-setup: the UI is drawing frames and knows its HA connection state.
        Timer { interval: 10000; running: true; repeat: true; triggeredOnStart: true
            onTriggered: Panel.bridgePost("/heartbeat", { ha: Ha.status }, null) }
        // TEXT_SCALE (kiosk.env, or overrides.env when set from HA's "Text size" select): 0.8 to 1.6.
        // Re-read so a change from HA applies without restarting the UI.
        Timer { interval: 5000; running: !pages.moving; repeat: true; triggeredOnStart: true
            onTriggered: {
                var conf = Ha.settings(), v = 1;
                var m = /^[0-9.]+/.exec(conf.TEXT_SCALE || "");
                if (m && !isNaN(parseFloat(m[0]))) v = Math.max(0.8, Math.min(1.6, parseFloat(m[0])));
                if (Theme.textScale !== v) Theme.textScale = v;
                var tm = /^(auto|on|off)/.exec(conf.TAB_LABELS || "");
                var tl = tm ? tm[1] : "auto";
                if (win.tabLabelsMode !== tl) win.tabLabelsMode = tl;
                win.readTheme(conf);
                // Red night tint (see tintOn above). The night file is read only with NIGHT_TINT=1.
                var tint = conf.NIGHT_TINT === "1";
                var strength = /^[0-9]{1,5}$/.test(conf.NIGHT_TINT_STRENGTH || "") ? Math.max(10, Math.min(100, parseInt(conf.NIGHT_TINT_STRENGTH, 10))) / 100 : 1;
                var night = tint && Ha.readFile("/run/ha-kiosk-display/night").trim() === "1";
                if (win.nightTint !== tint) win.nightTint = tint;
                if (win.nightTintStrength !== strength) win.nightTintStrength = strength;
                if (win.night !== night) win.night = night;
            } }
        Rectangle {
            anchors { bottom: tabs.top; horizontalCenter: parent.horizontalCenter; bottomMargin: 10 * Theme.u }
            z: 70
            visible: !Ha.connected && win.displayState !== "asleep" && win.displayState !== "photos"
            height: 34 * Theme.u; width: bannerText.width + 28 * Theme.u; radius: height / 2
            color: Theme.redSoft; border.color: Theme.red
            Label {
                id: bannerText; anchors.centerIn: parent; size: 13; color: Theme.red
                text: {
                    var secs = Ha.downSince ? Math.max(0, Math.round((win.now - Ha.downSince) / 1000)) : 0;
                    var ago = secs < 60 ? secs + " s" : Math.round(secs / 60) + " min";
                    switch (Ha.status) {
                    case "auth_failed": return "Home Assistant rejected the token";
                    case "not_configured": return "Home Assistant not set up (HA_URL / token)";
                    case "reconnecting": return "Reconnecting to Home Assistant · offline " + ago;
                    default: return "Connecting to Home Assistant…";
                    }
                }
            }
        }

        // Failure message for a rejected or unsent command (one at a time, 3 s).
        Rectangle {
            id: failToast
            property string msg: ""
            anchors { bottom: tabs.top; horizontalCenter: parent.horizontalCenter; bottomMargin: 54 * Theme.u }
            z: 70
            visible: msg !== ""
            width: Math.min(win.width - 32 * Theme.u, failText.implicitWidth + 32 * Theme.u)
            height: failText.height + 20 * Theme.u; radius: Theme.corner(14)
            color: Theme.sheet; border.color: Theme.red
            Label { id: failText; anchors.centerIn: parent; width: parent.width - 32 * Theme.u
                    horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; size: 13
                    text: "Couldn't do that: " + failToast.msg }
            Timer { id: failTimer; interval: 3000; onTriggered: failToast.msg = "" }
            Connections {
                target: Ha
                function onCallFailed(id, message) { failToast.msg = message; failTimer.restart(); }
            }
        }

        // Nothing to show yet: say why instead of a blank screen.
        Column {
            anchors.centerIn: pages
            width: parent.width - 48 * Theme.u
            spacing: 10 * Theme.u
            visible: (win.layout.pages || []).length === 0
            Icon { anchors.horizontalCenter: parent.horizontalCenter; size: 48; name: "view-dashboard-outline"; color: Theme.textDim }
            Label { width: parent.width; horizontalAlignment: Text.AlignHCenter; size: 18; font.weight: Font.DemiBold
                    text: win.layoutDashboard ? "Dashboard \"" + win.layoutDashboard + "\" has nothing to show yet"
                                              : "No dashboard set up" }
            Label { width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; size: 13; color: Theme.textDim
                    text: win.layoutDashboard
                          ? (Ha.connected ? "Add cards to it in Home Assistant; this panel updates when you save."
                                          : "Waiting for Home Assistant at " + (Ha.baseUrl || "(no HA_URL)") + ".")
                          : "Set LAYOUT_DASHBOARD in kiosk.env to a Home Assistant dashboard, or add a layout.json." }
        }

        // Bottom tab bar
        Rectangle {
            id: tabs
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
            height: win.tabLabels ? 62 * Theme.u + Theme.grow(11) : 52 * Theme.u
            color: Theme.bar
            Rectangle { anchors { left: parent.left; right: parent.right; top: parent.top } height: 1; color: Theme.border }
            Row {
                anchors.fill: parent
                Repeater {
                    model: win.allPages
                    Item {
                        width: tabs.width / Math.max(1, win.allPages.length); height: tabs.height
                        readonly property bool sel: index === win.current
                        Column {
                            anchors.centerIn: parent; spacing: 2 * Theme.u
                            Icon { anchors.horizontalCenter: parent.horizontalCenter; size: 26; name: modelData.icon
                                   color: parent.parent.sel ? Theme.amber : Theme.textDim
                                   Rectangle { anchors.centerIn: parent; z: -1; width: 52 * Theme.u; height: 28 * Theme.u; radius: height / 2
                                               color: Theme.amberSoft; visible: Theme.style.mark && parent.parent.parent.sel } }
                            Label { anchors.horizontalCenter: parent.horizontalCenter; size: 11; text: modelData.title; visible: win.tabLabels
                                    width: Math.min(implicitWidth, tabs.width / Math.max(1, win.allPages.length) - 4 * Theme.u)
                                    color: parent.parent.sel ? Theme.amber : Theme.textDim }
                        }
                        MouseArea { anchors.fill: parent; onClicked: win.current = index }
                    }
                }
            }
        }

        // Swallow touches only while the screen is dark or showing photos (the waking tap shouldn't
        // press anything there). When merely dimmed the UI is visible, so a tap works straight away.
        Timer {
            interval: 300; running: !pages.moving; repeat: true   // no file reads mid-swipe
            property int tick: 0
            property string lastPage: ""
            onTriggered: {
                var s = Ha.readFile("/run/ha-kiosk-display/state").trim();
                if (s !== "" && s !== win.displayState) win.displayState = s;
                if (s === "asleep") win.covered = !win.tapped && Ha.readFile("/run/ha-kiosk-display/cover") !== "";
                // Remote tab switch for testing/automation: echo N > /run/ha-kiosk-display/page (checked ~every 2 s,
                // and only acted on when it changes, so it can't keep pulling a swipe back).
                if (++tick % 7) return;
                var p = Ha.readFile("/run/ha-kiosk-display/page").trim();
                if (p !== lastPage) { lastPage = p; if (p !== "" && !isNaN(p)) win.current = parseInt(p); }
            }
        }
        // Multi-touch gestures (see Panel.qml for the settings). Five passive PointHandlers each follow
        // one finger without taking the touch away from the tiles underneath; while 2+ fingers are down,
        // Panel.multi is set so tiles/bars/scrolling ignore the touch.
        //   2 fingers up/down: dim this panel's load (live), unless GESTURE_2_SWIPE_UP/DOWN are set
        //   3 fingers up/down: volume of this room's speakers (ROOM_SPEAKERS), unless GESTURE_3_SWIPE_UP/DOWN are set
        //   N-finger tap / swipe: GESTURE_<N>_TAP, GESTURE_<N>_SWIPE_<LEFT|RIGHT|UP|DOWN>
        Item {
            id: gest
            anchors.fill: parent; z: 50
            property int fingers: 0
            property int maxFingers: 0
            property point start
            property point cur
            property point curBefore
            property point end
            property double t0: 0
            property double tCount: 0            // when the finger count last changed
            property bool ended: false
            property string sliding: ""          // "", "dim" (2 fingers) or "volume" (3 fingers)
            property real slideStart: 0
            property real slideValue: 0
            property real sent: -1
            property string toast: ""
            readonly property var handlers: [p1, p2, p3, p4, p5]
            readonly property bool dimGesture: !Panel.gestures.GESTURE_2_SWIPE_UP && !Panel.gestures.GESTURE_2_SWIPE_DOWN
            readonly property bool volumeGesture: Panel.speakers.length > 0
                && !Panel.gestures.GESTURE_3_SWIPE_UP && !Panel.gestures.GESTURE_3_SWIPE_DOWN

            function update() {
                var n = 0, x = 0, y = 0;
                for (var i = 0; i < handlers.length; i++)
                    if (handlers[i].active) { n++; x += handlers[i].point.position.x; y += handlers[i].point.position.y; }
                if (n > 0) { cur = Qt.point(x / n, y / n); idleHome.restart(); }
                if (fingers === 0 && n > 0) { maxFingers = 0; ended = false; t0 = Date.now(); }
                if (n > maxFingers) { maxFingers = n; start = cur; end = cur; tCount = Date.now(); }   // new baseline per finger count
                if (n < maxFingers && !ended) { ended = true; end = curBefore; }   // first finger lifted: gesture is over
                if (!ended && n === maxFingers) end = cur;
                curBefore = cur;
                if (maxFingers >= 2) { Panel.multi = true; reset.stop(); }

                // Live sliders: 2 fingers = dim the gesture lights, 3 fingers = room speaker volume.
                var mode = maxFingers === 2 && dimGesture && Panel.lightsReady() ? "dim" : (maxFingers === 3 && volumeGesture ? "volume" : "");
                if (sliding && sliding !== mode) { sliding = ""; send.stop(); }   // a finger joined: drop the 2-finger slide
                if (mode && n === maxFingers && !ended) {
                    var dy = start.y - cur.y, dx = cur.x - start.x;
                    if (!sliding && Date.now() - tCount > 150
                            && Math.abs(dy) > 28 * Theme.u && Math.abs(dy) > 1.5 * Math.abs(dx)) {
                        sliding = mode; start = cur; sent = -1;
                        if (mode === "dim") { Panel.captureLights(); slideStart = Panel.lightsLevel(); }
                        else { Panel.captureVolumes(); slideStart = Panel.speakerVolume(); }
                    }
                    if (sliding) slideValue = Math.max(0, Math.min(1, slideStart + (start.y - cur.y) / (gest.height * 0.55)));
                }
                var was = fingers;
                fingers = n;
                if (n === 0 && was > 0) finish();
            }

            function push() {
                if (Math.abs(slideValue - sent) < 0.01) return;
                sent = slideValue;
                if (sliding === "dim") Panel.setLightsDelta(slideValue - slideStart);
                else if (sliding === "volume") Panel.setVolumeDelta(slideValue - slideStart);
            }

            function finish() {
                if (sliding) {
                    send.stop(); push(); sliding = "";
                } else if (maxFingers >= 2) {
                    var dx = end.x - start.x, dy = end.y - start.y, dist = Math.sqrt(dx * dx + dy * dy);
                    var key = "";
                    if (dist < 24 * Theme.u && Date.now() - t0 < 700) key = "GESTURE_" + maxFingers + "_TAP";
                    else if (dist > 60 * Theme.u)
                        key = "GESTURE_" + maxFingers + "_SWIPE_" + (Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "RIGHT" : "LEFT") : (dy > 0 ? "DOWN" : "UP"));
                    if (key) Panel.report(key);   // to HA as an MQTT event (automation trigger)
                    var act = key ? Panel.gestures[key] : "";
                    if (act && Panel.run(act, win)) { toast = act === "load.toggle" ? Panel.lightsName : act.replace(/^.*[.:]/, "").replace(/_/g, " "); toastTimer.restart(); }
                    else if (key) console.log("gesture: " + key + " (not set)");
                }
                reset.restart();
            }
            Timer { id: reset; interval: 250; onTriggered: Panel.multi = false }
            // Light: every 150 ms. Speakers go through HA, so a little slower.
            Timer { id: send; interval: gest.sliding === "volume" ? 300 : 150; repeat: true; running: gest.sliding !== ""
                    onTriggered: gest.push() }
            Timer { id: toastTimer; interval: 1200; onTriggered: gest.toast = "" }

            PointHandler { id: p1; acceptedDevices: PointerDevice.TouchScreen; onActiveChanged: gest.update(); onPointChanged: gest.update() }
            PointHandler { id: p2; acceptedDevices: PointerDevice.TouchScreen; onActiveChanged: gest.update(); onPointChanged: gest.update() }
            PointHandler { id: p3; acceptedDevices: PointerDevice.TouchScreen; onActiveChanged: gest.update(); onPointChanged: gest.update() }
            PointHandler { id: p4; acceptedDevices: PointerDevice.TouchScreen; onActiveChanged: gest.update(); onPointChanged: gest.update() }
            PointHandler { id: p5; acceptedDevices: PointerDevice.TouchScreen; onActiveChanged: gest.update(); onPointChanged: gest.update() }

            // Live readout while sliding (like the stock Brilliant swipe), or a short toast.
            Rectangle {
                anchors.centerIn: parent
                visible: gest.sliding !== "" || gest.toast !== ""
                width: 220 * Theme.u; height: gest.sliding ? 220 * Theme.u : 64 * Theme.u; radius: Theme.corner(28)
                color: Theme.sheet; border.color: Theme.border
                Column {
                    anchors.centerIn: parent; spacing: 6 * Theme.u
                    Icon { anchors.horizontalCenter: parent.horizontalCenter; visible: gest.sliding !== ""; size: 44
                           name: gest.sliding === "volume" ? (gest.slideValue > 0 ? "volume-high" : "volume-off")
                                                           : (gest.slideValue > 0 ? "lightbulb-on" : "lightbulb-outline")
                           color: gest.slideValue > 0 ? (gest.sliding === "volume" ? Theme.blue : Theme.amber) : Theme.textDim }
                    Label { anchors.horizontalCenter: parent.horizontalCenter; size: gest.sliding ? 44 : 16; font.weight: Font.Light
                            text: gest.sliding ? (gest.slideValue > 0.01 ? Math.round(gest.slideValue * 100) + "%" : (gest.sliding === "volume" ? "0%" : "Off"))
                                               : gest.toast }
                    Label { anchors.horizontalCenter: parent.horizontalCenter; visible: gest.sliding !== ""; size: 13; color: Theme.textDim
                            text: gest.sliding === "volume" ? "Speakers" : Panel.lightsName }
                }
            }
        }

        // Hold-to-talk intercom (only with KIOSK_INTERCOM=1 + INTERCOM_MIC=1, see Intercom.qml).
        Intercom {
            anchors { right: parent.right; bottom: tabs.top; margins: 10 * Theme.u }
            z: 60
            opacity: win.displayState === "awake" ? 1 : 0
            enabled: win.displayState === "awake"     // hidden button must not catch touches
        }

        // Doorbell / camera pop-up: above everything, including the screensaver and the touch shield.
        Doorbell { anchors.fill: parent; z: 120 }
        // Ring Alarm arm / disarm pad (opened from the alarm line on the Home header).
        AlarmPad { anchors.fill: parent; z: 115 }

        // Physical touch sliders: names and levels while one is touched (also over the photos).
        StripOverlay { anchors.centerIn: parent; z: 118; opacity: win.displayState === "asleep" ? 0 : 1 }

        // "Camera live" bar (see liveEnabled above): the notice a viewing in Home Assistant needs, with
        // Stop. Whether it shows depends on the capture service's file alone, never on the tab, the
        // display state or an overlay; Stop ends the viewing and blocks live view for 30 minutes.
        Rectangle {
            id: liveBar
            z: 130      // above the doorbell pop-up (120), alarm pad (115), weather (112), touch shield (100), screensaver (90)
            readonly property bool stopped: !win.liveOn && win.liveStoppedAt > 0 && win.liveNow - win.liveStoppedAt < 5000
            readonly property bool stopLate: win.liveStopAt > 0 && win.liveNow - win.liveStopAt > 3000
            visible: win.liveOn || stopped
            anchors { top: parent.top; left: parent.left; right: parent.right }
            height: 48 * Theme.u
            color: win.liveOn ? Theme.red : Theme.card
            // Under the red night tint (win.tintOn) white on Theme.red would come out as red on a
            // darker red, hard to read and no longer the one red thing on the screen. So the bar is
            // then drawn lighter, the more so the stronger the tint (white at 100: the tint turns
            // that into the fullest red there is), with its text and the Stop button dark on it.
            readonly property bool tinted: win.liveOn && win.tintOn
            readonly property color ink: tinted ? "black" : win.liveOn ? Theme.onRed : Theme.text
            Rectangle { anchors.fill: parent; visible: liveBar.tinted
                        color: Qt.rgba(1, 0.42 + 0.58 * win.nightTintStrength, 0.42 + 0.58 * win.nightTintStrength, 1) }
            MouseArea { anchors.fill: parent }      // a touch on the bar presses nothing underneath
            Rectangle { id: liveDot; x: 12 * Theme.u; anchors.verticalCenter: parent.verticalCenter
                        width: 10 * Theme.u; height: width; radius: width / 2; color: liveBar.ink; visible: win.liveOn }
            Column {
                anchors { left: liveDot.right; leftMargin: 10 * Theme.u; right: liveStop.left; rightMargin: 8 * Theme.u
                          verticalCenter: parent.verticalCenter }
                Label { width: parent.width; size: 15; font.weight: Font.DemiBold; color: liveBar.ink
                        text: liveBar.stopped ? "Live view stopped"
                            : liveBar.stopLate || win.liveState === "stuck" ? "Camera did not stop"
                            : win.liveState !== "live" ? "Camera starting" : win.liveSound ? "Camera and microphone live" : "Camera live" }
                Label { width: parent.width; size: 11; color: liveBar.ink
                        text: {
                            if (liveBar.stopped) return "Blocked for 30 minutes";
                            if (liveBar.stopLate || win.liveState === "stuck") return "Still trying to stop it";
                            if (win.liveState !== "live") return "For Home Assistant";
                            if (win.liveEnds <= 0) return "Home Assistant is watching";      // no time limit
                            var left = Math.max(0, Math.round(win.liveEnds - win.liveNow / 1000));
                            return "Home Assistant is watching · " + Math.floor(left / 60) + ":" + (left % 60 < 10 ? "0" : "") + (left % 60) + " left";
                        } }
            }
            Rectangle {
                id: liveStop
                visible: win.liveOn
                anchors { right: parent.right; rightMargin: 8 * Theme.u; verticalCenter: parent.verticalCenter }
                width: 84 * Theme.u; height: 36 * Theme.u; radius: height / 2
                color: liveBar.tinted ? (liveStopMa.pressed ? "#404040" : "black") : liveStopMa.pressed ? "#e0e0e0" : "white"
                Label { anchors.centerIn: parent; size: 15; font.weight: Font.DemiBold
                        color: liveBar.tinted ? "white" : "#b3261e"; text: "Stop" }
                MouseArea { id: liveStopMa; anchors.fill: parent
                            onClicked: { win.liveStopAt = Date.now(); win.liveStopSent = win.liveStopAt; win.liveCall("/live/block"); } }
            }
        }

        // Daytime idle: photo slideshow (display state "photos", see ha-kiosk-display.sh).
        Screensaver {
            anchors.fill: parent; z: 90
            active: win.displayState === "photos" || win.covered
            dark: win.displayState === "asleep"
            visible: active
            weatherEntity: win.layout.weather || ""
        }
        Item {
            anchors.fill: parent; z: 100
            visible: win.displayState === "asleep" || win.displayState === "photos"
            function uncover() { if (win.covered) { win.tapped = true; win.covered = false; } }
            MultiPointTouchArea { anchors.fill: parent; mouseEnabled: true; onPressed: parent.uncover() }
            MouseArea { anchors.fill: parent; onPressed: parent.uncover() }
        }
        Timer { id: wakeFx; interval: 350; onTriggered: Panel.woke() }   // after the screen is lit

        // Full-screen weather, opened by tapping the Home sky; closes on idle like other overlays.
        Loader {
            id: weatherPage
            anchors.fill: parent; z: 112
            active: false
            source: "WeatherPage.qml"
            onLoaded: { item.weatherEntity = Qt.binding(function () { return win.layout.weather || ""; });
                        item.closed.connect(function () { weatherPage.active = false; }); }
            Connections { target: Panel
                function onShowWeather() { if (win.layout.weather) weatherPage.active = true; }
                function onGoHome() { weatherPage.active = false; } }
        }

        // Idle: after 2 minutes without a touch, go back to Home and scroll pages to the top.
        Timer { id: idleHome; interval: 120000; running: true
                onTriggered: { win.current = 0; Panel.goHome(); } }
    }
}
