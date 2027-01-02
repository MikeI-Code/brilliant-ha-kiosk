"""An on/off load: `on` but no `intensity` variable (issue #31).

The bridge must start at once and switch it, and HA must get a light without brightness.
"""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import Control, load_bridge  # noqa: F401  (fixture)
from tests.test_kiosk_discovery_withdraw import NODE, _kiosk_mqtt
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)

LOAD = "gangbox_peripheral_0"
ON_OFF = {"display_name": "Hallway", "on": "1", "power": "120"}
DIMMER = {**ON_OFF, "intensity": "500", "max_intensity_value": "1000", "dimmable": "1"}


def _control(load_bridge: Any, gang: dict[str, str]) -> tuple[Any, list[dict[str, str]]]:  # noqa: F811
    """The bridge's LoadControl on a fake bus that records and applies writes."""
    bridge = load_bridge({LOAD: gang})
    writes: list[dict[str, str]] = []

    def write(_bus: Any, _name: str, values: dict[str, str]) -> None:
        assert set(values) <= set(gang), "wrote a variable the load does not have"
        writes.append(dict(values))
        gang.update(values)

    bridge.Bus.set = write
    return bridge.control, writes


@pytest.mark.parametrize(("on", "brightness"), [("1", 100), ("0", 0)])
def test_state_without_intensity(load_bridge: Any, on: str, brightness: int) -> None:  # noqa: F811
    control, _ = _control(load_bridge, {**ON_OFF, "on": on})
    assert control.has_load()
    state = control.state()
    assert state["on"] is (on == "1")
    assert state["brightness"] == brightness
    assert state["dimmable"] is False


@pytest.mark.parametrize(
    ("start", "request_", "written"),
    [
        ("0", {"brightness": 40}, {"on": "1"}),
        ("0", {"step": 10}, {"on": "1"}),
        ("1", {"brightness": 0}, {"on": "0"}),
        ("1", {"toggle": True}, {"on": "0"}),
    ],
)
def test_apply_never_writes_intensity(
    load_bridge: Any,  # noqa: F811
    start: str,
    request_: dict[str, Any],
    written: dict[str, str],
) -> None:
    control, writes = _control(load_bridge, {**ON_OFF, "on": start})
    control.apply(request_)
    assert writes == [written]


def test_a_dimmer_still_dims(load_bridge: Any) -> None:  # noqa: F811
    control, writes = _control(load_bridge, dict(DIMMER))
    assert control.apply({"brightness": 40})["brightness"] == 40
    assert writes == [{"intensity": "400", "on": "1"}]


@pytest.mark.parametrize(
    "gang", [ON_OFF, {**DIMMER, "intensity": "?"}], ids=["on-off", "unreadable"]
)
def test_main_reaches_the_server_without_waiting(
    load_bridge: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    gang: dict[str, str],
) -> None:
    bridge = load_bridge({LOAD: dict(gang)})
    served: list[bool] = []

    class Server:
        def __init__(self, *_: Any) -> None:
            pass

        def serve_forever(self) -> None:
            served.append(True)

    def no_wait(_seconds: float) -> None:
        pytest.fail("the bridge waited for a bus that had already answered")

    monkeypatch.setattr(bridge, "ThreadingHTTPServer", Server)
    monkeypatch.setattr(
        bridge,
        "threading",
        types.SimpleNamespace(Thread=lambda **_: types.SimpleNamespace(start=lambda: None)),
    )
    monkeypatch.setattr(bridge, "time", types.SimpleNamespace(sleep=no_wait))
    monkeypatch.setattr(
        bridge, "SecurityAccess", lambda: types.SimpleNamespace(mode="off", devices=set())
    )
    monkeypatch.setattr(bridge, "start_mqtt", lambda: None)
    monkeypatch.setattr(bridge, "start_photo_sync", lambda: None)
    bridge.main()
    assert served == [True]


@pytest.mark.parametrize(
    ("gang", "dims"), [(ON_OFF, False), (DIMMER, True)], ids=["on-off", "dimmer"]
)
def test_mqtt_light_offers_brightness_only_for_a_dimmer(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    gang: dict[str, str],
    dims: bool,
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    k.control = Control({LOAD: gang})
    k.publish_discovery()
    configs = [
        json.loads(p) for t, p, _ in k.c.published if t == f"homeassistant/light/{NODE}/load/config"
    ]
    assert len(configs) == 1
    assert ("brightness" in configs[0]) is dims

    published: dict[str, str] = {}
    monkeypatch.setattr(k, "_pub", published.__setitem__)
    monkeypatch.setattr(k, "_poll_display", lambda: None)
    monkeypatch.setattr(k, "_poll_diagnostics", lambda: None)
    monkeypatch.setattr(k.c, "is_connected", lambda: True, raising=False)
    k.next_diag = k.motion_until = 0
    k._poll()
    expected = {"state": "ON", "brightness": 50} if dims else {"state": "ON"}
    assert json.loads(published["load/state"]) == expected


@pytest.mark.parametrize("bad", ["x", "", "-1", "1.5"])
def test_a_wrong_number_in_the_settings_does_not_stop_the_updates(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad: str,
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {"DIAG_SECS": bad, "MOTION_CLEAR_SECS": bad})
    k.control = Control({LOAD: DIMMER, "faceplate_peripheral": {"movement_detected": "1"}})
    looked: list[str] = []
    published: dict[str, str] = {}
    monkeypatch.setattr(k, "_pub", published.__setitem__)
    monkeypatch.setattr(k, "_poll_display", lambda: looked.append("display"))
    monkeypatch.setattr(k, "_poll_diagnostics", lambda: looked.append("diagnostics"))
    monkeypatch.setattr(k.c, "is_connected", lambda: True, raising=False)
    for _ in range(3):
        k.next_diag = k.motion_until = 0
        k._poll()
        assert published.pop("motion") == "ON"
    assert looked == ["diagnostics", "display"] * 3


@pytest.mark.parametrize(
    ("gang", "brightness", "written"),
    [
        ({"intensity": "50", "max_intensity_value": "1000"}, 5, "400"),
        ({"intensity": "50"}, 50, "40"),
        ({"intensity": "500"}, 50, "400"),
        ({"intensity": "50", "max_intensity_value": "100"}, 50, "40"),
    ],
    ids=["0-1000", "no maximum", "no maximum, above 100", "0-100"],
)
def test_level_scale(
    load_bridge: Any,  # noqa: F811
    gang: dict[str, str],
    brightness: int,
    written: str,
) -> None:
    control, writes = _control(load_bridge, {**ON_OFF, **gang})
    assert control.state()["brightness"] == brightness
    control.apply({"brightness": 40})
    assert writes == [{"intensity": written, "on": "1"}]
