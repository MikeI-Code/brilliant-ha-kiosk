"""The moving gradient, a screensaver background (``SaverDrift.qml``): its settings, its movement, and its ink."""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests.test_kiosk_dashboard_buttons import _node
from tests.test_kiosk_ha_settings import TABLE, UI_SETTINGS, _ui, needs_node
from tests.test_kiosk_screensaver_color import _function, _native

FILE = "SaverDrift.qml"
UNSET = {"colors": ["#0b1d3a", "#1f5f8b", "#6a3d7c"], "angle": 180}
DEFAULT = ["waves", 15, 3]


def _read(cases: list[tuple[str, str]], theme: str = '{ bg: "#0e1013" }') -> list[Any]:
    """[look, rate, speed, colors, angle, log] after the gradient has read each (overrides.env, kiosk.env) twice."""
    unset = re.search(r'SaverColor \{.*key: "(\w+)"; unset: "([^"]+)" \}', _native(FILE))
    assert unset
    found = _ui(
        f"var Theme = {theme}, said = [], look, rate, speed;\n"
        "console.log = function (line) { said.push(line); };\n"
        "var chosen = (function () {\n"
        f'    var color = {{}}, colors = ["#000000"], angle = 180, refused = null, key = "{unset[1]}", unset = "{unset[2]}";\n'
        f"{_function('SaverColor.qml', 'read')}\n{_function('SaverColor.qml', 'themeColor')}\n"
        "    return { read: read, now: function () { return [colors, angle]; } };\n})();\n"
        f"{UI_SETTINGS}\n{_function(FILE, 'read')}\n"
        "read(settings()); read(settings()); return [look, rate, speed].concat(chosen.now(), [said]);",
        cases,
    )
    assert isinstance(found, list)
    return found


def _run(script: str, colors: list[str], more: Any = None) -> Any:
    names = ("round", "channels", "ring", "luminance", "bestInk")
    return _node(
        'var input = JSON.parse(require("fs").readFileSync(0, "utf8")), colors = input[0], more = input[1], t = 0;\n'
        "var Qt = { rgba: function (r, g, b) { return [r, g, b]; } };\n"
        + "\n".join(_function(FILE, name) for name in names)
        + f"\nconsole.log(JSON.stringify((function () {{ {script} }})()));",
        [colors, more],
    )


@needs_node
def test_without_settings_it_is_blue_and_purple_waves() -> None:
    shown = [*DEFAULT, UNSET["colors"], UNSET["angle"], []]
    assert _read([("", ""), ("", "SCREENSAVER_COLOR=#ffffff")]) == [shown, shown]


@needs_node
def test_each_setting_is_taken_and_home_assistants_choice_wins() -> None:
    env = (
        'SCREENSAVER_GRADIENT_LOOK=areas\nSCREENSAVER_GRADIENT_COLOR="#102030 #a0b0c0 90"\n'
        "SCREENSAVER_GRADIENT_SPEED=6\nSCREENSAVER_GRADIENT_RATE=30"
    )
    over = 'SCREENSAVER_GRADIENT_LOOK="bands"\nSCREENSAVER_GRADIENT_RATE="10"'
    colors = ["#102030", "#a0b0c0"]
    assert _read([("", env), (over, env)]) == [
        ["areas", 30, 6, colors, 90, []],
        ["bands", 10, 6, colors, 90, []],
    ]


@needs_node
def test_what_is_none_of_the_choices_is_the_default() -> None:
    bad = [("Waves", "20", "fast"), ("", "", ""), ("clouds", "0", "2.5"), ("wave", "-1", "-2")]
    cases = [
        (
            "",
            f"SCREENSAVER_GRADIENT_LOOK={a}\nSCREENSAVER_GRADIENT_RATE={b}\nSCREENSAVER_GRADIENT_SPEED={c}",
        )
        for a, b, c in bad
    ]
    assert [found[:3] for found in _read(cases)] == [DEFAULT] * len(cases)
    ends = [("", f"SCREENSAVER_GRADIENT_SPEED={speed}") for speed in (0, 1, 6, 99)]
    assert [found[2] for found in _read(ends)] == [1, 1, 6, 6]


@needs_node
def test_bad_colors_are_the_default_ones_and_said_once_in_the_log() -> None:
    colors, angle, said = _read([("", "SCREENSAVER_GRADIENT_COLOR=blue")])[0][3:]
    assert (colors, angle) == (UNSET["colors"], UNSET["angle"])
    assert len(said) == 1
    assert "SCREENSAVER_GRADIENT_COLOR is not a color or gradient, showing #0b1d3a" in said[0]


@needs_node
def test_it_takes_the_themes_colors() -> None:
    case = [("", "SCREENSAVER_GRADIENT_COLOR=theme")]
    theme = '{ bg: "#13264b", style: { colors: ["#0a1428", "#1b3358"], angle: 160 } }'
    assert _read(case, theme)[0][3:] == [["#0a1428", "#1b3358"], 160, []]
    assert _read(case)[0][3:] == [["#0e1013"], 180, []]  # one color: it stands still
    assert "running: drift.running && drift.colors.length > 1;" in _native(FILE)


def test_the_choices_are_those_of_home_assistant() -> None:
    table = {setting.key: setting for setting in TABLE}
    text = _function(FILE, "read")
    for key, name in (("look", "LOOK"), ("rate", "RATE")):
        listed = re.search(rf'_{name}"\);\n.*?\[([^\]]+)\]', text)
        assert listed
        assert (
            tuple(re.findall(r'"(\w+)"', listed[1])) == table[f"screensaver_gradient_{key}"].options
        )
    speed = table["screensaver_gradient_speed"]
    assert f"Math.max({speed.low}, Math.min({speed.high}," in text
    options = table["screensaver_background"].options
    assert set(options) == set(re.findall(r'(\w+): "Saver\w+\.qml"', _native("Screensaver.qml")))


@needs_node
def test_the_end_of_the_way_meets_its_start_and_no_color_jumps() -> None:
    colors = ["#0b1d3a", "#1f5f8b", "#6a3d7c", "#ffffff"]
    script = (
        "var ends = more.map(function (n) { t = 3119.999; var a = Math.sin(round(n)); t = 0; return Math.abs(a - Math.sin(round(n))); });\n"
        "var step = 0, last = ring(-1); for (var at = -1; at <= 9; at += 0.01) { var c = ring(at);\n"
        "    c.forEach(function (v, k) { step = Math.max(step, Math.abs(v - last[k])); }); last = c; }\n"
        "return [Math.max.apply(null, ends), step, ring(0), ring(4), ring(-4)];"
    )
    rounds = [int(n) for n in re.findall(r"drift\.round\((\d+)\)", _native(FILE))]
    assert rounds
    ends, step, first, after, before = _run(script, colors, rounds)
    assert ends < 0.001
    assert step < 0.02
    assert first == after == before


@needs_node
@pytest.mark.parametrize(
    ("colors", "ink"),
    [
        (["#0b1d3a", "#1f5f8b", "#6a3d7c"], "#ffffff"),
        (["#fde2c8", "#f7b7a3", "#cfe3f5"], "#000000"),
        (["#000000", "#102030"], "#ffffff"),
        (["#ffffff"], "#000000"),
    ],
)
def test_the_widgets_have_one_ink_for_all_colors_that_can_come_under_them(
    colors: list[str], ink: str
) -> None:
    assert _run("return bestInk();", colors) == ink
    assert _function(FILE, "ink") == "    function ink(x, y) { return best; }"


def test_the_pages_under_it_are_not_drawn_while_it_moves() -> None:
    main, saver = _native("main.qml"), _native("Screensaver.qml")
    assert "opacity: saver.covers ? 0 : Ha.connected ? 1 : 0.6" in main
    assert "id: tabs\n        opacity: saver.covers ? 0 : 1\n" in main
    assert "covers: showing && back.item !== null && back.item.moving === true" in saver
    assert "readonly property bool moving: true" in _native(FILE)
    assert not re.search(
        r"property bool moving\b", _native("SaverPhotos.qml") + _native("SaverColor.qml")
    )
