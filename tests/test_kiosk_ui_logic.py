"""Small pieces of the panel's UI that are plain JavaScript inside QML, run here in node, and the
order of its layers, read as text (there is no QML engine here)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_capture_camera import capture
from tests.test_kiosk_capture_live import camera, files, rig, said  # noqa: F401  (fixtures)
from tests.test_kiosk_capture_live_http import BAR, MAIN_QML, TIMER, _block, _line
from tests.test_kiosk_music_page import PAGE
from tests.test_kiosk_qml_env import _node, needs_node


# ---------- the Capture tab ----------
@needs_node
@pytest.mark.parametrize(("setting", "asks"), [(None, True), ("0", True), ("", True), ("1", False)])
def test_the_capture_tab_can_be_left_out(setting: str | None, asks: bool) -> None:
    """The tab comes with the first answer of the capture service: without the question there is no
    page, and no look at the service every 3 s. The live view asks nothing of either."""
    wanted = _line(MAIN_QML, "readonly property bool captureTabWanted:").split(": ", 1)[1]
    script = """
var setting = JSON.parse(require("fs").readFileSync(0, "utf8"))[0], asked = 0;
var Theme = {}, width = 720, height = 720, layoutDashboard = "", console_log = console.log;
var Ha = { setting: function (key, unset) { return key === "CAPTURE_HIDE_TAB" && setting !== null ? setting : unset; },
           parseEnv: function () { return {}; }, readFile: function () { return ""; },
           readUrl: function () { return ""; }, start: function () {}, settings: function () { return {}; } };
var Qt = { resolvedUrl: String }, captureProbeStart = 0;
var captureProbe = { start: function () { asked++; } };
function setLayout() { return true; }
function readTheme() {}
var captureTabWanted = WANTED;
console.log = function () {};
(function () BODY)();
console_log(JSON.stringify(asked === 1));
""".replace("WANTED", wanted)
    start = _block(MAIN_QML, "Component.onCompleted: {").removeprefix("Component.onCompleted:")
    assert _node(script.replace("BODY", start), [setting]) is asks
    assert MAIN_QML.count("captureProbe.start()") == 1  # there is no other way in
    assert MAIN_QML.count("captureEnabled = true") == 1


# ---------- the Security tab ----------
@needs_node
def test_home_assistant_can_take_the_security_tab_away_but_not_bring_it_back() -> None:
    """What the panel's own file hides stays hidden, whatever Home Assistant's switch says."""
    allowed, wanted = (
        _line(MAIN_QML, f"readonly property bool {name}:").split(": ", 1)[1]
        for name in ("securityAllowed", "securityTabWanted")
    )
    opens = re.search(r"onHasSecurityChanged\(\) \{ (.*?;) \}", MAIN_QML)
    assert opens
    script = """
var cases = JSON.parse(require("fs").readFileSync(0, "utf8")), Panel = { hasSecurity: true };
console.log(JSON.stringify(cases.map(function (c) {
    var Ha = { readFile: String, parseEnv: function () { return { SECURITY_TAB: c[0] }; },
               setting: function (key, unset) { return key === "SECURITY_HIDE_TAB" && c[1] ? c[1] : unset; } };
    var win = { securityEnabled: false, securityAllowed: ALLOWED, securityTabWanted: WANTED };
    OPENS
    return win.securityEnabled;
})));
"""
    script = (
        script.replace("ALLOWED", allowed)
        .replace("WANTED", wanted)
        .replace("OPENS", opens.group(1))
    )
    cases = [["", ""], ["1", "0"], ["1", "1"], ["0", "0"], ["0", "1"]]
    assert _node(script, cases) == [True, True, False, False, False]


# ---------- the camera bar ----------
def _looks(*looks: dict[str, Any]) -> Any:
    """The timer that reads the capture service's notice, once per look: what the UI then has, and
    the calls it made. A look is the notice line, the seconds since the last one, and what else
    changed in ``win``."""
    script = """
var calls = [], now = 1000000, line = "", out = [];
var win = { displayState: "awake", liveSeenAt: 0, liveStopAt: 0, liveStopSent: 0, liveStoppedAt: 0,
            get liveOn() { return ["starting", "live", "stuck"].indexOf(this.liveState) >= 0; },
            liveCall: function (p) { calls.push(p); } };
var Ha = { readFile: function () { return line; } };
Date.now = function () { return now; };
function look() BODY
JSON.parse(require("fs").readFileSync(0, "utf8")).forEach(function (l) {
    now += 1000 * (l.after || 0); line = l.line; calls = [];
    for (var k in l.win || {}) win[k] = l.win[k] === "now" ? now : l.win[k];
    look();
    out.push([win.liveState, win.liveEnds, win.liveSound, win.liveOn, calls]);
});
console.log(JSON.stringify(out));
""".replace("BODY", _block(TIMER, "onTriggered:").removeprefix("onTriggered:"))
    return _node(script, list(looks))


@needs_node
def test_the_ui_reads_the_notice_as_the_capture_service_writes_it(
    rig: Any,  # noqa: F811
) -> None:
    rig.watch()
    rig.run(5)
    line = Path(capture.LIVE_NOTICE).read_text()
    ((state, ends, sound, shown, calls),) = _looks({"line": line})
    assert (state, sound, shown, calls) == ("live", False, True, ["/live/seen"])
    assert ends == int(rig.live.snapshot()["ends"])


@needs_node
def test_the_ui_confirms_a_viewing_once_a_second_while_the_screen_is_awake() -> None:
    live = "live 99 0 1 sound\n"
    looks = _looks(
        {"line": "starting 99 0 1\n"},
        {"line": live, "after": 0.5},
        {"line": live, "after": 0.5},
        {"line": live, "after": 5, "win": {"displayState": "asleep"}},
        {"line": "", "after": 0.5, "win": {"displayState": "awake"}},
        {"line": live, "after": 0.1},
    )
    assert [calls for *_, calls in looks] == [
        ["/live/seen"],
        [],
        ["/live/seen"],
        [],
        [],
        ["/live/seen"],
    ]
    assert looks[1][:4] == ["live", 99, True, True]
    assert looks[4][:4] == ["", 0, False, False]


@needs_node
def test_stop_is_said_again_until_the_camera_is_off() -> None:
    stop = {"liveStopAt": "now", "liveStopSent": "now", "displayState": "photos"}
    looks = _looks(
        {"line": "live 99 0 1\n", "win": stop},
        {"line": "live 99 0 1\n", "after": 1},
        {"line": "stuck 0 0 0\n", "after": 1},
        {"line": "blocked 0 5 0\n", "after": 1},
        {"line": "blocked 0 5 0\n", "after": 1},
    )
    assert [calls for *_, calls in looks] == [[], ["/live/block"], ["/live/block"], [], []]


def test_the_stop_button_shows_as_long_as_the_camera_is_on() -> None:
    assert _line(_block(BAR, "Rectangle {\n                id: liveStop"), "visible:").strip() == (
        "visible: win.liveOn"
    )


# ---------- the touch that wakes a screen ----------
def test_the_touch_that_wakes_a_screen_presses_nothing_under_it() -> None:
    """The shield lies over the pages and the photos while the screen is dark or shows them. Only
    the doorbell and the camera bar are above it."""
    begin = MAIN_QML.index(
        'visible: win.displayState === "asleep" || win.displayState === "photos"'
    )
    shield = _block(MAIN_QML[MAIN_QML.rindex("Item {", 0, begin) :], "Item {")
    # a tap on a dark screen takes away the photos waiting behind it: it opens the controls
    uncover = "onPressed: parent.uncover() }"
    assert "MultiPointTouchArea { anchors.fill: parent; mouseEnabled: true; " + uncover in shield
    assert "MouseArea { anchors.fill: parent; " + uncover in shield
    assert "anchors.fill: parent; z: 100" in shield
    saver = _block(MAIN_QML, "Screensaver {")
    assert "anchors.fill: parent; z: 90" in saver
    assert 'active: win.displayState === "photos" || win.covered\n' in saver
    assert 'dark: win.displayState === "asleep"' in saver
    above = {int(z) for z in re.findall(r"\bz: (\d+)", MAIN_QML) if int(z) > 100}
    named = {
        int(z)
        for z in re.findall(r"\bz: (\d+)", _block(MAIN_QML, "Rectangle {\n            id: liveBar"))
    }
    assert named <= above


# ---------- the Music page ----------
@needs_node
@pytest.mark.parametrize(
    ("steps", "fetches"),
    [
        (["reconnect"], 0),  # hidden: nothing, however often
        (["reconnect", "reconnect", "show"], 1),
        (["show", "hide", "show", "hide", "show"], 1),
        (["show", "reconnect"], 2),
        (["show", "hide", "reconnect", "show"], 2),
        (["lost", "show", "reconnect"], 1),
    ],
)
def test_the_music_page_fetches_once_and_not_at_every_visit(steps: list[str], fetches: int) -> None:
    body = _block(PAGE, "function loadFavorites()")
    start = body[: body.index("favLoading = true;")] + "fetches++; }"
    shown = _line(PAGE, "onVisibleChanged:").strip().removeprefix("onVisibleChanged:")
    script = f"""
var visible = false, favStale = true, browseGen = 0, entity = "media_player.a", canBrowse = true;
var st = {{}}, fetches = 0, Ha = {{ connected: true }};
{_line(PAGE, "function wantFavorites()")}
{start}
function changed() {{ {shown} }}
JSON.parse(require("fs").readFileSync(0, "utf8")).forEach(function (step) {{
    if (step === "lost") Ha.connected = false;
    else if (step === "reconnect") {{ Ha.connected = true; wantFavorites(); }}
    else {{ visible = step === "show"; changed(); }}
}});
console.log(fetches);
"""
    assert _node(script, steps) == fetches
