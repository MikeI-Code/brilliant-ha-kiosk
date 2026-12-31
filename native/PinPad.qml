// The keypad for UNLOCK_SECRET_PIN: every unlock on this panel asks for it (Panel.withPin).
// The bridge checks the code, and pauses after three wrong ones; nothing is kept or logged here.
import QtQuick 2.15
import "."

Rectangle {
    id: pad
    color: Theme.bg
    visible: open
    property bool open: false
    property string pin: ""
    property string msg: ""
    property string title: ""
    property bool busy: false
    property var then: null              // what the right code does
    property int asked: 0                // an answer that comes after the pad was closed must not unlock

    function show(name, go) { pin = ""; msg = ""; busy = false; title = name; then = go; asked++; open = true; idle.restart(); }
    function hide() { pin = ""; then = null; busy = false; asked++; open = false; idle.stop(); }
    function key(k) {
        idle.restart(); Panel.pinUsed();
        if (busy) return;
        if (k === "OK") { submit(); return; }
        msg = "";
        if (k === "⌫") pin = pin.slice(0, -1);
        else if (pin.length < 8) pin += k;
    }
    function submit() {
        if (pin.length < 4) return;
        var code = pin, mine = asked;
        busy = true; pin = ""; msg = "Checking…";
        Panel.bridgePost("/pin", { pin: code }, function (r) {
            if (mine !== asked) return;
            if (!r.ok) { busy = false; msg = r.error || "Couldn't check the PIN"; return; }
            var go = then;
            hide();
            if (go) go(code);
        });
    }

    Connections {
        target: Panel
        function onAskPin(name, go) { pad.show(name, go); }
        function onCancelPin() { if (pad.open) pad.hide(); }
    }
    Timer { id: idle; interval: 30000; onTriggered: pad.hide() }        // never leave the pad open

    MouseArea { anchors.fill: parent; onPressed: idle.restart() }       // swallow taps behind the pad

    Column {
        anchors { top: parent.top; topMargin: 24 * Theme.u; horizontalCenter: parent.horizontalCenter }
        width: parent.width - 48 * Theme.u
        spacing: 14 * Theme.u

        Item {
            width: parent.width; height: 56 * Theme.u + Theme.grow(24)
            Column {
                anchors { left: parent.left; right: closeBtn.left; rightMargin: 12 * Theme.u; verticalCenter: parent.verticalCenter }
                Label { width: parent.width; size: 14; color: Theme.textDim; text: "Enter the PIN to unlock"; elide: Text.ElideRight }
                Label { width: parent.width; size: 24; font.weight: Font.DemiBold; text: pad.title; elide: Text.ElideRight }
            }
            Rectangle {
                id: closeBtn
                anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                width: 56 * Theme.u; height: width; radius: width / 2
                color: xArea.pressed ? Theme.cardPressed : Theme.track
                Icon { anchors.centerIn: parent; size: 28; name: "close"; color: Theme.text }
                MouseArea { id: xArea; anchors.fill: parent; onClicked: pad.hide() }
            }
        }
        Rectangle {
            width: parent.width; height: 56 * Theme.u; radius: 12 * Theme.u; color: Theme.card; border.color: Theme.border
            Label { anchors.centerIn: parent; size: 26; font.letterSpacing: 6 * Theme.u
                    text: pad.pin.length ? pad.pin.replace(/./g, "●") : " " }
        }
        Grid {
            columns: 3; spacing: 10 * Theme.u
            anchors.horizontalCenter: parent.horizontalCenter
            Repeater {
                model: ["1", "2", "3", "4", "5", "6", "7", "8", "9", "⌫", "0", "OK"]
                Rectangle {
                    width: (pad.width - 48 * Theme.u - 20 * Theme.u) / 3; height: 64 * Theme.u; radius: 14 * Theme.u
                    color: kb.pressed ? Theme.cardPressed : (modelData === "OK" ? Theme.amberSoft : Theme.card)
                    border.color: Theme.border
                    opacity: pad.busy ? 0.5 : 1
                    Label { anchors.centerIn: parent; size: 24; text: modelData
                            color: modelData === "OK" ? Theme.amber : Theme.text }
                    MouseArea { id: kb; anchors.fill: parent; onClicked: pad.key(modelData) }
                }
            }
        }
        Label { width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; size: 15
                color: pad.busy ? Theme.textDim : Theme.red; text: pad.msg; visible: pad.msg !== "" }
    }
}
