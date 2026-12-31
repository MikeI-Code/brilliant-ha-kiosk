// Background of the screensaver: the color or gradient of SCREENSAVER_COLOR, black unless set.
// SaverDrift.qml reads its colors with it too, from a setting of its own (`key`).
// What a background is: see Screensaver.qml.
import QtQuick 2.15
import "."

Item {
    id: color
    // One color, or the two to four of a gradient and the direction it runs in, in degrees as in CSS
    // (180: top to bottom).
    property var colors: ["#000000"]
    property int angle: 180
    property string key: "SCREENSAVER_COLOR"
    property string unset: "#000000"     // while the setting has no color, or none that is one
    property var settings: null          // as last read
    property var refused: null           // the setting that was last reported as no color

    // "theme" is the background of the kiosk's own screens: the theme's, gradient and all, where there
    // are themes (Theme.style). Anything that is no color or gradient is `unset`, and the log says so once.
    function read(settings) {
        var one = "#[0-9a-f]{6}", to = 180, text = settings.get(key);
        color.settings = settings;
        if (text === null) text = unset;
        if (/^[Tt]heme$/.test(text)) text = themeColor();
        if (!RegExp("^" + one + "(( " + one + "){1,3} \\d{1,3})?$", "i").test(text)) {
            if (text !== refused)
                console.log("screensaver: " + key + " is not a color or gradient, showing " + (unset === "#000000" ? "black" : unset) + ": " + text.slice(0, 40));
            refused = text; text = unset;
        } else refused = null;
        var parts = text.split(" ");
        if (parts.length > 1) to = parseInt(parts.pop());
        if (parts.join() !== colors.join()) colors = parts;
        angle = to;
    }
    function themeColor() {
        var style = Theme.style;
        return !style ? String(Theme.bg) : style.colors.join(" ") + (style.colors.length > 1 ? " " + style.angle : "");
    }
    // main.qml may take a new theme from the settings files after read() has looked at them.
    readonly property string themed: themeColor()
    onThemedChanged: if (settings) read(settings)
    // Black or white, whichever is easier to read on the color at this place (0 to 1, from the top left).
    function ink(x, y) {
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

    GradientFill { anchors.fill: parent; colors: color.colors; angle: color.angle }
}
