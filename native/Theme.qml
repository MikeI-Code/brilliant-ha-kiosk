pragma Singleton
import QtQuick 2.15
import "Style.mjs" as Style

QtObject {
    id: theme_
    // 1 "u" = one CSS-ish pixel on a 360-wide layout; set from the screen width at startup.
    property real u: 2
    // TEXT_SCALE in kiosk.env (or the HA "Text size" select): enlarges ordinary text. Labels of
    // size 28 and up (clock, header temperature, screensaver) are already large and stay put.
    property real textScale: 1
    // Extra height a box needs at the current TEXT_SCALE for text lines totalling px (in u) of font size.
    // Large text (1.25 and up): views drop secondary words so the essentials fit.
    readonly property bool compact: textScale >= 1.25
    function grow(px) { return Math.round((textScale - 1) * px * 1.4 * u); }

    // UI_THEME and UI_STYLE (Home Assistant's "Theme" and "Custom theme"): every color and shape comes from
    // Style.mjs, which the Appearance page in Home Assistant draws its preview with too.
    property string theme: "default"
    property string custom: ""
    readonly property var style: Style.resolve(theme, custom)

    readonly property color bg: style.base         // the middle of a gradient (GradientFill draws all of it)
    readonly property color low: style.low         // the background just above the tab bar
    readonly property color bar: style.bar
    readonly property color card: style.card
    readonly property color cardPressed: style.cardPressed
    readonly property color sheet: alpha(card, 0.9)     // a card over other things
    readonly property color border: style.border
    readonly property color track: style.track
    readonly property color text: style.text
    readonly property color textDim: style.dim     // secondary text: readable from across the room
    readonly property color textFaint: style.faint
    readonly property color amber: style.accent    // what is on; amber unless the theme says otherwise
    readonly property color amberSoft: style.accentSoft
    readonly property color onTint: style.onTint   // whole-card tint when something is on
    readonly property color blue: style.blue
    readonly property color blueSoft: style.blueSoft
    readonly property color onBlue: style.onBlue   // text on a field of blue
    readonly property color orange: style.orange
    readonly property color green: style.green
    readonly property color greenSoft: style.greenSoft
    readonly property color red: style.red
    readonly property color redSoft: style.redSoft
    readonly property color onRed: style.onRed
    readonly property color rain: style.rain
    // The same names for what stands on the weather sky or on black, which are dark in every theme.
    readonly property QtObject over: QtObject {
        readonly property color text: theme_.style.over.text
        readonly property color textDim: theme_.style.over.dim
        readonly property color amber: theme_.style.over.accent
        readonly property color green: theme_.style.over.green
        readonly property color red: theme_.style.over.red
        readonly property color blue: theme_.style.over.blue
    }
    function alpha(c, a) { return Qt.rgba(c.r, c.g, c.b, a); }

    readonly property real radius: style.radius * u
    // The corners of what is inside a card or smaller: px where cards have the 18 of the default theme.
    function corner(px) { return px * u * style.radius / 18; }
    readonly property real line: style.line > 0 ? Math.max(1, style.line * u) : 0    // the border of a card
    readonly property real gap: style.gap * u
    readonly property real pad: 14 * u

    property FontLoader iconFont: FontLoader { source: "fonts/materialdesignicons-webfont.ttf" }
    readonly property string font: "Open Sans"
}
