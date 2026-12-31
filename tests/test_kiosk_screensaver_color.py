"""The screensaver background (``SCREENSAVER_BACKGROUND``): photos, and which (``SCREENSAVER_PHOTOS``),
or a color (``SCREENSAVER_COLOR``).

Three programs take part: ha-kiosk-display.sh lists the photos, whatever the background is,
Screensaver.qml chooses between them and the color, and ha-kiosk-mqtt.py offers the settings to Home
Assistant. Each is tested with what a panel that already runs the kiosk may have in ``STOCK_ART``, the
old name of SCREENSAVER_PHOTOS: it keeps its meaning, and counts only where the new name is not set.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from jinja2 import Environment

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
# What STOCK_ART, the old name, may hold on a panel. "only" and "color" were never values of it.
OLD = ["", "fallback", "mix", "off", "Mix", "none", "only", "color"]


# ---------------------------------------------------------------- the photo list


def _listed(
    tmp_path: Path, choice: str | None, *, photos: bool, old: str | None = None, more: str = ""
) -> tuple[set[str], str]:
    """The pictures ``build_photos`` lists for one SCREENSAVER_PHOTOS and one STOCK_ART
    (None: not set), and what the service logs. ``more``: other settings."""
    stock = tmp_path / "stock" / "nature"
    stock.mkdir(parents=True, exist_ok=True)
    own = tmp_path / "own"
    own.mkdir(exist_ok=True)
    picture = b"\xff\xd8\xff\xe0"  # a JPEG by its first bytes, which is all the script reads
    (stock / "stock.jpg").write_bytes(picture)
    for left in own.iterdir():
        left.unlink()
    if photos:
        (own / "mine.jpg").write_bytes(picture)
    script = (ROOT / "kiosk" / "ha-kiosk-display.sh").read_text(encoding="utf-8")
    # The lines that settle the choice when the service starts.
    start = re.search(
        r"^if \[ -z \"\$SCREENSAVER_PHOTOS\" \]; then\n.*?^fi\ncase .*?^esac$",
        script,
        re.M | re.S,
    )
    assert start
    said = _sh(
        f"STATE_DIR='{tmp_path}' PHOTO_DIRS='' OWN_PHOTO_DIRS='{own}'"
        f" BRILLIANT_PHOTO_DIRS='{tmp_path}/none' STOCK_DIR='{tmp_path}/stock' STOCK_LIBS=nature\n"
        + more
        + (f"SCREENSAVER_PHOTOS='{choice}'\n" if choice is not None else "")
        + (f"STOCK_ART='{old}'\n" if old is not None else "")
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
    ("choice", "with_photos", "without"),
    [
        (None, {"mine"}, {"stock"}),
        ("", {"mine"}, {"stock"}),
        ("fallback", {"mine"}, {"stock"}),
        ("only_mine", {"mine"}, set()),
        ("mix", {"mine", "stock"}, {"stock"}),
        ("only_stock", {"stock"}, {"stock"}),
        ("Mix", {"mine"}, {"stock"}),  # anything unknown is fallback
        ("off", {"mine"}, {"stock"}),  # a value of the old name only
        ("color", {"mine"}, {"stock"}),  # a background, not a choice of photos
    ],
)
def test_what_each_choice_of_photos_lists(
    tmp_path: Path, choice: str | None, with_photos: set[str], without: set[str]
) -> None:
    assert _listed(tmp_path, choice, photos=True)[0] == with_photos
    assert _listed(tmp_path, choice, photos=False)[0] == without


@pytest.mark.parametrize(
    ("old", "with_photos", "without"),
    [
        ("", {"mine"}, {"stock"}),
        ("fallback", {"mine"}, {"stock"}),
        ("mix", {"mine", "stock"}, {"stock"}),
        ("off", {"mine"}, set()),
        ("Mix", {"mine"}, {"stock"}),
        ("none", {"mine"}, {"stock"}),
        ("only", {"mine"}, {"stock"}),
        ("color", {"mine"}, {"stock"}),
    ],
)
def test_a_panel_with_the_old_name_shows_what_it_always_did(
    tmp_path: Path, old: str, with_photos: set[str], without: set[str]
) -> None:
    """What build_photos of v1.7.8 lists for each STOCK_ART, before there was another name."""
    assert _listed(tmp_path, None, photos=True, old=old)[0] == with_photos
    assert _listed(tmp_path, None, photos=False, old=old)[0] == without


def test_the_new_name_wins_over_the_old_one_and_the_log_says_so(tmp_path: Path) -> None:
    listed, said = _listed(tmp_path, "only_stock", photos=True, old="off")
    assert listed == {"stock"}
    assert "STOCK_ART=off is not used, because SCREENSAVER_PHOTOS is set" in said
    assert "is not used" not in _listed(tmp_path, "only_stock", photos=True)[1]
    assert "is not used" not in _listed(tmp_path, None, photos=True, old="off")[1]


@pytest.mark.parametrize(
    ("choice", "old", "reported"),
    [
        (None, None, None),
        *[(known, None, None) for known in ("fallback", "only_mine", "mix", "only_stock")],
        *[(None, known, None) for known in ("fallback", "mix", "off")],
        ("color", None, "SCREENSAVER_PHOTOS=color is not"),
        ("off", None, "SCREENSAVER_PHOTOS=off is not"),
        (None, "Mix", "STOCK_ART=Mix is not"),
        (None, "color", "STOCK_ART=color is not"),
    ],
)
def test_an_unknown_choice_is_said_in_the_log(
    tmp_path: Path, choice: str | None, old: str | None, reported: str | None
) -> None:
    said = _listed(tmp_path, choice, photos=True, old=old)[1]
    assert ("using fallback" in said) is (reported is not None)
    assert reported is None or reported in said


@pytest.mark.parametrize("background", ["photos", "color", "theme", "colour"])
def test_the_photos_are_listed_whatever_the_background_is(tmp_path: Path, background: str) -> None:
    """The background can change, or come from elsewhere, without the display service knowing."""
    more = f"SCREENSAVER_BACKGROUND={background}\n"
    for choice in (None, "fallback", "only_mine", "mix", "only_stock"):
        assert _listed(tmp_path, choice, photos=True, more=more) == _listed(
            tmp_path, choice, photos=True
        )
    script = (ROOT / "kiosk" / "ha-kiosk-display.sh").read_text(encoding="utf-8")
    code = [line for line in script.splitlines() if not line.lstrip().startswith("#")]
    assert not [line for line in code if "SCREENSAVER_BACKGROUND" in line]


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
        "var colors = [], angle = 180, refused = null, unknown = null, width = 480, height = 800, said = [];\n"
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
@pytest.mark.parametrize(
    "line",
    ["", *(f"STOCK_ART={old}" for old in OLD)]
    + [f"SCREENSAVER_PHOTOS={choice}" for choice in ("", "only_mine", "only_stock", "color")]
    + [
        "SCREENSAVER_BACKGROUND=",
        "SCREENSAVER_BACKGROUND=photos",
        'SCREENSAVER_BACKGROUND="photos"',
    ],
)
def test_without_the_choice_of_a_color_there_are_photos(line: str) -> None:
    cases = [
        ("", line),
        (line, ""),
        ("", line + '\nSCREENSAVER_COLOR="#102030"'),  # a color alone asks for nothing
        ('SCREENSAVER_COLOR="#102030 #a0b0c0 90"', line),
    ]
    assert _saver("return [colors, plain, said];", cases) == [[[], False, []]] * len(cases)


@needs_node
@pytest.mark.parametrize("bad", ["Color", "colors", "mix", "off"])
def test_a_background_that_is_none_is_photos_and_said_in_the_log(bad: str) -> None:
    case = ("", f"SCREENSAVER_BACKGROUND={bad}")
    colors, said = _saver("readColor(); return [colors, said];", [case])[0]
    assert colors == []
    assert said == [  # once, not at every look
        f"screensaver: SCREENSAVER_BACKGROUND is not photos or color, showing photos: {bad}"
    ]


@needs_node
def test_the_screensaver_shows_a_color_only_when_it_is_chosen() -> None:
    color = "SCREENSAVER_BACKGROUND=color\n"
    cases: dict[tuple[str, str], list[Any]] = {
        ("", color): [["#000000"], 180],  # no color named: black
        ("", 'SCREENSAVER_BACKGROUND="color"'): [["#000000"], 180],
        ("", color + 'SCREENSAVER_COLOR="#102030"'): [["#102030"], 180],
        ("", color + "SCREENSAVER_COLOR=#102030"): [["#102030"], 180],
        ("", color + "SCREENSAVER_COLOR='#102030'"): [["#102030"], 180],
        ("", color + 'SCREENSAVER_COLOR="#102030 #A0B0C0 90"'): [["#102030", "#A0B0C0"], 90],
        ("", color + 'SCREENSAVER_COLOR="#111111 #222222 #333333 #444444 0"'): [
            ["#111111", "#222222", "#333333", "#444444"],
            0,
        ],
        # Home Assistant's choice (overrides.env) wins over kiosk.env, for both settings.
        ('SCREENSAVER_BACKGROUND="color"', "SCREENSAVER_BACKGROUND=photos"): [["#000000"], 180],
        ('SCREENSAVER_BACKGROUND="photos"', color): [[], 180],
        ('SCREENSAVER_COLOR="#a0b0c0"', color + 'SCREENSAVER_COLOR="#102030"'): [["#a0b0c0"], 180],
        # kiosk.env can be several files put together: the last line of a setting counts.
        (
            "",
            "SCREENSAVER_BACKGROUND=photos\n"
            + color
            + 'SCREENSAVER_COLOR="#102030"\nSCREENSAVER_COLOR="#a0b0c0"',
        ): [
            ["#a0b0c0"],
            180,
        ],
        ("", color + "SCREENSAVER_BACKGROUND=photos"): [[], 180],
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
    case = ("", f'SCREENSAVER_BACKGROUND=color\nSCREENSAVER_COLOR="{bad}"')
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
        ("", f"SCREENSAVER_BACKGROUND=color\nSCREENSAVER_COLOR={word}")
        for word in ("theme", "Theme", '"theme"')
    ]
    assert _saver("return [colors, angle, said];", cases, theme) == [[*shown, []]] * 3
    without = [
        ("", "SCREENSAVER_COLOR=theme"),
        ("", "SCREENSAVER_BACKGROUND=photos\nSCREENSAVER_COLOR=theme"),
    ]
    assert _saver("return colors;", without, theme) == [[], []]


def test_the_background_of_the_screens_is_where_the_screensaver_looks_for_it() -> None:
    assert re.search(r'property color bg: ("#[0-9a-f]{6}"|style\.)', _native("Theme.qml"))
    assert re.search(r"^    color: Theme\.bg$", _native("main.qml"), re.M)


@needs_node
def test_a_color_that_is_one_says_nothing_in_the_log() -> None:
    cases = [
        ("", f'SCREENSAVER_BACKGROUND=color\nSCREENSAVER_COLOR="{value}"')
        for value in ("#102030", "#102030 #a0b0c0 90")
    ]
    assert _saver("return said;", cases) == [[], []]


@needs_node
def test_the_gradient_spreads_its_colors_evenly_over_the_screen() -> None:
    stops = "return [0, 1, 2, 3].map(function (i) { return [stopPlace(i), stopColor(i)]; });"
    cases = [
        ("", f'SCREENSAVER_BACKGROUND=color\nSCREENSAVER_COLOR="{value}"')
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
    case = ("", f'SCREENSAVER_BACKGROUND=color\nSCREENSAVER_COLOR="{color}"')
    assert _saver("return [inkAt(0.2, 0.88), inkAt(0.8, 0.88)];", [case]) == [[clock, weather]]


def test_the_screensaver_draws_the_color_over_the_photos_and_loads_none() -> None:
    saver = (NATIVE / "Screensaver.qml").read_text(encoding="utf-8")
    assert (
        "GradientFill { anchors.fill: parent; visible: ss.plain; colors: ss.colors; angle: ss.angle }"
        in saver
    )
    assert saver.index("id: imgB") < saver.index("GradientFill {") < saver.index("Qt.formatTime")
    assert 'var list = plain ? [] : Ha.readFile("/run/ha-kiosk-display/photos.txt")' in saver
    # The color is known before the photos are read.
    assert "if (active) { load(); loadWeather(); start(); }" in saver
    assert "        readColor();\n    }\n    function start() {" in saver


@needs_node
def test_the_background_can_change_while_the_screensaver_shows() -> None:
    """The photos come and go with it, and a look that finds nothing new leaves them alone."""
    script = (
        "var Theme = { bg: '#0e1013' }, colors = [], angle = 180, refused = null, unknown = null;\n"
        "var photos = [], pos = 0, photoSecs = 15, frontIsA = true, imgA = {}, imgB = {}, shown = 0;\n"
        "console.log = function () {}; function shuffle(a) { return a; }\n"
        "Object.defineProperty(globalThis, 'plain', { configurable: true,\n"
        "    get: function () { return colors.length > 0; } });\n"
        "function advance() { if (photos.length) shown++; }\n"
        "var background = '', read = Ha.readFile; Ha = { readFile: function (path) {\n"
        "    return /photos.txt$/.test(path) ? '/a.jpg\\n/b.jpg\\n'\n"
        "        : /overrides/.test(path) ? 'SCREENSAVER_BACKGROUND=' + background : read(path); } };\n"
        + "\n".join(
            _function("Screensaver.qml", name)
            for name in ("readColor", "themeColor", "start", "readAgain")
        )
        + "\nreadColor(); start();\n"
        "return ['photos', 'color', 'color', 'photos', 'photos'].map(function (now) {\n"
        "    background = now; readAgain(); return [colors, photos.length, shown]; });"
    )
    black = [["#000000"], 0, 1]
    assert _ui(script, [("", "")]) == [[[[], 2, 1], black, black, [[], 2, 2], [[], 2, 2]]]


def test_a_change_is_read_when_the_bridge_tells_of_it_and_by_the_clock_only_without_that() -> None:
    saver = _native("Screensaver.qml")
    assert (
        'function onKindChanged(kind) { if (kind === "settings" && ss.active) ss.readAgain(); }'
        in saver
    )
    assert (
        "interval: 5000; running: ss.active && !Panel.told.settings; repeat: true;"
        " onTriggered: ss.readAgain()" in saver
    )
    # The photos rest while a color shows.
    assert "running: ss.active && !ss.plain; repeat: true; onTriggered: ss.advance()" in saver


def test_a_new_theme_is_taken_whichever_of_the_two_hears_of_it_first() -> None:
    """main.qml takes the theme from the same files on the same notice, maybe after readColor()."""
    saver = _native("Screensaver.qml")
    assert "readonly property string themed: themeColor()" in saver
    assert "onThemedChanged: if (active && plain) readAgain()" in saver


# ---------------------------------------------------------------- Home Assistant


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        ("", "fallback"),
        ("STOCK_ART=fallback", "fallback"),
        ("STOCK_ART=mix", "mix"),
        ("STOCK_ART=off", "only_mine"),
        ("STOCK_ART=Mix", "fallback"),  # what the display service makes of it
        ("STOCK_ART=color", "fallback"),
        ("SCREENSAVER_PHOTOS=only_mine", "only_mine"),
        ("SCREENSAVER_PHOTOS=only_stock", "only_stock"),
        ("SCREENSAVER_PHOTOS=color", "fallback"),
        ("SCREENSAVER_PHOTOS=off", "fallback"),
        ("SCREENSAVER_PHOTOS=\nSTOCK_ART=off", "only_mine"),  # empty: not set
        ("SCREENSAVER_PHOTOS=mix\nSTOCK_ART=off", "mix"),
        ("SCREENSAVER_PHOTOS=typo\nSTOCK_ART=off", "fallback"),
    ],
)
def test_home_assistant_shows_the_choice_the_panel_goes_by_and_changes_nothing(
    panel: Any,  # noqa: F811
    tmp_path: Path,
    line: str,
    shown: str,
) -> None:
    panel.c.is_connected = lambda: True
    panel.kiosk_only = True  # the settings alone, without the wired lights
    panel.kiosk_env.write_text(line + "\n")
    panel._poll()
    panel._poll()
    assert _state(panel, "screensaver_photos") == shown
    assert _overrides(panel) == {}  # an update rewrites no setting of the panel
    assert panel.mod.restarts == []
    # The display service makes the same of these lines.
    values = dict(part.split("=") for part in line.splitlines())
    new, old = values.get("SCREENSAVER_PHOTOS"), values.get("STOCK_ART")
    for photos in (True, False):
        assert (
            _listed(tmp_path, new, photos=photos, old=old)[0]
            == _listed(tmp_path, shown, photos=photos)[0]
        )


@pytest.mark.parametrize("choice", ["fallback", "only_mine", "mix", "only_stock"])
def test_a_choice_of_photos_from_home_assistant_restarts_the_display_service(
    panel: Any,  # noqa: F811
    choice: str,
) -> None:
    panel.kiosk_env.write_text("STOCK_ART=off\n")
    _send(panel, "screensaver_photos", choice)
    assert _overrides(panel) == {"SCREENSAVER_PHOTOS": choice}
    assert panel.mod.restarts == [DISPLAY]
    assert _change(panel) == ("applied", "screensaver_photos", None)
    assert _state(panel, "screensaver_photos") == choice
    assert panel.kiosk_env.read_text() == "STOCK_ART=off\n"


@pytest.mark.parametrize("payload", ["off", "only", "Mix", "color", ""])
def test_a_choice_of_photos_that_is_none_is_refused(panel: Any, payload: str) -> None:  # noqa: F811
    _send(panel, "screensaver_photos", payload)
    assert _change(panel) == ("refused", "screensaver_photos", "not_an_option")
    assert _overrides(panel) == {}


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        ("", "photos"),
        ("STOCK_ART=off", "photos"),
        ("SCREENSAVER_PHOTOS=only_stock", "photos"),
        ("SCREENSAVER_BACKGROUND=", "photos"),
        ("SCREENSAVER_BACKGROUND=photos", "photos"),
        ("SCREENSAVER_BACKGROUND=color", "color"),
        ("SCREENSAVER_BACKGROUND=mix", "photos"),  # what the screen makes of it
    ],
)
def test_home_assistant_shows_the_background_the_screen_goes_by(
    panel: Any,  # noqa: F811
    line: str,
    shown: str,
) -> None:
    panel.kiosk_env.write_text(line + "\n")
    panel._poll_settings()
    assert panel.last["screensaver_background"] == shown


@pytest.mark.parametrize("background", ["photos", "color"])
def test_a_background_from_home_assistant_restarts_nothing(panel: Any, background: str) -> None:  # noqa: F811
    panel.kiosk_env.write_text("SCREENSAVER_PHOTOS=only_stock\n")
    _send(panel, "screensaver_background", background)
    assert _overrides(panel) == {"SCREENSAVER_BACKGROUND": background}
    assert panel.mod.restarts == []
    assert _change(panel) == ("applied", "screensaver_background", None)
    assert _state(panel, "screensaver_background") == background
    assert panel.last["screensaver_photos"] == "only_stock"  # kept for when photos are back


@pytest.mark.parametrize("payload", ["mix", "only_mine", "Color", "colour", ""])
def test_a_background_that_is_none_is_refused(panel: Any, payload: str) -> None:  # noqa: F811
    _send(panel, "screensaver_background", payload)
    assert _change(panel) == ("refused", "screensaver_background", "not_an_option")
    assert _overrides(panel) == {}


def test_home_assistant_says_what_is_still_and_the_topics_keep_the_words(panel: Any) -> None:  # noqa: F811
    """The dropdown has names of its own; what goes over MQTT and into the files does not change."""
    line = panel.mod.SETTING_BY_KEY["screensaver_background"]
    config = panel.mod.setting_config(line, "base")
    names = {"photos": "Still Photos", "color": "Still Color/Gradient"}
    assert dict(zip(line.options, line.names, strict=True)) == names
    assert config["options"] == list(names.values())

    def said(template: str, value: str) -> str:
        return Environment(autoescape=True).from_string(config[template]).render(value=value)

    for word, name in names.items():
        assert said("value_template", word) == name
        assert said("command_template", name) == word
        assert said("command_template", word) == word
        assert f"{name}:" in line.says
    # A select without names is announced as before.
    other = panel.mod.setting_config(panel.mod.SETTING_BY_KEY["screensaver_photos"], "base")
    assert other["options"] == ["fallback", "only_mine", "mix", "only_stock"]
    assert "value_template" not in other
    assert "command_template" not in other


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
    panel.kiosk_env.write_text('SCREENSAVER_BACKGROUND=color\nSCREENSAVER_COLOR="blue"\n')
    panel._poll_settings()
    assert "screensaver_color" not in panel.last
    assert panel.last["screensaver_background"] == "color"


def test_the_form_in_home_assistant_takes_what_the_screen_takes(panel: Any) -> None:  # noqa: F811
    """One way of writing a gradient: the pattern of the entity and the one in Screensaver.qml."""
    saver = (NATIVE / "Screensaver.qml").read_text(encoding="utf-8")
    assert 'one = "#[0-9a-f]{6}"' in saver
    assert 'RegExp("^" + one + "(( " + one + "){1,3} \\\\d{1,3})?$", "i")' in saver
    line = panel.mod.SETTING_BY_KEY["screensaver_color"]
    assert "/^[Tt]heme$/" in saver
    assert line.pattern == "[Tt]heme|#[0-9A-Fa-f]{6}(( #[0-9A-Fa-f]{6}){1,3} [0-9]{1,3})?"
    assert (line.low, line.high) == (len("theme"), len("#111111 #222222 #333333 #444444 359"))
