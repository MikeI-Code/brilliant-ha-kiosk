// The lock button on the doorbell pop-up: the state of the door's lock, one tap to lock, two to unlock.
// The lock is one from Brilliant's own integration (Panel.locks) with the doorbell's name, or the one
// DOORBELL_LOCKS pairs with it. Hidden when no lock, or more than one, fits, and on view-only panels.
import QtQuick 2.15
import "."

Rectangle {
    id: lb
    property string door: ""             // the doorbell's or camera's name
    property bool shown: false           // the pop-up is open
    property var pairs: ({})             // DOORBELL_LOCKS: name() of the doorbell -> name() of the lock
    signal used()                        // a tap: the pop-up stays open longer

    readonly property var lock: shown ? lockFor(door, Panel.locks, pairs) : null
    readonly property string lockId: lock ? lock.id : ""
    readonly property string state_: lock ? lock.state : ""
    readonly property bool locked: state_ === "locked"
    property bool confirm: false
    property bool pending: false
    property string failed: ""
    property double confirmAt: 0

    function name(n) { return String(n || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim(); }
    function lockFor(door, locks, pairs) {
        function plain(n) { return name(n).replace(/ (smart lock|lock|deadbolt|doorbell)$/, ""); }
        var want = pairs[name(door)];
        var found = !name(door) ? [] : (locks || []).filter(function (l) {
            return want ? name(l.name) === want : plain(l.name) === plain(door);
        });
        return found.length === 1 ? found[0] : null;      // two that fit: never guess which door
    }
    function parsePairs(text) {
        var out = {};
        text.split(",").forEach(function (p) {
            var kv = p.split("=");
            if (kv.length === 2 && name(kv[0]) && name(kv[1])) out[name(kv[0])] = name(kv[1]);
        });
        return out;
    }
    function reset() { confirm = false; pending = false; failed = ""; }
    function tap(now) {
        used();
        if (pending || !lock) return;
        failed = "";
        if (locked && Ha.unlockPin) {                     // the PIN takes the place of the second tap
            var asked = lockId;
            Panel.withPin(lock.name, function (pin) { if (lockId === asked && locked && !pending) act(false, pin); });
            return;
        }
        if (locked && !confirm) { confirm = true; confirmAt = now; confirmTimer.restart(); return; }
        if (locked && now - confirmAt < 400) return;      // a double-tap is one tap: it must not unlock
        act(!locked, "");
    }
    function act(target, pin) {
        var id = lockId;
        confirm = false; pending = true; pendingTimer.restart();
        Panel.bridgePost("/lock", { id: id, locked: target, pin: pin }, function (r) {
            if (r.ok || id !== lockId) return;
            pending = false; failed = target ? "Couldn't lock" : "Couldn't unlock"; failedTimer.restart();
            console.log("doorbell: lock: " + r.error);
        });
    }

    onLockIdChanged: reset()
    onState_Changed: reset()             // it has moved: a first tap made before doesn't count any more
    Timer { id: confirmTimer; interval: 3000; onTriggered: lb.confirm = false }
    Timer { id: pendingTimer; interval: 20000; onTriggered: if (lb.pending) { lb.pending = false; lb.failed = "No answer"; failedTimer.restart(); } }
    Timer { id: failedTimer; interval: 5000; onTriggered: lb.failed = "" }

    visible: lock !== null && (!Panel.security || (Panel.security.access === "control" && Panel.security.caps.lock))
    width: row.width + 36 * Theme.u; height: 72 * Theme.u; radius: height / 2
    readonly property color tint: confirm || failed || state_ === "jammed" ? Theme.red : (locked ? Theme.green : Theme.amber)
    color: confirm ? "#3a1f1f" : (area.pressed ? Theme.cardPressed : Theme.card)
    border.color: tint; border.width: Math.max(2, Theme.u * 1.5)
    Row {
        id: row
        anchors.centerIn: parent
        spacing: 10 * Theme.u
        Icon { anchors.verticalCenter: parent.verticalCenter; size: 30; color: lb.tint
               name: lb.locked ? "lock" : (lb.state_ === "jammed" ? "lock-alert" : "lock-open-variant") }
        Column {
            anchors.verticalCenter: parent.verticalCenter
            Label { size: 18; font.weight: Font.DemiBold; color: lb.confirm || lb.failed ? Theme.red : Theme.text
                    text: lb.failed ? lb.failed : lb.confirm ? "Tap again to unlock"
                          : lb.pending ? (lb.locked ? "Unlocking…" : "Locking…") : (lb.locked ? "Unlock" : "Lock") }
            Label { size: 13; color: lb.tint
                    text: lb.locked ? "Locked" : (lb.state_ === "jammed" ? "Jammed" : "Unlocked") }
        }
    }
    MouseArea { id: area; anchors.fill: parent; onClicked: lb.tap(Date.now()) }
}
