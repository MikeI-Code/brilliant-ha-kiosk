// The sound and the hold-to-talk button on the full-screen camera view (CameraLink.qml).
import QtQuick 2.15
import "."

Row {
    id: cb
    property var camera
    signal used()                                      // the pop-up stays open longer
    spacing: 12 * Theme.u

    Rectangle {
        visible: cb.camera.canHear
        width: 72 * Theme.u; height: width; radius: width / 2
        color: soundArea.pressed ? Theme.cardPressed : Theme.card
        border.color: cb.camera.wantSound ? Theme.blue : Theme.border; border.width: Math.max(2, Theme.u * 1.5)
        Icon { anchors.centerIn: parent; size: 32; name: cb.camera.wantSound ? "volume-high" : "volume-off"
               color: cb.camera.wantSound ? Theme.blue : Theme.textDim }
        MouseArea { id: soundArea; anchors.fill: parent; onClicked: { cb.used(); cb.camera.listen(!cb.camera.wantSound); } }
    }
    Rectangle {
        visible: cb.camera.canTalk
        width: talkRow.width + 36 * Theme.u; height: 72 * Theme.u; radius: height / 2
        color: cb.camera.talking ? Theme.red : talkArea.pressed ? Theme.cardPressed : Theme.card
        border.color: cb.camera.talking ? Theme.red : Theme.blue; border.width: Math.max(2, Theme.u * 1.5)
        Row {
            id: talkRow
            anchors.centerIn: parent
            spacing: 10 * Theme.u
            Icon { anchors.verticalCenter: parent.verticalCenter; size: 30; name: "microphone"
                   color: cb.camera.talking ? "white" : Theme.blue }
            Label { anchors.verticalCenter: parent.verticalCenter; size: 18; font.weight: Font.DemiBold
                    text: cb.camera.talking ? "Talking…"
                          : cb.camera.st.opening || cb.camera.held && !cb.camera.st.talk ? "Connecting…"
                          : cb.camera.st.error === "busy" ? "Its speaker is in use"
                          : cb.camera.st.error === "talk" ? "Couldn't talk" : "Hold to talk" }
        }
        MouseArea {
            id: talkArea
            anchors.fill: parent
            onPressed: { cb.used(); cb.camera.talk(true); }
            onReleased: { cb.used(); cb.camera.talk(false); }
            onCanceled: cb.camera.talk(false)
        }
    }
}
