// The foreground of the screensaver: where its widgets are placed, such as the clock and the weather.
// Three rows at the top of the screen and three at the bottom (outer: at the edge, middle, inner), each with a
// left, a center, and a right place. SCREENSAVER_FOREGROUND=off shows none of it.
//
// A widget is a file of its own with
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
//   readonly property var feet      as widths, but only of the small lines at its foot. Two widgets that both have it
//                                   stand beside each other if these fit, as the clock and the weather always did
//   readonly property int footLines, property int lines    how many small lines it has, and the most of any widget
//                                   beside it: with empty ones up to that, the large lines are level
//   property string side            "left", "center", or "right": which way its texts are aligned
//   property color faint            for lines that matter less: a little darker than ink on the dark gradient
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
    property var places: []              // of each widget: { edge, row, side }
    visible: active

    readonly property real sideEdge: 24 * Theme.u
    readonly property real topEdge: 24 * Theme.u
    readonly property real bottomEdge: 28 * Theme.u
    readonly property real beside: 12 * Theme.u      // between widgets in one line
    readonly property real under: 14 * Theme.u       // between widgets at one place
    readonly property real between: 24 * Theme.u     // between rows

    function read(settings) {
        on = settings.get("SCREENSAVER_FOREGROUND") !== "off";
        var kind = settings.get("SCREENSAVER_SHADE");
        shade = kind === "shadow" || kind === "nothing" ? kind : "gradient";
        var found = [];
        for (var i = 0; i < widgets.children.length; i++) {
            var widget = widgets.children[i];
            found.push(placeIn(settings.get("SCREENSAVER_" + widget.key + "_POSITION"), widget.home));
            if (widget.forms !== undefined && widget.form !== undefined) {
                var form = settings.get("SCREENSAVER_" + widget.key + "_FORM");
                widget.form = widget.forms.indexOf(form) >= 0 ? form : widget.forms[0];
            }
            if (widget.read) widget.read(settings);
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
        for (var i = 0; i < widgets.children.length; i++) {
            var widget = widgets.children[i], at = places[i];
            list.push(at && widget.has ? { edge: at.edge, row: at.row, side: at.side, widths: widget.widths, feet: widget.feet } : null);
        }
        return lineUp(list, width - 2 * sideEdge, beside);
    }
    readonly property var piled: {
        var heights = [];
        for (var i = 0; i < widgets.children.length; i++) heights.push(widgets.children[i].implicitHeight);
        return pile(lined, heights, height - topEdge - bottomEdge, between, under);
    }
    // How far the widgets reach in from the edge, with the space at the edge; 0: none there.
    readonly property real reachTop: active && piled.top > 0 ? topEdge + piled.top : 0
    readonly property real reachBottom: active && piled.bottom > 0 ? bottomEdge + piled.bottom : 0

    // Who stands beside whom, for each row: all in one line in the widest way that fits, or a line for each place.
    // null for a widget that is not there; line: 0 is the upper one; x: from the left end of the room.
    function lineUp(widgets, room, gap) {
        var out = widgets.map(function () { return null; }), rows = {}, sides = ["left", "center", "right"];
        function at(list, step) { return list[Math.min(step, list.length - 1)]; }
        function wide(i, step) { return widgets[i].widths ? Math.min(room, at(widgets[i].widths, step)) : room; }
        widgets.forEach(function (widget, i) {
            if (!widget) return;
            var row = widget.edge + " " + widget.row;
            if (!rows[row]) rows[row] = [];
            rows[row].push(i);
        });
        Object.keys(rows).forEach(function (row) {
            var ids = rows[row], used = sides.filter(function (side) { return ids.some(function (i) { return widgets[i].side === side; }); });
            var feet = used.length > 1 && ids.every(function (i) { return widgets[i].feet; });
            function need(side, step) {
                return ids.reduce(function (most, i) {
                    return widgets[i].side !== side ? most : Math.max(most, feet ? at(widgets[i].feet, step) : widgets[i].widths ? at(widgets[i].widths, step) : room);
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
                var side = widgets[i].side, own = step;
                if (!together) for (own = 0; own < 2 && widgets[i].widths && at(widgets[i].widths, own) > room;) own++;
                var w = wide(i, own), x = side === "left" ? 0 : side === "right" ? room - w : (room - w) / 2;
                if (together && side === "center") {
                    if (used.indexOf("right") >= 0) x = Math.min(x, room - need("right", own) - gap - w);
                    if (used.indexOf("left") >= 0) x = Math.max(x, need("left", own) + gap);
                }
                out[i] = { edge: widgets[i].edge, row: widgets[i].row, side: side, step: own, line: together ? 0 : used.indexOf(side), x: x, width: w };
            });
        });
        return out;
    }
    // Where each widget begins, from the top of the room, null for one that is not shown. The outer rows come first,
    // and in a row the widgets in their order: one for which there is no height left is left out.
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
                lined.forEach(function (widget, i) {
                    if (!widget || widget.edge !== edge || widget.row !== row || !(heights[i] > 0)) return;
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
    // The most small lines of the widgets in the line of widget i.
    function linesBeside(i) {
        var me = lined[i], most = 0;
        if (me) lined.forEach(function (other, k) {
            if (other && other.edge === me.edge && other.row === me.row && other.line === me.line) most = Math.max(most, widgets.children[k].footLines || 0);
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

    // SCREENSAVER_SHADE=shadow: one for all widgets. It exists only while it is seen.
    Loader {
        anchors.fill: parent
        active: front.active && front.shade === "shadow"
        sourceComponent: SaverShadow { of: widgets }
    }

    // In the order in which widgets at the same place stand, from the top. Where the height is short, the last ones are left out.
    Item {
        id: widgets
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
    function place(widget, i) {
        widget.active = Qt.binding(function () { return front.active; });
        widget.width = Qt.binding(function () { return front.lined[i] ? front.lined[i].width : 0; });
        widget.x = Qt.binding(function () { return front.lined[i] ? front.sideEdge + front.lined[i].x : 0; });
        widget.y = Qt.binding(function () { return front.topEdge + (front.piled.y[i] || 0); });
        widget.opacity = Qt.binding(function () { return front.piled.y[i] === null || front.piled.y[i] === undefined ? 0 : 1; });
        widget.ink = Qt.binding(function () { return front.inkOf(widget, i); });
        if (widget.step !== undefined) widget.step = Qt.binding(function () { return front.lined[i] ? front.lined[i].step : 0; });
        if (widget.side !== undefined) widget.side = Qt.binding(function () { return front.places[i] ? front.places[i].side : "left"; });
        if (widget.lines !== undefined) widget.lines = Qt.binding(function () { return front.linesBeside(i); });
        if (widget.faint !== undefined) widget.faint = Qt.binding(function () { return front.shade === "gradient" ? "#e0e0e0" : front.inkOf(widget, i); });
    }
    // White on the dark gradient, else what can be read on the background at the widget's place.
    function inkOf(widget, i) {
        if (shade === "gradient" || !places[i]) return "#ffffff";
        return inkAt({ left: 0.2, center: 0.5, right: 0.8 }[places[i].side], (widget.y + widget.implicitHeight / 2) / height);
    }
}
