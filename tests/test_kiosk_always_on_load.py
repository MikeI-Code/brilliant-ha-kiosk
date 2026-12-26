"""An always-on (smart bulb) load that keeps its peripheral but has no `on` variable.

Seen on Brilliant OS v26.11.18.1: gangbox_peripheral_0 still exists, with power metering only.
The bridge must not wait for it at start, and HA must not be offered a "Wired light" for it.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_discovery_withdraw import NODE, _kiosk_mqtt
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent

DIMMER = {"display_name": "Hanging", "on": "1", "intensity": "500", "max_intensity_value": "1000"}
ALWAYS_ON = {"display_name": "Kitchen", "power": "665", "temperature": "47"}


def _variable(value: str) -> Any:
    return types.SimpleNamespace(value=value, timestamp=1, externally_settable=True)


def _fake_bus(gangs: dict[str, dict[str, str]]) -> type:
    class FakeBus:
        device_id = "panel"

        def __init__(self, name: str = "") -> None:
            self.name = name

        def device(self) -> Any:
            return types.SimpleNamespace(peripherals=dict.fromkeys(gangs))

        def peripheral(self, name: str) -> Any:
            if name not in gangs:
                raise RuntimeError(f"get_peripheral: Unknown peripheral '{name}' (code 4)")
            return types.SimpleNamespace(
                variables={k: _variable(v) for k, v in gangs[name].items()}
            )

        def close(self) -> None:
            pass

    return FakeBus


@pytest.fixture
def load_bridge() -> Iterator[Any]:
    """Loads ha-kiosk-bridge.py against a fake bus with the given gangbox peripherals."""
    saved = sys.modules.get("brilliant_bus")
    path = sys.path[:]

    def load(gangs: dict[str, dict[str, str]]) -> types.ModuleType:
        stub = types.ModuleType("brilliant_bus")
        stub.Bus = _fake_bus(gangs)  # type: ignore[attr-defined]
        sys.modules["brilliant_bus"] = stub
        loader = importlib.machinery.SourceFileLoader(
            "ha_kiosk_bridge_under_test", str(ROOT / "kiosk" / "ha-kiosk-bridge.py")
        )
        spec = importlib.util.spec_from_loader(loader.name, loader)
        assert spec
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        return module

    try:
        yield load
    finally:
        sys.path[:] = path
        if saved is None:
            sys.modules.pop("brilliant_bus", None)
        else:
            sys.modules["brilliant_bus"] = saved


@pytest.mark.parametrize(
    ("gangs", "expected"),
    [
        ({"gangbox_peripheral_0": DIMMER}, True),
        ({"gangbox_peripheral_0": ALWAYS_ON, "gangbox_peripheral_1": DIMMER}, False),
        ({"gangbox_always_on_peripheral_0": ALWAYS_ON}, False),
    ],
    ids=["dimmer", "always-on-same-peripheral", "always-on-peripheral-absent"],
)
def test_bridge_has_load(
    load_bridge: Any, gangs: dict[str, dict[str, str]], expected: bool
) -> None:
    bridge = load_bridge(gangs)
    assert bridge.control.has_load() is expected
    if expected:
        assert bridge.control.state()["name"] == "Hanging"
    else:
        with pytest.raises((KeyError, RuntimeError)):  # what made the old start-up loop retry
            bridge.control.state()


SWITCH = {"display_name": "Lantern", "on": "0", "power": "0"}


def test_bridge_reads_and_switches_an_on_off_load(load_bridge: Any) -> None:
    """A relay gang has `on` but no `intensity` (seen on an i350, Brilliant OS v26.12.02.1).

    Reading it raised KeyError('intensity'), so the bridge never started serving and an install
    was rolled back with "UI never reported in".
    """
    bridge = load_bridge({"gangbox_peripheral_0": SWITCH})
    sent: list[dict[str, str]] = []
    bridge.Bus.set = lambda self, name, values: sent.append(dict(values))
    assert bridge.control.has_load()
    assert bridge.control.state() == {
        "on": False,
        "brightness": 0,
        "dimmable": False,
        "has_level": False,
        "power": 0,
        "name": "Lantern",
    }
    bridge.control.apply({"brightness": 40})
    bridge.control.apply({"toggle": True})
    bridge.control.apply({"brightness": 0})
    assert sent == [{"on": "1"}, {"on": "1"}, {"on": "0"}]  # never an `intensity` it lacks
    SWITCH_ON = {**SWITCH, "on": "1"}
    assert load_bridge({"gangbox_peripheral_0": SWITCH_ON}).control.state()["brightness"] == 100


def test_bridge_still_dims_a_dimmer(load_bridge: Any) -> None:
    bridge = load_bridge({"gangbox_peripheral_0": DIMMER})
    sent: list[dict[str, str]] = []
    bridge.Bus.set = lambda self, name, values: sent.append(dict(values))
    assert bridge.control.state()["brightness"] == 50
    bridge.control.apply({"brightness": 40})
    assert sent == [{"intensity": "400", "on": "1"}]


def _light_config(k: Any) -> dict[str, Any]:
    topic = f"homeassistant/light/{NODE}/load/config"
    (payload,) = [p for t, p, _ in k.c.published if t == topic and p]
    config: dict[str, Any] = json.loads(payload)
    return config


def test_mqtt_offers_an_on_off_load_without_brightness(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    k.control = Control({"gangbox_peripheral_0": SWITCH})
    k.publish_discovery()
    assert "brightness" not in _light_config(k)
    assert mqtt_mod.load_state(SWITCH) == {"state": "OFF"}
    assert mqtt_mod.load_state({**SWITCH, "on": "1"}) == {"state": "ON"}


def test_mqtt_reports_a_dimmers_brightness(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    k.control = Control({"gangbox_peripheral_0": DIMMER})
    k.publish_discovery()
    config = _light_config(k)
    assert config["brightness"] is True
    assert config["brightness_scale"] == 100
    assert mqtt_mod.load_state(DIMMER) == {"state": "ON", "brightness": 50}
    assert mqtt_mod.load_state({"on": "1", "intensity": "250", "max_intensity_value": ""}) == {
        "state": "ON",
        "brightness": 25,
    }


def _polled(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load: dict[str, str],
    brightness: str,
) -> dict[str, str]:
    """One poll of the MQTT service on a panel with this load, whose 0-1023 backlight is at
    ``brightness``. Returns what it published as {topic below the panel's base: payload}."""
    backlight = tmp_path / "backlight"
    backlight.mkdir()
    (backlight / "max_brightness").write_text("1023\n")
    (backlight / "brightness").write_text(brightness + "\n")
    monkeypatch.setattr(mqtt_mod, "BL", str(backlight))
    monkeypatch.setattr(mqtt_mod, "STATE_DIR", str(tmp_path / "state"))
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    k.control = Control({"gangbox_peripheral_0": load, "faceplate_peripheral": {}})
    k.c.is_connected = lambda: True
    k.publish_discovery()
    k.next_diag, k.motion_until = float("inf"), 0.0  # the diagnostics are not polled here
    k._poll()
    return {t.removeprefix(f"{k.base}/"): p for t, p, _ in k.c.published}


def test_mqtt_polls_a_dimmer_and_a_dimmed_i350_backlight(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    published = _polled(mqtt_mod, tmp_path, monkeypatch, DIMMER, "273")
    assert json.loads(published["load/state"]) == {"state": "ON", "brightness": 50}
    assert published["backlight"] == "4"


class Control:
    """The part of the bridge's LoadControl that the MQTT link uses."""

    def __init__(self, gangs: dict[str, dict[str, str]]) -> None:
        self.gangs = gangs

    def peripherals(self) -> list[str]:
        return [*self.gangs, "homekit_peripheral", "ble_peripheral"]

    def variables(self, peripheral: str = "gangbox_peripheral_0") -> dict[str, str]:
        return dict(self.gangs[peripheral])


def test_mqtt_keeps_publishing_a_panel_whose_load_is_an_on_off_switch(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The poll itself, not only load_state(): it read `intensity` every second, which ended each
    poll of a relay panel before the load, motion and display states were published."""
    backlight = tmp_path / "backlight_lcd"
    backlight.mkdir()
    (backlight / "brightness").write_text("1023\n")
    (backlight / "max_brightness").write_text("1023\n")
    monkeypatch.setattr(mqtt_mod, "BL", str(backlight))
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    k.control = Control(
        {
            "gangbox_peripheral_0": {**SWITCH, "on": "1"},
            "hardware_peripheral": {"cpu_temperature": "35", "current_release_tag": "v26.12.02.1"},
            "faceplate_peripheral": {"movement_detected": "1"},
            "homekit_peripheral": {},
            "ble_peripheral": {},
        }
    )
    k.motion_until = 0.0
    k.c.is_connected = lambda: True
    k.publish_discovery()
    k._poll()
    state = {t.removeprefix(k.base + "/"): p for t, p, _ in k.c.published if t.startswith(k.base)}
    assert state["load/state"] == '{"state": "ON"}'
    assert state["motion"] == "ON"
    assert state["display_state"] == "unknown"  # no display service here
    assert state["backlight"] == "15"  # the 0-15 level, not the i350's raw 1023


def test_mqtt_offers_no_wired_light_for_an_always_on_load(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    k.control = Control({"gangbox_peripheral_0": ALWAYS_ON, "gangbox_peripheral_1": DIMMER})
    k.publish_discovery()
    assert k.lights == {1: True}  # the always-on load is none of the loads that can be switched
    assert f"homeassistant/light/{NODE}/load/config" not in k.c.configs()
    assert (f"homeassistant/light/{NODE}/load/config", "", True) in k.c.published
