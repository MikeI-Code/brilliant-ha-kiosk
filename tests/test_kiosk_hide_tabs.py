"""The tabs of a panel: which ones are hidden, their order, which tab is open after a change, and
what shows when none is left. The JavaScript of native/main.qml, run in node (there is no QML engine here).
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from tests.test_kiosk_dashboard_buttons import _run
from tests.test_kiosk_ha_settings import UI_SETTINGS, _ui, needs_node
from tests.test_kiosk_hardening import ROOT, _functions, _node
from tests.test_kiosk_privacy_locks import _load

MAIN = (ROOT / "native" / "main.qml").read_text(encoding="utf-8")
LAYOUT_JS = (ROOT / "native" / "LovelaceLayout.js").read_text(encoding="utf-8")
# Kind of tab -> title. The setting is <KIND>_TAB.
TABS = {"music": "Music", "camera": "Cameras", "security": "Security", "capture": "Capture"}


def _tile(entity: str) -> dict[str, Any]:
    return {"type": "tile", "entity": entity}


HOME = {"title": "Home", "path": "home", "cards": [_tile("light.kitchen"), _tile("camera.door")]}
MUSIC = {"title": "Music", "path": "music", "cards": [_tile("media_player.kitchen")]}
CAMERAS = {
    "title": "Cameras",
    "path": "cameras",
    "cards": [_tile("camera.door"), _tile("camera.yard")],
}
LIGHTS = {"title": "Lights", "path": "lights", "cards": [_tile("light.hall")]}
VIEWS = [HOME, MUSIC, CAMERAS, LIGHTS]
HIDE_TABS = """function hideTabs(kinds) {
    changeTabs(function () { tabSettings = { kinds: kinds, pages: [], order: [] }; });
}"""
ALL = ["Home", "Music", "Cameras", "Lights", "Security", "Capture"]


def _property(name: str) -> str:
    """The expression of a property in main.qml, including continuation lines."""
    found = re.search(rf"^    readonly property \w+ {name}: (.*(?:\n        \..*)*)$", MAIN, re.M)
    assert found, name
    return found.group(1)


def _screen(steps: str, views: list[dict[str, Any]] = VIEWS) -> Any:
    """Run ``steps`` with the tabs of ``views``, Security, and Capture. Returns ``out``.

    As on the panel, changing the tabs resets the page list to the first page."""
    return _node(f"""
      var LovelaceLayout = (function () {{ {LAYOUT_JS.replace(".pragma library", "")}
          return {{ convert: convert, tabsOf: tabsOf, tabName: tabName, tabNames: tabNames }}; }})();
      var securityTab = {_property("securityTab")}, captureTab = {_property("captureTab")};
      var win = globalThis, files = {{}}, said = {{ kinds: [], pages: [], order: [] }}, startTab = "", out = [];
      console.log = function () {{}};
      var Ha = {{ readFile: function (path) {{ return files[path.split("/").pop()] || ""; }},
        want: function () {{}} }};
      var made = LovelaceLayout.convert({{ views: {json.dumps(views)} }}, String);
      var securityEnabled = true, captureEnabled = true;
      var pages = {{ currentIndex: 0 }}, at = 0;
      var Panel = {{ cameraOpen: false, home: 0, goHome: function () {{ this.home++; }} }}, displayState = "awake", layoutJson = "";
      Object.defineProperties(globalThis, {{
        allPages: {{ get: function () {{ return {_property("allPages")}; }} }},
        securityIndex: {{ get: function () {{ return {_property("securityIndex")}; }} }},
        captureIndex: {{ get: function () {{ return {_property("captureIndex")}; }} }},
        startIndex: {{ get: function () {{ return {_property("startIndex")}; }} }},
        layout: {{ get: function () {{ return made; }},
                   set: function (v) {{ made = v; pages.currentIndex = 0; current = 0; }} }},
        allHidden: {{ get: function () {{ return {_property("allHidden")}; }} }},
        tabSettings: {{ get: function () {{ return said; }},
                     set: function (v) {{ said = v; pages.currentIndex = 0; current = 0; }} }},
        current: {{ get: function () {{ return at; }}, set: function (v) {{ if (v !== at) {{ at = v; changed(); }} }} }} }});
      function changed() {{ {_line("main.qml", "onCurrentChanged: ").removeprefix("onCurrentChanged: ")}; }}
      {_functions("main.qml", "tabAt", "readTabs", "changeTabs", "openTab", "openStartTab", "setLayout")}
      {_line("main.qml", "function openStartTabIfAsleep")}
      {HIDE_TABS}
      {UI_SETTINGS}
      function readHere() {{ readTabs(settings()); }}
      function titles() {{ return allPages.map(function (p) {{ return p.title; }}); }}
      function open() {{ return allPages.length ? allPages[current].title : null; }}
      {steps}
      process.stdout.write(JSON.stringify(out));
    """)


def _line(name: str, start: str) -> str:
    """The only line of a QML file that starts with this text."""
    (found,) = re.findall(
        rf"^ *({re.escape(start)}.*)$", (ROOT / "native" / name).read_text(encoding="utf-8"), re.M
    )
    return str(found)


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
def test_each_setting_hides_its_own_tab(kinds: list[str], left: list[str]) -> None:
    text = "".join(f'{kind.upper()}_TAB="0"\n' for kind in kinds)
    steps = f"""files["overrides.env"] = {json.dumps(text)}; readHere();
      out = [titles(), securityIndex, captureIndex];"""
    titles, security, capture = _screen(steps)
    assert titles == left
    assert security == (left.index("Security") if "Security" in left else -1)
    assert capture == (left.index("Capture") if "Capture" in left else -1)


@needs_node
def test_the_screen_reads_the_setting_as_the_mqtt_service_does() -> None:
    cases = {
        ("", ""): False,
        ("", "MUSIC_TAB=0"): True,
        ("", "MUSIC_TAB='0'"): True,
        ("", "MUSIC_TAB=Off"): True,
        ("", "MUSIC_TAB=false"): True,
        ("", "MUSIC_TAB=no"): True,
        ("", "MUSIC_TAB=1"): False,
        ("", "MUSIC_TAB="): False,
        ("", "MUSIC_TAB=none"): False,
        ("", "#MUSIC_TAB=0"): False,
        ('MUSIC_TAB="1"', "MUSIC_TAB=0"): False,  # the setting from Home Assistant has priority
        ('MUSIC_TAB="0"', "MUSIC_TAB=1"): True,
        ('DAY_LEVEL="9"', "MUSIC_TAB=0"): True,
        ("", "MUSIC_TAB=0\nMUSIC_TAB=1"): False,  # the last line has priority
        ("", "MUSIC_TAB=1\nMUSIC_TAB=0\n"): True,
    }
    script = (
        "var current = 0, startIndex = 0, startTab = '', tabSettings = {}, LovelaceLayout = { tabNames: String, tabName: String };\n"
        "function changeTabs(change) { change(); }\n"
        f"{UI_SETTINGS}\n"
        f"{_functions('main.qml', 'readTabs')}\n"
        "readTabs(settings()); return tabSettings.kinds.indexOf('music') >= 0;"
    )
    assert _ui(script, list(cases)) == list(cases.values())


def test_the_current_tab_stays_open_unless_it_is_hidden() -> None:
    """Hide and show each tab, with each page as the current one."""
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


def test_reading_the_same_settings_again_does_not_create_the_pages_again() -> None:
    """All settings are read again when any of them changes, so most of the time the tabs are the same."""
    steps = """files["kiosk.env"] = "MUSIC_TAB=0"; readHere(); current = 2;
      var before = tabSettings; readHere(); out = [before === tabSettings, open()];"""
    assert _screen(steps) == [True, "Lights"]


def test_a_message_is_shown_when_all_tabs_are_hidden() -> None:
    every = json.dumps(list(TABS))
    steps = f"""current = 1; hideTabs({every}); out.push(titles(), current, allHidden);
      hideTabs(["camera", "security", "capture"]); out.push(titles(), current, allHidden);"""
    assert _screen(steps, [MUSIC, CAMERAS]) == [[], 0, True, ["Music"], 0, False]
    assert "|| win.allHidden" in MAIN  # the condition for showing the message
    assert MAIN.count('win.allHidden ? "') == 2  # the message has two lines


def test_the_message_is_not_shown_on_a_panel_without_a_dashboard() -> None:
    steps = """layout = { pages: [] }; securityEnabled = captureEnabled = false; out = [titles(), allHidden];"""
    assert _screen(steps) == [[], False]


def test_a_gesture_for_a_missing_tab_opens_the_first_tab() -> None:
    steps = """hideTabs(["security", "capture"]); current = 2; out.push(open());
      openTab("5"); out.push(open(), pages.currentIndex);"""
    assert _screen(steps) == ["Cameras", "Home", 0]


KINDS: list[tuple[dict[str, Any], str]] = [
    (HOME, ""),
    (MUSIC, "music"),
    ({**MUSIC, "path": "sonos"}, "music"),
    ({**MUSIC, "path": "players"}, ""),  # not the Music tab: the URL is different
    (CAMERAS, "camera"),
    ({**HOME, "path": "cameras"}, "camera"),  # identified by its URL, not by its cards
    ({**HOME, "path": "Camera"}, "camera"),
    ({"title": "Empty", "cards": []}, ""),
    ({"title": "Sky", "cards": [{"type": "weather-forecast", "entity": "weather.home"}]}, ""),
    ({**CAMERAS, "path": "yard"}, ""),  # has only cameras, but the URL is different
]


@needs_node
def test_the_music_and_cameras_tabs_are_identified_by_url() -> None:
    call = "input.map(function (v) { return tabKind(convert({ views: [v] }, String).pages[0]); })"
    found = _run("LovelaceLayout.js", call, [view for view, _ in KINDS])
    assert found == [kind for _, kind in KINDS]


@needs_node
def test_a_view_with_the_url_cameras_is_still_a_page_of_tiles() -> None:
    call = "convert({ views: input }, String).pages[0]"
    page = _run("LovelaceLayout.js", call, [{**HOME, "path": "cameras"}])
    assert [item["entity"] for s in page["sections"] for item in s["items"]] == [
        "light.kitchen",
        "camera.door",
    ]
    assert "type" not in page  # a type would select a different page component


def test_the_settings_are_read_before_the_pages_are_created_and_after_changes() -> None:
    start = MAIN.split("Component.onCompleted: {", 1)[1]
    assert start.index("readSettings();") < start.index("setLayout(")
    again = _functions("main.qml", "readSettings")
    assert again.count("win.readTabs(Ha.settings(over, env));") == 1


def test_security_tab_0_hides_the_security_tab() -> None:
    """It did not work before: the regular expression had a control character instead of \\b."""
    steps = """files["kiosk.env"] = "SECURITY_TAB=0\\n"; readHere(); out.push(titles());
      files["overrides.env"] = 'SECURITY_TAB="1"\\n'; readHere(); out.push(titles());"""
    assert _screen(steps) == [[title for title in ALL if title != "Security"], ALL]
    for path in sorted((ROOT / "native").glob("*.[qj]*")):
        assert not re.search(r"[\x01-\x08\x0b-\x1f]", path.read_text(encoding="utf-8")), path.name


def test_the_recording_status_is_not_polled_when_the_capture_tab_is_hidden() -> None:
    assert "running: win.captureIndex >= 0 && win.displayState" in MAIN


# ---------------------------------------------------------------- tab order and hidden pages


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ("", ALL),
        ('TAB_ORDER=""', ALL),
        (
            "TAB_ORDER=home,music,security,lights",  # the other tabs follow in their original order
            ["Home", "Music", "Security", "Lights", "Cameras", "Capture"],
        ),
        (
            "TAB_ORDER=' Capture , LIGHTS,,cameras '",  # spaces, capitals, and an empty entry
            ["Capture", "Lights", "Cameras", "Home", "Music", "Security"],
        ),
        ("TAB_ORDER=attic,lights", ["Lights", "Home", "Music", "Cameras", "Security", "Capture"]),
        (
            "TAB_ORDER=lights,home,lights",
            ["Lights", "Home", "Music", "Cameras", "Security", "Capture"],
        ),
        ("HIDDEN_PAGES=lights,home", ["Music", "Cameras", "Security", "Capture"]),
        (
            "HIDDEN_PAGES=security,capture,attic",
            ALL,
        ),  # Security and Capture have their own settings
        (
            "HIDDEN_PAGES=home\nTAB_ORDER=security,home,lights\nMUSIC_TAB=0",
            ["Security", "Lights", "Cameras", "Capture"],
        ),
    ],
)
def test_tab_order_and_hidden_pages(settings: str, expected: list[str]) -> None:
    steps = f"""files["kiosk.env"] = {json.dumps(settings)}; readHere(); out = titles();"""
    assert _screen(steps) == expected


def test_overrides_env_has_priority_and_an_empty_order_is_the_default_order() -> None:
    steps = """files["kiosk.env"] = "TAB_ORDER=lights";
      files["overrides.env"] = 'TAB_ORDER="music"'; readHere(); out.push(titles()[0]);
      files["overrides.env"] = 'TAB_ORDER=""'; readHere(); out.push(titles()[0]);
      files["overrides.env"] = ""; readHere(); out.push(titles()[0]);"""
    assert _screen(steps) == ["Music", "Home", "Lights"]


def test_a_page_that_is_not_in_the_order_is_last() -> None:
    steps = """files["kiosk.env"] = "TAB_ORDER=capture,security,lights,cameras,music,home"; readHere();
      out = titles();"""
    views = [{"title": "New", "path": "new", "cards": []}, *VIEWS]
    assert _screen(steps, views) == [*reversed(ALL), "New"]


@needs_node
def test_every_page_has_a_unique_name() -> None:
    views = [
        {"title": "Downstairs", "path": "Living_Room"},  # the URL is used before the title
        {"title": "Living  room"},
        {"title": "Küche, oben (neu)"},
        {"title": "Alarm", "path": "security"},  # a dashboard page, not the Security tab
        {"title": ","},
        {},
    ]
    call = (
        "tabsOf(convert({ views: input }, String).pages.concat({ type: 'security' }),"
        " { kinds: [], pages: [], order: [] }).map(function (p) { return p.tab; })"
    )
    assert _run("LovelaceLayout.js", call, views) == [
        "living-room",
        "living-room-2",
        "küche-oben-neu",
        "security-2",
        "page",
        "page-2",
        "security",
    ]


def test_the_current_tab_stays_open_when_it_moves() -> None:
    """Except when it is the start tab: then the panel switches to the new start tab."""
    steps = f"""{json.dumps(ALL)}.forEach(function (page) {{
        files["kiosk.env"] = ""; readHere(); current = titles().indexOf(page);
        files["kiosk.env"] = "TAB_ORDER=capture,lights"; readHere();
        out.push([open(), pages.currentIndex === current]); }});"""
    assert _screen(steps) == [[page if page != "Home" else "Capture", True] for page in ALL]


def test_a_tab_added_later_gets_its_position_and_the_current_tab_stays_open() -> None:
    """Security and Capture are added when their services respond, and can be between other tabs."""
    steps = """securityEnabled = false; files["kiosk.env"] = "TAB_ORDER=home,security"; readHere();
      current = titles().indexOf("Lights");
      changeTabs(function () { securityEnabled = true; pages.currentIndex = 0; current = 0; });
      out = [titles().indexOf("Security"), open()];"""
    assert _screen(steps) == [1, "Lights"]
    assert MAIN.count("win.changeTabs(function () { win.securityEnabled = true; })") == 1
    assert MAIN.count("win.changeTabs(function () { win.captureEnabled = true; })") == 1


def test_a_gesture_opens_a_tab_by_name_or_number() -> None:
    steps = """files["kiosk.env"] = "TAB_ORDER=lights,security"; readHere();
      ["music", "Security", "cameras", "3", "0", "99", "attic", "", "-1"].forEach(function (name) {
        current = 2; openTab(name); out.push(open()); });"""
    assert _screen(steps) == [
        "Music", "Security", "Cameras", "Music", "Lights", "Lights", "Lights", "Lights", "Lights",
    ]  # fmt: skip
    panel = (ROOT / "native" / "Panel.qml").read_text(encoding="utf-8")
    assert 'action.indexOf("page:") === 0) win.openTab(action.substr(5));' in panel


def test_only_icons_are_shown_when_a_name_does_not_fit() -> None:
    (body,) = re.findall(
        r"^    readonly property bool tabNamesFit: \{\n(.*?)^    \}$", MAIN, re.M | re.S
    )
    fits: Any = _node(f"""
      var Theme = {{ u: 2 }}, tabs = {{ width: 800 }}, allPages = [];
      var tabFont = {{ font: {{}}, advanceWidth: function (t) {{ return t.length * 10; }} }};
      var win = globalThis;
      Object.defineProperties(globalThis, {{
        tabWidth: {{ get: function () {{ return {_property("tabWidth")}; }} }},
        tabNameWidth: {{ get: function () {{ return {_property("tabNameWidth")}; }} }} }});
      function fit() {{ {body} }}
      function names(count, title) {{ allPages = Array(count).fill({{ title: title }}); return fit(); }}
      process.stdout.write(JSON.stringify([names(0), names(8, "Security"), names(8, "Living room"),
        names(4, "Living room"), names(10, "Security")]));""")
    assert fits == [True, True, False, True, False]
    (shown,) = re.findall(r"^    readonly property bool tabLabels: (.*)$", MAIN, re.M)
    assert shown == (
        'tabLabelsMode === "on" || '
        '(tabLabelsMode === "auto" && Theme.textScale < 1.25 && tabNamesFit)'
    )


# ---------------------------------------------------------------- the start tab


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ("", "Home"),
        ("START_TAB=security", "Security"),
        ("START_TAB=' Lights '", "Lights"),
        ("START_TAB=attic", "Home"),  # this tab does not exist
        ("START_TAB=security\nSECURITY_TAB=0", "Home"),
        ("START_TAB=lights\nHIDDEN_PAGES=lights\nTAB_ORDER=music", "Music"),
    ],
)
def test_the_panel_returns_to_its_start_tab(settings: str, expected: str) -> None:
    """After the screensaver, night mode, and two minutes without a touch. The tab order does not change."""
    steps = f"""files["kiosk.env"] = {json.dumps(settings)}; readHere(); out.push(open());
      ["photos", "asleep", "awake"].forEach(function (state) {{
        openTab("cameras"); displayState = state; openStartTabIfAsleep(); out.push(open()); }});
      openStartTab(); out.push(open(), pages.currentIndex === current, Panel.home);"""
    assert _screen(steps) == [expected, expected, expected, "Cameras", expected, True, 3]


def test_a_start_tab_added_later_opens_only_if_the_panel_is_on_its_start_tab() -> None:
    steps = """files["kiosk.env"] = "START_TAB=security";
      ["home", "lights"].forEach(function (name) {
        securityEnabled = false; readHere(); openTab(name);
        changeTabs(function () { securityEnabled = true; pages.currentIndex = 0; current = 0; });
        out.push(open()); });"""
    assert _screen(steps) == ["Security", "Lights"]


def test_changing_the_start_tab_does_not_create_the_pages_again() -> None:
    steps = """var anew = 0, change = changeTabs;
      changeTabs = function (what) { anew++; change(what); };
      ["home", "lights"].forEach(function (name) {
        files["kiosk.env"] = ""; readHere(); openTab(name);
        files["kiosk.env"] = "START_TAB=security"; readHere(); out.push(open()); });
      out.push(anew);"""
    assert _screen(steps) == ["Security", "Lights", 0]


def test_the_previous_tab_is_open_after_closing_a_camera() -> None:
    """The screensaver can start while a camera is open, and it used to open the first tab."""
    (alone,) = re.findall(r"^    Doorbell \{.*; onUnattended: (.*) \}$", MAIN, re.M)
    steps = f"""openTab("lights"); Panel.cameraOpen = true;
      displayState = "photos"; openStartTabIfAsleep(); openStartTab(); out.push(open(), Panel.home);
      Panel.cameraOpen = false; displayState = "awake"; openStartTabIfAsleep(); out.push(open());
      {alone}; out.push(open());  // it closed by itself, but the panel is in use
      displayState = "photos"; {alone}; out.push(open(), Panel.home);"""
    assert _screen(steps) == ["Lights", 0, "Lights", "Lights", "Home", 1]
    _line("Doorbell.qml", "Timer { id: closeTimer; onTriggered: { db.close(); db.unattended(); } }")
    _line(
        "Doorbell.qml", "MouseArea { id: closeArea; anchors.fill: parent; onClicked: db.close() }"
    )
    assert _line("main.qml", "Timer { id: idleHome;").endswith("onTriggered: win.openStartTab() }")
    assert "onCameraOpenChanged() { if (!Panel.cameraOpen) idleHome.restart(); }" in MAIN
    handler = MAIN.split("    onDisplayStateChanged: {\n", 1)[1].split("\n    }\n", 1)[0]
    assert "        openStartTabIfAsleep(); " in handler


def test_the_current_tab_stays_open_when_the_dashboard_is_saved() -> None:
    views = [LIGHTS, {"title": "Attic", "path": "attic", "cards": [_tile("light.attic")]}, HOME]
    steps = f"""var saved = JSON.stringify(LovelaceLayout.convert({{ views: {json.dumps(views)} }}, String));
      var first = JSON.stringify(layout);
      ["home", "lights", "music", "capture"].forEach(function (name) {{
        setLayout(first, "test"); openTab(name); setLayout(saved, "test");
        out.push([open(), pages.currentIndex === current]); }});"""
    # On the start tab: the new first tab opens. The Music page was deleted.
    assert _screen(steps) == [
        ["Lights", True],
        ["Lights", True],
        ["Lights", True],
        ["Capture", True],
    ]


# ---------------------------------------------------------------- the capture service


@pytest.mark.parametrize("source", ["ha", "panel"])
@pytest.mark.parametrize("shown", ["1", "0"])
def test_recordings_are_refused_when_the_capture_tab_is_hidden(
    monkeypatch: pytest.MonkeyPatch, shown: str, source: str
) -> None:
    for key in ("ALLOW_MIC", "ALLOW_CAMERA"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("KIOSK_CAPTURE", "1")
    monkeypatch.setenv("CAPTURE_TAB", shown)
    capture = _load(monkeypatch, "ha-kiosk-capture")
    monkeypatch.setattr(capture.Recorder, "_run", lambda self, target: None)
    refused = (False, "the Capture tab is off (CAPTURE_TAB=0)")
    answer = capture.Recorder(None, None).start("audio", source)
    assert answer == (refused if shown == "0" else (True, ""))
