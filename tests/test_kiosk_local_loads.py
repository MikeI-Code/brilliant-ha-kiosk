"""Every wired load of a panel is reached the same way from the screen: /load, or /load?n=<gang>.

Plain pytest: the bridge is loaded with a stub bus, the QML is only read (no QML engine here).
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_bridge_bus import bridge  # noqa: F401  (fixture)

NATIVE = Path(__file__).resolve().parent.parent / "native"


class _Control:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any, str]] = []

    def state(self, load: str) -> dict[str, Any]:
        self.calls.append(("state", None, load))
        return {"on": True, "load": load}

    def apply(self, req: dict[str, Any], load: str) -> dict[str, Any]:
        self.calls.append(("apply", req, load))
        return {"on": False, "load": load}


def _ask(mod: types.ModuleType, method: str, path: str, body: bytes = b"") -> tuple[int, Any]:
    handler = mod.Handler.__new__(mod.Handler)
    handler.path = path
    handler.headers = {"Content-Length": str(len(body))}
    handler.rfile = io.BytesIO(body)
    seen: list[tuple[int, Any]] = []
    handler._reply = lambda code, obj: seen.append((code, obj))
    getattr(handler, f"do_{method}")()
    return seen[-1]


@pytest.mark.parametrize(
    ("path", "load"),
    [
        ("/load", "gangbox_peripheral_0"),
        ("/load?n=0", "gangbox_peripheral_0"),
        ("/load?n=1", "gangbox_peripheral_1"),
        ("/load?n=03", "gangbox_peripheral_3"),
    ],
)
def test_a_load_is_read_and_switched_by_its_gang_number(
    bridge: types.ModuleType,  # noqa: F811
    path: str,
    load: str,
) -> None:
    bridge.control = control = _Control()
    assert _ask(bridge, "GET", path) == (200, {"on": True, "load": load})
    assert _ask(bridge, "POST", path, json.dumps({"toggle": True}).encode())[1]["load"] == load
    assert control.calls == [("state", None, load), ("apply", {"toggle": True}, load)]


@pytest.mark.parametrize(
    "path",
    ["/load?n=", "/load?n=-1", "/load?n=100", "/load?n=1&x=2", "/load?m=1", "/loads", "/load/"],
)
def test_anything_else_is_not_a_load(bridge: types.ModuleType, path: str) -> None:  # noqa: F811
    bridge.control = control = _Control()
    assert bridge.load_of(path) is None
    assert _ask(bridge, "GET", path)[0] == 404
    assert _ask(bridge, "POST", path, b"{}")[0] == 404
    assert control.calls == []


def test_a_load_that_cannot_be_reached_is_said_not_raised(bridge: types.ModuleType) -> None:  # noqa: F811
    def state(load: str) -> Any:
        raise KeyError(load)

    bridge.control = types.SimpleNamespace(state=state)
    assert _ask(bridge, "GET", "/load?n=7")[0] == 503


# ---------------------------------------------------------------- the gesture lights

GESTURE_HARNESS = r"""
const fs = require("fs");
const [qml, given] = process.argv.slice(-2);
const src = fs.readFileSync(qml, "utf8");
const want = ["loadOf", "gestureTargets", "_targetLevel", "_targetSet", "lightsLevel", "captureLights",
              "setLightsDelta", "setLights", "toggleLights", "setLoad", "toggle", "setLevel", "_req"];
let body = "";
for (const name of want) {
    const m = new RegExp("^    function " + name + "\\(([^)]*)\\) \\{", "m").exec(src);
    let i = m.index + m[0].length, depth = 1;
    while (depth > 0) { const c = src[i++]; if (c === "{") depth++; else if (c === "}") depth--; }
    body += "function " + name + "(" + m[1] + ") {" + src.slice(m.index + m[0].length, i) + "\n";
}
const cfg = JSON.parse(given);
const calls = [];
let { loadEntities, loadEntity, ownN, gestureLights, states } = cfg;
let _dimStart = {}, available = false, on = false, level = 0, name = "";
const bridge = "/load";
const changed = () => {};
const Ha = { get: (e) => cfg.ha[e], callService: (d, s, data, e) => calls.push([d + "." + s, data, e]) };
const said = (...what) => calls.push(["now", ...what]);
class XMLHttpRequest {
    open(method, url) { this.what = [method, url]; }
    send(body) {
        calls.push([...this.what, body && JSON.parse(body)]);
        if (!cfg.answer) return;
        this.readyState = 1; this.onreadystatechange();
        [this.status, this.responseText] = cfg.answer;
        this.readyState = XMLHttpRequest.DONE; this.onreadystatechange();
    }
}
XMLHttpRequest.DONE = 4;
eval(body + "\n(" + cfg.run + ")()");
console.log(JSON.stringify(calls));
"""

OFFICE_UI = {
    "loadEntities": ["light.steps", "light.ceiling"],
    "loadEntity": "light.ceiling",
    "ownN": 1,
    "gestureLights": ["light.ceiling", "light.lamp"],
    "states": {
        "0": {"available": True, "on": True, "level": 1},
        "1": {"available": True, "on": True, "level": 0.5},
    },
    "ha": {"light.lamp": {"state": "on", "attributes": {"brightness": 51}}},
}


def _gesture(cfg: dict[str, Any], run: str) -> Any:
    node = shutil.which("node")
    if not node:
        assert not os.environ.get("CI"), "no node: the panel's own JavaScript would go untested"
        pytest.skip("node is not installed: the QML's JavaScript is not run")
    done = subprocess.run(  # noqa: S603
        [node, "-e", GESTURE_HARNESS, str(NATIVE / "Panel.qml"), json.dumps({**cfg, "run": run})],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)


def test_a_tile_switches_and_dims_the_load_it_shows() -> None:
    """Dimmed to nothing is off: a dimmer sent 0 % would stay on at its lowest level."""
    run = "function () { toggle(1); setLevel(0.4, 1); setLevel(0, 1); setLevel(0.019, 0); }"
    assert _gesture(OFFICE_UI, run) == [
        ["POST", "/load?n=1", {"toggle": True}],
        ["POST", "/load?n=1", {"brightness": 40}],
        ["POST", "/load?n=1", {"on": False}],
        ["POST", "/load?n=0", {"on": False}],
    ]
    tile = (NATIVE / "LightTile.qml").read_text(encoding="utf-8")
    calls = re.findall(r"Panel\.(?:toggle|setLevel)\([^)]*\)", tile)
    assert calls
    assert all("loadN)" in call for call in calls), calls  # never left out: that is ownN's load


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        ([200, '{"on": true, "brightness": 30, "name": "Steps"}'], [True, True, 0.3, "Steps"]),
        ([200, '{"on": false, "brightness": 30}'], [True, False, 0, ""]),
        ([503, ""], [False, True, 0.5, ""]),  # the bridge cannot reach it: as it was, greyed out
        ([0, ""], [False, True, 0.5, ""]),  # the bridge itself is away
        ([404, ""], [True, True, 0.5, ""]),  # not a load: nothing is known about it
    ],
)
def test_the_answer_is_what_the_tile_shows(answer: list[Any], shown: list[Any]) -> None:
    run = "function () { toggle(1); var s = states[1]; said(s.available, s.on, s.level, s.name || ''); }"
    sent, now = _gesture({**OFFICE_UI, "answer": answer}, run)
    assert sent == ["POST", "/load?n=1", {"toggle": True}]
    assert now == ["now", *shown]


def test_the_dim_gesture_moves_every_listed_light_by_the_same_amount() -> None:
    calls = _gesture(OFFICE_UI, "function () { captureLights(); setLightsDelta(0.25); }")
    assert calls == [
        [
            "POST",
            "/load?n=1",
            {"brightness": 75},
        ],  # the ceiling: this panel's own load, by its gang, locally
        ["light.turn_on", {"brightness_pct": 45}, "light.lamp"],  # the lamp, through Home Assistant
    ]  # and the back steps light, which is not listed, is left alone


def test_a_light_dimmed_to_nothing_is_switched_off_and_none_goes_past_full() -> None:
    assert _gesture(OFFICE_UI, "function () { captureLights(); setLightsDelta(-0.3); }") == [
        ["POST", "/load?n=1", {"brightness": 20}],
        ["light.turn_off", None, "light.lamp"],
    ]
    assert _gesture(OFFICE_UI, "function () { captureLights(); setLightsDelta(0.9); }") == [
        ["POST", "/load?n=1", {"brightness": 100}],
        ["light.turn_on", {"brightness_pct": 100}, "light.lamp"],
    ]


def test_the_tap_switches_all_of_them_off_when_any_is_on_and_on_when_none_is() -> None:
    assert _gesture(OFFICE_UI, "toggleLights") == [
        ["POST", "/load?n=1", {"on": False}],
        ["light.turn_off", None, "light.lamp"],
    ]
    dark = {
        **OFFICE_UI,
        "states": {"1": {"available": True, "on": False, "level": 0}},
        "ha": {"light.lamp": {"state": "off", "attributes": {}}},
    }
    assert _gesture(dark, "toggleLights") == [
        ["POST", "/load?n=1", {"on": True}],
        ["light.turn_on", None, "light.lamp"],
    ]


def test_with_no_list_the_gestures_are_about_every_load_of_the_panel() -> None:
    every = {**OFFICE_UI, "gestureLights": []}
    assert _gesture(every, "function () { captureLights(); setLightsDelta(-0.25); }") == [
        ["POST", "/load?n=0", {"brightness": 75}],
        ["POST", "/load?n=1", {"brightness": 25}],
    ]


def test_a_one_load_panel_with_nothing_set_is_as_it_was() -> None:
    old = {
        "loadEntities": [],
        "loadEntity": "",
        "ownN": -1,
        "gestureLights": [],
        "states": {"-1": {"available": True, "on": True, "level": 0.4}},
        "ha": {},
    }
    assert _gesture(old, "function () { captureLights(); setLightsDelta(0.1); }") == [
        ["POST", "/load", {"brightness": 50}]
    ]
    assert _gesture(old, "toggleLights") == [
        ["POST", "/load", {"toggle": True}]
    ]  # as the load is now


def test_a_light_that_cannot_be_reached_is_left_out_of_the_gesture() -> None:
    gone = {**OFFICE_UI, "ha": {"light.lamp": {"state": "unavailable", "attributes": {}}}}
    assert _gesture(gone, "function () { captureLights(); setLightsDelta(0.25); }") == [
        ["POST", "/load?n=1", {"brightness": 75}]
    ]


def test_the_dim_gesture_asks_for_the_lights_when_it_begins() -> None:
    """A property was worked out once, before Home Assistant's states had come, and never again."""
    main = (NATIVE / "main.qml").read_text(encoding="utf-8")
    assert "maxFingers === 2 && dimGesture && Panel.lightsReady()" in main
    assert "function lightsReady() {" in (NATIVE / "Panel.qml").read_text(encoding="utf-8")
