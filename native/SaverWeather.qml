// The weather on the screensaver, from the layout's weather entity. SCREENSAVER_WEATHER=0 hides it.
// What a widget of the foreground is: see SaverForeground.qml. SCREENSAVER_WEATHER_FORM:
//   large     icon and temperature, and under them the condition and today's high and low
//   small     a smaller icon and the temperature
//   text      temperature, condition, high, and low in small text
//   hours     the next five hours, each with its icon and temperature
//   days      five days from today, each with its icon, high, and low
import QtQuick 2.15
import "."

Item {
    id: weather
    readonly property string key: "WEATHER"
    readonly property string home: "bottom_outer_right"
    readonly property var forms: ["large", "small", "text", "hours", "days"]
    property string form: "large"
    property bool active: false
    property bool on: true
    readonly property bool has: on && (table ? shown.length > 0 : w !== null && w.state !== "unavailable")
    property color ink: "#ffffff"
    property color faint: ink
    property string side: "right"
    property int step: 0
    property int lines: 0
    property date now: new Date()
    function read(settings) { on = settings.on("SCREENSAVER_WEATHER"); }

    property string entity: ""
    property var w: null
    property var list: []                        // the forecast: of hours for the form "hours", else of days
    readonly property var today: list.length ? list[0] : null
    readonly property bool table: form === "hours" || form === "days"
    readonly property var shown: !table ? [] : list.filter(function (e) {
        return weather.form === "days" || new Date(e.datetime) > weather.now; }).slice(0, 5)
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
    readonly property bool asking: active && on && entity !== ""
    onAskingChanged: load()
    onEntityChanged: load()
    onFormChanged: { list = []; load(); }
    function load() {
        w = entity ? Ha.get(entity) : null;
        var asked = form;
        if (asking && form !== "small") Ha.getForecast(entity, form === "hours" ? "hourly" : "daily", function (l) {
            if (weather.form === asked) weather.list = l; });
    }
    Connections {
        target: Ha
        function onEntityUpdated(id) { if (weather.asking && id === weather.entity) weather.w = Ha.get(id); }
        // Home Assistant may have had no forecast yet when it had just started.
        function onAllLoaded() { if (weather.asking && !weather.list.length) weather.load(); }
    }
    Timer { interval: 30 * 60 * 1000; running: weather.asking; repeat: true; onTriggered: weather.load() }

    readonly property string sky: w ? cond(w.state) : ""
    readonly property string highLow: today && today.templow !== undefined
        ? Math.round(today.temperature) + "° / " + Math.round(today.templow) + "°" : ""
    readonly property string degrees: w && w.attributes.temperature !== undefined ? Math.round(w.attributes.temperature) + "°" : ""
    readonly property bool large: form === "large"
    readonly property int footLines: large ? (step > 0 && highLow ? 2 : 1) : 0
    readonly property real narrow: Math.max(skyWord.advanceWidth, highLowWord.advanceWidth)
    readonly property real head: large ? top.implicitWidth : 0
    readonly property var feet: large ? [whole.advanceWidth, narrow, narrow] : form === "text" ? [narrow] : undefined
    readonly property var widths: table ? [shown.length * 62 * Theme.u] : !feet ? [top.implicitWidth]
                                        : feet.map(function (w) { return Math.max(w, weather.head); })
    readonly property int align: side === "right" ? Text.AlignRight : side === "center" ? Text.AlignHCenter : Text.AlignLeft
    implicitHeight: table ? row.implicitHeight : column.implicitHeight
    TextMetrics { id: whole; font: line.font; text: weather.sky + (weather.highLow ? "  ·  " + weather.highLow : "") }
    TextMetrics { id: skyWord; font: line.font
                  text: weather.large ? weather.sky : [weather.degrees, weather.sky.toLowerCase()].filter(String).join(", ") }
    TextMetrics { id: highLowWord; font: line.font; text: weather.highLow }

    Column {
        id: column
        visible: !weather.table
        width: parent.width
        spacing: 2 * Theme.u
        Row {
            id: top
            visible: weather.form !== "text"
            x: weather.side === "right" ? parent.width - width : weather.side === "center" ? (parent.width - width) / 2 : 0
            spacing: (weather.degrees.length > 3 ? 2 : 8) * Theme.u     // 100° just fits beside the time
            Icon { size: weather.large ? 44 : 30; color: weather.ink; anchors.verticalCenter: parent.verticalCenter
                   name: weather.w ? (weather.condIcon[weather.w.state] || "weather-cloudy") : "weather-cloudy" }
            Label { size: weather.large ? 48 : 32; font.weight: Theme.clockWeight; color: weather.ink; text: weather.degrees }
        }
        Label { id: line; visible: weather.form !== "small"; width: parent.width; elide: Text.ElideNone
                horizontalAlignment: weather.align
                size: 16; color: weather.faint
                text: !weather.large ? skyWord.text + (weather.highLow ? "\n" + weather.highLow : "")
                      : (weather.footLines === 2 ? weather.sky + "\n" + weather.highLow : whole.text) + "\n".repeat(Math.max(0, weather.lines - weather.footLines)) }
    }

    component Cell: Label { width: parent.width; horizontalAlignment: Text.AlignHCenter; size: 16; color: weather.faint }
    Row {
        id: row
        visible: weather.table
        Repeater {
            model: weather.shown
            Column {
                readonly property date at: new Date(modelData.datetime)
                width: weather.width / Math.max(1, weather.shown.length)
                spacing: 3 * Theme.u
                Cell { text: weather.form === "days" ? Qt.formatDate(at, "ddd") : Qt.formatTime(at, "h AP").replace(/\s*[AP]M$/i, "") }
                Icon { anchors.horizontalCenter: parent.horizontalCenter; size: 30; color: weather.ink
                       name: weather.condIcon[modelData.condition] || "weather-cloudy" }
                Cell { color: weather.ink; text: modelData.temperature !== undefined ? Math.round(modelData.temperature) + "°" : "" }
                Cell { visible: weather.form === "days"; text: modelData.templow !== undefined ? Math.round(modelData.templow) + "°" : "" }
            }
        }
    }
}
