"""One table for every settings entity, one guard for retained commands, one path for every load.

The older settings entities (Screensaver, Day brightness, Night start, ...) were each written out
three times in ha-kiosk-mqtt.py; they are lines of its SETTINGS table now. What they publish must
not have changed: WAS and SHOWN below are what the hand-written code published, recorded from it
before it was removed. The panel's first wired load had code of its own next to the code for the
other loads; all of them go one way now, and a read that fails never costs a panel its light.

Plain pytest, no Home Assistant: the kiosk script is loaded by path, paho and the bus are stubs.
"""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import ALWAYS_ON, DIMMER, SWITCH
from tests.test_kiosk_discovery_withdraw import NODE
from tests.test_kiosk_ha_settings import _change, _configs, _send
from tests.test_kiosk_ha_settings import _panel as _settings_panel
from tests.test_kiosk_multi_load import (
    OFFICE,
    SINGLE_LOAD_LIGHT,
    Flaky,
    Recorder,
    _light,
    _lights,
    _panel,
    _poll,
    _states,
)
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)

BASE = f"brilliant_kiosk/{NODE}"

# ---------------------------------------------------------------- what the older entities were

# (component, what its discovery config held besides the ids, the topics and the category).
WAS = {
    "screensaver": ("switch", {"icon": "mdi:image-multiple", "name": "Screensaver"}),
    "night_mode": ("switch", {"icon": "mdi:weather-night", "name": "Night mode"}),
    "motion_wake": ("switch", {"icon": "mdi:motion-sensor", "name": "Motion wake"}),
    "motion_ends_screensaver": (
        "switch",
        {"icon": "mdi:image-off-outline", "name": "Motion ends screensaver"},
    ),
    "smart_dim": ("switch", {"icon": "mdi:brightness-auto", "name": "Smart dimming"}),
    "night_tint": ("switch", {"icon": "mdi:lightbulb-night", "name": "Night red tint"}),
    "day_level": (
        "number",
        {
            "icon": "mdi:brightness-7",
            "max": 15,
            "min": 1,
            "mode": "slider",
            "name": "Day brightness",
            "step": 1,
        },
    ),
    "idle_brightness": (
        "number",
        {
            "icon": "mdi:brightness-4",
            "max": 100,
            "min": 0,
            "mode": "slider",
            "name": "Idle brightness",
            "step": 1,
            "unit_of_measurement": "%",
        },
    ),
    "motion_stay_score": (
        "number",
        {
            "icon": "mdi:motion-sensor",
            "max": 100,
            "min": 15,
            "mode": "slider",
            "name": "Kiosk motion strength",
            "step": 1,
        },
    ),
    "night_tint_strength": (
        "number",
        {
            "icon": "mdi:palette",
            "max": 100,
            "min": 10,
            "mode": "slider",
            "name": "Night red tint strength",
            "step": 1,
            "unit_of_measurement": "%",
        },
    ),
    "motion_shows": (
        "select",
        {
            "icon": "mdi:walk",
            "name": "Motion shows",
            "options": ["nothing", "kiosk", "screensaver", "screensaver_then_kiosk"],
        },
    ),
    "night_source": (
        "select",
        {"icon": "mdi:calendar-clock", "name": "Night source", "options": ["clock", "entity"]},
    ),
    "text_scale": (
        "select",
        {"icon": "mdi:format-size", "name": "Text size", "options": ["1.0", "1.15", "1.25", "1.5"]},
    ),
    "tab_labels": (
        "select",
        {"icon": "mdi:tab", "name": "Tab names", "options": ["auto", "on", "off"]},
    ),
    "sleep_start": (
        "text",
        {
            "icon": "mdi:weather-night",
            "max": 5,
            "min": 5,
            "mode": "text",
            "name": "Night start",
            "pattern": "([01][0-9]|2[0-3]):[0-5][0-9]",
        },
    ),
    "sleep_end": (
        "text",
        {
            "icon": "mdi:weather-sunset-up",
            "max": 5,
            "min": 5,
            "mode": "text",
            "name": "Night end",
            "pattern": "([01][0-9]|2[0-3]):[0-5][0-9]",
        },
    ),
    "night_entity": (
        "text",
        {
            "icon": "mdi:toggle-switch-outline",
            "max": 255,
            "min": 0,
            "mode": "text",
            "name": "Night entity",
            "pattern": "([a-z0-9_]+\\.[a-z0-9_]+)?",
        },
    ),
}
SHOWN = [
    (
        {},
        {
            "day_level": "15",
            "idle_brightness": "100",
            "motion_ends_screensaver": "OFF",
            "motion_shows": "kiosk",
            "motion_stay_score": "60",
            "motion_wake": "ON",
            "night_entity": "",
            "night_mode": "ON",
            "night_source": "clock",
            "night_tint": "OFF",
            "night_tint_strength": "100",
            "screensaver": "ON",
            "sleep_end": "06:30",
            "sleep_start": "21:00",
            "smart_dim": "ON",
            "tab_labels": "auto",
            "text_scale": "1.0",
        },
    ),
    (
        {
            "SCREENSAVER": "0",
            "NIGHT_MODE": "0",
            "MOTION_WAKE": "off",
            "MOTION_ENDS_SCREENSAVER": "1",
            "SMART_DIM": "0",
            "NIGHT_TINT": "1",
            "DAY_LEVEL": "9",
            "IDLE_BRIGHTNESS": "20",
            "MOTION_STAY_SCORE": "45",
            "NIGHT_TINT_STRENGTH": "40",
            "MOTION_SHOWS": "screensaver_then_kiosk",
            "NIGHT_SOURCE": "entity",
            "TEXT_SCALE": "1.25",
            "TAB_LABELS": "off",
            "SLEEP_START": "22:15",
            "SLEEP_END": "07:00",
            "NIGHT_ENTITY": "switch.sleep_mode",
        },
        {
            "day_level": "9",
            "idle_brightness": "20",
            "motion_ends_screensaver": "ON",
            "motion_shows": "screensaver_then_kiosk",
            "motion_stay_score": "45",
            "motion_wake": "OFF",
            "night_entity": "switch.sleep_mode",
            "night_mode": "OFF",
            "night_source": "entity",
            "night_tint": "ON",
            "night_tint_strength": "40",
            "screensaver": "OFF",
            "sleep_end": "07:00",
            "sleep_start": "22:15",
            "smart_dim": "OFF",
            "tab_labels": "off",
            "text_scale": "1.25",
        },
    ),
    (
        {
            "SCREENSAVER": "1",
            "NIGHT_MODE": "1",
            "MOTION_WAKE": "always",
            "MOTION_ENDS_SCREENSAVER": "0",
            "SMART_DIM": "1",
            "NIGHT_TINT": "0",
            "DAY_LEVEL": "1",
            "IDLE_BRIGHTNESS": "0",
            "MOTION_STAY_SCORE": "15",
            "NIGHT_TINT_STRENGTH": "10",
            "MOTION_SHOWS": "screensaver",
            "NIGHT_SOURCE": "clock",
            "TEXT_SCALE": "1.3",
            "TAB_LABELS": "on",
            "SLEEP_START": "00:00",
            "SLEEP_END": "23:59",
            "NIGHT_ENTITY": "",
        },
        {
            "day_level": "1",
            "idle_brightness": "0",
            "motion_ends_screensaver": "OFF",
            "motion_shows": "screensaver",
            "motion_stay_score": "15",
            "motion_wake": "ON",
            "night_entity": "",
            "night_mode": "ON",
            "night_source": "clock",
            "night_tint": "OFF",
            "night_tint_strength": "10",
            "screensaver": "ON",
            "sleep_end": "23:59",
            "sleep_start": "00:00",
            "smart_dim": "ON",
            "tab_labels": "on",
            "text_scale": "1.25",
        },
    ),
    (
        {
            "SCREENSAVER": "yes",
            "NIGHT_MODE": "",
            "MOTION_WAKE": "0",
            "MOTION_ENDS_SCREENSAVER": "true",
            "SMART_DIM": "on",
            "NIGHT_TINT": "2",
            "DAY_LEVEL": "40",
            "IDLE_BRIGHTNESS": "250",
            "MOTION_STAY_SCORE": "5",
            "NIGHT_TINT_STRENGTH": "x",
            "MOTION_SHOWS": "sideways",
            "NIGHT_SOURCE": "Entity",
            "TEXT_SCALE": "big",
            "TAB_LABELS": "AUTO",
            "SLEEP_START": "9pm",
            "SLEEP_END": "24:00",
            "NIGHT_ENTITY": "not an entity",
        },
        {
            "day_level": "40",
            "idle_brightness": "100",
            "motion_ends_screensaver": "OFF",
            "motion_shows": "kiosk",
            "motion_stay_score": "15",
            "motion_wake": "OFF",
            "night_entity": "",
            "night_mode": "OFF",
            "night_source": "clock",
            "night_tint": "OFF",
            "night_tint_strength": "100",
            "screensaver": "OFF",
            "smart_dim": "OFF",
            "tab_labels": "auto",
            "text_scale": "1.0",
        },
    ),
    (
        {
            "MOTION_WAKE": "sometimes",
            "DAY_LEVEL": "bright",
            "IDLE_BRIGHTNESS": "007",
            "MOTION_STAY_SCORE": "101",
            "NIGHT_TINT_STRENGTH": "000050",
            "TEXT_SCALE": "9",
            "SLEEP_START": "",
            "SLEEP_END": "6:30",
            "NIGHT_ENTITY": "light.a.b",
        },
        {
            "day_level": "bright",
            "idle_brightness": "7",
            "motion_ends_screensaver": "OFF",
            "motion_shows": "kiosk",
            "motion_stay_score": "100",
            "motion_wake": "ON",
            "night_entity": "",
            "night_mode": "ON",
            "night_source": "clock",
            "night_tint": "OFF",
            "night_tint_strength": "100",
            "screensaver": "ON",
            "smart_dim": "ON",
            "tab_labels": "auto",
            "text_scale": "1.5",
        },
    ),
]


@pytest.fixture
def panel(mqtt_mod: types.ModuleType, tmp_path: Path) -> Any:  # noqa: F811
    return _settings_panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER})


def test_every_older_entity_is_a_line_of_the_table(panel: Any) -> None:
    table = panel.mod.SETTING_BY_KEY
    assert {key: table[key].kind for key in WAS} == {key: was[0] for key, was in WAS.items()}


def _explained(panel_mod: Any, component: str, key: str) -> dict[str, str]:
    """Where the explanation is: beside a switch's state with what else that says, else in a
    template."""
    if component == "switch":
        return {"json_attributes_topic": f"{BASE}/{key}/attributes"}
    says = panel_mod.SETTING_BY_KEY[key].says
    assert says
    return {
        "json_attributes_topic": f"{BASE}/{key}",
        "json_attributes_template": json.dumps({"explanation": says}),
    }


@pytest.mark.parametrize("env", [{}, {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"}])
def test_the_older_entities_are_discovered_exactly_as_they_were(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    env: dict[str, str],
) -> None:
    k = _settings_panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER}, env)
    configs = _configs(k)
    device = configs[("sensor", "display_state")]["device"]
    for key, (component, rest) in WAS.items():
        assert configs[(component, key)] == {
            "unique_id": f"{NODE}_{key}",
            "object_id": f"{NODE}_{key}",
            "availability_topic": f"{BASE}/availability",
            "device": device,
            "state_topic": f"{BASE}/{key}",
            "command_topic": f"{BASE}/{key}/set",
            "entity_category": "config",
            **_explained(panel_mod=mqtt_mod, component=component, key=key),
            **rest,
        }, key
        assert f"homeassistant/{component}/{NODE}/{key}/config" in k.c.configs()
    # Each of them once, under the component it always had.
    assert not [c for c, key in configs if key in WAS and c != WAS[key][0]]


@pytest.mark.parametrize(
    ("settings", "shown"), SHOWN, ids=["unset", "set", "set-2", "odd", "odd-2"]
)
@pytest.mark.parametrize("place", ["kiosk.env", "overrides.env"])
def test_the_older_entities_show_exactly_what_they_showed(
    panel: Any, settings: dict[str, str], shown: dict[str, str], place: str
) -> None:
    target = panel.kiosk_env if place == "kiosk.env" else Path(panel.mod.OVERRIDES)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("".join(f'{var}="{value}"\n' for var, value in settings.items()))
    panel.last = {}
    panel._poll_settings(panel._poll_display())
    assert {key: panel.last[key] for key in WAS if key in panel.last} == shown
    for key, state in shown.items():  # retained, on the topic it always had
        assert (f"{BASE}/{key}", state, True) in panel.c.published


# ---------------------------------------------------------------- a bad payload is refused


@pytest.mark.parametrize(
    ("key", "payload", "reason"),
    [
        ("screensaver", "yes", "not_an_option"),
        ("night_mode", "", "not_an_option"),
        ("motion_wake", "always", "not_an_option"),
        ("motion_ends_screensaver", "1", "not_an_option"),
        ("smart_dim", "true", "not_an_option"),
        ("night_tint", "red", "not_an_option"),
        ("day_level", "bright", "not_a_number"),
        ("idle_brightness", "", "not_a_number"),
        ("motion_stay_score", "nan", "not_a_number"),
        ("night_tint_strength", "1e999", "not_a_number"),
        ("motion_shows", "Kiosk", "not_an_option"),
        ("night_source", "sun", "not_an_option"),
        ("text_scale", "1.3", "not_an_option"),
        ("tab_labels", "", "not_an_option"),
        ("sleep_start", "9:00", "not_a_time"),
        ("sleep_end", "24:00", "not_a_time"),
        ("night_entity", "switch.a, switch.b", "not_an_entity"),
        ("night_entity", "switch." + "a" * 249, "not_an_entity"),  # 256 characters
    ],
)
def test_a_bad_payload_to_an_older_entity_is_refused_and_reported(
    panel: Any, key: str, payload: str, reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """They dropped such a payload without a word (a switch took whatever was not ON for off)."""
    _send(panel, key, payload)
    assert not Path(panel.mod.OVERRIDES).exists()
    assert panel.mod.restarts == []
    assert _change(panel) == ("refused", key, reason)
    assert (
        f"mqtt: {BASE}/{key}/set: refused ({reason}), the old value stays"
        in capsys.readouterr().out
    )
    assert (f"{BASE}/{key}", panel.last[key], True) in panel.c.published  # its state, said again


# ---------------------------------------------------------------- retained commands


def test_a_retained_press_does_not_wake_the_screen(panel: Any) -> None:
    woken: list[bool] = []
    panel.mod.wake_screen = lambda: woken.append(True)

    def press(retain: bool) -> None:
        message = types.SimpleNamespace(topic=f"{BASE}/wake/press", payload=b"PRESS", retain=retain)
        panel._on_message(None, None, message)

    press(retain=True)
    assert woken == []
    assert _change(panel) == ("refused", "wake", "retained_command")
    press(retain=False)
    assert woken == [True]
    # A message without the attribute (a test double) is not a retained one.
    panel._on_message(None, None, types.SimpleNamespace(topic=f"{BASE}/wake/press", payload=b""))
    assert woken == [True, True]


def test_a_retained_command_is_ignored_whatever_the_key(panel: Any) -> None:
    """One check for every <base>/<key>/set: also for a key that is no entity of this panel."""
    for key in ("firmware_updates_disabled", "no_such_entity", "load_name_0", "slider_target_1"):
        _send(panel, key, "ON", retain=True)
        assert _change(panel) == ("refused", key, "retained_command")
    assert panel.mod.restarts == []
    assert not Path(panel.mod.OVERRIDES).exists()
    # Home Assistant's own retained birth message is not a command.
    panel.c.published.clear()
    status = types.SimpleNamespace(topic="homeassistant/status", payload=b"online", retain=True)
    panel._on_message(None, None, status)
    assert panel.c.configs()  # the discovery was sent again


@pytest.mark.parametrize("retain", [True, False])
def test_a_light_command_is_applied_retained_or_not(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    retain: bool,
) -> None:
    """The wired lights alone take a retained command, as they always did."""
    k = _panel(mqtt_mod, tmp_path, OFFICE)
    k.control = Recorder(OFFICE)
    k.publish_discovery()
    for key, payload in (("load", {"state": "ON"}), ("load_1", {"brightness": 40})):
        message = types.SimpleNamespace(
            topic=f"{BASE}/{key}/set", payload=json.dumps(payload).encode(), retain=retain
        )
        k._on_message(None, None, message)
    assert k.control.applied == [
        ({"on": True}, "gangbox_peripheral_0"),
        ({"brightness": 40}, "gangbox_peripheral_1"),
    ]
    assert k.change == ("none", "", "")
    assert k.retained_said == ()


# ---------------------------------------------------------------- every load the same way


def test_the_loads_that_can_be_switched_are_one_map(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    gangs = {**OFFICE, "gangbox_peripheral_2": ALWAYS_ON, "gangbox_peripheral_3": SWITCH}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.publish_discovery()
    assert k.lights == {0: False, 1: True, 3: False}  # {gangbox: has a level}; not the always-on
    assert [mqtt_mod.light_key(n) for n in k.lights] == ["load", "load_1", "load_3"]
    assert [mqtt_mod.load_peripheral(n) for n in k.lights] == [
        "gangbox_peripheral_0",
        "gangbox_peripheral_1",
        "gangbox_peripheral_3",
    ]
    assert sorted(key for key, config in _lights(k).items() if config) == [
        "load",
        "load_1",
        "load_3",
    ]
    assert k.named == (0, 1, 3)


def test_a_single_load_panel_end_to_end(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gangs = {"gangbox_peripheral_0": {**DIMMER, "power": "134"}, "faceplate_peripheral": {}}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Recorder(gangs)
    k.publish_discovery()
    assert [(t, p) for t, p, _ in k.c.published if "/light/" in t] == [
        (_light("load"), SINGLE_LOAD_LIGHT)
    ]
    assert [t for t, p, _ in k.c.published if p == ""] == []
    assert f"homeassistant/text/{NODE}/load_name_0/config" in k.c.configs()
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    assert _states(k) == {"load/state": {"state": "ON", "brightness": 50}}
    published = {t.removeprefix(f"{BASE}/"): p for t, p, _ in k.c.published}
    assert (published["load_power"], published["motion"]) == ("13.4", "OFF")
    payload = json.dumps({"state": "OFF"}).encode()
    k._on_message(None, None, types.SimpleNamespace(topic=f"{BASE}/load/set", payload=payload))
    assert k.control.applied == [({"on": False}, "gangbox_peripheral_0")]


def test_a_panel_whose_only_load_is_always_on(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gangs = {"gangbox_peripheral_0": ALWAYS_ON, "faceplate_peripheral": {"movement_detected": "1"}}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Recorder(gangs)
    mqtt_mod.topics.add(_light("load"))  # published while it still was a dimmer
    k.publish_discovery()
    assert k.lights == {}
    assert _lights(k) == {"load": {}}  # read, and seen to have no `on`: withdrawn
    assert _light("load") not in mqtt_mod.common.read_topics(str(k.topics_file))
    configs = k.c.configs()
    assert f"homeassistant/sensor/{NODE}/load_power/config" in configs  # its sensors stay
    assert f"homeassistant/sensor/{NODE}/load_temperature/config" in configs
    assert not [t for t in configs if "/load_name_" in t]
    k.next_diag = 0.0
    gangs.update({"hardware_peripheral": {}, "homekit_peripheral": {}, "ble_peripheral": {}})
    monkeypatch.setattr(mqtt_mod, "BL", str(tmp_path / "no-backlight"))
    monkeypatch.setattr(mqtt_mod, "STATE_DIR", str(tmp_path / "state"))
    k.c.is_connected = lambda: True
    k.motion_until = 0.0
    k._poll()
    published = {t.removeprefix(f"{BASE}/"): p for t, p, _ in k.c.published}
    assert _states(k) == {}
    assert (published["load_power"], published["load_temperature"]) == ("66.5", "47")
    assert published["display_state"] == "unknown"
    assert published["motion"] == "ON"  # the panel's Motion sensor, whatever its load is
    payload = json.dumps({"state": "OFF"}).encode()
    k._on_message(None, None, types.SimpleNamespace(topic=f"{BASE}/load/set", payload=payload))
    assert k.control.applied == []  # never switched: that would cut the bulbs' power


def test_an_always_on_load_keeps_its_old_light_until_it_has_been_read(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its retained config is withdrawn on the strength of a read that shows no `on`, never on
    the strength of one that failed."""
    gangs = {"gangbox_peripheral_0": ALWAYS_ON, "faceplate_peripheral": {}}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Flaky(gangs)
    k.control.down = {"gangbox_peripheral_0"}
    k.publish_discovery()
    assert [t for t, p, _ in k.c.published if p == ""] == []
    assert (k.lights, k.lights_unread) == ({0: True}, {0})  # not read yet: the bridge's own load
    k.control.down = set()
    _poll(k, mqtt_mod, tmp_path, monkeypatch)  # read again from the poll loop
    assert _lights(k) == {"load": {}}
    assert (k.lights, k.lights_unread) == ({}, set())
    # Known to be always-on, and then unreadable: still no light, and nothing to say.
    k.control.down = {"gangbox_peripheral_0"}
    k.c.published.clear()
    k.publish_discovery()
    assert _lights(k) == {}
    assert (k.lights, k.lights_unread) == ({}, {0})


@pytest.mark.parametrize("answer", ["error", "nothing"])
def test_a_bus_that_cannot_be_asked_leaves_the_panel_its_light(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: str,
) -> None:
    """At the first start nothing is known of the loads: the bridge's own load is offered as it
    always was, and looked at again until the bus answers."""
    gangs = {"gangbox_peripheral_0": SWITCH, "faceplate_peripheral": {}}
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Flaky(gangs)
    if answer == "error":
        k.control.down = {"*", "gangbox_peripheral_0"}
    else:  # the bus answers, with a panel that has no peripherals at all
        monkeypatch.setattr(k.control, "peripherals", list)
        k.control.down = {"gangbox_peripheral_0"}
    k.publish_discovery()
    assert [(t, p) for t, p, _ in k.c.published if "/light/" in t] == [
        (_light("load"), SINGLE_LOAD_LIGHT)
    ]
    assert [t for t, p, _ in k.c.published if p == ""] == []
    assert (k.lights, k.lights_known) == ({0: True}, False)
    assert f"homeassistant/sensor/{NODE}/load_power/config" in k.c.configs()
    capsys.readouterr()
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    k._poll()
    out = capsys.readouterr().out
    assert out.count("mqtt: gangbox_peripheral_0: OSError('bus timeout')") == 1  # said once
    assert _states(k) == {}
    assert (f"{BASE}/motion", "OFF", True) in k.c.published  # the rest of the poll goes on
    assert (f"{BASE}/display_state", "unknown", True) in k.c.published
    # The bus answers: the load is read, and found to be a relay.
    monkeypatch.undo()
    k.control.down = set()
    k.next_lights = 0.0
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    assert (k.lights, k.lights_known) == ({0: False}, True)
    assert "brightness" not in _lights(k)["load"]
    assert _states(k) == {"load/state": {"state": "OFF"}}
    assert [t for t, p, _ in k.c.published if t.endswith("/config") and p == ""] == []


def test_the_first_load_is_kept_like_any_other_when_it_cannot_be_read(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(mqtt_mod, tmp_path, OFFICE)
    k.control = Flaky(OFFICE)
    k.publish_discovery()
    before = _lights(k)
    k.control.down = {"gangbox_peripheral_0"}
    k.c.published.clear()
    k.publish_discovery()
    assert _lights(k) == before  # the relay it was known to be, and the dimmer next to it
    assert [t for t, p, _ in k.c.published if p == ""] == []
    assert (k.lights, k.lights_unread, k.lights_known) == ({0: False, 1: True}, {0}, True)
    assert k.named == (0, 1)


def test_a_bridge_load_that_is_no_gangbox_goes_the_same_way(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BRIDGE_LOAD", "some_other_peripheral")
    gangs = {
        "some_other_peripheral": DIMMER,
        "gangbox_peripheral_0": SWITCH,
        "faceplate_peripheral": {},
    }
    k = _panel(mqtt_mod, tmp_path, gangs)
    k.control = Flaky(gangs)
    k.control.variables = lambda peripheral="x": dict(gangs[peripheral])
    k.publish_discovery()
    assert k.lights == {None: True, 0: False}
    lights = _lights(k)
    assert lights["load"] == json.loads(SINGLE_LOAD_LIGHT)
    assert (lights["load_0"]["name"], "brightness" in lights["load_0"]) == ("Wired light 1", False)
    assert k.named == (0,)  # LOAD_NAMES goes by gangbox: no entry for another peripheral
    _poll(k, mqtt_mod, tmp_path, monkeypatch)
    assert _states(k) == {
        "load/state": {"state": "ON", "brightness": 50},
        "load_0/state": {"state": "OFF"},
    }
    for key in ("load", "load_0"):
        payload = json.dumps({"state": "ON"}).encode()
        k._on_message(None, None, types.SimpleNamespace(topic=f"{BASE}/{key}/set", payload=payload))
    assert k.control.applied == [
        ({"on": True}, "some_other_peripheral"),
        ({"on": True}, "gangbox_peripheral_0"),
    ]
    # Gone from the panel (a successful read): withdrawn like any other load's light.
    del gangs["some_other_peripheral"]
    k.publish_discovery()
    assert _lights(k)["load"] == {}
    assert k.lights == {0: False}


def test_a_bridge_load_that_is_no_gangbox_is_offered_while_the_bus_cannot_be_asked(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BRIDGE_LOAD", "some_other_peripheral")
    k = _panel(mqtt_mod, tmp_path, {"some_other_peripheral": DIMMER})
    k.control = Flaky(k.control.gangs)
    k.control.down = {"*"}
    k.publish_discovery()
    assert [(t, p) for t, p, _ in k.c.published if "/light/" in t] == [
        (_light("load"), SINGLE_LOAD_LIGHT)
    ]
    assert [t for t, p, _ in k.c.published if p == ""] == []
    assert k.lights == {None: True}
