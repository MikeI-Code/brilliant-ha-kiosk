"""The starfield of the screensaver (``SaverStars.qml``): its settings, and that it can cover the pages."""

from __future__ import annotations

import re
from typing import Any

from tests.test_kiosk_ha_settings import TABLE, UI_SETTINGS, _ui, needs_node
from tests.test_kiosk_screensaver_color import _function, _native

FILE = "SaverStars.qml"
DEFAULT = [0, 15, 0.07, 120, "#ffffff"]


def _read(cases: list[tuple[str, str]]) -> list[Any]:
    """[trail, rate, speed, count, color, log] after the stars have read each (overrides.env, kiosk.env) twice."""
    found = _ui(
        "var said = [], trail, rate, speed, count, color, refused = null;\n"
        "console.log = function (line) { said.push(line); };\n"
        f"{UI_SETTINGS}\n{_function(FILE, 'read')}\n"
        "read(settings()); read(settings()); return [trail, rate, speed, count, color, said];",
        cases,
    )
    assert isinstance(found, list)
    return found


@needs_node
def test_without_settings_there_are_120_white_stars_without_trails() -> None:
    assert _read([("", ""), ("", "SCREENSAVER_COLOR=#102030")]) == [[*DEFAULT, []]] * 2


@needs_node
def test_each_setting_is_taken_and_home_assistants_choice_wins() -> None:
    env = (
        "SCREENSAVER_STARS_TRAILS=long\nSCREENSAVER_STARS_RATE=30\nSCREENSAVER_STARS_SPEED=fast\n"
        'SCREENSAVER_STARS_COUNT=many\nSCREENSAVER_STARS_COLOR="#6fb7ff"'
    )
    over = 'SCREENSAVER_STARS_TRAILS="short"\nSCREENSAVER_STARS_COUNT="few"'
    assert _read([("", env), (over, env)]) == [
        [1.5, 30, 0.14, 300, "#6fb7ff", []],
        [0.25, 30, 0.14, 60, "#6fb7ff", []],
    ]


@needs_node
def test_what_is_none_of_the_choices_is_the_default() -> None:
    cases = [
        (
            "",
            "\n".join(
                f"SCREENSAVER_STARS_{name}={bad}" for name in ("TRAILS", "RATE", "SPEED", "COUNT")
            ),
        )
        for bad in ("", "0", "Long", "-1", "12", "constructor")
    ]
    assert _read(cases) == [[*DEFAULT, []]] * len(cases)


@needs_node
def test_a_bad_color_is_white_and_said_once_in_the_log() -> None:
    for bad in ("blue", "#fff", "#1b2a41 #5b7fa6 180"):
        *shown, said = _read([("", f'SCREENSAVER_STARS_COLOR="{bad}"')])[0]
        assert shown == DEFAULT
        assert said == [
            f"screensaver: SCREENSAVER_STARS_COLOR is not a color, showing white: {bad}"
        ]


def test_the_choices_and_defaults_are_those_of_home_assistant() -> None:
    table = {setting.key: setting for setting in TABLE}
    text = _function(FILE, "read")
    for name in ("trails", "rate", "speed", "count"):
        listed = re.search(rf'pick\("{name.upper()}", \{{(.*?)\}}, "(\w+)"\)', text)
        assert listed
        setting = table[f"screensaver_stars_{name}"]
        assert tuple(re.findall(r'"?(\w+)"?: ', listed[1])) == setting.options
        assert listed[2] == setting.default


def test_the_pages_under_it_are_not_drawn_and_its_ink_is_white() -> None:
    text = _native(FILE)
    assert "readonly property bool moving: true" in text
    assert 'Rectangle { anchors.fill: parent; color: "black" }' in text
    assert _function(FILE, "ink") == '    function ink(x, y) { return "#ffffff"; }'
