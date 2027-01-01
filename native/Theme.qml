pragma Singleton
import QtQuick 2.15

QtObject {
    // 1 "u" = one CSS-ish pixel on a 360-wide layout; set from the screen width at startup.
    property real u: 2
    // TEXT_SCALE in kiosk.env (or the HA "Text size" select): enlarges ordinary text. Labels of
    // size 28 and up (clock, header temperature, screensaver) are already large and stay put.
    property real textScale: 1
    // CLOCK_WEIGHT: thickness of the screensaver's time and temperature.
    property int clockWeight: Font.Light
    // Extra height a box needs at the current TEXT_SCALE for text lines totalling px (in u) of font size.
    // Large text (1.25 and up): views drop secondary words so the essentials fit.
    readonly property bool compact: textScale >= 1.25
    function grow(px) { return Math.round((textScale - 1) * px * 1.4 * u); }
    // Whether something `height` high at `top` of a scrolling page is in its window, which shows
    // `window` pixels from `scrolled` on, or within a quarter of a window of it (so that it is there
    // before it scrolls into sight). Qt draws what is outside too, and the graphics driver of the
    // i.MX6 panels takes about half a millisecond for every drawing command.
    function inView(top, height, scrolled, window) {
        return top + height > scrolled - window / 4 && top < scrolled + window * 1.25;
    }
    // `scrolled` in steps of an eighth of the window, to give to inView: the tiles of a page are then
    // asked whether they are in sight at each step, not at each pixel of a scroll. A step is within
    // inView's margin.
    function step(scrolled, window) {
        return window > 0 ? Math.floor(scrolled * 8 / window) * window / 8 : scrolled;
    }

    readonly property color bg: "#0e1013"
    readonly property color card: "#181b21"
    readonly property color cardPressed: "#22262e"
    readonly property color border: "#232730"
    readonly property color track: "#2a2f38"
    readonly property color text: "#eef0f3"
    readonly property color textDim: "#a3a9b4"     // secondary text: readable from across the room
    readonly property color textFaint: "#555b66"
    readonly property color amber: "#f5b54a"
    readonly property color amberSoft: "#3a2f1b"
    readonly property color onTint: "#231e16"      // whole-card tint when something is on
    readonly property color blue: "#5ec2e8"
    readonly property color blueSoft: "#1b3038"
    readonly property color orange: "#ff8a4c"
    readonly property color green: "#7bd88f"
    readonly property color red: "#ff6b6b"

    readonly property real radius: 18 * u
    readonly property real gap: 10 * u
    readonly property real pad: 14 * u

    property FontLoader iconFont: FontLoader { source: "fonts/materialdesignicons-webfont.ttf" }
    readonly property string font: "Open Sans"
}
