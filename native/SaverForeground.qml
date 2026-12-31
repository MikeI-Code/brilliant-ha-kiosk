// The foreground of the screensaver: the clock, the weather, and the other items on top of the background.
// Three rows at the top of the screen and three at the bottom (outer: at the edge, middle, inner), each with a
// left, a center, and a right place. SCREENSAVER_FOREGROUND=off shows none of it.
//
// An item is a file of its own with
//   readonly property string key    its name in settings: SCREENSAVER_<key>_POSITION, and _FORM if it has several
//   readonly property string home   its place unless that is set, such as "bottom_outer_left"
//   property bool active            the screensaver is showing. While false: no timer, no request, no work
//   readonly property bool has      there is something to show. While false it takes no room
//   property color ink              the color of its texts, for the place it stands at
//   implicitHeight                  its height at the width that is set here
// and, where it needs them:
//   readonly property var forms     the names of the ways it can look, the first one is what it has unless set
//   property string form            the one to draw
//   function read(settings)         called before it is active and when the settings may have changed (Ha.settings())
//   readonly property var widths    how wide it is, from its widest way of breaking its lines to its narrowest: up
//                                   to three numbers. Without this it takes the whole row, and nothing stands beside it
//   property int step               which of these to use, 0 to 2
//   readonly property var feet      as widths, but only of the small lines at its foot. Two items that both have it
//                                   stand beside each other if these fit, as the clock and the weather always did
//   readonly property int footLines, property int lines    how many small lines it has, and the most of any item
//                                   beside it: with empty ones up to that, the large lines are level
//   property string side            "left", "center", or "right": which way its texts are aligned
//   property color faint            for lines that matter less: a little darker than ink on the dark gradient
//   property color shadow           the drop shadow of its texts, transparent for none (SaverShadow.qml)
// has, widths, and feet must not depend on what is set here, and neither may implicitHeight on ink or y.
// To add one: a line at its place at the end of this file, and its settings in ha-kiosk-mqtt.py.
import QtQuick 2.15
import "."

Item {
    id: front
    property bool active: false
    property bool on: true
    property string shade: "gradient"    // SCREENSAVER_SHADE: gradient, shadow, or nothing
    property string weatherEntity: ""
    property var inkAt                   // function (x, y): the text color on the background alone
    property var places: []              // of each item: { edge, row, side }
    visible: active

    readonly property real sideEdge: 24 * Theme.u
    readonly property real topEdge: 24 * Theme.u
    readonly property real bottomEdge: 28 * Theme.u
    readonly property real beside: 12 * Theme.u      // between items in one line
    readonly property real under: 14 * Theme.u       // between items at one place
    readonly property real between: 24 * Theme.u     // between rows

    function read(settings) {
        on = settings.get("SCREENSAVER_FOREGROUND") !== "off";
        var kind = settings.get("SCREENSAVER_SHADE");
        shade = kind === "shadow" || kind === "nothing" ? kind : "gradient";
        var found = [];
        for (var i = 0; i < items.children.length; i++) {
            var item = items.children[i];
            found.push(placeIn(settings.get("SCREENSAVER_" + item.key + "_POSITION"), item.home));
            if (item.forms !== undefined && item.form !== undefined) {
                var form = settings.get("SCREENSAVER_" + item.key + "_FORM");
                item.form = item.forms.indexOf(form) >= 0 ? form : item.forms[0];
            }
            if (item.read) item.read(settings);
        }
        if (JSON.stringify(found) !== JSON.stringify(places)) places = found;
    }
    function placeIn(text, home) {
        var all = /^(top|bottom)_(outer|middle|inner)_(left|center|right)$/;
        var part = all.exec(text || "") || all.exec(home);
        return { edge: part[1], row: part[2], side: part[3] };
    }

    readonly property var lined: {
        var list = [];
        for (var i = 0; i < items.children.length; i++) {
            var item = items.children[i], at = places[i];
            list.push(at && item.has ? { edge: at.edge, row: at.row, side: at.side, widths: item.widths, feet: item.feet } : null);
        }
        return lineUp(list, width - 2 * sideEdge, beside);
    }
    readonly property var piled: {
        var heights = [];
        for (var i = 0; i < items.children.length; i++) heights.push(items.children[i].implicitHeight);
        return pile(lined, heights, height - topEdge - bottomEdge, between, under);
    }
    // How far the items reach in from the edge, with the space at the edge; 0: none there.
    readonly property real reachTop: active && piled.top > 0 ? topEdge + piled.top : 0
    readonly property real reachBottom: active && piled.bottom > 0 ? bottomEdge + piled.bottom : 0

    // Who stands beside whom, for each row: all in one line in the widest way that fits, or a line for each place.
    // null for an item that is not there; line: 0 is the upper one; x: from the left end of the room.
    function lineUp(items, room, gap) {
        var out = items.map(function () { return null; }), rows = {}, sides = ["left", "center", "right"];
        function at(list, step) { return list[Math.min(step, list.length - 1)]; }
        function wide(i, step) { return items[i].widths ? Math.min(room, at(items[i].widths, step)) : room; }
        items.forEach(function (item, i) {
            if (!item) return;
            var row = item.edge + " " + item.row;
            if (!rows[row]) rows[row] = [];
            rows[row].push(i);
        });
        Object.keys(rows).forEach(function (row) {
            var ids = rows[row], used = sides.filter(function (side) { return ids.some(function (i) { return items[i].side === side; }); });
            var feet = used.length > 1 && ids.every(function (i) { return items[i].feet; });
            function need(side, step) {
                return ids.reduce(function (most, i) {
                    return items[i].side !== side ? most : Math.max(most, feet ? at(items[i].feet, step) : items[i].widths ? at(items[i].widths, step) : room);
                }, 0);
            }
            // Lines that are not broken get twice the gap, or two of them read as one.
            function fits(step) {
                return used.reduce(function (sum, side) { return sum + need(side, step); }, 0) + (used.length - 1) * gap * (step ? 1 : 2) <= room;
            }
            var step = 0;
            while (step < 2 && !fits(step)) step++;
            var together = fits(step);
            ids.forEach(function (i) {
                var side = items[i].side, own = step;
                if (!together) for (own = 0; own < 2 && items[i].widths && at(items[i].widths, own) > room;) own++;
                var w = wide(i, own), x = side === "left" ? 0 : side === "right" ? room - w : (room - w) / 2;
                if (together && side === "center") {
                    if (used.indexOf("right") >= 0) x = Math.min(x, room - need("right", own) - gap - w);
                    if (used.indexOf("left") >= 0) x = Math.max(x, need("left", own) + gap);
                }
                out[i] = { edge: items[i].edge, row: items[i].row, side: side, step: own, line: together ? 0 : used.indexOf(side), x: x, width: w };
            });
        });
        return out;
    }
    // Where each item begins, from the top of the room, null for one that is not shown. The outer rows come first,
    // and in a row the items in their order: one for which there is no height left is left out.
    function pile(lined, heights, room, between, under) {
        var y = lined.map(function () { return null; }), reach = { top: 0, bottom: 0 }, left = room;
        // The height of each line of a row, of each place in it, and of all.
        function measure(ids) {
            var m = { lines: [], tall: {}, own: {} };
            ids.forEach(function (i) {
                var line = lined[i].line, place = line + lined[i].side;
                if (m.lines.indexOf(line) < 0) m.lines.push(line);
                m.own[place] = m.own[place] === undefined ? heights[i] : m.own[place] + under + heights[i];
                m.tall[line] = Math.max(m.tall[line] || 0, m.own[place]);
            });
            m.lines.sort();
            m.all = m.lines.reduce(function (sum, line) { return sum + m.tall[line]; }, 0) + under * (m.lines.length - 1);
            return m;
        }
        ["outer", "middle", "inner"].forEach(function (row) {
            ["bottom", "top"].forEach(function (edge) {
                var ids = [], m = null, space = reach.top || reach.bottom ? between : 0;
                lined.forEach(function (item, i) {
                    if (!item || item.edge !== edge || item.row !== row || !(heights[i] > 0)) return;
                    var more = measure(ids.concat(i));
                    if (more.all + space <= left) { ids.push(i); m = more; }
                });
                if (!m) return;
                left -= m.all + space;
                var own = reach[edge] ? between : 0;
                var from = edge === "top" ? reach.top + own : room - reach.bottom - own - m.all;
                reach[edge] += own + m.all;
                m.lines.forEach(function (line) {
                    var next = {};
                    ids.forEach(function (i) {
                        var side = lined[i].side;
                        if (lined[i].line !== line) return;
                        // Beside a taller one it stands at the edge's end of the line.
                        if (next[side] === undefined) next[side] = from + (edge === "top" ? 0 : m.tall[line] - m.own[line + side]);
                        y[i] = next[side];
                        next[side] += heights[i] + under;
                    });
                    from += m.tall[line] + under;
                });
            });
        });
        return { y: y, top: reach.top, bottom: reach.bottom };
    }
    // The most small lines of the items in the line of item i.
    function linesBeside(i) {
        var me = lined[i], most = 0;
        if (me) lined.forEach(function (other, k) {
            if (other && other.edge === me.edge && other.row === me.row && other.line === me.line) most = Math.max(most, items.children[k].footLines || 0);
        });
        return most;
    }

    // SCREENSAVER_SHADE=gradient: dark behind each edge that has something at it, fading out toward the middle.
    // Behind more than the one row of a clock it is as dark at the first line as at the edge.
    component Shade: Rectangle {
        property real reach: 0
        property bool above: false
        readonly property bool high: reach > 200 * Theme.u
        readonly property real full: high ? 90 * Theme.u / height : 1
        visible: front.shade === "gradient" && reach > 0
        width: front.width
        height: high ? reach + 90 * Theme.u : 220 * Theme.u
        gradient: Gradient {
            GradientStop { position: 0; color: above ? "#99000000" : "#00000000" }
            GradientStop { position: above ? 1 - full : full; color: "#99000000" }
            GradientStop { position: 1; color: above ? "#00000000" : "#99000000" }
        }
    }
    Shade { above: true; reach: front.reachTop }
    Shade { anchors.bottom: parent.bottom; reach: front.reachBottom }

    // In the order in which items at the same place stand, from the top. Where the height is short, the last ones are left out.
    Item {
        id: items
        anchors.fill: parent
        Component.onCompleted: {
            for (var i = 0; i < children.length; i++) front.place(children[i], i);
        }

        SaverClock {}

        SaverWeather { entity: front.weatherEntity }

        // 1. Today's events

        // 2. To-do list

        // 3. Power

        // 4. Quote of the day

    }
    function place(card, i) {
        card.active = Qt.binding(function () { return front.active; });
        card.width = Qt.binding(function () { return front.lined[i] ? front.lined[i].width : 0; });
        card.x = Qt.binding(function () { return front.lined[i] ? front.sideEdge + front.lined[i].x : 0; });
        card.y = Qt.binding(function () { return front.topEdge + (front.piled.y[i] || 0); });
        card.opacity = Qt.binding(function () { return front.piled.y[i] === null || front.piled.y[i] === undefined ? 0 : 1; });
        card.ink = Qt.binding(function () { return front.inkOf(card, i); });
        if (card.step !== undefined) card.step = Qt.binding(function () { return front.lined[i] ? front.lined[i].step : 0; });
        if (card.side !== undefined) card.side = Qt.binding(function () { return front.places[i] ? front.places[i].side : "left"; });
        if (card.lines !== undefined) card.lines = Qt.binding(function () { return front.linesBeside(i); });
        if (card.faint !== undefined) card.faint = Qt.binding(function () { return front.shade === "gradient" ? "#e0e0e0" : front.inkOf(card, i); });
        if (card.shadow !== undefined) card.shadow = Qt.binding(function () {
            return front.shade !== "shadow" ? "transparent" : front.inkOf(card, i) === "#000000" ? "#b0ffffff" : "#b0000000";
        });
    }
    // White on the dark gradient, else what can be read on the background at the item's place.
    function inkOf(card, i) {
        if (shade === "gradient" || !places[i]) return "#ffffff";
        return inkAt({ left: 0.2, center: 0.5, right: 0.8 }[places[i].side], (card.y + card.implicitHeight / 2) / height);
    }
}
