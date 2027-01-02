"""The nav items of a panel: which ones are hidden, their order, which destination is open after a change, and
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
# Setting -> title of the page or app that it hides.
HIDES = {
    "MUSIC_PAGE": "Music",
    "CAMERAS_PAGE": "Cameras",
    "SECURITY_TAB": "Security",
    "CAPTURE_APP": "Capture",
}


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
HIDE_NAV_ITEMS = """function hideNavItems(off) {
    changeNavItems(function () { navSettings = { off: off, order: [] }; });
}"""
ALL = ["Home", "Music", "Cameras", "Lights", "Security", "Capture"]


def _property(name: str) -> str:
    """The expression of a property in main.qml, including continuation lines."""
    found = re.search(rf"^    readonly property \w+ {name}: (.*(?:\n        \..*)*)$", MAIN, re.M)
    assert found, name
    return found.group(1)


def _screen(steps: str, views: list[dict[str, Any]] = VIEWS) -> Any:
    """Run ``steps`` with the nav items of ``views``, Security, and Capture. Returns ``out``.

    As on the panel, changing the nav items resets the list to the first one."""
    return _node(f"""
      var LovelaceLayout = (function () {{ {LAYOUT_JS.replace(".pragma library", "")}
          return {{ convert: convert, navItems: navItems, appNavItems: appNavItems, navName: navName, navNames: navNames }}; }})();
      var win = globalThis, files = {{}}, said = {{ off: [], order: [] }}, startDestination = "", out = [];
      console.log = function () {{}};
      var Ha = {{ readFile: function (path) {{ return files[path.split("/").pop()] || ""; }},
        want: function () {{}} }};
      var made = LovelaceLayout.convert({{ views: {json.dumps(views)} }}, String);
      var securityEnabled = true, captureEnabled = true;
      var destinations = {{ currentIndex: 0 }}, at = 0;
      var Panel = {{ cameraOpen: false, home: 0, goHome: function () {{ this.home++; }} }}, displayState = "awake", layoutJson = "";
      Object.defineProperties(globalThis, {{
        allNavItems: {{ get: function () {{ return {_property("allNavItems")}; }} }},
        securityIndex: {{ get: function () {{ return {_property("securityIndex")}; }} }},
        captureIndex: {{ get: function () {{ return {_property("captureIndex")}; }} }},
        startIndex: {{ get: function () {{ return {_property("startIndex")}; }} }},
        layout: {{ get: function () {{ return made; }},
                   set: function (v) {{ made = v; destinations.currentIndex = 0; current = 0; }} }},
        allHidden: {{ get: function () {{ return {_property("allHidden")}; }} }},
        navSettings: {{ get: function () {{ return said; }},
                     set: function (v) {{ said = v; destinations.currentIndex = 0; current = 0; }} }},
        current: {{ get: function () {{ return at; }}, set: function (v) {{ if (v !== at) {{ at = v; changed(); }} }} }} }});
      function changed() {{ {_line("main.qml", "onCurrentChanged: ").removeprefix("onCurrentChanged: ")}; }}
      {_functions("main.qml", "navIndex", "readNav", "changeNavItems", "openDestination", "openStartDestination", "setLayout")}
      {_line("main.qml", "function openStartDestinationIfAsleep")}
      {HIDE_NAV_ITEMS}
      {UI_SETTINGS}
      function readHere() {{ readNav(settings()); }}
      function titles() {{ return allNavItems.map(function (p) {{ return p.title; }}); }}
      function open() {{ return allNavItems.length ? allNavItems[current].title : null; }}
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
    ("off", "left"),
    [
        ([], ALL),
        (["MUSIC_PAGE"], ["Home", "Cameras", "Lights", "Security", "Capture"]),
        (["CAMERAS_PAGE"], ["Home", "Music", "Lights", "Security", "Capture"]),
        (["SECURITY_TAB"], ["Home", "Music", "Cameras", "Lights", "Capture"]),
        (["CAPTURE_APP"], ["Home", "Music", "Cameras", "Lights", "Security"]),
        (list(HIDES), ["Home", "Lights"]),
        (["SECURITY_PAGE", "CAPTURE_TAB", "MUSIC_TAB", "ATTIC_PAGE"], ALL),
    ],
)
def test_each_setting_hides_its_own_nav_item(off: list[str], left: list[str]) -> None:
    text = "".join(f'{setting}="0"\n' for setting in off)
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
        ("", "MUSIC_PAGE=0"): True,
        ("", "MUSIC_PAGE='0'"): True,
        ("", "MUSIC_PAGE=Off"): True,
        ("", "MUSIC_PAGE=false"): True,
        ("", "MUSIC_PAGE=no"): True,
        ("", "MUSIC_PAGE=1"): False,
        ("", "MUSIC_PAGE="): False,
        ("", "MUSIC_PAGE=none"): False,
        ("", "#MUSIC_PAGE=0"): False,
        ('MUSIC_PAGE="1"', "MUSIC_PAGE=0"): False,  # the setting from Home Assistant has priority
        ('MUSIC_PAGE="0"', "MUSIC_PAGE=1"): True,
        ('DAY_LEVEL="9"', "MUSIC_PAGE=0"): True,
        ("", "MUSIC_PAGE=0\nMUSIC_PAGE=1"): False,  # the last line has priority
        ("", "MUSIC_PAGE=1\nMUSIC_PAGE=0\n"): True,
    }
    script = (
        "var current = 0, startIndex = 0, startDestination = '', navSettings = {}, LovelaceLayout = { navNames: String, navName: String };\n"
        "function changeNavItems(change) { change(); }\n"
        f"{UI_SETTINGS}\n"
        f"{_functions('main.qml', 'readNav')}\n"
        "readNav(settings()); return navSettings.off.indexOf('MUSIC_PAGE') >= 0;"
    )
    assert _ui(script, list(cases)) == list(cases.values())


def test_the_current_destination_stays_open_unless_it_is_hidden() -> None:
    """Hide and show each nav item, with each destination as the current one."""
    steps = f"""{json.dumps(list(HIDES))}.forEach(function (setting) {{ {json.dumps(ALL)}.forEach(function (page) {{
        current = titles().indexOf(page); hideNavItems([setting]);
        var then = [setting, page, open(), destinations.currentIndex === current];
        hideNavItems([]); out.push(then.concat(open(), destinations.currentIndex === current, titles().length));
      }}); }});"""
    expected = []
    for setting, title in HIDES.items():
        for page in ALL:
            now = "Home" if page == title else page
            expected.append([setting, page, now, True, now, True, len(ALL)])
    assert _screen(steps) == expected


def test_reading_the_same_settings_again_does_not_create_the_pages_again() -> None:
    """All settings are read again when any of them changes, so most of the time the nav items are the same."""
    steps = """files["kiosk.env"] = "MUSIC_PAGE=0"; readHere(); current = 2;
      var before = navSettings; readHere(); out = [before === navSettings, open()];"""
    assert _screen(steps) == [True, "Lights"]


def test_a_message_is_shown_when_all_nav_items_are_hidden() -> None:
    every = json.dumps(list(HIDES))
    steps = f"""current = 1; hideNavItems({every}); out.push(titles(), current, allHidden);
      hideNavItems(["CAMERAS_PAGE", "SECURITY_TAB", "CAPTURE_APP"]); out.push(titles(), current, allHidden);"""
    assert _screen(steps, [MUSIC, CAMERAS]) == [[], 0, True, ["Music"], 0, False]
    assert "|| win.allHidden" in MAIN  # the condition for showing the message
    assert MAIN.count('win.allHidden ? "') == 2  # the message has two lines


def test_the_message_is_not_shown_on_a_panel_without_a_dashboard() -> None:
    steps = """layout = { pages: [] }; securityEnabled = captureEnabled = false; out = [titles(), allHidden];"""
    assert _screen(steps) == [[], False]


def test_an_app_is_shown_only_when_it_is_available() -> None:
    steps = """[[false, false], [true, false], [false, true], [true, true]].forEach(function (is) {
        securityEnabled = is[0]; captureEnabled = is[1];
        out.push(allNavItems.slice(1).map(function (p) { return [p.type, p.icon, p.setting]; })); });"""
    security, capture = (
        ["security", "shield-home", "SECURITY_TAB"],
        ["capture", "microphone", "CAPTURE_APP"],
    )
    assert _screen(steps, [HOME]) == [[], [security], [capture], [security, capture]]


def test_a_gesture_for_a_missing_destination_opens_the_first_one() -> None:
    steps = """hideNavItems(["SECURITY_TAB", "CAPTURE_APP"]); current = 2; out.push(open());
      openDestination("5"); out.push(open(), destinations.currentIndex);"""
    assert _screen(steps) == ["Cameras", "Home", 0]


def test_the_settings_are_read_before_the_pages_are_created_and_after_changes() -> None:
    start = MAIN.split("Component.onCompleted: {", 1)[1]
    assert start.index("readSettings();") < start.index("setLayout(")
    again = _functions("main.qml", "readSettings")
    assert again.count("win.readNav(Ha.settings(over, env));") == 1


def test_security_tab_0_hides_the_security_tab() -> None:
    """It did not work before: the regular expression had a control character instead of \\b."""
    steps = """files["kiosk.env"] = "SECURITY_TAB=0\\n"; readHere(); out.push(titles());
      files["overrides.env"] = 'SECURITY_TAB="1"\\n'; readHere(); out.push(titles());"""
    assert _screen(steps) == [[title for title in ALL if title != "Security"], ALL]
    for path in sorted((ROOT / "native").glob("*.[qj]*")):
        assert not re.search(r"[\x01-\x08\x0b-\x1f]", path.read_text(encoding="utf-8")), path.name


def test_the_recording_status_is_not_polled_when_the_capture_app_is_hidden() -> None:
    assert "running: win.captureIndex >= 0 && win.displayState" in MAIN


# ---------------------------------------------------------------- order and hidden nav items


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ("", ALL),
        ('NAV_ORDER=""', ALL),
        (
            "NAV_ORDER=home,music,security,lights",  # the other nav items follow in their original order
            ["Home", "Music", "Security", "Lights", "Cameras", "Capture"],
        ),
        (
            "NAV_ORDER=' Capture , LIGHTS,,cameras '",  # spaces, capitals, and an empty entry
            ["Capture", "Lights", "Cameras", "Home", "Music", "Security"],
        ),
        ("NAV_ORDER=attic,lights", ["Lights", "Home", "Music", "Cameras", "Security", "Capture"]),
        (
            "NAV_ORDER=lights,home,lights",
            ["Lights", "Home", "Music", "Cameras", "Security", "Capture"],
        ),
        ("LIGHTS_PAGE=0\nHOME_PAGE=off", ["Music", "Cameras", "Security", "Capture"]),
        (
            "HOME_PAGE=0\nNAV_ORDER=security,home,lights\nMUSIC_PAGE=0",
            ["Security", "Lights", "Cameras", "Capture"],
        ),
    ],
)
def test_order_and_hidden_nav_items(settings: str, expected: list[str]) -> None:
    steps = f"""files["kiosk.env"] = {json.dumps(settings)}; readHere(); out = titles();"""
    assert _screen(steps) == expected


def test_overrides_env_has_priority_and_an_empty_order_is_the_default_order() -> None:
    steps = """files["kiosk.env"] = "NAV_ORDER=lights";
      files["overrides.env"] = 'NAV_ORDER="music"'; readHere(); out.push(titles()[0]);
      files["overrides.env"] = 'NAV_ORDER=""'; readHere(); out.push(titles()[0]);
      files["overrides.env"] = ""; readHere(); out.push(titles()[0]);"""
    assert _screen(steps) == ["Music", "Home", "Lights"]


def test_a_nav_item_that_is_not_in_the_order_is_last() -> None:
    steps = """files["kiosk.env"] = "NAV_ORDER=capture,security,lights,cameras,music,home"; readHere();
      out = titles();"""
    views = [{"title": "New", "path": "new", "cards": []}, *VIEWS]
    assert _screen(steps, views) == [*reversed(ALL), "New"]


@needs_node
def test_every_nav_item_has_a_unique_name_and_setting() -> None:
    views = [
        ({"title": "Downstairs", "path": "Living_Room"}, "living-room", "LIVING_ROOM_PAGE"),
        ({"title": "Living  room"}, "living-room-2", "LIVING_ROOM_2_PAGE"),
        ({"title": "Küche, oben (neu)"}, "küche-oben-neu", "K_UFC_CHE_OBEN_NEU_PAGE"),
        ({"title": "K ufc che oben neu"}, "k-ufc-che-oben-neu-2", "K_UFC_CHE_OBEN_NEU_2_PAGE"),
        ({"title": "Äö"}, "äö", "UE4_UF6_PAGE"),
        ({"title": "1st floor"}, "1st-floor", "N_1ST_FLOOR_PAGE"),
        ({"title": "N 1st floor"}, "n-1st-floor-2", "N_1ST_FLOOR_2_PAGE"),
        ({"title": "🏠"}, "🏠", "U1F3E0_PAGE"),
        ({"title": "Alarm", "path": "security"}, "security-2", "SECURITY_2_PAGE"),
        ({"title": ","}, "page", "PAGE_PAGE"),
        ({}, "page-2", "PAGE_2_PAGE"),
    ]
    call = (
        "navItems(convert({ views: input }, String).pages.concat({ type: 'security' }, { type: 'capture' }),"
        " { off: [], order: [] }).map(function (p) { return [p.name, p.setting]; })"
    )
    assert _run("LovelaceLayout.js", call, [view for view, _, _ in views]) == [
        *([name, setting] for _, name, setting in views),
        ["security", "SECURITY_TAB"],
        ["capture", "CAPTURE_APP"],
    ]


def test_the_current_destination_stays_open_when_it_moves() -> None:
    """Except when it is the start destination: then the panel switches to the new one."""
    steps = f"""{json.dumps(ALL)}.forEach(function (page) {{
        files["kiosk.env"] = ""; readHere(); current = titles().indexOf(page);
        files["kiosk.env"] = "NAV_ORDER=capture,lights"; readHere();
        out.push([open(), destinations.currentIndex === current]); }});"""
    assert _screen(steps) == [[page if page != "Home" else "Capture", True] for page in ALL]


def test_a_nav_item_added_later_gets_its_position_and_the_current_destination_stays_open() -> None:
    """Security and Capture are added when their services respond, and can be between other nav items."""
    steps = """securityEnabled = false; files["kiosk.env"] = "NAV_ORDER=home,security"; readHere();
      current = titles().indexOf("Lights");
      changeNavItems(function () { securityEnabled = true; destinations.currentIndex = 0; current = 0; });
      out = [titles().indexOf("Security"), open()];"""
    assert _screen(steps) == [1, "Lights"]
    assert MAIN.count("win.changeNavItems(function () { win.securityEnabled = true; })") == 1
    assert MAIN.count("win.changeNavItems(function () { win.captureEnabled = true; })") == 1


def test_a_gesture_opens_a_destination_by_name_or_number() -> None:
    steps = """files["kiosk.env"] = "NAV_ORDER=lights,security"; readHere();
      ["music", "Security", "cameras", "3", "0", "99", "attic", "", "-1"].forEach(function (name) {
        current = 2; openDestination(name); out.push(open()); });"""
    assert _screen(steps) == [
        "Music", "Security", "Cameras", "Music", "Lights", "Lights", "Lights", "Lights", "Lights",
    ]  # fmt: skip
    panel = (ROOT / "native" / "Panel.qml").read_text(encoding="utf-8")
    assert 'action.indexOf("page:") === 0) win.openDestination(action.substr(5));' in panel


def test_only_icons_are_shown_when_a_name_does_not_fit() -> None:
    (body,) = re.findall(
        r"^    readonly property bool navNamesFit: \{\n(.*?)^    \}$", MAIN, re.M | re.S
    )
    fits: Any = _node(f"""
      var Theme = {{ u: 2 }}, tabs = {{ width: 800 }}, allNavItems = [];
      var navFont = {{ font: {{}}, advanceWidth: function (t) {{ return t.length * 10; }} }};
      var win = globalThis;
      Object.defineProperties(globalThis, {{
        navItemWidth: {{ get: function () {{ return {_property("navItemWidth")}; }} }},
        navNameWidth: {{ get: function () {{ return {_property("navNameWidth")}; }} }} }});
      function fit() {{ {body} }}
      function names(count, title) {{ allNavItems = Array(count).fill({{ title: title }}); return fit(); }}
      process.stdout.write(JSON.stringify([names(0), names(8, "Security"), names(8, "Living room"),
        names(4, "Living room"), names(10, "Security")]));""")
    assert fits == [True, True, False, True, False]
    (shown,) = re.findall(r"^    readonly property bool tabLabels: (.*)$", MAIN, re.M)
    assert shown == (
        'tabLabelsMode === "on" || '
        '(tabLabelsMode === "auto" && Theme.textScale < 1.25 && navNamesFit)'
    )


# ---------------------------------------------------------------- the start destination


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ("", "Home"),
        ("NAV_START=security", "Security"),
        ("NAV_START=' Lights '", "Lights"),
        ("NAV_START=attic", "Home"),  # this name does not exist
        ("NAV_START=security\nSECURITY_TAB=0", "Home"),
        ("NAV_START=lights\nLIGHTS_PAGE=0\nNAV_ORDER=music", "Music"),
    ],
)
def test_the_panel_returns_to_its_start_destination(settings: str, expected: str) -> None:
    """After the screensaver, night mode, and two minutes without a touch. The order does not change."""
    steps = f"""files["kiosk.env"] = {json.dumps(settings)}; readHere(); out.push(open());
      ["photos", "asleep", "awake"].forEach(function (state) {{
        openDestination("cameras"); displayState = state; openStartDestinationIfAsleep(); out.push(open()); }});
      openStartDestination(); out.push(open(), destinations.currentIndex === current, Panel.home);"""
    assert _screen(steps) == [expected, expected, expected, "Cameras", expected, True, 3]


def test_a_start_destination_added_later_opens_only_if_the_panel_is_on_the_current_one() -> None:
    steps = """files["kiosk.env"] = "NAV_START=security";
      ["home", "lights"].forEach(function (name) {
        securityEnabled = false; readHere(); openDestination(name);
        changeNavItems(function () { securityEnabled = true; destinations.currentIndex = 0; current = 0; });
        out.push(open()); });"""
    assert _screen(steps) == ["Security", "Lights"]


def test_changing_the_start_destination_does_not_create_the_pages_again() -> None:
    steps = """var anew = 0, change = changeNavItems;
      changeNavItems = function (what) { anew++; change(what); };
      ["home", "lights"].forEach(function (name) {
        files["kiosk.env"] = ""; readHere(); openDestination(name);
        files["kiosk.env"] = "NAV_START=security"; readHere(); out.push(open()); });
      out.push(anew);"""
    assert _screen(steps) == ["Security", "Lights", 0]


def test_the_previous_destination_is_open_after_closing_a_camera() -> None:
    """The screensaver can start while a camera is open, and it used to open the first one."""
    (alone,) = re.findall(r"^    Doorbell \{.*; onUnattended: (.*) \}$", MAIN, re.M)
    steps = f"""openDestination("lights"); Panel.cameraOpen = true;
      displayState = "photos"; openStartDestinationIfAsleep(); openStartDestination(); out.push(open(), Panel.home);
      Panel.cameraOpen = false; displayState = "awake"; openStartDestinationIfAsleep(); out.push(open());
      {alone}; out.push(open());  // it closed by itself, but the panel is in use
      displayState = "photos"; {alone}; out.push(open(), Panel.home);"""
    assert _screen(steps) == ["Lights", 0, "Lights", "Lights", "Home", 1]
    _line("Doorbell.qml", "Timer { id: closeTimer; onTriggered: { db.close(); db.unattended(); } }")
    _line(
        "Doorbell.qml", "MouseArea { id: closeArea; anchors.fill: parent; onClicked: db.close() }"
    )
    assert _line("main.qml", "Timer { id: idleHome;").endswith(
        "onTriggered: win.openStartDestination() }"
    )
    assert "onCameraOpenChanged() { if (!Panel.cameraOpen) idleHome.restart(); }" in MAIN
    handler = MAIN.split("    onDisplayStateChanged: {\n", 1)[1].split("\n    }\n", 1)[0]
    assert "        openStartDestinationIfAsleep(); " in handler


def test_the_current_destination_stays_open_when_the_dashboard_is_saved() -> None:
    views = [LIGHTS, {"title": "Attic", "path": "attic", "cards": [_tile("light.attic")]}, HOME]
    steps = f"""var saved = JSON.stringify(LovelaceLayout.convert({{ views: {json.dumps(views)} }}, String));
      var first = JSON.stringify(layout);
      ["home", "lights", "music", "capture"].forEach(function (name) {{
        setLayout(first, "test"); openDestination(name); setLayout(saved, "test");
        out.push([open(), destinations.currentIndex === current]); }});"""
    # On the start destination: the new first one opens. The Music page was deleted.
    assert _screen(steps) == [
        ["Lights", True],
        ["Lights", True],
        ["Lights", True],
        ["Capture", True],
    ]


# ---------------------------------------------------------------- the capture service


@pytest.mark.parametrize("source", ["ha", "panel"])
@pytest.mark.parametrize("shown", ["1", "0"])
def test_recordings_are_refused_when_the_capture_app_is_hidden(
    monkeypatch: pytest.MonkeyPatch, shown: str, source: str
) -> None:
    for key in ("ALLOW_MIC", "ALLOW_CAMERA"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("KIOSK_CAPTURE", "1")
    monkeypatch.setenv("CAPTURE_APP", shown)
    capture = _load(monkeypatch, "ha-kiosk-capture")
    monkeypatch.setattr(capture.Recorder, "_run", lambda self, target: None)
    refused = (False, "the Capture app is off (CAPTURE_APP=0)")
    answer = capture.Recorder(None, None).start("audio", source)
    assert answer == (refused if shown == "0" else (True, ""))
