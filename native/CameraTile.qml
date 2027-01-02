// Camera tile: a still image from a Home Assistant camera, refreshed while the page is on screen.
// Tap for the full-screen view (Doorbell.qml).
import QtQuick 2.15
import "."

Tile {
    id: t
    height: (width - 2 * Theme.pad) * 9 / 16 + 2 * Theme.pad + 30 * Theme.u + Theme.grow(14)
    property int tick: 0
    property bool warm: false             // still failed once: keep the stream running
    readonly property var stillSt: (t.tick, t.attrs, Ha.rev, Ha.get(Ha.stillEntity(entity)))  // ring-mqtt's fresh snapshot for Ring; re-read each refresh (the picture's token rotates)
    readonly property string pic: (stillSt && stillSt.attributes.entity_picture) || ""   // carries an access token
    readonly property string age: t.visible ? Ha.stillAge(entity, t.tick >= 0 ? Date.now() : 0, t.own ? t.shotAt : 0) : ""
    // Home Assistant has no still of a camera that only gives one while its stream runs. Where the panel has the
    // address of that stream, the bridge takes a picture from it instead (CameraStills).
    property bool own: false
    property string shot: ""              // the address of that picture
    property double shotAt: 0             // ms: when it was taken
    property bool asking: false
    property double notBefore: 0          // ms: after a try that failed it is Home Assistant's turn for a minute
    function still() {
        var address = Panel.liveUrl(entity);
        if (asking) return;
        if (!address) { own = false; return; }
        asking = true;
        var x = new XMLHttpRequest();
        x.onreadystatechange = function () {
            if (!Ha.answered(x)) return;
            var a = null;
            if (x.status === 200) try { a = JSON.parse(x.responseText); } catch (e) {}
            if (!t) return;               // the page was rebuilt meanwhile
            asking = false;
            if (!a || !a.ok) { tick++; notBefore = Date.now() + 60000; own = false; return; }
            shotAt = Date.now() - a.age * 1000;
            shot = "http://127.0.0.1:8765/still?" + a.key; tick++;
        };
        x.open("POST", "http://127.0.0.1:8765/still"); x.setRequestHeader("X-Kiosk", "1");
        x.send(JSON.stringify({ camera: entity, address: address }));
    }
    function warmUp() { t.warm = !Ha.ring(t.entity).stream; Ha.stillFailed(t.entity); }
    function failed() {
        if (Ha.ring(entity).stream || !Panel.liveUrl(entity) || Date.now() < notBefore) warmUp();
        else own = true;
    }
    // At once when it is needed or comes into sight, as soon as the pages stand still.
    Timer { interval: 1500; running: t.own && t.visible && !Panel.cameraOpen && !Panel.sliding; onTriggered: t.still() }
    onTapped: Panel.showCamera(entity, name)

    // Refresh every 20 s, only while this tile is actually on screen. Under the full-screen view the
    // network is for the live video alone: it can be too slow for both.
    // Cameras that need a running stream for stills: keep it warm and refresh faster.
    Timer { interval: t.own ? 60000 : t.warm ? 8000 : 20000; repeat: true; running: t.visible && !Panel.cameraOpen && t.pic !== ""
            onTriggered: { if (t.own) { t.still(); return; } Ha.keepWarm(t.entity); t.tick++ } }

    Rectangle {
        id: frame
        x: Theme.pad; y: Theme.pad
        width: parent.width - 2 * Theme.pad; height: width * 9 / 16
        radius: 10 * Theme.u; color: Theme.track
        // Loaded only in sight and once the pages stand still; the last still stays until the next
        // has arrived (Picture.qml).
        Picture {
            anchors.fill: parent
            cache: false
            wanted: Qt.size(width, 0)
            from: t.own && t.shot ? t.shot : t.pic ? Ha.baseUrl + t.pic + (t.pic.indexOf("?") >= 0 ? "&" : "?") + "_=" + t.tick : ""
            onFailed: t.failed()
        }
        Icon { anchors.centerIn: parent; size: 34; name: "cctv"; color: Theme.textDim; visible: !t.pic }
        Rectangle {                     // age of an old still (solid, no translucency)
            visible: t.age !== ""
            anchors { left: parent.left; bottom: parent.bottom; margins: 8 * Theme.u }
            width: tAge.width + 14 * Theme.u; height: 22 * Theme.u; radius: height / 2; color: Theme.card
            Label { id: tAge; anchors.centerIn: parent; size: 11; font.weight: Font.DemiBold; text: t.age; color: Theme.amber }
        }
    }
    Row {
        anchors { left: parent.left; leftMargin: Theme.pad; top: frame.bottom; topMargin: 6 * Theme.u }
        spacing: 6 * Theme.u
        Icon { size: 18; name: t.icon || "cctv"; color: Theme.textDim; anchors.verticalCenter: parent.verticalCenter }
        Label { size: 14; font.weight: Font.DemiBold; text: t.name.replace(/\s+Live view$/i, ""); elide: Text.ElideRight
                width: t.width - 3 * Theme.pad - 24 * Theme.u }
    }
}
