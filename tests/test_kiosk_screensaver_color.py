"""A color or gradient as the screensaver (``STOCK_ART=color``, ``SCREENSAVER_COLOR``).

Three programs take part: ha-kiosk-display.sh lists the photos (none for a color), Screensaver.qml
reads the color and draws it, and ha-kiosk-mqtt.py offers both settings to Home Assistant. Each is
tested with what a panel that already runs the kiosk may have in ``STOCK_ART``: only ``off`` changes.
It was "your own photos alone" and now counts as ``color``, which is black unless a color is set.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_ha_settings import (
    DISPLAY,
    _change,
    _overrides,
    _send,
    _state,
    _ui,
    needs_node,
    panel,  # noqa: F401  (fixture)
)
from tests.test_kiosk_i350 import _sh, _shell_function
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent
NATIVE = ROOT / "native"
# What STOCK_ART could be before there was a color and still shows pictures ("off" is on its own), and "only".
PICTURES = ["", "fallback", "mix", "only", "Mix", "none"]


# ---------------------------------------------------------------- the photo list


def _listed(tmp_path: Path, stock_art: str | None, *, photos: bool) -> tuple[set[str], str]:
    """The pictures ``build_photos`` lists for one STOCK_ART (None: not set), and what it logs."""
    stock = tmp_path / "stock" / "nature"
    stock.mkdir(parents=True, exist_ok=True)
    own = tmp_path / "own"
    own.mkdir(exist_ok=True)
    picture = b"\xff\xd8\xff\xe0"  # a JPEG by its first bytes, which is all the script reads
    (stock / "stock.jpg").write_bytes(picture)
    for old in own.iterdir():
        old.unlink()
    if photos:
        (own / "mine.jpg").write_bytes(picture)
    script = (ROOT / "kiosk" / "ha-kiosk-display.sh").read_text(encoding="utf-8")
    # The lines that settle the choice when the service starts.
    start = re.search(
        r"^STOCK_ART=\$\{STOCK_ART:-fallback\}\ncase \"\$STOCK_ART\" in\n.*?^esac$",
        script,
        re.M | re.S,
    )
    assert start
    said = _sh(
        f"STATE_DIR='{tmp_path}' PHOTO_DIRS='' OWN_PHOTO_DIRS='{own}'"
        f" BRILLIANT_PHOTO_DIRS='{tmp_path}/none' STOCK_DIR='{tmp_path}/stock' STOCK_LIBS=nature\n"
        + (f"STOCK_ART='{stock_art}'\n" if stock_art is not None else "")
        + start.group()
        + "\n"
        + "\n".join(
            _shell_function("ha-kiosk-display.sh", name)
            for name in ("list_images", "list_stock", "build_photos")
        )
        + "\nbuild_photos"
    )
    listed = (tmp_path / "photos.txt").read_text().splitlines()
    return {Path(line).stem for line in listed}, said


@pytest.mark.parametrize(
    ("stock_art", "with_photos", "without"),
    [
        (None, {"mine"}, {"stock"}),
        ("", {"mine"}, {"stock"}),
        ("fallback", {"mine"}, {"stock"}),
        ("mix", {"mine", "stock"}, {"stock"}),
        ("only", {"stock"}, {"stock"}),
        ("off", set(), set()),  # from older versions: as color, whether there are photos or not
        ("Mix", {"mine"}, {"stock"}),  # anything unknown was fallback, and still is
        ("none", {"mine"}, {"stock"}),
        ("color", set(), set()),
    ],
)
def test_what_each_choice_of_stock_art_lists(
    tmp_path: Path, stock_art: str | None, with_photos: set[str], without: set[str]
) -> None:
    assert _listed(tmp_path, stock_art, photos=True)[0] == with_photos
    assert _listed(tmp_path, stock_art, photos=False)[0] == without


@pytest.mark.parametrize(
    ("stock_art", "reported"),
    [
        (None, False),
        ("fallback", False),
        ("mix", False),
        ("only", False),
        ("off", False),  # known, with a line of its own
        ("color", False),
        ("Mix", True),
        ("colour", True),  # the mistake to expect with the new choice
        ("Color", True),
    ],
)
def test_an_unknown_choice_of_stock_art_is_said_in_the_log(
    tmp_path: Path, stock_art: str | None, reported: bool
) -> None:
    said = _listed(tmp_path, stock_art, photos=True)[1]
    assert (f"STOCK_ART={stock_art} is not" in said) is reported
    assert ("using fallback" in said) is reported


def test_the_log_says_what_becomes_of_off(tmp_path: Path) -> None:
    said = _listed(tmp_path, "off", photos=True)[1]
    assert "STOCK_ART=off is from an older version: using color" in said
    assert "0 screensaver photos (a color instead)" in said
    assert "older version" not in _listed(tmp_path, "color", photos=True)[1]


def test_the_log_says_that_a_color_takes_the_place_of_the_photos(tmp_path: Path) -> None:
    assert "0 screensaver photos (a color instead)" in _listed(tmp_path, "color", photos=True)[1]


# ---------------------------------------------------------------- the screen


def _native(file: str) -> str:
    return (NATIVE / file).read_text(encoding="utf-8")


def _function(file: str, name: str) -> str:
    text = _native(file)
    # A function of one line, or one that ends with the brace at its own depth.
    found = re.search(rf"^    function {name}\(.*}}$", text, re.M) or re.search(
        rf"^    function {name}\(.*?^    }}$", text, re.M | re.S
    )
    assert found, f"{name}() not found in {file}"
    return found.group()


def _saver(script: str, cases: list[tuple[str, str]], theme: str = '{ bg: "#0e1013" }') -> Any:
    """What ``script`` returns after Screensaver.qml has read each (overrides.env, kiosk.env).
    ``said`` is what it logged, ``theme`` stands in for Theme.qml."""
    return _ui(
        f"var Theme = {theme};\n"
        "var colors = [], angle = 180, refused = null, width = 480, height = 800, said = [];\n"
        "console.log = function (line) { said.push(line); };\n"
        + "\n".join(
            [_function("Screensaver.qml", name) for name in ("readColor", "themeColor", "inkAt")]
            + [_function("GradientFill.qml", name) for name in ("stopColor", "stopPlace")]
        )
        + "\nreadColor(); var plain = colors.length > 0;\n"
        + script,
        cases,
    )


@needs_node
@pytest.mark.parametrize("old", PICTURES)
def test_every_other_choice_shows_pictures_and_no_color(old: str) -> None:
    line = f"STOCK_ART={old}" if old else ""
    cases = [
        ("", line),
        ("", f'STOCK_ART="{old}"'),
        (line, ""),
        ("", line + '\nSCREENSAVER_COLOR="#102030"'),  # a color alone asks for nothing
        ('SCREENSAVER_COLOR="#102030 #a0b0c0 90"', line),
    ]
    assert _saver("return [colors, plain, said];", cases) == [[[], False, []]] * len(cases)


@needs_node
def test_off_from_an_older_version_is_black_until_a_color_is_set() -> None:
    cases: dict[tuple[str, str], list[Any]] = {
        ("", "STOCK_ART=off"): [["#000000"], 180, "#ffffff"],  # a white clock on black
        ("", 'STOCK_ART="off"'): [["#000000"], 180, "#ffffff"],
        ('STOCK_ART="off"', "STOCK_ART=mix"): [["#000000"], 180, "#ffffff"],
        # Home Assistant shows "color" for it, so the color chosen there has to count.
        ('SCREENSAVER_COLOR="#ffe9a8"', "STOCK_ART=off"): [["#ffe9a8"], 180, "#000000"],
    }
    assert _saver("return [colors, angle, inkAt(0.2, 0.88)];", list(cases)) == list(cases.values())


@needs_node
def test_the_screensaver_shows_a_color_only_when_it_is_chosen() -> None:
    color = "STOCK_ART=color\n"
    cases: dict[tuple[str, str], list[Any]] = {
        ("", color): [["#000000"], 180],  # no color named: black
        ("", 'STOCK_ART="color"'): [["#000000"], 180],
        ("", color + 'SCREENSAVER_COLOR="#102030"'): [["#102030"], 180],
        ("", color + "SCREENSAVER_COLOR=#102030"): [["#102030"], 180],
        ("", color + "SCREENSAVER_COLOR='#102030'"): [["#102030"], 180],
        ("", color + 'SCREENSAVER_COLOR="#102030 #A0B0C0 90"'): [["#102030", "#A0B0C0"], 90],
        ("", color + 'SCREENSAVER_COLOR="#111111 #222222 #333333 #444444 0"'): [
            ["#111111", "#222222", "#333333", "#444444"],
            0,
        ],
        # Home Assistant's choice (overrides.env) wins over kiosk.env, for both settings.
        ('STOCK_ART="color"', "STOCK_ART=mix"): [["#000000"], 180],
        ('STOCK_ART="mix"', color): [[], 180],
        ('SCREENSAVER_COLOR="#a0b0c0"', color + 'SCREENSAVER_COLOR="#102030"'): [["#a0b0c0"], 180],
        # kiosk.env can be several files put together: the last line of a setting counts.
        (
            "",
            "STOCK_ART=mix\n" + color + 'SCREENSAVER_COLOR="#102030"\nSCREENSAVER_COLOR="#a0b0c0"',
        ): [
            ["#a0b0c0"],
            180,
        ],
        ("", color + "STOCK_ART=mix"): [[], 180],
    }
    assert _saver("return [colors, angle];", list(cases)) == list(cases.values())


@needs_node
@pytest.mark.parametrize(
    "bad",
    [
        "blue",
        "#fff",
        "#12345g",
        "",
        "#102030 #a0b0c0",  # a gradient without its direction
        "#102030 90",  # a direction without a second color
        "#102030, #a0b0c0, 90",
        "#102030  #a0b0c0 90",
        "#111111 #222222 #333333 #444444 #555555 90",
        "#102030 #a0b0c0 90deg",
        "linear-gradient(#102030, #a0b0c0)",
    ],
)
def test_what_is_no_color_is_shown_as_black_and_said_in_the_log(bad: str) -> None:
    case = ("", f'STOCK_ART=color\nSCREENSAVER_COLOR="{bad}"')
    colors, angle, said = _saver("readColor(); return [colors, angle, said];", [case])[0]
    assert (colors, angle) == (["#000000"], 180)
    assert len(said) == 1, "once, not at every look"
    assert said[0].startswith(
        "screensaver: SCREENSAVER_COLOR is not a color or gradient, showing black"
    )
    assert bad[:40] in said[0]


@needs_node
@pytest.mark.parametrize(
    ("theme", "shown"),
    [
        ('{ bg: "#0e1013" }', [["#0e1013"], 180]),  # as Theme.qml is now
        # With themes it has \"style\", worked out from the theme (Style.mjs).
        (
            '{ bg: "#13264b", style: { colors: ["#0a1428", "#1b3358"], angle: 160 } }',
            [["#0a1428", "#1b3358"], 160],
        ),
        ('{ bg: "#000000", style: { colors: ["#ebe5d2"], angle: 180 } }', [["#ebe5d2"], 180]),
    ],
)
def test_theme_is_the_background_of_the_panels_own_screens(theme: str, shown: list[Any]) -> None:
    cases = [
        ("", f"STOCK_ART=color\nSCREENSAVER_COLOR={word}") for word in ("theme", "Theme", '"theme"')
    ]
    assert _saver("return [colors, angle, said];", cases, theme) == [[*shown, []]] * 3
    without = [("", "SCREENSAVER_COLOR=theme"), ("", "STOCK_ART=mix\nSCREENSAVER_COLOR=theme")]
    assert _saver("return colors;", without, theme) == [[], []]


def test_the_background_of_the_screens_is_where_the_screensaver_looks_for_it() -> None:
    assert re.search(r'property color bg: ("#[0-9a-f]{6}"|style\.)', _native("Theme.qml"))
    assert re.search(r"^    color: Theme\.bg$", _native("main.qml"), re.M)


@needs_node
def test_a_color_that_is_one_says_nothing_in_the_log() -> None:
    cases = [
        ("", f'STOCK_ART=color\nSCREENSAVER_COLOR="{value}"')
        for value in ("#102030", "#102030 #a0b0c0 90")
    ]
    assert _saver("return said;", cases) == [[], []]


@needs_node
def test_the_gradient_spreads_its_colors_evenly_over_the_screen() -> None:
    stops = "return [0, 1, 2, 3].map(function (i) { return [stopPlace(i), stopColor(i)]; });"
    cases = [
        ("", f'STOCK_ART=color\nSCREENSAVER_COLOR="{value}"')
        for value in ("#111111 #222222 0", "#111111 #222222 #333333 0")
    ]
    assert _saver(stops, cases) == [
        [[0, "#111111"], [1, "#222222"], [1, "#222222"], [1, "#222222"]],
        [[0, "#111111"], [0.5, "#222222"], [1, "#333333"], [1, "#333333"]],
    ]


@needs_node
@pytest.mark.parametrize(
    ("color", "clock", "weather"),
    [
        ("#1b2a41", "#ffffff", "#ffffff"),
        ("#ffe9a8", "#000000", "#000000"),
        ("#000000 #ffffff 180", "#000000", "#000000"),  # light at the bottom, where both stand
        ("#000000 #ffffff 0", "#ffffff", "#ffffff"),
        ("#000000 #ffffff 90", "#ffffff", "#000000"),
        ("#000000 #ffffff 270", "#000000", "#ffffff"),
    ],
)
def test_clock_and_weather_can_be_read_on_the_color_behind_them(
    color: str, clock: str, weather: str
) -> None:
    case = ("", f'STOCK_ART=color\nSCREENSAVER_COLOR="{color}"')
    assert _saver("return [inkAt(0.2, 0.88), inkAt(0.8, 0.88)];", [case]) == [[clock, weather]]


def test_the_screensaver_draws_the_color_over_the_photos_and_loads_none() -> None:
    saver = (NATIVE / "Screensaver.qml").read_text(encoding="utf-8")
    assert (
        "GradientFill { anchors.fill: parent; visible: ss.plain; colors: ss.colors; angle: ss.angle }"
        in saver
    )
    assert saver.index("id: imgB") < saver.index("GradientFill {") < saver.index("Qt.formatTime")
    assert 'var list = plain ? [] : Ha.readFile("/run/ha-kiosk-display/photos.txt")' in saver
    assert (
        saver.index("readColor();\n        var list") > 0
    )  # the color is known before the photos are read


def test_a_new_color_is_read_when_the_bridge_tells_of_it_and_by_the_clock_only_without_that() -> (
    None
):
    saver = _native("Screensaver.qml")
    assert (
        'function onKindChanged(kind) { if (kind === "settings" && ss.active && ss.plain) ss.readColor(); }'
        in saver
    )
    assert (
        "interval: 5000; running: ss.active && ss.plain && !Panel.told.settings; repeat: true;"
        " onTriggered: ss.readColor()" in saver
    )
    # The photos rest while a color shows.
    assert "running: ss.active && !ss.plain; repeat: true; onTriggered: ss.advance()" in saver


def test_a_new_theme_is_taken_whichever_of_the_two_hears_of_it_first() -> None:
    """main.qml takes the theme from the same files on the same notice, maybe after readColor()."""
    saver = _native("Screensaver.qml")
    assert "readonly property string themed: themeColor()" in saver
    assert "onThemedChanged: if (active && plain) readColor()" in saver


# ---------------------------------------------------------------- Home Assistant


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        ("", "fallback"),
        ("STOCK_ART=fallback", "fallback"),
        ("STOCK_ART=mix", "mix"),
        ("STOCK_ART=only", "only"),
        ("STOCK_ART=off", "color"),  # from an older version; Screensaver color then says #000000
        ("STOCK_ART=Mix", "fallback"),  # what the display service makes of it
        ("STOCK_ART=none", "fallback"),
        ("STOCK_ART=color", "color"),
    ],
)
def test_home_assistant_shows_the_choice_the_panel_goes_by_and_changes_nothing(
    panel: Any,  # noqa: F811
    line: str,
    shown: str,
) -> None:
    panel.c.is_connected = lambda: True
    panel.kiosk_only = True  # the settings alone, without the wired lights
    panel.kiosk_env.write_text(line + "\n")
    panel._poll()
    panel._poll()
    assert _state(panel, "stock_art") == shown
    assert _overrides(panel) == {}  # an update rewrites no setting of the panel
    assert panel.mod.restarts == []


@pytest.mark.parametrize("choice", ["fallback", "mix", "only", "color"])
def test_a_choice_from_home_assistant_restarts_the_display_service(panel: Any, choice: str) -> None:  # noqa: F811
    _send(panel, "stock_art", choice)
    assert _overrides(panel) == {"STOCK_ART": choice}
    assert panel.mod.restarts == [DISPLAY]
    assert _change(panel) == ("applied", "stock_art", None)


@pytest.mark.parametrize("payload", ["off", "Off", "Color", "colour", ""])
def test_a_choice_that_is_none_is_refused(panel: Any, payload: str) -> None:  # noqa: F811
    _send(panel, "stock_art", payload)
    assert _change(panel) == ("refused", "stock_art", "not_an_option")
    assert _overrides(panel) == {}


def test_off_is_not_offered_and_reads_as_the_color_black(panel: Any) -> None:  # noqa: F811
    assert "off" not in panel.mod.SETTING_BY_KEY["stock_art"].options
    panel.kiosk_env.write_text("STOCK_ART=off\n")
    assert _state(panel, "stock_art") == "color"
    assert _state(panel, "screensaver_color") == "#000000"


def test_a_color_from_home_assistant_is_written_and_restarts_nothing(panel: Any) -> None:  # noqa: F811
    _send(panel, "screensaver_color", "#1b2a41 #5b7fa6 180")
    assert _overrides(panel) == {"SCREENSAVER_COLOR": "#1b2a41 #5b7fa6 180"}
    text = Path(panel.mod.OVERRIDES).read_text(encoding="utf-8")
    assert 'SCREENSAVER_COLOR="#1b2a41 #5b7fa6 180"\n' in text  # in quotes, for its spaces
    assert panel.mod.restarts == []
    assert _state(panel, "screensaver_color") == "#1b2a41 #5b7fa6 180"


def test_a_color_that_is_none_is_refused_with_its_reason(panel: Any) -> None:  # noqa: F811
    _send(panel, "screensaver_color", "#1b2a41")
    _send(panel, "screensaver_color", "blue")
    assert _change(panel) == ("refused", "screensaver_color", "not_a_color")
    assert _overrides(panel) == {"SCREENSAVER_COLOR": "#1b2a41"}  # the old one stays


def test_a_color_written_by_hand_that_is_none_is_not_shown_as_one(panel: Any) -> None:  # noqa: F811
    """The screen shows black and says so in its log; Home Assistant is told nothing it would
    refuse, and the entity keeps no state."""
    panel.kiosk_env.write_text('STOCK_ART=color\nSCREENSAVER_COLOR="blue"\n')
    panel._poll_settings()
    assert "screensaver_color" not in panel.last
    assert panel.last["stock_art"] == "color"


def test_the_form_in_home_assistant_takes_what_the_screen_takes(panel: Any) -> None:  # noqa: F811
    """One way of writing a gradient: the pattern of the entity and the one in Screensaver.qml."""
    saver = (NATIVE / "Screensaver.qml").read_text(encoding="utf-8")
    assert 'one = "#[0-9a-f]{6}"' in saver
    assert 'RegExp("^" + one + "(( " + one + "){1,3} \\\\d{1,3})?$", "i")' in saver
    line = panel.mod.SETTING_BY_KEY["screensaver_color"]
    assert "/^[Tt]heme$/" in saver
    assert line.pattern == "[Tt]heme|#[0-9A-Fa-f]{6}(( #[0-9A-Fa-f]{6}){1,3} [0-9]{1,3})?"
    assert (line.low, line.high) == (len("theme"), len("#111111 #222222 #333333 #444444 359"))
