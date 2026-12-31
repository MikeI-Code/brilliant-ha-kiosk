// The screensaver: one background over the whole screen, and the foreground with the widgets.
// Shown while the display state is "photos"; the waking tap is swallowed by main.qml.
//
// Background: SCREENSAVER_BACKGROUND, a name of `backgrounds`. Each is a file of its own that exists only while
// the screensaver shows, so it needs no switch to stop its timers. It fills the screen and has
//   function read(settings)       called when it is there, and when the settings may have changed. `settings` is
//                                 what Ha.settings() gives. Called again with nothing new, it must change nothing
//   function ink(x, y)            the text color that can be read at this place (0 to 1 from the top left):
//                                 "#ffffff" or "#000000", one for the whole time where the background moves
// and, only if it moves all the time:
//   property bool moving          true: the pages under it are not drawn, or every picture would draw them again
// and, only if it has texts of its own to keep out of the way:
//   property real quietTop, quietBottom    how far the foreground reaches in from the edge, in pixels. Set here
// It draws its whole picture. Only the foreground darkens anything for its texts (SCREENSAVER_SHADE).
// To add one: its file, its name in `backgrounds`, and the option in ha-kiosk-mqtt.py.
//
// Foreground: SaverForeground.qml says what a widget is.
import QtQuick 2.15
import "."

Rectangle {
    id: ss
    color: "black"
    property bool active: false
    property string weatherEntity: ""

    readonly property var backgrounds: ({ photos: "SaverPhotos.qml", color: "SaverColor.qml", moving_gradient: "SaverDrift.qml", starfield: "SaverStars.qml", rain: "SaverRain.qml", snow: "SaverSnow.qml" })
    property string background: "photos"
    property var unknown: null           // the SCREENSAVER_BACKGROUND that was last reported as none
    property var settings: null          // as last read
    property bool showing: false         // active, and the settings are read
    readonly property bool covers: showing && back.item !== null && back.item.moving === true

    // A background that is none is photos, and the log says so once.
    function known(name) {
        name = (name || "photos").split(" ")[0];
        if (backgrounds[name]) { unknown = null; return name; }
        if (name !== unknown)
            console.log("screensaver: SCREENSAVER_BACKGROUND is not " + Object.keys(backgrounds).join(", ") + ", showing photos: " + name.slice(0, 40));
        unknown = name;
        return "photos";
    }
    function read() {
        settings = Ha.settings();
        background = known(settings.get("SCREENSAVER_BACKGROUND"));
        front.read(settings);
        if (back.item) back.item.read(settings);
    }
    onActiveChanged: {
        if (active) read();
        showing = active;
    }

    Loader {
        id: back
        anchors.fill: parent
        active: ss.showing
        source: ss.backgrounds[ss.background]
        onLoaded: {
            item.read(ss.settings);
            if (item.quietTop !== undefined) item.quietTop = Qt.binding(function () { return front.reachTop; });
            if (item.quietBottom !== undefined) item.quietBottom = Qt.binding(function () { return front.reachBottom; });
        }
    }
    SaverForeground {
        id: front
        anchors.fill: parent
        active: ss.showing && on
        weatherEntity: ss.weatherEntity
        inkAt: function (x, y) { return back.item ? back.item.ink(x, y) : "#ffffff"; }
    }

    // What is being chosen in Home Assistant is seen on the panel meanwhile: the settings are read again when
    // the bridge says that a settings file was written (Panel.kindChanged), and only without that every 5 s.
    Connections {
        target: Panel
        function onKindChanged(kind) { if (kind === "settings" && ss.showing) ss.read(); }
    }
    Timer { interval: 5000; running: ss.showing && !Panel.told.settings; repeat: true; onTriggered: ss.read() }
}
