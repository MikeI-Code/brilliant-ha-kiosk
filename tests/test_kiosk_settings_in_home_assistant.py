"""Home Assistant's own MQTT integration takes every settings entity the panel publishes.

The other tests of the settings read the discovery configs as text. Here they go through Home
Assistant's real MQTT discovery (its broker connection is a mock), and a command from an entity
there goes back into the panel's service: what one side sends is what the other side takes.
"""

from __future__ import annotations

import importlib.util
import json
import types
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_fire_mqtt_message
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from tests.test_kiosk_discovery_withdraw import NODE
from tests.test_kiosk_firmware_updates import with_updater
from tests.test_kiosk_ha_settings import OFFICE, UNSET, _overrides, _panel

ROOT = Path(__file__).resolve().parent.parent
BASE = f"brilliant_kiosk/{NODE}"


@pytest.fixture
def expected_lingering_timers() -> bool:
    """Home Assistant's MQTT client keeps a timer of its own until it is unloaded."""
    return True


@pytest.fixture
def mod(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> types.ModuleType:
    """ha-kiosk-mqtt.py with the real paho (Home Assistant needs it too), and systemctl recorded."""
    spec = importlib.util.spec_from_file_location(
        "ha_kiosk_mqtt_in_home_assistant", ROOT / "kiosk" / "ha-kiosk-mqtt.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "OVERRIDES", str(tmp_path / "var" / "overrides.env"))
    calls: list[list[str]] = []
    monkeypatch.setattr(
        module, "subprocess", types.SimpleNamespace(run=lambda cmd, **_: calls.append(cmd))
    )
    module.restarts = calls
    module.RESTART_GAP = 0.0  # each change restarts at once: no timer thread is left behind
    return module


async def _deliver(hass: HomeAssistant, panel: Any) -> None:
    """Hand Home Assistant everything the panel published since the last call."""
    published, panel.c.published[:] = list(panel.c.published), []
    for topic, payload, _retain in published:
        async_fire_mqtt_message(hass, topic, payload)
    await hass.async_block_till_done()


def _entity(hass: HomeAssistant, kind: str, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(kind, "mqtt", f"{NODE}_{key}")
    assert entity_id, f"Home Assistant has no {kind} for {key}"
    return entity_id


async def _to_panel(hass: HomeAssistant, mqtt_mock: MqttMockHAClient, panel: Any) -> list[str]:
    """Pass what Home Assistant published on to the panel; returns the topics."""
    await hass.async_block_till_done()
    sent = [call.args for call in mqtt_mock.async_publish.call_args_list]
    mqtt_mock.async_publish.reset_mock()
    for topic, payload, *_ in sent:
        message = types.SimpleNamespace(topic=topic, payload=str(payload).encode(), retain=False)
        panel._on_message(None, None, message)
    panel._poll_settings()
    await _deliver(hass, panel)
    return [topic for topic, *_ in sent]


@pytest.fixture
async def panel(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, mod: types.ModuleType, tmp_path: Path
) -> Any:
    """A panel with two gangs and touch sliders, discovered by Home Assistant."""
    k = _panel(mod, tmp_path, OFFICE, strips=True)
    k.publish_discovery()
    await _deliver(hass, k)  # the entities first: there is no broker here to keep a state for them
    k.c.publish(f"{BASE}/availability", "online", retain=True)
    k._poll_settings()
    await _deliver(hass, k)
    return k


async def test_home_assistant_makes_an_entity_of_every_setting(
    hass: HomeAssistant, panel: Any, mod: types.ModuleType
) -> None:
    for s in mod.SETTINGS:
        if s.key in mod.IMX6_ONLY:  # this panel is an i350
            assert not er.async_get(hass).async_get_entity_id(s.kind, "mqtt", f"{NODE}_{s.key}")
            continue
        state = hass.states.get(_entity(hass, s.kind, s.key))
        assert state, s.key
        shown = UNSET[s.key].lower() if s.kind == "switch" else UNSET[s.key]
        shown = dict(zip(s.options, s.names, strict=False)).get(shown, shown)
        assert state.state == shown, s.key
        assert state.attributes["explanation"] == s.says, s.key
        assert state.attributes["friendly_name"].endswith(s.name), s.key
        entry = er.async_get(hass).async_get(state.entity_id)
        assert entry and entry.entity_category == "config", s.key
    for n in (1, 2):
        assert hass.states.get(_entity(hass, "text", f"slider_target_{n}")).state == ""
        assert hass.states.get(_entity(hass, "select", f"slider_gang_{n}")).state == str(n)
        assert hass.states.get(_entity(hass, "text", f"slider_feed_{n}")).state == ""
    change = hass.states.get(_entity(hass, "sensor", "settings_change"))
    assert change and change.state == "none"
    assert (change.attributes["entity"], change.attributes["reason"]) == (None, None)


async def test_a_change_in_home_assistant_reaches_the_panel_and_comes_back(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, panel: Any
) -> None:
    calls = [
        ("number", "set_value", "dim_level", {"value": 7}, "DIM_LEVEL", "7", "7"),
        ("number", "set_value", "idle_dim_secs", {"value": 120}, "IDLE_DIM_SECS", "120", "120"),
        ("switch", "turn_off", "screensaver", {}, "SCREENSAVER", "0", "off"),
        ("switch", "turn_on", "kiosk_intercom", {}, "KIOSK_INTERCOM", "1", "on"),
        ("select", "select_option", "tab_labels", {"option": "off"}, "TAB_LABELS", "off", "off"),
        # Home Assistant's name for it there, the panel's own word here.
        ("select", "select_option", "screensaver_background", {"option": "Still Color/Gradient"},
         "SCREENSAVER_BACKGROUND", "color", "Still Color/Gradient"),
        ("text", "set_value", "sleep_start", {"value": "22:15"}, "SLEEP_START", "22:15", "22:15"),
        ("text", "set_value", "ha_photo_folder", {"value": "Kitchen"}, "HA_PHOTO_FOLDER", "Kitchen", "Kitchen"),
        ("text", "set_value", "tab_order", {"value": "home, küche"}, "TAB_ORDER", "home, küche", "home, küche"),
        ("select", "select_option", "start_tab", {"option": "Security"}, "START_TAB", "security", "Security"),
        ("text", "set_value", "slider_target_2", {"value": "Office"}, "SLIDER_TARGET_2", "Office", "Office"),
    ]  # fmt: skip
    for kind, service, key, data, var, written, shown in calls:
        entity_id = _entity(hass, kind, key)
        await hass.services.async_call(
            kind, service, {"entity_id": entity_id, **data}, blocking=True
        )
        assert await _to_panel(hass, mqtt_mock, panel) == [f"{BASE}/{key}/set"]
        assert _overrides(panel)[var] == written, key
        assert hass.states.get(entity_id).state == shown, key
        change = hass.states.get(_entity(hass, "sensor", "settings_change"))
        assert (change.state, change.attributes["entity"]) == ("applied", key)
    assert _overrides(panel)["SLIDER_GANG_2"] == "2"  # the load's gang came with its name
    assert hass.states.get(_entity(hass, "select", "slider_gang_2")).state == "2"


async def test_what_the_panel_refuses_shows_in_home_assistant(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, panel: Any
) -> None:
    camera = _entity(hass, "switch", "capture_video")
    assert hass.states.get(camera).attributes["needs_permission"] == "ALLOW_CAMERA"
    for key in ("kiosk_voice", "intercom_mic", "kiosk_capture"):
        microphone = hass.states.get(_entity(hass, "switch", key))
        assert microphone.attributes["needs_permission"] == "ALLOW_MIC", key
    await hass.services.async_call("switch", "turn_on", {"entity_id": camera}, blocking=True)
    await _to_panel(hass, mqtt_mock, panel)
    assert hass.states.get(camera).state == "off"
    assert _overrides(panel) == {}
    change = hass.states.get(_entity(hass, "sensor", "settings_change"))
    assert (change.state, change.attributes["entity"], change.attributes["reason"]) == (
        "refused",
        "capture_video",
        "not_allowed_on_this_panel",
    )
    panel.kiosk_env.write_text("KIOSK_VOICE=1\nALLOW_MIC=0\n")
    panel._poll_settings()
    await _deliver(hass, panel)
    voice = hass.states.get(_entity(hass, "switch", "kiosk_voice"))
    assert voice.state == "off"
    assert (voice.attributes["stored"], voice.attributes["blocked_by"]) == (
        "ON",
        "locked_by_allow_mic",
    )


async def test_home_assistant_checks_a_text_by_the_panels_pattern_first(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, panel: Any
) -> None:
    night = _entity(hass, "text", "sleep_start")
    for value in ("9pm", "24:00", "21:00 "):
        with pytest.raises((HomeAssistantError, ValueError)):
            await hass.services.async_call(
                "text", "set_value", {"entity_id": night, "value": value}, blocking=True
            )
    assert await _to_panel(hass, mqtt_mock, panel) == []
    assert json.loads(panel.last["settings_change/attributes"])["entity"] is None


async def test_what_home_assistant_shows_for_a_firmware_block_without_the_permission(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    panel: Any,
    mod: types.ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    brilliant = with_updater(panel, tmp_path, monkeypatch)

    async def look() -> Any:
        panel.next_updates = 0.0
        panel._poll_display()
        await _deliver(hass, panel)
        return hass.states.get(_entity(hass, "select", "firmware_update_block"))

    await look()
    panel.last.clear()  # a broker keeps all of these for the new entity; there is none here
    panel.said = None
    panel.c.publish(f"{BASE}/availability", "online", retain=True)
    state = await look()
    assert state.state == "allowed"
    assert state.attributes["options"] == ["allowed", "lighter block", "stronger block"]
    assert state.attributes["needs_permission"] == "ALLOW_FIRMWARE_BLOCK"
    text = state.attributes["explanation"]
    assert "gets no security fixes from Brilliant until you choose allowed again" in text
    assert "Removing the kiosk asks" in text

    async def choose(option: str) -> tuple[str, str, str | None]:
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": state.entity_id, "option": option},
            blocking=True,
        )
        await _to_panel(hass, mqtt_mock, panel)
        change = hass.states.get(_entity(hass, "sensor", "settings_change"))
        return (await look()).state, change.state, change.attributes["reason"]

    assert await choose("stronger block") == ("allowed", "refused", "not_allowed_on_this_panel")
    assert brilliant.runs is True
    panel.kiosk_env.write_text("ALLOW_FIRMWARE_BLOCK=1\n")
    assert await choose("stronger block") == ("stronger block", "applied", None)
    assert (await look()).attributes["needs_permission"] == ""
    assert await choose("allowed") == ("allowed", "applied", None)
    assert brilliant.runs is True
