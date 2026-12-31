// The cards of the screensaver, above the clock and the weather, one below the other. A card is an Item with
//   property bool active          the screensaver is showing. While false: no timer, no request, no work
//   readonly property bool has    there is something to show. While false it takes no room
//   property color ink            the color of its texts, for the place it stands on
//   implicitHeight                its height; its width is set here
// A card that does not fit into the room is left out, and the ones after it are still tried.
// To add one: a line at its place at the end of this file. All that is said above is set here.
import QtQuick 2.15
import "."

Item {
    id: slot
    property bool active: false
    property real room: 0                // the height there is for all cards
    property var inkFor                  // function (y): the text color at this height of the slot, 0 its top
    readonly property real gap: 14 * Theme.u
    readonly property var tops: {
        var heights = [];
        for (var i = 0; i < cards.children.length; i++)
            heights.push(cards.children[i].has ? cards.children[i].implicitHeight : 0);
        return stack(heights, room, gap);
    }
    readonly property bool has: tops[tops.length - 1] >= 0

    // Where each card begins, -1 for one that is not shown. The last number is not a card's: the height of all.
    function stack(heights, room, gap) {
        var next = 0, tops = heights.map(function (h) {
            var y = next;
            if (h <= 0 || y + h > room) return -1;
            next = y + h + gap;
            return y;
        });
        return tops.concat(next > 0 ? next - gap : -1);
    }
    height: Math.max(0, tops[tops.length - 1])

    Item {
        id: cards
        anchors.fill: parent
        Component.onCompleted: {
            for (var i = 0; i < children.length; i++) slot.place(children[i], i);
        }

        // 1. Today's events

        // 2. To-do list

        // 3. Power

        // 4. Quote of the day

    }
    function place(card, i) {
        card.width = Qt.binding(function () { return slot.width; });
        card.active = Qt.binding(function () { return slot.active; });
        card.y = Qt.binding(function () { return Math.max(0, slot.tops[i]); });
        card.opacity = Qt.binding(function () { return slot.tops[i] >= 0 ? 1 : 0; });
        card.ink = Qt.binding(function () { return slot.inkFor(card.y + card.implicitHeight / 2); });
    }
}
