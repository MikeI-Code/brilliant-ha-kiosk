// Native Home Assistant panel UI for the Brilliant control (Qt Quick, no browser).
// Run: QML_XHR_ALLOW_FILE_READ=1 qmlscene /etc/ha-kiosk/native/main.qml
// Reads: /etc/ha-kiosk/kiosk.env (HA_URL), /etc/ha-kiosk/token, ./layout.json,
//        /run/ha-kiosk-display/state (from ha-kiosk-display.sh).
import QtQuick 2.15
import QtQuick.Window 2.15
import "."
import "LovelaceLayout.js" as LovelaceLayout

Window {
    id: win
    visible: true
    visibility: Window.FullScreen
    color: Theme.bg

    property var layout: ({ pages: [] })
    property int current: 0
    property string displayState: "awake"

    // Opt-in Capture screen (KIOSK_CAPTURE=1, ha-kiosk-capture on 127.0.0.1:10721). Added as a
    // synthetic nav item; win.layout.pages itself is left untouched for other code.
    property bool captureEnabled: false
    readonly property string captureApi: "http://127.0.0.1:10721"
    // Security tab: appears by itself when Brilliant reports Ring/Schlage devices (SECURITY_TAB=0 hides it).
    // Latched once shown so the tab bar doesn't rebuild if a poll misses.
    property bool securityEnabled: false
    Connections { target: Panel; function onHasSecurityChanged() { if (Panel.hasSecurity && !win.securityEnabled) win.changeNavItems(function () { win.securityEnabled = true; }); } }
    readonly property int securityIndex: navIndex("security")
    readonly property var allNavItems: LovelaceLayout.navItems((layout.pages || [])
        .concat(LovelaceLayout.appNavItems({ security: securityEnabled, capture: captureEnabled })), navSettings)
    readonly property int captureIndex: navIndex("capture")
    function navIndex(name) {
        return (allNavItems || []).findIndex(function (p) { return p.name === name; });
    }

    // A nav item is an entry in the tab bar. Its destination is what it opens: a dashboard page or an app.
    // allNavItems has one object for both, and so has the list named destinations.

    // The start destination: NAV_START, or the first nav item if that is empty or not shown.
    // This is not part of navSettings, because changing navSettings creates all destinations again.
    property string startDestination: ""
    readonly property int startIndex: Math.max(0, navIndex(startDestination))
    // Opens the start destination. Does nothing while a camera is open, so that the previous one is still there when
    // the user closes the camera.
    function openStartDestination() {
        if (Panel.cameraOpen) return;
        current = startIndex;
        Panel.goHome();
    }
    function openStartDestinationIfAsleep() { if (displayState === "asleep" || displayState === "photos") openStartDestination(); }

    // The navigation settings: NAV_ORDER, and the settings that hide a nav item (0 = hidden): <NAME>_PAGE for a dashboard
    // page, <NAME>_APP for an app, and SECURITY_TAB. The destination of a hidden nav item is not created. readSettings below
    // reads them again when a settings file changes, so no restart is needed.
    property var navSettings: ({ off: [], order: [] })
    readonly property bool allHidden: (allNavItems || []).length === 0 && (layout.pages || []).length > 0
    function readNav(set) {              // set: the result of Ha.settings()
        var wanted = {
            off: set.keys(/_(PAGE|APP)$|^SECURITY_TAB$/).filter(set.off),
            order: LovelaceLayout.navNames(set.get("NAV_ORDER"))
        };
        if (JSON.stringify(wanted) !== JSON.stringify(navSettings)) changeNavItems(function () { navSettings = wanted; });
        var start = LovelaceLayout.navName(set.get("NAV_START")), atStart = current === startIndex;
        if (start !== startDestination) {
            startDestination = start;
            if (atStart) current = startIndex;    // switch to the new start destination
        }
    }
    // Runs change(), which changes the nav items, and keeps the current destination open even if its position changes.
    // If it was removed, or was the start destination, the start destination opens. They are compared by name,
    // because reading the dashboard again creates new objects.
    function changeNavItems(change) {
        var open = current === startIndex ? "" : allNavItems[current].name;
        change();                        // creates allNavItems again, which resets the list to the first one
        var at = navIndex(open);
        current = at >= 0 ? at : startIndex;
    }
    // Opens a destination by name, or by the number of its nav item. If it does not exist, opens the first one.
    function openDestination(which) {
        var at = /^\s*\d+\s*$/.test(which) ? parseInt(which) : navIndex(LovelaceLayout.navName(which));
        current = allNavItems[at] ? at : 0;
    }
    Connections { target: Panel; function onShowSecurity() { if (win.securityIndex >= 0) win.current = win.securityIndex; } }
    property double captureProbeStart: 0
    function captureStatus(cb) {
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () {
            if (!Ha.answered(x)) return;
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
                if (s.enabled) { win.changeNavItems(function () { win.captureEnabled = true; }); console.log("native: capture enabled" + (s.video ? " (video)" : "")); }
            });
        }
    }
    // HA-started recording while awake: open the Capture app (the app itself polls only
    // while on screen, so this light 3 s check runs only while awake and on another tab).
    Timer {
        interval: 3000; repeat: true
        running: win.captureIndex >= 0 && win.displayState === "awake" && win.current !== win.captureIndex
        onTriggered: win.captureStatus(function (s) {
            if (!s || s.state !== "recording" || s.source !== "ha") return;
            win.current = win.captureIndex; idleHome.restart();
        })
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
        layoutJson = txt;
        changeNavItems(function () { layout = l; });
        console.log("native: layout from " + from + ", " + l.pages.length + " pages");
        return true;
    }
    property bool layoutAgain: false     // the dashboard or a name on it was not there yet
    function fetchLayout() {
        if (!layoutDashboard) return;
        Ha.send({ type: "lovelace/config", url_path: layoutDashboard }, function (r) {
            layoutAgain = !r.success;
            if (!r.success) { console.log("native: dashboard '" + layoutDashboard + "': " + JSON.stringify(r.error)); return; }
            var l = LovelaceLayout.convert(r.result, function (e) {
                var s = Ha.get(e); if (!s) layoutAgain = true;
                return (s && s.attributes.friendly_name) || e; });
            if (setLayout(JSON.stringify(l), "HA dashboard '" + layoutDashboard + "'")) {
                var x = new XMLHttpRequest();   // cache it (needs QML_XHR_ALLOW_FILE_WRITE=1)
                try { x.open("PUT", "file://" + cachePath); x.send(layoutJson); } catch (e) { console.log("native: cache write failed: " + e); }
            }
        });
    }
    Connections {
        target: Ha
        function onStatesLoaded() { win.fetchLayout(); }
        function onAllLoaded() { if (win.layoutAgain) win.fetchLayout(); }
        function onLovelaceUpdated(p) { if (p === win.layoutDashboard) win.fetchLayout(); }
    }

    Component.onCompleted: {
        Theme.u = Math.max(1, Math.min(width, height) / 360);
        var m = /^\s*LAYOUT_DASHBOARD\s*=\s*"?([A-Za-z0-9_-]+)/m.exec(Ha.readFile("/etc/ha-kiosk/kiosk.env"));
        layoutDashboard = m ? m[1] : "";
        readSettings();                  // before the destinations are created
        if (!(layoutDashboard && setLayout(Ha.readFile(cachePath), "cache")))
            setLayout(Ha.readUrl(Qt.resolvedUrl("layout.json")), "layout.json");
        console.log("native: u=" + Theme.u + (layoutDashboard ? ", layout dashboard: " + layoutDashboard : ""));
        Ha.start();
        captureProbeStart = Date.now(); captureProbe.start();
    }

    // Destinations side by side: swipe left/right (or tap a tab) to switch. All of them stay loaded
    // (large cacheBuffer), so switching is instant. Vertical drags still scroll the one that is open.
    ListView {
        id: destinations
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
        opacity: saver.covers ? 0 : Ha.connected ? 1 : 0.6        // stale data while offline (the panel's own light still works)
        interactive: win.displayState !== "asleep" && win.displayState !== "photos" && !Panel.multi
        model: win.allNavItems
        onCurrentIndexChanged: if (currentIndex >= 0 && currentIndex !== win.current) win.current = currentIndex
        onMovingChanged: Panel.sliding = moving
        // The destinations count as moving until the finger is lifted and the slide has settled. Within that
        // they can stop: a finger that rests halfway, or the end of the slide. `paused` is true from
        // 0.1 s after the last step of more than a few pixels until the next one.
        property bool paused: false
        property real pausedAt: 0
        onContentXChanged: {
            if (Math.abs(contentX - pausedAt) < 3 * Theme.u) return;    // a resting finger trembles
            pausedAt = contentX;
            paused = false;
            pause.restart();
        }
        Timer { id: pause; interval: 100; onTriggered: destinations.paused = destinations.moving }
        // What is seen of a destination is a picture of it. While it stands still on the screen, the
        // picture follows it. While they are swiped, the pictures stay as they are and only they
        // are moved: the graphics driver of the i.MX6 panels takes about half a millisecond for every
        // drawing command, a destination is 30 to 400 of them, and drawing two for every step of a
        // swipe gave 7 pictures a second, or one, with the favorites of the Music page.
        // So one that is swiped in shows as it was when it last stood on the screen, until the
        // swipe pauses or is over: each pause takes the pictures once more. (Qt cannot keep
        // the picture of one that is not visible up to date: what changes there does not reach
        // it.) Only one that has never stood there is drawn while it comes in.
        delegate: Item {
            id: slot
            width: destinations.width; height: destinations.height
            readonly property bool onScreen: x + width > destinations.contentX && x < destinations.contentX + destinations.width
            readonly property Item item: loader.item        // the destination itself (tapTab)
            property bool pictured: false                   // it has stood on the screen, complete
            // While the destination itself scrolls, it is drawn as it is, not through its picture: every step
            // of a scroll changes the picture, and drawing first the picture and then the screen is
            // two passes for each step.
            readonly property bool scrolling: loader.item !== null && loader.item.moving === true
            Timer { interval: 400; onTriggered: slot.pictured = true
                    running: slot.onScreen && !destinations.moving && loader.status === Loader.Ready && !slot.pictured }
            Loader {
                id: loader
                anchors.fill: parent
                // A destination that is off screen stays loaded, but counts as not visible: its camera
                // pictures and timers rest.
                visible: slot.onScreen
                asynchronous: index !== 0
                sourceComponent: modelData.type === "security" ? securityApp : modelData.type === "capture" ? captureApp
                    : (modelData.type === "music" || modelData.type === "sonos") ? musicPage : gridPage
                property var spec: modelData
            }
            Connections {
                target: destinations
                function onPausedChanged() { if (destinations.paused && slot.onScreen) picture.scheduleUpdate(); }
            }
            ShaderEffectSource {
                id: picture
                anchors.fill: parent
                sourceItem: loader
                hideSource: !slot.scrolling
                visible: slot.onScreen && !slot.scrolling
                live: slot.onScreen && !(destinations.moving && slot.pictured)
            }
        }
        Component { id: gridPage
            Page { spec: parent.spec; weatherEntity: win.layout.weather || ""; insideEntity: win.layout.insideTemp || "" } }
        Component { id: musicPage
            MusicPage { speakers: parent.spec.speakers || [] } }
        Component { id: securityApp
            SecurityApp {} }
        Component { id: captureApp
            CaptureApp { previewAllowed: win.current === win.captureIndex && win.displayState === "awake" } }
    }

    // Connection banner: what is wrong and for how long. Sits above the tab bar, clear of the clock.
    property double now: Date.now()
    Timer { interval: 1000; running: !Ha.connected; repeat: true; onTriggered: win.now = Date.now() }
    // Heartbeat for ha-kiosk-setup: the UI is drawing frames and knows its HA connection state.
    Timer { interval: 10000; running: true; repeat: true; triggeredOnStart: true
        onTriggered: win.beat() }
    // The bridge's answer names the entity that says when it is night, if one does (Night there).
    property string nightEntity: ""
    property var nightSaid: null
    // Sequence number of the heartbeats, because the bridge can handle two of them out of order.
    // beatRun identifies this start of the UI, since the number begins at 1 again after a restart.
    readonly property double beatRun: Date.now()
    property int beats: 0
    function nightState() { var s = Ha.get(nightEntity); return s ? s.state : null; }
    function beat() {
        var body = { ha: Ha.status };
        if (nightEntity) {
            body.order = [beatRun, ++beats];
            if (Ha.current) {
                nightSaid = nightState();
                body.night = { entity: nightEntity, state: nightSaid };
            }
        }
        Panel.bridgePost("/heartbeat", body, function (r) {
            if (!r.ok || typeof r.night !== "string" || r.night === nightEntity) return;
            nightEntity = r.night;
            if (!nightEntity) return;
            Ha.want(JSON.stringify(nightEntity));      // it need not be on the dashboard
            beat();
        });
    }
    Connections {
        target: Ha; enabled: win.nightEntity !== ""
        function onStatesLoaded() { win.beat(); }
        function onEntityUpdated(id) { if (id === win.nightEntity && win.nightState() !== win.nightSaid) win.beat(); }
    }
    // TAB_LABELS: auto (names hidden, icons only, at TEXT_SCALE 1.25 and up or when a name does not fit), on, off.
    property string tabLabelsMode: "auto"
    readonly property bool tabLabels: tabLabelsMode === "on" || (tabLabelsMode === "auto" && Theme.textScale < 1.25 && navNamesFit)
    FontMetrics { id: navFont; font.family: Theme.font; font.pixelSize: 11 * Theme.u * Theme.textScale }
    readonly property real navItemWidth: tabs.width / Math.max(1, allNavItems.length)
    readonly property real navNameWidth: navItemWidth - 4 * Theme.u
    readonly property bool navNamesFit: {
        var font = navFont.font;         // evaluate this again when the font changes
        return allNavItems.every(function (p) { return navFont.advanceWidth(p.title) <= navNameWidth; });
    }
    // TEXT_SCALE (kiosk.env, or overrides.env when set from HA's "Text size" select): 0.8 to 1.6.
    // Re-read so a change from HA applies without restarting the UI.
    // Read at the start, and when the bridge says that a settings file was written (Panel.kindChanged).
    // Only without that: every 5 s.
    Timer { interval: 5000; running: !destinations.moving && !Panel.told.settings; repeat: true; triggeredOnStart: true
            onTriggered: win.readSettings() }
    Connections {
        target: Panel
        function onKindChanged(kind) {
            if (kind === "settings") win.readSettings();
            else if (kind === "display") win.readDisplay(true);
        }
    }
    function readSettings() {
        var over = Ha.readFile("/var/lib/ha-kiosk/overrides.env"), env = Ha.readFile("/etc/ha-kiosk/kiosk.env");
        win.readNav(Ha.settings(over, env));
        function setting(re) { return re.exec(over) || re.exec(env); }
        var m = setting(/^\s*TEXT_SCALE\s*=\s*"?([0-9.]+)/m), v = 1;
        if (m && !isNaN(parseFloat(m[1]))) v = Math.max(0.8, Math.min(1.6, parseFloat(m[1])));
        if (Theme.textScale !== v) Theme.textScale = v;
        var tm = setting(/^\s*TAB_LABELS\s*=\s*"?(auto|on|off)/m);
        var tl = tm ? tm[1] : "auto";
        if (win.tabLabelsMode !== tl) win.tabLabelsMode = tl;
        var cm = setting(/^\s*CLOCK_WEIGHT\s*=\s*"?(light|normal|demibold|bold)/m);
        var cw = { normal: Font.Normal, demibold: Font.DemiBold, bold: Font.Bold }[cm ? cm[1] : ""] || Font.Light;
        if (Theme.clockWeight !== cw) Theme.clockWeight = cw;
    }
    Rectangle {
        anchors { bottom: tabs.top; horizontalCenter: parent.horizontalCenter; bottomMargin: 10 * Theme.u }
        z: 70
        visible: (!Ha.connected || Ha.waiting) && win.displayState !== "asleep" && win.displayState !== "photos"
        height: 34 * Theme.u; width: bannerText.width + 28 * Theme.u; radius: height / 2
        // Fixed colors, not the theme's: yellow = waiting, red = disconnected.
        readonly property color tint: Ha.connected ? "#ffd84d" : "#ff7b7b"
        color: Ha.connected ? "#2b2410" : "#2e1414"; border.color: tint
        Label {
            id: bannerText; anchors.centerIn: parent; size: 14; color: parent.tint
            font.weight: Font.DemiBold
            // A long text gets smaller rather than cut off (TEXT_SCALE can be up to 1.6).
            width: Math.min(Math.ceil(bannerSize.advanceWidth) + 2, win.width - 40 * Theme.u)
            fontSizeMode: Text.HorizontalFit; horizontalAlignment: Text.AlignHCenter
            TextMetrics { id: bannerSize; font: bannerText.font; text: bannerText.text }
            text: {
                if (Ha.connected) return "Waiting for Home Assistant to respond";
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

    // Failure message for a rejected or unsent command (one at a time, 6 s).
    Rectangle {
        id: failToast
        property string msg: ""
        anchors { bottom: tabs.top; horizontalCenter: parent.horizontalCenter; bottomMargin: 54 * Theme.u }
        z: 70
        visible: msg !== ""
        width: Math.min(win.width - 32 * Theme.u, failText.implicitWidth + 32 * Theme.u)
        height: failText.height + 20 * Theme.u; radius: 14 * Theme.u
        color: "#e6181b21"; border.color: Theme.red
        Label { id: failText; anchors.centerIn: parent; width: parent.width - 32 * Theme.u
                horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; size: 13
                text: failToast.msg }
        Timer { id: failTimer; interval: 6000; onTriggered: failToast.msg = "" }
        Connections {
            target: Ha
            function onCallFailed(id, message) { failToast.msg = message; failTimer.restart(); }
        }
    }

    // Nothing to show yet: say why instead of a blank screen.
    Column {
        anchors.centerIn: destinations
        width: parent.width - 48 * Theme.u
        spacing: 10 * Theme.u
        visible: (win.layout.pages || []).length === 0 || win.allHidden
        Icon { anchors.horizontalCenter: parent.horizontalCenter; size: 48; name: "view-dashboard-outline"; color: Theme.textDim }
        Label { width: parent.width; horizontalAlignment: Text.AlignHCenter; size: 18; font.weight: Font.DemiBold
                text: win.allHidden ? "All pages and apps are hidden"
                    : win.layoutDashboard ? "Dashboard \"" + win.layoutDashboard + "\" has nothing to show yet"
                                          : "No dashboard set up" }
        Label { width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; size: 13; color: Theme.textDim
                text: win.allHidden ? "To show one, turn on its switch on this panel's device in Home Assistant, or change this panel's kiosk.env."
                    : win.layoutDashboard
                      ? (Ha.connected ? "Add cards to it in Home Assistant; this panel updates when you save."
                                      : "Waiting for Home Assistant at " + (Ha.baseUrl || "(no HA_URL)") + ".")
                      : "Set LAYOUT_DASHBOARD in kiosk.env to a Home Assistant dashboard, or add a layout.json." }
    }

    // A tap on the tab that is already open scrolls its destination back to the top.
    function tapTab(index) {
        if (index !== current) { current = index; return; }
        var open = destinations.currentItem ? destinations.currentItem.item : null;     // null while it is still loading
        if (!open || !(open.contentY > 0)) return;                        // at the top, or it does not scroll
        open.cancelFlick();
        toTop.target = open;
        toTop.restart();
    }
    NumberAnimation { id: toTop; property: "contentY"; to: 0; duration: 250; easing.type: Easing.OutCubic }
    // Bottom tab bar
    Rectangle {
        id: tabs
        opacity: saver.covers ? 0 : 1
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: win.tabLabels ? 62 * Theme.u + Theme.grow(11) : 52 * Theme.u
        color: "#121418"
        Rectangle { anchors { left: parent.left; right: parent.right; top: parent.top } height: 1; color: Theme.border }
        Row {
            anchors.fill: parent
            Repeater {
                model: win.allNavItems
                Item {
                    width: win.navItemWidth; height: tabs.height
                    readonly property bool sel: index === win.current
                    Column {
                        anchors.centerIn: parent; spacing: 2 * Theme.u
                        Icon { anchors.horizontalCenter: parent.horizontalCenter; size: 26; name: modelData.icon
                               color: parent.parent.sel ? Theme.amber : Theme.textDim }
                        Label { anchors.horizontalCenter: parent.horizontalCenter; size: 11; text: modelData.title; visible: win.tabLabels
                                width: Math.min(implicitWidth, win.navNameWidth)
                                color: parent.parent.sel ? Theme.amber : Theme.textDim }
                    }
                    MouseArea { anchors.fill: parent; onClicked: win.tapTab(index) }
                }
            }
        }
    }

    // Swallow touches only while the screen is dark or showing photos (the waking tap shouldn't
    // press anything there). When merely dimmed the UI is visible, so a tap works straight away.
    // The display's state is read when the bridge says that the display service wrote it
    // (Panel.kindChanged). Only without that: every 300 ms, as it always was.
    property string lastPage: ""
    function readDisplay(page) {
        var s = Ha.readFile("/run/ha-kiosk-display/state").trim();
        if (s !== "" && s !== win.displayState) {
            if (s === "awake" && wakeLook.running) justWoken.restart();     // before `shut` goes
            win.displayState = s;
        }
        // Remote navigation for testing/automation: echo N (or a name) > /run/ha-kiosk-display/page (only acted on
        // when it changes, so it can't keep pulling a swipe back).
        if (!page) return;
        var p = Ha.readFile("/run/ha-kiosk-display/page").trim();
        if (p !== lastPage) { lastPage = p; if (p !== "") win.openDestination(p); }
    }
    // A touch on a dark screen wakes it. In case the notification of the new state is missed, the
    // state is also polled for the next three seconds (wakeLook), so the UI never stays blocked behind
    // a lit screen.
    Timer {
        interval: 300; repeat: true                                 // no file reads mid-swipe
        running: !destinations.moving && (!Panel.told.display || wakeLook.running)
        property int tick: 0
        onTriggered: win.readDisplay(++tick % 7 === 0)             // the page about every 2 s
    }
    Timer { id: wakeLook; interval: 3000 }
    // The second tap of a double tap on a dark screen comes when the screen is already lit. It must
    // not press anything either, so touches are ignored for a moment after a touch woke the screen.
    Timer { id: justWoken; interval: 400 }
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
        readonly property bool dimGesture: Panel.available
            && !Panel.gestures.GESTURE_2_SWIPE_UP && !Panel.gestures.GESTURE_2_SWIPE_DOWN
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

            // Live sliders: 2 fingers = dim this switch's load, 3 fingers = room speaker volume.
            var mode = maxFingers === 2 && dimGesture ? "dim" : (maxFingers === 3 && volumeGesture ? "volume" : "");
            if (sliding && sliding !== mode) { sliding = ""; send.stop(); }   // a finger joined: drop the 2-finger slide
            if (mode && n === maxFingers && !ended) {
                var dy = start.y - cur.y, dx = cur.x - start.x;
                if (!sliding && Date.now() - tCount > 150
                        && Math.abs(dy) > 28 * Theme.u && Math.abs(dy) > 1.5 * Math.abs(dx)) {
                    sliding = mode; start = cur; sent = -1;
                    if (mode === "dim") slideStart = Panel.on ? Panel.level : 0;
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
            if (sliding === "dim") Panel.setLevel(slideValue);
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
                if (act && Panel.run(act, win)) { toast = act === "load.toggle" ? (Panel.name || "Light") : act.replace(/^.*[.:]/, "").replace(/_/g, " "); toastTimer.restart(); }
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
            width: 220 * Theme.u; height: gest.sliding ? 220 * Theme.u : 64 * Theme.u; radius: 28 * Theme.u
            color: "#e6181b21"; border.color: Theme.border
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
                        text: gest.sliding === "volume" ? "Speakers" : Panel.name }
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
    Doorbell { anchors.fill: parent; z: 120; onUnattended: win.openStartDestinationIfAsleep() }
    // Ring Alarm arm / disarm pad (opened from the alarm line on the Home header).
    AlarmPad { anchors.fill: parent; z: 115 }
    // The PIN for unlocking, over the camera pop-up too.
    PinPad { anchors.fill: parent; z: 121 }

    // Physical slider strips: names and levels while one is touched (also over the photos).
    StripOverlay { anchors.centerIn: parent; z: 118; opacity: win.displayState === "asleep" ? 0 : 1 }

    // Daytime idle: photo slideshow (display state "photos", see ha-kiosk-display.sh).
    Screensaver {
        id: saver
        anchors.fill: parent; z: 90
        active: win.displayState === "photos"
        visible: active
        weatherEntity: win.layout.weather || ""
    }
    Item {
        id: shut
        anchors.fill: parent; z: 100
        visible: win.displayState === "asleep" || win.displayState === "photos" || justWoken.running
        MultiPointTouchArea { anchors.fill: parent; mouseEnabled: true }
        MouseArea { anchors.fill: parent; onPressed: wakeLook.restart() }
    }
    onCurrentChanged: if (destinations.currentIndex !== current) destinations.currentIndex = current
    property string _prevDisplay: "awake"
    onDisplayStateChanged: {
        openStartDestinationIfAsleep();  // so that the start destination is open when the panel wakes
        if (displayState === "awake" && _prevDisplay !== "awake") { wakeFx.restart(); Ha.checkNow(); }
        _prevDisplay = displayState;
    }
    Timer { id: wakeFx; interval: 350; onTriggered: Panel.woke() }   // after the screen is lit

    // Full-screen weather, opened by tapping the Home sky; closes on idle like other overlays.
    Loader {
        id: weatherApp
        anchors.fill: parent; z: 112
        active: false
        source: "WeatherApp.qml"
        onLoaded: { item.weatherEntity = Qt.binding(function () { return win.layout.weather || ""; });
                    item.closed.connect(function () { weatherApp.active = false; }); }
        Connections { target: Panel
            function onShowWeather() { if (win.layout.weather) weatherApp.active = true; }
            function onGoHome() { weatherApp.active = false; } }
    }

    // Idle: after 2 minutes without a touch, go back to the start destination and scroll all to the top.
    // The 2 minutes start again when a camera is closed.
    Timer { id: idleHome; interval: 120000; running: true; onTriggered: win.openStartDestination() }
    Connections { target: Panel; function onCameraOpenChanged() { if (!Panel.cameraOpen) idleHome.restart(); } }
}
