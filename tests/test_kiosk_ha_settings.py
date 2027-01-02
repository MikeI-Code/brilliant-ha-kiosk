"""The panel's settings as Home Assistant entities.

Screen timing and levels, the screensaver, capture and its camera, voice, intercom and the physical
touch sliders. One table in ha-kiosk-mqtt.py (SETTINGS) drives registration, validation, state and
what is restarted, and most tests here walk that table.

Plain pytest, no Home Assistant: the kiosk scripts are loaded by path, paho and the bus are stubs,
systemctl is recorded and never run. The QML is only read: there is no QML engine here.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import types
from pathlib import Path
from typing import Any

import pytest
from pybrilliantkiosk.env import KNOWN_KEYS

from tests.test_kiosk_always_on_load import ALWAYS_ON, DIMMER, Control
from tests.test_kiosk_dashboard_buttons import NODE as NODE_JS
from tests.test_kiosk_dashboard_buttons import _node
from tests.test_kiosk_discovery_withdraw import NODE, _kiosk_mqtt
from tests.test_kiosk_hardening import _functions
from tests.test_kiosk_i350 import _shell_function
from tests.test_kiosk_overrides import (
    mqtt_mod,  # noqa: F401  (fixture)
    set_override,
)
from tests.test_kiosk_settings_keys import _setup_keys

ROOT = Path(__file__).resolve().parent.parent
KIOSK = ROOT / "kiosk"
BASE = f"brilliant_kiosk/{NODE}"
# What restarts a unit: its count of starts is cleared first, so a run of changes is never refused.
DISPLAY = [
    ["systemctl", "reset-failed", "ha-kiosk-display"],
    ["systemctl", "restart", "ha-kiosk-display"],
]
UI = [["systemctl", "reset-failed", "ha-kiosk"], ["systemctl", "--no-block", "restart", "ha-kiosk"]]
STRIPS = {"event0": "brilliant_captouch", "event1": "Goodix Capacitive TouchScreen"}
OFFICE = {
    "gangbox_peripheral_0": {"display_name": "Back steps", "on": "0", "power": "0"},
    "gangbox_peripheral_1": {**DIMMER, "display_name": "Office"},
}
# Never to be set from Home Assistant: connection, secrets, who may reach the panel, the locks.
# (SECURITY_TAB is allowed: it only shows or hides the Security tab. SECURITY_ACCESS controls what the panel can do.)
NEVER = re.compile(
    r"HA_URL|TOKEN|MQTT_.*|KIOSK_MQTT|TZ|TZ_LOCAL|ALLOW_.*|.*_ALLOW|.*_PORT|.*_BIND|PANEL_GROUP"
    r"|SECURITY_(?!TAB$).*|.*_DIRS?|TOUCH_DEVICE"
)
needs_node = pytest.mark.skipif(NODE_JS is None, reason="node is not installed")


def on(unit: str) -> list[list[str]]:
    name = f"ha-kiosk-{unit}.service"
    return [
        ["systemctl", "enable", name],
        ["systemctl", "reset-failed", name],
        ["systemctl", "restart", name],
    ]


def off(unit: str) -> list[list[str]]:
    return [["systemctl", "disable", "--now", f"ha-kiosk-{unit}.service"]]


def _input_tree(root: Path, devices: dict[str, str]) -> Path:
    for event, name in devices.items():
        device = root / event / "device"
        device.mkdir(parents=True)
        (device / "name").write_text(name + "\n")
    return root


@pytest.fixture
def panel(mqtt_mod: types.ModuleType, tmp_path: Path) -> Any:  # noqa: F811
    """A panel with one dimmer and a touch slider; kiosk.env is ``panel.kiosk_env``."""
    return _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER}, strips=True)


def _panel(
    mod: types.ModuleType,
    tmp_path: Path,
    gangs: dict[str, dict[str, str]],
    env: dict[str, str] | None = None,
    *,
    strips: bool = False,
) -> Any:
    k = _kiosk_mqtt(mod, tmp_path, env or {})
    k.control = Control(gangs)
    k.mod = mod
    k.kiosk_env = tmp_path / "kiosk.env"
    mod.KIOSK_ENV = str(k.kiosk_env)
    tree = tmp_path / "input"
    tree.mkdir(exist_ok=True)
    mod.common.SYS_INPUT = str(_input_tree(tree, STRIPS) if strips else tree)
    # The panels here are i350s: an i.MX6 offers one setting less (the tests of that one say so).
    mod.common.backlight_max = lambda *_: 1023
    k.publish_discovery()
    k.c.published.clear()
    return k


def _send(k: Any, key: str, payload: str, *, retain: bool = False) -> None:
    message = types.SimpleNamespace(
        topic=f"{k.base}/{key}/set", payload=payload.encode(), retain=retain
    )
    k._on_message(None, None, message)


def _ready(k: Any, key: str) -> None:
    """Put into kiosk.env what the switch ``key`` needs before it can be switched on."""
    k.kiosk_env.write_text(NEEDS.get(key, ""))


def _overrides(k: Any) -> dict[str, str]:
    return dict(k.mod.read_env(k.mod.OVERRIDES))


def _state(k: Any, key: str) -> str:
    k._poll_settings()
    return str(k.last[key])


def _change(k: Any) -> tuple[str, str | None, str | None]:
    k._poll_settings()
    attrs = json.loads(k.last["settings_change/attributes"])
    return k.last["settings_change"], attrs["entity"], attrs["reason"]


def _configs(k: Any) -> dict[tuple[str, str], dict[str, Any]]:
    """Every discovery config a fresh discovery publishes, by (component, key); {} = withdrawn."""
    k.c.published.clear()
    k.publish_discovery()
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for topic, payload, retain in k.c.published:
        parts = topic.split("/")
        if topic.endswith("/config"):
            assert retain
            assert not (payload and found.get((parts[1], parts[3]))), f"{topic} published twice"
            found[(parts[1], parts[3])] = json.loads(payload) if payload else {}
    return found


def _sample(s: Any) -> list[tuple[str, str]]:
    """(payload, value written) pairs that one line of SETTINGS accepts."""
    if s.kind == "number":
        middle = (s.low + s.high) // 2
        return [(str(s.low), str(s.low)), (f"{middle}.0", str(middle)), (str(s.high), str(s.high))]
    if s.kind == "select":
        if s.reader == "nav":  # the first option is stored as an empty value
            return [(option, option) for option in s.options[1:]] + [(s.options[0], "")]
        return [(option, option) for option in s.options]
    if s.kind == "text":
        return {
            "nav_order": [("home, küche,security", "home, küche,security"), ("", "")],
            "sleep_start": [("22:15", "22:15"), ("00:00", "00:00")],
            "sleep_end": [("07:00", "07:00"), ("23:59", "23:59")],
            "night_entity": [("switch.sleep_mode_2", "switch.sleep_mode_2"), ("", "")],
            "light_sensor": [("sensor.hall_illuminance", "sensor.hall_illuminance"), ("", "")],
            "ha_photo_folder": [
                ("Kitchen", "Kitchen"),
                ("Rooms/Bobs", "Rooms/Bobs"),
                ("", ""),
            ],
            "screensaver_color": [
                ("#1b2a41", "#1b2a41"),
                ("theme", "theme"),
                ("#1B2A41 #5b7fa6 180", "#1B2A41 #5b7fa6 180"),
                ("#111111 #222222 #333333 #444444 359", "#111111 #222222 #333333 #444444 359"),
            ],
            "screensaver_gradient_color": [
                ("#1b2a41 #5b7fa6 90", "#1b2a41 #5b7fa6 90"),
                ("theme", "theme"),
            ],
            "screensaver_tint_color": [("#3a2410", "#3a2410")],
            "screensaver_stars_color": [("#6fb7ff", "#6fb7ff"), ("#FFFFFF", "#FFFFFF")],
            "screensaver_rain_color": [("#6fb7ff", "#6fb7ff")],
            "screensaver_snow_color": [("#6fb7ff", "#6fb7ff")],
        }[s.key]
    if s.reader == "word":
        return [("ON", "day"), ("OFF", "off")]
    return [("ON", "1"), ("OFF", "0")]


def _load() -> types.ModuleType:
    """ha-kiosk-mqtt.py for collecting parameters (paho stubbed for the import only)."""
    import importlib.util
    import sys

    stubs = {name: types.ModuleType(name) for name in ("paho", "paho.mqtt", "paho.mqtt.client")}
    stubs["paho.mqtt"].client = stubs["paho.mqtt.client"]  # type: ignore[attr-defined]
    before = {name: sys.modules.get(name) for name in stubs}
    sys.modules.update(stubs)
    try:
        spec = importlib.util.spec_from_file_location(
            "ha_kiosk_mqtt_table", KIOSK / "ha-kiosk-mqtt.py"
        )
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for name, old in before.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old
    return module


_MQTT = _load()
# The panel of these tests is an i350: what only an i.MX6 offers has tests of its own.
TABLE = [s for s in _MQTT.SETTINGS if s.key not in _MQTT.IMX6_ONLY]
KEYS = [s.key for s in TABLE]
# What every entity of the table shows on a panel where nothing was ever set.
UNSET = {
    "screensaver": "ON",
    "night_mode": "ON",
    "motion_wake": "ON",
    "motion_ends_screensaver": "OFF",
    "smart_dim": "ON",
    "day_level": "15",
    "sleep_start": "21:00",
    "sleep_end": "06:30",
    "night_source": "clock",
    "night_entity": "",
    "ha_photo_folder": "",
    "light_sensor": "",
    "text_scale": "1.0",
    "tab_labels": "auto",
    "security_tab": "ON",
    "capture_app": "ON",
    "nav_order": "",
    "nav_start": "first_nav_item",
    "idle_dim_secs": "300",
    "night_wake_secs": "180",
    "dim_level": "4",
    "photo_level": "12",
    "min_level": "5",
    "photo_secs": "15",
    "screensaver_weather": "ON",
    "screensaver_weather_position": "bottom_outer_right",
    "screensaver_weather_form": "large",
    "screensaver_clock": "ON",
    "screensaver_clock_position": "bottom_outer_left",
    "screensaver_clock_form": "large",
    "screensaver_date": "ON",
    "screensaver_date_position": "bottom_outer_left",
    "screensaver_date_form": "long",
    "screensaver_foreground": "panel",
    "screensaver_shade": "gradient",
    "screensaver_shade_gradient_level": "60",
    "screensaver_shade_shadow_level": "85",
    "screensaver_tint": "0",
    "screensaver_tint_color": "#000000",
    "screensaver_background": "photos",
    "screensaver_photos": "fallback",
    "screensaver_color": "#000000",
    "screensaver_gradient_look": "waves",
    "screensaver_gradient_color": "#0b1d3a #1f5f8b #6a3d7c 180",
    "screensaver_gradient_speed": "3",
    "screensaver_gradient_rate": "30",
    "screensaver_stars_trails": "off",
    "screensaver_stars_speed": "normal",
    "screensaver_stars_count": "normal",
    "screensaver_stars_color": "#ffffff",
    "screensaver_stars_rate": "30",
    "screensaver_rain_speed": "normal",
    "screensaver_rain_wind": "calm",
    "screensaver_rain_count": "normal",
    "screensaver_rain_color": "#a9c8f0",
    "screensaver_rain_rate": "30",
    "screensaver_snow_speed": "normal",
    "screensaver_snow_wind": "calm",
    "screensaver_snow_count": "normal",
    "screensaver_snow_color": "#ffffff",
    "screensaver_snow_rate": "30",
    "motion_clear_secs": "60",
    "kiosk_capture": "OFF",
    "capture_video": "OFF",
    "kiosk_voice": "OFF",
    "kiosk_intercom": "OFF",
    "intercom_mic": "OFF",
    "slider_overlay": "ON",
    "camera_wifi_first": "OFF",
    "brilliant_locks": "ON",
    "load_poll_secs": "10",
}
# What a change of each setting runs when the unit it belongs to is wanted (ON / a new value) and
# when it is not (OFF). With an empty kiosk.env: no lock, and no other feature switched on.
RUNS = {
    "screensaver": DISPLAY,
    "night_mode": DISPLAY,
    "motion_wake": DISPLAY,
    "motion_ends_screensaver": DISPLAY,
    "smart_dim": DISPLAY,
    "day_level": DISPLAY,
    "sleep_start": DISPLAY,
    "sleep_end": DISPLAY,
    "night_source": [],  # the bridge tells the UI (on_written)
    "night_entity": [],
    "ha_photo_folder": [],  # the bridge tells the photo sync (on_written)
    "light_sensor": [],  # ha-kiosk-ambient.py reads the files at every look
    "text_scale": DISPLAY,
    "tab_labels": DISPLAY,
    "security_tab": [],  # the UI reads this again when the file changes
    "capture_app": off("capture"),  # KIOSK_CAPTURE is not on
    "nav_order": [],
    "nav_start": [],
    "idle_dim_secs": DISPLAY,
    "night_wake_secs": DISPLAY,
    "dim_level": DISPLAY,
    "photo_level": DISPLAY,
    "min_level": [],
    "photo_secs": [],
    "screensaver_weather": [],  # Screensaver.qml reads these when it starts, and while it shows
    "screensaver_weather_position": [],
    "screensaver_weather_form": [],
    "screensaver_clock": [],
    "screensaver_clock_position": [],
    "screensaver_clock_form": [],
    "screensaver_date": [],
    "screensaver_date_position": [],
    "screensaver_date_form": [],
    "screensaver_foreground": [],
    "screensaver_shade": [],
    "screensaver_shade_gradient_level": [],
    "screensaver_shade_shadow_level": [],
    "screensaver_tint": [],
    "screensaver_tint_color": [],
    "screensaver_background": [],  # Screensaver.qml reads the files when it starts, and while it shows
    "screensaver_photos": DISPLAY,
    "screensaver_color": [],  # as screensaver_background
    "screensaver_gradient_look": [],
    "screensaver_gradient_color": [],
    "screensaver_gradient_speed": [],
    "screensaver_gradient_rate": [],
    "screensaver_stars_trails": [],
    "screensaver_stars_speed": [],
    "screensaver_stars_count": [],
    "screensaver_stars_color": [],
    "screensaver_stars_rate": [],
    "screensaver_rain_speed": [],
    "screensaver_rain_wind": [],
    "screensaver_rain_count": [],
    "screensaver_rain_color": [],
    "screensaver_rain_rate": [],
    "screensaver_snow_speed": [],
    "screensaver_snow_wind": [],
    "screensaver_snow_count": [],
    "screensaver_snow_color": [],
    "screensaver_snow_rate": [],
    "motion_clear_secs": [],
    "kiosk_capture": [*on("capture"), *UI],
    "capture_video": off("capture"),  # KIOSK_CAPTURE is not on: the unit stays off
    "kiosk_voice": on("voice"),
    "kiosk_intercom": on("intercom"),
    "intercom_mic": off("intercom"),  # KIOSK_INTERCOM is not on
    "slider_overlay": off("sliders"),  # no slider is set
    "camera_wifi_first": [],  # the bridge reads it while live video is open
    "brilliant_locks": [],  # the bridge reads it when the settings file is written
    "load_poll_secs": [],  # this service reads it at each poll
}
# What a switch needs in the settings before Home Assistant may switch it on.
NEEDS = {
    "capture_video": 'ALLOW_CAMERA="1"\n',
    "kiosk_capture": 'ALLOW_MIC="1"\n',
    "kiosk_voice": 'ALLOW_MIC="1"\n',
    "intercom_mic": 'ALLOW_MIC="1"\n',
}


# ---------------------------------------------------------------- the table itself


def test_the_table_is_complete_and_names_each_entity_once() -> None:
    assert KEYS == list(UNSET) == list(RUNS)
    assert len({s.var for s in TABLE}) == len(TABLE)
    assert len({s.name for s in TABLE}) == len(TABLE)
    for s in TABLE:
        assert s.kind in ("number", "select", "switch", "text")
        if s.kind == "text":
            assert s.low <= s.high
            assert re.fullmatch(s.pattern, s.default)
            assert s.refusal
        assert re.fullmatch(r"[a-z][a-z0-9_]*", s.key)
        assert not s.key.endswith(
            "_page"
        )  # only the switches of dashboard pages end like this (PAGE_KEY)
        if s.kind == "number":
            assert s.low < s.high
            assert s.low <= int(s.default) <= s.high
        if s.kind == "select":
            assert s.default in s.options
            # Home Assistant shows a select whose state is this word, in any case, as unknown.
            assert "none" not in [option.lower() for option in s.options]


def test_no_connection_setting_secret_or_lock_is_in_the_table() -> None:
    for s in TABLE:
        assert not NEVER.fullmatch(s.var), s.var
        assert s.lock in ("", "ALLOW_MIC", "ALLOW_CAMERA")


def test_the_tools_and_the_library_know_every_setting_written_here() -> None:
    """ha-kiosk-setup and the library each refuse a key that is not on their list."""
    written = {s.var for s in TABLE}
    assert written <= _setup_keys()
    assert written <= KNOWN_KEYS


# ---------------------------------------------------------------- discovery


@pytest.mark.parametrize("env", [{}, {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"}])
def test_every_setting_is_offered_on_the_panels_device(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    env: dict[str, str],
) -> None:
    k = _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER}, env, strips=True)
    configs = _configs(k)
    device = configs[("sensor", "display_state")]["device"]
    for s in TABLE:
        config = configs[(s.kind, s.key)]
        assert config["name"] == s.name
        assert config["unique_id"] == config["object_id"] == f"{NODE}_{s.key}"
        assert config["state_topic"] == f"{BASE}/{s.key}"
        assert config["command_topic"] == f"{BASE}/{s.key}/set"
        assert config["entity_category"] == "config"
        assert config["availability_topic"] == f"{BASE}/availability"
        assert config["device"] == device
        if s.kind == "number":
            assert (config["min"], config["max"], config["step"]) == (s.low, s.high, 1)
            assert config.get("unit_of_measurement", "") == s.unit
        if s.kind == "select":
            assert config["options"] == list(s.names or s.options)
        if s.kind == "text":
            assert (config["mode"], config["min"], config["max"]) == ("text", s.low, s.high)
            assert config["pattern"] == s.pattern
    change = configs[("sensor", "settings_change")]
    assert change["entity_category"] == "diagnostic"
    assert change["options"] == ["none", "applied", "unchanged", "refused"]


def test_an_older_panel_is_not_offered_what_only_an_i350_has(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER}, strips=True)
    mqtt_mod.common.backlight_max = lambda *_: 15  # an i.MX6
    assert set(mqtt_mod.SETTING_BY_KEY) - set(k.offered) == set(mqtt_mod.I350_ONLY)
    assert set(mqtt_mod.IMX6_ONLY) <= set(k.offered)  # and it has what only an i.MX6 offers
    assert ("switch", "bluetooth_scan_less") in _configs(k)
    assert ("switch", "camera_wifi_first") not in _configs(k)
    rates = [f"screensaver_{kind}_rate" for kind in ("gradient", "stars", "rain", "snow")]
    assert sorted(mqtt_mod.RATES) == sorted(rates)
    k._poll_settings()
    assert [k.last[key] for key in rates] == ["15"] * 4  # an i350 shows 30 (UNSET)
    _send(k, "camera_wifi_first", "ON")
    assert not Path(mqtt_mod.OVERRIDES).exists()
    assert _change(k) == ("none", None, None)
    k._poll_settings()
    assert "camera_wifi_first" not in k.last


def test_the_ranges_are_the_ones_the_readers_use(panel: Any) -> None:
    configs = _configs(panel)
    for level in ("day_level", "dim_level", "photo_level", "min_level"):
        number = configs[("number", level)]
        assert (number["min"], number["max"], number["mode"]) == (1, 15, "slider")
    close = configs[("number", "idle_dim_secs")]
    assert (close["min"], close["max"], close["mode"]) == (10, 3600, "box")
    assert configs[("select", "text_scale")]["options"] == ["1.0", "1.15", "1.25", "1.5"]
    assert configs[("select", "tab_labels")]["options"] == ["auto", "on", "off"]


def test_the_entities_that_were_there_keep_their_ids_and_topics(panel: Any) -> None:
    configs = _configs(panel)
    wake = configs[("switch", "motion_wake")]
    assert wake == {
        "unique_id": f"{NODE}_motion_wake",
        "object_id": f"{NODE}_motion_wake",
        "availability_topic": f"{BASE}/availability",
        "device": wake["device"],
        "name": "Motion wake",
        "icon": "mdi:motion-sensor",
        "state_topic": f"{BASE}/motion_wake",
        "command_topic": f"{BASE}/motion_wake/set",
        "entity_category": "config",
        # a switch says more than on or off: what is stored, and what keeps it off
        "json_attributes_topic": f"{BASE}/motion_wake/attributes",
    }
    day = configs[("number", "day_level")]
    assert (day["name"], day["min"], day["max"], day["step"], day["mode"]) == (
        "Day brightness",
        1,
        15,
        1,
        "slider",
    )
    before = {
        "screensaver night_mode motion_wake motion_ends_screensaver smart_dim": "switch",
        "day_level": "number",
        "text_scale tab_labels": "select",
        "wake": "button",
        "load": "light",
    }
    names = {
        "screensaver": "Screensaver",
        "night_mode": "Night mode",
        "motion_ends_screensaver": "Motion ends screensaver",
        "smart_dim": "Smart dimming",
        "text_scale": "Text size",
        "tab_labels": "Tab names",
    }
    for keys, component in before.items():
        for key in keys.split():
            assert configs[(component, key)]["unique_id"] == f"{NODE}_{key}"
            assert configs[(component, key)]["name"] == names.get(
                key, configs[(component, key)]["name"]
            )
    # All of them but the button and the light are lines of the table now.
    assert {key for keys in before for key in keys.split()} - set(KEYS) == {"wake", "load"}


@needs_node
def test_a_browser_takes_every_pattern_of_a_text(office: Any) -> None:
    """Home Assistant's form hands the pattern to the browser, which reads it more strictly than
    Python does (the "v" flag) and checks nothing when it cannot read it."""
    patterns = {
        key: config["pattern"]
        for (component, key), config in _configs(office).items()
        if component == "text"
    }
    assert {"sleep_start", "ha_photo_folder", "light_sensor", "slider_target_1"} <= set(patterns)
    script = (
        'var input = JSON.parse(require("fs").readFileSync(0, "utf8")), bad = [];\n'
        "Object.keys(input).forEach(function (key) {\n"
        '  try { new RegExp("^(?:" + input[key] + ")$", "v"); } catch (e) { bad.push(key); }\n'
        "});\nconsole.log(JSON.stringify(bad));"
    )
    assert _node(script, patterns) == []
    folder = re.compile(patterns["ha_photo_folder"])
    for name in ("Kitchen", "Rooms/Bob's (2)".replace("'", ""), "A-B/c.d, e & f+g", ""):
        assert folder.fullmatch(name), name


def test_nothing_is_withdrawn_and_nothing_restarted_by_a_discovery(panel: Any) -> None:
    assert all(config for config in _configs(panel).values())
    assert panel.mod.restarts == []
    assert not Path(panel.mod.OVERRIDES).exists()


# ---------------------------------------------------------------- state


def test_with_nothing_set_every_entity_shows_the_readers_default(panel: Any) -> None:
    panel._poll_settings()
    assert {key: panel.last[key] for key in KEYS} == UNSET
    assert _change(panel) == ("none", None, None)
    assert panel.mod.restarts == []
    assert not Path(panel.mod.OVERRIDES).exists()


def test_the_poll_publishes_them_with_the_display_states(panel: Any) -> None:
    panel.c.is_connected = lambda: True
    panel.kiosk_only = True
    panel._poll()
    assert set(KEYS) <= set(panel.last)
    assert {"display_state", "motion_wake", "day_level"} <= set(panel.last)
    topics = {t for t, _, retain in panel.c.published if retain}
    assert {f"{BASE}/{key}" for key in KEYS} <= topics


def test_an_empty_state_is_said_once_more_after_a_discovery(
    panel: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty retained message keeps nothing on the broker, and Home Assistant may not listen
    yet right after a discovery: a text that is not set would stay unknown there."""
    now = [1000.0]
    monkeypatch.setattr(panel.mod.time, "time", lambda: now[0])
    panel.publish_discovery()
    panel.c.published.clear()

    def said() -> list[str]:
        panel._poll_settings()
        topics = [t.removeprefix(BASE + "/") for t, _payload, _retain in panel.c.published]
        panel.c.published.clear()
        return topics

    assert {"ha_photo_folder", "light_sensor", "slider_target_1", "day_level"} <= set(said())
    now[0] += panel.mod.RESEND_SECS - 1
    assert said() == []
    now[0] += 1
    assert sorted(said()) == [
        "ha_photo_folder",
        "light_sensor",
        "nav_order",
        "nav_start",  # its options may have changed
        "night_entity",
        "slider_feed_1",
        "slider_target_1",
    ]
    now[0] += 60
    assert said() == []  # once


@pytest.mark.parametrize("payload", ["on", "On", "ON"])
def test_a_switch_takes_its_command_in_any_case(panel: Any, payload: str) -> None:
    _send(panel, "smart_dim", payload)
    assert _overrides(panel) == {"SMART_DIM": "1"}


@pytest.mark.parametrize(
    ("line", "key", "shown"),
    [
        ("IDLE_DIM_SECS=120", "idle_dim_secs", "120"),
        ("IDLE_DIM_SECS=5", "idle_dim_secs", "10"),  # by hand, below what the entity offers
        ("IDLE_DIM_SECS=soon", "idle_dim_secs", "300"),
        ("DIM_LEVEL=0", "dim_level", "1"),
        ("PHOTO_LEVEL=15", "photo_level", "15"),
        ("MOTION_WAKE=always", "motion_wake", "ON"),
        ("MOTION_WAKE=off", "motion_wake", "OFF"),
        ("MOTION_WAKE=0", "motion_wake", "OFF"),  # ha-kiosk-display.sh: off|0
        ("MOTION_WAKE=sometimes", "motion_wake", "ON"),
        ("TAB_LABELS=on", "tab_labels", "on"),
        ("TAB_LABELS=On", "tab_labels", "auto"),
        ("TEXT_SCALE=1.3", "text_scale", "1.25"),
        ("SLEEP_START=22:30", "sleep_start", "22:30"),
        ("SCREENSAVER_WEATHER=0", "screensaver_weather", "OFF"),
        ("SCREENSAVER_WEATHER=No", "screensaver_weather", "OFF"),
        ("SCREENSAVER_WEATHER=1", "screensaver_weather", "ON"),
        ("SCREENSAVER_WEATHER=nope", "screensaver_weather", "ON"),
        ("SECURITY_TAB=0", "security_tab", "OFF"),
        ("SECURITY_TAB=no", "security_tab", "OFF"),
        ("SECURITY_TAB=", "security_tab", "ON"),
        ("SCREENSAVER_CLOCK=off", "screensaver_clock", "OFF"),
        ("SCREENSAVER_CLOCK=1", "screensaver_clock", "ON"),
        ("SCREENSAVER_DATE=0", "screensaver_date", "OFF"),
        ("SCREENSAVER_CLOCK_FORM=analog", "screensaver_clock_form", "analog"),
        ("SCREENSAVER_CLOCK_FORM=Analog", "screensaver_clock_form", "large"),
        ("SCREENSAVER_DATE_FORM=tiny_dmy", "screensaver_date_form", "tiny_dmy"),
        ("SCREENSAVER_WEATHER_FORM=week", "screensaver_weather_form", "large"),
        (
            "SCREENSAVER_CLOCK_POSITION=top_inner_center",
            "screensaver_clock_position",
            "top_inner_center",
        ),
        ("SCREENSAVER_CLOCK_POSITION=top", "screensaver_clock_position", "bottom_outer_left"),
        ("SCREENSAVER_WEATHER_POSITION=", "screensaver_weather_position", "bottom_outer_right"),
        ("SCREENSAVER_FOREGROUND=off", "screensaver_foreground", "off"),
        ("SCREENSAVER_FOREGROUND=0", "screensaver_foreground", "panel"),
        ("SCREENSAVER_SHADE=shadow", "screensaver_shade", "shadow"),
        ("SCREENSAVER_SHADE=none", "screensaver_shade", "gradient"),
        ("SCREENSAVER_SHADE_GRADIENT_LEVEL=0", "screensaver_shade_gradient_level", "0"),
        ("SCREENSAVER_SHADE_GRADIENT_LEVEL=150", "screensaver_shade_gradient_level", "100"),
        ("SCREENSAVER_SHADE_SHADOW_LEVEL=dark", "screensaver_shade_shadow_level", "85"),
        ("SCREENSAVER_TINT=40", "screensaver_tint", "40"),
        ("KIOSK_VOICE=1", "kiosk_voice", "ON"),
        ("KIOSK_VOICE=true", "kiosk_voice", "OFF"),  # the service wants exactly 1
    ],
)
def test_the_state_is_the_setting_as_its_reader_takes_it(
    panel: Any, line: str, key: str, shown: str
) -> None:
    panel.kiosk_env.write_text(line + "\n")
    assert _state(panel, key) == shown
    Path(panel.mod.OVERRIDES).parent.mkdir(parents=True, exist_ok=True)
    _ready(panel, key)
    Path(panel.mod.OVERRIDES).write_text(line + "\n")  # an override wins, read the same way
    assert _state(panel, key) == shown


def test_a_text_that_its_entity_could_not_show_is_not_published(panel: Any) -> None:
    """A night hour written by hand in a form the entity does not take: the display service goes
    by it, and Home Assistant is told nothing it would refuse."""
    panel.kiosk_env.write_text("SLEEP_START=9pm\nLIGHT_SENSOR=light.x\n")
    panel._poll_settings()
    assert "sleep_start" not in panel.last
    assert panel.last["light_sensor"] == ""  # may be empty: no sensor


# ---------------------------------------------------------------- commands


@pytest.mark.parametrize("key", KEYS)
def test_a_valid_command_is_written_and_restarts_what_reads_it(panel: Any, key: str) -> None:
    s = panel.mod.SETTING_BY_KEY[key]
    _ready(panel, key)
    for payload, value in _sample(s):
        _send(panel, key, payload)
        assert _overrides(panel) == {s.var: value}
        text = Path(panel.mod.OVERRIDES).read_text(encoding="utf-8")
        assert f'{s.var}="{value}"\n' in text  # quoted, as the shell that sources it needs
        assert _state(panel, key) == (value if s.kind == "number" else payload)
        assert _change(panel) == ("applied", key, None)
    # On a panel where nothing was set: what one change runs, word for word.
    Path(panel.mod.OVERRIDES).unlink()
    panel.mod.restarts.clear()
    _send(panel, key, _sample(s)[0][0])
    assert panel.mod.restarts == RUNS[key]
    assert bool(panel.mod.restarts) is bool(s.restart)


@pytest.mark.parametrize(
    ("key", "payload", "reason"),
    [
        ("idle_dim_secs", "", "not_a_number"),
        ("idle_dim_secs", "abc", "not_a_number"),
        ("idle_dim_secs", "nan", "not_a_number"),
        ("idle_dim_secs", "inf", "not_a_number"),
        ("tab_labels", "Auto", "not_an_option"),
        ("tab_labels", "", "not_an_option"),
        ("screensaver", "yes", "not_an_option"),
        ("screensaver", "", "not_an_option"),
        ("screensaver_color", "blue", "not_a_color"),
    ],
)
def test_a_bad_value_is_refused_and_the_old_one_stays(
    panel: Any, key: str, payload: str, reason: str
) -> None:
    s = panel.mod.SETTING_BY_KEY[key]
    good, value = _sample(s)[-1] if s.kind == "number" else _sample(s)[0]
    _send(panel, key, good)
    before = Path(panel.mod.OVERRIDES).read_text(encoding="utf-8")
    panel.mod.restarts.clear()
    _send(panel, key, payload)
    assert Path(panel.mod.OVERRIDES).read_text(encoding="utf-8") == before
    assert panel.mod.restarts == []
    assert _overrides(panel)[s.var] == value
    assert _change(panel) == ("refused", key, reason)


def test_no_entity_takes_what_a_shell_would_run(panel: Any) -> None:
    for key in KEYS:
        _ready(panel, key)
        for payload in ("$(touch pwned)", "`touch pwned`", "1;2"):
            _send(panel, key, payload)
            assert _change(panel)[:2] == ("refused", key), payload
    assert not Path(panel.mod.OVERRIDES).exists()
    assert panel.mod.restarts == []


@pytest.mark.parametrize(
    ("key", "payload"),
    [
        ("light_sensor", "light.x"),
        ("light_sensor", "sensor.a.b"),
        ("light_sensor", "sensor.a,sensor.b"),
        ("ha_photo_folder", "/a"),
        ("ha_photo_folder", "a/"),
        ("ha_photo_folder", "a//b"),
        ("ha_photo_folder", ".."),
        ("ha_photo_folder", "a/../b"),
        ("sleep_start", "24:00"),
        ("sleep_start", "7:00"),
        ("sleep_end", "07:60"),
        ("sleep_end", ""),
        ("screensaver_color", ""),
        ("screensaver_color", "blue"),
        ("screensaver_color", "themes"),
        ("screensaver_color", "theme 180"),
        ("screensaver_color", "#fff"),
        ("screensaver_color", "#1b2a41 #5b7fa6"),  # a gradient without its direction
        ("screensaver_color", "#1b2a41 180"),  # a direction without a second color
        ("screensaver_color", "#1b2a41  #5b7fa6 180"),
        ("screensaver_color", "#1b2a41 #5b7fa6 1800"),
        ("screensaver_color", "#111111 #222222 #333333 #444444 #555555 180"),
        ("screensaver_color", "#1b2a41 #5b7fa6 180deg"),
        ("screensaver_gradient_color", "#1b2a41"),  # one color cannot move
        ("screensaver_stars_color", "#1b2a41 #5b7fa6 180"),  # no gradient
        ("screensaver_stars_color", "theme"),
        ("screensaver_tint_color", "theme"),
    ],
)
def test_a_text_that_is_nearly_right_is_refused(panel: Any, key: str, payload: str) -> None:
    _send(panel, key, payload)
    assert _change(panel) == ("refused", key, panel.mod.SETTING_BY_KEY[key].refusal)
    assert not Path(panel.mod.OVERRIDES).exists()


@pytest.mark.parametrize(
    ("key", "payload", "written"),
    [
        ("idle_dim_secs", "1", "10"),
        ("idle_dim_secs", "99999", "3600"),
        ("night_wake_secs", "-3", "5"),
        ("dim_level", "0", "1"),
        ("photo_level", "40", "15"),
        ("motion_clear_secs", "12.9", "12"),
        ("photo_secs", "2", "5"),
    ],
)
def test_a_number_outside_its_range_is_kept_within_it(
    panel: Any, key: str, payload: str, written: str
) -> None:
    _send(panel, key, payload)
    assert _overrides(panel)[panel.mod.SETTING_BY_KEY[key].var] == written
    assert _state(panel, key) == written


@pytest.mark.parametrize("key", ["day_level", "tab_labels", "smart_dim", "sleep_start"])
def test_a_retained_setting_is_taken_and_restarts_nothing_twice(panel: Any, key: str) -> None:
    """A setting may be kept on the broker: it comes again at every reconnect, and only the
    first time changes anything. A light or the Wake button never takes a retained command."""
    good = _sample(panel.mod.SETTING_BY_KEY[key])[-1][0]
    for _ in range(3):
        _send(panel, key, good, retain=True)
    assert len(_overrides(panel)) == 1
    assert panel.mod.restarts == DISPLAY
    assert _change(panel) == ("unchanged", key, None)


def test_a_retained_command_for_a_light_or_the_wake_button_is_still_ignored(panel: Any) -> None:
    woken: list[bool] = []
    applied: list[Any] = []
    panel.mod.common.wake_screen = lambda: woken.append(True)
    panel.control.apply = lambda *request: applied.append(request)
    for topic, payload in (
        (f"{panel.base}/wake/press", "PRESS"),
        (f"{panel.base}/load/set", '{"state": "ON"}'),
    ):
        message = types.SimpleNamespace(topic=topic, payload=payload.encode(), retain=True)
        panel._on_message(None, None, message)
    assert (woken, applied) == ([], [])
    assert _change(panel) == ("none", None, None)


def test_a_command_for_what_the_panel_has_already_changes_nothing(panel: Any) -> None:
    panel.kiosk_env.write_text('IDLE_DIM_SECS="120"\nKIOSK_VOICE="1"\nTAB_LABELS="on"\n')
    for key, payload in (("idle_dim_secs", "120"), ("kiosk_voice", "ON"), ("tab_labels", "on")):
        _send(panel, key, payload)
        assert _change(panel) == ("unchanged", key, None)
    assert not Path(panel.mod.OVERRIDES).exists()
    assert panel.mod.restarts == []
    _send(panel, "kiosk_voice", "OFF")
    assert _change(panel) == ("applied", "kiosk_voice", None)
    assert panel.mod.restarts == off("voice")
    panel.mod.restarts.clear()
    _send(panel, "kiosk_voice", "OFF")  # sent twice, restarted once
    assert panel.mod.restarts == []


def test_the_older_entities_write_and_restart_what_they_always_did(panel: Any) -> None:
    """They are lines of the table now: the same values, the same restarts, and each command
    reported in "Last settings change"."""
    _send(panel, "screensaver", "OFF")
    _send(panel, "day_level", "9")
    _send(panel, "text_scale", "1.25")
    _send(panel, "tab_labels", "off")
    _send(panel, "motion_ends_screensaver", "ON")
    written = {
        "SCREENSAVER": "0",
        "DAY_LEVEL": "9",
        "TEXT_SCALE": "1.25",
        "TAB_LABELS": "off",
        "MOTION_ENDS_SCREENSAVER": "1",
    }
    assert _overrides(panel) == written
    assert panel.mod.restarts == DISPLAY * 5
    assert _change(panel) == ("applied", "motion_ends_screensaver", None)
    _send(panel, "text_scale", "1.3")  # not one of the sizes offered
    assert _overrides(panel) == written
    assert _change(panel) == ("refused", "text_scale", "not_an_option")


def test_the_states_are_worked_out_again_only_when_a_setting_changed(
    panel: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the same two files as at the last look, the service works nothing out; after a
    change or a discovery it does, and a command is answered at once."""
    worked: list[bool] = []
    real = panel._publish_settings
    monkeypatch.setattr(
        panel, "_publish_settings", lambda cfg, base: worked.append(True) or real(cfg, base)
    )

    def looks(times: int = 3) -> int:
        worked.clear()
        for _ in range(times):
            panel._poll_settings()
        return len(worked)

    assert looks() == 1
    assert looks() == 0
    panel.kiosk_env.write_text("DIM_LEVEL=7\n")  # changed by hand, or by the setup tool
    assert looks() == 1
    assert panel.last["dim_level"] == "7"
    worked.clear()
    _send(panel, "photo_secs", "20")  # written by a command: said at once, not at the next look
    assert len(worked) == 1
    assert looks() == 0
    panel.c.published.clear()
    _send(panel, "photo_secs", "abc")  # refused: the old value is said again
    assert (f"{BASE}/photo_secs", "20", True) in panel.c.published
    assert looks() == 0
    panel.publish_discovery()  # Home Assistant restarted
    assert looks() == 1
    assert looks() == 0


def test_the_bridge_hears_what_a_command_wrote_and_nothing_else(panel: Any) -> None:
    """The photo sync is told of a new folder this way, so it does not have to keep looking."""
    heard: list[dict[str, str]] = []
    panel.on_written = heard.append
    _send(panel, "ha_photo_folder", "Kitchen")
    _send(panel, "ha_photo_folder", "Kitchen")  # unchanged
    _send(panel, "ha_photo_folder", "../etc")  # refused
    _send(panel, "dim_level", "7")
    assert heard == [{"HA_PHOTO_FOLDER": "Kitchen"}, {"DIM_LEVEL": "7"}]

    def broken(_values: dict[str, str]) -> None:
        raise RuntimeError("no photo sync")

    panel.on_written = broken
    _send(panel, "ha_photo_folder", "Office")  # written all the same, and said
    assert _overrides(panel)["HA_PHOTO_FOLDER"] == "Office"
    assert _change(panel) == ("applied", "ha_photo_folder", None)


def test_the_bridge_tells_the_photo_sync_of_a_new_folder_only() -> None:
    """ha-kiosk-bridge.py's own function, taken from its source (the bridge needs a panel to load)."""
    source = (KIOSK / "ha-kiosk-bridge.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    keep = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "settings_written"]
    looks: list[bool] = []
    scope: dict[str, Any] = {"photo_sync": types.SimpleNamespace(look=lambda: looks.append(True))}
    exec(compile(ast.Module(keep, []), "ha-kiosk-bridge.py", "exec"), scope)  # noqa: S102
    scope["settings_written"]({"DIM_LEVEL": "7"})
    assert looks == []
    scope["settings_written"]({"HA_PHOTO_FOLDER": "Kitchen"})
    assert looks == [True]
    scope["photo_sync"] = None  # PHOTO_SYNC_MINS=0: no photo sync runs
    scope["settings_written"]({"HA_PHOTO_FOLDER": "Kitchen"})
    assert "mqtt_link.on_written = settings_written" in source
    assert "photo_sync = mod.PhotoSync(env, common.read_settings)" in source


def test_the_motion_sensor_takes_a_new_clear_time_at_once(panel: Any) -> None:
    """MOTION_CLEAR_SECS is read by this service, from its own settings."""
    _send(panel, "motion_clear_secs", "90")
    assert panel.env["MOTION_CLEAR_SECS"] == "90"
    assert panel.mod.restarts == []


# ---------------------------------------------------------------- motion wake


def test_the_motion_wake_switch_keeps_an_always_that_is_in_the_settings_file(panel: Any) -> None:
    panel.kiosk_env.write_text("MOTION_WAKE=always\n")
    _send(panel, "motion_wake", "ON")
    assert _change(panel) == ("unchanged", "motion_wake", None)
    assert not Path(panel.mod.OVERRIDES).exists()  # it is what the panel has: nothing to write


def test_the_motion_wake_switch_writes_off_and_day(panel: Any) -> None:
    _send(panel, "motion_wake", "OFF")
    assert _overrides(panel) == {"MOTION_WAKE": "off"}
    _send(panel, "motion_wake", "ON")
    # Whatever was not ON used to switch it off without a word: it is refused now, and said.
    for payload in ("anything", "1", "", "day"):
        _send(panel, "motion_wake", payload)
        assert _overrides(panel) == {"MOTION_WAKE": "day"}
        assert _change(panel) == ("refused", "motion_wake", "not_an_option")
    assert panel.mod.restarts == DISPLAY * 2
    for hand_written, shown in (("0", "OFF"), ("sometimes", "ON"), ("always", "ON")):
        Path(panel.mod.OVERRIDES).write_text(f'MOTION_WAKE="{hand_written}"\n')
        assert _state(panel, "motion_wake") == shown  # as ha-kiosk-display.sh takes it


# ---------------------------------------------------------------- the privacy locks


@pytest.mark.parametrize(
    ("lock", "key"),
    [
        ("ALLOW_MIC=0", "kiosk_voice"),
        ("ALLOW_MIC=off", "intercom_mic"),
        ("ALLOW_MIC=locked", "kiosk_voice"),
        ("ALLOW_CAMERA=0", "capture_video"),
        ("ALLOW_CAMERA= No ", "capture_video"),
    ],
)
def test_a_locked_microphone_or_camera_cannot_be_switched_on(
    panel: Any, lock: str, key: str
) -> None:
    panel.kiosk_env.write_text(lock + "\n")
    # A lock counts from kiosk.env alone: nothing in overrides.env lifts it.
    Path(panel.mod.OVERRIDES).parent.mkdir(parents=True, exist_ok=True)
    Path(panel.mod.OVERRIDES).write_text('ALLOW_MIC="1"\nALLOW_CAMERA="1"\n')
    _send(panel, key, "ON")
    assert panel.mod.SETTING_BY_KEY[key].var not in _overrides(panel)
    assert panel.mod.restarts == []
    assert _change(panel) == ("refused", key, f"locked_by_{lock.split('=')[0].lower()}")
    assert _state(panel, key) == "OFF"
    _send(panel, key, "OFF")  # switching off is never refused
    assert _change(panel)[0] == "applied"


def test_every_switch_of_a_microphone_or_camera_has_its_lock(mqtt_mod: types.ModuleType) -> None:  # noqa: F811
    assert {s.key: s.lock for s in mqtt_mod.SETTINGS if s.lock} == {
        "kiosk_voice": "ALLOW_MIC",
        "intercom_mic": "ALLOW_MIC",
        "capture_video": "ALLOW_CAMERA",
    }


@pytest.mark.parametrize(
    ("kiosk_env", "overrides", "wanted"),
    [
        ("", None, set()),  # no overrides.env at all: nothing was ever set in Home Assistant
        ("KIOSK_VOICE=1", None, {"voice"}),
        ("KIOSK_VOICE=1", "", {"voice"}),
        ("", 'KIOSK_VOICE="1"', set()),  # the microphone is not permitted
        ("ALLOW_MIC=1", 'KIOSK_VOICE="1"', {"voice"}),
        ("ALLOW_MIC=1", 'KIOSK_INTERCOM="1"\nINTERCOM_MIC="1"', {"intercom"}),
        ("KIOSK_VOICE=1", 'KIOSK_VOICE="0"', set()),
        ("KIOSK_VOICE=1\nALLOW_MIC=0", "", set()),
        ("ALLOW_MIC=0", 'KIOSK_VOICE="1"\nALLOW_MIC="1"', set()),  # the lock is not overridden
        ("", 'KIOSK_INTERCOM="1"\nINTERCOM_MIC="1"', {"intercom"}),
        ("KIOSK_INTERCOM=1\nALLOW_MIC=0", "", {"intercom"}),  # receive only still runs
        ("", 'KIOSK_CAPTURE="1"', set()),  # it records sound: the microphone is not permitted
        ("ALLOW_MIC=1", 'KIOSK_CAPTURE="1"', {"capture"}),
        ("ALLOW_MIC=on", 'KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="1"', {"capture"}),  # sound only
        ("KIOSK_CAPTURE=1", 'KIOSK_CAPTURE="1"', {"capture"}),  # its own
        ("ALLOW_MIC=0", 'KIOSK_CAPTURE="1"', set()),  # no microphone and no camera capture
        (
            "ALLOW_MIC=0",
            'KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="1"',
            set(),
        ),  # the camera is not permitted
        ("ALLOW_MIC=0\nALLOW_CAMERA=1", 'KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="1"', {"capture"}),
        (
            "ALLOW_MIC=0\nCAPTURE_VIDEO=1",
            'KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="1"',
            set(),
        ),  # the microphone locked: Capture would turn the camera on, and that is not permitted
        (
            "ALLOW_MIC=0\nCAPTURE_VIDEO=1\nALLOW_CAMERA=1",
            'KIOSK_CAPTURE="1"',
            {"capture"},
        ),
        (
            "ALLOW_MIC=0\nCAPTURE_VIDEO=1\nKIOSK_CAPTURE=1",
            'KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="1"',
            {"capture"},
        ),  # its own
        (
            "ALLOW_MIC=0\nCAPTURE_VIDEO=1\nKIOSK_CAPTURE=1",
            'CAPTURE_VIDEO="0"',
            set(),
        ),  # off needs none
        ("ALLOW_MIC=0\nALLOW_CAMERA=0", 'KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="1"', set()),
        ("CAPTURE_VIDEO=1", "", set()),
        # What kiosk.env has on for when the other goes on takes its permission too.
        ("INTERCOM_MIC=1", 'KIOSK_INTERCOM="1"', set()),
        ("INTERCOM_MIC=1\nALLOW_MIC=1", 'KIOSK_INTERCOM="1"', {"intercom"}),
        ("INTERCOM_MIC=1\nALLOW_MIC=0", 'KIOSK_INTERCOM="1"', {"intercom"}),  # locked: it stays off
        (
            "INTERCOM_MIC=1",
            'KIOSK_INTERCOM="1"\nINTERCOM_MIC="0"',
            {"intercom"},
        ),  # turned off first
        ("INTERCOM_MIC=1\nKIOSK_INTERCOM=1", 'KIOSK_INTERCOM="1"', {"intercom"}),  # its own
        ("CAPTURE_VIDEO=1\nALLOW_MIC=1", 'KIOSK_CAPTURE="1"', set()),
        ("CAPTURE_VIDEO=1\nALLOW_MIC=1\nALLOW_CAMERA=1", 'KIOSK_CAPTURE="1"', {"capture"}),
        ("CAPTURE_VIDEO=1\nALLOW_MIC=1\nALLOW_CAMERA=0", 'KIOSK_CAPTURE="1"', {"capture"}),
        ("CAPTURE_VIDEO=1\nALLOW_MIC=1", 'KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="0"', {"capture"}),
        ("SLIDER_TARGET_2=light.office", "", {"sliders"}),
        ("", 'SLIDER_TARGET_1="Office"', {"sliders"}),
        ("SLIDER_TARGET_1=Office", 'SLIDER_TARGET_1=""', set()),
        ("SLIDER_GANG_1=2", "", set()),
    ],
)
def test_a_unit_runs_exactly_where_the_installer_would_start_it(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    kiosk_env: str,
    overrides: str | None,
    wanted: set[str],
) -> None:
    """unit_wanted against install-local.sh's own start(), run with a recording systemctl."""
    bin_dir, state = tmp_path / "bin", tmp_path / "state"
    bin_dir.mkdir()
    state.mkdir()
    (tmp_path / "kiosk.env").write_text(kiosk_env)  # no newline at its end: still two files
    if overrides is not None:
        (state / "overrides.env").write_text(overrides + "\n")
    calls = tmp_path / "calls"
    (bin_dir / "systemctl").write_text('#!/bin/sh\necho "$*" >> "$CALLS"\n')
    (bin_dir / "sleep").write_text("#!/bin/sh\n")
    for stub in bin_dir.iterdir():
        stub.chmod(0o755)
    script = (
        'log() { :; }\ndie() { echo "error: $*" >&2; exit 1; }\n'
        f"{_shell_function('install-local.sh', 'start')}\nDROPIN_CHANGED=0\nstart"
    )
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "DEST": str(tmp_path), "CALLS": str(calls)}
    subprocess.run(["/bin/sh", "-c", script], check=True, env={**env, "STATE": str(state)})  # noqa: S603
    started = {
        unit
        for unit in ("voice", "intercom", "capture", "sliders")
        if f"enable ha-kiosk-{unit}.service" in calls.read_text().splitlines()
    }
    assert started == wanted
    base = mqtt_mod.common.parse_env(kiosk_env)[0]
    cfg = mqtt_mod.common.with_overrides(base, mqtt_mod.common.parse_env(overrides or "")[0])
    for unit in ("voice", "intercom", "capture", "sliders"):
        name = f"ha-kiosk-{unit}.service"
        assert mqtt_mod.unit_wanted(name, base, cfg) is (unit in wanted)
        expected = on(unit) if unit in wanted else off(unit)
        assert mqtt_mod.unit_commands(name, base, cfg) == expected
    assert mqtt_mod.unit_wanted("ha-kiosk-display", base, cfg) is None
    assert mqtt_mod.unit_commands("ha-kiosk-display", base, cfg) == DISPLAY
    assert mqtt_mod.unit_commands("ha-kiosk", base, cfg) == UI


def test_capture_and_the_ui_come_up_in_that_order(panel: Any) -> None:
    """The UI is restarted last and without waiting: the bridge, and with it this service, is
    part of the UI's unit and is restarted with it."""
    bridge = (ROOT / "systemd" / "ha-kiosk-bridge.service").read_text(encoding="utf-8")
    assert "PartOf=ha-kiosk.service" in bridge
    panel.kiosk_env.write_text("ALLOW_CAMERA=1\nALLOW_MIC=1\n")
    _send(panel, "kiosk_capture", "ON")
    assert panel.mod.restarts == [*on("capture"), *UI]
    panel.mod.restarts.clear()
    _send(panel, "capture_video", "ON")
    assert panel.mod.restarts == on("capture")  # a lighter service is enough: no UI restart
    assert _overrides(panel) == {"KIOSK_CAPTURE": "1", "CAPTURE_VIDEO": "1"}
    panel.mod.restarts.clear()
    _send(panel, "kiosk_capture", "OFF")
    assert panel.mod.restarts == [*off("capture"), *UI]


def test_the_camera_restarts_the_ui_where_the_capture_service_comes_or_goes_with_it(
    panel: Any,
) -> None:
    """With the microphone locked, Capture runs only with its camera: the UI looks for the
    service when it starts, so it would not show or drop the Capture tab by itself."""
    panel.kiosk_env.write_text("KIOSK_CAPTURE=1\nALLOW_MIC=0\nALLOW_CAMERA=1\n")
    _send(panel, "capture_video", "ON")
    assert panel.mod.restarts == [*on("capture"), *UI]
    assert (_state(panel, "kiosk_capture"), _state(panel, "capture_video")) == ("ON", "ON")
    panel.mod.restarts.clear()
    _send(panel, "capture_video", "OFF")
    assert panel.mod.restarts == [*off("capture"), *UI]
    assert _state(panel, "kiosk_capture") == "OFF"


def test_dropped_unsafe_entries_still_restart_the_display_service_once(panel: Any) -> None:
    Path(panel.mod.OVERRIDES).parent.mkdir(parents=True, exist_ok=True)
    Path(panel.mod.OVERRIDES).write_text("EVIL=$(touch pwned)\n")
    panel.kiosk_env.write_text("ALLOW_MIC=1\n")
    _send(panel, "kiosk_voice", "ON")
    assert panel.mod.restarts == [*on("voice"), *DISPLAY]
    Path(panel.mod.OVERRIDES).write_text("EVIL=$(touch pwned)\n")
    panel.mod.restarts.clear()
    _send(panel, "kiosk_capture", "ON")  # the UI's restart takes the display service with it
    assert panel.mod.restarts == [*on("capture"), *UI]


def test_several_settings_are_written_together_or_not_at_all(
    mqtt_mod: types.ModuleType,  # noqa: F811
) -> None:
    assert mqtt_mod.set_overrides({"A": "1", "B": "$(x)"}, ()) is None
    assert not Path(mqtt_mod.OVERRIDES).exists()
    assert mqtt_mod.set_overrides({"A": "1", "B": "2"}, ()) is True
    assert mqtt_mod.set_overrides({"A": "1", "B": "2"}, ()) is False
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == {"A": "1", "B": "2"}
    assert mqtt_mod.restarts == []
    assert set_override(mqtt_mod, "A", "3") is True
    assert mqtt_mod.restarts == DISPLAY


# ---------------------------------------------------------------- the opt-in services


@pytest.mark.parametrize(
    ("filename", "keys"),
    [
        ("ha-kiosk-capture.py", "KIOSK_CAPTURE CAPTURE_VIDEO CAPTURE_APP"),
        ("ha-kiosk-voice.py", "KIOSK_VOICE"),
        ("ha-kiosk-intercom.py", "KIOSK_INTERCOM INTERCOM_MIC"),
    ],
)
def test_each_service_takes_only_its_own_settings_from_the_overrides(
    mqtt_mod: types.ModuleType,  # noqa: F811
    filename: str,
    keys: str,
) -> None:
    source = (KIOSK / filename).read_text(encoding="utf-8")
    tree = ast.parse(source)
    found = [
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "HA_KEYS"
    ]
    assert found == [tuple(keys.split())]
    assert (
        len(re.findall(r"^ENV = \w+(\(\))?\.service_env\(os\.environ, HA_KEYS\)$", source, re.M))
        == 1
    )
    assert "ENV = os.environ" not in source
    unit = "ha-kiosk-" + filename.split("-")[2].removesuffix(".py") + ".service"
    mine = {s.var for s in mqtt_mod.SETTINGS if unit in s.restart}
    assert set(found[0]) == mine  # what the entities write for this unit, all of it and no more
    assert not [key for key in found[0] if NEVER.fullmatch(key)]
    # The unit's environment is still kiosk.env alone.
    unit_file = (ROOT / "systemd" / unit).read_text(encoding="utf-8")
    assert re.findall(r"^EnvironmentFile=(.*)$", unit_file, re.M) == ["-/etc/ha-kiosk/kiosk.env"]


def test_a_service_sees_an_override_of_its_own_keys_and_of_no_other(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    common = mqtt_mod.common
    environ = {"KIOSK_INTERCOM": "0", "ALLOW_MIC": "0", "MQTT_HOST": "broker", "INTERCOM_PORT": "1"}
    path = tmp_path / "overrides.env"
    assert common.service_env(environ, ("KIOSK_INTERCOM",), str(path)) is environ  # no file
    path.write_text('DAY_LEVEL="9"\nALLOW_MIC="1"\nMQTT_HOST="evil"\n')
    assert (
        common.service_env(environ, ("KIOSK_INTERCOM",), str(path)) is environ
    )  # none of its keys
    path.write_text('KIOSK_INTERCOM="1"\nALLOW_MIC="1"\nMQTT_HOST="evil"\nINTERCOM_PORT="2"\n')
    env = common.service_env(environ, ("KIOSK_INTERCOM",), str(path))
    assert env == {**environ, "KIOSK_INTERCOM": "1"}
    assert environ["KIOSK_INTERCOM"] == "0"  # the process environment itself is left alone
    common.OVERRIDES_ENV = str(path)  # the default path is looked up at the call
    assert common.service_env(environ, ("KIOSK_INTERCOM",))["KIOSK_INTERCOM"] == "1"
    # The microphone that was turned on in Home Assistant counts only with the panel's permission.
    path.write_text('INTERCOM_MIC="1"\n')
    assert common.service_env({}, ("INTERCOM_MIC",)) == {}
    assert common.service_env({"INTERCOM_MIC": "1"}, ("INTERCOM_MIC",))["INTERCOM_MIC"] == "1"
    assert common.service_env({"ALLOW_MIC": "1"}, ("INTERCOM_MIC",))["INTERCOM_MIC"] == "1"


# ---------------------------------------------------------------- the UI

UI_FILES = """
var files, Ha = { readFile: function (p) { return files[p.split("/").pop()] || ""; } };
var log = console.log; console.log = function () {};
var input = JSON.parse(require("fs").readFileSync(0, "utf8"));
"""


def _ui(script: str, cases: list[tuple[str, str]]) -> Any:
    """What ``script`` (it returns) makes of each (overrides.env, kiosk.env)."""
    return _on_files(script, [{"overrides.env": over, "kiosk.env": env} for over, env in cases])


def _on_files(script: str, files: list[dict[str, str]]) -> Any:
    """What ``script`` (it returns) makes of each set of files, by their names."""
    return _node(
        f"{UI_FILES}\nlog(JSON.stringify(input.map(function (f) {{ files = f;\n{script}\n}})));",
        files,
    )


# Ha.settings() of the screen, on the files of _ui.
UI_SETTINGS = "function readFile(path) { return Ha.readFile(path); }\n" + _functions(
    "Ha.qml", "settings"
)


@needs_node
def test_the_screensaver_reads_its_two_settings_from_the_overrides_first() -> None:
    cases: dict[tuple[str, str], list[Any]] = {
        ("", ""): [15, True],
        ("", 'PHOTO_SECS="30"\nSCREENSAVER_WEATHER="No"'): [30, False],
        ("", "PHOTO_SECS=30\nSCREENSAVER_WEATHER=off"): [30, False],
        ('PHOTO_SECS="45"', "PHOTO_SECS=30"): [45, True],
        ('PHOTO_SECS="2"', ""): [5, True],  # never under 5 s
        ('PHOTO_SECS=""', "PHOTO_SECS=30"): [15, True],  # empty is a value too
        ('SCREENSAVER_WEATHER="0"', "SCREENSAVER_WEATHER=1"): [15, False],
        ('SCREENSAVER_WEATHER="1"', "SCREENSAVER_WEATHER=0"): [15, True],
        ("", "PHOTO_SECS=40 s\nSCREENSAVER_WEATHER=nothing"): [40, True],
        # kiosk.env can be several files put together: the last line of a setting counts ...
        ("", "PHOTO_SECS=15\nPHOTO_SECS=30"): [30, True],
        # ... and the weather is hidden by any line that says so, as it always was.
        ("", "SCREENSAVER_WEATHER=1\nSCREENSAVER_WEATHER=0"): [15, False],
        ("", "SCREENSAVER_WEATHER=0\nSCREENSAVER_WEATHER=1"): [15, False],
        ('SCREENSAVER_WEATHER="1"', "SCREENSAVER_WEATHER=1\nSCREENSAVER_WEATHER=0"): [15, True],
    }
    read = {
        name: re.search(r"^    function read\(.*?(?: }|^    })$", text, re.M | re.S)
        for name in ("SaverPhotos.qml", "SaverWeather.qml")
        for text in [(ROOT / "native" / name).read_text(encoding="utf-8")]
    }
    photos, weather = read["SaverPhotos.qml"], read["SaverWeather.qml"]
    assert photos and weather
    script = (
        "var photoSecs = 99, on = null, list = [];\n"
        f"{UI_SETTINGS}\n{photos.group()}\nread(settings());\n"
        f"(function () {{ {weather.group()}\nread(settings()); }})();\n"
        "return [photoSecs, on];"
    )
    assert _ui(script, list(cases)) == list(cases.values())


@needs_node
def test_the_intercom_button_follows_the_switch_in_home_assistant() -> None:
    cases = {
        ("", ""): False,
        ("", "KIOSK_INTERCOM=1"): True,
        ("", 'KIOSK_INTERCOM="1"'): True,
        ('KIOSK_INTERCOM="0"', "KIOSK_INTERCOM=1"): False,
        ('KIOSK_INTERCOM="1"', "KIOSK_INTERCOM=0"): True,
        ('DAY_LEVEL="9"', "KIOSK_INTERCOM=1"): True,
        # kiosk.env can be several files put together: one for all panels, one for this panel.
        ("", "KIOSK_INTERCOM=0\nKIOSK_INTERCOM=1"): True,
        ('KIOSK_INTERCOM="0"', "KIOSK_INTERCOM=0\nKIOSK_INTERCOM=1"): False,
    }
    intercom = (ROOT / "native" / "Intercom.qml").read_text(encoding="utf-8")
    timer = re.search(
        r"onTriggered: \{   // only when the service is there to answer\n(.*?)\n            \} \}",
        intercom,
        re.S,
    )
    assert timer
    script = (
        "var asked = false, ic = { mic: true, call: function () { asked = true; } };\n"
        f"{timer.group(1)}\nreturn asked;"
    )
    assert _ui(script, list(cases)) == list(cases.values())


# ---------------------------------------------------------------- touch sliders


def _slider_keys(k: Any) -> set[str]:
    strip = re.compile(r"slider_[a-z]+_\d")
    return {key for (_, key), config in _configs(k).items() if strip.fullmatch(key) and config}


def test_a_panel_without_strips_gets_no_slider_entities(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(mqtt_mod, tmp_path, OFFICE)  # two gangs, but no strips' input device
    assert _slider_keys(k) == set()
    assert not {("switch", key) for key in mqtt_mod.SLIDER_ONLY} & set(_configs(k))
    _send(k, "slider_target_1", "light.office")
    assert not Path(mqtt_mod.OVERRIDES).exists()
    assert _change(k) == ("refused", "slider_target_1", "no_such_strip")


@pytest.mark.parametrize(
    ("gangs", "slots", "strips"),
    [(1, None, 1), (2, None, 2), (3, None, 3), (4, None, 4), (4, "1,2,3", 3), (3, "2,1", 2)],
)
def test_a_strip_per_gang_and_no_more_than_the_slider_service_reads(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    gangs: int,
    slots: str | None,
    strips: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loads = {
        f"gangbox_peripheral_{n}": {**DIMMER, "display_name": f"Load {n}"} for n in range(gangs)
    }
    k = _panel(mqtt_mod, tmp_path, loads, {"SLIDER_SLOTS": slots} if slots else {}, strips=True)
    expected = {
        f"slider_{part}_{n}" for part in ("target", "gang", "feed") for n in range(1, strips + 1)
    }
    assert _slider_keys(k) == expected
    configs = _configs(k)
    for n in range(1, strips + 1):
        target, feed = (
            configs[("text", f"slider_target_{n}")],
            configs[("text", f"slider_feed_{n}")],
        )
        gang = configs[("select", f"slider_gang_{n}")]
        assert (target["name"], gang["name"], feed["name"]) == (
            f"Slider {n} controls",
            f"Slider {n} gang",
            f"Slider {n} feed",
        )
        assert gang["options"] == [str(g) for g in range(1, gangs + 1)]
        assert (target["min"], target["max"], feed["max"]) == (0, 255, 64)
        for config in (target, gang, feed):
            assert config["entity_category"] == "config"
        assert re.fullmatch(target["pattern"], "light.office")
        assert re.fullmatch(target["pattern"], "Back steps")
        assert re.fullmatch(target["pattern"], "")
        assert not re.fullmatch(target["pattern"], "$(reboot)")
    # The slider service's own limits.
    monkeypatch.syspath_prepend(str(KIOSK))
    import slider_worker  # type: ignore[import-not-found]

    settings = {"SLIDER_SLOTS": slots} if slots else {}
    assert len(slider_worker.slot_map_for(settings, range(1, strips + 1))) == strips


def test_slider_slots_that_are_not_numbers_offer_no_strip(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(mqtt_mod, tmp_path, OFFICE, {"SLIDER_SLOTS": "a,b"}, strips=True)
    assert _slider_keys(k) == set()


@pytest.fixture
def office(mqtt_mod: types.ModuleType, tmp_path: Path) -> Any:  # noqa: F811
    """Two gangs with strips: "Back steps" on gang 1, "Office" on gang 2."""
    return _panel(mqtt_mod, tmp_path, OFFICE, strips=True)


@pytest.mark.parametrize("key", ["slider_overlay"])
def test_a_choice_for_all_sliders_restarts_only_their_service(office: Any, key: str) -> None:
    _send(office, "slider_target_2", "light.office_lamp")
    office.mod.restarts.clear()
    _send(office, key, "OFF")
    assert _overrides(office)[key.upper()] == "0"
    assert office.mod.restarts == on("sliders")
    assert _state(office, key) == "OFF"


def test_a_strip_can_control_a_home_assistant_light(office: Any) -> None:
    _send(office, "slider_target_2", "light.office_lamp")
    assert _overrides(office) == {"SLIDER_TARGET_2": "light.office_lamp"}
    assert office.mod.restarts == on("sliders")
    assert _state(office, "slider_target_2") == "light.office_lamp"
    assert (_state(office, "slider_gang_2"), _state(office, "slider_feed_2")) == ("2", "")
    assert _change(office) == ("applied", "slider_target_2", None)


def test_a_wired_load_is_chosen_by_its_name_and_brings_its_gang(office: Any) -> None:
    _send(office, "slider_target_1", "Office")  # the load of gang 2 on the first strip
    assert _overrides(office) == {"SLIDER_TARGET_1": "Office", "SLIDER_GANG_1": "2"}
    assert (_state(office, "slider_target_1"), _state(office, "slider_gang_1")) == ("Office", "2")
    assert office.mod.restarts == on("sliders")
    _send(office, "slider_target_2", "Back steps")
    assert _overrides(office)["SLIDER_GANG_2"] == "1"


def test_the_pair_written_is_one_the_slider_service_accepts(office: Any) -> None:
    """slider_worker.build_strips with the settings as written, against the same two loads."""
    import sys

    _send(office, "slider_target_1", "Office")
    _send(office, "slider_target_2", "light.desk")
    _send(office, "slider_feed_2", "Back steps")
    # The slider modules import each other by name, as on the panel: the kiosk folder goes on
    # the path and stays there, as in the slider tests (nothing is taken out of sys.modules,
    # which those tests patch by module name).
    if str(KIOSK) not in sys.path:
        sys.path.insert(0, str(KIOSK))
    import slider_worker

    def read(name: str) -> Any:
        variables = {
            key: types.SimpleNamespace(value=value, externally_settable=True, timestamp=1)
            for key, value in OFFICE[name].items()
        }
        return types.SimpleNamespace(variables=variables)

    bus = types.SimpleNamespace(peripheral=read)
    built = slider_worker.build_strips(_overrides(office), bus, print, lambda entity: entity)
    assert (built[1].name, built[1].label) == ("gangbox_peripheral_1", "Office")
    assert (built[2].circuit.name, built[2].circuit.label) == ("gangbox_peripheral_0", "Back steps")
    assert built[2].light == "light.desk"
    assert sorted(built) == [1, 2]


@pytest.mark.parametrize(
    "payload",
    [
        "Kitchen",  # not a load of this panel
        "office",  # the name as Brilliant shows it, to the letter
        "light.Office",  # not an entity id, and not a load
        "light.a, light.b",
        "switch.office",
        "$(reboot)",
        "`reboot`",
        'Office"; reboot; "',
        "Office\\",
        "x" * 300,
    ],
)
def test_a_target_that_is_neither_a_light_nor_a_load_of_the_panel_is_refused(
    office: Any, payload: str
) -> None:
    _send(office, "slider_target_1", "light.desk")
    office.mod.restarts.clear()
    for key in ("slider_target_1", "slider_feed_1"):
        _send(office, key, payload)
        assert _change(office) == ("refused", key, "not_a_load_of_this_panel")
    assert _overrides(office) == {"SLIDER_TARGET_1": "light.desk"}
    assert office.mod.restarts == []


@pytest.mark.parametrize("sep", ["\x85", "\u2028", "\u2029"])
def test_a_load_named_with_a_line_separator_in_brilliants_app_is_no_target(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    sep: str,
) -> None:
    """str.splitlines ends a line at these three, the shell does not: read back, the second half
    of such a name would be a setting of its own."""
    name = f"Lamp{sep}KIOSK_VOICE=1"
    loads = {"gangbox_peripheral_0": {**DIMMER, "display_name": name}}
    k = _panel(mqtt_mod, tmp_path, loads, strips=True)
    _send(k, "slider_target_1", name)
    assert _change(k) == ("refused", "slider_target_1", "not_a_load_of_this_panel")
    assert not Path(mqtt_mod.OVERRIDES).exists()
    assert not mqtt_mod.common.load_label(name)
    assert mqtt_mod.common.load_label("Lamp")


def test_a_name_is_not_taken_while_the_loads_cannot_be_read(office: Any) -> None:
    def broken(peripheral: str = "") -> dict[str, str]:
        raise OSError("bus down")

    office.control.variables = broken
    _send(office, "slider_target_1", "Office")
    assert not Path(office.mod.OVERRIDES).exists()
    assert _change(office) == ("refused", "slider_target_1", "not_a_load_of_this_panel")
    _send(office, "slider_target_1", "light.desk")  # a light needs no bus
    assert _overrides(office) == {"SLIDER_TARGET_1": "light.desk"}


def test_a_feed_goes_only_with_a_light_and_brings_its_gang(office: Any) -> None:
    _send(office, "slider_feed_1", "Office")  # no target yet
    assert _change(office) == ("refused", "slider_feed_1", "target_is_not_a_light")
    _send(office, "slider_target_1", "Back steps")
    _send(office, "slider_feed_1", "Office")  # the slider service stops on such a pair
    assert _change(office) == ("refused", "slider_feed_1", "target_is_not_a_light")
    _send(office, "slider_target_1", "light.desk")
    _send(office, "slider_feed_1", "Office")
    assert _overrides(office) == {
        "SLIDER_TARGET_1": "light.desk",
        "SLIDER_GANG_1": "2",
        "SLIDER_FEED_1": "Office",
    }
    _send(office, "slider_target_1", "Back steps")  # a wired load again: the feed goes
    assert _overrides(office) == {
        "SLIDER_TARGET_1": "Back steps",
        "SLIDER_GANG_1": "1",
        "SLIDER_FEED_1": "",
    }
    worker = (KIOSK / "slider_worker.py").read_text(encoding="utf-8")
    assert "only applies to a light target" in worker


def test_the_gang_is_one_of_the_panels_gangs(office: Any) -> None:
    for payload in ("0", "3", "two", "", "1; reboot", "1.0"):
        _send(office, "slider_gang_1", payload)
        assert _change(office) == ("refused", "slider_gang_1", "not_an_option")
    assert not Path(office.mod.OVERRIDES).exists()
    assert _state(office, "slider_gang_2") == "2"  # unset: the strip's own number
    _send(office, "slider_gang_2", "1")
    assert _overrides(office) == {"SLIDER_GANG_2": "1"}
    assert _state(office, "slider_gang_2") == "1"
    assert office.mod.restarts == off("sliders")  # no strip has a target: the service is off


def test_with_a_wired_load_named_the_gang_is_one_that_carries_it(office: Any) -> None:
    worker = (KIOSK / "strips.py").read_text(encoding="utf-8")
    assert "Circuit assignment has changed" in worker  # what the slider service would stop on
    _send(office, "slider_target_1", "Office")
    office.mod.restarts.clear()
    _send(office, "slider_gang_1", "1")  # "Back steps" is on gang 1
    assert _change(office) == ("refused", "slider_gang_1", "not_the_gang_of_that_load")
    assert _overrides(office)["SLIDER_GANG_1"] == "2"
    assert office.mod.restarts == []
    _send(office, "slider_target_1", "light.desk")
    _send(office, "slider_gang_1", "1")  # a light alone has no gang to disagree with
    assert _overrides(office)["SLIDER_GANG_1"] == "1"
    _send(office, "slider_feed_1", "Office")
    _send(office, "slider_gang_1", "1")
    assert _change(office) == ("refused", "slider_gang_1", "not_the_gang_of_that_load")
    assert _overrides(office)["SLIDER_GANG_1"] == "2"


def test_two_loads_of_one_name_keep_the_gang_that_is_set(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    twins = {f"gangbox_peripheral_{n}": {**DIMMER, "display_name": "Lamp"} for n in range(3)}
    k = _panel(mqtt_mod, tmp_path, twins, strips=True)
    _send(k, "slider_target_3", "Lamp")
    assert _overrides(k)["SLIDER_GANG_3"] == "3"  # the strip's own gang carries that name
    _send(k, "slider_gang_1", "2")
    _send(k, "slider_target_1", "Lamp")
    assert _overrides(k)["SLIDER_GANG_1"] == "2"


def test_clearing_the_last_target_stops_the_slider_service(office: Any) -> None:
    _send(office, "slider_target_1", "light.desk")
    _send(office, "slider_target_2", "Office")
    office.mod.restarts.clear()
    _send(office, "slider_target_1", "")
    assert office.mod.restarts == on("sliders")  # strip 2 is still in use
    office.mod.restarts.clear()
    _send(office, "slider_target_2", "")
    assert office.mod.restarts == off("sliders")
    assert _state(office, "slider_target_2") == ""
    assert not [word for command in office.mod.restarts for word in command if "Office" in word]


def test_a_strip_the_panel_does_not_have_is_refused(office: Any) -> None:
    for key in ("slider_target_3", "slider_gang_3", "slider_feed_9"):
        _send(office, key, "1")
        assert _change(office) == ("refused", key, "no_such_strip")
    _send(office, "slider_target_0", "light.x")  # not a slider key at all: nobody's command
    _send(office, "slider_target_10", "light.x")
    assert not Path(office.mod.OVERRIDES).exists()
    assert office.mod.restarts == []


def test_slider_entities_go_when_the_strips_do_but_not_on_a_failed_read(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(mqtt_mod, tmp_path, OFFICE, strips=True)
    k.control.variables = lambda peripheral="": (_ for _ in ()).throw(OSError("bus down"))
    k.control.peripherals = lambda: (_ for _ in ()).throw(OSError("bus down"))
    configs = _configs(k)
    assert not [key for key, config in configs.items() if not config]  # nothing withdrawn
    k.control = Control({"gangbox_peripheral_0": DIMMER})  # one gang now
    configs = _configs(k)
    gone = {key for (_, key), config in configs.items() if not config}
    assert gone == {"slider_target_2", "slider_gang_2", "slider_feed_2", "load_1"}
    recorded = mqtt_mod.common.read_topics(str(k.topics_file))
    assert not [t for t in recorded if "slider_target_2" in t]
    assert [t for t in recorded if "slider_target_1" in t]


# ---------------------------------------------------------------- nothing sent runs, and no other key is written


def test_nothing_written_from_home_assistant_runs_when_the_file_is_sourced(office: Any) -> None:
    nasty = [
        "$(touch pwned)",
        "`touch pwned`",
        '"; touch pwned; "',
        "a\ntouch pwned",
        "'; touch pwned",
    ]
    nasty += ["light.x; touch pwned", "1$(touch pwned)", "x\\"]
    keys = [*KEYS]
    keys += [f"slider_{part}_{n}" for part in ("target", "gang", "feed") for n in (1, 2)]
    _send(office, "slider_target_1", "light.desk")
    for key in keys:
        for payload in nasty:
            _send(office, key, payload)
    written = _overrides(office)
    assert written == {"SLIDER_TARGET_1": "light.desk"}
    scratch = Path(office.mod.OVERRIDES).parent / "scratch"
    scratch.mkdir()
    script = f'cd "{scratch}" && . "{office.mod.OVERRIDES}"; printf %s "$SLIDER_TARGET_1"'
    done = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, check=True)  # noqa: S603
    assert done.stdout == "light.desk"
    assert list(scratch.iterdir()) == []
    assert office.mod.restarts == on("sliders")


def test_the_file_never_gets_a_key_that_is_not_in_the_table(office: Any) -> None:
    for key in ("ha_url", "mqtt_host", "allow_camera", "capture_allow", "capture_port", "tz"):
        _send(office, key, "1")
    for key in ("../../etc/passwd", "slider_target_1/../x", "day_level/set"):
        _send(office, key, "light.desk")
    assert not Path(office.mod.OVERRIDES).exists()
    assert office.mod.restarts == []
    assert _change(office) == ("none", None, None)


# ---------------------------------------------------------------- documentation


def test_the_manual_and_the_integration_guide_name_every_entity() -> None:
    manual = (ROOT / "docs" / "MANUAL.md").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "INTEGRATION.md").read_text(encoding="utf-8")
    # The table of entities in section 2.7: a row's first cell names one entity or several.
    named = " ".join(re.findall(r"^\| ([^|]+) \|", manual, re.M))
    for s in TABLE:
        assert s.name in named, s.name
        assert re.search(rf"[`/]{s.key}[`/]", guide), s.key  # `key`, or <base>/key/set
        assert re.search(rf"`{s.var}[`=]", guide), s.var  # `VAR`, or `VAR="1"`
    for name in (
        "Slider *n* controls",
        "Slider *n* gang",
        "Slider *n* feed",
        "Last settings change",
    ):
        assert f"**{name}**" in named, name
    for key in ("slider_target_<n>", "slider_gang_<n>", "slider_feed_<n>"):
        assert f"`{key}`" in guide, key


# ---------------------------------------------------------------- always-on loads

BULBS = {
    "gangbox_peripheral_0": {**DIMMER, "display_name": "Office"},
    "gangbox_peripheral_1": {**ALWAYS_ON, "display_name": "Hue feed"},
}


@pytest.fixture
def bulbs(mqtt_mod: types.ModuleType, tmp_path: Path) -> Any:  # noqa: F811
    """Two gangs with strips; the second load is always-on (smart bulbs): it has no `on`."""
    return _panel(mqtt_mod, tmp_path, BULBS, strips=True)


def test_an_always_on_load_is_no_target_and_no_feed(bulbs: Any) -> None:
    """The slider service stops (exit 3, not restarted) when a strip is to drive a load without
    `on`: every strip was dead while Home Assistant showed the value as applied."""
    _send(bulbs, "slider_target_2", "Hue feed")
    assert _change(bulbs) == ("refused", "slider_target_2", "not_a_switchable_load")
    assert not Path(bulbs.mod.OVERRIDES).exists()
    _send(bulbs, "slider_target_2", "light.hue")
    bulbs.mod.restarts.clear()
    _send(bulbs, "slider_feed_2", "Hue feed")
    assert _change(bulbs) == ("refused", "slider_feed_2", "not_a_switchable_load")
    assert _overrides(bulbs) == {"SLIDER_TARGET_2": "light.hue"}
    assert bulbs.mod.restarts == []
    _send(bulbs, "slider_feed_2", "Office")  # the load that can be switched
    assert _overrides(bulbs)["SLIDER_FEED_2"] == "Office"
    assert _overrides(bulbs)["SLIDER_GANG_2"] == "1"


def test_the_slider_service_refuses_what_is_refused_here(bulbs: Any) -> None:
    """slider_worker.build_strips against the same loads: the pair this service refuses."""
    import sys

    if str(KIOSK) not in sys.path:
        sys.path.insert(0, str(KIOSK))
    import slider_worker

    def read(name: str) -> Any:
        variables = {
            key: types.SimpleNamespace(value=value, externally_settable=True, timestamp=1)
            for key, value in BULBS[name].items()
        }
        return types.SimpleNamespace(variables=variables)

    bus = types.SimpleNamespace(peripheral=read)
    settings = {"SLIDER_TARGET_2": "Hue feed", "SLIDER_GANG_2": "2"}
    with pytest.raises(slider_worker.SetupError, match="no wired load to drive"):
        slider_worker.build_strips(settings, bus, print, lambda entity: entity)


def test_a_gang_whose_load_cannot_be_switched_is_not_offered_for_a_wired_name(bulbs: Any) -> None:
    Path(bulbs.mod.OVERRIDES).parent.mkdir(parents=True, exist_ok=True)
    Path(bulbs.mod.OVERRIDES).write_text('SLIDER_TARGET_1="Hue feed"\n')  # by hand
    _send(bulbs, "slider_gang_1", "2")
    assert _change(bulbs) == ("refused", "slider_gang_1", "not_the_gang_of_that_load")
    assert bulbs.mod.restarts == []


def test_of_two_loads_with_one_name_the_switchable_one_is_taken(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    loads = {
        "gangbox_peripheral_0": {**ALWAYS_ON, "display_name": "Desk"},
        "gangbox_peripheral_1": {**DIMMER, "display_name": "Desk"},
    }
    k = _panel(mqtt_mod, tmp_path, loads, strips=True)
    _send(k, "slider_target_1", "Desk")
    assert _overrides(k) == {"SLIDER_TARGET_1": "Desk", "SLIDER_GANG_1": "2"}


# ---------------------------------------------------------------- the slider unit's start limit, and what cannot be saved or restarted


def test_a_run_of_slider_changes_does_not_trip_the_units_start_limit(office: Any) -> None:
    """ha-kiosk-sliders.service gives up after 5 starts in 120 s, and systemd counts a manual
    restart: the sixth change of a set-up was refused. The count is cleared before each one."""
    unit = (ROOT / "systemd" / "ha-kiosk-sliders.service").read_text(encoding="utf-8")
    assert "StartLimitBurst=5" in unit and "StartLimitIntervalSec=120" in unit
    name = "ha-kiosk-sliders.service"
    commands = [
        ("slider_target_1", "light.a"),
        ("slider_target_2", "light.b"),
        ("slider_feed_1", "Office"),
        ("slider_feed_2", "Back steps"),
        ("slider_target_1", "light.c"),
        ("slider_target_2", "light.d"),
        ("slider_feed_1", ""),
        ("slider_feed_2", ""),
        ("slider_target_2", "Office"),
    ]
    for key, payload in commands:
        _send(office, key, payload)
        assert _change(office) == ("applied", key, None)
    assert office.mod.restarts == on("sliders") * len(commands)
    restarts = [i for i, c in enumerate(office.mod.restarts) if c[1] == "restart"]
    assert all(office.mod.restarts[i - 1] == ["systemctl", "reset-failed", name] for i in restarts)


def _failing(k: Any, *words: str) -> list[list[str]]:
    """Let every systemctl call that has one of ``words`` fail; returns the calls made."""
    calls: list[list[str]] = []

    def run(command: list[str], **_: Any) -> Any:
        calls.append(command)
        return types.SimpleNamespace(returncode=int(any(word in command for word in words)))

    k.mod.subprocess = types.SimpleNamespace(run=run)
    return calls


def test_a_setting_that_cannot_be_saved_is_said(
    office: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _send(office, "dim_level", "7")
    assert _change(office) == ("applied", "dim_level", None)
    before, calls = _overrides(office), _failing(office)

    def full(*_: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(office.mod.os, "replace", full)
    for key, payload in (("photo_level", "3"), ("slider_gang_1", "2")):
        _send(office, key, payload)
        assert _change(office) == ("refused", key, "not_written")
    assert _state(office, "photo_level") == "12"  # the old value, said again
    assert _overrides(office) == before
    assert calls == []


def test_a_setting_that_was_saved_is_not_called_refused_when_systemctl_cannot_start(
    office: Any,
) -> None:
    def run(*_args: Any, **_: Any) -> None:
        raise FileNotFoundError("systemctl")

    office.mod.subprocess = types.SimpleNamespace(run=run)
    _send(office, "photo_level", "3")
    assert _change(office) == ("applied", "photo_level", "restart_failed")
    assert _state(office, "photo_level") == "3"


def test_a_restart_that_systemd_refuses_is_said(office: Any) -> None:
    calls = _failing(office, "restart")
    _send(office, "slider_target_1", "light.desk")
    assert calls == on("sliders")
    assert _change(office) == ("applied", "slider_target_1", "restart_failed")
    assert _overrides(office) == {"SLIDER_TARGET_1": "light.desk"}  # written all the same
    _send(office, "dim_level", "6")
    assert _change(office) == ("applied", "dim_level", "restart_failed")


def test_a_reset_failed_that_fails_is_nothing_to_report(office: Any) -> None:
    """It fails for a unit that was never loaded; the restart after it is what counts."""
    calls = _failing(office, "reset-failed")
    _send(office, "slider_target_1", "light.desk")
    assert calls == on("sliders")
    assert _change(office) == ("applied", "slider_target_1", None)


# ---------------------------------------------------------------- a switch is on where the feature is


@pytest.mark.parametrize(
    ("kiosk_env", "key", "reason"),
    [
        ("ALLOW_MIC=0", "kiosk_capture", "microphone_locked_and_camera_off"),
        (
            "ALLOW_MIC=0\nALLOW_CAMERA=0\nCAPTURE_VIDEO=1",
            "kiosk_capture",
            "microphone_locked_and_camera_off",
        ),
    ],
)
def test_a_switch_that_would_do_nothing_is_not_switched_on(
    panel: Any, kiosk_env: str, key: str, reason: str
) -> None:
    """It was written, shown as ON and the UI restarted, while the capture unit stayed off."""
    panel.kiosk_env.write_text(kiosk_env + "\n")
    _send(panel, key, "ON")
    assert _change(panel) == ("refused", key, reason)
    assert not Path(panel.mod.OVERRIDES).exists()
    assert panel.mod.restarts == []
    assert _state(panel, key) == "OFF"


def test_capture_goes_on_with_a_locked_microphone_once_the_camera_is_on(panel: Any) -> None:
    panel.kiosk_env.write_text("ALLOW_MIC=0\nALLOW_CAMERA=1\n")
    _send(panel, "capture_video", "ON")
    assert panel.mod.restarts == off("capture")
    panel.mod.restarts.clear()
    _send(panel, "kiosk_capture", "ON")
    assert _change(panel) == ("applied", "kiosk_capture", None)
    assert panel.mod.restarts == [*on("capture"), *UI]
    assert _state(panel, "kiosk_capture") == "ON"


@pytest.mark.parametrize(
    ("kiosk_env", "key", "shown"),
    [
        ("KIOSK_CAPTURE=1", "kiosk_capture", "ON"),
        ("KIOSK_CAPTURE=1\nALLOW_MIC=0", "kiosk_capture", "OFF"),  # its unit is not started
        ("KIOSK_CAPTURE=1\nALLOW_MIC=0\nCAPTURE_VIDEO=1", "kiosk_capture", "ON"),
        ("CAPTURE_VIDEO=1\nALLOW_CAMERA=0", "capture_video", "OFF"),
        ("KIOSK_VOICE=1\nALLOW_MIC=no", "kiosk_voice", "OFF"),
        ("INTERCOM_MIC=1\nALLOW_MIC=0", "intercom_mic", "OFF"),
        ("INTERCOM_MIC=1", "intercom_mic", "ON"),
    ],
)
def test_a_switch_is_shown_on_only_where_its_feature_is(
    panel: Any, kiosk_env: str, key: str, shown: str
) -> None:
    panel.kiosk_env.write_text(kiosk_env + "\n")
    assert _state(panel, key) == shown


def test_switching_off_what_was_not_running_does_not_restart_the_ui(panel: Any) -> None:
    panel.kiosk_env.write_text("KIOSK_CAPTURE=1\nALLOW_MIC=0\n")
    _send(panel, "kiosk_capture", "OFF")
    assert _change(panel) == ("applied", "kiosk_capture", None)
    assert panel.mod.restarts == off("capture")  # the UI saw no capture service before either
    assert _overrides(panel) == {"KIOSK_CAPTURE": "0"}


def test_a_switch_that_is_kept_off_says_what_is_stored_and_why(panel: Any) -> None:
    """Its state is off while a lock or another switch keeps it from working. The choice that is
    kept for when it can again, and the reason, go beside it."""

    def said(key: str) -> tuple[str, dict[str, str]]:
        panel._poll_settings()
        attributes = json.loads(panel.last[f"{key}/attributes"])
        return panel.last[key], {k: attributes[k] for k in ("stored", "blocked_by")}

    panel.kiosk_env.write_text('KIOSK_CAPTURE="1"\nALLOW_MIC="0"\n')
    assert said("kiosk_capture") == (
        "OFF",
        {"stored": "ON", "blocked_by": "microphone_locked_and_camera_off"},
    )
    panel.kiosk_env.write_text('KIOSK_CAPTURE="1"\n')
    assert said("kiosk_capture") == ("ON", {"stored": "ON", "blocked_by": ""})
    panel.kiosk_env.write_text('KIOSK_CAPTURE="0"\nALLOW_MIC="0"\n')
    assert said("kiosk_capture") == ("OFF", {"stored": "OFF", "blocked_by": ""})  # off by choice
    panel.kiosk_env.write_text('KIOSK_VOICE="1"\nALLOW_MIC="0"\n')
    assert said("kiosk_voice") == ("OFF", {"stored": "ON", "blocked_by": "locked_by_allow_mic"})
    assert said("screensaver")[1]["blocked_by"] == ""


# ---------------------------------------------------------------- the result outlives the restart


def test_the_result_is_said_before_the_ui_restart_ends_this_service(panel: Any) -> None:
    """Restarting the UI restarts the bridge (PartOf) and this service with it: "applied" is
    published before that call, and left in a file for the service that starts next."""
    seen: list[tuple[list[str], str | None]] = []
    panel.mod.subprocess = types.SimpleNamespace(
        run=lambda command, **_: seen.append((command, panel.last.get("settings_change")))
    )
    panel.kiosk_env.write_text("ALLOW_MIC=1\n")
    _send(panel, "kiosk_capture", "ON")
    assert [command for command, _ in seen] == [*on("capture"), *UI]
    assert seen[-1] == (UI[-1], "applied")
    assert json.loads(panel.last["settings_change/attributes"]) == {
        "entity": "kiosk_capture",
        "reason": None,
    }
    handed = Path(panel.mod.OVERRIDES).parent / "settings-change"
    assert json.loads(handed.read_text())["entity"] == "kiosk_capture"

    class Client:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.on_connect = self.on_message = None

        def will_set(self, *args: Any, **kwargs: Any) -> None:
            pass

        def reconnect_delay_set(self, *args: Any) -> None:
            pass

    panel.mod.mqtt.Client = Client
    panel.mod.mqtt.CallbackAPIVersion = types.SimpleNamespace(VERSION2=2)
    info = {"device_id": "0123456789abcdef"}
    after = panel.mod.KioskMqtt({}, panel.control, info)  # the service that starts next
    assert after.change == ("applied", "kiosk_capture", "")
    assert not handed.exists()
    assert panel.mod.KioskMqtt({}, panel.control, info).change == ("none", "", "")


def test_a_change_that_leaves_this_service_running_hands_nothing_over(panel: Any) -> None:
    for key, payload in (("dim_level", "7"), ("kiosk_voice", "ON"), ("capture_video", "ON")):
        _send(panel, key, payload)
    assert not (Path(panel.mod.OVERRIDES).parent / "settings-change").exists()


@pytest.mark.parametrize(
    "content",
    [
        '{"at": %(old)s, "entity": "kiosk_capture"}',
        '{"at": %(ahead)s, "entity": "kiosk_capture"}',
        '{"at": %(now)s, "entity": "ha_url"}',
        '{"at": %(now)s, "entity": ["kiosk_capture"]}',
        '{"at": "soon", "entity": "kiosk_capture"}',
        '{"entity": "kiosk_capture"}',
        "[1, 2]",
        "not json",
        "",
    ],
)
def test_only_a_fresh_result_of_this_service_is_taken_over(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    content: str,
) -> None:
    handed = tmp_path / "settings-change"
    handed.write_text(content % {"now": 1000, "old": 1000 - 301, "ahead": 1001})
    assert mqtt_mod.change_taken_over(str(handed), 1000) == ("none", "", "")
    handed.write_text('{"at": 700, "entity": "kiosk_capture"}')
    assert mqtt_mod.change_taken_over(str(handed), 1000) == ("applied", "kiosk_capture", "")
    assert not handed.exists()
    assert mqtt_mod.change_taken_over(str(handed), 1000) == ("none", "", "")


# ---------------------------------------------------------------- levels


@pytest.mark.parametrize(
    ("day", "key", "payload", "written"),
    [
        ("10", "min_level", "15", "10"),
        ("10", "dim_level", "12", "10"),
        ("10", "min_level", "4", "4"),
        ("1", "dim_level", "9", "1"),
        ("", "min_level", "15", "15"),  # no day level set: 15
        ("bright", "dim_level", "15", "15"),
        ("10", "photo_level", "15", "15"),  # the screensaver's own level is not tied to it
    ],
)
def test_the_darkest_and_the_dimmed_level_are_not_written_above_the_day_level(
    panel: Any, day: str, key: str, payload: str, written: str
) -> None:
    """MIN_LEVEL above DAY_LEVEL turned the ambient scaling round and made "Room light"
    negative."""
    panel.kiosk_env.write_text(f"DAY_LEVEL={day}\n" if day else "")
    _send(panel, key, payload)
    assert _overrides(panel) == {panel.mod.SETTING_BY_KEY[key].var: written}
    assert _state(panel, key) == written
    # The day level as Home Assistant set it counts too.
    Path(panel.mod.OVERRIDES).write_text('DAY_LEVEL="3"\n')
    _send(panel, key, "15")
    assert _overrides(panel)[panel.mod.SETTING_BY_KEY[key].var] == (
        "15" if key == "photo_level" else "3"
    )


# ---------------------------------------------------------------- a plug-in panel: touch sliders, no loads

PLUG_IN = {"hardware_peripheral": {"num_cap_touch_sliders": "2"}, "faceplate_peripheral": {}}


def test_a_panel_without_wired_loads_can_still_set_its_sliders(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(mqtt_mod, tmp_path, PLUG_IN, strips=True)
    assert _slider_keys(k) == {
        "slider_target_1",
        "slider_target_2",
    }  # no gang to choose, nothing to feed
    assert not [key for (kind, key), v in _configs(k).items() if kind == "light" and v]
    _send(k, "slider_target_2", "light.wall_lamp_left")
    assert _overrides(k) == {"SLIDER_TARGET_2": "light.wall_lamp_left"}
    assert _change(k) == ("applied", "slider_target_2", None)
    _send(k, "slider_target_1", "Ceiling")
    assert _change(k) == ("refused", "slider_target_1", "not_a_load_of_this_panel")
    _send(k, "slider_target_3", "light.wall_lamp_left")
    assert _change(k)[0] == "refused"


def test_a_strip_count_that_cannot_be_read_takes_no_slider_away(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(mqtt_mod, tmp_path, PLUG_IN, strips=True)
    variables = k.control.variables

    def failing(name: str) -> Any:
        if name == "hardware_peripheral":
            raise OSError("bus")
        return variables(name)

    k.control.variables = failing
    assert ("text", "slider_target_2") in {key for key, v in _configs(k).items() if v}


def test_a_strip_count_never_read_withdraws_nothing(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _panel(mqtt_mod, tmp_path, {"faceplate_peripheral": {}}, strips=True)
    assert not [key for (_, key), v in _configs(k).items() if key.startswith("slider_") and not v]


def test_the_panels_own_strip_count_wins_over_its_gangs(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    loads = {**OFFICE, "hardware_peripheral": {"num_cap_touch_sliders": "1"}}
    k = _panel(mqtt_mod, tmp_path, loads, strips=True)
    keys = {key for _, key in _configs(k)}
    assert "slider_target_1" in keys
    assert "slider_target_2" not in keys


# ---------------------------------------------------------------- what each setting does


def test_every_setting_says_what_it_does(panel: Any) -> None:
    said = {}
    for (_component, key), config in _configs(panel).items():
        if config.get("entity_category") != "config":
            continue
        if (
            "json_attributes_template" not in config
        ):  # a switch, or what needs a permission: its attributes have a topic of their own
            assert config["json_attributes_topic"] == f"{config['state_topic']}/attributes", key
            panel._poll_settings()
            attributes = json.loads(panel.last[f"{key}/attributes"])
            permission = [name for name in attributes if name in ("needs_permission", "within")]
            assert bool(permission) is (
                panel.mod.SETTING_BY_KEY[key].var in panel.mod.common.GUARDED
            )
            switch = ["stored", "blocked_by"] if _component == "switch" else []
            assert list(attributes) == ["explanation", *switch, *permission]
            said[key] = attributes["explanation"]
            continue
        assert config["json_attributes_topic"] == config["state_topic"], key
        template = config["json_attributes_template"]
        assert "{{" not in template and "{%" not in template and "{#" not in template
        attributes = json.loads(template)
        assert list(attributes) == ["explanation"]
        said[key] = attributes["explanation"]
    assert set(KEYS) <= set(said)
    for key, text in said.items():
        assert 20 < len(text) <= 255 and text.endswith("."), key
    assert len(set(said.values())) == len(said)
