// Photo screensaver: crossfading slideshow of the panel's photos with a clock and current weather.
// Weather comes from the layout's weather entity; SCREENSAVER_WEATHER=0 in kiosk.env hides it.
// Playlist: /run/ha-kiosk-display/photos.txt (written by ha-kiosk-display.sh).
// SCREENSAVER_BACKGROUND: photos (default), or color: the color or gradient of SCREENSAVER_COLOR
// instead, black unless set. The playlist is there either way.
// Shown while the display state is "photos"; the waking tap is swallowed by main.qml.
import QtQuick 2.15
import "."

Rectangle {
    id: ss
    color: "black"
    property bool active: false
    property int photoSecs: 15
    property var photos: []
    property int pos: 0
    property bool frontIsA: true
    property date now: minute.now
    property string weatherEntity: ""
    property bool showWeather: true
    property var w: null
    property var today: null
    // Instead of photos: one color, or the two to four of a gradient and the direction it runs in,
    // in degrees as in CSS (180: top to bottom). Empty: photos.
    property var colors: []
    property int angle: 180
    property var refused: null           // the SCREENSAVER_COLOR that was last reported as no color
    property var unknown: null           // the SCREENSAVER_BACKGROUND that was last reported as none
    readonly property bool plain: colors.length > 0
    readonly property string inkLeft: plain ? inkAt(0.2, 0.88) : "#ffffff"     // of the clock
    readonly property string inkRight: plain ? inkAt(0.8, 0.88) : "#ffffff"    // of the weather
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

    // The date and the line of the weather stand side by side. Where they are too wide for that, the
    // weather is written in two lines, and with larger text the date as well.
    readonly property bool weatherShown: showWeather && w !== null && w.state !== "unavailable"
    readonly property string sky: w ? cond(w.state) : ""
    readonly property string highLow: today && today.templow !== undefined
        ? Math.round(today.temperature) + "° / " + Math.round(today.templow) + "°" : ""
    readonly property int split: weatherShown
        ? splitUp(width - 48 * Theme.u, 12 * Theme.u, wholeDate.advanceWidth, wholeSky.advanceWidth, skyWord.advanceWidth) : 0
    // 0: a line each, 1: the weather in two, 2: both in two. room: between the edges, gap: the least between the texts.
    function splitUp(room, gap, date, sky, word) {
        return date + sky + 2 * gap <= room ? 0 : date + word + gap <= room ? (sky > word ? 1 : 0) : 2;
    }
    TextMetrics { id: wholeDate; font: dateLine.font; text: Qt.formatDate(ss.now, "dddd, MMMM d") }
    TextMetrics { id: wholeSky; font: skyLine.font; text: ss.sky + (ss.highLow ? "  ·  " + ss.highLow : "") }
    TextMetrics { id: skyWord; font: skyLine.font; text: ss.sky }

    function shuffle(a) {
        for (var i = a.length - 1; i > 0; i--) {
            var j = Math.floor(Math.random() * (i + 1)); var t = a[i]; a[i] = a[j]; a[j] = t;
        }
        return a;
    }
    // SCREENSAVER_BACKGROUND and SCREENSAVER_COLOR, from overrides.env first. A setting's whole value counts, with
    // its spaces, less one pair of quotes around it, and the last line of a file, as everywhere.
    // "theme" is the background of the kiosk's own screens: the theme's, gradient and all, where there
    // are themes (Theme.style). Anything that is no color or gradient is black, any other background is
    // photos, and the log says so once.
    function readColor() {
        var files = [Ha.readFile("/var/lib/ha-kiosk/overrides.env"), Ha.readFile("/etc/ha-kiosk/kiosk.env")];
        function setting(key) {
            for (var i = 0; i < files.length; i++) {
                var re = new RegExp("^" + key + "=(.*)$", "gm"), m, found = null;
                while ((m = re.exec(files[i])) !== null) found = m[1];
                if (found !== null) return found.trim().replace(/^(["'])(.*)\1$/, "$2");
            }
            return null;
        }
        var parts = [], to = 180, one = "#[0-9a-f]{6}";
        var kind = (setting("SCREENSAVER_BACKGROUND") || "photos").split(" ")[0];
        if (kind === "photos" || kind === "color") unknown = null;
        else if (kind !== unknown) {
            console.log("screensaver: SCREENSAVER_BACKGROUND is not photos or color, showing photos: " + kind.slice(0, 40));
            unknown = kind;
        }
        if (kind === "color") {
            var text = setting("SCREENSAVER_COLOR");
            if (text === null) text = "#000000";
            if (/^[Tt]heme$/.test(text)) text = themeColor();
            if (!RegExp("^" + one + "(( " + one + "){1,3} \\d{1,3})?$", "i").test(text)) {
                if (text !== refused)
                    console.log("screensaver: SCREENSAVER_COLOR is not a color or gradient, showing black: " + text.slice(0, 40));
                refused = text; text = "#000000";
            } else refused = null;
            parts = text.split(" ");
            if (parts.length > 1) to = parseInt(parts.pop());
        }
        if (parts.join() !== colors.join()) colors = parts;
        angle = to;
    }
    function themeColor() {
        var style = Theme.style;
        return !style ? String(Theme.bg) : style.colors.join(" ") + (style.colors.length > 1 ? " " + style.angle : "");
    }
    // main.qml may take a new theme from the settings files after readColor() has looked at them.
    readonly property string themed: themeColor()
    onThemedChanged: if (active && plain) readAgain()
    // While the screensaver shows: the color as it is now, and the photos if they come or go with it.
    function readAgain() {
        var was = plain;
        readColor();
        if (plain !== was) start();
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
        return light > 0.179 ? "#000000" : "#ffffff";
    }
    function load() {
        // Home Assistant can set both ("Seconds per photo", "Screensaver weather"): it writes them to
        // overrides.env, where a value wins over kiosk.env. Read each time the screensaver starts.
        var env = Ha.readFile("/etc/ha-kiosk/kiosk.env"), over = Ha.readFile("/var/lib/ha-kiosk/overrides.env");
        // The last line of a file counts: kiosk.env can be several files put together.
        function last(text, key) {
            var re = new RegExp("^" + key + "=[\"']?(\\w*)", "gm"), m, found = null;
            while ((m = re.exec(text)) !== null) found = m[1];
            return found;
        }
        var secs = last(over, "PHOTO_SECS"); if (secs === null) secs = last(env, "PHOTO_SECS");
        photoSecs = /^\d+/.test(secs || "") ? Math.max(5, parseInt(secs)) : 15;
        var weather = last(over, "SCREENSAVER_WEATHER");
        showWeather = weather !== null ? !/^(0|off|false|no)$/i.test(weather)
                                       : !/^SCREENSAVER_WEATHER=["']?(0|off|false|no)\b/mi.test(env);
        readColor();
    }
    function start() {
        var list = plain ? [] : Ha.readFile("/run/ha-kiosk-display/photos.txt").split("\n")
                     .map(function (s) { return s.trim(); }).filter(function (s) { return s !== ""; });
        photos = shuffle(list); pos = 0;
        console.log("screensaver: " + (plain ? "a color instead of photos" : photos.length + " photos, " + photoSecs + "s each"));
        imgA.source = ""; imgB.source = ""; frontIsA = false;
        advance();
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
        if (active) { load(); loadWeather(); start(); }
        else { imgA.source = ""; imgB.source = ""; }   // free the decoded images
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
        id: shade
        visible: !ss.plain
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        // With cards it reaches above them, and is as dark behind the first one as at the bottom.
        height: cards.has ? ss.height - cards.y + 90 * Theme.u : 220 * Theme.u
        gradient: Gradient {
            GradientStop { position: 0.0; color: "#00000000" }
            GradientStop { position: cards.has ? 90 * Theme.u / shade.height : 1; color: "#99000000" }
            GradientStop { position: 1.0; color: "#99000000" }
        }
    }
    SaverCards {
        id: cards
        readonly property real below: Math.max(clock.height, ss.weatherShown ? weather.height : 0) + 44 * Theme.u
        x: 24 * Theme.u; width: parent.width - 2 * x
        y: ss.height - below - height
        active: ss.active
        room: ss.height - below - 24 * Theme.u
        inkFor: function (at) { return ss.plain ? ss.inkAt(0.3, (cards.y + at) / ss.height) : "#ffffff"; }
    }
    Column {
        id: clock
        anchors { left: parent.left; bottom: parent.bottom; leftMargin: 24 * Theme.u; bottomMargin: 28 * Theme.u }
        Label { size: 64; font.weight: Theme.clockWeight; color: ss.inkLeft
                text: Qt.formatTime(ss.now, "h:mm AP").replace(/\s*[AP]M$/i, "") }
        Label { id: dateLine; size: 16; color: ss.plain ? ss.inkLeft : "#e0e0e0"
                // An empty second line keeps the clock level with the temperature.
                text: ss.split === 2 ? Qt.formatDate(ss.now, "dddd\nMMMM d") : wholeDate.text + (ss.split ? "\n" : "") }
    }
    Column {
        id: weather
        visible: ss.weatherShown
        anchors { right: parent.right; bottom: parent.bottom; rightMargin: 24 * Theme.u; bottomMargin: 28 * Theme.u }
        spacing: 2 * Theme.u
        Row {
            anchors.right: parent.right; spacing: 8 * Theme.u
            Icon { size: 44; color: ss.inkRight; anchors.verticalCenter: parent.verticalCenter
                   name: ss.w ? (ss.condIcon[ss.w.state] || "weather-cloudy") : "weather-cloudy" }
            Label { size: 48; font.weight: Theme.clockWeight; color: ss.inkRight
                    text: ss.w && ss.w.attributes.temperature !== undefined ? Math.round(ss.w.attributes.temperature) + "°" : "" }
        }
        Label { id: skyLine; anchors.right: parent.right; horizontalAlignment: Text.AlignRight
                size: 16; color: ss.plain ? ss.inkRight : "#e0e0e0"
                text: ss.split ? ss.sky + "\n" + ss.highLow : wholeSky.text }
    }

    Timer { interval: ss.photoSecs * 1000; running: ss.active && !ss.plain; repeat: true; onTriggered: ss.advance() }
    Minute { id: minute; running: ss.active }
    Timer { interval: 30 * 60 * 1000; running: ss.active; repeat: true; onTriggered: ss.loadWeather() }
    // A background or color being chosen in Home Assistant is seen on the panel meanwhile: both are read
    // again when the bridge says that a settings file was written (Panel.kindChanged), and only without
    // that every 5 s.
    Connections {
        target: Panel
        function onKindChanged(kind) { if (kind === "settings" && ss.active) ss.readAgain(); }
    }
    Timer { interval: 5000; running: ss.active && !Panel.told.settings; repeat: true; onTriggered: ss.readAgain() }
}
