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
from tests.test_kiosk_ha_settings import TABLE, UI_SETTINGS, _ui, needs_node
from tests.test_kiosk_screensaver_color import _function, _native

ROOM, HIGH, BESIDE, UNDER, BETWEEN = 624, 1176, 24, 28, 48
FILE = "SaverForeground.qml"
Widget = dict[str, Any]


def _widget(place: str, widths: list[int] | None, feet: list[int] | None = None) -> Widget:
    edge, row, side = place.split("_")
    found: Widget = {"edge": edge, "row": row, "side": side}
    if widths:
        found["widths"] = widths
    if feet:
        found["feet"] = feet
    return found


def _lay_out(cases: list[tuple[list[Widget | None], list[int]]], high: int = HIGH) -> list[Any]:
    """[lined, piled] of each (widgets, their heights)."""
    script = (
        'var input = JSON.parse(require("fs").readFileSync(0, "utf8"));\n'
        f"{_function(FILE, 'lineUp')}\n{_function(FILE, 'pile')}\n"
        "console.log(JSON.stringify(input.map(function (c) {\n"
        f"    var lined = lineUp(c[0], {ROOM}, {BESIDE});\n"
        f"    return [lined, pile(lined, c[1], {high}, {BETWEEN}, {UNDER})];\n"
        "})));"
    )
    found = _node(script, cases)
    assert isinstance(found, list)
    return found


def _two(date: int, sky: int, word: int) -> list[Widget | None]:
    return [
        _widget("bottom_outer_left", [date, date, date // 2], [date, date, date // 2]),
        _widget("bottom_outer_right", [max(sky, 254), 254, 254], [sky, word, word]),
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
    lined = _lay_out([(_two(date, sky, word), [220, 180])])[0][0]
    assert [widget["step"] for widget in lined] == [step, step]
    assert [widget["line"] for widget in lined] == [0, 0]
    assert lined[0]["x"] == 0
    assert lined[1]["x"] + lined[1]["width"] == ROOM


@needs_node
def test_what_does_not_fit_beside_the_others_stands_below_them() -> None:
    widgets = [
        _widget(f"top_outer_{side}", [500, 300, 250]) for side in ("right", "left", "center")
    ]
    lined, piled = _lay_out([(widgets, [100, 50, 70])])[0]
    assert [widget["line"] for widget in lined] == [2, 0, 1]  # from the left place to the right one
    assert [widget["step"] for widget in lined] == [0, 0, 0], (
        "each has the whole row, so none is broken"
    )
    assert piled["y"] == [50 + UNDER + 70 + UNDER, 0, 50 + UNDER]


@needs_node
def test_an_item_that_does_not_say_how_wide_it_is_has_the_row_for_itself() -> None:
    widgets = [_widget("bottom_middle_left", None), _widget("bottom_middle_right", [100])]
    lined, piled = _lay_out([(widgets, [60, 40])])[0]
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
    for (widgets, heights), (lined, piled) in zip(cases, _lay_out(cases), strict=True):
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
    assert _widgets()[:2] == ["SaverClock", "SaverWeather"]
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


@needs_node
def test_the_foreground_reads_its_settings() -> None:
    script = (
        "var on, shade, places = [], widgets = { children: [\n"
        "    { key: 'CLOCK', home: 'bottom_outer_left', forms: ['large', 'small'], form: 'large' },\n"
        "    { key: 'NEW', home: 'top_inner_center' } ] };\n"
        f"{UI_SETTINGS}\n{_function(FILE, 'placeIn')}\n{_function(FILE, 'read')}\nread(settings());\n"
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


def test_nothing_runs_while_the_screensaver_is_off() -> None:
    assert "active: ss.showing && on" in _native("Screensaver.qml")
    assert "widget.active = Qt.binding(function () { return front.active; })" in _native(FILE)
    assert "Minute { id: minute; running: clock.active && clock.on }" in _native("SaverClock.qml")
    weather = _native("SaverWeather.qml")
    assert 'readonly property bool asking: active && on && entity !== ""' in weather
    assert "running: weather.asking; repeat: true" in weather
    # The drop shadow is one for all widgets, and is there only while it is seen.
    assert 'active: front.active && front.shade === "shadow"\n' in _native(FILE)
    assert "sourceComponent: SaverShadow { of: widgets }" in _native(FILE)


def test_the_background_and_the_widgets_do_not_affect_each_other() -> None:
    """Neither is told anything of the other, and each reads only its own settings."""
    saver = _native("Screensaver.qml")
    backgrounds = re.findall(r'"(Saver\w+\.qml)"', saver)
    assert backgrounds
    widgets = re.findall(r"^        (Saver\w+) \{", _native(FILE), re.M)
    assert {"SaverClock", "SaverWeather"} <= set(widgets)

    def code(text: str) -> str:
        return re.sub(r"//.*", "", text)

    back, front = code(saver[saver.index("    Loader {") :]).split("SaverForeground {")
    front = front[: front.index("\n    }")]
    assert not re.search(r"\bfront\b", back)
    assert not re.search(r"\bback\b|background", front)
    other = r"\bink\b|\bquiet|SCREENSAVER_(CLOCK|WEATHER|SHADE|FOREGROUND)"
    for file in backgrounds:
        text = code(_native(file))
        assert not re.search(other, text), file
        assert not re.search(r'"#[0-9a-f]{2}000000"', text), f"{file} darkens a part of its picture"
    other = r"SCREENSAVER_(BACKGROUND|PHOTOS|COLOR)|PHOTO_"
    for file in [FILE, "SaverShadow.qml", *(f"{name}.qml" for name in widgets)]:
        assert not re.search(other, code(_native(file))), file
    assert 'readonly property color ink: "#ffffff"\n' in _native(FILE)
