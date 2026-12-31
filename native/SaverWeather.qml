// The current weather on the screensaver: icon and temperature, and under them the condition and today's high
// and low. From the layout's weather entity; SCREENSAVER_WEATHER=0 hides it.
// What an item of the foreground is: see SaverForeground.qml.
import QtQuick 2.15
import "."

Item {
    id: weather
    readonly property string key: "WEATHER"
    readonly property string home: "bottom_outer_right"
    readonly property var forms: ["large"]
    property string form: "large"
    property bool active: false
    property bool on: true
    readonly property bool has: on && w !== null && w.state !== "unavailable"
    property color ink: "#ffffff"
    property color faint: ink
    property color shadow: "transparent"
    property string side: "right"
    property int step: 0
    property int lines: 0
    function read(settings) { on = settings.on("SCREENSAVER_WEATHER"); }

    property string entity: ""
    property var w: null
    property var today: null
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
    function load() {
        w = entity ? Ha.get(entity) : null;
        if (asking) Ha.getForecast(entity, "daily", function (l) { weather.today = l.length ? l[0] : null; });
    }
    Connections {
        target: Ha
        function onEntityUpdated(id) { if (weather.asking && id === weather.entity) weather.w = Ha.get(id); }
    }
    Timer { interval: 30 * 60 * 1000; running: weather.asking; repeat: true; onTriggered: weather.load() }

    readonly property string sky: w ? cond(w.state) : ""
    readonly property string highLow: today && today.templow !== undefined
        ? Math.round(today.temperature) + "° / " + Math.round(today.templow) + "°" : ""
    readonly property int footLines: step > 0 && highLow ? 2 : 1
    readonly property real narrow: Math.max(skyWord.advanceWidth, highLowWord.advanceWidth)
    readonly property var feet: [whole.advanceWidth, narrow, narrow]
    readonly property var widths: feet.map(function (w) { return Math.max(w, now.implicitWidth); })
    implicitHeight: column.implicitHeight
    TextMetrics { id: whole; font: line.font; text: weather.sky + (weather.highLow ? "  ·  " + weather.highLow : "") }
    TextMetrics { id: skyWord; font: line.font; text: weather.sky }
    TextMetrics { id: highLowWord; font: line.font; text: weather.highLow }

    Column {
        id: column
        width: parent.width
        spacing: 2 * Theme.u
        Row {
            id: now
            x: weather.side === "right" ? parent.width - width : weather.side === "center" ? (parent.width - width) / 2 : 0
            spacing: 8 * Theme.u
            Icon { size: 44; color: weather.ink; anchors.verticalCenter: parent.verticalCenter
                   name: weather.w ? (weather.condIcon[weather.w.state] || "weather-cloudy") : "weather-cloudy"
                   SaverShadow { shadow: weather.shadow } }
            Label { size: 48; font.weight: Theme.clockWeight; color: weather.ink
                    text: weather.w && weather.w.attributes.temperature !== undefined ? Math.round(weather.w.attributes.temperature) + "°" : ""
                    SaverShadow { shadow: weather.shadow } }
        }
        Label { id: line; width: parent.width; elide: Text.ElideNone
                horizontalAlignment: weather.side === "right" ? Text.AlignRight : weather.side === "center" ? Text.AlignHCenter : Text.AlignLeft
                size: 16; color: weather.faint
                text: (weather.footLines === 2 ? weather.sky + "\n" + weather.highLow : whole.text) + "\n".repeat(Math.max(0, weather.lines - weather.footLines))
                SaverShadow { shadow: weather.shadow } }
    }
}
