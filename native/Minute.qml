import QtQuick 2.15

// The time for a clock that shows no seconds: set anew at each full minute, and at once when it is turned
// on, in place of a timer that fires every second.
Timer {
    id: minute
    property date now: new Date()
    function set() { now = new Date(); interval = 60050 - (now.getTime() % 60000); }
    interval: 1000; repeat: true
    onTriggered: set()
    onRunningChanged: if (running) set()
    Component.onCompleted: if (running) set()
}
