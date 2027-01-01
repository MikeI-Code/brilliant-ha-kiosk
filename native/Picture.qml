// A picture from the network that waits for its turn and then fades in.
//
// Fetching and decoding a picture takes the processors that an animation needs: on the i.MX6
// panels, pictures that began to load while the pages were swiped made the swipe jerky, or kept it
// from showing at all. So a picture begins to load only while the pages stand still
// (Panel.sliding), and those on a page take their turns from the top of the screen down, within
// a second. One that is there stays while the pages are swiped away.
// A new address (a camera's next still) loads into a second picture behind the one that shows, and
// takes its place when it has arrived, so nothing goes blank in between.
import QtQuick 2.15
import QtQuick.Window 2.15
import "."

Item {
    id: pic
    property string from: ""                  // its address; "" for none
    property bool keep: false                 // true: it stays when out of sight (album art); false: it is let go (a camera's still)
    property bool cache: true
    property size wanted: Qt.size(width, height)     // the size to decode it at; a height of 0: by its shape
    signal failed()                           // the newest address could not be loaded

    property bool go: false                   // its turn has come
    property int front: -1                    // which of the two shows; -1: none yet
    property int loading: -1                  // which of the two is loading
    property string shown: ""                 // the address that is there, or on its way

    // How long after the pages stand still a picture `down` pixels below the top of a screen that is
    // `screen` pixels high begins to load, in ms: the top one at once, the lowest after 0.9 s.
    function turnAfter(down, screen) {
        return Math.round(Math.max(0, Math.min(1, screen > 0 ? down / screen : 0)) * 900);
    }
    // Start or stop waiting for its turn, as it comes into sight, goes out of it, or the pages move.
    function arm() {
        if (!visible) {
            turn.stop();
            if (!keep) go = false;
            return;
        }
        if (go) return;
        if (Panel.sliding || from === "") { turn.stop(); return; }
        if (turn.running) return;
        turn.interval = 1 + turnAfter(mapToItem(null, 0, 0).y, Window.height);
        turn.start();
    }
    // Load `from` behind the picture that shows. Never begun while the pages are swiped: once they
    // stand again, this is called again. Nor while Home Assistant may not be asked for it (Ha.mayAsk):
    // what shows stays.
    function load() {
        var want = go ? from : "";
        if (want === shown) return;
        if (want === "") {
            shown = ""; front = -1; loading = -1; a.source = ""; b.source = "";
            return;
        }
        if (Panel.sliding || !Ha.mayAsk(want)) return;
        shown = want;
        loading = front === 0 ? 1 : 0;
        (loading === 0 ? a : b).source = want;
    }
    // One of the two has arrived, or failed.
    function arrived(which, status) {
        if (which !== loading) return;
        if (status === Image.Ready) {
            var first = front < 0;
            front = which; loading = -1;
            (which === 0 ? b : a).source = "";
            if (first) fade.restart();
        } else if (status === Image.Error) {
            loading = -1;
            failed();
        }
    }

    Timer { id: turn; onTriggered: pic.go = true }
    onVisibleChanged: if (pic) arm()         // pic is null while a page that is out of sight is deleted
    onFromChanged: { arm(); load(); }
    onGoChanged: load()
    Component.onCompleted: arm()
    Connections { target: Panel; function onSlidingChanged() { pic.arm(); pic.load(); } }
    Connections { target: Ha; function onStatesLoaded() { Qt.callLater(pic.load); } }     // once the tiles have the new address

    Image { id: a; anchors.fill: parent; asynchronous: true; cache: pic.cache; fillMode: Image.PreserveAspectCrop
            sourceSize: pic.wanted; visible: pic.front === 0; onStatusChanged: pic.arrived(0, status) }
    Image { id: b; anchors.fill: parent; asynchronous: true; cache: pic.cache; fillMode: Image.PreserveAspectCrop
            sourceSize: pic.wanted; visible: pic.front === 1; onStatusChanged: pic.arrived(1, status) }
    NumberAnimation { id: fade; target: pic; property: "opacity"; from: 0; to: 1; duration: 250 }
}
