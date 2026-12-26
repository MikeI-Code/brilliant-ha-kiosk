"""What a panel tells Home Assistant by itself: at connecting, at each look, and with settings files
that somebody damaged by hand.

Plain pytest: ha-kiosk-mqtt.py with paho and the bus as stand-ins.
"""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import DIMMER, Control
from tests.test_kiosk_discovery_withdraw import NODE, _kiosk_mqtt
from tests.test_kiosk_ha_settings import _change, _overrides, _panel, _send, _state
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)

BASE = f"brilliant_kiosk/{NODE}"


@pytest.fixture
def panel(mqtt_mod: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    """A one-gang panel with all of its peripherals and its files under ``tmp_path``."""
    backlight = tmp_path / "backlight"
    backlight.mkdir()
    (backlight / "brightness").write_text("1023\n")
    (backlight / "max_brightness").write_text("1023\n")
    for name in ("STATE_DIR", "SHADOW"):
        (tmp_path / name).mkdir()
        monkeypatch.setattr(mqtt_mod, name, str(tmp_path / name))
    monkeypatch.setattr(mqtt_mod, "BL", str(backlight))
    monkeypatch.setattr(mqtt_mod, "lan_ip", lambda *_: "192.0.2.1")
    monkeypatch.setattr(
        mqtt_mod, "decode_shelly", lambda value: {"aa:bb": {"battery": 90}} if value == "x" else {}
    )
    gang = {
        **DIMMER,
        "on": "1",
        "intensity": "500",
        "power": "134",
        "temperature": "41",
        "minimum_dim_level": "120",
        "maximum_dim_level": "990",
        "dimming_edge": "1",
        "min_dim_level_calibration_status": "2",
    }
    k = _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": gang}, {"MQTT_HOST": "broker"})
    k.control = Control(
        {
            "gangbox_peripheral_0": gang,
            "hardware_peripheral": {"cpu_temperature": "35", "current_release_tag": "v26.12.02.1"},
            "faceplate_peripheral": {
                "movement_detected": "1",
                "hottest_internal_temperature": "38",
                "enable_pir_motion_score": "1",
            },
            "homekit_peripheral": {"paired": "1", "adk_enabled": "0"},
            "ble_peripheral": {"shelly_sensor_readings": "x"},
        }
    )
    k.motion_until = 0.0
    k.c.is_connected = lambda: True
    k.publish_discovery()
    k.configs = {t: json.loads(p) for t, p, _ in k.c.published if t.endswith("/config") and p}
    k.c.published.clear()
    return k


# ---------- the connection ----------
def _connect(k: Any, *, failed: bool = False) -> list[str]:
    subscribed: list[str] = []
    client = types.SimpleNamespace(
        subscribe=subscribed.append, publish=k.c.publish, socket=lambda: None
    )
    k._on_connect(client, None, None, types.SimpleNamespace(is_failure=failed))
    return subscribed


def test_a_panel_that_connects_says_so_and_listens_for_its_commands(panel: Any) -> None:
    assert set(_connect(panel)) == {
        f"{BASE}/+/set",
        f"{BASE}/wake/press",
        "homeassistant/status",
        "brilliant_kiosk/+/availability",
        "brilliant_kiosk/mesh/offers/+",
        "brilliant_kiosk/mesh/+/set",
    }
    said = {topic: (payload, retain) for topic, payload, retain in panel.c.published}
    assert said[f"{BASE}/availability"] == ("online", True)
    assert said[f"{BASE}/kiosk_state"] == ("active", True)
    discovery, retain = said[f"{BASE}/discovery"]
    assert (json.loads(discovery), retain) == (
        {
            "state": "active",
            "device_id": "0123456789abcdef",
            "room": "Kitchen",
            "host": "192.0.2.1",
        },
        True,
    )
    assert set(panel.configs) <= set(said)  # the entities, at every connection
    assert Path(panel.mod.BASE_RECORD).read_text() == BASE  # for ha-kiosk-setup at an uninstall


def test_a_connection_that_was_refused_says_nothing(panel: Any) -> None:
    assert _connect(panel, failed=True) == []
    assert panel.c.published == []
    assert not Path(panel.mod.BASE_RECORD).exists()


@pytest.mark.parametrize(("env", "port"), [({}, 1883), ({"MQTT_PORT": "8883"}, 8883)])
def test_the_client_goes_to_the_broker_of_the_settings_and_leaves_its_last_will(
    mqtt_mod: types.ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
    port: int,
) -> None:
    calls: dict[str, Any] = {}

    class Client:
        def __init__(self, *_a: Any, **_k: Any) -> None: ...

        def __getattr__(self, name: str) -> Any:
            return lambda *a, **k: calls.setdefault(name, (a, k))

    monkeypatch.setattr(mqtt_mod.mqtt, "Client", Client, raising=False)
    monkeypatch.setattr(
        mqtt_mod.mqtt, "CallbackAPIVersion", types.SimpleNamespace(VERSION2=2), raising=False
    )
    monkeypatch.setattr(
        mqtt_mod,
        "threading",
        types.SimpleNamespace(Thread=lambda **_: types.SimpleNamespace(start=lambda: None)),
    )
    k = mqtt_mod.KioskMqtt(
        {"MQTT_HOST": "broker", "MQTT_USER": "u", "MQTT_PASSWORD": "p", **env},
        Control({}),
        {"device_id": "0123456789abcdef"},
    )
    k.start()
    assert calls["connect_async"][0] == ("broker", port)
    assert calls["username_pw_set"][0] == ("u", "p")
    assert calls["will_set"] == ((f"{BASE}/availability", "offline"), {"retain": True})


# ---------- the sensors ----------
def test_every_diagnostic_sensor_gets_its_value(panel: Any) -> None:
    panel._poll()
    said = {t.removeprefix(f"{BASE}/"): p for t, p, retain in panel.c.published if retain}
    expected = {
        "load_power": "13.4",
        "load_temperature": "41",
        "min_dim_level": "120",
        "max_dim_level": "990",
        "dimming_edge": "1",
        "dim_calibration": "success",
        "cpu_temperature": "35",
        "faceplate_temperature": "38",
        "firmware_version": "v26.12.02.1",
        "homekit_paired": "ON",
        "homekit_enabled": "OFF",
        "shelly_ble": "1",
        "shelly_ble/attributes": '{"sensors": {"aa:bb": {"battery": 90}}}',
        "motion": "ON",
        "backlight": "15",
    }
    assert {key: said.get(key) for key in expected} == expected
    assert "boot_time" in said


def test_every_entity_that_is_offered_has_a_state_that_is_published(panel: Any) -> None:
    """A renamed topic on one side leaves an entity in Home Assistant that is "unknown" for ever."""
    Path(panel.mod.STATE_DIR, "levels").write_text("10 8\n")
    panel._poll()
    said = {f"{BASE}/{key}" for key in panel.last}
    offered = {
        config[field]
        for config in panel.configs.values()
        for field in ("state_topic", "json_attributes_topic")
        if field in config and "/event/" not in field
    }
    events = {c["state_topic"] for t, c in panel.configs.items() if t.split("/")[1] == "event"}
    assert offered - events - said == set()


@pytest.mark.parametrize(
    ("mic", "camera", "state"),
    [
        (None, None, "open"),
        ("1", "Yes", "open"),
        (" No ", None, "mic_locked"),
        ("1", "off", "camera_locked"),
        ("locked", "0 # both", "mic_and_camera_locked"),
    ],
)
def test_the_privacy_sensor_says_what_is_locked(
    panel: Any, mic: str | None, camera: str | None, state: str
) -> None:
    locks = {"ALLOW_MIC": mic, "ALLOW_CAMERA": camera, "PANEL_GROUP": " bedrooms "}
    panel.env.update({key: value for key, value in locks.items() if value is not None})
    panel.publish_privacy()
    assert panel.last["privacy"] == state
    assert json.loads(panel.last["privacy/attributes"]) == {
        "mic": "locked" if "mic" in state else "allowed",
        "camera": "locked" if "camera" in state else "allowed",
        "group": "bedrooms",
    }


# ---------- damaged settings ----------
DAMAGED = b'DAY_LEVEL="9"\nROOM_NAME="K\xfcche"\nMIN_LEVEL="3"\n'


@pytest.mark.parametrize("file", ["KIOSK_ENV", "OVERRIDES"])
def test_one_damaged_line_does_not_take_the_other_settings_with_it(panel: Any, file: str) -> None:
    path = Path(getattr(panel.mod, file))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(DAMAGED)
    panel._poll()  # no exception: the poll goes on to the end
    assert (_state(panel, "day_level"), _state(panel, "min_level")) == ("9", "3")
    _send(panel, "photo_level", "7")
    assert _change(panel)[0] == "applied"
    assert _overrides(panel)["PHOTO_LEVEL"] == "7"
    if file == "OVERRIDES":  # written anew without the line that no reader can use
        path.read_text(encoding="utf-8")
        assert _overrides(panel) == {"DAY_LEVEL": "9", "MIN_LEVEL": "3", "PHOTO_LEVEL": "7"}


@pytest.mark.parametrize(
    ("line", "room_light"),
    [
        ("", "50"),
        ("DAY_LEVEL=bright", "50"),
        ("MIN_LEVEL=", "50"),
        ("DIAG_SECS=", "50"),
        ("DIAG_SECS=often", "50"),
        ("MOTION_CLEAR_SECS=soon", "50"),
        ("DAY_LEVEL=11", "83"),
        ("MIN_LEVEL=10", "0"),
        ("DAY_LEVEL=5", "500"),  # no range at all: no division by zero
    ],
)
def test_a_number_that_is_none_is_the_default_and_the_look_goes_on(
    panel: Any, line: str, room_light: str
) -> None:
    Path(panel.mod.KIOSK_ENV).write_text(line + "\n")
    key, _, value = line.partition("=")
    if key:
        panel.env[key] = value  # what the service itself was started with
    Path(panel.mod.STATE_DIR, "levels").write_text("10 8\n")
    panel._poll()
    assert panel.last["room_light"] == room_light
    assert panel.last["motion"] == "ON"
    assert "night_decided_by" in panel.last  # the last thing of a look


# ---------- the word that locks ----------
@pytest.mark.parametrize(
    ("value", "locked"),
    [
        (None, False),
        ("", False),
        (" ", False),
        ("1", False),
        ("ON", False),
        ("true", False),
        (" yes ", False),
        ("0", True),
        ("off", True),
        ("False", True),
        ("no", True),
        ("locked", True),
        ("0 # locked", True),
        ("2", True),
    ],
)
def test_anything_but_a_plain_yes_is_a_lock(
    mqtt_mod: types.ModuleType,  # noqa: F811
    value: str | None,
    locked: bool,
) -> None:
    assert mqtt_mod.common.denied(value) is locked


def test_a_new_panel_object_needs_no_file(mqtt_mod: types.ModuleType, tmp_path: Path) -> None:  # noqa: F811
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    k.publish_privacy()
    assert k.last["privacy"] == "open"
