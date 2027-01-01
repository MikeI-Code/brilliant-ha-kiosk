// The foreground of the screensaver: where its widgets are placed, such as the clock and the weather.
// Three rows at the top of the screen and three at the bottom (outer: at the edge, middle, inner), each with a
// left, a center, and a right place. SCREENSAVER_FOREGROUND=off shows none of it. Nothing here depends on the background.
//
// A widget is a file of its own with
//   readonly property string key    its name in settings: SCREENSAVER_<key>_POSITION, and _FORM if it has several
//   readonly property string home   its place unless that is set, such as "bottom_outer_left"
//   property bool active            the screensaver is showing. While false: no timer, no request, no work
//   readonly property bool has      there is something to show. While false it takes no room
//   property color ink              the color of its texts
//   implicitHeight                  its height at the width that is set here
// and, where it needs them:
//   readonly property var forms     the names of the ways it can look, the first one is what it has unless set
//   property string form            the one to draw
//   function read(settings)         called before it is active and when the settings may have changed (Ha.settings())
//   readonly property var widths    how wide it is, from its widest way of breaking its lines to its narrowest: up
//                                   to three numbers. Without this it takes the whole row, and nothing stands beside it
//   property int step               which of these to use, 0 to 2
//   readonly property var feet      as widths, but only of the small lines at its foot, and
//   readonly property real head     how wide the rest above them is. Where all places of a row end in small lines,
//                                   these are compared with each other, and what is above them with each other, as
//                                   the date and the clock always stood beside the weather
//   readonly property int footLines, property int lines    how many small lines it has, and the most of any widget
//                                   beside it: with empty ones up to that, the large lines are level
//   property string side            "left", "center", or "right": which way its texts are aligned
//   property color faint            for lines that matter less: a little darker than ink with the dark gradient
//   property date now               the time, set at each full minute: one clock for all of them
//   property real room              the width between the edges of the screen
//   readonly property bool joins    it stands right under the widget before it at the same place, without a gap
//   readonly property bool snug     it is very small. Where all at a place in the outer row are, they stand in the corner
// has, widths, head, and feet must not depend on what is set here but form, now, and room, and implicitHeight not on y.
// To add one: a line at its place at the end of this file, and its settings in ha-kiosk-mqtt.py.
import QtQuick 2.15
import "."

Item {
    id: front
    property bool active: false
    property bool on: true
    property string shade: "gradient"    // SCREENSAVER_SHADE: gradient, shadow, or nothing
    property int gradientLevel: 60       // how dark each of them is at most, in percent
    property int shadowLevel: 85
    property int tint: 0                 // and how strong the tint of the whole screen is. 0: there is none
    property color tintColor: "#000000"
    property string weatherEntity: ""
    readonly property color ink: "#ffffff"
    readonly property color faint: shade === "gradient" ? "#e0e0e0" : ink
    property var places: []              // of each widget: { edge, row, side }
    visible: active

    readonly property real sideEdge: 24 * Theme.u
    readonly property real corner: 8 * Theme.u       // in place of the three edges, for what is snug
    readonly property real topEdge: 24 * Theme.u
    readonly property real bottomEdge: 28 * Theme.u
    readonly property real beside: 12 * Theme.u      // between widgets in one line
    readonly property real under: 14 * Theme.u       // between widgets at one place
    readonly property real between: 24 * Theme.u     // between rows

    function read(settings) {
        on = settings.get("SCREENSAVER_FOREGROUND") !== "off";
        var kind = settings.get("SCREENSAVER_SHADE");
        shade = kind === "shadow" || kind === "nothing" ? kind : "gradient";
        gradientLevel = level(settings.get("SCREENSAVER_SHADE_GRADIENT_LEVEL"), 60);
        shadowLevel = level(settings.get("SCREENSAVER_SHADE_SHADOW_LEVEL"), 85);
        tint = level(settings.get("SCREENSAVER_TINT"), 0);
        var hue = settings.get("SCREENSAVER_TINT_COLOR");
        tintColor = /^#[0-9a-f]{6}$/i.test(hue || "") ? hue : "#000000";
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
    function level(text, unset) { return /^\d{1,5}$/.test(text || "") ? Math.min(100, parseInt(text, 10)) : unset; }
    function placeIn(text, home) {
        var all = /^(top|bottom)_(outer|middle|inner)_(left|center|right)$/;
        var part = all.exec(text || "") || all.exec(home);
        return { edge: part[1], row: part[2], side: part[3] };
    }

    readonly property var lined: {
        var list = [];
        for (var i = 0; i < widgets.children.length; i++) {
            var widget = widgets.children[i], at = places[i];
            list.push(at && widget.has ? { edge: at.edge, row: at.row, side: at.side, widths: widget.widths, feet: widget.feet,
                                              head: widget.head, joins: widget.joins === true, snug: widget.snug === true } : null);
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
        function wide(list, step) { return list ? list[Math.min(step, list.length - 1)] : room; }
        widgets.forEach(function (widget, i) {
            if (!widget) return;
            var row = widget.edge + " " + widget.row;
            if (!rows[row]) rows[row] = [];
            rows[row].push(i);
        });
        Object.keys(rows).forEach(function (row) {
            var ids = rows[row], used = sides.filter(function (side) { return ids.some(function (i) { return widgets[i].side === side; }); });
            var last = {};
            ids.forEach(function (i) { last[widgets[i].side] = i; });
            var feet = used.length > 1 && used.every(function (side) { return widgets[last[side]].feet; });
            // At the top they are level at their upper ends: small lines alone are beside the large ones there.
            if (feet && widgets[ids[0]].edge === "top")
                feet = used.every(function (side) { return ids.some(function (i) { return widgets[i].side === side && (last[side] !== i || widgets[i].head); }); });
            // How wide a widget is in its small lines, and in the rest: 0 is none. Without feet all of it is one.
            function part(i, step, small) {
                if (!feet) return small ? wide(widgets[i].widths, step) : 0;
                if (last[widgets[i].side] !== i) return small ? 0 : wide(widgets[i].widths, step);
                return small ? wide(widgets[i].feet, step) : widgets[i].head || 0;
            }
            function need(side, step, small) {
                return ids.reduce(function (most, i) { return widgets[i].side === side ? Math.max(most, part(i, step, small)) : most; }, 0);
            }
            // Lines that are not broken get twice the gap, or two of them read as one. Large ones need none.
            function fits(step) {
                return [true, false].every(function (small) {
                    var needs = used.map(function (side) { return need(side, step, small); }).filter(function (w) { return w > 0; });
                    return needs.reduce(function (sum, w) { return sum + w; }, 0) + (small ? (needs.length - 1) * gap * (step ? 1 : 2) : 0) <= room;
                });
            }
            var step = 0;
            while (step < 2 && !fits(step)) step++;
            var together = fits(step);
            // The middle of the center place gives way to its neighbors, for all that stands there together.
            var middle = room / 2;
            if (together && used.indexOf("center") >= 0) [true, false].forEach(function (small) {
                var half = need("center", step, small) / 2, left = need("left", step, small), right = need("right", step, small), space = small ? gap : 0;
                if (!half) return;
                if (right) middle = Math.min(middle, room - right - space - half);
                if (left) middle = Math.max(middle, left + space + half);
            });
            ids.forEach(function (i) {
                var side = widgets[i].side, own = step;
                if (!together) for (own = 0; own < 2 && wide(widgets[i].widths, own) > room;) own++;
                var w = Math.min(room, wide(widgets[i].widths, own)), x = side === "left" ? 0 : side === "right" ? room - w : middle - w / 2;
                out[i] = { edge: widgets[i].edge, row: widgets[i].row, side: side, step: own, line: together ? 0 : used.indexOf(side), x: x, width: w,
                           joins: widgets[i].joins, snug: widgets[i].snug };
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
                m.own[place] = m.own[place] === undefined ? heights[i] : m.own[place] + (lined[i].joins ? 0 : under) + heights[i];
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
                        y[i] = next[side] === undefined ? from + (edge === "top" ? 0 : m.tall[line] - m.own[line + side])
                                                        : next[side] + (lined[i].joins ? 0 : under);
                        next[side] = y[i] + heights[i];
                    });
                    from += m.tall[line] + under;
                });
            });
        });
        return { y: y, top: reach.top, bottom: reach.bottom };
    }
    // Whether widget i stands in a corner of the screen: all at its place are snug, and nothing is nearer to the edge.
    function tucked(lined, i) {
        var me = lined[i];
        return !!me && me.row === "outer" && me.side !== "center" && lined.every(function (other) {
            if (!other || other.edge !== me.edge || other.row !== me.row) return true;
            return other.side === me.side ? other.snug : me.edge === "top" ? other.line >= me.line : other.line <= me.line;
        });
    }
    // The most small lines of the widgets in the line of widget i.
    function linesBeside(i) {
        var me = lined[i], most = 0;
        if (me) lined.forEach(function (other, k) {
            if (other && other.edge === me.edge && other.row === me.row && other.line === me.line) most = Math.max(most, widgets.children[k].footLines || 0);
        });
        return most;
    }

    // SCREENSAVER_TINT: one color over all of the background, under the gradient and the widgets.
    Rectangle { anchors.fill: parent; visible: front.tint > 0; color: front.tintColor; opacity: front.tint / 100 }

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
        rotation: above ? 180 : 0
        gradient: Gradient {
            GradientStop { position: 0; color: "#00000000" }
            GradientStop { position: full; color: Qt.rgba(0, 0, 0, front.gradientLevel / 100) }
            GradientStop { position: 1; color: Qt.rgba(0, 0, 0, front.gradientLevel / 100) }
        }
    }
    Shade { above: true; reach: front.reachTop }
    Shade { anchors.bottom: parent.bottom; reach: front.reachBottom }

    // SCREENSAVER_SHADE=shadow: one for all widgets. It exists only while it is seen.
    Loader {
        anchors.fill: parent
        active: front.active && front.shade === "shadow"
        sourceComponent: SaverShadow { of: widgets; most: front.shadowLevel / 100 }
    }

    Minute { id: minute; running: front.active }

    // In the order in which widgets at the same place stand, from the top. Where the height is short, the last ones are left out.
    Item {
        id: widgets
        anchors.fill: parent
        Component.onCompleted: {
            for (var i = 0; i < children.length; i++) front.place(children[i], i);
        }

        SaverClock {}

        SaverDate {}

        SaverWeather { entity: front.weatherEntity }

        // 1. Today's events

        // 2. To-do list

        // 3. Power

        // 4. Quote of the day

    }
    function place(widget, i) {
        widget.active = Qt.binding(function () { return front.active; });
        widget.width = Qt.binding(function () { return front.lined[i] ? front.lined[i].width : 0; });
        widget.x = Qt.binding(function () {
            var at = front.lined[i], out = front.tucked(front.lined, i) ? front.sideEdge - front.corner : 0;
            return at ? front.sideEdge + at.x + (at.side === "right" ? out : -out) : 0;
        });
        widget.y = Qt.binding(function () {
            var out = !front.tucked(front.lined, i) ? 0 : front.lined[i].edge === "top" ? front.corner - front.topEdge : front.bottomEdge - front.corner;
            return front.topEdge + (front.piled.y[i] || 0) + out;
        });
        widget.opacity = Qt.binding(function () { return front.piled.y[i] == null ? 0 : 1; });
        widget.ink = Qt.binding(function () { return front.ink; });
        if (widget.step !== undefined) widget.step = Qt.binding(function () { return front.lined[i] ? front.lined[i].step : 0; });
        if (widget.side !== undefined) widget.side = Qt.binding(function () { return front.places[i] ? front.places[i].side : "left"; });
        if (widget.lines !== undefined) widget.lines = Qt.binding(function () { return front.linesBeside(i); });
        if (widget.now !== undefined) widget.now = Qt.binding(function () { return minute.now; });
        if (widget.room !== undefined) widget.room = Qt.binding(function () { return front.width - 2 * front.sideEdge; });
        if (widget.faint !== undefined) widget.faint = Qt.binding(function () { return front.faint; });
    }
}
