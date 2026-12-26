"""Brilliant's switches without a screen (Bluetooth mesh) as lights in Home Assistant.

They belong to no panel, and every panel reaches them. Home Assistant gets one light for each:
the panels that can offer to serve them, the first by name of those connected does, and another
takes over when it goes. Plain pytest with a stand-in for the bus. On a real panel one was switched
over the bus by hand: it reported back in 0.4 s.
"""

from __future__ import annotations

import json
import time
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import DIMMER, Control
from tests.test_kiosk_bridge_bus import bridge  # noqa: F401  (fixture)
from tests.test_kiosk_ha_settings import _panel
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)

RECESSED, HALL, HEATER = "0a" * 16, "0b" * 16, "0c" * 16
ROOT = "brilliant_kiosk"
CONFIG = "homeassistant/light/brilliant_mesh/{}/config"
SWITCHES = {
    RECESSED: {"display_name": " Recessed ", "on": "0", "intensity": "410"},
    HALL: {"display_name": "", "on": "1"},
}
FIRST = "brilliant_000000000000"  # a panel whose name comes before any other's


class Mesh(Control):
    def __init__(self, gangs: dict[str, dict[str, str]]) -> None:
        super().__init__(gangs)
        self.switches: dict[str, dict[str, str]] = {k: dict(v) for k, v in SWITCHES.items()}
        self.sent: list[tuple[dict[str, Any], str]] = []
        self.broken = False

    def mesh(self) -> dict[str, dict[str, str]]:
        if self.broken:
            raise OSError("bus")
        return self.switches

    def apply_mesh(self, req: dict[str, Any], switch: str) -> None:
        self.sent.append((req, switch))


def _with_mesh(mod: types.ModuleType, tmp_path: Path, env: dict[str, str] | None = None) -> Any:
    k = _panel(mod, tmp_path, {"gangbox_peripheral_0": DIMMER}, env)
    k.control = Mesh({"gangbox_peripheral_0": DIMMER})
    return k


def _hear(k: Any, topic: str, payload: str, *, retain: bool = False) -> None:
    """A message of the broker's: what another panel said, or a command of Home Assistant's."""
    k._on_message(None, None, SimpleNamespace(topic=topic, payload=payload.encode(), retain=retain))


def _peer(k: Any, node: str, *, online: bool = True, offers: bool = True) -> None:
    _hear(k, f"{ROOT}/{node}/availability", "online" if online else "offline")
    _hear(k, f"{ROOT}/mesh/offers/{node}", "1" if offers else "")


def _said(k: Any) -> dict[str, Any]:
    """What the panel has published since the last look, by topic: the last word on each. All of it
    retained: else the lights are gone after the next restart of Home Assistant."""
    said = {topic: payload for topic, payload, _retain in k.c.published}
    assert [topic for topic, _payload, retain in k.c.published if not retain] == []
    k.c.published.clear()
    return said


def _serving(mod: types.ModuleType, tmp_path: Path) -> Any:
    """A panel alone that has read the switches and serves them; what it said is forgotten."""
    k = _with_mesh(mod, tmp_path)
    k._poll_mesh()  # reads them: offers
    k._poll_mesh()  # its turn: serves
    _said(k)
    return k


def test_the_first_by_name_of_those_connected_serves_them(mqtt_mod: types.ModuleType) -> None:  # noqa: F811
    serve = mqtt_mod.mesh_server
    assert serve({"b": True, "a": True}, {"a", "b"}) == "a"
    assert serve({"b": True, "a": False}, {"a", "b"}) == "b"  # the first one went away
    assert serve({"b": True, "a": True}, {"b"}) == "b"  # or does not offer to
    assert serve({"b": True}, {"a", "b"}) == "b"  # nothing heard of it: not connected
    assert serve({"a": False}, {"a"}) is None
    assert serve({}, set()) is None


def test_a_panel_alone_gives_home_assistant_a_light_for_each(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path)
    k._poll_mesh()
    assert _said(k) == {f"{ROOT}/mesh/offers/{k.node}": "1"}  # it can read them: it offers
    k._poll_mesh()
    said = _said(k)
    light = json.loads(said[CONFIG.format(RECESSED)])
    assert light["name"] == "Recessed"
    assert light["brightness"] is True
    assert light["unique_id"] == f"brilliant_mesh_{RECESSED}"  # the same whichever panel serves it
    assert light["command_topic"] == f"{ROOT}/mesh/{RECESSED}/set"
    # available while this panel is connected (its last will) and one serves at all
    assert light["availability"] == [
        {"topic": f"{ROOT}/{k.node}/availability"},
        {"topic": f"{ROOT}/mesh/availability"},
    ]
    assert light["availability_mode"] == "all"
    assert said[f"{ROOT}/mesh/availability"] == "online"
    hall = json.loads(said[CONFIG.format(HALL)])
    assert hall["name"] == "Brilliant switch"
    assert "brightness" not in hall
    assert hall["device"] == light["device"]  # one device for all of them, of no panel
    assert json.loads(said[f"{ROOT}/mesh/{RECESSED}/state"]) == {"state": "OFF", "brightness": 41}
    assert json.loads(said[f"{ROOT}/mesh/{HALL}/state"]) == {"state": "ON"}
    k._poll_mesh()
    assert _said(k) == {}  # nothing new: nothing said
    k.mesh_beat -= mqtt_mod.MESH_BEAT
    k._poll_mesh()
    assert _said(k) == {
        f"{ROOT}/mesh/offers/{k.node}": "1"
    }  # but that it is still there, now and then


def test_a_smart_plug_is_a_switch_for_home_assistant_and_not_a_light(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """It may feed anything. A wall switch that cannot be dimmed (HALL) stays a light."""
    k = _with_mesh(mqtt_mod, tmp_path)
    k.control.switches[HEATER] = {"display_name": "Heater", "on": "1", "is_plug": True}
    k._poll_mesh()
    k._poll_mesh()
    said = _said(k)
    config = f"homeassistant/switch/brilliant_mesh/{HEATER}/config"
    assert CONFIG.format(HEATER) not in said
    assert CONFIG.format(HALL) in said
    plug = json.loads(said[config])
    assert (plug["name"], plug["device_class"]) == ("Heater", "outlet")
    assert plug["device"] == json.loads(said[CONFIG.format(HALL)])["device"]
    # what it says of its state is what the discovery tells Home Assistant to look for
    assert plug["value_template"] == "{{ value_json.state }}"
    assert json.loads(said[plug["state_topic"]])["state"] == plug["state_on"]
    for command in (plug["payload_off"], plug["payload_on"]):
        _hear(k, plug["command_topic"], command)
    assert k.control.sent == [({"on": False}, HEATER), ({"on": True}, HEATER)]
    del k.control.switches[HEATER]  # removed in Brilliant's app
    for _ in range(mqtt_mod.MESH_GONE):
        k._poll_mesh()
    said = _said(k)
    assert said[config] == ""
    assert CONFIG.format(HEATER) not in said


def test_a_panel_just_connected_waits_for_the_others_words(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path)
    k.env["MQTT_HOST"] = "broker.invalid"
    mqtt_mod.lan_ip = lambda *_: "192.0.2.1"  # no socket is opened to find the panel's address
    asked: set[str] = set()
    broker = SimpleNamespace(subscribe=asked.add, publish=k.c.publish, socket=lambda: None)
    k._on_connect(broker, None, None, SimpleNamespace(is_failure=False))
    assert asked == {
        f"{ROOT}/{k.node}/+/set",  # every light and setting of its own
        f"{ROOT}/{k.node}/wake/press",
        "homeassistant/status",
        f"{ROOT}/+/availability",  # which other panels are there
        f"{ROOT}/mesh/offers/+",
        f"{ROOT}/mesh/+/set",
    }
    said = _said(k)
    assert (
        said[f"{ROOT}/mesh/offers/{k.node}"] == ""
    )  # an offer of before it restarted is taken back
    assert time.monotonic() - k.mesh_connected < 5  # the wait starts when the connection stands
    k._poll_mesh()
    assert _said(k) == {}
    k.mesh_connected -= mqtt_mod.MESH_SETTLE
    k._poll_mesh()
    assert _said(k) == {f"{ROOT}/mesh/offers/{k.node}": "1"}


def test_another_panel_serves_them_until_it_goes(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path)
    _peer(k, FIRST)
    k._poll_mesh()
    k._poll_mesh()
    said = _said(k)
    assert not [topic for topic in said if "/config" in topic or "/state" in topic]
    assert f"{ROOT}/mesh/availability" not in said  # not this panel's to say
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON"}')
    assert k.control.sent == []  # the other one carries it out
    _hear(k, f"{ROOT}/{FIRST}/availability", "offline")  # the broker's last will of that panel
    k._poll_mesh()
    said = _said(k)
    assert json.loads(said[CONFIG.format(RECESSED)])["availability"][0] == {
        "topic": f"{ROOT}/{k.node}/availability"
    }
    assert f"{ROOT}/mesh/{RECESSED}/state" in said
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON", "brightness": 40}')
    assert k.control.sent == [({"brightness": 40}, RECESSED)]
    _peer(k, FIRST)  # back, and it offers again: its turn
    k._poll_mesh()
    assert f"{ROOT}/mesh/availability" not in _said(k)  # handed over: nothing goes unavailable
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "OFF"}')
    assert len(k.control.sent) == 1


def test_a_panel_that_fell_silent_loses_its_turn_though_it_still_looks_connected(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """The broker lost power and came back with what it had kept, or a panel hangs: its
    availability still says online. It has to go on saying that it offers."""
    k = _with_mesh(mqtt_mod, tmp_path)
    _peer(k, FIRST)
    k._poll_mesh()
    k._poll_mesh()
    assert CONFIG.format(RECESSED) not in _said(k)
    k.peers_offer[FIRST] -= mqtt_mod.MESH_STALE
    k._poll_mesh()
    assert CONFIG.format(RECESSED) in _said(k)


def test_commands_go_to_that_switch_and_to_no_other(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path)
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON", "brightness": 40}')
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "OFF"}')
    assert k.control.sent == [({"brightness": 40}, RECESSED), ({"on": False}, RECESSED)]
    _hear(k, f"{ROOT}/mesh/{'0d' * 16}/set", '{"state": "ON"}')  # no such switch
    _hear(k, f"{ROOT}/mesh/offers/set", '{"state": "ON"}')  # nor is this one
    # kept by the broker and delivered again at every reconnect: of some other time
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON"}', retain=True)
    assert len(k.control.sent) == 2


@pytest.mark.parametrize("fault", ["broken", "empty"])
def test_a_panel_that_cannot_read_them_steps_back_for_another(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fault: str,
) -> None:
    """A read that fails, and one that shows none at all: the bus has nothing to show just now,
    which is not the same as every switch taken out of the home."""
    k = _serving(mqtt_mod, tmp_path)
    switches = k.control.switches
    if fault == "broken":
        k.control.broken = True
    else:
        k.control.switches = {}
    capsys.readouterr()
    k._poll_mesh()
    k._poll_mesh()
    assert _said(k) == {}  # a hiccup: it stays, and nothing is taken away
    k._poll_mesh()
    # the third time: no offer any more, and with no other panel the lights say so
    assert _said(k) == {f"{ROOT}/mesh/offers/{k.node}": "", f"{ROOT}/mesh/availability": "offline"}
    assert capsys.readouterr().out.count("switches without a screen") == 1  # said once
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON"}')
    assert k.control.sent == []
    k.control.broken, k.control.switches = False, switches
    k._poll_mesh()
    assert _said(k) == {}  # it looks again in a while, not every second
    k.mesh_wait = 0.0
    k._poll_mesh()
    assert _said(k) == {f"{ROOT}/mesh/offers/{k.node}": "1"}  # it reads them again: back in line
    k._poll_mesh()
    said = _said(k)
    assert CONFIG.format(RECESSED) in said
    assert said[f"{ROOT}/mesh/availability"] == "online"


def test_stepping_back_leaves_the_lights_available_when_another_panel_is_there(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path)
    _peer(k, "brilliant_zzzzzzzzzzzz")
    k.control.broken = True
    for _ in range(mqtt_mod.MESH_FAILS):
        k._poll_mesh()
    assert _said(k) == {f"{ROOT}/mesh/offers/{k.node}": ""}


def test_a_switch_that_cannot_be_read_as_a_light_is_left_out_and_the_rest_goes_on(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path)
    k.control.switches[HALL] = {"display_name": None, "on": "1", "intensity": ""}
    k.control.switches["not an id"] = {"display_name": "x", "on": "1"}
    k._poll_mesh()
    k._poll_mesh()
    said = _said(k)
    assert CONFIG.format(RECESSED) in said
    assert CONFIG.format(HALL) not in said


def test_one_taken_out_of_the_home_goes_after_a_while_and_not_at_one_look(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path)
    hall = k.control.switches.pop(HALL)  # not on the bus at this look
    for _ in range(mqtt_mod.MESH_GONE - 1):
        k._poll_mesh()
    assert _said(k) == {}  # its light stays
    k.control.switches[HALL] = hall  # there again: it was only away
    k._poll_mesh()
    del k.control.switches[HALL]  # removed in Brilliant's app
    for _ in range(mqtt_mod.MESH_GONE):
        k._poll_mesh()
    said = _said(k)
    assert said[CONFIG.format(HALL)] == ""
    assert said[CONFIG.format(RECESSED)]  # and what there is now is said again
    _hear(k, f"{ROOT}/mesh/{HALL}/set", '{"state": "ON"}')
    assert k.control.sent == []


def test_a_restart_of_home_assistant_brings_them_back(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path)
    _hear(k, "homeassistant/status", "online")
    _said(k)
    k._poll_mesh()
    said = _said(k)
    assert CONFIG.format(RECESSED) in said
    assert f"{ROOT}/mesh/{RECESSED}/state" in said


@pytest.mark.parametrize(
    "env", [{"MESH_LIGHTS": "off"}, {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"}]
)
def test_a_panel_told_to_keep_out_of_it_serves_none(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    env: dict[str, str],
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path, env)
    if "MESH_LIGHTS" in env:  # a setting of the panel's own file
        k.kiosk_env.write_text('MESH_LIGHTS="off"\n')
    k.publish_discovery()
    k._poll_mesh()
    k._poll_mesh()
    assert not [topic for topic in _said(k) if "mesh" in topic]
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON"}')
    assert k.control.sent == []


def test_a_serving_panel_told_to_keep_out_of_it_stops(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path)
    k.kiosk_env.write_text('MESH_LIGHTS="off"\n')
    k._poll_mesh()
    assert _said(k) == {f"{ROOT}/mesh/offers/{k.node}": "", f"{ROOT}/mesh/availability": "offline"}


def test_a_fault_with_them_does_not_stop_the_panels_own_polling(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path)
    k.c.is_connected = lambda: True
    polled: list[str] = []
    k._poll_lights = lambda: polled.append("lights")
    k._retry_lights = k._poll_diagnostics = k._poll_motion = lambda: None

    def fails(_settings: dict[str, str]) -> None:
        raise RuntimeError("out of the blue")

    k._poll_mesh = fails
    k._poll()
    assert polled == ["lights"]
    assert "out of the blue" in capsys.readouterr().out


def test_what_one_panel_published_for_them_before_is_taken_back(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path)
    old = [
        f"homeassistant/light/{k.node}/mesh_{RECESSED}/config",
        f"homeassistant/switch/{k.node}/mesh_lights/config",
    ]
    for topic in old:
        mqtt_mod.topics.add(topic)
    k.publish_discovery()
    said = _said(k)
    assert [said[topic] for topic in old] == ["", ""]
    k.publish_discovery()
    assert not [topic for topic in old if topic in _said(k)]  # once


# ---------- the bridge's side ----------
def _variable(value: str, *, settable: bool = True) -> SimpleNamespace:
    return SimpleNamespace(value=value, timestamp=7, externally_settable=settable)


def test_the_bridge_finds_and_switches_them_on_the_mesh_device(
    bridge: types.ModuleType,  # noqa: F811
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    parts = {
        RECESSED: {k: _variable(v) for k, v in SWITCHES[RECESSED].items()},
        HALL: {k: _variable(v) for k, v in SWITCHES[HALL].items()},
        HEATER: {k: _variable(v) for k, v in SWITCHES[HALL].items()},
        "configuration": {"name": _variable("x")},
        "empty": None,
    }
    device = SimpleNamespace(
        peripherals={
            n: SimpleNamespace(variables=v, peripheral_type=83 if n == HEATER else 27)
            for n, v in parts.items()
        }
    )

    class Bus:
        def __init__(self, name: str) -> None:
            self.name = name

        def call(self, method: str, **kwargs: Any) -> Any:
            assert kwargs["device_id"] == "ble_mesh"
            if method == "get_device":
                return device
            calls.append((kwargs["peripheral_name"], kwargs["variables"]))
            return None

    bridge.Bus = Bus
    control = bridge.LoadControl()
    assert control.mesh() == {
        RECESSED: {**SWITCHES[RECESSED], "is_plug": False},
        HALL: {**SWITCHES[HALL], "is_plug": False},
        HEATER: {**SWITCHES[HALL], "is_plug": True},  # by Brilliant's own type for it
    }
    control.apply_mesh({"brightness": 40}, RECESSED)
    control.apply_mesh({"toggle": True}, HALL)
    control.apply_mesh({"brightness": 40}, HALL)  # it has no level
    control.apply_mesh({}, HALL)
    assert calls == [
        (RECESSED, {"intensity": "400", "on": "1"}),
        (HALL, {"on": "0"}),
        (HALL, {"on": "1"}),
    ]
    with pytest.raises(KeyError):
        control.apply_mesh({"on": True}, "0d" * 16)
    device.peripherals = {}
    assert control.mesh() == {}
