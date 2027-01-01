// A lock of Home Assistant on the camera pop-up (CAMERA_LOCKS): one tap to lock, two to unlock.
// For a lock that opens for a moment and locks itself again (a gate, a package box), the answer of Home
// Assistant is shown too: its state may not change, or only for a second.
import QtQuick 2.15
import "."

Rectangle {
    id: lb
    property string entity: ""
    property real maxWidth: 400
    signal used()                        // a tap: the pop-up stays open longer, other buttons forget theirs

    property var st: null
    readonly property var attrs: st ? st.attributes : ({})
    readonly property string state_: st ? st.state : "unavailable"
    readonly property bool unavailable: state_ === "unavailable"
    readonly property bool moving: state_ === "locking" || state_ === "unlocking" || state_ === "opening"
    // A lock that does not know its state can still be asked to unlock, with two taps like any other.
    readonly property bool locked: state_ === "locked" || state_ === "unknown"
    readonly property bool needsCode: !!attrs.code_format
    property bool confirm: false
    property bool pending: false
    property string note: ""             // what came of the last tap
    property bool failed: false
    property int callId: -1
    property bool unlocking: false       // what callId asked for
    property double confirmAt: 0

    function refresh() { st = entity ? Ha.get(entity) : null; }
    function say(text, bad) {
        pending = false; callId = -1;
        note = text; failed = bad; noteTimer.restart();
    }
    function tap(now) {
        used();
        if (pending || unavailable || moving) return;
        note = ""; failed = false;
        if (locked && needsCode) { say("Needs a code", true); return; }
        if (locked && Ha.unlockPin) {                     // the PIN takes the place of the second tap
            Panel.withPin(attrs.friendly_name || entity, function () { if (locked && !pending) act(true); });
            return;
        }
        if (locked && !confirm) { confirm = true; confirmAt = now; confirmTimer.restart(); return; }
        if (locked && now - confirmAt < 400) return;      // a double-tap is one tap: it must not unlock
        act(locked);
    }
    function act(unlock) {
        unlocking = unlock;
        confirm = false; pending = true; pendingTimer.restart();
        callId = Ha.callService("lock", unlocking ? "unlock" : "lock", null, entity);
        if (callId < 0) refused();
    }
    function refused() {
        console.log("doorbell: " + entity + (unlocking ? ": unlock" : ": lock") + " failed");
        say(unlocking ? "Couldn't unlock" : "Couldn't lock", true);
    }
    function carriedOut(id) {
        if (callId >= 0 && id === callId) say(unlocking ? "Unlocked" : "Locked", false);
    }

    Component.onCompleted: refresh()
    onState_Changed: confirm = false     // it has moved: a first tap made before doesn't count any more
    Connections {
        target: Ha
        function onEntityUpdated(id) { if (id === lb.entity) lb.refresh(); }
        function onStatesLoaded() { lb.refresh(); }
        function onCallFailed(id, message) { if (lb.callId >= 0 && id === lb.callId) lb.refused(); }
        function onCallDone(id) { lb.carriedOut(id); }
    }
    Timer { id: confirmTimer; interval: 3000; onTriggered: lb.confirm = false }
    Timer { id: pendingTimer; interval: 20000; onTriggered: if (lb.pending) lb.say("No answer", true) }
    Timer { id: noteTimer; interval: 5000; onTriggered: { lb.note = ""; lb.failed = false; } }

    // SECURITY_ACCESS: only on a panel that may control locks, and not before the bridge has said so.
    visible: !!Panel.security && Panel.security.access === "control"
    width: Math.min(maxWidth, row.width + 36 * Theme.u); height: 72 * Theme.u; radius: height / 2
    readonly property color tint: unavailable ? Theme.textDim : confirm || failed || state_ === "jammed" ? Theme.red
                                  : (locked && !(note && unlocking) ? Theme.green : Theme.amber)
    color: confirm ? "#3a1f1f" : (area.pressed ? Theme.cardPressed : Theme.card)
    border.color: tint; border.width: Math.max(2, Theme.u * 1.5)
    Row {
        id: row
        anchors.centerIn: parent
        spacing: 10 * Theme.u
        Icon { id: lockIcon; anchors.verticalCenter: parent.verticalCenter; size: 30; color: lb.tint
               name: lb.state_ === "jammed" ? "lock-alert" : lb.locked && !(lb.note && lb.unlocking && !lb.failed) ? "lock" : "lock-open-variant" }
        Column {
            anchors.verticalCenter: parent.verticalCenter
            width: Math.min(Math.max(nameLbl.implicitWidth, doLbl.implicitWidth), lb.maxWidth - 36 * Theme.u - row.spacing - lockIcon.width)
            Label { id: nameLbl; width: parent.width; elide: Text.ElideRight; size: 18; font.weight: Font.DemiBold
                    text: lb.attrs.friendly_name || lb.entity }
            Label { id: doLbl; width: parent.width; elide: Text.ElideRight; size: 14; color: lb.tint; text: lb.statusText() }
        }
    }
    function statusText() {
        if (note) return note;
        if (unavailable) return "Unavailable";
        if (confirm) return "Tap again to unlock";
        if (pending) return unlocking ? "Unlocking…" : "Locking…";
        if (moving) return state_ === "locking" ? "Locking…" : "Unlocking…";
        if (state_ === "jammed") return "Jammed · tap to lock";
        return locked ? "Tap to unlock" : "Unlocked · tap to lock";
    }
    MouseArea { id: area; anchors.fill: parent; onClicked: lb.tap(Date.now()) }
}
