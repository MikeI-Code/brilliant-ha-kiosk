"""The two-finger gestures are about the lights that were chosen, not only the panel's first load.

GESTURE_LIGHTS names them: wired loads of this panel, which the screen switches through the bridge
(/load, or /load?n=<gang> for the gang LOAD_ENTITIES gives), and any other Home Assistant light.

The bridge's real HTTP handlers run here against a stand-in for Brilliant's bus, and the screen's
own JavaScript is taken out of Panel.qml and run in Node. No light is switched.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import (  # noqa: F401  (load_bridge is a fixture)
    ALWAYS_ON,
    DIMMER,
    load_bridge,
)
from tests.test_kiosk_hardening import UI, _node
from tests.test_kiosk_requests import _bridge

ROOT = Path(__file__).resolve().parent.parent
NATIVE = ROOT / "native"
TWO_GANGS = {
    "gangbox_peripheral_0": DIMMER,
    "gangbox_peripheral_1": {**DIMMER, "display_name": "Steps"},
}


# ---------------------------------------------------------------- the bridge
class _Control:
    """Stands in for LoadControl: says which load each request was about."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any, str]] = []

    def state(self, load: str) -> dict[str, Any]:
        self.calls.append(("state", None, load))
        return {"on": True, "was": load}

    def apply(self, req: dict[str, Any], load: str) -> dict[str, Any]:
        self.calls.append(("apply", req, load))
        return {"on": False, "was": load}


@pytest.mark.parametrize(
    ("path", "load"),
    [
        ("/load", "gangbox_peripheral_0"),
        ("/load?n=0", "gangbox_peripheral_0"),
        ("/load?n=1", "gangbox_peripheral_1"),
        ("/load?n=03", "gangbox_peripheral_3"),
        ("/load?n=99", "gangbox_peripheral_99"),
    ],
)
def test_a_load_is_read_and_switched_by_its_gang_number(
    load_bridge: Any,  # noqa: F811
    socket_enabled: None,
    path: str,
    load: str,
) -> None:
    module = load_bridge(TWO_GANGS)
    module.control = control = _Control()
    with _bridge(module) as ask:
        assert ask("GET", path, {}) == (200, {"on": True, "was": load})
        assert ask("POST", path, UI, {"toggle": True}) == (200, {"on": False, "was": load})
    assert control.calls == [("state", None, load), ("apply", {"toggle": True}, load)]


@pytest.mark.parametrize(
    "path",
    [
        "/load?n=",
        "/load?n=-1",
        "/load?n=100",
        "/load?n=1&x=2",
        "/load?m=1",
        "/loads",
        "/load/",
        "/load?n=1%0a",
    ],
)
def test_anything_else_is_not_a_load(
    load_bridge: Any,  # noqa: F811
    socket_enabled: None,
    path: str,
) -> None:
    module = load_bridge(TWO_GANGS)
    module.control = control = _Control()
    assert module.load_of(path) is None
    with _bridge(module) as ask:
        assert ask("GET", path, {})[0] == 404
        assert ask("POST", path, UI, {"toggle": True})[0] == 404
    assert control.calls == []


def test_a_gang_is_switched_only_from_the_panels_own_screen(
    load_bridge: Any,  # noqa: F811
    socket_enabled: None,
) -> None:
    module = load_bridge(TWO_GANGS)
    module.control = control = _Control()
    with _bridge(module) as ask:
        assert ask("POST", "/load?n=1", {"Content-Type": "text/plain"}, {"on": True})[0] == 403
        assert (
            ask("POST", "/load?n=1", {**UI, "Host": "rebound.example:8765"}, {"on": True})[0] == 403
        )
        assert ask("GET", "/load?n=1", {"Host": "rebound.example"})[0] == 403
    assert control.calls == []


def test_the_real_bridge_answers_for_each_gang(
    load_bridge: Any,  # noqa: F811
    socket_enabled: None,
) -> None:
    with _bridge(load_bridge(TWO_GANGS)) as ask:
        first, second = ask("GET", "/load?n=0", {})[1], ask("GET", "/load?n=1", {})[1]
        own = ask("GET", "/load", {})[1]
    assert (first["name"], first["on"], first["brightness"]) == ("Hanging", True, 50)
    assert (second["name"], second["on"], second["brightness"]) == ("Steps", True, 50)
    assert own == first


@pytest.mark.parametrize("n", [1, 2], ids=["always-on", "no-such-gang"])
def test_a_gang_without_a_load_to_switch_says_so(
    load_bridge: Any,  # noqa: F811
    socket_enabled: None,
    n: int,
) -> None:
    gangs = {"gangbox_peripheral_0": DIMMER, "gangbox_peripheral_1": ALWAYS_ON}
    with _bridge(load_bridge(gangs)) as ask:
        assert ask("GET", f"/load?n={n}", {}) == (200, {"load": False})
        assert ask("GET", "/load?n=0", {})[1]["on"] is True
        assert ask("POST", f"/load?n={n}", UI, {"on": True})[0] == 503


def test_a_bus_that_is_away_is_not_a_gang_without_a_load(
    load_bridge: Any,  # noqa: F811
    socket_enabled: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def away(*_: Any) -> None:
        raise ConnectionError("the bus is starting")

    module = load_bridge(TWO_GANGS)
    monkeypatch.setattr(module.control, "_with_bus", away)
    with _bridge(module) as ask:
        assert ask("GET", "/load?n=1", {})[0] == 503


# ---------------------------------------------------------------- the screen
# Both scripts below begin with this. `qml` and `cfg` are put in front of it (_qml).
READ = r"""
const src = require("fs").readFileSync(qml, "utf8");
const calls = [], print = console.log;
console.log = () => {};
function body(from) {                     // the text of the braces that open at `from`
    let i = from + 1, depth = 1;
    while (depth > 0) { const c = src[i++]; if (c === "{") depth++; else if (c === "}") depth--; }
    return src.slice(from, i);
}
const block = (head) => { const m = head.exec(src); return body(m.index + m[0].length - 1); };
"""


def _qml(file: str, script: str, cfg: dict[str, Any], run: str) -> Any:
    given = f"const qml = {json.dumps(str(NATIVE / file))}, cfg = {json.dumps(cfg)};"
    return _node(
        f"{given}{READ}{script}\neval(code + {json.dumps(f'({run})()')});print(JSON.stringify(calls));"
    )


PANEL = r"""
let code = "";
for (const m of src.matchAll(/^    function (\w+)\(([^)]*)\) \{/gm))
    if (m[1] !== "listen") code += "function " + m[1] + "(" + m[2] + ") " + body(m.index + m[0].length - 1) + "\n";
code += "function start() " + block(/^    Component.onCompleted: \{/m) + "\n";      // reads the settings
for (const name of ["ownN", "bridge", "others", "gestureTargets", "lightsLocal"]) {  // worked out from others
    const m = new RegExp("^    readonly property \\w+ " + name + ": (.*)$", "m").exec(src);
    const text = m[1] === "{" ? "(function () " + body(m.index + m[0].length - 1) + ")()" : m[1];
    Object.defineProperty(globalThis, name, { get: () => eval(text) });
}
const said = (...what) => calls.push(["now", ...what]);
let { loadEntities = [], loadEntity = "", gestureLights = [], loads = {} } = cfg;
let { available = false, on = false, level = 0, dims = true, name = "" } = cfg.own || {};
const listen = () => {}, told = cfg.told || {};      // GET /changes: test_kiosk_changes.py
let wired = true, noLoad = 0, _dimStart = {}, _dimSent = {}, _looks = 0;
let gestures, speakers, climateController, climateThermostats;
const loadUrl = "/load", changed = () => {}, win = {}, asked = [];
const Ha = {
    connected: cfg.connected !== false,
    get: (e) => (cfg.ha || {})[e] || null,
    want: (text) => asked.push(...JSON.parse(text)),
    readFile: (path) => cfg[path.split("/").pop()] || "",
    answered: (x) => x.readyState === XMLHttpRequest.DONE,
    callService: (d, s, data, e) => calls.push([d + "." + s, data, e]),
};
class XMLHttpRequest {
    open(method, url) { this.what = [method, url]; }
    setRequestHeader(key, value) { this.header = key + ": " + value; }
    send(text) {
        calls.push([...this.what, text ? JSON.parse(text) : null]);
        if (this.header !== "X-Kiosk: 1") calls.push("no X-Kiosk header");
        const answer = (cfg.answers || {})[this.what[1]] || cfg.answer;
        if (!answer) return;
        this.readyState = 1; this.onreadystatechange();
        [this.status, this.responseText] = answer;
        this.readyState = XMLHttpRequest.DONE; this.onreadystatechange();
    }
}
XMLHttpRequest.DONE = 4;
"""


def _load(name: str, level: float) -> dict[str, Any]:
    known = {"wired": True, "none": 0, "available": True, "on": True}
    return {**known, "level": level, "dims": True, "name": name}


# An office with two wired loads and a lamp on a smart plug. The gestures are about the ceiling
# light (the panel's own load, gang 1) and the lamp; the back steps light is left alone.
OFFICE = {
    "loadEntities": ["light.steps", "light.ceiling"],
    "loadEntity": "light.ceiling",
    "gestureLights": ["light.ceiling", "light.lamp"],
    "own": {"available": True, "on": True, "level": 0.5, "name": "Ceiling"},
    "loads": {"light.steps": _load("Steps", 1)},
    "ha": {
        "light.lamp": {"state": "on", "attributes": {"brightness": 51, "friendly_name": "Lamp"}}
    },
}
# A panel as it was before: one load, nothing set.
ONE_LOAD = {"own": {"available": True, "on": True, "level": 0.4, "name": "Table"}}


def _panel(cfg: dict[str, Any], run: str) -> Any:
    return _qml("Panel.qml", PANEL, cfg, run)


# ---------- which load an entity is ----------
def test_an_entity_is_matched_to_its_gang_and_the_panels_own_load_stays_its_own() -> None:
    run = """function () {
        said(["light.steps", "light.ceiling", "light.lamp", ""].map(isLoad), others, bridge);
    }"""
    assert _panel(OFFICE, run) == [
        ["now", [True, True, False, False], ["light.steps"], "/load?n=1"]
    ]
    assert _panel(ONE_LOAD, run) == [["now", [False, False, False, True], [], "/load"]]
    # A gang that is skipped, one named twice, and a load of its own that is not in the list.
    lists = ["", "light.ceiling", "light.ceiling"]
    table = {"loadEntities": lists, "loadEntity": "light.table"}
    run = 'function () { said(["light.table", "light.ceiling", ""].map(isLoad), others, bridge); }'
    assert _panel(table, run) == [["now", [True, True, False], ["light.ceiling"], "/load"]]


def test_a_tile_switches_and_dims_the_load_it_shows() -> None:
    """Dimmed to nothing is off: a dimmer sent 0 % would stay on at its lowest level."""
    run = """function () {
        const steps = "light.steps", ceiling = "light.ceiling";
        toggle(steps); setLevel(0.4, steps); setLevel(0, steps); setLevel(0.019, ceiling); toggle(ceiling);
    }"""
    assert _panel(OFFICE, run) == [
        ["POST", "/load?n=0", {"toggle": True}],
        ["POST", "/load?n=0", {"brightness": 40}],
        ["POST", "/load?n=0", {"on": False}],
        ["POST", "/load?n=1", {"on": False}],  # the panel's own load, by its gang in the list
        ["POST", "/load?n=1", {"toggle": True}],
    ]
    tile = (NATIVE / "LightTile.qml").read_text(encoding="utf-8")
    calls = re.findall(r"Panel\.(?:toggle|setLevel)\([^)]*\)", tile)
    assert len(calls) == 2
    assert all("entity)" in call for call in calls), calls
    assert 'readonly property var load: entity !== "" ? Panel.loadState(entity) : null' in tile
    assert "readonly property bool local: !!load && load.available" in tile


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        (
            [200, '{"on": true, "brightness": 30, "name": "Back steps"}'],
            [True, True, 0.3, True, "Back steps"],
        ),
        (
            [200, '{"on": true, "brightness": 100, "has_level": false}'],
            [True, True, 1, False, "Steps"],
        ),
        ([200, '{"on": false, "brightness": 30}'], [True, False, 0, True, "Steps"]),
        ([200, '{"load": false}'], [False, False, 0, True, "Steps"]),  # set to always-on meanwhile
        ([503, ""], [False, True, 1, True, "Steps"]),  # the bus is away: as it was, and not local
        ([0, ""], [False, True, 1, True, "Steps"]),  # the bridge itself is away
        ([404, ""], [True, True, 1, True, "Steps"]),  # nothing is known from that
    ],
)
def test_the_answer_is_what_the_tile_of_a_gang_shows(answer: list[Any], shown: list[Any]) -> None:
    run = """function () {
        toggle("light.steps"); const s = loadState("light.steps"); said(s.available, s.on, s.level, s.dims, s.name);
    }"""
    sent, now = _panel({**OFFICE, "answer": answer}, run)
    assert sent == ["POST", "/load?n=0", {"toggle": True}]
    assert now == ["now", *shown]


def test_the_tile_of_the_panels_own_load_shows_what_it_always_did() -> None:
    run = """function () {
        const s = loadState(""); said(s.available, s.on, s.level, s.dims, s.name, loadState("light.lamp"));
    }"""
    assert _panel(ONE_LOAD, run) == [["now", True, True, 0.4, True, "Table", None]]


def test_tiles_are_told_only_when_something_changed() -> None:
    run = """function () {
        const before = loads; refreshOthers(); said(loads === before);
        loads = { "light.steps": Object.assign({}, loads["light.steps"], { on: false }) };
        const off = loads; refreshOthers(); said(loads === off, loads["light.steps"].on);
    }"""
    state = '{"on": true, "brightness": 100, "has_level": true, "name": "Steps"}'
    assert _panel({**OFFICE, "answer": [200, state]}, run) == [
        ["GET", "/load?n=0", None],
        ["now", True],
        ["GET", "/load?n=0", None],
        ["now", False, True],
    ]


# ---------- what is asked for ----------
def test_every_gang_is_asked_for_once() -> None:
    assert _panel(OFFICE, "refresh") == [["GET", "/load?n=1", None], ["GET", "/load?n=0", None]]
    assert _panel(ONE_LOAD, "refresh") == [["GET", "/load", None]]


def test_a_change_at_any_gang_is_asked_for_at_once_and_a_dimming_is_gathered() -> None:
    """The bridge says "load" for every wired load of the panel (GET /changes), not which one it was."""
    panel = (NATIVE / "Panel.qml").read_text(encoding="utf-8")
    soon = re.search(r"Timer \{ id: loadSoon;.*\n\s+onTriggered: (.*) \}\n", panel)
    changed = re.search(r"^    onKindChanged: (.*)$", panel, re.M)
    assert soon and changed
    run = f"""function () {{
        const panel = {{ refresh }};
        const step = (kind) => {{ {changed[1]}; said(kind); }};
        globalThis.loadSoon = {{ running: false, more: false, restart() {{ this.running = true; }} }};
        step("display"); step("load"); step("load"); step("load");
        with (loadSoon) {{ {soon[1]} }}
    }}"""
    every = [["GET", "/load?n=1", None], ["GET", "/load?n=0", None]]
    assert _panel(OFFICE, run) == [
        ["now", "display"],
        *every,  # the first at once
        ["now", "load"],
        ["now", "load"],
        ["now", "load"],
        *every,  # and the others together, once they have stopped coming
    ]


def test_the_other_gangs_are_polled_only_while_the_bridge_is_not_told_of_changes() -> None:
    panel = (NATIVE / "Panel.qml").read_text(encoding="utf-8")
    timers = re.findall(
        r"^    Timer \{ interval: (.*?); running: (.*?); repeat: true; onTriggered: (.*) \}$",
        panel,
        re.M,
    )
    own, others = timers
    assert own[1:] == ("true", "panel.refresh()")  # every load
    assert (others[0], others[2]) == ("3000", "panel.refreshOthers()")
    for told, none, own_ms, extra in (
        ({}, 0, 3000, False),
        ({"load": False}, 40, 60000, True),  # the own load is always-on, the others are not
        ({"load": True}, 0, 60000, False),
        ({"load": True}, 40, 60000, False),
    ):
        run = f"""function () {{
            noLoad = {none}; const panel = {{ told, noLoad, others }}; said({own[0]}, {others[1]});
        }}"""
        assert _panel({**OFFICE, "told": told}, run) == [["now", own_ms, extra]]
    run = f"function () {{ const panel = {{ told, noLoad: 40, others }}; said({others[1]}); }}"
    assert _panel(ONE_LOAD, run) == [["now", False]]


def test_a_gang_without_a_load_is_not_switched_and_is_asked_once_a_minute_after_a_while() -> None:
    run = """function () {
        for (let i = 0; i < 100; i++) refreshOthers();
        const asked = calls.length; calls.length = 0;
        toggle("light.steps"); setLevel(0.5, "light.steps");
        said(asked, loads["light.steps"].wired, loads["light.steps"].none);
    }"""
    assert _panel({**OFFICE, "loads": {}, "answer": [200, '{"load": false}']}, run) == [
        ["now", 43, False, 43]
    ]
    # With notifications it is asked on each change and once a minute, so none is left out.
    run = "function () { for (let i = 0; i < 100; i++) refreshOthers(); said(calls.length); }"
    told = {**OFFICE, "told": {"load": True}, "loads": {}, "answer": [200, '{"load": false}']}
    assert _panel(told, run)[-1] == ["now", 100]
    # A load that was made switchable again is used at the next look.
    run = """function () {
        loads = { "light.steps": { wired: false, none: 60, available: false } }; _looks = 19;
        refreshOthers(); toggle("light.steps");
    }"""
    state = '{"on": false, "brightness": 0, "has_level": true, "name": "Steps"}'
    assert _panel({**OFFICE, "answer": [200, state]}, run) == [
        ["GET", "/load?n=0", None],
        ["POST", "/load?n=0", {"toggle": True}],
    ]


# ---------- the gesture lights ----------
def test_the_slide_moves_every_chosen_light_towards_the_same_end() -> None:
    """The ceiling is at 50 %, the lamp at 20 %: the lamp has 80 % to go, and a quarter of the way
    from off to full is 25/80 of that, for both."""
    run = """function () {
        captureLights(); said(lightsAt(0), Math.round(lightsAt(0.25) * 100)); slideLights(0.25);
    }"""
    assert _panel(OFFICE, run) == [
        ["now", 0.35, 55],  # the screen shows their average
        [
            "POST",
            "/load?n=1",
            {"brightness": 66},
        ],  # the ceiling: wired to this panel, so through the bridge
        [
            "light.turn_on",
            {"brightness_pct": 45},
            ["light.lamp"],
        ],  # the lamp: through Home Assistant
    ]  # and the back steps light, which was not chosen, is left alone


def test_lights_at_different_levels_reach_the_end_at_the_same_point() -> None:
    """Not one after the other: with the brightest one full already, the others still come up."""
    down = (
        "function () { captureLights(); slideLights(-0.3); slideLights(-0.48); slideLights(-0.5); }"
    )
    assert _panel(OFFICE, down) == [
        ["POST", "/load?n=1", {"brightness": 20}],
        ["light.turn_on", {"brightness_pct": 8}, ["light.lamp"]],
        ["POST", "/load?n=1", {"brightness": 2}],
        ["light.turn_on", {"brightness_pct": 2}, ["light.lamp"]],  # not off before the ceiling is
        ["POST", "/load?n=1", {"on": False}],
        ["light.turn_off", None, ["light.lamp"]],
    ]
    lamp = {"light.lamp": {"state": "off", "attributes": {"friendly_name": "Lamp"}}}
    full = {**OFFICE, "own": {"available": True, "on": True, "level": 1}, "ha": lamp}
    up = """function () {
        captureLights(); said(lightsAt(0)); slideLights(0.5); said(lightsAt(0.5)); slideLights(1);
    }"""
    assert _panel(full, up) == [
        ["now", 0.5],
        ["POST", "/load?n=1", {"brightness": 100}],
        ["light.turn_on", {"brightness_pct": 50}, ["light.lamp"]],
        ["now", 0.75],
        ["light.turn_on", {"brightness_pct": 100}, ["light.lamp"]],
    ]


def test_home_assistant_lights_that_go_to_the_same_level_share_one_call() -> None:
    on = {"state": "on", "attributes": {"brightness": 255}}
    low = {"state": "on", "attributes": {"brightness": 51}}
    lamps = {"light.one": on, "light.two": low, "light.three": on}
    room = {"gestureLights": list(lamps), "ha": lamps}
    assert _panel(room, "function () { captureLights(); slideLights(-0.5); slideLights(-1); }") == [
        ["light.turn_on", {"brightness_pct": 10}, ["light.two"]],
        ["light.turn_on", {"brightness_pct": 50}, ["light.one", "light.three"]],
        ["light.turn_off", None, ["light.one", "light.two", "light.three"]],
    ]


def test_the_slide_keeps_to_the_lights_it_began_with() -> None:
    """A light that comes back in the middle of a slide has no level to start from."""
    run = """function () {
        captureLights(); cfg.ha["light.lamp"] = { state: "on", attributes: { brightness: 255 } };
        slideLights(0.1);
    }"""
    gone = {**OFFICE, "ha": {"light.lamp": {"state": "unavailable", "attributes": {}}}}
    assert _panel(gone, run) == [["POST", "/load?n=1", {"brightness": 60}]]


def test_a_light_at_its_end_is_told_once_in_each_slide_and_none_goes_past_full() -> None:
    run = """function () {
        for (let i = 0; i < 2; i++) { captureLights(); slideLights(0.8); slideLights(0.9); }
    }"""
    full = [
        ["POST", "/load?n=1", {"brightness": 100}],
        ["light.turn_on", {"brightness_pct": 100}, ["light.lamp"]],
    ]
    assert _panel(OFFICE, run) == full * 2


def test_the_tap_switches_all_of_them_off_when_any_is_on_and_on_when_none_is() -> None:
    assert _panel(OFFICE, "toggleLights") == [
        ["POST", "/load?n=1", {"on": False}],
        ["light.turn_off", None, ["light.lamp"]],
    ]
    one_on = {**OFFICE, "own": {"available": True, "on": False, "level": 0}}
    assert _panel(one_on, "toggleLights") == [
        ["POST", "/load?n=1", {"on": False}],
        ["light.turn_off", None, ["light.lamp"]],
    ]
    dark = {**one_on, "ha": {"light.lamp": {"state": "off", "attributes": {}}}}
    assert _panel(dark, "toggleLights") == [
        ["POST", "/load?n=1", {"on": True}],
        ["light.turn_on", None, ["light.lamp"]],
    ]


@pytest.mark.parametrize(
    ("action", "sent"),
    [
        ("load.on", [["POST", "/load?n=1", {"on": True}], ["light.turn_on", None, ["light.lamp"]]]),
        (
            "load.off",
            [["POST", "/load?n=1", {"on": False}], ["light.turn_off", None, ["light.lamp"]]],
        ),
        (
            "load.toggle",
            [["POST", "/load?n=1", {"on": False}], ["light.turn_off", None, ["light.lamp"]]],
        ),
    ],
)
def test_the_load_actions_are_about_the_chosen_lights(action: str, sent: list[Any]) -> None:
    assert _panel(OFFICE, f'function () {{ said(run("{action}", win)); }}') == [
        *sent,
        ["now", True],
    ]


def test_with_no_list_the_gestures_are_about_every_load_in_load_entities() -> None:
    every = {**OFFICE, "gestureLights": []}
    assert _panel(
        every,
        "function () { captureLights(); slideLights(-0.25); said(lightsLocal, lightsName()); }",
    ) == [
        ["POST", "/load?n=0", {"brightness": 75}],
        ["POST", "/load?n=1", {"brightness": 38}],
        ["now", True, "Lights"],
    ]


def test_a_one_load_panel_with_nothing_set_is_as_it_was() -> None:
    run = "function () { said(captureLights(), lightsLocal, lightsName()); slideLights(0.1); }"
    assert _panel(ONE_LOAD, run) == [
        ["now", True, True, "Table"],
        ["POST", "/load", {"brightness": 50}],
    ]
    assert _panel(ONE_LOAD, "function () { captureLights(); slideLights(-0.39); }") == [
        ["POST", "/load", {"on": False}]
    ]
    for action, body in (
        ("load.toggle", {"toggle": True}),
        ("load.on", {"on": True}),
        ("load.off", {"on": False}),
    ):
        assert _panel(ONE_LOAD, f'function () {{ run("{action}", win); }}') == [
            ["POST", "/load", body]
        ]
    # Without a load to switch, as before: no slide, and nothing is sent.
    none = {"answer": [200, '{"load": false}']}
    run = 'function () { refresh(); said(captureLights()); run("load.toggle", win); run("load.on", win); }'
    assert _panel(none, run) == [["GET", "/load", None], ["now", False]]
    unnamed = {"own": {"available": True, "on": False, "level": 0}}
    assert _panel(unnamed, "function () { said(lightsName()); }") == [["now", "Light"]]


def test_one_home_assistant_light_alone_can_be_the_gesture_light() -> None:
    lamp = {"gestureLights": ["light.lamp"], "ha": OFFICE["ha"], "own": ONE_LOAD["own"]}
    run = """function () {
        said(captureLights(), lightsLocal, lightsAt(0), lightsName());
        slideLights(0.3); toggleLights();
    }"""
    assert _panel(lamp, run) == [
        ["now", True, False, 0.2, "Lamp"],
        ["light.turn_on", {"brightness_pct": 50}, ["light.lamp"]],
        ["light.turn_off", None, ["light.lamp"]],
    ]  # the panel's own load is not touched


# ---------- a light that cannot be reached, or cannot dim ----------
@pytest.mark.parametrize("state", ["unavailable", "unknown", None])
def test_a_light_that_cannot_be_reached_is_left_out(state: str | None) -> None:
    lamp = {"light.lamp": {"state": state, "attributes": {}}} if state else {}
    gone = {**OFFICE, "ha": lamp}
    assert _panel(gone, "function () { said(captureLights()); slideLights(0.25); }") == [
        ["now", True],
        ["POST", "/load?n=1", {"brightness": 75}],
    ]
    assert _panel(gone, "function () { setLights(false); toggleLights(); }") == [
        ["POST", "/load?n=1", {"on": False}],
        ["POST", "/load?n=1", {"on": False}],
    ]


def test_with_no_light_to_reach_there_is_no_slide() -> None:
    dead = {
        **OFFICE,
        "own": {"available": False, "on": True, "level": 0.5},
        "ha": {"light.lamp": {"state": "unavailable", "attributes": {}}},
    }
    run = "function () { said(captureLights()); slideLights(0.25); }"
    assert _panel(dead, run) == [["now", False]]


def test_without_home_assistant_the_wired_lights_still_work_and_the_tap_says_why_once() -> None:
    lamps = {
        **OFFICE,
        "connected": False,
        "gestureLights": ["light.ceiling", "light.lamp", "light.desk"],
        "ha": {**OFFICE["ha"], "light.desk": {"state": "on", "attributes": {"brightness": 255}}},
    }
    assert _panel(
        lamps, "function () { captureLights(); said(lightsAt(0)); slideLights(0.25); }"
    ) == [
        ["now", 0.5],  # not the lamp's level from before the connection was lost
        ["POST", "/load?n=1", {"brightness": 75}],
    ]
    assert _panel(lamps, "function () { setLights(true); }") == [
        ["POST", "/load?n=1", {"on": True}],
        # One call for both, which Ha.callService answers with its message.
        ["light.turn_on", None, ["light.lamp", "light.desk"]],
    ]


def test_a_light_that_cannot_dim_is_switched_and_only_when_it_has_to_be() -> None:
    plug = {
        "state": "on",
        "attributes": {"supported_color_modes": ["onoff"], "friendly_name": "Lamp"},
    }
    room = {**OFFICE, "ha": {"light.lamp": plug}}
    run = """function () {
        captureLights(); said(lightsAt(0));
        slideLights(-0.3); slideLights(-0.6); slideLights(-0.99);
    }"""
    assert _panel(room, run) == [
        ["now", 0.75],  # the average of 50 % and a light that is on, which counts as fully on
        ["POST", "/load?n=1", {"brightness": 35}],  # the lamp stays on, and is not told so
        ["POST", "/load?n=1", {"brightness": 20}],
        ["POST", "/load?n=1", {"on": False}],  # said once: it is at its end after that
        ["light.turn_off", None, "light.lamp"],  # only at the bottom
    ]
    off = {**room, "ha": {"light.lamp": {**plug, "state": "off"}}}
    assert _panel(
        off, "function () { captureLights(); slideLights(0.01); slideLights(0.05); }"
    ) == [
        ["POST", "/load?n=1", {"brightness": 51}],
        ["POST", "/load?n=1", {"brightness": 53}],
        ["light.turn_on", None, "light.lamp"],
    ]
    # A wired on/off load: the bridge switches it for any level, as it always did.
    switch = {"own": {"available": True, "on": True, "level": 1, "dims": False}}
    assert _panel(
        switch, "function () { captureLights(); slideLights(-0.5); slideLights(-0.99); }"
    ) == [
        ["POST", "/load", {"brightness": 50}],
        ["POST", "/load", {"on": False}],
    ]


# ---------- the settings ----------
@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("LOAD_ENTITIES=light.steps,light.ceiling\n", ["light.steps", "light.ceiling"]),
        (
            'LOAD_ENTITIES="light.steps, light.ceiling"  # the office\n',
            ["light.steps", "light.ceiling"],
        ),
        ("LOAD_ENTITIES=,light.ceiling\n", ["", "light.ceiling"]),  # the first gang is skipped
        (
            "LOAD_ENTITIES=switch.fan,light.ceiling,Light.X,light.a b\n",
            ["", "light.ceiling", "", ""],
        ),
        ("LOAD_ENTITIES=light.a\nLOAD_ENTITIES=light.b\n", ["light.b"]),  # the last line counts
        ("LOAD_ENTITIES=\nROOM_SPEAKERS=light.not_this\n", [""]),
        ("LOAD_ENTITY=light.ceiling\n#LOAD_ENTITIES=light.a\n", [""]),
    ],
)
def test_load_entities_is_read_in_gang_order(text: str, found: list[str]) -> None:
    run = f'function () {{ said(_lights(_last({json.dumps(text)}, "LOAD_ENTITIES"), true)); }}'
    assert _panel({}, run) == [["now", found]]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("GESTURE_LIGHTS=light.ceiling,light.lamp\n", ["light.ceiling", "light.lamp"]),
        (
            "GESTURE_LIGHTS='light.lamp,light.lamp,,switch.fan, light.desk'\n",
            ["light.lamp", "light.desk"],
        ),
        ('GESTURE_LIGHTS=""\n', []),
        ("GESTURE_2_TAP=load.toggle\n", []),
    ],
)
def test_gesture_lights_is_a_list_of_lights_each_once(text: str, found: list[str]) -> None:
    run = f'function () {{ said(_lights(_last({json.dumps(text)}, "GESTURE_LIGHTS"))); }}'
    assert _panel({}, run) == [["now", found]]


STEPS_AND_CEILING = "LOAD_ENTITIES=light.steps,light.ceiling\n"


@pytest.mark.parametrize(
    ("kiosk", "overrides", "targets"),
    [
        ("", "", [""]),  # the panel's own load, which has no name here
        (STEPS_AND_CEILING, "", ["light.steps", "light.ceiling"]),
        ("GESTURE_LIGHTS=light.lamp\n", "", ["light.lamp"]),
        ("GESTURE_LIGHTS=light.lamp\n", 'GESTURE_LIGHTS="light.desk"\n', ["light.desk"]),
        # Emptied in Home Assistant is a choice too: not what kiosk.env says.
        (
            STEPS_AND_CEILING + "GESTURE_LIGHTS=light.lamp\n",
            'GESTURE_LIGHTS=""\n',
            ["light.steps", "light.ceiling"],
        ),
        (
            "GESTURE_LIGHTS=" + ",".join(f"light.l{n}" for n in range(12)),
            "",
            [f"light.l{n}" for n in range(8)],
        ),
    ],
)
def test_home_assistants_choice_wins_and_no_more_than_eight_lights_are_taken(
    kiosk: str, overrides: str, targets: list[str]
) -> None:
    run = "function () { start(); calls.length = 0; said(gestureTargets, gestureLights.every((e) => asked.includes(e))); }"
    files = {"kiosk.env": kiosk, "overrides.env": overrides}
    assert _panel(files, run) == [["now", targets, True]]  # and asked for, on a dashboard or not


def test_without_load_entity_the_first_load_in_the_list_is_the_panels_own() -> None:
    run = "function () { start(); said(loadEntity, ownN, others); }"
    assert _panel({"kiosk.env": "LOAD_ENTITIES=,light.steps,light.ceiling\n"}, run) == [
        ["GET", "/load?n=1", None],
        ["GET", "/load?n=2", None],
        ["now", "light.steps", 1, ["light.ceiling"]],
    ]
    named = STEPS_AND_CEILING + "LOAD_ENTITY=light.ceiling\n"
    assert _panel({"kiosk.env": named}, run)[-1] == ["now", "light.ceiling", 1, ["light.steps"]]
    assert _panel({"kiosk.env": ""}, run) == [["GET", "/load", None], ["now", "", -1, []]]


# ---------- the gesture itself (main.qml) ----------
GESTURE = r"""
let code = "";
for (const name of ["update", "push", "finish"])       // the three functions of the gesture item
    code += "function " + name + "() " + block(new RegExp("^        function " + name + "\\(\\) \\{", "m")) + "\n";
let clock = 1000;
Date.now = () => clock;
const timer = () => ({ restart: () => {}, stop: () => {} });
const reset = { on: false, restart() { this.on = true; }, stop() { this.on = false; } };   // ends Panel.multi
const idleHome = timer(), send = timer(), toastTimer = timer();
const Qt = { point: (x, y) => ({ x, y }) }, Theme = { u: 1 }, win = {}, gest = { height: 1000 };
const Panel = {
    gestures: cfg.gestures || { GESTURE_2_TAP: "load.toggle" }, multi: false, speakers: [],
    captureLights: () => { calls.push("capture"); return cfg.reached !== false; },
    lightsAt: (by) => 0.5 + by,
    lightsLocal: cfg.local !== false,
    lightsName: () => "Lights",
    slideLights: (by) => calls.push(["by", Math.round(by * 1000) / 1000]),
    report: (key) => calls.push(["report", key]),
    run: (action) => { calls.push(["run", action]); return true; },
};
const handlers = [0, 1, 2, 3, 4].map(() => ({ active: false, point: { position: { x: 0, y: 0 } } }));
let fingers = 0, maxFingers = 0, start, cur, curBefore, end, t0 = 0, tCount = 0, ended = false;
let sliding = "", slideStart = 0, slideBy = 0, slideValue = 0, sent = -1, toast = "";
const dimGesture = eval(/readonly property bool dimGesture: (.*)$/m.exec(src)[1]), volumeGesture = false;
const interval = () => eval(/Timer \{ id: send; interval: (.*?);/.exec(src)[1].replace(/gest\./g, ""));
function down(i, x, y) { handlers[i].active = true; handlers[i].point.position = { x, y }; update(); }
function move(dy) { for (const h of handlers) if (h.active) { h.point.position.y -= dy; update(); } }
function up() { for (const h of handlers) if (h.active) { h.active = false; update(); } }
function wait(ms) { clock += ms; }
"""


def _gesture(run: str, **cfg: Any) -> Any:
    return _qml("main.qml", GESTURE, cfg, run)


SLIDE = """function () {
    down(0, 100, 400); down(1, 200, 400); wait(200);
    move(40);                                     // far enough to be a slide: it begins here
    calls.push([sliding, slideValue, Panel.multi, interval()]);
    move(55); if (sliding) push();                // its timer runs only in a slide. 55 of the 550 the whole range takes
    move(110); up();
    calls.push([sliding, Math.round(slideValue * 100)]);
}"""


def test_two_fingers_up_dim_the_chosen_lights_together_from_where_they_were() -> None:
    assert _gesture(SLIDE) == [
        "capture",  # once, when the slide begins
        ["dim", 0.5, True, 150],
        ["by", 0.1],
        ["by", 0.3],  # where the fingers were lifted
        ["", 80],
    ]


def test_lights_that_go_through_home_assistant_are_sent_less_often() -> None:
    assert _gesture(SLIDE, local=False)[1] == ["dim", 0.5, True, 300]


def test_with_no_light_to_reach_two_fingers_up_are_a_swipe() -> None:
    said = [call for call in _gesture(SLIDE, reached=False) if call != "capture"]
    assert said == [
        ["", 0, True, 150],
        ["report", "GESTURE_2_SWIPE_UP"],  # still told to Home Assistant, for its automations
        ["", 0],
    ]


def test_a_swipe_that_is_set_to_something_else_replaces_the_dimming() -> None:
    own = {"GESTURE_2_TAP": "load.toggle", "GESTURE_2_SWIPE_UP": "scene.turn_on:scene.bright"}
    assert _gesture(SLIDE, gestures=own) == [
        ["", 0, True, 150],
        ["report", "GESTURE_2_SWIPE_UP"],
        ["run", "scene.turn_on:scene.bright"],
        ["", 0],
    ]  # the lights are not even asked for


def test_a_two_finger_tap_switches_the_chosen_lights_and_names_them() -> None:
    run = (
        "function () { down(0, 100, 400); down(1, 200, 400); wait(100); up(); calls.push(toast); }"
    )
    assert _gesture(run) == [["report", "GESTURE_2_TAP"], ["run", "load.toggle"], "Lights"]


def test_the_tiles_take_taps_again_after_a_two_finger_gesture() -> None:
    """Qt reports each finger once more after it is lifted. That report is not a new gesture."""
    run = """function () {
        down(0, 100, 400); down(1, 200, 400); calls.push([Panel.multi, reset.on]);
        wait(100); up(); update(); update();
        calls.push(reset.on);
    }"""
    first, *_, last = _gesture(run)
    assert first == [True, False]  # with two fingers down the tiles stay out of it
    assert last is True  # the timer that lets them back in still runs
