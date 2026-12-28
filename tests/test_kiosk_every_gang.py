"""Multi-gang panels: a Home Assistant light for every switchable load, and slider strip 4.

The gangs are those of a real three-gang panel (issue #31) plus a fourth, plain dimmer.
"""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import load_bridge  # noqa: F401  (fixture)
from tests.test_kiosk_discovery_withdraw import NODE, _kiosk_mqtt
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent
BASE = f"brilliant_kiosk/{NODE}"
DIMMER = {
    "on": "0",
    "intensity": "1000",
    "max_intensity_value": "1000",
    "dimmable": "1",
    "power": "0",
}


def _gangs() -> dict[str, dict[str, str]]:
    return {
        "gangbox_peripheral_0": {"display_name": "Breezeway", "on": "0", "power": "0"},
        "gangbox_peripheral_1": {"display_name": "Hallway", "multi_way": "1", **DIMMER},
        "gangbox_peripheral_2": {"display_name": "Hue exterior", "power": "43"},  # always-on
        "gangbox_peripheral_3": {"display_name": "Porch", **DIMMER, "on": "1", "intensity": "250"},
    }


class Control:
    """The bridge's LoadControl as the MQTT link sees it; records commands."""

    def __init__(self, gangs: dict[str, dict[str, str]]) -> None:
        self.gangs = gangs
        self.broken: set[str] = set()
        self.applied: list[tuple[dict[str, Any], str]] = []

    def peripherals(self) -> list[str]:
        return list(self.gangs)

    def variables(self, peripheral: str = "gangbox_peripheral_0") -> dict[str, str]:
        if peripheral in self.broken:
            raise RuntimeError("bus error")
        if peripheral == "faceplate_peripheral":
            return {"movement_detected": "1"}
        return dict(self.gangs[peripheral])

    def apply(self, req: dict[str, Any], peripheral: str = "gangbox_peripheral_0") -> None:
        self.applied.append((req, peripheral))


@pytest.fixture
def kiosk(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    def make(gangs: dict[str, dict[str, str]], env: dict[str, str] | None = None) -> Any:
        k = _kiosk_mqtt(mqtt_mod, tmp_path, env or {})
        k.control = Control(gangs)
        k.extra, k.motion_until = {}, 0.0
        k.c.is_connected = lambda: True
        monkeypatch.setattr(k, "_poll_display", lambda: None)
        monkeypatch.setattr(k, "_poll_diagnostics", lambda: None)
        return k

    return make


def _lights(k: Any) -> dict[str, dict[str, Any] | None]:
    """The light configs Home Assistant is left with, by key (None = withdrawn)."""
    prefix = f"homeassistant/light/{NODE}/"
    return {
        t[len(prefix) : -len("/config")]: json.loads(p) if p else None
        for t, p, _ in k.c.published
        if t.startswith(prefix)
    }


def _state(k: Any, key: str) -> Any:
    states = [p for t, p, _ in k.c.published if t == f"{BASE}/{key}/state"]
    return json.loads(states[-1]) if states else None


def _command(k: Any, key: str, payload: dict[str, Any]) -> None:
    msg = types.SimpleNamespace(
        topic=f"{BASE}/{key}/set", payload=json.dumps(payload).encode(), retain=False
    )
    k._on_message(None, None, msg)


def test_every_switchable_load_gets_a_light(kiosk: Any) -> None:
    k = kiosk(_gangs())
    k.publish_discovery()
    lights = _lights(k)
    assert {key: c and c["name"] for key, c in lights.items()} == {
        "load": "Wired light",
        "load_1": "Wired light 2",
        "load_2": None,
        "load_3": "Wired light 4",
    }
    assert [key for key, c in lights.items() if c and "brightness" in c] == ["load_1", "load_3"]
    ids = [c["unique_id"] for c in lights.values() if c]
    assert len(set(ids)) == 3


def test_states_and_motion_without_a_switchable_first_load(kiosk: Any) -> None:
    gangs = _gangs()
    gangs["gangbox_peripheral_0"].pop("on")
    k = kiosk(gangs)
    k.publish_discovery()
    k._poll()
    assert _lights(k)["load"] is None
    assert _state(k, "load") is None
    assert _state(k, "load_1") == {"state": "OFF", "brightness": 100}
    assert _state(k, "load_2") is None
    assert _state(k, "load_3") == {"state": "ON", "brightness": 25}
    assert (f"{BASE}/motion", "ON", True) in k.c.published


def test_a_command_reaches_its_own_gang_only(kiosk: Any) -> None:
    k = kiosk(_gangs())
    k.publish_discovery()
    _command(k, "load", {"state": "ON"})
    _command(k, "load_1", {"state": "ON", "brightness": 40})
    _command(k, "load_2", {"state": "OFF"})  # always-on: never switched
    _command(k, "load_7", {"state": "OFF"})  # no such gang
    assert k.control.applied == [
        ({"on": True}, "gangbox_peripheral_0"),
        ({"brightness": 40}, "gangbox_peripheral_1"),
    ]


def test_a_load_that_changes_or_was_unreadable_is_put_right(kiosk: Any) -> None:
    gangs = _gangs()
    k = kiosk(gangs)
    k.control.broken = {"gangbox_peripheral_1"}
    k.publish_discovery()
    k._poll()
    assert "load_1" not in _lights(k)
    assert _state(k, "load_3") is not None  # the others carry on

    k.control.broken = set()
    del gangs["gangbox_peripheral_3"]["on"]  # set to always-on in Brilliant's app
    k._poll()
    lights = _lights(k)
    assert lights["load_1"]
    assert lights["load_3"] is None

    before = sum(t.endswith("/config") for t, _, _ in k.c.published)
    k._poll()
    assert sum(t.endswith("/config") for t, _, _ in k.c.published) == before


def test_a_gang_that_is_gone_is_withdrawn(kiosk: Any) -> None:
    gangs = _gangs()
    k = kiosk(gangs)
    k.publish_discovery()
    del gangs["gangbox_peripheral_3"]
    k.publish_discovery()
    assert _lights(k)["load_3"] is None
    assert _lights(k)["load_1"]


def test_kiosk_mode_leaves_every_load_to_the_other_integration(kiosk: Any) -> None:
    k = kiosk(_gangs(), {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"})
    k.publish_discovery()
    lights = _lights(k)
    assert set(lights) == {"load", "load_1", "load_2", "load_3"}
    assert not any(lights.values())
    _command(k, "load_1", {"state": "ON"})
    assert k.control.applied == []


def test_the_bridge_writes_to_the_requested_gang(load_bridge: Any) -> None:  # noqa: F811
    bridge = load_bridge(_gangs())
    writes: list[tuple[str, dict[str, str]]] = []
    bridge.Bus.set = lambda _bus, name, values: writes.append((name, values))
    bridge.control.apply({"brightness": 40}, "gangbox_peripheral_1")
    bridge.control.apply({"on": True})
    assert writes == [
        ("gangbox_peripheral_1", {"intensity": "400", "on": "1"}),
        ("gangbox_peripheral_0", {"on": "1"}),
    ]


@pytest.fixture
def slider(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.syspath_prepend(str(ROOT / "kiosk"))
    import slider_worker  # type: ignore[import-not-found]

    return slider_worker


def test_strip_four_needs_no_slot_setting(slider: Any) -> None:
    settings = {"SLIDER_TARGET_1": "Hall", "SLIDER_TARGET_4": "Porch"}
    strips = slider.configured_strips(settings)
    assert slider.slot_map_for(settings, strips) == {1: 1, 4: 4}
    assert slider.slot_map_for({"SLIDER_SLOTS": "4,3,2,1"}, strips) == {4: 1, 1: 4}
    assert slider.slot_map_for({"SLIDER_SLOTS": "0,1,2"}, [1, 3]) == {0: 1, 2: 3}


@pytest.mark.parametrize("slots", ["1,2,3", "1,2,3,3", "a,b"])
def test_bad_slot_settings_are_setup_errors(slider: Any, slots: str) -> None:
    with pytest.raises(slider.SetupError):
        slider.slot_map_for({"SLIDER_SLOTS": slots}, [4])


def test_a_load_brilliant_brings_back_is_noticed_without_a_reconnect(kiosk: Any) -> None:
    """Brilliant can drop the peripheral of an always-on load, and bring it back when that changes."""
    gangs = _gangs()
    late = gangs.pop("gangbox_peripheral_1")
    k = kiosk(gangs)
    k.publish_discovery()
    assert _lights(k).get("load_1") is None
    k.c.published.clear()
    k.next_diag = 0
    k._poll()
    assert _lights(k) == {}  # nothing changed: nothing is said again

    k.control.gangs["gangbox_peripheral_1"] = {**late, "on": "1", "intensity": "500"}
    k.next_diag = 0
    k._poll()
    light = _lights(k)["load_1"]
    assert light is not None
    assert light["name"] == "Wired light 2"


def _look(k: Any) -> dict[str, dict[str, Any] | None]:
    """One poll with a look for loads: what it told Home Assistant about lights."""
    k.c.published.clear()
    k.next_diag = 0
    k._poll()
    return _lights(k)


@pytest.mark.parametrize("left", [None, {}], ids=["missing", "no variables yet"])
@pytest.mark.parametrize("gang", ["gangbox_peripheral_0", "gangbox_peripheral_1"])
def test_a_load_that_is_away_for_a_moment_keeps_its_light(
    kiosk: Any, gang: str, left: dict[str, str] | None
) -> None:
    """Three restarts of Brilliant's bus in one run."""
    k = kiosk(_gangs())
    k.publish_discovery()
    for _ in range(3):
        gangs = k.control.gangs
        k.control.gangs = {g: v for g, v in gangs.items() if g != gang}
        if left is not None:
            k.control.gangs[gang] = left
        k.last.pop("motion", None)
        assert _look(k) == {}
        assert k.last.pop("motion") == "ON"  # said in this very poll
        k.control.gangs = gangs
        assert _look(k) == {}


@pytest.mark.parametrize("left", [None, {"power": "43"}], ids=["dropped", "metering only"])
def test_a_first_load_made_always_on_loses_its_light_and_comes_back(
    kiosk: Any, left: dict[str, str] | None
) -> None:
    k = kiosk(_gangs())
    k.publish_discovery()
    for _ in range(3):
        gangs = k.control.gangs
        k.control.gangs = {g: v for g, v in gangs.items() if g != "gangbox_peripheral_0"}
        if left is not None:
            k.control.gangs["gangbox_peripheral_0"] = left
        assert _look(k) == {}
        assert _look(k)["load"] is None
        k.control.gangs = gangs
        assert _look(k)["load"] is not None


def test_two_loads_away_one_after_the_other_both_keep_their_light(kiosk: Any) -> None:
    k = kiosk(_gangs())
    k.publish_discovery()
    gangs = k.control.gangs
    for _ in range(3):
        for away in ("gangbox_peripheral_1", "gangbox_peripheral_3", "gangbox_peripheral_0"):
            k.control.gangs = {g: v for g, v in gangs.items() if g != away}
            assert _look(k) == {}
        k.control.gangs = gangs
        assert _look(k) == {}


def test_a_load_that_is_really_gone_goes_while_another_is_only_away(kiosk: Any) -> None:
    k = kiosk(_gangs())
    k.publish_discovery()
    gangs = k.control.gangs
    left = {g: v for g, v in gangs.items() if g != "gangbox_peripheral_1"}
    k.control.gangs = left
    assert _look(k) == {}
    k.control.gangs = {g: v for g, v in left.items() if g != "gangbox_peripheral_3"}
    lights = _look(k)
    assert lights["load_1"] is None
    assert lights.get("load_3", "kept") is not None


def test_loads_that_come_after_an_empty_first_look_get_their_lights(kiosk: Any) -> None:
    k = kiosk({})
    k.publish_discovery()
    k.control.gangs = _gangs()
    lights = _look(k)
    assert [lights[key] is not None for key in ("load", "load_1", "load_3")] == [True] * 3
    assert _look(k) == {}


@pytest.mark.parametrize("load", [{"on": "0", "power": "0"}, {"power": "43"}, DIMMER])
def test_no_light_is_offered_before_the_load_was_read(kiosk: Any, load: dict[str, str]) -> None:
    for _ in range(3):
        k = kiosk({**_gangs(), "gangbox_peripheral_0": {}})
        k.publish_discovery()
        assert _lights(k)["load"] is None
        k.control.gangs["gangbox_peripheral_0"] = load
        light = _look(k).get("load")
        assert (light is not None) == ("on" in load)
        assert light is None or light.get("brightness", False) == ("intensity" in load)
