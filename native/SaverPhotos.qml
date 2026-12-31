// Background of the screensaver: the panel's photos, one fading into the next.
// Playlist: /run/ha-kiosk-display/photos.txt (written by ha-kiosk-display.sh, whatever the background is).
// What a background is: see Screensaver.qml.
import QtQuick 2.15
import "."

Item {
    id: photos
    property int photoSecs: 15
    property var list: null              // null: not read yet
    property int pos: 0
    property bool frontIsA: false

    function read(settings) {
        var secs = settings.get("PHOTO_SECS");
        photoSecs = /^\d+/.test(secs || "") ? Math.max(5, parseInt(secs)) : 15;
        if (list === null) start();
    }
    function ink(x, y) { return "#ffffff"; }

    function start() {
        list = shuffle(Ha.readFile("/run/ha-kiosk-display/photos.txt").split("\n")
                       .map(function (s) { return s.trim(); }).filter(function (s) { return s !== ""; }));
        console.log("screensaver: " + list.length + " photos, " + photoSecs + "s each");
        advance();
    }
    function shuffle(a) {
        for (var i = a.length - 1; i > 0; i--) {
            var j = Math.floor(Math.random() * (i + 1)); var t = a[i]; a[i] = a[j]; a[j] = t;
        }
        return a;
    }
    // Load the next photo into the hidden image; it fades in once decoded.
    function advance() {
        if (list.length === 0) return;
        var back = frontIsA ? imgB : imgA;
        back.source = "file://" + list[pos % list.length];
        pos = (pos + 1) % list.length;
        if (pos === 0) list = shuffle(list);
    }
    function swapIfReady(img) {
        if (img.status !== Image.Ready || img === (frontIsA ? imgA : imgB)) return;
        frontIsA = (img === imgA);
    }

    Image {
        id: imgA
        anchors.fill: parent
        fillMode: Image.PreserveAspectCrop
        asynchronous: true; cache: false
        autoTransform: true
        sourceSize: Qt.size(photos.width, photos.height)
        opacity: photos.frontIsA ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 1200; easing.type: Easing.InOutQuad } }
        onStatusChanged: photos.swapIfReady(imgA)
    }
    Image {
        id: imgB
        anchors.fill: parent
        fillMode: Image.PreserveAspectCrop
        asynchronous: true; cache: false
        autoTransform: true
        sourceSize: Qt.size(photos.width, photos.height)
        opacity: photos.frontIsA ? 0 : 1
        Behavior on opacity { NumberAnimation { duration: 1200; easing.type: Easing.InOutQuad } }
        onStatusChanged: photos.swapIfReady(imgB)
    }

    Timer { interval: photos.photoSecs * 1000; running: true; repeat: true; onTriggered: photos.advance() }
}
