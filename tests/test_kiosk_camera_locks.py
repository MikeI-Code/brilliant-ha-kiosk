"""Home Assistant locks on the camera pop-up, and the sensors that open it (#36)."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from tests.test_kiosk_hardening import ROOT, _functions, _node

BUTTON = (ROOT / "native" / "EntityLockButton.qml").read_text(encoding="utf-8")
DOORBELL = (ROOT / "native" / "Doorbell.qml").read_text(encoding="utf-8")
GATE, BOX = "lock.gate", "lock.package_box"
SENSOR, CAMERA = "binary_sensor.gate_person", "camera.gate"


# ---------- the settings ----------
def _pattern(setting: str) -> list[str]:
    found = re.search(
        rf'pairsOf\("{setting}", env\("{setting}", ""\), (/.*?/), (/.*?/)\);', DOORBELL
    )
    assert found
    return list(found.groups())


def _pairs(setting: str, text: str) -> Any:
    left, right = _pattern(setting)
    return _node(f"""
      var logged = 0; console.log = function () {{ logged++; }};
      {_functions("Doorbell.qml", "pairsOf")}
      var out = pairsOf("{setting}", {json.dumps(text)}, {left}, {right});
      process.stdout.write(JSON.stringify([out, logged]));
    """)


def test_a_camera_can_have_several_locks() -> None:
    text = f" {CAMERA} = {GATE} + {BOX} , camera.door=lock.door,"
    assert _pairs("CAMERA_LOCKS", text) == [{CAMERA: [GATE, BOX], "camera.door": ["lock.door"]}, 0]
    assert _pairs("CAMERA_LOCKS", "") == [{}, 0]


@pytest.mark.parametrize(
    "bad",
    [
        CAMERA,
        f"{CAMERA}=",
        f"{CAMERA}={GATE}+",
        f"{CAMERA}=switch.gate",
        f"{CAMERA}={GATE}+switch.gate",
        f"{GATE}={CAMERA}",
        f"{CAMERA}={GATE}={BOX}",
        "Gate=Gate lock",
    ],
)
def test_a_pair_that_is_not_a_camera_and_its_locks_is_left_out(bad: str) -> None:
    assert _pairs("CAMERA_LOCKS", f"{bad},camera.door=lock.door") == [
        {"camera.door": ["lock.door"]},
        1,
    ]


def test_a_sensor_is_paired_with_a_camera() -> None:
    assert _pairs("CAMERA_POPUP", f"{SENSOR}={CAMERA}") == [{SENSOR: [CAMERA]}, 0]
    for bad in (f"event.gate_press={CAMERA}", f"{SENSOR}={GATE}", CAMERA):
        assert _pairs("CAMERA_POPUP", bad) == [{}, 1]


# ---------- the sensors ----------
def _sensor(steps: str, pause: int = 120) -> Any:
    """Runs ``steps`` with the pop-up's own code: set(state) reports the sensor, at the time ``t``."""
    handler = re.search(
        r"^ {8}function onEntityUpdated\(.*?^ {8}}$", DOORBELL, re.MULTILINE | re.DOTALL
    )
    closing = re.search(r"^        if \(active\) closedAt\[camera\] = .*$", DOORBELL, re.MULTILINE)
    assert handler and closing
    return _node(f"""
      var t = 1e9, opened = [], states = {{}};
      Date.now = function () {{ return t; }};
      var Ha = {{ get: function (id) {{ return states[id] || null; }} }};
      var Qt = {{ formatTime: function () {{ return "now"; }} }};
      var sensors = {{ "{SENSOR}": "{CAMERA}" }}, sensorWas = {{}}, closedAt = {{}}, pause = {pause};
      var active = false, camera = "";
      states["{CAMERA}"] = {{ state: "idle", attributes: {{ friendly_name: "Gate Live view" }} }};
      function open(cam, title, sub, wake) {{
        {closing[0]}
        active = true; camera = cam; opened.push([cam, title, sub, wake]);
      }}
      function close() {{ {closing[0]} active = false; }}
      {_functions("Doorbell.qml", "rememberSensors", "sensorChanged", "niceName")}
      {handler[0]}
      var db = {{ enabled_: true, sensors: sensors, sensorChanged: sensorChanged }};
      function quiet(s) {{ states["{SENSOR}"] = {{ state: s, attributes: {{ friendly_name: "Gate person" }} }}; }}
      function set(s) {{ quiet(s); onEntityUpdated("{SENSOR}"); }}
      {steps}
      process.stdout.write(JSON.stringify(opened));
    """)


ONE = [CAMERA, "Gate", "Gate person · now", True]


def test_a_sensor_that_turns_on_opens_its_camera_every_time() -> None:
    steps = """for (var i = 0; i < 4; i++) {
      set("off"); set("on"); set("on"); close(); set("off"); t += 121000; }"""
    assert _sensor(steps) == [ONE] * 4


def test_somebody_who_stays_does_not_open_it_again_and_again() -> None:
    steps = """for (var i = 0; i < 3; i++) {
      set("off"); set("on"); t += 45000; close();
      for (var k = 0; k < 5; k++) { t += 20000; set("off"); set("on"); }
      t += 21000; }"""
    assert _sensor(steps) == [ONE] * 3
    assert _sensor('set("off"); set("on"); close(); set("off"); set("on");', pause=0) == [ONE] * 2


def test_a_clock_that_was_set_back_does_not_stop_it() -> None:
    assert _sensor('set("off"); set("on"); close(); t -= 5e8; set("off"); set("on");') == [ONE] * 2


def test_an_open_view_is_never_replaced() -> None:
    steps = """for (var i = 0; i < 3; i++) {
      active = true; camera = "camera.front_door"; set("off"); set("on"); set("off");
      if (camera !== "camera.front_door") throw "replaced"; }"""
    assert _sensor(steps) == []


def test_only_going_from_off_to_on_counts() -> None:
    """Not a sensor that is on when the panel or Home Assistant starts, or comes back."""
    steps = """for (var i = 0; i < 3; i++) {
      quiet("on"); rememberSensors(); set("on");
      set("unavailable"); set("on"); set("unknown"); set("on"); }"""
    assert _sensor(steps) == []
    assert _sensor('set("on");') == []
    assert _sensor('quiet("off"); rememberSensors(); set("on");') == [ONE]


def test_doorbell_0_turns_it_off() -> None:
    assert _sensor('db.enabled_ = false; set("off"); set("on");') == []


def test_the_sensors_are_among_the_first_entities_and_remembered_at_each_connection() -> None:
    assert "Ha.want(JSON.stringify(Object.keys(s)));" in DOORBELL
    assert "function onStatesLoaded() { db.rememberSensors(); }" in DOORBELL


# ---------- the button ----------
def _taps(state: str, steps: str, attributes: dict[str, Any] | None = None) -> Any:
    """Runs ``steps`` against the button's own code. ok()/no() are Home Assistant's answers."""
    derived = re.findall(
        r"readonly property bool (unavailable|moving|locked|needsCode): (.*)$", BUTTON, re.M
    )
    assert len(derived) == 4
    getters = "\n".join(
        f"Object.defineProperty(globalThis, '{name}', {{ get: function () {{ return {code}; }} }});"
        for name, code in ((n, c.split("  //")[0]) for n, c in derived)
    )
    return _node(f"""
      var state_ = {json.dumps(state)}, attrs = {json.dumps(attributes or {})}, entity = "{GATE}";
      var confirm = false, pending = false, note = "", failed = false, callId = -1;
      var unlocking = false, confirmAt = 0, sent = [], next = 10, stayed = 0, connected = true;
      var timer = {{ restart: function () {{}} }};
      var confirmTimer = timer, pendingTimer = timer, noteTimer = timer;
      var used = function () {{ stayed++; }};
      var Ha = {{ callService: function (domain, service, data, id) {{
        if (!connected) return -1;
        sent.push([domain, service, id]); return ++next; }} }};
      console.log = function () {{}};
      {getters}
      {_functions("EntityLockButton.qml", "say", "tap", "act", "refused", "carriedOut", "statusText")}
      function ok() {{ carriedOut(next); }}
      function no() {{ if (callId >= 0 && next === callId) refused(); }}
      {steps}
      process.stdout.write(JSON.stringify({{ sent: sent, text: statusText(), failed: failed,
                                             pending: pending, stayed: stayed }}));
    """)


@pytest.mark.parametrize("state", ["locked", "unknown"])
def test_unlocking_takes_two_separate_taps_every_time(state: str) -> None:
    out = _taps(
        state,
        """for (var i = 0; i < 4; i++) {
             var t = 1e6 * (i + 1);
             tap(t); if (sent.length !== i) throw "one tap unlocked";
             if (statusText() !== "Tap again to unlock") throw statusText();
             tap(t + 200); if (sent.length !== i) throw "a double-tap unlocked";
             tap(t + 900); tap(t + 1500); tap(t + 2500);      // while waiting: nothing
             if (statusText() !== "Unlocking…") throw statusText();
             ok(); if (statusText() !== "Unlocked") throw statusText();
           }""",
    )
    assert out["sent"] == [["lock", "unlock", GATE]] * 4
    assert (out["failed"], out["pending"], out["stayed"]) == (False, False, 20)


def test_locking_takes_one_tap() -> None:
    out = _taps("unlocked", "for (var i = 1; i < 4; i++) { tap(i * 1e6); ok(); }")
    assert out["sent"] == [["lock", "lock", GATE]] * 3
    assert out["text"] == "Locked"


def test_a_refusal_is_shown_and_can_be_tried_again() -> None:
    out = _taps(
        "locked",
        """for (var i = 1; i < 4; i++) { tap(i * 1e6); tap(i * 1e6 + 900); no();
             if (statusText() !== "Couldn't unlock" || !failed) throw statusText(); }""",
    )
    assert len(out["sent"]) == 3
    out = _taps("locked", "connected = false; tap(1e6); tap(1e6 + 900);")
    assert (out["sent"], out["text"], out["pending"]) == ([], "Couldn't unlock", False)


def test_an_answer_to_something_else_is_not_taken_for_this_one() -> None:
    out = _taps(
        "locked", "carriedOut(-1); carriedOut(11); tap(1e6); tap(1e6 + 900); carriedOut(99);"
    )
    assert (out["text"], out["pending"]) == ("Unlocking…", True)


@pytest.mark.parametrize("state", ["unavailable", "locking", "unlocking", "opening"])
def test_a_lock_that_is_away_or_moving_gets_nothing(state: str) -> None:
    assert _taps(state, "for (var i = 1; i < 6; i++) tap(i * 1e6);")["sent"] == []


def test_a_lock_with_a_code_can_only_be_locked() -> None:
    code = {"code_format": "^\\d{4}$"}
    out = _taps("locked", "for (var i = 1; i < 4; i++) { tap(i * 1e6); tap(i * 1e6 + 900); }", code)
    assert (out["sent"], out["text"]) == ([], "Needs a code")
    assert _taps("unlocked", "tap(1e6);", code)["sent"] == [["lock", "lock", GATE]]


def test_the_buttons_need_control_and_wait_for_the_bridge_to_say_so() -> None:
    assert '    visible: !!Panel.security && Panel.security.access === "control"\n' in BUTTON
    assert "    onState_Changed: confirm = false " in BUTTON


def test_home_assistant_reports_each_call_once() -> None:
    ha = (ROOT / "native" / "Ha.qml").read_text(encoding="utf-8")
    lines = re.search(r"^ +var svc = _svc.*?callDone\(m\.id\);$", ha, re.MULTILINE | re.DOTALL)
    assert lines
    out = _node(f"""
      var _svc = {{ 1: {{ call: "lock.lock" }}, 2: {{ call: "lock.unlock" }} }}, _pending = {{}}, seen = [];
      console.log = function () {{}};
      function callDone(id) {{ seen.push(["done", id]); }}
      function callFailed(id, message) {{ seen.push([message, id]); }}
      {_functions("Ha.qml", "_described")}
      function take(m) {{ var cb; {lines[0]} }}
      for (var i = 0; i < 3; i++) {{
        take({{ id: 1, success: true }}); take({{ id: 2, success: false, error: {{ message: "no" }} }});
        take({{ id: 3, success: true }}); }}
      process.stdout.write(JSON.stringify(seen));
    """)
    assert out == [["done", 1], ["Couldn't do that: no", 2]]
