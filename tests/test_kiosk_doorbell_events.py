"""Which Home Assistant events open the doorbell pop-up."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from tests.test_kiosk_hardening import ROOT, _functions, _node

REAL = "event.front_door_ding"
PANEL = "event.bedroom_panel_ring_doorbell"
CAMERAS = ["camera.front_door_live_view", "camera.bedroom_panel_ring", "camera.hall"]


def _opened(
    manual: dict[str, str], motion: bool = False, real: str = REAL, answer: Any = None
) -> Any:
    """Three rounds in one run, each with a new press, passed on by a panel right after it."""
    qml = (ROOT / "native" / "Doorbell.qml").read_text(encoding="utf-8")
    handler = re.search(r"^ {8}function onEntityUpdated\(.*?^ {8}}$", qml, re.MULTILINE | re.DOTALL)
    assert handler
    return _node(f"""
      var manual = {json.dumps(manual)}, motion = {json.dumps(motion)}, opened = [], logged = [];
      var states = {{}}, Ha = {{ get: function (id) {{ return states[id] || null; }},
        send: function (m, cb) {{ logged.push(m.type + " " + m.entity_id); cb({json.dumps(answer)}); }} }};
      var active = false, camera = "", open = function (cam) {{ opened.push(cam); }};
      {json.dumps(CAMERAS)}.forEach(function (c) {{ states[c] = {{ state: "idle", attributes: {{}} }}; }});
      var Qt = {{ formatTime: function () {{ return "now"; }} }};
      console.log = function (m) {{ logged.push(m); }};
      {_functions("Doorbell.qml", "cameraFor", "kindOf", "niceName", "rang")}
      {handler[0]}
      var db = {{ enabled_: true, active: false, camera: "", lastSeen: {{}}, sensors: {{}}, kindOf: kindOf,
                 cameraFor: cameraFor, niceName: niceName, rang: rang }};
      function event(id, cls, at, more) {{
        states[id] = {{ state: new Date(at).toISOString(),
                       attributes: Object.assign({{ device_class: cls }}, more) }};
        onEntityUpdated(id); onEntityUpdated(id);
      }}
      for (var i = 0; i < 3; i++) {{
        var at = Date.now() - 30000 + i * 1000;
        event("{real}", "doorbell", at, {{ event_type: "ring" }});
        event("event.front_door_motion", "motion", at, {{ event_type: "motion" }});
        event("{PANEL}", "doorbell", at + 500, {{ event_type: "press", doorbell: "Front Door" }});
      }}
      process.stdout.write(JSON.stringify([opened, logged]));
    """)


@pytest.mark.parametrize("motion", [False, True])
def test_a_press_passed_on_by_another_panel_is_no_second_doorbell(motion: bool) -> None:
    """Not even when a camera happens to have the name of that panel's event."""
    each = [CAMERAS[0]] * (2 if motion else 1)
    assert _opened({}, motion) == [each * 3, []]


def test_a_panels_event_that_is_paired_with_a_camera_still_opens_it() -> None:
    assert _opened({PANEL: "camera.hall"}) == [[CAMERAS[0], "camera.hall"] * 3, []]


def test_a_doorbell_without_a_camera_of_its_name_asks_the_integration() -> None:
    """UniFi Protect's: its camera is called "... High resolution channel"."""
    unifi, camera = "event.porch_doorbell", "camera.porch_high_resolution_channel"
    asked = f"brilliant_kiosk/camera {unifi}"
    found = {"success": True, "result": {"camera": camera, "speaker": True}}
    assert _opened({}, real=unifi, answer=found) == [[camera] * 3, [asked] * 3]
    none = f"doorbell: no camera for {unifi}"
    for answer in ({"success": False}, {"success": True, "result": {"camera": None}}):
        assert _opened({}, real=unifi, answer=answer) == [[], [asked, none] * 3]
