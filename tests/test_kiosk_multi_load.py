"""A light in Home Assistant for every wired load of a panel, not only the first.

Seen on an i350 with two loads: gangbox_peripheral_0 was an outdoor light and the room's ceiling
light, gangbox_peripheral_1, had power and temperature sensors only and could not be switched.
The first load keeps its entity as it was; every other switchable load gets `load_<N>`.

Plain pytest, no Home Assistant: the kiosk scripts are loaded by path, paho and the bus are stubs.
"""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import (
    ALWAYS_ON,
    DIMMER,
    SWITCH,
    Control,
    load_bridge,  # noqa: F401  (fixture)
)
from tests.test_kiosk_discovery_withdraw import NODE, _kiosk_mqtt
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)

BASE = f"brilliant_kiosk/{NODE}"
OUTDOOR = {"display_name": "Back steps", "on": "0", "power": "0"}
CEILING = {
    "display_name": "Office",
    "on": "1",
    "intensity": "300",
    "max_intensity_value": "1000",
    "power": "172",
}
OFFICE = {"gangbox_peripheral_0": OUTDOOR, "gangbox_peripheral_1": CEILING}

# What a panel with one dimmer published for its light before there were lights for other loads.
SINGLE_LOAD_LIGHT = (
    '{"unique_id": "brilliant_0123456789ab_load", "object_id": "brilliant_0123456789ab_load", '
    '"availability_topic": "brilliant_kiosk/brilliant_0123456789ab/availability", '
    '"device": {"identifiers": ["brilliant_0123456789ab"], "name": "Kitchen Brilliant panel", '
    '"manufacturer": "Brilliant", "model": "Brilliant Control (HA kiosk)"}, '
    '"name": "Wired light", "schema": "json", "brightness": true, "brightness_scale": 100, '
    '"state_topic": "brilliant_kiosk/brilliant_0123456789ab/load/state", '
    '"command_topic": "brilliant_kiosk/brilliant_0123456789ab/load/set"}'
)


def _light(key: str) -> str:
    return f"homeassistant/light/{NODE}/{key}/config"


def _panel(
    mod: types.ModuleType,
    tmp_path: Path,
    gangs: dict[str, dict[str, str]],
    env: dict[str, str] | None = None,
) -> Any:
    k = _kiosk_mqtt(mod, tmp_path, env or {})
    k.control = Control(gangs)
    return k


def _lights(k: Any) -> dict[str, dict[str, Any]]:
    """The light configs the panel has published last, by entity key ({} = withdrawn)."""
    found: dict[str, dict[str, Any]] = {}
    for topic, payload, retain in k.c.published:
        parts = topic.split("/")
        if topic.endswith("/config") and parts[1] == "light":
            assert retain
            found[parts[3]] = json.loads(payload) if payload else {}
    return found


def _command(k: Any, key: str, payload: dict[str, Any]) -> None:
    k._on_message(
        None,
        None,
        types.SimpleNamespace(topic=f"{k.base}/{key}/set", payload=json.dumps(payload).encode()),
    )


# ---------------------------------------------------------------- unchanged for one load


def test_a_single_load_panel_publishes_the_light_it_always_did(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER})
    k.publish_discovery()
    lights = [(t, p) for t, p, _ in k.c.published if "/light/" in t]
    assert lights == [(_light("load"), SINGLE_LOAD_LIGHT)]  # byte for byte, and nothing else
    assert [t for t, p, _ in k.c.published if p == ""] == []  # nothing withdrawn either
    assert not [t for t in mqtt_mod.common.read_topics(str(k.topics_file)) if "load_1" in t]


def test_the_first_load_of_a_two_load_panel_keeps_its_entity(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER, "gangbox_peripheral_1": SWITCH})
    k.publish_discovery()
    first = [p for t, p, _ in k.c.published if t == _light("load")]
    assert first == [SINGLE_LOAD_LIGHT]


# ---------------------------------------------------------------- discovery per load


def test_every_switchable_load_gets_its_own_light(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(mqtt_mod, tmp_path, OFFICE)
    k.publish_discovery()
    lights = _lights(k)
    assert sorted(lights) == ["load", "load_1"]
    first, second = lights["load"], lights["load_1"]
    assert first["name"] == "Wired light"
    assert "brightness" not in first  # the outdoor light is a relay
    assert second == {
        "unique_id": f"{NODE}_load_1",
        "object_id": f"{NODE}_load_1",
        "availability_topic": f"{BASE}/availability",
        "device": first["device"],
        "name": "Wired light 2",
        "schema": "json",
        "brightness": True,
        "brightness_scale": 100,
        "state_topic": f"{BASE}/load_1/state",
        "command_topic": f"{BASE}/load_1/set",
    }
    assert mqtt_mod.common.read_topics(str(k.topics_file)) >= {_light("load"), _light("load_1")}


def test_a_second_load_that_is_a_switch_has_no_brightness(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    gangs = {
        "gangbox_peripheral_0": DIMMER,
        "gangbox_peripheral_1": SWITCH,
        "gangbox_peripheral_2": DIMMER,
    }
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.publish_discovery()
    lights = _lights(k)
    assert "brightness" not in lights["load_1"]
    assert "brightness_scale" not in lights["load_1"]
    assert lights["load_2"]["brightness"] is True
    assert lights["load_2"]["name"] == "Wired light 3"
    assert lights["load_2"]["command_topic"] == f"{BASE}/load_2/set"


def test_an_always_on_load_gets_no_light_but_the_load_next_to_it_does(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(
        mqtt_mod,
        tmp_path,
        {
            "gangbox_peripheral_0": ALWAYS_ON,
            "gangbox_peripheral_1": DIMMER,
            "gangbox_peripheral_2": ALWAYS_ON,
        },
    )
    k.publish_discovery()
    assert _lights(k) == {"load": {}, "load_1": _lights(k)["load_1"], "load_2": {}}
    assert _lights(k)["load_1"]["name"] == "Wired light 2"


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        ("Back steps,Office ceiling", ["Back steps", "Office ceiling", "Wired light 3"]),
        (" Back steps , Office ceiling ,Fan", ["Back steps", "Office ceiling", "Fan"]),
        (",Office ceiling", ["Wired light", "Office ceiling", "Wired light 3"]),
        ("Back steps", ["Back steps", "Wired light 2", "Wired light 3"]),
        ("", ["Wired light", "Wired light 2", "Wired light 3"]),
    ],
)
def test_load_names_names_the_lights_in_gang_order(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    names: str,
    expected: list[str],
) -> None:
    gangs = {**OFFICE, "gangbox_peripheral_2": SWITCH}
    k = _panel(mqtt_mod, tmp_path, gangs, {"LOAD_NAMES": names})
    k.publish_discovery()
    lights = _lights(k)
    assert [lights[key]["name"] for key in ("load", "load_1", "load_2")] == expected
    assert lights["load_1"]["unique_id"] == f"{NODE}_load_1"  # a name never changes the entity


# ---------------------------------------------------------------- state per load


def _poll(k: Any, mod: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "BL", str(tmp_path / "no-backlight"))
    monkeypatch.setattr(mod, "STATE_DIR", str(tmp_path / "state"))
    k.c.is_connected = lambda: True
    k.next_diag, k.motion_until = float("inf"), 0.0  # the diagnostics are not polled here
    k._poll()


def _states(k: Any) -> dict[str, Any]:
    return {
        t.removeprefix(f"{k.base}/"): json.loads(p)
        for t, p, _ in k.c.published
        if t.endswith("/state")
    }


def test_each_load_reports_its_own_state(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gangs = {**OFFICE, "faceplate_peripheral": {}}
    gangs["gangbox_peripheral_1"] = {**CEILING, "temperature": "52"}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.publish_discovery()
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    assert _states(k) == {
        "load/state": {"state": "OFF"},
        "load_1/state": {"state": "ON", "brightness": 30},
    }
    published = {t.removeprefix(f"{k.base}/"): (p, r) for t, p, r in k.c.published}
    assert published["load_1/state"][1] is True  # retained, like the first load's
    assert published["load_power"] == ("0.0", True)
    # Each load's power goes to that load's own sensor, every second like its state.
    assert published["load_power_1"] == ("17.2", True)
    assert published["load_temperature_1"] == ("52", True)
    assert "load_power_2" not in published
    # The second load changes (the wall, Brilliant's app): the next poll says so, and only that.
    gangs["gangbox_peripheral_1"] = {**CEILING, "temperature": "52", "on": "0"}
    before = len(k.c.published)
    k._poll()
    assert k.c.published[before:] == [
        (f"{BASE}/load_1/state", '{"state": "OFF", "brightness": 30}', True)
    ]


def test_the_other_loads_report_while_the_first_is_always_on(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gangs = {"gangbox_peripheral_0": ALWAYS_ON, "gangbox_peripheral_1": DIMMER}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.publish_discovery()
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    assert _states(k) == {"load_1/state": {"state": "ON", "brightness": 50}}


def test_a_load_that_cannot_be_read_does_not_stop_the_others(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    gangs = {**OFFICE, "gangbox_peripheral_2": SWITCH, "faceplate_peripheral": {}}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.publish_discovery()
    del gangs["gangbox_peripheral_1"]  # gone from the bus since the discovery
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    assert _states(k) == {"load/state": {"state": "OFF"}, "load_2/state": {"state": "OFF"}}
    assert "mqtt: gangbox_peripheral_1:" in capsys.readouterr().out
    assert (f"{BASE}/motion", "OFF", True) in k.c.published  # the rest of the poll went on


def test_kiosk_mode_reports_no_load_state(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    k = _panel(mqtt_mod, tmp_path, OFFICE, {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"})
    k.publish_discovery()
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    assert _states(k) == {}


# ---------------------------------------------------------------- commands


class Recorder(Control):
    """A LoadControl that records what the MQTT link asks of it."""

    def __init__(self, gangs: dict[str, dict[str, str]]) -> None:
        super().__init__(gangs)
        self.applied: list[tuple[Any, ...]] = []

    def apply(self, *args: Any) -> None:
        self.applied.append(args)


def test_a_command_reaches_its_own_load_and_no_other(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    gangs = {**OFFICE, "gangbox_peripheral_2": SWITCH}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Recorder(gangs)
    k.publish_discovery()
    _command(k, "load_1", {"state": "ON", "brightness": 40})
    _command(k, "load_2", {"state": "OFF"})
    _command(k, "load_1", {"state": "ON"})
    _command(k, "load", {"state": "ON"})
    assert k.control.applied == [
        ({"brightness": 40}, "gangbox_peripheral_1"),
        ({"on": False}, "gangbox_peripheral_2"),
        ({"on": True}, "gangbox_peripheral_1"),
        ({"on": True}, "gangbox_peripheral_0"),  # the first load: the bridge's own (BRIDGE_LOAD)
    ]


def test_a_command_forces_that_loads_state_to_be_sent_again(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(mqtt_mod, tmp_path, OFFICE)
    k.control = Recorder(OFFICE)
    k.publish_discovery()
    k._poll_lights()
    k._poll_lights()
    _command(k, "load_1", {"state": "ON"})
    k._poll_lights()
    sent = [t for t, _, _ in k.c.published if t == f"{BASE}/load_1/state"]
    assert len(sent) == 2  # once when first read, once after the command; not on every poll


def test_a_command_forces_the_first_loads_state_to_be_sent_again_too(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One behaviour for every load. The first load's line cleared a key that never existed."""
    gangs = {**OFFICE, "faceplate_peripheral": {}}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Recorder(gangs)
    k.publish_discovery()
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    k._poll()
    _command(k, "load", {"state": "ON"})
    k._poll()
    sent = [t for t, _, _ in k.c.published if t.endswith("/state")]
    assert sent == [f"{BASE}/load/state", f"{BASE}/load_1/state", f"{BASE}/load/state"]


@pytest.mark.parametrize(
    "key",
    [
        "load_01",  # not how this panel writes gangbox 1
        "load_" + "1" * 5000,  # int() refuses more than 4300 digits and raised out of the handler
    ],
)
def test_only_the_load_number_as_the_panel_writes_it_is_a_command_topic(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    key: str,
) -> None:
    k = _panel(mqtt_mod, tmp_path, OFFICE)
    k.control = Recorder(OFFICE)
    k.publish_discovery()
    _command(k, key, {"state": "OFF"})  # must not raise: paho would end its network thread
    assert k.control.applied == []
    assert mqtt_mod.restarts == []


def test_a_broken_load_topic_is_caught_like_any_other_bad_message(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Whatever finding the load of a topic raises stays inside the handler's own try."""
    k = _panel(mqtt_mod, tmp_path, OFFICE)
    k.control = Recorder(OFFICE)
    k.publish_discovery()

    def broken(topic: str) -> int:
        raise ValueError("no such number")

    monkeypatch.setattr(k, "_light_of", broken)
    _command(k, "load_1", {"state": "OFF"})
    assert k.control.applied == []
    assert f"mqtt: {BASE}/load_1/set: no such number" in capsys.readouterr().out


def test_a_dropped_command_is_logged(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    k = _panel(mqtt_mod, tmp_path, OFFICE)
    k.control = Recorder(OFFICE)
    k.publish_discovery()
    capsys.readouterr()
    _command(k, "load_2", {"state": "ON"})
    _command(k, "load_1", {"state": "ON"})
    out = capsys.readouterr().out.splitlines()
    assert out == [f"mqtt: {BASE}/load_2/set: no light for gangbox_peripheral_2, command dropped"]
    assert k.control.applied == [({"on": True}, "gangbox_peripheral_1")]


@pytest.mark.parametrize("key", ["load_1", "load_3", "load_01x", "load_"])
def test_a_command_for_a_load_without_a_light_is_ignored(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    key: str,
) -> None:
    gangs = {
        "gangbox_peripheral_0": DIMMER,
        "gangbox_peripheral_1": ALWAYS_ON,  # never switched: that would cut its bulbs' power
        "gangbox_peripheral_2": SWITCH,
    }
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Recorder(gangs)
    k.publish_discovery()
    _command(k, key, {"state": "OFF"})
    assert k.control.applied == []
    assert mqtt_mod.restarts == []  # nor taken for a setting


def test_a_command_that_asks_for_nothing_writes_nothing(mqtt_mod: types.ModuleType) -> None:  # noqa: F811
    assert mqtt_mod.load_request({"state": "toggle"}) == {}
    assert mqtt_mod.load_request({}) == {}
    assert mqtt_mod.load_request({"state": "OFF", "brightness": 0}) == {"brightness": 0}


def test_a_command_travels_through_the_bridge_to_that_gangbox_only(
    mqtt_mod: types.ModuleType,  # noqa: F811
    load_bridge: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    """End to end over the real LoadControl: one Bus.set, for the load that was meant."""
    gangs = {
        "gangbox_peripheral_0": DIMMER,
        "gangbox_peripheral_1": SWITCH,
        "gangbox_peripheral_2": CEILING,
    }
    bridge = load_bridge(gangs)
    sent: list[tuple[str, dict[str, str]]] = []
    bridge.Bus.set = lambda self, name, values: sent.append((name, dict(values)))
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    k.control = bridge.control
    k.publish_discovery()
    assert sorted(_lights(k)) == ["load", "load_1", "load_2"]
    _command(k, "load_1", {"state": "ON", "brightness": 40})  # a relay: never an `intensity`
    _command(k, "load_2", {"state": "ON", "brightness": 40})
    _command(k, "load_2", {"state": "OFF"})
    _command(k, "load_1", {"state": "ON"})  # a plain "turn on"
    _command(k, "load", {"state": "ON", "brightness": 70})
    assert sent == [
        ("gangbox_peripheral_1", {"on": "1"}),
        ("gangbox_peripheral_2", {"intensity": "400", "on": "1"}),
        ("gangbox_peripheral_2", {"on": "0"}),
        ("gangbox_peripheral_1", {"on": "1"}),
        ("gangbox_peripheral_0", {"intensity": "700", "on": "1"}),
    ]


@pytest.mark.parametrize(
    ("on", "step", "written"),
    [
        ("1", 10, {"intensity": "600", "on": "1"}),
        ("0", 10, {"intensity": "100", "on": "1"}),  # from dark, not from the level it had
        ("1", -60, {"on": "0"}),
        ("1", 80, {"intensity": "1000", "on": "1"}),
    ],
)
def test_a_step_starts_at_what_the_light_gives_now(
    load_bridge: Any,  # noqa: F811
    on: str,
    step: int,
    written: dict[str, str],
) -> None:
    bridge = load_bridge({"gangbox_peripheral_0": {**DIMMER, "on": on, "intensity": "500"}})
    sent: list[dict[str, str]] = []
    bridge.Bus.set = lambda self, name, values: sent.append(dict(values))
    bridge.control.apply({"step": step})
    assert sent == [written]


def test_the_bridge_reads_and_writes_the_load_it_is_given(load_bridge: Any) -> None:  # noqa: F811
    bridge = load_bridge({"gangbox_peripheral_0": DIMMER, "gangbox_peripheral_1": SWITCH})
    sent: list[tuple[str, dict[str, str]]] = []
    bridge.Bus.set = lambda self, name, values: sent.append((name, dict(values)))
    control = bridge.control
    assert control.state("gangbox_peripheral_1")["name"] == "Lantern"
    assert control.state()["name"] == "Hanging"  # GET /load is still the bridge's own load
    assert control.apply({"toggle": True}, "gangbox_peripheral_1")["name"] == "Lantern"
    control.apply({"brightness": 55}, "gangbox_peripheral_1")
    # The relay next door does not make the bridge's own dimmer lose its level.
    control.apply({"brightness": 55})
    control.apply({"step": -10})
    assert sent == [
        ("gangbox_peripheral_1", {"on": "1"}),
        ("gangbox_peripheral_1", {"on": "1"}),
        ("gangbox_peripheral_0", {"intensity": "550", "on": "1"}),
        ("gangbox_peripheral_0", {"intensity": "400", "on": "1"}),
    ]
    with pytest.raises(RuntimeError, match="Unknown peripheral"):
        control.apply({"on": True}, "gangbox_peripheral_5")
    assert len(sent) == 4


# ---------------------------------------------------------------- BRIDGE_LOAD


def test_the_bridges_own_load_keeps_the_first_entity_whichever_gang_it_is(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BRIDGE_LOAD names the load of the screen and of `light/load`; that has not changed."""
    monkeypatch.setenv("BRIDGE_LOAD", "gangbox_peripheral_1")
    k = _panel(mqtt_mod, tmp_path, OFFICE, {"LOAD_NAMES": ",Office ceiling"})
    k.control = Recorder(OFFICE)
    k.publish_discovery()
    lights = _lights(k)
    assert sorted(lights) == ["load", "load_0"]
    assert lights["load"]["name"] == "Office ceiling"
    assert lights["load"]["brightness"] is True  # gangbox 1, the dimmer
    assert lights["load_0"]["name"] == "Wired light 1"
    assert "brightness" not in lights["load_0"]
    _command(k, "load_0", {"state": "ON"})
    _command(k, "load_1", {"state": "ON"})  # no such light here: gangbox 1 is `load`
    _command(k, "load", {"state": "OFF"})
    assert k.control.applied == [
        ({"on": True}, "gangbox_peripheral_0"),
        ({"on": False}, "gangbox_peripheral_1"),  # `load` is the bridge's own load: gangbox 1
    ]
    k._poll_lights()
    assert _states(k) == {
        "load_0/state": {"state": "OFF"},
        "load/state": {"state": "ON", "brightness": 30},
    }


def test_the_default_name_of_the_bridges_own_load_without_a_gang_number(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BRIDGE_LOAD", "some_other_peripheral")
    gangs = {"some_other_peripheral": DIMMER, "gangbox_peripheral_0": SWITCH}
    k = _panel(mqtt_mod, tmp_path, gangs, {"LOAD_NAMES": "Lantern"})
    k.publish_discovery()
    lights = _lights(k)
    assert lights["load"]["name"] == "Wired light"
    assert lights["load_0"]["name"] == "Lantern"


# ---------------------------------------------------------------- withdrawal


def _recorded(mod: types.ModuleType, k: Any) -> set[str]:
    return {t for t in mod.common.read_topics(str(k.topics_file)) if "/light/" in t}


def test_a_load_that_is_gone_has_its_light_withdrawn(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    gangs = {**OFFICE, "gangbox_peripheral_2": SWITCH}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.publish_discovery()
    assert _recorded(mqtt_mod, k) == {_light("load"), _light("load_1"), _light("load_2")}
    del gangs["gangbox_peripheral_2"]
    k.c.published.clear()
    k.publish_discovery()
    assert (_light("load_2"), "", True) in k.c.published
    assert sorted(key for key, cfg in _lights(k).items() if cfg) == ["load", "load_1"]
    assert _recorded(mqtt_mod, k) == {_light("load"), _light("load_1")}
    _command(k, "load_2", {"state": "ON"})  # and its command topic is dead


def test_a_light_recorded_by_an_earlier_run_is_withdrawn_when_its_load_is_gone(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """After a restart nothing is in memory: the record of retained topics says what to remove."""
    k = _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER})
    other_panel = _light("load_3").replace(NODE, "brilliant_ffffffffffff")
    for topic in (
        _light("load_3"),
        other_panel,
        f"homeassistant/sensor/{NODE}/load_power_3/config",
    ):
        mqtt_mod.topics.add(topic)
    k.publish_discovery()
    assert [t for t, p, _ in k.c.published if p == ""] == [_light("load_3")]
    recorded = mqtt_mod.common.read_topics(str(k.topics_file))
    assert _light("load_3") not in recorded
    assert other_panel in recorded  # not ours to withdraw


def test_a_load_that_became_always_on_has_its_light_withdrawn(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    gangs = dict(OFFICE)
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Recorder(gangs)
    k.publish_discovery()
    gangs["gangbox_peripheral_1"] = ALWAYS_ON
    k.publish_discovery()
    assert _lights(k)["load_1"] == {}
    assert _recorded(mqtt_mod, k) == {_light("load")}
    _command(k, "load_1", {"state": "OFF"})
    assert k.control.applied == []


def test_nothing_is_withdrawn_when_the_panel_cannot_be_read(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """A bus hiccup at a reconnect must not remove entities (and their settings) from HA."""
    k = _panel(mqtt_mod, tmp_path, OFFICE)
    k.publish_discovery()

    def boom() -> list[str]:
        raise OSError("bus down")

    k.control.peripherals = boom
    k.c.published.clear()
    k.publish_discovery()
    assert [t for t, p, _ in k.c.published if p == ""] == []
    assert sorted(_lights(k)) == ["load", "load_1"]  # sent again as they were
    assert _recorded(mqtt_mod, k) == {_light("load"), _light("load_1")}
    # The same right after a restart, when nothing is known of the loads yet.
    fresh = _panel(mqtt_mod, tmp_path, OFFICE)
    fresh.control.peripherals = boom
    fresh.publish_discovery()
    assert [t for t, p, _ in fresh.c.published if p == ""] == []
    assert _recorded(mqtt_mod, fresh) == {_light("load"), _light("load_1")}


def test_a_load_that_cannot_be_read_keeps_its_light(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    gangs = {**OFFICE, "gangbox_peripheral_2": SWITCH}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.publish_discovery()
    readable = k.control.variables

    def variables(peripheral: str = "gangbox_peripheral_0") -> dict[str, str]:
        if peripheral != "gangbox_peripheral_0":
            raise OSError("timeout")
        return readable(peripheral)

    k.control.variables = variables
    k.c.published.clear()
    k.publish_discovery()
    assert [t for t, p, _ in k.c.published if p == ""] == []
    assert _lights(k)["load_1"]["brightness"] is True  # what was known of it stays
    assert "brightness" not in _lights(k)["load_2"]
    # A fresh start with an unreadable load: no light yet, but the retained one is left alone.
    fresh = _panel(mqtt_mod, tmp_path, gangs)
    fresh.control.variables = variables
    fresh.publish_discovery()
    assert sorted(_lights(fresh)) == ["load"]
    assert _recorded(mqtt_mod, fresh) == {_light("load"), _light("load_1"), _light("load_2")}


def test_kiosk_mode_withdraws_every_loads_light(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    full = _panel(mqtt_mod, tmp_path, OFFICE)
    full.publish_discovery()
    mqtt_mod.topics.add(_light("load_4"))  # a load this panel had once
    k = _panel(mqtt_mod, tmp_path, OFFICE, {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"})
    k.topics_file = full.topics_file
    mqtt_mod.topics = mqtt_mod.common.DiscoveryTopics(str(full.topics_file))
    k.publish_discovery()
    assert _lights(k) == {"load": {}, "load_1": {}, "load_4": {}}
    assert _recorded(mqtt_mod, k) == set()
    assert k.c.configs() == mqtt_mod.common.read_topics(str(k.topics_file))


def test_a_single_load_panel_in_kiosk_mode_withdraws_what_it_always_did(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(
        mqtt_mod,
        tmp_path,
        {"gangbox_peripheral_0": DIMMER},
        {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"},
    )
    k.publish_discovery()
    withdrawn = [t for t, p, _ in k.c.published if p == ""]
    owned = (("light", "load"), *k.PANEL_OWNED)  # its one light, then the panel's sensors
    assert owned[1] == ("sensor", "load_power")
    assert withdrawn == [f"homeassistant/{c}/{NODE}/{key}/config" for c, key in owned]


# ---------------------------------------------------------------- a bus read that fails


class Flaky(Recorder):
    """A bus on which the peripherals named in ``down`` ("*": the peripheral list) cannot be read."""

    def __init__(self, gangs: dict[str, dict[str, str]]) -> None:
        super().__init__(gangs)
        self.down: set[str] = set()
        self.reads: list[str] = []

    def peripherals(self) -> list[str]:
        self.reads.append("*")
        if "*" in self.down:
            raise OSError("bus timeout")
        return super().peripherals()

    def variables(self, peripheral: str = "gangbox_peripheral_0") -> dict[str, str]:
        self.reads.append(peripheral)
        if peripheral in self.down:
            raise OSError("bus timeout")
        if not peripheral.startswith("gangbox_"):
            return dict(self.gangs.get(peripheral, {}))  # the diagnostics: nothing to report
        return super().variables(peripheral)


@pytest.mark.parametrize("down", ["gangbox_peripheral_1", "*"])
def test_a_load_that_could_not_be_read_at_start_gets_its_light_once_it_can(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    down: str,
) -> None:
    """The bridge restarts and one bus read fails during the only discovery. Home Assistant still
    shows "Wired light 2" (its retained config), so it must start working without waiting for
    the next MQTT reconnect or Home Assistant restart."""
    gangs = {**OFFICE, "faceplate_peripheral": {}}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Flaky(gangs)
    k.control.down = {down}
    k.publish_discovery()
    assert "load_1" not in _lights(k)
    assert [t for t, p, _ in k.c.published if p == ""] == []  # and nothing withdrawn
    k.control.down = set()
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    assert _lights(k)["load_1"]["command_topic"] == f"{BASE}/load_1/set"
    assert _lights(k)["load_1"]["brightness"] is True
    assert _states(k)["load_1/state"] == {"state": "ON", "brightness": 30}
    _command(k, "load_1", {"state": "OFF"})
    assert k.control.applied == [({"on": False}, "gangbox_peripheral_1")]
    # Read and published: the poll loop stops asking, and sends no discovery again.
    sent, k.control.reads = len(k.c.published), []
    k.next_lights = 0.0
    k._poll()
    assert "*" not in k.control.reads
    assert [t for t, _, _ in k.c.published[sent:] if t.endswith("/config")] == []


def test_a_load_that_stays_unreadable_is_asked_for_once_per_diag_secs(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gangs = {**OFFICE, "faceplate_peripheral": {}}
    k = _panel(mqtt_mod, tmp_path, gangs, {"DIAG_SECS": "60"})
    k.control = Flaky(gangs)
    k.control.down = {"gangbox_peripheral_1"}
    k.publish_discovery()
    now = [1000.0]
    monkeypatch.setattr(mqtt_mod.time, "time", lambda: now[0])
    sent, k.control.reads = len(k.c.published), []
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    for _ in range(5):
        now[0] += 1
        k._poll()
    assert k.control.reads.count("*") == 1  # six polls, one more look at the loads
    assert [t for t, _, _ in k.c.published[sent:] if t.endswith("/config")] == []  # nothing new
    now[0] += 60
    k._poll()
    assert k.control.reads.count("*") == 2
    assert "load_1" not in _lights(k)
    k.control.down = set()
    now[0] += 60
    k._poll()
    assert _lights(k)["load_1"]["name"] == "Wired light 2"


def test_nothing_is_read_again_when_the_discovery_read_every_load(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gangs = {**OFFICE, "faceplate_peripheral": {}}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Flaky(gangs)
    _poll(k, mqtt_mod, tmp_path, monkeypatch)  # before any discovery: that reads them first
    assert "*" not in k.control.reads
    k.publish_discovery()
    k.control.reads = []
    k._poll()
    k._poll()
    assert "*" not in k.control.reads


def test_kiosk_mode_reads_the_loads_again_too(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Commands are honoured in kiosk mode, so the loads have to become known there as well."""
    k = _panel(mqtt_mod, tmp_path, OFFICE, {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"})
    k.control = Flaky(OFFICE)
    k.control.down = {"*"}
    k.publish_discovery()
    _command(k, "load_1", {"state": "OFF"})
    assert k.control.applied == []
    k.control.down = set()
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    _command(k, "load_1", {"state": "OFF"})
    assert k.control.applied == [({"on": False}, "gangbox_peripheral_1")]
    assert _lights(k).get("load_1", {}) == {}  # still no light of ours in kiosk mode


def test_a_load_that_stops_reading_is_logged_once_and_looked_at_again(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    gangs = {**OFFICE, "faceplate_peripheral": {}}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Flaky(gangs)
    k.publish_discovery()
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    now = [1000.0]
    monkeypatch.setattr(mqtt_mod.time, "time", lambda: now[0])
    capsys.readouterr()
    k.control.down = {"gangbox_peripheral_1"}
    for _ in range(4):
        now[0] += 1
        k._poll()
    out = capsys.readouterr().out
    assert out.count("mqtt: gangbox_peripheral_1: OSError('bus timeout')") == 1  # not one a second
    assert _lights(k)["load_1"] != {}  # a load that cannot be read keeps its light
    # It reads again, fails again later: that is said again.
    k.control.down = set()
    now[0] += 1
    k._poll()
    k.control.down = {"gangbox_peripheral_1"}
    now[0] += 1
    k._poll()
    assert capsys.readouterr().out.count("mqtt: gangbox_peripheral_1: OSError") == 1


def test_a_load_that_became_always_on_between_discoveries_loses_its_light(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Switched to always-on in Brilliant's app while the bridge runs: it logged every second and
    the light stayed in Home Assistant with stale state until the next reconnect."""
    gangs = {**OFFICE, "faceplate_peripheral": {}}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Flaky(gangs)
    k.publish_discovery()
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    capsys.readouterr()
    gangs["gangbox_peripheral_1"] = ALWAYS_ON
    for _ in range(3):
        k._poll()
    assert capsys.readouterr().out.count("gangbox_peripheral_1") == 1
    assert _lights(k)["load_1"] == {}  # withdrawn
    assert _light("load_1") not in _recorded(mqtt_mod, k)
    assert _lights(k)["load"]["name"] == "Wired light"
    _command(k, "load_1", {"state": "OFF"})
    assert k.control.applied == []  # and never switched: that would cut its bulbs' power
