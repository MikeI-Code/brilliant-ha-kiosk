"""The widgets in the screensaver's foreground, and where they stand (``SaverForeground.qml``).

Three rows at the top and three at the bottom, each with a left, a center, and a right place. How wide and
high a text is only Qt knows; here it is given. The widths are pixels of a panel: 624 between the edges, 24
between two widgets (``beside``), 28 between two at one place (``under``), 48 between rows (``between``).
"""

from __future__ import annotations

import itertools
import re
from typing import Any

import pytest

from tests.test_kiosk_dashboard_buttons import _node
from tests.test_kiosk_ha_settings import _MQTT, TABLE, UI_SETTINGS, _ui, needs_node
from tests.test_kiosk_hardening import ROOT
from tests.test_kiosk_screensaver_color import _function, _native

ROOM, HIGH, BESIDE, UNDER, BETWEEN = 624, 1176, 24, 28, 48
FILE = "SaverForeground.qml"
Widget = dict[str, Any]


def _widget(
    place: str, widths: list[int] | None, feet: list[int] | None = None, **more: Any
) -> Widget:
    edge, row, side = place.split("_")
    found: Widget = {"edge": edge, "row": row, "side": side}
    if widths:
        found["widths"] = widths
    if feet:
        found["feet"] = feet
    return found | more


def _lay_out(cases: list[tuple[list[Widget | None], list[int]]], high: int = HIGH) -> list[Any]:
    """[lined, piled] of each (widgets, their heights)."""
    script = (
        'var input = JSON.parse(require("fs").readFileSync(0, "utf8"));\n'
        f"{_function(FILE, 'lineUp')}\n{_function(FILE, 'pile')}\n{_function(FILE, 'tucked')}\n"
        "console.log(JSON.stringify(input.map(function (c) {\n"
        f"    var lined = lineUp(c[0], {ROOM}, {BESIDE});\n"
        f"    return [lined, pile(lined, c[1], {high}, {BETWEEN}, {UNDER}),\n"
        "            lined.map(function (w, i) { return tucked(lined, i); })];\n"
        "})));"
    )
    found = _node(script, cases)
    assert isinstance(found, list)
    return found


def _two(date: int, sky: int, word: int, head: int = 254) -> list[Widget | None]:
    """The clock, the date under it, and the weather beside them, as they stand unless set."""
    return [
        _widget("bottom_outer_left", [323]),
        _widget("bottom_outer_left", [date, date, date // 2], [date, date, date // 2], joins=True),
        _widget("bottom_outer_right", [max(sky, head), head, head], [sky, word, word], head=head),
    ]


@needs_node
@pytest.mark.parametrize(
    ("date", "sky", "word", "step"),
    [
        (197, 263, 90, 0),  # Friday, May 1 and Sunny  ·  75° / 58°
        (313, 263, 90, 0),  # just fits
        (314, 263, 90, 1),
        (390, 362, 193, 1),  # Wednesday, December 30 and Partly cloudy  ·  75° / 58°
        (585, 543, 290, 2),  # the same at TEXT_SCALE 1.5
        (390, 193, 193, 1),  # no high and low: just the smaller gap, there is no second line
    ],
)
def test_clock_and_weather_beside_each_other_break_their_lines_when_they_must(
    date: int, sky: int, word: int, step: int
) -> None:
    """They were once drawn over each other. 1: the weather in two lines, 2: the date as well."""
    lined, piled, _ = _lay_out([(_two(date, sky, word), [174, 46, 180])])[0]
    assert [widget["step"] for widget in lined] == [step] * 3
    assert [widget["line"] for widget in lined] == [0] * 3
    assert lined[0]["x"] == lined[1]["x"] == 0
    assert lined[2]["x"] + lined[2]["width"] == ROOM
    assert piled["y"] == [HIGH - 46 - 174, HIGH - 46, HIGH - 180], (
        "the date is right under the time"
    )


@needs_node
def test_large_lines_are_not_drawn_over_each_other_either() -> None:
    def line(head: int) -> int:
        return int(_lay_out([(_two(197, 263, 90, head), [174, 46, 180])])[0][0][2]["line"])

    assert line(ROOM - 323) == 0  # they may touch: 100° beside 10:12 does nearly
    assert line(ROOM - 322) == 1


@needs_node
def test_small_lines_alone_stay_clear_of_a_large_clock_at_the_top() -> None:
    """The weather as text was drawn over an analog clock: its width was compared with the date's."""

    def beside(edge: str) -> tuple[int, int]:
        widgets: list[Widget | None] = [
            _widget(f"{edge}_outer_left", [300]),
            _widget(f"{edge}_outer_left", [150], [150], joins=True),
            _widget(f"{edge}_outer_center", [200], [200]),
        ]
        lined = _lay_out([(widgets, [320, 46, 78])])[0][0]
        return lined[2]["line"], lined[2]["x"]

    assert beside("top") == (0, 300 + BESIDE)
    assert beside("bottom") == (0, (ROOM - 200) / 2)  # beside the date, with the clock above it


@needs_node
def test_what_is_very_small_stands_in_the_corner_unless_something_else_is_there() -> None:
    def tucked(*widgets: Widget) -> list[bool]:
        return list(_lay_out([(list(widgets), [30] * len(widgets))])[0][2])

    left, right = _widget("bottom_outer_left", [70], snug=True), _widget("bottom_outer_right", [90])
    assert tucked(left, right) == [True, False]
    assert tucked(left, left | {"joins": True}, right) == [True, True, False]
    assert tucked(left, _widget("bottom_outer_left", [300]), right) == [False, False, False]
    assert tucked(_widget("bottom_middle_left", [70], snug=True)) == [False]
    assert tucked(_widget("top_outer_center", [70], snug=True)) == [False]
    # Where they stand below each other, only the one at the edge is in the corner.
    assert tucked(left, right | {"widths": [ROOM]}) == [False, False]
    top = [left | {"edge": "top"}, right | {"edge": "top", "widths": [ROOM]}]
    assert tucked(*top) == [True, False]


@needs_node
def test_what_does_not_fit_beside_the_others_stands_below_them() -> None:
    widgets = [
        _widget(f"top_outer_{side}", [500, 300, 250]) for side in ("right", "left", "center")
    ]
    lined, piled, _ = _lay_out([(widgets, [100, 50, 70])])[0]
    assert [widget["line"] for widget in lined] == [2, 0, 1]  # from the left place to the right one
    assert [widget["step"] for widget in lined] == [0, 0, 0], (
        "each has the whole row, so none is broken"
    )
    assert piled["y"] == [50 + UNDER + 70 + UNDER, 0, 50 + UNDER]


@needs_node
def test_an_item_that_does_not_say_how_wide_it_is_has_the_row_for_itself() -> None:
    widgets = [_widget("bottom_middle_left", None), _widget("bottom_middle_right", [100])]
    lined, piled, _ = _lay_out([(widgets, [60, 40])])[0]
    assert [(widget["line"], widget["width"]) for widget in lined] == [(0, ROOM), (1, 100)]
    assert piled["y"] == [HIGH - 40 - UNDER - 60, HIGH - 40]


@needs_node
def test_the_center_is_the_center_until_a_neighbor_needs_the_space() -> None:
    def x(left: int) -> int:
        widgets = [_widget("top_outer_left", [left]), _widget("top_outer_center", [200])]
        return int(_lay_out([(widgets, [40, 40])])[0][0][1]["x"])

    assert x(100) == (ROOM - 200) / 2
    assert x(300) == 300 + BESIDE


@needs_node
def test_rows_begin_at_the_edges_and_one_with_nothing_in_it_takes_no_space() -> None:
    heights = [100, 50, 70, 30]
    widgets = [
        _widget("bottom_outer_left", [100]),
        _widget("bottom_inner_left", [100]),
        _widget("top_middle_left", [100]),
        _widget("top_inner_left", [100]),
    ]
    piled = _lay_out([(widgets, heights)])[0][1]
    assert piled["y"] == [HIGH - 100, HIGH - 100 - BETWEEN - 50, 0, 70 + BETWEEN]
    assert (piled["top"], piled["bottom"]) == (70 + BETWEEN + 30, 100 + BETWEEN + 50)
    nothing = _lay_out([([None, None], [0, 0]), ([], [])])
    assert [case[1]["bottom"] for case in nothing] == [0, 0]


@needs_node
def test_at_one_place_they_stand_below_each_other_and_level_with_the_edge() -> None:
    widgets = [
        _widget("bottom_outer_left", [100]),
        _widget("bottom_outer_left", [100]),
        _widget("bottom_outer_right", [100]),
    ]
    assert _lay_out([(widgets, [40, 60, 30])])[0][1]["y"] == [
        HIGH - 60 - UNDER - 40,
        HIGH - 60,
        HIGH - 30,
    ]
    top = [dict(widget, edge="top") for widget in widgets]
    assert _lay_out([(top, [40, 60, 30])])[0][1]["y"] == [0, 40 + UNDER, 0]


@needs_node
def test_what_is_too_high_is_left_out_from_the_inner_rows_first() -> None:
    def shown(places: list[str], heights: list[int]) -> list[bool]:
        widgets: list[Widget | None] = [_widget(place, [100]) for place in places]
        return [y is not None for y in _lay_out([(widgets, heights)], high=600)[0][1]["y"]]

    rows = ["top_inner_left", "bottom_middle_left", "bottom_outer_left"]
    assert shown(rows, [200, 200, 104]) == [True, True, True]  # just fits
    assert shown(rows, [201, 200, 104]) == [False, True, True]
    # In one row the last ones, and never a lower one beside it that has the room.
    assert shown(["top_outer_left"] * 2, [400, 300]) == [True, False]
    assert shown(["top_outer_left", "top_outer_right"], [700, 300]) == [False, True]


@needs_node
def test_nothing_is_ever_drawn_over_something_else_or_outside_the_screen() -> None:
    edges, rows, sides = ("top", "bottom"), ("outer", "inner"), ("left", "center", "right")
    places = ["_".join(p) for p in itertools.product(edges, rows, sides)]
    sizes = [([380, 200, 150], 200), ([500, 330], 330), ([90], 420)]
    cases: list[tuple[list[Widget | None], list[int]]] = [
        ([_widget(p, w) for p, (w, _) in zip(at, sizes, strict=True)], [h for _, h in sizes])
        for at in itertools.product(places, repeat=3)
    ]
    for (widgets, heights), (lined, piled, _) in zip(cases, _lay_out(cases), strict=True):
        boxes = [
            (one["x"], y, one["x"] + one["width"], y + high)
            for one, y, high in zip(lined, piled["y"], heights, strict=True)
            if y is not None
        ]
        assert boxes, widgets
        for left, top, right, bottom in boxes:
            assert left >= 0 and right <= ROOM and top >= 0 and bottom <= HIGH, widgets
        for a, b in itertools.combinations(boxes, 2):
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1], widgets


# ---------------------------------------------------------------- the widgets and their settings


def _widgets() -> list[str]:
    """The files of the widgets, in their order."""
    text = _native(FILE)
    return re.findall(r"^        (Saver\w+) \{", text[text.index("id: widgets\n") :], re.M)


def _said(widget: str, name: str) -> str:
    found = re.search(
        rf"readonly property (?:string|var) {name}: (.*)$", _native(f"{widget}.qml"), re.M
    )
    return found.group(1) if found else ""


@needs_node
def test_every_item_has_the_places_that_home_assistant_offers() -> None:
    settings = {s.var: s for s in TABLE}
    assert _widgets()[:3] == ["SaverClock", "SaverDate", "SaverWeather"]
    for widget in _widgets():
        key, home = _said(widget, "key").strip('"'), _said(widget, "home").strip('"')
        line = settings[f"SCREENSAVER_{key}_POSITION"]
        assert line.default == home, widget
        assert len(set(line.options)) == 18
        script = (
            'var input = JSON.parse(require("fs").readFileSync(0, "utf8"));\n'
            f"{_function(FILE, 'placeIn')}\n"
            "console.log(JSON.stringify(input.map(function (p) {\n"
            f"    var at = placeIn(p, '{home}'); return [at.edge, at.row, at.side].join('_'); }})));"
        )
        assert _node(script, list(line.options)) == list(line.options)
        assert _node(script, ["", "top", "top_outer_left_x", None]) == [home] * 4


def test_the_forms_of_an_item_are_the_ones_that_home_assistant_offers() -> None:
    """The first is what it has unless set. One with a single form has no setting for it."""
    settings = {s.var: s for s in TABLE}
    for widget in _widgets():
        forms = tuple(re.findall(r'"(\w+)"', _said(widget, "forms")))
        line = settings.get(f"SCREENSAVER_{_said(widget, 'key').strip(chr(34))}_FORM")
        if len(forms) < 2:
            assert line is None, widget
        else:
            assert line is not None, widget
            assert (line.options, line.default) == (forms, forms[0]), widget


def test_every_form_is_drawn_and_said_in_the_manual() -> None:
    """A form that no line of the widget names would look like another one."""
    settings = {s.var: s for s in TABLE}
    manual = (ROOT / "docs" / "MANUAL.md").read_text(encoding="utf-8")
    for widget in _widgets():
        text = _native(f"{widget}.qml")
        forms = re.findall(r'"(\w+)"', _said(widget, "forms"))
        body = re.sub(r"//.*", "", text.replace(_said(widget, "forms"), ""))
        for form in forms[1:]:
            assert re.search(rf'"{form}"|\b{form}: ', body), f"{widget}: {form}"
        line = settings.get(f"SCREENSAVER_{_said(widget, 'key').strip(chr(34))}_FORM")
        for form, name in zip(line.options, line.names, strict=True) if line else ():
            assert re.search(rf"\| `{form}`(?: \(default\))? \| \*\*{name}\*\* \|", manual), form


@needs_node
def test_the_next_hours_begin_after_now_and_the_days_with_today() -> None:
    shown = _said("SaverWeather", "shown") + "".join(
        _native("SaverWeather.qml").split("readonly property var shown: ")[1].split("\n")[1:2]
    )
    script = (
        'var input = JSON.parse(require("fs").readFileSync(0, "utf8"));\n'
        "console.log(JSON.stringify(input.map(function (form) {\n"
        '    var weather = { form: form, now: new Date("2026-12-30T10:12:00Z") }, list = [], table = form !== "large";\n'
        "    for (var h = 9; h < 20; h++)\n"
        '        list.push({ datetime: "2026-12-30T" + (h < 10 ? "0" : "") + h + ":00:00Z" });\n'
        f"    return ({shown.strip().rstrip(';')}).map(function (e) {{ return +e.datetime.slice(11, 13); }});\n"
        "})));"
    )
    assert _node(script, ["hours", "days", "large"]) == [
        [11, 12, 13, 14, 15],
        [9, 10, 11, 12, 13],
        [],
    ]


def test_a_forecast_that_comes_late_is_not_taken_for_another_form() -> None:
    weather = _native("SaverWeather.qml")
    assert "if (weather.form === asked) weather.list = l; });" in weather
    assert "onFormChanged: { list = []; load(); }" in weather
    assert (
        "function onAllLoaded() { if (weather.asking && !weather.list.length) weather.load(); }"
        in weather
    )


@needs_node
def test_the_foreground_reads_its_settings() -> None:
    script = (
        "var on, shade, gradientLevel, shadowLevel, tint, tintColor, places = [], widgets = { children: [\n"
        "    { key: 'CLOCK', home: 'bottom_outer_left', forms: ['large', 'small'], form: 'large' },\n"
        "    { key: 'NEW', home: 'top_inner_center' } ] };\n"
        f"{UI_SETTINGS}\n{_function(FILE, 'level')}\n{_function(FILE, 'placeIn')}\n"
        f"{_function(FILE, 'read')}\nread(settings());\n"
        "return [on, shade, widgets.children[0].form,\n"
        "        places.map(function (p) { return p.edge + p.row + p.side; }).join()];"
    )
    home = "bottomouterleft,topinnercenter"
    cases: dict[tuple[str, str], list[Any]] = {
        ("", ""): [True, "gradient", "large", home],
        ("", "SCREENSAVER_FOREGROUND=panel\nSCREENSAVER_SHADE=dark"): [
            True,
            "gradient",
            "large",
            home,
        ],
        ("SCREENSAVER_FOREGROUND=off", "SCREENSAVER_SHADE=shadow"): [
            False,
            "shadow",
            "large",
            home,
        ],
        (
            'SCREENSAVER_SHADE="nothing"\nSCREENSAVER_CLOCK_POSITION="top_middle_right"',
            "SCREENSAVER_CLOCK_POSITION=top_inner_left\nSCREENSAVER_CLOCK_FORM=small",
        ): [True, "nothing", "small", "topmiddleright,topinnercenter"],
        ("SCREENSAVER_CLOCK_FORM=gone", ""): [True, "gradient", "large", home],
    }
    assert _ui(script, list(cases)) == list(cases.values())


@needs_node
@pytest.mark.parametrize(
    ("overrides", "kiosk_env", "value"),
    [
        ("", "", None),
        ("", "KEY=a\nKEY=b c \n", "b c"),
        ('KEY=""\n', "KEY=a\n", ""),  # emptied in Home Assistant: not the one of kiosk.env
        ("OTHER_KEY=x\nKEY_TWO=y\n", "KEY='a'\n", "a"),
    ],
)
def test_a_setting_comes_from_the_overrides_first(
    overrides: str, kiosk_env: str, value: str | None
) -> None:
    script = f'{UI_SETTINGS}\n{_function("Ha.qml", "setting")}\nreturn setting("KEY");'
    assert _ui(script, [(overrides, kiosk_env)]) == [value]


@needs_node
def test_how_dark_it_is_behind_the_widgets() -> None:
    """The panel and Home Assistant take the same numbers from the files, and have the same defaults."""
    script = (
        "var on, shade, gradientLevel, shadowLevel, tint, tintColor, places = [], widgets = { children: [] };\n"
        f"{UI_SETTINGS}\n{_function(FILE, 'level')}\n{_function(FILE, 'read')}\nread(settings());\n"
        "return [gradientLevel, shadowLevel, tint, tintColor].map(String);"
    )
    names = ["SHADE_GRADIENT_LEVEL", "SHADE_SHADOW_LEVEL", "TINT", "TINT_COLOR"]
    lines = [next(s for s in TABLE if s.var == f"SCREENSAVER_{name}") for name in names]
    unset = [line.default for line in lines]
    cases = [("", "")]
    expected = [unset]
    for text in ("0", "7", "100", "101", "99999", "100000", "-5", "40%", "4.5", "dark", ""):
        cases.append(("", "\n".join(f"{line.var}={text}" for line in lines)))
        expected.append([_MQTT.whole(text, s.default, 0, 100) for s in lines[:3]] + ["#000000"])
    cases.append(('SCREENSAVER_TINT_COLOR="#3A2410"', "SCREENSAVER_TINT_COLOR=#ffffff"))
    expected.append([*unset[:3], "#3A2410"])
    assert _ui(script, cases) == expected
    text = _native(FILE)
    assert text.count("color: Qt.rgba(0, 0, 0, front.gradientLevel / 100)") == 2
    assert "visible: front.tint > 0; color: front.tintColor; opacity: front.tint / 100" in text
    # Over the background, and behind the gradient and the widgets.
    assert (
        text.index("front.tint / 100")
        < text.index("Shade { above: true")
        < text.index("id: widgets\n")
    )


def test_nothing_runs_while_the_screensaver_is_off() -> None:
    assert "active: ss.showing && on" in _native("Screensaver.qml")
    assert "widget.active = Qt.binding(function () { return front.active; })" in _native(FILE)
    assert "Minute { id: minute; running: front.active }" in _native(FILE)
    weather = _native("SaverWeather.qml")
    assert 'readonly property bool asking: active && on && entity !== ""' in weather
    assert "running: weather.asking; repeat: true" in weather
    # The drop shadow is one for all widgets, and is there only while it is seen.
    assert 'active: front.active && front.shade === "shadow"\n' in _native(FILE)
    assert "sourceComponent: SaverShadow { of: widgets; most: front.shadowLevel / 100 }" in _native(
        FILE
    )


def test_the_background_and_the_widgets_do_not_affect_each_other() -> None:
    """Neither is told anything of the other, and each reads only its own settings."""
    saver = _native("Screensaver.qml")
    backgrounds = re.findall(r'"(Saver\w+\.qml)"', saver)
    assert backgrounds
    widgets = re.findall(r"^        (Saver\w+) \{", _native(FILE), re.M)
    assert {"SaverClock", "SaverDate", "SaverWeather"} <= set(widgets)

    def code(text: str) -> str:
        return re.sub(r"//.*", "", text)

    back, front = code(saver[saver.index("    Loader {") :]).split("SaverForeground {")
    front = front[: front.index("\n    }")]
    assert not re.search(r"\bfront\b", back)
    assert not re.search(r"\bback\b|background", front)
    other = r"\bink\b|\bquiet|SCREENSAVER_(CLOCK|DATE|WEATHER|SHADE|TINT|FOREGROUND)"
    for file in backgrounds:
        text = code(_native(file))
        assert not re.search(other, text), file
        assert not re.search(r'"#[0-9a-f]{2}000000"', text), f"{file} darkens a part of its picture"
    other = r"SCREENSAVER_(BACKGROUND|PHOTOS|COLOR)|PHOTO_"
    for file in [FILE, "SaverShadow.qml", *(f"{name}.qml" for name in widgets)]:
        assert not re.search(other, code(_native(file))), file
    assert 'readonly property color ink: "#ffffff"\n' in _native(FILE)
