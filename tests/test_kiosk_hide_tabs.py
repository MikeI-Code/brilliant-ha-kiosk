"""Tabs a setting takes off the panel's screen: which page is which tab, what is open afterwards, and
what shows when none is left. The JavaScript of native/main.qml, run in node (there is no QML engine here).
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from tests.test_kiosk_dashboard_buttons import _run
from tests.test_kiosk_ha_settings import _ui, needs_node
from tests.test_kiosk_hardening import ROOT, _functions, _node
from tests.test_kiosk_privacy_locks import _load

MAIN = (ROOT / "native" / "main.qml").read_text(encoding="utf-8")
LAYOUT_JS = (ROOT / "native" / "LovelaceLayout.js").read_text(encoding="utf-8")
# The kind of a tab -> title; the setting is <KIND>_HIDE_TAB.
TABS = {"music": "Music", "camera": "Cameras", "security": "Security", "capture": "Capture"}


def _tile(entity: str) -> dict[str, Any]:
    return {"type": "tile", "entity": entity}


HOME = {"title": "Home", "path": "home", "cards": [_tile("light.kitchen"), _tile("camera.door")]}
MUSIC = {"title": "Music", "path": "music", "cards": [_tile("media_player.kitchen")]}
CAMERAS = {
    "title": "Cameras",
    "path": "cams",
    "cards": [_tile("camera.door"), _tile("camera.yard")],
}
LIGHTS = {"title": "Lights", "path": "lights", "cards": [_tile("light.hall")]}
VIEWS = [HOME, MUSIC, CAMERAS, LIGHTS]
ALL = ["Home", "Music", "Cameras", "Lights", "Security", "Capture"]


def _property(name: str) -> str:
    """What a property of main.qml is bound to, with the lines that go on with it."""
    found = re.search(rf"^    readonly property \w+ {name}: (.*(?:\n        \..*)*)$", MAIN, re.M)
    assert found, name
    return found.group(1)


def _screen(steps: str, views: list[dict[str, Any]] = VIEWS) -> Any:
    """``steps`` after the tabs of ``views``, Security, and Capture. ``out`` is what comes back.

    As on the panel, new tabs put the list of pages back to its first one."""
    return _node(f"""
      var LovelaceLayout = (function () {{ {LAYOUT_JS.replace(".pragma library", "")}
          return {{ convert: convert, tabKind: tabKind }}; }})();
      var securityTab = {_property("securityTab")}, captureTab = {_property("captureTab")};
      var win = globalThis, files = {{}}, hidden = [], out = [];
      var Ha = {{ readFile: function (path) {{ return files[path.split("/").pop()] || ""; }} }};
      var layout = LovelaceLayout.convert({{ views: {json.dumps(views)} }}, String);
      var securityEnabled = true, captureEnabled = true;
      var pages = {{ currentIndex: 0 }}, at = 0;
      Object.defineProperties(globalThis, {{
        allPages: {{ get: function () {{ return {_property("allPages")}; }} }},
        securityIndex: {{ get: function () {{ return {_property("securityIndex")}; }} }},
        captureIndex: {{ get: function () {{ return {_property("captureIndex")}; }} }},
        allHidden: {{ get: function () {{ return {_property("allHidden")}; }} }},
        hiddenTabs: {{ get: function () {{ return hidden; }},
                       set: function (v) {{ hidden = v; pages.currentIndex = 0; current = 0; }} }},
        current: {{ get: function () {{ return at; }}, set: function (v) {{ if (v !== at) {{ at = v; changed(); }} }} }} }});
      function changed() {{ {_current_changed()} }}
      {_functions("main.qml", "tabAt", "readHidden", "hideTabs")}
      function titles() {{ return allPages.map(function (p) {{ return p.title; }}); }}
      function open() {{ return allPages.length ? allPages[current].title : null; }}
      {steps}
      process.stdout.write(JSON.stringify(out));
    """)


def _current_changed() -> str:
    found = re.search(r"^    onCurrentChanged: \{\n(.*?)^    \}$", MAIN, re.M | re.S)
    assert found
    return found.group(1)


@pytest.mark.parametrize(
    ("kinds", "left"),
    [
        ([], ALL),
        (["music"], ["Home", "Cameras", "Lights", "Security", "Capture"]),
        (["camera"], ["Home", "Music", "Lights", "Security", "Capture"]),
        (["security"], ["Home", "Music", "Cameras", "Lights", "Capture"]),
        (["capture"], ["Home", "Music", "Cameras", "Lights", "Security"]),
        (["music", "camera", "security", "capture"], ["Home", "Lights"]),
    ],
)
def test_each_setting_takes_its_own_tab_away(kinds: list[str], left: list[str]) -> None:
    text = "".join(f'{kind.upper()}_HIDE_TAB="1"\n' for kind in kinds)
    steps = f"""files["overrides.env"] = {json.dumps(text)}; readHidden();
      out = [titles(), securityIndex, captureIndex];"""
    titles, security, capture = _screen(steps)
    assert titles == left
    assert security == (left.index("Security") if "Security" in left else -1)
    assert capture == (left.index("Capture") if "Capture" in left else -1)


@needs_node
def test_the_screen_reads_the_setting_as_the_mqtt_service_does() -> None:
    cases = {
        ("", ""): False,
        ("", "MUSIC_HIDE_TAB=1"): True,
        ("", "MUSIC_HIDE_TAB='1'"): True,
        ("", "MUSIC_HIDE_TAB=0"): False,
        ("", "MUSIC_HIDE_TAB="): False,
        ("", "MUSIC_HIDE_TAB=10"): False,
        ("", "#MUSIC_HIDE_TAB=1"): False,
        ('MUSIC_HIDE_TAB="0"', "MUSIC_HIDE_TAB=1"): False,  # Home Assistant's choice wins
        ('MUSIC_HIDE_TAB="1"', "MUSIC_HIDE_TAB=0"): True,
        ('DAY_LEVEL="9"', "MUSIC_HIDE_TAB=1"): True,
        ("", "MUSIC_HIDE_TAB=1\nMUSIC_HIDE_TAB=0"): False,  # several files in one: the last line
        ("", "MUSIC_HIDE_TAB=0\nMUSIC_HIDE_TAB=1\n"): True,
    }
    script = (
        "var hidden;\nfunction hideTabs(kinds) { hidden = kinds; }\n"
        f"{_functions('main.qml', 'readHidden')}\n"
        "readHidden(); return hidden.indexOf('music') >= 0;"
    )
    assert _ui(script, list(cases)) == list(cases.values())


def test_the_open_page_stays_open_or_home_opens() -> None:
    """Every page open, while each of the tabs goes and comes back."""
    steps = f"""{json.dumps(list(TABS))}.forEach(function (kind) {{ {json.dumps(ALL)}.forEach(function (page) {{
        current = titles().indexOf(page); hideTabs([kind]);
        var then = [kind, page, open(), pages.currentIndex === current];
        hideTabs([]); out.push(then.concat(open(), pages.currentIndex === current, titles().length));
      }}); }});"""
    expected = []
    for kind, title in TABS.items():
        for page in ALL:
            now = "Home" if page == title else page
            expected.append([kind, page, now, True, now, True, len(ALL)])
    assert _screen(steps) == expected


def test_nothing_moves_while_nothing_changes() -> None:
    """The settings are read every 5 seconds: the pages must not be made anew each time."""
    steps = """files["kiosk.env"] = "MUSIC_HIDE_TAB=1"; readHidden(); current = 2;
      var before = hiddenTabs; readHidden(); out = [before === hiddenTabs, open()];"""
    assert _screen(steps) == [True, "Lights"]


def test_every_tab_hidden_says_so_and_brings_none_back() -> None:
    every = json.dumps(list(TABS))
    steps = f"""current = 1; hideTabs({every}); out.push(titles(), current, allHidden);
      hideTabs(["camera", "security", "capture"]); out.push(titles(), current, allHidden);"""
    assert _screen(steps, [MUSIC, CAMERAS]) == [[], 0, True, ["Music"], 0, False]
    assert "|| win.allHidden" in MAIN  # the message is shown then
    assert MAIN.count('win.allHidden ? "') == 2  # its two lines


def test_a_panel_without_a_dashboard_is_not_told_that_its_tabs_are_hidden() -> None:
    steps = """layout = { pages: [] }; securityEnabled = captureEnabled = false; out = [titles(), allHidden];"""
    assert _screen(steps) == [[], False]


def test_a_gesture_to_a_tab_that_is_not_there_opens_home() -> None:
    steps = """hideTabs(["security", "capture"]); current = 2; out.push(open());
      current = 5; out.push(open(), pages.currentIndex);"""
    assert _screen(steps) == ["Cameras", "Home", 0]


KINDS: list[tuple[dict[str, Any], str]] = [
    (HOME, ""),
    (MUSIC, "music"),
    ({**MUSIC, "path": "sonos"}, "music"),
    ({**MUSIC, "path": "players"}, ""),  # no Music tab: the panel shows it as a page of tiles
    (CAMERAS, "camera"),
    ({**HOME, "path": "cameras"}, "camera"),  # by its URL, whatever is on it
    ({**HOME, "path": "Camera"}, "camera"),
    ({"title": "Empty", "cards": []}, ""),
    ({"title": "Sky", "cards": [{"type": "weather-forecast", "entity": "weather.home"}]}, ""),
    (
        {
            "title": "Yard",
            "cards": [
                {"type": "heading", "heading": "Outside"},
                {"type": "picture-entity", "entity": "camera.yard"},
            ],
        },
        "camera",
    ),
    (
        {
            "title": "Start",
            "cards": [
                {"type": "weather-forecast", "entity": "weather.home"},
                _tile("camera.yard"),
            ],
        },
        "",  # the page with the clock is no Cameras tab
    ),
]


@needs_node
def test_which_page_is_the_music_and_which_the_cameras_tab() -> None:
    call = "input.map(function (v) { return tabKind(convert({ views: [v] }, String).pages[0]); })"
    found = _run("LovelaceLayout.js", call, [view for view, _ in KINDS])
    assert found == [kind for _, kind in KINDS]


@needs_node
def test_a_cameras_view_by_its_url_is_still_a_page_of_tiles() -> None:
    call = "convert({ views: input }, String).pages[0]"
    page = _run("LovelaceLayout.js", call, [{**HOME, "path": "cameras"}])
    assert [item["entity"] for s in page["sections"] for item in s["items"]] == [
        "light.kitchen",
        "camera.door",
    ]
    (chosen,) = re.findall(r"sourceComponent: (.*?: gridPage)$", MAIN, re.M | re.S)
    assert '"camera"' not in chosen


def test_the_settings_are_read_before_the_pages_are_made_and_again_later() -> None:
    start = MAIN.split("Component.onCompleted: {", 1)[1]
    assert start.index("readHidden();") < start.index("setLayout(")
    timer = MAIN.split("Timer { interval: 5000; running: !pages.moving;", 1)[1]
    assert timer.split("Theme.clockWeight = cw;", 1)[0].count("win.readHidden();") == 1


def test_a_hidden_capture_tab_is_not_asked_for_recordings() -> None:
    assert "running: win.captureIndex >= 0 && win.displayState" in MAIN


# ---------------------------------------------------------------- the capture service


@pytest.mark.parametrize("hidden", ["0", "1"])
def test_without_the_tab_home_assistant_starts_no_recording_nobody_would_see(
    monkeypatch: pytest.MonkeyPatch, hidden: str
) -> None:
    for key in ("ALLOW_MIC", "ALLOW_CAMERA"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("KIOSK_CAPTURE", "1")
    monkeypatch.setenv("CAPTURE_HIDE_TAB", hidden)
    capture = _load(monkeypatch, "ha-kiosk-capture")
    monkeypatch.setattr(capture.Recorder, "_run", lambda self, target: None)
    refused = (False, "the Capture tab is off (CAPTURE_HIDE_TAB=1)")
    answer = capture.Recorder(None, None).start("audio", "ha")
    assert answer == (refused if hidden == "1" else (True, ""))
