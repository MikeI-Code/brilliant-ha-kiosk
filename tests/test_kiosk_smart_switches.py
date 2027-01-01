"""Brilliant's Smart Dimmers and Smart Plugs in Home Assistant.

They belong to no panel, and every panel reaches them over Bluetooth mesh. Home Assistant gets
an "Add" switch for each one found, off at first; turned on, it adds a light for a dimmer and a
switch for a plug. The panels that can read them offer to serve them, the first by name of those
connected does, and another takes over when it goes. Plain pytest with a stand-in for the bus.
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
from tests.test_kiosk_discovery_withdraw import _kiosk_mqtt
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)

RECESSED, HALL, HEATER = "0a" * 16, "0b" * 16, "0c" * 16
ROOT = "brilliant_kiosk"
LIGHT = "homeassistant/light/brilliant_mesh/{}/config"
PLUG = "homeassistant/switch/brilliant_mesh/{}/config"
ADD = "homeassistant/switch/brilliant_mesh/{}_added/config"
SWITCHES = {
    RECESSED: {"display_name": " Recessed ", "on": "0", "intensity": "410"},
    HALL: {"display_name": "", "on": "1"},
}
FIRST = "brilliant_000000000000"  # a panel whose name comes before any other's


class Mesh(Control):
    def __init__(self, gangs: dict[str, dict[str, str]]) -> None:
        super().__init__(gangs)
        self.switches: dict[str, dict[str, Any]] = {k: dict(v) for k, v in SWITCHES.items()}
        self.sent: list[tuple[dict[str, Any], str]] = []
        self.broken = False
        self.absent = False  # the bus has no mesh device
        self.garbled = False  # it lists them, but their values cannot be read

    def mesh(self) -> dict[str, dict[str, Any]] | None:
        if self.broken:
            raise OSError("bus")
        if self.garbled:
            return {i: {} for i in self.switches}
        return None if self.absent else self.switches

    def apply_mesh(self, req: dict[str, Any], switch: str) -> None:
        self.sent.append((req, switch))


def _with_mesh(mod: types.ModuleType, tmp_path: Path, env: dict[str, str] | None = None) -> Any:
    mod.MESH_ADDED = str(tmp_path / "var" / "mesh-added")
    k = _kiosk_mqtt(mod, tmp_path, env or {})
    k.control = Mesh({"gangbox_peripheral_0": DIMMER})
    k.mesh_connected = float("-inf")  # long ago, also on a computer that has just started
    return k


def _hear(k: Any, topic: str, payload: str, *, retain: bool = False) -> None:
    """A message of the broker's: what another panel said, or a command of Home Assistant's."""
    k._on_message(None, None, SimpleNamespace(topic=topic, payload=payload.encode(), retain=retain))


def _peer(k: Any, node: str, *, online: bool = True, offers: bool = True) -> None:
    _hear(k, f"{ROOT}/{node}/availability", "online" if online else "offline")
    _hear(k, f"{ROOT}/mesh/offers/{node}", "1" if offers else "")


def _said(k: Any) -> dict[str, Any]:
    """What the panel has published since the last look, by topic: the last word on each. All of it
    retained: else the devices are gone after the next restart of Home Assistant."""
    said = {topic: payload for topic, payload, _retain in k.c.published}
    assert [topic for topic, _payload, retain in k.c.published if not retain] == []
    k.c.published.clear()
    return said


def _serving(mod: types.ModuleType, tmp_path: Path, *added: str) -> Any:
    """A panel alone that has read the devices and serves them, with those named added; what it
    said is forgotten."""
    k = _with_mesh(mod, tmp_path)
    for i in added:
        _hear(k, f"{ROOT}/mesh/{i}/added", "ON", retain=True)  # what the broker kept
    k._poll_mesh()  # reads them: offers
    k._poll_mesh()  # its turn: serves
    _said(k)
    return k


def _steps_back(k: Any, mod: types.ModuleType) -> None:
    """So many looks in a row that show no device: the panel does not offer any more."""
    for _ in range(mod.MESH_FAILS):
        k._poll_mesh()


def _later(k: Any, seconds: float = 0) -> None:
    """That much time goes by, and a panel that stepped back looks again."""
    k.mesh_left_since -= seconds
    k.mesh_wait = 0.0
    k._poll_mesh()


class TwoPanels:
    """Two panels of one home, on one broker and one mesh. Their clock goes on by a second a look."""

    def __init__(
        self, mod: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *added: str
    ) -> None:
        self.now = 1000.0
        self.kept: dict[str, str] = {}  # what the broker keeps
        monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: self.now))
        self.first, self.second = self.panels = [_with_mesh(mod, tmp_path) for _ in range(2)]
        self.second.control.switches = self.first.control.switches
        for k, node in zip(self.panels, (FIRST, "brilliant_zzzzzzzzzzzz"), strict=True):
            k.node, k.base = node, f"{ROOT}/{node}"
            k.c = SimpleNamespace(publish=self.publish)
        for k in self.panels:
            self.publish(f"{k.base}/availability", "online", retain=True)
        for i in added:
            self.publish(f"{ROOT}/mesh/{i}/added", "ON", retain=True)
        self.looks(3)

    def publish(self, topic: str, payload: str, *, retain: bool) -> None:
        assert retain
        self.kept[topic] = payload
        if topic.startswith(f"{ROOT}/"):
            for k in self.panels:
                k._mesh_message(topic, payload, False)

    def available(self, topic: str) -> bool | None:
        """As Home Assistant sees the entity of that discovery topic; None: it has none."""
        config = self.kept.get(topic)
        if not config:
            return None
        return all(
            self.kept.get(a["topic"]) == "online" for a in json.loads(config)["availability"]
        )

    def looks(self, seconds: int) -> list[bool | None]:
        """So many seconds go by: whether the light was available after each."""
        seen = []
        for _ in range(seconds):
            self.now += 1
            for k in self.panels:
                k._poll_mesh()
            seen.append(self.available(LIGHT.format(RECESSED)))
        return seen


def test_the_first_by_name_of_those_connected_serves_them(mqtt_mod: types.ModuleType) -> None:  # noqa: F811
    serve = mqtt_mod.mesh_server
    assert serve({"b": True, "a": True}, {"a", "b"}) == "a"
    assert serve({"b": True, "a": False}, {"a", "b"}) == "b"  # the first one went away
    assert serve({"b": True, "a": True}, {"b"}) == "b"  # or does not offer to
    assert serve({"b": True}, {"a", "b"}) == "b"  # nothing heard of it: not connected
    assert serve({"a": False}, {"a"}) is None
    assert serve({}, set()) is None


def test_home_assistant_gets_a_switch_to_add_each_one_and_nothing_else_at_first(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path)
    k._poll_mesh()
    assert _said(k) == {f"{ROOT}/mesh/offers/{k.node}": "1"}  # it can read them: it offers
    k._poll_mesh()
    said = _said(k)
    add = json.loads(said[ADD.format(RECESSED)])
    assert add["name"] == "Add Recessed"
    assert add["unique_id"] == f"brilliant_mesh_{RECESSED}_added"  # whichever panel serves it
    assert add["entity_category"] == "config"
    assert add["state_topic"] == f"{ROOT}/mesh/{RECESSED}/added"
    assert add["command_topic"] == f"{ROOT}/mesh/{RECESSED}/added/set"
    # available while this panel is connected (its last will) and says that it serves
    assert add["availability"] == [
        {"topic": f"{ROOT}/{k.node}/availability"},
        {"topic": f"{ROOT}/{k.node}/mesh_serving"},
    ]
    assert add["availability_mode"] == "all"
    assert said[f"{ROOT}/{k.node}/mesh_serving"] == "online"
    hall = json.loads(said[ADD.format(HALL)])
    assert hall["name"] == "Add Brilliant switch"
    assert hall["device"] == add["device"]  # one device for all of them, of no panel
    assert said[f"{ROOT}/mesh/{RECESSED}/added"] == "OFF"
    assert said[f"{ROOT}/mesh/{HALL}/added"] == "OFF"
    # all off to start with: no light, no outlet, and no state of one
    assert set(said) == {
        ADD.format(RECESSED),
        ADD.format(HALL),
        f"{ROOT}/{k.node}/mesh_serving",
        f"{ROOT}/mesh/{RECESSED}/added",
        f"{ROOT}/mesh/{HALL}/added",
    }
    k._poll_mesh()
    assert _said(k) == {}  # nothing new: nothing said
    k.mesh_beat -= mqtt_mod.MESH_BEAT
    k._poll_mesh()
    assert _said(k) == {
        f"{ROOT}/mesh/offers/{k.node}": "1"
    }  # but that it is still there, now and then


def test_turning_its_switch_on_adds_a_light_and_off_takes_it_away(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path)
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON"}')
    assert k.control.sent == []  # not added: Home Assistant has no light to switch it with
    _hear(k, f"{ROOT}/mesh/{RECESSED}/added/set", "ON")
    k._poll_mesh()
    said = _said(k)
    light = json.loads(said[LIGHT.format(RECESSED)])
    assert light["name"] == "Recessed"
    assert (light["schema"], light["brightness"], light["brightness_scale"]) == ("json", True, 100)
    assert light["unique_id"] == f"brilliant_mesh_{RECESSED}"
    assert light["command_topic"] == f"{ROOT}/mesh/{RECESSED}/set"
    assert light["availability"][1] == {"topic": f"{ROOT}/{k.node}/mesh_serving"}
    assert light["device"] == json.loads(said[ADD.format(RECESSED)])["device"]
    assert said[f"{ROOT}/mesh/{RECESSED}/added"] == "ON"
    assert json.loads(said[f"{ROOT}/mesh/{RECESSED}/state"]) == {"state": "OFF", "brightness": 41}
    assert LIGHT.format(HALL) not in said  # the other one was not asked for
    assert f"{ROOT}/mesh/{HALL}/state" not in said
    assert Path(mqtt_mod.MESH_ADDED).read_text() == RECESSED + "\n"  # kept on the panel too

    _hear(k, f"{ROOT}/mesh/{RECESSED}/added/set", "OFF")
    k._poll_mesh()
    said = _said(k)
    assert said[LIGHT.format(RECESSED)] == ""  # out of Home Assistant at the next look
    assert said[f"{ROOT}/mesh/{RECESSED}/added"] == "OFF"
    assert json.loads(said[ADD.format(RECESSED)])["name"] == "Add Recessed"  # to add it again
    k._poll_mesh()
    assert _said(k) == {}  # and taken out once
    assert Path(mqtt_mod.MESH_ADDED).read_text() == ""
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON"}')
    assert k.control.sent == []


def test_a_switch_that_cannot_be_dimmed_is_a_light_without_a_brightness(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path, HALL)
    k.mesh_again = 0.0
    k._poll_mesh()
    said = _said(k)
    hall = json.loads(said[LIGHT.format(HALL)])
    assert hall["name"] == "Brilliant switch"
    assert "brightness" not in hall
    assert json.loads(said[f"{ROOT}/mesh/{HALL}/state"]) == {"state": "ON"}


def test_only_a_clear_word_adds_or_removes_one(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path, RECESSED)
    _hear(k, f"{ROOT}/mesh/{RECESSED}/added/set", "off")  # not Home Assistant's word
    _hear(k, f"{ROOT}/mesh/{RECESSED}/added/set", "")
    # kept by the broker and delivered again at every reconnect: of some other time
    _hear(k, f"{ROOT}/mesh/{RECESSED}/added/set", "OFF", retain=True)
    _hear(k, f"{ROOT}/mesh/{HALL}/added/set", "ON", retain=True)
    _hear(k, f"{ROOT}/mesh/{'0d' * 16}/added/set", "ON")  # no such device
    _hear(k, f"{ROOT}/mesh/not-an-id/added/set", "ON")
    # a serving panel hears its own words about what was added, and is not led by them
    _hear(k, f"{ROOT}/mesh/{RECESSED}/added", "OFF")
    k._poll_mesh()
    assert _said(k) == {}
    assert k.mesh[RECESSED][2] is True
    assert k.mesh[HALL][2] is False
    _hear(k, f"{ROOT}/mesh/{HALL}/added/set", "OFF")  # it was not added: nothing to take away
    k._poll_mesh()
    assert _said(k) == {}


def test_no_more_than_so_many_are_remembered_as_added(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path)
    mqtt_mod.MESH_MOST = 2
    for n in range(4):  # anyone on the broker can say this
        _hear(k, f"{ROOT}/mesh/{n:016x}/added", "ON", retain=True)
    assert len(k.mesh_added) == 2


def test_what_was_added_outlives_a_broker_that_forgot_it(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A broker that does not keep its retained messages over a restart: the panels say again
    what there is, and what was added is read from the panel's own file."""
    k = _serving(mqtt_mod, tmp_path, RECESSED)
    again = _with_mesh(mqtt_mod, tmp_path)  # the same panel after a restart: nothing heard
    again._poll_mesh()
    again._poll_mesh()
    said = _said(again)
    assert said[f"{ROOT}/mesh/{RECESSED}/added"] == "ON"
    assert LIGHT.format(RECESSED) in said
    assert k.mesh == again.mesh
    # a file with something else in it adds nothing
    Path(mqtt_mod.MESH_ADDED).write_text(f"not-an-id\n{HALL}\n\n")
    assert mqtt_mod.read_added(mqtt_mod.MESH_ADDED) == {HALL}
    # and a file that cannot be written is said, not fatal
    Path(mqtt_mod.MESH_ADDED).unlink()
    Path(mqtt_mod.MESH_ADDED).mkdir()
    _hear(again, f"{ROOT}/mesh/{HALL}/added/set", "ON")
    assert "mesh-added" in capsys.readouterr().out
    assert HALL in again.mesh_added


def test_a_smart_plug_is_a_switch_for_home_assistant_and_not_a_light(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """It may feed anything. A wall switch that cannot be dimmed stays a light."""
    k = _with_mesh(mqtt_mod, tmp_path)
    k.control.switches[HEATER] = {"display_name": "Heater", "on": "1", "is_plug": True}
    _hear(k, f"{ROOT}/mesh/{HEATER}/added", "ON", retain=True)
    k._poll_mesh()
    k._poll_mesh()
    said = _said(k)
    assert LIGHT.format(HEATER) not in said
    plug = json.loads(said[PLUG.format(HEATER)])
    assert (plug["name"], plug["device_class"]) == ("Heater", "outlet")
    assert plug["unique_id"] == f"brilliant_mesh_{HEATER}"
    assert plug["device"] == json.loads(said[ADD.format(HEATER)])["device"]
    # what it says of its state is what the discovery tells Home Assistant to look for
    assert plug["value_template"] == "{{ value_json.state }}"
    assert json.loads(said[plug["state_topic"]])["state"] == plug["state_on"]
    for command in (plug["payload_off"], plug["payload_on"]):
        _hear(k, plug["command_topic"], command)
    assert k.control.sent == [({"on": False}, HEATER), ({"on": True}, HEATER)]
    _hear(k, f"{ROOT}/mesh/{HEATER}/added/set", "OFF")
    k._poll_mesh()
    assert _said(k)[PLUG.format(HEATER)] == ""
    _hear(k, f"{ROOT}/mesh/{HEATER}/added/set", "ON")
    k._poll_mesh()
    assert json.loads(_said(k)[PLUG.format(HEATER)])["name"] == "Heater"
    del k.control.switches[HEATER]  # removed in Brilliant's app
    for _ in range(mqtt_mod.MESH_GONE):
        k._poll_mesh()
    said = _said(k)
    assert (said[PLUG.format(HEATER)], said[ADD.format(HEATER)]) == ("", "")
    assert LIGHT.format(HEATER) not in said


def test_a_panel_just_connected_waits_for_the_others_words(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path, RECESSED)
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
        f"{ROOT}/mesh/+/added",
        f"{ROOT}/mesh/+/added/set",
    }
    said = {topic: payload for topic, payload, _retain in k.c.published}
    k.c.published.clear()
    # what it said before it restarted is taken back: it neither offers nor serves yet
    assert said[f"{ROOT}/mesh/offers/{k.node}"] == ""
    assert said[f"{ROOT}/{k.node}/mesh_serving"] == "offline"
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON"}')
    assert k.control.sent == []
    assert time.monotonic() - k.mesh_connected < 5  # the wait starts when the connection stands
    k._poll_mesh()
    assert _said(k) == {}
    k.mesh_connected -= mqtt_mod.MESH_SETTLE
    k._poll_mesh()
    assert _said(k) == {f"{ROOT}/mesh/offers/{k.node}": "1"}
    k._poll_mesh()
    said = _said(k)
    assert said[f"{ROOT}/{k.node}/mesh_serving"] == "online"
    assert LIGHT.format(RECESSED) in said


def test_a_connection_that_failed_changes_nothing(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path, RECESSED)
    k.env["MQTT_HOST"] = "broker.invalid"
    k._on_connect(None, None, None, SimpleNamespace(is_failure=True))
    assert _said(k) == {}
    assert RECESSED in k.mesh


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
    assert f"{ROOT}/{k.node}/mesh_serving" not in said  # not this panel's to say
    _hear(k, f"{ROOT}/mesh/{RECESSED}/added/set", "ON")  # the other one carries it out,
    assert not k.mesh_added
    _hear(k, f"{ROOT}/mesh/{RECESSED}/added", "ON")  # and says so: this one remembers it
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON"}')
    assert k.control.sent == []
    _hear(k, f"{ROOT}/{FIRST}/availability", "offline")  # the broker's last will of that panel
    k._poll_mesh()
    said = _said(k)
    assert json.loads(said[LIGHT.format(RECESSED)])["availability"] == [
        {"topic": f"{ROOT}/{k.node}/availability"},
        {"topic": f"{ROOT}/{k.node}/mesh_serving"},
    ]
    assert f"{ROOT}/mesh/{RECESSED}/state" in said
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON", "brightness": 40}')
    assert k.control.sent == [({"brightness": 40}, RECESSED)]
    _peer(k, FIRST)  # back, and it offers again: its turn
    k._poll_mesh()
    # handed over: nothing goes unavailable
    assert f"{ROOT}/{k.node}/mesh_serving" not in _said(k)
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "OFF"}')
    assert len(k.control.sent) == 1
    _hear(k, f"{ROOT}/mesh/{RECESSED}/added", "OFF")  # taken out again by the other one
    assert k.mesh_added == set()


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
    assert ADD.format(RECESSED) not in _said(k)
    k.peers_offer[FIRST] -= mqtt_mod.MESH_STALE
    k._poll_mesh()
    assert ADD.format(RECESSED) in _said(k)


def test_commands_go_to_that_device_and_to_no_other(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path, RECESSED)
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON", "brightness": 40}')
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "OFF"}')
    assert k.control.sent == [({"brightness": 40}, RECESSED), ({"on": False}, RECESSED)]
    _hear(k, f"{ROOT}/mesh/{HALL}/set", '{"state": "ON"}')  # found, but not added
    _hear(k, f"{ROOT}/mesh/{'0d' * 16}/set", '{"state": "ON"}')  # no such device
    _hear(k, f"{ROOT}/mesh/offers/set", '{"state": "ON"}')  # nor is this one
    _hear(k, f"{ROOT}/mesh/{RECESSED}/else", '{"state": "ON"}')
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
    which is not the same as every device taken out of the home."""
    k = _serving(mqtt_mod, tmp_path, RECESSED)
    switches = k.control.switches
    if fault == "broken":
        k.control.broken = True
    else:
        k.control.switches = {}
    capsys.readouterr()
    k._poll_mesh()
    k._poll_mesh()
    assert _said(k) == {}  # a hiccup: it stays, and nothing is taken away
    assert not k.mesh_left  # nor remembered for later
    k._poll_mesh()
    # the third time: no offer any more, and with no other panel the devices say so
    assert _said(k) == {
        f"{ROOT}/mesh/offers/{k.node}": "",
        f"{ROOT}/{k.node}/mesh_serving": "offline",
    }
    assert capsys.readouterr().out.count("Smart Dimmers and Smart Plugs") == 1  # said once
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
    assert LIGHT.format(RECESSED) in said
    assert said[f"{ROOT}/{k.node}/mesh_serving"] == "online"


def test_a_home_without_any_is_looked_at_now_and_then_and_nothing_is_said(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path)
    k.control.switches = {}
    looks: list[int] = []
    read = k.control.mesh
    k.control.mesh = lambda: looks.append(1) or read()
    for _ in range(10):
        k._poll_mesh()
    assert len(looks) == mqtt_mod.MESH_FAILS  # then it waits before the next look
    assert _said(k) == {}
    assert capsys.readouterr().out == ""
    k.control.broken = True  # a bus that cannot be read at all is said, once
    k.mesh_fails = 0
    k.mesh_wait = 0.0
    k._poll_mesh()
    k._poll_mesh()
    assert capsys.readouterr().out.count("Smart Dimmers and Smart Plugs: bus") == 1


def test_stepping_back_leaves_the_devices_available_when_another_panel_is_there(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path)
    _peer(k, "brilliant_zzzzzzzzzzzz")
    k.control.broken = True
    _steps_back(k, mqtt_mod)
    assert _said(k) == {f"{ROOT}/mesh/offers/{k.node}": ""}


def test_with_two_panels_the_last_one_removed_is_unavailable_at_once_and_goes_later(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The serving panel leaves them to the other one, which finds none either: then no panel
    serves them, and the first one's word that it does must not stay."""
    home = TwoPanels(mqtt_mod, tmp_path, monkeypatch, RECESSED)
    assert home.looks(1) == [True]
    home.first.control.switches.clear()
    seen = home.looks(10)  # both have a few looks each
    assert seen[-1] is False
    assert home.available(ADD.format(HALL)) is False
    assert set(home.looks(mqtt_mod.MESH_NONE - 30)) == {False}
    home.looks(60)
    for topic in (LIGHT.format(RECESSED), ADD.format(RECESSED), ADD.format(HALL)):
        assert home.kept[topic] == ""


@pytest.mark.parametrize("fault", ["broken", "absent", "garbled"])
def test_with_two_panels_that_cannot_read_them_they_are_unavailable_until_one_can(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    home = TwoPanels(mqtt_mod, tmp_path, monkeypatch, RECESSED)
    for k in home.panels:
        setattr(k.control, fault, True)
    assert home.looks(10)[-1] is False
    assert set(home.looks(2 * mqtt_mod.MESH_NONE)) == {False}  # and none is taken out
    setattr(home.second.control, fault, False)
    assert home.looks(mqtt_mod.MESH_STALE + 2)[-1] is True
    setattr(home.first.control, fault, False)  # its turn again, without a gap
    assert set(home.looks(2 * mqtt_mod.MESH_STALE)) == {True}
    assert home.first.mesh and not home.second.mesh


def test_a_panel_that_takes_over_keeps_them_available(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = TwoPanels(mqtt_mod, tmp_path, monkeypatch, RECESSED)
    home.first.control.broken = True
    assert set(home.looks(3 * mqtt_mod.MESH_STALE)) == {True}
    assert home.second.mesh and not home.first.mesh
    home.second.control.broken = True  # now this one too: no panel is left
    assert home.looks(mqtt_mod.MESH_FAILS)[-1] is False


def test_a_device_that_cannot_be_read_is_left_out_and_the_rest_goes_on(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path)
    k.control.switches[HALL] = {"display_name": None, "on": "1", "intensity": ""}
    k.control.switches["not an id"] = {"display_name": "x", "on": "1"}
    k._poll_mesh()
    k._poll_mesh()
    said = _said(k)
    assert ADD.format(RECESSED) in said
    assert ADD.format(HALL) not in said


def test_a_dimmer_without_a_top_level_counts_to_a_thousand(
    mqtt_mod: types.ModuleType,  # noqa: F811
) -> None:
    """Read on a Smart Dimmer: no `max_intensity_value`, levels of 750 and 800. A low level there
    is not on a scale of 100, as it may be for a wired load."""

    def level(v: dict[str, str]) -> int:
        found = mqtt_mod.mesh_switches({RECESSED: {"display_name": "x", "on": "1", **v}})
        return int(json.loads(found[RECESSED][2])["brightness"])

    assert level({"intensity": "750"}) == 75
    assert level({"intensity": "50"}) == 5
    assert level({"intensity": "50", "max_intensity_value": "100"}) == 50  # one that says so
    assert level({"intensity": "167", "max_intensity_value": ""}) == 17


def test_one_taken_out_of_the_home_goes_after_a_while_and_not_at_one_look(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path, HALL)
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
    assert (said[LIGHT.format(HALL)], said[ADD.format(HALL)]) == ("", "")
    assert said[ADD.format(RECESSED)]  # and what there is now is said again
    _hear(k, f"{ROOT}/mesh/{HALL}/set", '{"state": "ON"}')
    assert k.control.sent == []
    k.control.switches[HALL] = hall  # set up again in Brilliant's app: it is still added
    k._poll_mesh()
    assert LIGHT.format(HALL) in _said(k)


def test_the_last_one_taken_out_of_the_home_goes_too_but_only_after_a_long_while(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """With none left a look finds nothing, as when the bus has nothing to show for a moment. So
    the panel steps back first, and takes them out when the bus has listed none for a long time."""
    k = _serving(mqtt_mod, tmp_path, RECESSED)
    k.control.switches = {}  # both removed in Brilliant's app
    _steps_back(k, mqtt_mod)
    assert _said(k) == {
        f"{ROOT}/mesh/offers/{k.node}": "",
        f"{ROOT}/{k.node}/mesh_serving": "offline",
    }
    _later(k, mqtt_mod.MESH_NONE - 60)
    assert _said(k) == {}  # not yet
    capsys.readouterr()
    _later(k, mqtt_mod.MESH_NONE)
    # the light that was added and both "Add" switches; the other one had no light
    assert _said(k) == {LIGHT.format(RECESSED): "", ADD.format(RECESSED): "", ADD.format(HALL): ""}
    assert "none left, 2 taken out" in capsys.readouterr().out
    _later(k, mqtt_mod.MESH_NONE)
    assert _said(k) == {}  # once
    assert RECESSED in k._mesh_picks()  # set up again in Brilliant's app, it is still added


@pytest.mark.parametrize("fault", ["broken", "absent", "garbled"])
def test_a_bus_that_cannot_be_read_takes_none_out_however_long_it_lasts(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    fault: str,
) -> None:
    k = _serving(mqtt_mod, tmp_path, RECESSED)
    setattr(k.control, fault, True)
    _steps_back(k, mqtt_mod)
    _said(k)
    for _ in range(6):
        _later(k, mqtt_mod.MESH_NONE / 3)
    assert _said(k) == {}
    # read again, and it lists none: the time counts from here
    setattr(k.control, fault, False)
    k.control.switches = {}
    _later(k)
    assert _said(k) == {}
    _later(k, mqtt_mod.MESH_NONE)
    assert ADD.format(RECESSED) in _said(k)


def test_none_is_taken_out_while_another_panel_offers_to_serve_them(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """A panel that offers can read them: they are still in the home."""
    k = _serving(mqtt_mod, tmp_path, RECESSED)
    k.control.switches = {}
    _steps_back(k, mqtt_mod)
    _said(k)
    for _ in range(3):
        _peer(k, "brilliant_zzzzzzzzzzzz")  # its word, every few seconds
        _later(k, mqtt_mod.MESH_NONE)
    assert _said(k) == {}
    _peer(k, "brilliant_zzzzzzzzzzzz", offers=False)  # it found none either
    _later(k)
    assert _said(k) == {}  # the time counts from when nobody offers
    _later(k, mqtt_mod.MESH_NONE)
    assert ADD.format(RECESSED) in _said(k)


def test_those_that_come_back_stay_and_one_that_does_not_goes_as_any_other(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """The bus showed none for a while, or the last one was replaced by a new one."""
    k = _serving(mqtt_mod, tmp_path, RECESSED, HALL)
    switches = k.control.switches
    k.control.switches = {}
    _steps_back(k, mqtt_mod)
    k.control.switches = {RECESSED: switches[RECESSED]}  # one is back, the other is not
    _later(k, mqtt_mod.MESH_NONE - 60)  # reads them: offers
    _said(k)
    k._poll_mesh()  # serves
    said = _said(k)
    assert said[f"{ROOT}/{k.node}/mesh_serving"] == "online"
    assert said[LIGHT.format(RECESSED)] and said[LIGHT.format(HALL)]  # both stay for now
    for _ in range(mqtt_mod.MESH_GONE - 2):
        k._poll_mesh()
    assert _said(k) == {}
    k._poll_mesh()
    said = _said(k)
    assert (said[LIGHT.format(HALL)], said[ADD.format(HALL)]) == ("", "")
    assert said[LIGHT.format(RECESSED)]
    _later(k, mqtt_mod.MESH_NONE)
    assert _said(k) == {}  # nothing is left to take out later


def test_a_panel_told_to_keep_out_of_it_forgets_what_it_served(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path, RECESSED)
    k.control.switches = {}
    _steps_back(k, mqtt_mod)
    k.env["MESH_LIGHTS"] = "off"
    k._poll_mesh()
    k.env["MESH_LIGHTS"] = "on"
    _said(k)
    _later(k, mqtt_mod.MESH_NONE)
    assert _said(k) == {}


def test_a_restart_of_home_assistant_brings_them_back(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _serving(mqtt_mod, tmp_path, RECESSED)
    _hear(k, "homeassistant/status", "online")
    _said(k)
    k._poll_mesh()
    said = _said(k)
    assert ADD.format(RECESSED) in said
    assert LIGHT.format(RECESSED) in said
    assert f"{ROOT}/mesh/{RECESSED}/state" in said
    assert f"{ROOT}/mesh/{HALL}/added" in said
    _hear(k, "homeassistant/status", "offline")
    k._poll_mesh()
    assert _said(k) == {}


@pytest.mark.parametrize(
    "env",
    [
        {"MESH_LIGHTS": "off"},
        {"MESH_LIGHTS": " OFF "},
        {"MESH_LIGHTS": "0"},
        {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"},
    ],
)
def test_a_panel_told_to_keep_out_of_it_serves_none(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    env: dict[str, str],
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path, env)
    k.env["MQTT_HOST"] = "broker.invalid"
    mqtt_mod.lan_ip = lambda *_: "192.0.2.1"
    asked: set[str] = set()
    broker = SimpleNamespace(subscribe=asked.add, publish=k.c.publish, socket=lambda: None)
    k._on_connect(broker, None, None, SimpleNamespace(is_failure=False))
    assert not [topic for topic in asked if "mesh" in topic or topic == f"{ROOT}/+/availability"]
    said = {topic: payload for topic, payload, _retain in k.c.published if "mesh" in topic}
    # only that it neither offers nor serves, should it have done so before
    assert said == {f"{ROOT}/mesh/offers/{k.node}": "", f"{ROOT}/{k.node}/mesh_serving": "offline"}
    k.c.published.clear()
    k.mesh_connected -= mqtt_mod.MESH_SETTLE
    k._poll_mesh()
    k._poll_mesh()
    assert _said(k) == {}
    _hear(k, f"{ROOT}/mesh/{RECESSED}/added/set", "ON")
    _hear(k, f"{ROOT}/mesh/{RECESSED}/set", '{"state": "ON"}')
    assert k.control.sent == []


@pytest.mark.parametrize("value", [None, "", "on", "1", "auto"])
def test_a_panel_takes_part_unless_its_settings_say_off(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    value: str | None,
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path, {} if value is None else {"MESH_LIGHTS": value})
    k._poll_mesh()
    assert _said(k) == {f"{ROOT}/mesh/offers/{k.node}": "1"}


class _Stop(BaseException):
    """Ends a loop that has no end."""


def _loop(k: Any, mod: types.ModuleType, looks: int) -> list[float]:
    """The loop runs for so many looks; how long it waited after each."""
    waits: list[float] = []

    def sleep(secs: float) -> None:
        waits.append(secs)
        if len(waits) == looks:
            raise _Stop

    real = mod.time
    mod.time = SimpleNamespace(sleep=sleep, monotonic=time.monotonic, time=time.time)
    try:
        with pytest.raises(_Stop):
            k._mesh_loop()
    finally:
        mod.time = real
    return waits


def test_they_are_looked_at_every_second_apart_from_the_panels_own_polling(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The panel's own polling may wait as long as it likes: the offer to serve them, the looks a
    removed device is missing from, and the state after a command do not wait with it."""
    k = _with_mesh(mqtt_mod, tmp_path)
    k.c.is_connected = lambda: True
    looks: list[int] = []

    def look() -> None:
        looks.append(1)
        if len(looks) == 2:
            raise RuntimeError("out of the blue")

    k._poll_mesh = look
    assert _loop(k, mqtt_mod, 4) == [1, 1, 1, 1]
    assert len(looks) == 4  # a fault is said, and the next look comes all the same
    assert capsys.readouterr().out.count("Smart Dimmers and Smart Plugs: out of the blue") == 1

    k.motion_until, k.extra = 0.0, {}
    for name in ("faceplate", "hardware", "homekit", "ble"):
        k.control.gangs[f"{name}_peripheral"] = {"movement_detected": "0"}
    k._poll()
    assert len(looks) == 4  # not a part of the panel's own polling
    assert f"{ROOT}/{k.node}/load/state" in _said_any(k)

    k.c.is_connected = lambda: False
    _loop(k, mqtt_mod, 1)
    k.c.is_connected = lambda: True
    k.kiosk_only = True  # beside another integration, which has these devices itself
    _loop(k, mqtt_mod, 1)
    assert len(looks) == 4


def test_the_looks_start_with_the_service(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    k = _with_mesh(mqtt_mod, tmp_path, {"MQTT_HOST": "broker"})
    k.c.connect_async = lambda *_a, **_k: None
    k.c.loop_start = lambda: None
    started: list[Any] = []

    def thread(target: Any, daemon: bool) -> Any:
        assert daemon
        return SimpleNamespace(start=lambda: started.append(target))

    monkeypatch.setattr(mqtt_mod, "threading", SimpleNamespace(Thread=thread))
    k.start()
    assert started == [k._poll_loop, k._mesh_loop]


def _said_any(k: Any) -> set[str]:
    said = {topic for topic, _payload, _retain in k.c.published}
    k.c.published.clear()
    return said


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
    peripherals: dict[str, Any] = {
        n: SimpleNamespace(variables=v, peripheral_type=83 if n == HEATER else 27)
        for n, v in parts.items()
    }
    peripherals["missing"] = None
    device = SimpleNamespace(peripherals=peripherals)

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
    control.apply_mesh({"step": 9}, RECESSED)  # it is off: a step up from nothing
    control.apply_mesh({"toggle": True}, HALL)
    control.apply_mesh({"brightness": 40}, HALL)  # it has no level
    control.apply_mesh({}, HALL)
    assert calls == [
        (RECESSED, {"intensity": "400", "on": "1"}),  # a Smart Dimmer counts to 1000
        (RECESSED, {"intensity": "90", "on": "1"}),
        (HALL, {"on": "0"}),
        (HALL, {"on": "1"}),
    ]
    with pytest.raises(KeyError):
        control.apply_mesh({"on": True}, "0d" * 16)
    device.peripherals = {}
    assert control.mesh() == {}  # a mesh device that lists none
    device.peripherals = None
    assert control.mesh() == {}
    device = None
    assert control.mesh() is None  # no mesh device: nothing is known about them
    with pytest.raises(KeyError):
        control.apply_mesh({"on": True}, RECESSED)


def test_a_wired_load_is_still_written_on_its_own_scale(bridge: types.ModuleType) -> None:  # noqa: F811
    """The same requests as before the Smart Dimmers and Smart Plugs shared this code."""
    values = bridge.LoadControl._values
    old = {"on": True, "brightness": 50, "has_level": True, "max_level": 100}
    assert values({"brightness": 40}, old) == {"intensity": "40", "on": "1"}
    assert values({"step": -10}, old) == {"intensity": "40", "on": "1"}
    assert values({"step": -60}, old) == {"on": "0"}
    assert values({"toggle": True}, old) == {"on": "0"}
    assert values({"on": False}, old) == {"on": "0"}
    assert values({"brightness": 250}, {**old, "max_level": 1000}) == {
        "intensity": "1000",
        "on": "1",
    }
    assert values({}, old) == {}
