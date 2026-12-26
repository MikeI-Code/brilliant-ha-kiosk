// Photo screensaver: crossfading slideshow of the panel's photos with a clock and current weather.
// Weather comes from the layout's weather entity; SCREENSAVER_WEATHER=0 in kiosk.env hides it.
// Playlist: /run/ha-kiosk-display/photos.txt (written by ha-kiosk-display.sh).
// STOCK_ART=color: the color or gradient of SCREENSAVER_COLOR instead of photos.
// Shown while the display state is "photos", and behind a dark screen that movement lights with
// the photos; the waking tap is swallowed by main.qml.
import QtQuick 2.15
import "."

Rectangle {
    id: ss
    color: "black"
    property bool active: false
    // The screen is off. The first photo waits here for a movement to light it (main.qml).
    property bool dark: false
    property int photoSecs: 15
    property var photos: []
    property int pos: 0
    property bool frontIsA: true
    property date now: new Date()
    property string weatherEntity: ""
    property bool showWeather: true
    property var w: null
    property var today: null
    // Instead of photos: one color, or the two to four of a gradient and the direction it runs in,
    // in degrees as in CSS (180: top to bottom). Empty: photos.
    property var colors: []
    property int angle: 180
    readonly property bool plain: colors.length > 0
    readonly property string inkLeft: plain ? inkAt(0.2, 0.88) : "white"    // of the clock
    readonly property string inkRight: plain ? inkAt(0.8, 0.88) : "white"   // of the weather
    readonly property var condIcon: ({
        "clear-night": "weather-night", "cloudy": "weather-cloudy", "exceptional": "alert-circle-outline",
        "fog": "weather-fog", "hail": "weather-hail", "lightning": "weather-lightning",
        "lightning-rainy": "weather-lightning-rainy", "partlycloudy": "weather-partly-cloudy",
        "pouring": "weather-pouring", "rainy": "weather-rainy", "snowy": "weather-snowy",
        "snowy-rainy": "weather-snowy-rainy", "sunny": "weather-sunny", "windy": "weather-windy",
        "windy-variant": "weather-windy-variant" })
    readonly property var condText: ({
        "clear-night": "Clear", "partlycloudy": "Partly cloudy", "lightning-rainy": "Storms",
        "snowy-rainy": "Sleet", "windy-variant": "Windy", "exceptional": "Alert" })
    function cond(s) { return condText[s] || (s ? s.charAt(0).toUpperCase() + s.slice(1) : ""); }
    function loadWeather() {
        w = weatherEntity ? Ha.get(weatherEntity) : null;
        if (!weatherEntity || !showWeather) return;
        Ha.getForecast(weatherEntity, "daily", function (l) { ss.today = l.length ? l[0] : null; });
    }
    Connections {
        target: Ha
        function onEntityUpdated(id) { if (ss.active && id === ss.weatherEntity) ss.w = Ha.get(id); }
    }

    function shuffle(a) {
        for (var i = a.length - 1; i > 0; i--) {
            var j = Math.floor(Math.random() * (i + 1)); var t = a[i]; a[i] = a[j]; a[j] = t;
        }
        return a;
    }
    function readColor(conf) {
        var one = "#[0-9a-f]{6}", text = String(conf.SCREENSAVER_COLOR || "");
        if (!RegExp("^" + one + "(( " + one + "){1,3} \\d{1,3})?$", "i").test(text)) text = "#000000";
        var parts = text.split(" "), to = parts.length > 1 ? parseInt(parts.pop()) : 180;
        if (conf.STOCK_ART !== "color") parts = [];   // "off", from older versions: photos, or black
        if (parts.join() !== colors.join()) colors = parts;
        angle = to;
    }
    // Black or white, whichever is easier to read on the color at this place (0 to 1, from the top left).
    function inkAt(x, y) {
        var a = angle * Math.PI / 180, sin = Math.sin(a), cos = Math.cos(a);
        var across = Math.abs(width * sin) + Math.abs(height * cos);
        var along = across > 0 ? 0.5 + ((x - 0.5) * width * sin - (y - 0.5) * height * cos) / across : 0;
        var at = Math.max(0, Math.min(1, along)) * (colors.length - 1), i = Math.floor(at);
        var from = colors[i], to = colors[Math.min(i + 1, colors.length - 1)], light = 0;
        [0.2126, 0.7152, 0.0722].forEach(function (share, k) {
            var one = parseInt(from.substr(1 + 2 * k, 2), 16), two = parseInt(to.substr(1 + 2 * k, 2), 16);
            var c = (one + (two - one) * (at - i)) / 255;
            light += share * (c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
        });
        return light > 0.179 ? "black" : "white";
    }
    function load() {
        // Home Assistant's "Seconds per photo" and "Screensaver weather" write these two to
        // overrides.env, where a value wins over kiosk.env. Read each time the screensaver starts.
        var conf = Ha.settings();
        var m = /^\d+/.exec(conf.PHOTO_SECS || ""); if (m) photoSecs = Math.max(5, parseInt(m[0]));
        showWeather = !/^(0|off|false|no)\b/i.test(conf.SCREENSAVER_WEATHER || "");
        readColor(conf);
        var list = Ha.readFile("/run/ha-kiosk-display/photos.txt").split("\n")
                     .map(function (s) { return s.trim(); }).filter(function (s) { return s !== ""; });
        photos = shuffle(list); pos = 0;
        console.log("screensaver: " + photos.length + " photos, " + photoSecs + "s each");
    }
    // Load the next photo into the hidden image; it fades in once decoded.
    function advance() {
        if (photos.length === 0) return;
        var back = frontIsA ? imgB : imgA;
        back.source = "file://" + photos[pos % photos.length];
        pos = (pos + 1) % photos.length;
        if (pos === 0) photos = shuffle(photos);
    }
    function swapIfReady(img) {
        if (img.status !== Image.Ready || img === (frontIsA ? imgA : imgB)) return;
        frontIsA = (img === imgA);
    }

    onActiveChanged: {
        if (active) { load(); loadWeather(); imgA.source = ""; imgB.source = ""; frontIsA = false; advance(); }
        else { imgA.source = ""; imgB.source = ""; }   // free the decoded images
    }

    // Each time the screen goes dark the next photo gets ready.
    onDarkChanged: {
        if (!active) return;
        if (!dark) { if (plain) readColor(Ha.settings()); }
        else if ((frontIsA ? imgA : imgB).status === Image.Ready) advance();
    }

    Image {
        id: imgA
        anchors.fill: parent
        fillMode: Image.PreserveAspectCrop
        asynchronous: true; cache: false
        autoTransform: true
        sourceSize: Qt.size(ss.width, ss.height)
        opacity: ss.frontIsA ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 1200; easing.type: Easing.InOutQuad } }
        onStatusChanged: ss.swapIfReady(imgA)
    }
    Image {
        id: imgB
        anchors.fill: parent
        fillMode: Image.PreserveAspectCrop
        asynchronous: true; cache: false
        autoTransform: true
        sourceSize: Qt.size(ss.width, ss.height)
        opacity: ss.frontIsA ? 0 : 1
        Behavior on opacity { NumberAnimation { duration: 1200; easing.type: Easing.InOutQuad } }
        onStatusChanged: ss.swapIfReady(imgB)
    }

    GradientFill { anchors.fill: parent; visible: ss.plain; colors: ss.colors; angle: ss.angle }

    // Clock over a soft gradient so it reads on bright photos.
    Rectangle {
        visible: !ss.plain
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: 220 * Theme.u
        gradient: Gradient {
            GradientStop { position: 0.0; color: "#00000000" }
            GradientStop { position: 1.0; color: "#99000000" }
        }
    }
    Column {
        anchors { left: parent.left; bottom: parent.bottom; leftMargin: 24 * Theme.u; bottomMargin: 28 * Theme.u }
        Label { size: 64; font.weight: Font.Light; color: ss.inkLeft
                text: Qt.formatTime(ss.now, "h:mm AP").replace(/\s*[AP]M$/i, "") }
        Label { size: 16; color: ss.plain ? ss.inkLeft : "#e0e0e0"; text: Qt.formatDate(ss.now, "dddd, MMMM d") }
    }
    Column {
        visible: ss.showWeather && ss.w !== null && ss.w.state !== "unavailable"
        anchors { right: parent.right; bottom: parent.bottom; rightMargin: 24 * Theme.u; bottomMargin: 28 * Theme.u }
        spacing: 2 * Theme.u
        Row {
            anchors.right: parent.right; spacing: 8 * Theme.u
            Icon { size: 44; color: ss.inkRight; anchors.verticalCenter: parent.verticalCenter
                   name: ss.w ? (ss.condIcon[ss.w.state] || "weather-cloudy") : "weather-cloudy" }
            Label { size: 48; font.weight: Font.Light; color: ss.inkRight
                    text: ss.w && ss.w.attributes.temperature !== undefined ? Math.round(ss.w.attributes.temperature) + "°" : "" }
        }
        Label { anchors.right: parent.right; size: 16; color: ss.plain ? ss.inkRight : "#e0e0e0"
                text: ss.w ? ss.cond(ss.w.state) + (ss.today && ss.today.templow !== undefined
                      ? "  ·  " + Math.round(ss.today.temperature) + "° / " + Math.round(ss.today.templow) + "°" : "") : "" }
    }

    Timer { interval: ss.photoSecs * 1000; running: ss.active && !ss.dark; repeat: true; onTriggered: ss.advance() }
    Timer { interval: 1000; running: ss.active; repeat: true; triggeredOnStart: true; onTriggered: ss.now = new Date() }
    Timer { interval: 30 * 60 * 1000; running: ss.active; repeat: true; onTriggered: ss.loadWeather() }
    // A color being chosen in Home Assistant is seen on the panel meanwhile.
    Timer { interval: 3000; running: ss.active && ss.plain && !ss.dark; repeat: true; onTriggered: ss.readColor(Ha.settings()) }
}
