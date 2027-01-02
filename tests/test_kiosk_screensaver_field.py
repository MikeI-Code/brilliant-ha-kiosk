"""The starfield, the rain, and the snow (``SaverField.qml``): their settings, and that they can cover the pages."""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests.test_kiosk_ha_settings import ROOT, TABLE, UI_SETTINGS, _on_files, _ui, needs_node
from tests.test_kiosk_screensaver_color import _function, _native

FIELD = "SaverField.qml"
# file, its own setting, the speed at normal, and its color
KINDS = {
    "STARS": ("SaverStars.qml", "TRAILS", 0.07, "#ffffff"),
    "RAIN": ("SaverRain.qml", "WIND", 0.5, "#a9c8f0"),
    "SNOW": ("SaverSnow.qml", "WIND", 0.08, "#ffffff"),
}
each_kind = pytest.mark.parametrize("kind", KINDS)


def _default(kind: str) -> list[Any]:
    _, _, pace, plain = KINDS[kind]
    return [0, 15, pace, 120, plain]


def _read(kind: str, cases: list[tuple[str, str]]) -> list[Any]:
    """[trail or wind, rate, speed, count, color, log] after each (overrides.env, kiosk.env) was read twice."""
    file, _, pace, plain = KINDS[kind]
    text = _native(file)
    assert f'prefix: "SCREENSAVER_{kind}_"' in text and f"pace: {pace}\n" in text
    assert (f'plain: "{plain}"' in text) == (plain != "#ffffff")
    found = _ui(
        "var said = [], trail, wind, rate, speed, count, color, refused = null;\n"
        f"var prefix = 'SCREENSAVER_{kind}_', pace = {pace}, plain = '{plain}';\nHa.usualRate = 15;\n"
        "console.log = function (line) { said.push(line); };\n"
        f"{UI_SETTINGS}\n{_function(FIELD, 'pick')}\n{_function(FIELD, 'read')}\n"
        f"{_function(file, 'readOwn')}\nread(settings()); read(settings());\n"
        "return [trail === undefined ? wind : trail, rate, speed, count, color, said];",
        cases,
    )
    assert isinstance(found, list)
    return found


@needs_node
@each_kind
def test_without_settings_each_is_as_it_comes(kind: str) -> None:
    cases = [("", ""), ("", "SCREENSAVER_COLOR=#102030")]
    assert _read(kind, cases) == [[*_default(kind), []]] * 2


@needs_node
@each_kind
def test_each_setting_is_taken_and_home_assistants_choice_wins(kind: str) -> None:
    var, own = f"SCREENSAVER_{kind}_", KINDS[kind][1]
    first, second = ("long", "short") if own == "TRAILS" else ("strong_left", "light_right")
    env = (
        f'{var}{own}={first}\n{var}RATE=30\n{var}SPEED=fast\n{var}COUNT=many\n{var}COLOR="#6fb7ff"'
    )
    over = f'{var}{own}="{second}"\n{var}COUNT="few"'
    a, b = _read(kind, [("", env), (over, env)])
    assert a[1:] == [30, 2 * KINDS[kind][2], 300, "#6fb7ff", []]
    assert b[1:] == [30, 2 * KINDS[kind][2], 60, "#6fb7ff", []]
    assert [a[0], b[0]] == {
        "STARS": [0.105, 0.0175],
        "RAIN": [-0.35, 0.12],
        "SNOW": [-0.8, 0.25],
    }[kind]


@needs_node
@each_kind
def test_what_is_none_of_the_choices_is_the_default(kind: str) -> None:
    names = (KINDS[kind][1], "RATE", "SPEED", "COUNT")
    cases = [
        ("", "\n".join(f"SCREENSAVER_{kind}_{name}={bad}" for name in names))
        for bad in ("", "0", "Long", "-1", "12", "constructor")
    ]
    assert _read(kind, cases) == [[*_default(kind), []]] * len(cases)


@needs_node
@each_kind
def test_a_bad_color_is_the_default_and_said_once_in_the_log(kind: str) -> None:
    bad = ["blue", "#fff", "#1b2a41 #5b7fa6 180"]
    found = _read(kind, [("", f'SCREENSAVER_{kind}_COLOR="{color}"') for color in bad])
    said = f"screensaver: SCREENSAVER_{kind}_COLOR is not a color, showing {KINDS[kind][3]}: "
    assert found == [[*_default(kind), [said + color]] for color in bad]


@needs_node
@each_kind
def test_each_choice_of_home_assistant_does_something_and_the_defaults_agree(kind: str) -> None:
    table = {setting.var: setting for setting in TABLE}
    for name in (KINDS[kind][1], "RATE", "SPEED", "COUNT"):
        setting = table[f"SCREENSAVER_{kind}_{name}"]
        shown = _read(kind, [("", f"{setting.var}={option}") for option in setting.options])
        assert len({str(one) for one in shown}) == len(setting.options), name
        assert shown[setting.options.index(setting.default)] == [*_default(kind), []], name
    assert table[f"SCREENSAVER_{kind}_COLOR"].default == KINDS[kind][3]


def test_the_pages_under_it_are_not_drawn() -> None:
    text = _native(FIELD)
    assert "readonly property bool moving: true" in text
    assert 'Rectangle { anchors.fill: parent; color: "black"; visible: !field.bare }' in text
    assert "property bool bare: false" in text and "property bool driven: false" in text


@each_kind
def test_nothing_jumps_when_the_time_starts_again(kind: str) -> None:
    """The number of ways is whole, and the shader has no mod(), which rounds differently on each chip."""
    text = _native(KINDS[kind][0])
    ways = re.search(r"begin\(light, (.*?), way\)", text)
    assert ways and re.fullmatch(r"\d+\.0( \+ floor\([^()]*\))?", ways.group(1))
    assert "mod(" not in text


def test_only_the_lightning_is_animated_and_it_does_not_wait_in_the_animation() -> None:
    """A PauseAnimation asks for every picture while it waits."""
    text = _native("SaverRain.qml")
    assert not re.search(r"PauseAnimation\s*\{|loops:|Behavior", text)
    assert len(re.findall(r"NumberAnimation \{", text)) == 4


@needs_node
def test_an_older_panel_draws_15_pictures_a_second_and_a_newer_one_30() -> None:
    """ha-kiosk-ui.sh says which panel it is (test_kiosk_i350.py); where it does not, it is the lighter one."""
    found = re.search(r"readonly property int usualRate: (.*)", _native("Ha.qml"))
    assert found
    said = [{"video-decoder": text} for text in ("imx\n", "v4l2\n", "")]
    script = f"function readFile(path) {{ return Ha.readFile(path); }}\nreturn {found[1]};"
    assert _on_files(script, said) == [15, 30, 15]
    for file, times in ((FIELD, 2), ("SaverDrift.qml", 2)):
        assert _native(file).count("Ha.usualRate") == times


def test_the_example_settings_leave_the_frame_rate_to_the_panel() -> None:
    """A panel can be set up from this file as it is: a rate in it would count on both generations."""
    text = (ROOT / "config" / "kiosk.env.example").read_text(encoding="utf-8")
    assert len(re.findall(r"^#SCREENSAVER_\w+_RATE=", text, re.M)) == 4
    assert not re.search(r"^SCREENSAVER_\w+_RATE=", text, re.M)
