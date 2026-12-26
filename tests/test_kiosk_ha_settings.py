"""The rest of the panel's settings as Home Assistant entities.

Screen timing, the motion wake mode, capture / camera / live view, voice, intercom, the physical
touch sliders and the names of the wired lights. One table in ha-kiosk-mqtt.py (SETTINGS) drives
registration, validation, state and what is restarted, and most tests here walk that table.

Plain pytest, no Home Assistant: the kiosk scripts are loaded by path, paho and the bus are stubs,
systemctl is recorded and never run. The QML is only read: there is no QML engine here. Nothing
below has been seen on a panel.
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

from tests.test_kiosk_always_on_load import ALWAYS_ON, DIMMER, SWITCH, Control
from tests.test_kiosk_capture_camera import capture
from tests.test_kiosk_discovery_withdraw import NODE, _kiosk_mqtt
from tests.test_kiosk_hardware import KIOSK, _input_tree, _shell_function
from tests.test_kiosk_overrides import (
    mqtt_mod,  # noqa: F401  (fixture)
    set_override,
)
from tests.test_kiosk_qml_env import READ_STDIN, _function, _node, needs_node
from tests.test_kiosk_settings_keys import _setup_keys

ROOT = Path(__file__).resolve().parent.parent
BASE = f"brilliant_kiosk/{NODE}"
DISPLAY = ["systemctl", "restart", "ha-kiosk-display"]
UI = ["systemctl", "--no-block", "restart", "ha-kiosk"]
STRIPS = {"event0": ("brilliant_captouch", "0"), "event1": ("touchscreen", "3")}
OFFICE = {
    "gangbox_peripheral_0": {"display_name": "Back steps", "on": "0", "power": "0"},
    "gangbox_peripheral_1": {**DIMMER, "display_name": "Office"},
}
# Never to be set from Home Assistant: connection, secrets, who may reach the panel, the locks.
# (SECURITY_HIDE_TAB may: it only takes the tab away, and brings back none that SECURITY_TAB=0 hides.)
NEVER = re.compile(
    r"HA_URL|TOKEN|MQTT_.*|KIOSK_MQTT|TZ|TZ_LOCAL|ALLOW_.*|.*_ALLOW|.*_PORT|.*_BIND|PANEL_GROUP"
    r"|SECURITY_(?!HIDE_TAB$).*|.*_DIRS?|TOUCH_DEVICE"
)


def on(unit: str) -> list[list[str]]:
    name = f"ha-kiosk-{unit}.service"
    # The slider unit alone has a start limit, which a run of changes must not trip.
    clear = [["systemctl", "reset-failed", name]] if unit == "sliders" else []
    return [["systemctl", "enable", name], *clear, ["systemctl", "restart", name]]


def off(unit: str) -> list[list[str]]:
    return [["systemctl", "disable", "--now", f"ha-kiosk-{unit}.service"]]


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
        return [(option, option) for option in s.options]
    if s.kind == "text":
        return {
            "sleep_start": [("22:15", "22:15"), ("00:00", "00:00")],
            "sleep_end": [("07:00", "07:00"), ("23:59", "23:59")],
            "night_entity": [("switch.sleep_mode", "switch.sleep_mode"), ("", "")],  # or none
            "light_sensor": [("sensor.hall_illuminance", "sensor.hall_illuminance"), ("", "")],
            "screensaver_color": [
                ("#0A1b2c", "#0A1b2c"),
                ("#000000 #ffffff 0", "#000000 #ffffff 0"),
                ("#111111 #222222 #333333 #444444 359", "#111111 #222222 #333333 #444444 359"),
            ],
            "custom_theme": [
                (
                    "bg #0b1526 #1a2f4f 180; card #16243A; radius 12; line 0.5",
                    "bg #0b1526 #1a2f4f 180; card #16243A; radius 12; line 0.5",
                ),
                ("", ""),
            ],
            "ha_photo_folder": [
                ("Kitchen", "Kitchen"),
                ("Rooms/Bobs", "Rooms/Bobs"),
                ("", ""),
            ],
            "gesture_lights": [
                ("light.ceiling,light.desk_lamp", "light.ceiling,light.desk_lamp"),
                ("", ""),
            ],
        }[s.key]
    if s.reader == "word":
        return [("ON", "day"), ("OFF", "off")]
    return [("ON", "1"), ("OFF", "0")]


def _settings(mod: types.ModuleType) -> list[Any]:
    return list(mod.SETTINGS)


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


TABLE = _load().SETTINGS
KEYS = [s.key for s in TABLE]
# What every entity of the table shows on a panel where nothing was ever set.
UNSET = {
    "screensaver": "ON",
    "night_mode": "ON",
    "motion_wake": "ON",
    "motion_ends_screensaver": "OFF",
    "smart_dim": "ON",
    "day_level": "15",
    "night_level": "15",
    "idle_brightness": "100",
    "night_idle_brightness": "0",
    "motion_shows": "kiosk",
    "night_motion_shows": "nothing",
    "motion_keeps_open": "OFF",
    "motion_stay_score": "60",
    "sleep_start": "21:00",
    "sleep_end": "06:30",
    "night_source": "clock",
    "night_entity": "",
    "ha_photo_folder": "",
    "light_sensor": "",
    "night_tint": "OFF",
    "night_tint_strength": "100",
    "text_scale": "1.0",
    "tab_labels": "auto",
    "theme": "default",
    "custom_theme": "",
    "security_hide_tab": "OFF",
    "idle_dim_secs": "300",
    "screensaver_secs": "60",
    "night_screensaver_secs": "0",
    "night_wake_secs": "180",
    "dim_level": "4",
    "photo_level": "12",
    "night_photo_level": "4",
    "min_level": "5",
    "photo_secs": "15",
    "screensaver_weather": "ON",
    "motion_clear_secs": "60",
    "motion_strong_secs": "1",
    "motion_wake_score": "25",
    "faceplate_color": "white",
    "stock_art": "fallback",
    "screensaver_color": "#000000",
    "kiosk_capture": "OFF",
    "capture_video": "OFF",
    "capture_hide_tab": "OFF",
    "capture_live_view": "OFF",
    "capture_live_max_secs": "600",
    "capture_live_size": "640x360",
    "capture_live_fps": "10",
    "capture_live_quality": "50",
    "capture_live_notice": "ON",
    "capture_live_still_secs": "0",
    "capture_live_still_motion": "OFF",
    "capture_live_still_always": "OFF",
    "capture_live_h264": "OFF",
    "capture_live_audio": "OFF",
    "kiosk_voice": "OFF",
    "kiosk_intercom": "OFF",
    "intercom_mic": "OFF",
    "gesture_lights": "",
    "slider_slide_off": "ON",
    "slider_overlay": "ON",
}
# What a change of each setting runs when the unit it belongs to is wanted (ON / a new value) and
# when it is not (OFF). With an empty kiosk.env: no lock, and no other feature switched on.
RUNS = {
    "screensaver": [DISPLAY],
    "night_mode": [DISPLAY],
    "motion_wake": [DISPLAY],
    "motion_ends_screensaver": [DISPLAY],
    "smart_dim": [DISPLAY],
    "day_level": [DISPLAY],
    "night_level": [DISPLAY],
    "idle_brightness": [DISPLAY],
    "night_idle_brightness": [DISPLAY],
    "motion_shows": [DISPLAY],
    "night_motion_shows": [DISPLAY],
    "motion_keeps_open": [DISPLAY],
    "motion_stay_score": [],  # the display service reads it each time it judges a movement
    "sleep_start": [DISPLAY],
    "sleep_end": [DISPLAY],
    "night_source": [DISPLAY],
    "night_entity": [DISPLAY],
    "ha_photo_folder": [],  # ha-kiosk-photos.py looks at the files itself
    "light_sensor": [],  # ha-kiosk-ambient.py reads the files at every look
    "night_tint": [DISPLAY],
    "night_tint_strength": [],  # the native UI reads the files every 5 s
    "text_scale": [DISPLAY],
    "tab_labels": [DISPLAY],
    "theme": [],  # the native UI reads the files every 5 s
    "custom_theme": [],
    "security_hide_tab": [UI],
    "idle_dim_secs": [DISPLAY],
    "screensaver_secs": [DISPLAY],
    "night_screensaver_secs": [DISPLAY],
    "night_wake_secs": [DISPLAY],
    "dim_level": [DISPLAY],
    "photo_level": [DISPLAY],
    "night_photo_level": [DISPLAY],
    "min_level": [],
    "photo_secs": [],
    "screensaver_weather": [],
    "motion_clear_secs": [],
    "motion_strong_secs": [DISPLAY],
    "motion_wake_score": [],  # the bridge reads it every 2 s
    "faceplate_color": [],  # nothing on the panel reads it: the page in Home Assistant draws by it
    "stock_art": [DISPLAY],
    "screensaver_color": [],  # Screensaver.qml reads it from the files
    "kiosk_capture": [*on("capture"), UI],
    "capture_video": off("capture"),  # KIOSK_CAPTURE is not on: the unit stays off
    "capture_hide_tab": [*off("capture"), UI],
    "capture_live_view": [*on("capture"), UI],  # with what it needs (NEEDS) in kiosk.env
    "capture_live_max_secs": off("capture"),
    "capture_live_size": off("capture"),
    "capture_live_fps": off("capture"),
    "capture_live_quality": off("capture"),
    "capture_live_notice": off("capture"),
    "capture_live_still_secs": off("capture"),
    "capture_live_still_motion": off("capture"),  # with what it needs (NEEDS)
    "capture_live_still_always": off("capture"),  # the same
    "capture_live_h264": off("capture"),
    "capture_live_audio": off("capture"),
    "kiosk_voice": on("voice"),
    "kiosk_intercom": on("intercom"),
    "intercom_mic": off("intercom"),  # KIOSK_INTERCOM is not on
    "gesture_lights": [UI],
    "slider_slide_off": off("sliders"),  # no slider is set
    "slider_overlay": off("sliders"),  # the same
}
# What a switch needs in the settings before Home Assistant may switch it on.
NEEDS = {
    "capture_live_view": 'KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="1"\n',
    "capture_live_still_motion": 'CAPTURE_LIVE_STILL_SECS="60"\n',
    "capture_live_still_always": 'CAPTURE_LIVE_STILL_SECS="60"\n',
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
    written = {s.var for s in TABLE} | {"LOAD_NAMES"}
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
            assert config["options"] == list(s.options)
        if s.kind == "text":
            assert (config["mode"], config["min"], config["max"]) == ("text", s.low, s.high)
            assert config["pattern"] == s.pattern
    change = configs[("sensor", "settings_change")]
    assert change["entity_category"] == "diagnostic"
    assert change["options"] == ["none", "applied", "unchanged", "refused"]


def test_the_ranges_are_the_ones_the_readers_use(panel: Any) -> None:
    configs = _configs(panel)
    live = configs[("number", "capture_live_max_secs")]
    assert (live["min"], live["max"], live["mode"]) == (0, 7200, "box")
    quality = configs[("number", "capture_live_quality")]
    assert (quality["min"], quality["max"], quality["mode"]) == (30, 85, "slider")
    assert configs[("select", "capture_live_fps")]["options"] == ["5", "10", "15", "30"]
    for hour in ("motion_shows", "night_motion_shows"):
        shown = ["nothing", "kiosk", "screensaver", "screensaver_then_kiosk"]
        assert configs[("select", hour)]["options"] == shown
    assert configs[("number", "motion_strong_secs")]["max"] == 10
    for level in ("night_level", "dim_level", "photo_level", "night_photo_level", "min_level"):
        assert (configs[("number", level)]["min"], configs[("number", level)]["max"]) == (1, 15)
    # The capture service's own reading of the three (its _live_config).
    capture = (KIOSK / "ha-kiosk-capture.py").read_text(encoding="utf-8")
    assert '_env_int(env, "CAPTURE_LIVE_FPS", 10, 5, 30)' in capture
    assert '_env_int(env, "CAPTURE_LIVE_QUALITY", 50, 30, 85)' in capture
    assert '_zero_or(env, "CAPTURE_LIVE_MAX_SECS", 600, 30, 7200)' in capture
    assert '_zero_or(env, "CAPTURE_LIVE_STILL_SECS", 0, 30, 3600)' in capture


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
    before = {
        "screensaver night_mode motion_wake motion_ends_screensaver smart_dim night_tint": "switch",
        "day_level idle_brightness motion_stay_score night_tint_strength": "number",
        "motion_shows night_source text_scale tab_labels": "select",
        "sleep_start sleep_end night_entity": "text",
        "wake": "button",
        "load": "light",
    }
    for keys, component in before.items():
        for key in keys.split():
            assert configs[(component, key)]["unique_id"] == f"{NODE}_{key}"
    # All of them but the button and the light are lines of the table now.
    assert {key for keys in before for key in keys.split()} - set(KEYS) == {"wake", "load"}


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


@pytest.mark.parametrize(
    ("line", "photos", "becomes"),
    [
        ("STOCK_ART=off", "/photos/mine.jpg\n", {"STOCK_ART": "fallback"}),
        ("STOCK_ART=off", "", {}),  # photos from Home Assistant may still be on their way
        ("STOCK_ART=off", None, {}),  # the display service has not looked yet
        ("STOCK_ART=mix", "", {}),
        ("", "", {}),
    ],
)
def test_the_older_choice_off_becomes_the_one_that_looks_the_same(
    panel: Any, tmp_path: Path, line: str, photos: str | None, becomes: dict[str, str]
) -> None:
    panel.c.is_connected = lambda: True
    panel.kiosk_only = True
    panel.kiosk_env.write_text(line + "\n")
    listed = tmp_path / "photos.txt"
    panel.mod.PHOTO_LIST = str(listed)
    if photos is not None:
        listed.write_text(photos)
    panel._poll()
    panel._poll()
    assert _overrides(panel) == becomes
    assert panel.mod.restarts == ([DISPLAY] if becomes else [])


def test_the_older_choice_off_shows_as_a_color_while_there_are_no_photos(panel: Any) -> None:
    line = panel.mod.SETTING_BY_KEY["stock_art"]
    assert panel.mod.setting_state(line, {"STOCK_ART": "off"}) == "color"


@pytest.mark.parametrize("payload", ["on", "On", "ON"])
def test_a_switch_takes_its_command_in_any_case(panel: Any, payload: str) -> None:
    _send(panel, "smart_dim", payload)
    assert _overrides(panel) == {"SMART_DIM": "1"}


def test_the_older_choice_off_is_changed_once_the_photos_are_listed(
    panel: Any, tmp_path: Path
) -> None:
    panel.c.is_connected = lambda: True
    panel.kiosk_only = True
    panel.kiosk_env.write_text("STOCK_ART=off\n")
    listed = tmp_path / "photos.txt"
    panel.mod.PHOTO_LIST = str(listed)
    listed.write_text("")
    panel._poll()
    listed.write_text("/photos/mine.jpg\n")
    panel._poll()
    assert _overrides(panel) == {"STOCK_ART": "fallback"}


@pytest.mark.parametrize(
    ("line", "key", "shown"),
    [
        ("IDLE_DIM_SECS=120", "idle_dim_secs", "120"),
        ("IDLE_DIM_SECS=5", "idle_dim_secs", "10"),  # by hand, below what the entity offers
        ("IDLE_DIM_SECS=soon", "idle_dim_secs", "300"),
        ("SCREENSAVER_SECS=0", "screensaver_secs", "0"),
        ("SCREENSAVER_SECS=3", "screensaver_secs", "10"),  # as the display service takes it
        ("SCREENSAVER_SECS=x", "screensaver_secs", "60"),
        ("DIM_LEVEL=0", "dim_level", "1"),
        ("PHOTO_LEVEL=15", "photo_level", "15"),
        ("MOTION_WAKE=always", "motion_wake", "ON"),
        ("MOTION_WAKE=off", "motion_wake", "OFF"),
        ("MOTION_WAKE=0", "motion_wake", "OFF"),  # ha-kiosk-display.sh: off|0
        ("MOTION_WAKE=sometimes", "motion_wake", "ON"),
        # What the night has while it was never set: what there was for it before.
        ("MOTION_WAKE=always", "night_motion_shows", "kiosk"),
        ("MOTION_WAKE=always\nMOTION_SHOWS=screensaver", "night_motion_shows", "screensaver"),
        ("MOTION_WAKE=day\nMOTION_SHOWS=screensaver", "night_motion_shows", "nothing"),
        ("MOTION_WAKE=always\nNIGHT_MOTION_SHOWS=nothing", "night_motion_shows", "nothing"),
        ("MOTION_WAKE=always\nNIGHT_MOTION_SHOWS=x", "night_motion_shows", "kiosk"),
        ("DIM_LEVEL=7", "night_photo_level", "7"),
        ("DIM_LEVEL=7\nPHOTO_LEVEL=3", "night_photo_level", "3"),
        ("DAY_LEVEL=9", "night_level", "9"),
        ("DAY_LEVEL=9\nNIGHT_LEVEL=3", "night_level", "3"),
        ("DIM_LEVEL=7\nNIGHT_PHOTO_LEVEL=9", "night_photo_level", "9"),
        ("NIGHT_SCREENSAVER_SECS=3", "night_screensaver_secs", "10"),
        ("STOCK_ART=mix", "stock_art", "mix"),
        ("STOCK_ART=Mix", "stock_art", "fallback"),
        ("SCREENSAVER_WEATHER=0", "screensaver_weather", "OFF"),
        ("SCREENSAVER_WEATHER=No", "screensaver_weather", "OFF"),
        ("SCREENSAVER_WEATHER=1", "screensaver_weather", "ON"),
        ("SCREENSAVER_WEATHER=nope", "screensaver_weather", "ON"),
        ("KIOSK_VOICE=1", "kiosk_voice", "ON"),
        ("KIOSK_VOICE=true", "kiosk_voice", "OFF"),  # the service wants exactly 1
        ("CAPTURE_LIVE_FPS=15", "capture_live_fps", "15"),
        ("CAPTURE_LIVE_FPS=7", "capture_live_fps", "10"),  # not a rate the sensor was run at
        ("CAPTURE_LIVE_FPS=60", "capture_live_fps", "30"),  # clamped first, as the service does
        ("CAPTURE_LIVE_QUALITY=99", "capture_live_quality", "85"),
        ("CAPTURE_LIVE_QUALITY=-4", "capture_live_quality", "30"),
        ("CAPTURE_LIVE_MAX_SECS=x", "capture_live_max_secs", "600"),
    ],
)
def test_the_state_is_the_setting_as_its_reader_takes_it(
    panel: Any, line: str, key: str, shown: str
) -> None:
    panel.kiosk_env.write_text(line + "\n")
    assert _state(panel, key) == shown
    Path(panel.mod.OVERRIDES).parent.mkdir(parents=True, exist_ok=True)
    panel.kiosk_env.write_text("")
    Path(panel.mod.OVERRIDES).write_text(line + "\n")  # an override wins, read the same way
    assert _state(panel, key) == shown


@pytest.mark.parametrize(
    ("value", "taken"), [("12", 12), ("4", 5), ("16", 15), ("7", 7), ("", 10), ("x", 10)]
)
def test_the_live_view_numbers_are_shown_as_the_capture_service_reads_them(
    mqtt_mod: types.ModuleType,  # noqa: F811
    value: str,
    taken: int,
) -> None:
    """The service's own _env_int, taken from its source, reads through common.env_int."""
    tree = ast.parse((KIOSK / "ha-kiosk-capture.py").read_text(encoding="utf-8"))
    keep = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_env_int"]
    scope: dict[str, Any] = {"_common": lambda: mqtt_mod.common}
    exec(compile(ast.Module(keep, []), "ha-kiosk-capture.py", "exec"), scope)  # noqa: S102
    env = {"CAPTURE_LIVE_FPS": value}
    assert scope["_env_int"](env, "CAPTURE_LIVE_FPS", 10, 5, 15) == taken
    assert mqtt_mod.common.env_int(value, "10", 5, 15) == str(taken)
    assert mqtt_mod.common.env_int(None, "10", 5, 15) == "10"


@pytest.mark.parametrize("key", ["capture_live_max_secs", "capture_live_still_secs"])
@pytest.mark.parametrize("value", ["", "0", "1", "29", "30", "31", "3600", "99999", "x", "-5"])
def test_a_time_with_a_zero_of_its_own_is_what_the_capture_service_makes_of_it(
    panel: Any, key: str, value: str
) -> None:
    """0 is "no limit" or "no stills", and the service takes 1 to 29 as 30: so must the entity."""
    s = panel.mod.SETTING_BY_KEY[key]
    panel.kiosk_env.write_text(f"{s.var}={value}\n")
    name = {"capture_live_max_secs": "max", "capture_live_still_secs": "still"}[key]
    taken = capture._live_config({s.var: value})[name]
    assert _state(panel, key) == str(taken)
    if value.isdigit():  # and a command writes no other number than the one it then shows
        _send(panel, key, value)
        assert _state(panel, key) == str(taken)
        assert _overrides(panel).get(s.var, str(taken)) == str(taken)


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
        ("motion_shows", "Kiosk", "not_an_option"),
        ("motion_shows", "", "not_an_option"),
        ("screensaver", "yes", "not_an_option"),
        ("screensaver", "", "not_an_option"),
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
        ("gesture_lights", "light.a,"),
        ("gesture_lights", "light.a, light.b"),
        ("gesture_lights", "switch.a"),
        ("gesture_lights", ",".join(f"light.l{n}" for n in range(9))),
        ("screensaver_color", ""),
        ("screensaver_color", "red"),
        ("screensaver_color", "#12345"),
        ("screensaver_color", "#111111 90"),
        ("screensaver_color", "#111111 #222222"),
        ("screensaver_color", "#111111 #222222 360"),
        ("screensaver_color", "#111111 #222222 #333333 #444444 #555555 0"),
        ("custom_theme", "bg red"),
        ("custom_theme", "bg #111111 #222222"),
        ("custom_theme", "card #111111 #222222 90"),
        ("custom_theme", "card #111111;"),
        ("custom_theme", "shadow #111111"),
        ("custom_theme", "radius #111111"),
        ("ha_photo_folder", "/a"),
        ("ha_photo_folder", "a/"),
        ("ha_photo_folder", "a//b"),
        ("ha_photo_folder", ".."),
        ("ha_photo_folder", "a/../b"),
        ("night_entity", "switch."),
        ("night_entity", "Switch.a"),
        ("sleep_start", "24:00"),
        ("sleep_start", "7:00"),
        ("sleep_end", "07:60"),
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
        ("screensaver_secs", "0", "0"),
        ("screensaver_secs", "4", "10"),
        ("night_wake_secs", "-3", "5"),
        ("dim_level", "0", "1"),
        ("photo_level", "40", "15"),
        ("capture_live_max_secs", "50000", "7200"),
        ("capture_live_quality", "12.9", "30"),
        ("motion_strong_secs", "0", "1"),
        ("motion_strong_secs", "11", "10"),
        ("photo_secs", "2", "5"),
    ],
)
def test_a_number_outside_its_range_is_kept_within_it(
    panel: Any, key: str, payload: str, written: str
) -> None:
    _send(panel, key, payload)
    assert _overrides(panel)[panel.mod.SETTING_BY_KEY[key].var] == written
    assert _state(panel, key) == written


@pytest.mark.parametrize(
    "key",  # one of each kind
    ["day_level", "motion_shows", "smart_dim", "sleep_start", "slider_target_1", "load_name_0"],
)
def test_a_retained_command_is_never_applied(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    key: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The broker delivers a retained message again at every reconnect: applied, it would restart
    a service each time and put back a value changed since."""
    k = _panel(mqtt_mod, tmp_path, OFFICE, strips=True)
    _ready(k, key)
    payload = {"slider_target_1": "light.office", "slider_gang_1": "2", "load_name_0": "Steps"}
    s = mqtt_mod.SETTING_BY_KEY.get(key)
    good = payload[key] if s is None else _sample(s)[0][0]
    for _ in range(3):
        _send(k, key, good, retain=True)
    assert not Path(mqtt_mod.OVERRIDES).exists()
    assert mqtt_mod.restarts == []
    assert capsys.readouterr().out.count("a retained command was ignored") == 1  # said once
    assert _change(k) == ("refused", key, "retained_command")
    _send(k, key, good)  # the same command, not retained
    assert Path(mqtt_mod.OVERRIDES).exists()


def test_a_command_for_what_the_panel_has_already_changes_nothing(panel: Any) -> None:
    panel.kiosk_env.write_text('IDLE_DIM_SECS="120"\nKIOSK_VOICE="1"\nSTOCK_ART="mix"\n')
    for key, payload in (("idle_dim_secs", "120"), ("kiosk_voice", "ON"), ("stock_art", "mix")):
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
    reported in "Last settings change"; a retained one is ignored like any other."""
    _send(panel, "screensaver", "OFF")
    _send(panel, "day_level", "9")
    _send(panel, "motion_shows", "screensaver")
    _send(panel, "motion_stay_score", "40")
    written = {
        "SCREENSAVER": "0",
        "DAY_LEVEL": "9",
        "MOTION_SHOWS": "screensaver",
        "MOTION_STAY_SCORE": "40",
    }
    assert _overrides(panel) == written
    assert panel.mod.restarts == [DISPLAY] * 3
    assert _change(panel) == ("applied", "motion_stay_score", None)
    _send(panel, "day_level", "3", retain=True)
    assert _overrides(panel) == written
    assert panel.mod.restarts == [DISPLAY] * 3
    assert _change(panel) == ("refused", "day_level", "retained_command")


def test_the_motion_sensor_takes_a_new_clear_time_at_once(panel: Any) -> None:
    """MOTION_CLEAR_SECS is read by this service, from its own settings."""
    _send(panel, "motion_clear_secs", "90")
    assert panel.env["MOTION_CLEAR_SECS"] == "90"
    assert panel.mod.restarts == []


# ---------------------------------------------------------------- motion wake, and the night


def test_the_motion_wake_switch_keeps_an_always_that_is_in_the_settings_file(panel: Any) -> None:
    panel.kiosk_env.write_text("MOTION_WAKE=always\n")
    _send(panel, "motion_wake", "ON")
    assert _change(panel) == ("unchanged", "motion_wake", None)
    assert not Path(panel.mod.OVERRIDES).exists()  # it is what the panel has: nothing to write


def test_a_change_for_the_day_leaves_the_night_as_it_was(panel: Any) -> None:
    """Unset, the night's choice follows the other two settings: it is written down with them."""
    panel.kiosk_env.write_text("MOTION_WAKE=always\nMOTION_SHOWS=screensaver\n")
    _send(panel, "motion_shows", "kiosk")
    assert _overrides(panel) == {"MOTION_SHOWS": "kiosk", "NIGHT_MOTION_SHOWS": "screensaver"}
    _send(panel, "motion_wake", "OFF")
    _send(panel, "motion_wake", "ON")
    _send(panel, "motion_shows", "nothing")
    assert _state(panel, "night_motion_shows") == "screensaver"
    _send(panel, "night_motion_shows", "nothing")
    assert _state(panel, "motion_shows") == "nothing"


def test_the_motion_wake_switch_writes_off_and_day(panel: Any) -> None:
    _send(panel, "motion_wake", "OFF")
    assert _overrides(panel) == {"MOTION_WAKE": "off"}
    _send(panel, "motion_wake", "ON")
    # Whatever was not ON used to switch it off without a word: it is refused now, and said.
    for payload in ("anything", "1", "", "day"):
        _send(panel, "motion_wake", payload)
        assert _overrides(panel) == {"MOTION_WAKE": "day"}
        assert _change(panel) == ("refused", "motion_wake", "not_an_option")
    assert panel.mod.restarts == [DISPLAY] * 2
    for hand_written, shown in (("0", "OFF"), ("sometimes", "ON"), ("always", "ON")):
        Path(panel.mod.OVERRIDES).write_text(f'MOTION_WAKE="{hand_written}"\n')
        assert _state(panel, "motion_wake") == shown  # as ha-kiosk-display.sh takes it


# ---------------------------------------------------------------- several settings at once


def test_several_settings_restart_what_they_need_once(panel: Any) -> None:
    wanted = {"day_level": "9", "idle_dim_secs": "120", "night_motion_shows": "kiosk"}
    _send(panel, "settings", json.dumps(wanted))
    assert _overrides(panel) == {
        "DAY_LEVEL": "9",
        "IDLE_DIM_SECS": "120",
        "NIGHT_MOTION_SHOWS": "kiosk",
    }
    assert panel.mod.restarts == [DISPLAY]
    assert _change(panel) == ("applied", "settings", None)
    panel.mod.restarts.clear()
    _send(panel, "settings", json.dumps(wanted))
    assert (panel.mod.restarts, _change(panel)) == ([], ("unchanged", "settings", None))
    _send(panel, "day_level", "10")  # one alone restarts at once, as before
    assert panel.mod.restarts == [DISPLAY]


def test_of_several_settings_the_refused_ones_keep_their_old_value(panel: Any) -> None:
    wanted = {"motion_shows": "sometimes", "load": "ON", "day_level": "8"}
    _send(panel, "settings", json.dumps(wanted))
    assert _overrides(panel) == {"DAY_LEVEL": "8"}
    assert _change(panel) == ("applied", "settings", "not_an_option")


def test_a_setting_that_needs_another_one_is_taken_whatever_the_order(panel: Any) -> None:
    wanted = {"capture_live_still_always": "ON", "capture_live_still_secs": "60"}
    _send(panel, "capture_live_still_always", "ON")
    assert _change(panel)[0] == "refused"
    panel.mod.restarts.clear()
    _send(panel, "settings", json.dumps(wanted))
    assert _overrides(panel)["CAPTURE_LIVE_STILL_ALWAYS"] == "1"
    assert len(panel.mod.restarts) == 1


@pytest.mark.parametrize("payload", ["", "ON", "[]", "{}", '{"day_level": 9}'])
def test_what_is_no_object_of_settings_is_refused(panel: Any, payload: str) -> None:
    _send(panel, "settings", payload)
    assert _overrides(panel) == {}
    assert _change(panel) == ("refused", "settings", "not_an_option")


# ---------------------------------------------------------------- the privacy locks


@pytest.mark.parametrize(
    ("lock", "key"),
    [
        ("ALLOW_MIC=0", "kiosk_voice"),
        ("ALLOW_MIC=off", "intercom_mic"),
        ("ALLOW_MIC=0", "capture_live_audio"),
        ("ALLOW_MIC=locked", "kiosk_voice"),
        ("ALLOW_CAMERA=0", "capture_video"),
        ("ALLOW_CAMERA= No ", "capture_live_view"),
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
        "capture_live_audio": "ALLOW_MIC",
        "capture_video": "ALLOW_CAMERA",
        "capture_live_view": "ALLOW_CAMERA",
    }


@pytest.mark.parametrize(
    ("kiosk_env", "overrides", "wanted"),
    [
        ("", None, set()),  # no overrides.env at all: nothing was ever set in Home Assistant
        ("KIOSK_VOICE=1", None, {"voice"}),
        ("KIOSK_VOICE=1", "", {"voice"}),
        ("", 'KIOSK_VOICE="1"', {"voice"}),
        ("KIOSK_VOICE=1", 'KIOSK_VOICE="0"', set()),
        ("KIOSK_VOICE=1\nALLOW_MIC=0", "", set()),
        ("ALLOW_MIC=0", 'KIOSK_VOICE="1"\nALLOW_MIC="1"', set()),  # the lock is not overridden
        ("", 'KIOSK_INTERCOM="1"\nINTERCOM_MIC="1"', {"intercom"}),
        ("KIOSK_INTERCOM=1\nALLOW_MIC=0", "", {"intercom"}),  # receive only still runs
        ("", 'KIOSK_CAPTURE="1"', {"capture"}),
        ("ALLOW_MIC=0", 'KIOSK_CAPTURE="1"', set()),  # no microphone and no camera capture
        ("ALLOW_MIC=0", 'KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="1"', {"capture"}),
        ("ALLOW_MIC=0\nALLOW_CAMERA=0", 'KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="1"', set()),
        ("CAPTURE_VIDEO=1", "", set()),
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
    cfg = {**base, **mqtt_mod.common.parse_env(overrides or "")[0]}
    for unit in ("voice", "intercom", "capture", "sliders"):
        name = f"ha-kiosk-{unit}.service"
        assert mqtt_mod.unit_wanted(name, base, cfg) is (unit in wanted)
        expected = on(unit) if unit in wanted else off(unit)
        assert mqtt_mod.unit_commands(name, base, cfg) == expected
    assert mqtt_mod.unit_wanted("ha-kiosk-display", base, cfg) is None
    assert mqtt_mod.unit_commands("ha-kiosk-display", base, cfg) == [DISPLAY]
    assert mqtt_mod.unit_commands("ha-kiosk", base, cfg) == [UI]


def test_the_camera_and_the_ui_come_up_in_that_order(panel: Any) -> None:
    """The UI is restarted last and without waiting: the bridge, and with it this service, is
    part of the UI's unit and is restarted with it."""
    bridge = (ROOT / "systemd" / "ha-kiosk-bridge.service").read_text(encoding="utf-8")
    assert "PartOf=ha-kiosk.service" in bridge
    _send(panel, "kiosk_capture", "ON")
    _send(panel, "capture_video", "ON")
    panel.mod.restarts.clear()
    _send(panel, "capture_live_view", "ON")
    assert panel.mod.restarts == [*on("capture"), UI]
    assert _overrides(panel) == {
        "KIOSK_CAPTURE": "1",
        "CAPTURE_VIDEO": "1",
        "CAPTURE_LIVE_VIEW": "1",
    }
    panel.mod.restarts.clear()
    _send(panel, "capture_live_fps", "15")
    assert panel.mod.restarts == on("capture")  # a lighter service is enough: no UI restart
    panel.mod.restarts.clear()
    _send(panel, "kiosk_capture", "OFF")
    assert panel.mod.restarts == [*off("capture"), UI]


def test_dropped_unsafe_entries_still_restart_the_display_service_once(panel: Any) -> None:
    Path(panel.mod.OVERRIDES).parent.mkdir(parents=True, exist_ok=True)
    Path(panel.mod.OVERRIDES).write_text("EVIL=$(touch pwned)\n")
    _send(panel, "kiosk_voice", "ON")
    assert panel.mod.restarts == [*on("voice"), DISPLAY]
    Path(panel.mod.OVERRIDES).write_text("EVIL=$(touch pwned)\n")
    panel.mod.restarts.clear()
    _send(panel, "kiosk_capture", "ON")  # the UI's restart takes the display service with it
    assert panel.mod.restarts == [*on("capture"), UI]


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
    assert mqtt_mod.restarts == [DISPLAY]


# ---------------------------------------------------------------- the opt-in services


@pytest.mark.parametrize(
    ("filename", "keys"),
    [
        (
            "ha-kiosk-capture.py",
            "KIOSK_CAPTURE CAPTURE_VIDEO CAPTURE_HIDE_TAB CAPTURE_LIVE_VIEW CAPTURE_LIVE_MAX_SECS "
            "CAPTURE_LIVE_FPS CAPTURE_LIVE_QUALITY CAPTURE_LIVE_SIZE CAPTURE_LIVE_NOTICE CAPTURE_LIVE_STILL_SECS "
            "CAPTURE_LIVE_STILL_MOTION CAPTURE_LIVE_STILL_ALWAYS CAPTURE_LIVE_H264 CAPTURE_LIVE_AUDIO",
        ),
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
    assert "ENV = _common().service_env(os.environ, HA_KEYS)\n" in source
    unit = "ha-kiosk-" + filename.split("-")[2].removesuffix(".py") + ".service"
    mine = {s.var for s in mqtt_mod.SETTINGS if unit in s.restart}
    assert set(found[0]) == mine  # what the entities write for this unit, all of it and no more
    assert not [key for key in found[0] if NEVER.fullmatch(key)]
    # The unit's environment is still kiosk.env alone.
    name = "ha-kiosk-" + filename.split("-")[2].removesuffix(".py") + ".service"
    unit_file = (ROOT / "systemd" / name).read_text(encoding="utf-8")
    assert re.findall(r"^EnvironmentFile=(.*)$", unit_file, re.M) == ["-/etc/ha-kiosk/kiosk.env"]


def test_a_service_sees_an_override_of_its_own_keys_and_of_no_other(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    common = mqtt_mod.common
    environ = {"KIOSK_VOICE": "0", "ALLOW_MIC": "0", "MQTT_HOST": "broker", "VOICE_PORT": "10700"}
    path = tmp_path / "overrides.env"
    assert common.service_env(environ, ("KIOSK_VOICE",), str(path)) is environ  # no file
    path.write_text('DAY_LEVEL="9"\nALLOW_MIC="1"\nMQTT_HOST="evil"\n')
    assert common.service_env(environ, ("KIOSK_VOICE",), str(path)) is environ  # none of its keys
    path.write_text('KIOSK_VOICE="1"\nALLOW_MIC="1"\nMQTT_HOST="evil"\nVOICE_PORT="1"\n')
    env = common.service_env(environ, ("KIOSK_VOICE",), str(path))
    assert env == {**environ, "KIOSK_VOICE": "1"}
    assert environ["KIOSK_VOICE"] == "0"  # the process environment itself is left alone
    common.OVERRIDES_ENV = str(path)  # the default path is looked up at the call
    assert common.service_env(environ, ("KIOSK_VOICE",))["KIOSK_VOICE"] == "1"


# ---------------------------------------------------------------- the UI

UI_FILES = """
var path, files, Ha = { readFile: readFile, settings: settings, setting: setting };
function readFile(p) { return files[p.split("/").pop()] || ""; }
var log = console.log; console.log = function () {};
"""


def _ui(script: str, cases: list[tuple[str, str]]) -> Any:
    """What ``script`` (it returns) makes of each (overrides.env, kiosk.env), with the readers of
    native/Ha.qml."""
    readers = "\n".join(_function(name) for name in ("parseEnv", "settings", "setting"))
    files = [{"overrides.env": over, "kiosk.env": env} for over, env in cases]
    return _node(
        f"{READ_STDIN}{UI_FILES}{readers}\n"
        f"log(JSON.stringify(input.map(function (f) {{ files = f;\n{script}\n}})));",
        files,
    )


@needs_node
def test_the_ui_shows_the_camera_bar_where_the_service_has_live_view_on(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """main.qml's own expression against what the service's reader makes of the same two files."""
    cases = {
        ("", "CAPTURE_LIVE_VIEW=1"): True,  # no override: kiosk.env
        ("", ""): False,
        ('DAY_LEVEL="9"', "CAPTURE_LIVE_VIEW=1"): True,
        ('CAPTURE_LIVE_VIEW="1"', "CAPTURE_LIVE_VIEW=0"): True,
        ('A="1"\nCAPTURE_LIVE_VIEW="0"\nZ="1"', "CAPTURE_LIVE_VIEW=1"): False,
        ('CAPTURE_LIVE_VIEW=""', "CAPTURE_LIVE_VIEW=1"): False,  # empty is a value too
    }
    main = (ROOT / "native" / "main.qml").read_text(encoding="utf-8")
    shown = re.search(r"readonly property bool liveEnabled: (.*)", main)
    assert shown
    assert _ui(f"return {shown.group(1)};", list(cases)) == list(cases.values())
    path = tmp_path / "overrides.env"
    for (overrides, kiosk_env), on_screen in cases.items():
        path.write_text(overrides + "\n")
        env = mqtt_mod.common.service_env(
            mqtt_mod.common.parse_env(kiosk_env)[0], ("CAPTURE_LIVE_VIEW",), str(path)
        )
        assert (env.get("CAPTURE_LIVE_VIEW", "0") == "1") is on_screen


@needs_node
def test_the_screensaver_reads_its_two_settings_from_the_overrides_first() -> None:
    cases: dict[tuple[str, str], list[Any]] = {
        ("", ""): [15, True],
        ("", 'PHOTO_SECS="30"\nSCREENSAVER_WEATHER="No"'): [30, False],
        ('PHOTO_SECS="45"', "PHOTO_SECS=30"): [45, True],
        ('PHOTO_SECS="2"', ""): [5, True],  # never under 5 s
        ('PHOTO_SECS=""', "PHOTO_SECS=30"): [15, True],
        ('SCREENSAVER_WEATHER="0"', "SCREENSAVER_WEATHER=1"): [15, False],
        ('SCREENSAVER_WEATHER="1"', "SCREENSAVER_WEATHER=0"): [15, True],
        ("", "PHOTO_SECS=40 s\nSCREENSAVER_WEATHER=nothing"): [40, True],
    }
    saver = (ROOT / "native" / "Screensaver.qml").read_text(encoding="utf-8")
    load = re.search(r"^    function load\(.*?^    }$", saver, re.M | re.S)
    first = re.search(r"property int photoSecs: (\d+)", saver)
    weather = re.search(r"property bool showWeather: (\w+)", saver)
    assert load and first and weather
    script = (
        f"var photoSecs = {first.group(1)}, showWeather = {weather.group(1)}, photos, pos;\n"
        "function shuffle(list) { return list; }\n"
        "function readColor() {}\n"
        f"{load.group()}\nload(); return [photoSecs, showWeather];"
    )
    assert _ui(script, list(cases)) == list(cases.values())


def _saver(script: str, cases: list[tuple[str, str]]) -> Any:
    """Run ``script`` after the color functions of Screensaver.qml and of the gradient it draws, on
    a screen of 480 by 800."""
    parts = [
        re.search(
            rf"^    function {name}\(.*?(?:^    }}| }})$",
            (ROOT / "native" / f"{file}.qml").read_text(encoding="utf-8"),
            re.M | re.S,
        )
        for file, name in (
            ("Screensaver", "readColor"),
            ("GradientFill", "stopColor"),
            ("GradientFill", "stopPlace"),
            ("Screensaver", "inkAt"),
        )
    ]
    assert all(parts)
    return _ui(
        "var colors = [], angle = 180, width = 480, height = 800;\n"
        + "\n".join(part.group() for part in parts if part)
        + "\nreadColor(Ha.settings()); var plain = colors.length > 0;\n"
        + script,
        cases,
    )


@needs_node
def test_the_screensaver_shows_a_color_only_when_it_is_chosen() -> None:
    color = 'STOCK_ART="color"\n'
    cases: dict[tuple[str, str], list[Any]] = {
        ("", ""): [[], 180],
        ('SCREENSAVER_COLOR="#102030"', "STOCK_ART=mix"): [[], 180],
        (color, ""): [["#000000"], 180],
        (color + 'SCREENSAVER_COLOR="#102030"', ""): [["#102030"], 180],
        (color + 'SCREENSAVER_COLOR="#102030 #A0B0C0 90"', ""): [["#102030", "#A0B0C0"], 90],
        (color + 'SCREENSAVER_COLOR="blue"', ""): [["#000000"], 180],
    }
    assert _saver("return [colors, angle];", list(cases)) == list(cases.values())


@needs_node
def test_the_gradient_spreads_its_colors_evenly_over_the_screen() -> None:
    stops = "return [0, 1, 2, 3].map(function (i) { return [stopPlace(i), stopColor(i)]; });"
    cases = [
        (f'STOCK_ART=color\nSCREENSAVER_COLOR="{value}"', "")
        for value in ("#111111 #222222 0", "#111111 #222222 #333333 0")
    ]
    assert _saver(stops, cases) == [
        [[0, "#111111"], [1, "#222222"], [1, "#222222"], [1, "#222222"]],
        [[0, "#111111"], [0.5, "#222222"], [1, "#333333"], [1, "#333333"]],
    ]


@needs_node
@pytest.mark.parametrize(
    ("color", "clock", "weather"),
    [
        ("#1b2a41", "white", "white"),
        ("#ffe9a8", "black", "black"),
        ("#000000 #ffffff 180", "black", "black"),  # light at the bottom, where both stand
        ("#000000 #ffffff 0", "white", "white"),
        ("#000000 #ffffff 90", "white", "black"),
        ("#000000 #ffffff 270", "black", "white"),
    ],
)
def test_clock_and_weather_can_be_read_on_the_color_behind_them(
    color: str, clock: str, weather: str
) -> None:
    case = (f'STOCK_ART=color\nSCREENSAVER_COLOR="{color}"', "")
    assert _saver("return [inkAt(0.2, 0.88), inkAt(0.8, 0.88)];", [case]) == [[clock, weather]]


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


@pytest.mark.parametrize("key", ["slider_slide_off", "slider_overlay"])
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
    assert gone == {"slider_target_2", "slider_gang_2", "slider_feed_2", "load_name_1", "load_1"}
    recorded = mqtt_mod.common.read_topics(str(k.topics_file))
    assert not [t for t in recorded if "slider_target_2" in t or "load_name_1" in t]
    assert [t for t in recorded if "slider_target_1" in t]


# ---------------------------------------------------------------- load names


def _lights(k: Any) -> dict[str, tuple[str, str]]:
    return {
        key: (config["name"], config["unique_id"])
        for (component, key), config in _configs(k).items()
        if component == "light"
    }


def test_each_light_has_a_name_text_and_a_name_never_changes_an_id(office: Any) -> None:
    configs = _configs(office)
    for n in (0, 1):
        text = configs[("text", f"load_name_{n}")]
        assert text["name"] == f"Name for load #{n + 1}"
        assert (text["min"], text["max"], text["entity_category"]) == (0, 40, "config")
        assert text["command_topic"] == f"{BASE}/load_name_{n}/set"
        assert re.fullmatch(text["pattern"], "Office ceiling")
        assert not re.fullmatch(text["pattern"], "a,b")
    before = _lights(office)
    assert before == {
        "load": ("Wired light", f"{NODE}_load"),
        "load_1": ("Wired light 2", f"{NODE}_load_1"),
    }
    office.c.published.clear()
    _send(office, "load_name_1", "Office ceiling")
    assert _overrides(office) == {"LOAD_NAMES": ",Office ceiling"}
    assert office.mod.restarts == []  # only this service reads it: discovery is sent again
    republished = {
        t.split("/")[-2] for t, p, _ in office.c.published if t.endswith("/config") and p
    }
    assert {"load", "load_1"} <= republished
    after = _lights(office)
    assert after == {
        "load": ("Wired light", f"{NODE}_load"),
        "load_1": ("Office ceiling", f"{NODE}_load_1"),
    }
    assert (_state(office, "load_name_0"), _state(office, "load_name_1")) == ("", "Office ceiling")
    _send(office, "load_name_0", "Back steps")
    assert _overrides(office) == {"LOAD_NAMES": "Back steps,Office ceiling"}
    assert {name for name, _ in _lights(office).values()} == {"Back steps", "Office ceiling"}
    assert {uid for _, uid in _lights(office).values()} == {uid for _, uid in before.values()}


def test_a_name_edits_its_own_place_in_the_list_and_keeps_the_rest(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    three = {**OFFICE, "gangbox_peripheral_2": {**SWITCH, "display_name": "Lantern"}}
    k = _panel(mqtt_mod, tmp_path, three, {"LOAD_NAMES": "Steps, Ceiling ,Porch"})
    k.kiosk_env.write_text('LOAD_NAMES="Steps, Ceiling ,Porch"\n')
    assert [_state(k, f"load_name_{n}") for n in range(3)] == ["Steps", "Ceiling", "Porch"]
    _send(k, "load_name_1", "Desk")
    assert _overrides(k) == {"LOAD_NAMES": "Steps,Desk,Porch"}
    _send(k, "load_name_2", "")  # back to the default name: a trailing empty entry is dropped
    assert _overrides(k) == {"LOAD_NAMES": "Steps,Desk"}
    _send(k, "load_name_0", "")
    assert _overrides(k) == {"LOAD_NAMES": ",Desk"}
    assert [name for name, _ in _lights(k).values()] == ["Wired light", "Desk", "Wired light 3"]
    _send(k, "load_name_1", "")
    assert _overrides(k) == {"LOAD_NAMES": ""}
    assert mqtt_mod.with_load_name("", 3, "D") == ",,,D"
    assert mqtt_mod.with_load_name(None, 0, "") == ""
    assert mqtt_mod.load_name_at("a,b", 5) == ""
    assert mqtt_mod.load_name_at('a,b"c', 1) == ""  # by hand: nothing a text entity could show


@pytest.mark.parametrize(
    "payload",
    ["a,b", "x" * 41, "$(reboot)", "`id`", 'say "hi"', "it's", "back\\slash", "tab\there"],
)
def test_a_name_that_the_list_cannot_hold_is_refused(office: Any, payload: str) -> None:
    _send(office, "load_name_0", "Steps")
    office.c.published.clear()
    _send(office, "load_name_0", payload)
    assert _overrides(office) == {"LOAD_NAMES": "Steps"}
    assert _change(office) == ("refused", "load_name_0", "not_a_name")
    assert not [t for t, _, _ in office.c.published if t.endswith("/config")]


def test_only_loads_with_a_light_of_this_panel_can_be_named(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    loads = {"gangbox_peripheral_0": ALWAYS_ON, "gangbox_peripheral_1": DIMMER}
    k = _panel(mqtt_mod, tmp_path, loads)
    names = {
        key for (_, key), config in _configs(k).items() if key.startswith("load_name_") and config
    }
    assert names == {"load_name_1"}  # the always-on load has no light
    _send(k, "load_name_0", "Bulbs")
    assert _change(k) == ("refused", "load_name_0", "no_such_load")
    assert not Path(mqtt_mod.OVERRIDES).exists()
    recorded = mqtt_mod.common.read_topics(str(k.topics_file))
    assert [t for t in recorded if "/load_name_1/" in t]
    # In kiosk mode the other integration owns the lights: the texts are withdrawn.
    kiosk = _panel(mqtt_mod, tmp_path, OFFICE, {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"})
    recorded = mqtt_mod.common.read_topics(str(kiosk.topics_file))
    assert not [t for t in recorded if "/load_name_" in t]
    configs = _configs(kiosk)
    assert not [
        key for (_, key), config in configs.items() if key.startswith("load_name_") and config
    ]
    _send(kiosk, "load_name_1", "Office")
    assert _change(kiosk) == ("refused", "load_name_1", "no_such_load")


# ---------------------------------------------------------------- what reaches a shell


def test_nothing_written_from_home_assistant_runs_when_the_file_is_sourced(office: Any) -> None:
    nasty = [
        "$(touch pwned)",
        "`touch pwned`",
        '"; touch pwned; "',
        "a\ntouch pwned",
        "'; touch pwned",
    ]
    nasty += ["light.x; touch pwned", "1$(touch pwned)", "x\\"]
    keys = [*KEYS, "load_name_0", "load_name_1"]
    keys += [f"slider_{part}_{n}" for part in ("target", "gang", "feed") for n in (1, 2)]
    _send(office, "slider_target_1", "light.desk")
    for key in keys:
        for payload in nasty:
            _send(office, key, payload)
    # A name may hold a semicolon or a blank: inside the quotes of the file that is only text.
    written = _overrides(office)
    assert set(written) == {"SLIDER_TARGET_1", "LOAD_NAMES"}
    assert written["LOAD_NAMES"] == "light.x; touch pwned,light.x; touch pwned"
    assert written["SLIDER_TARGET_1"] == "light.desk"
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
    for key in ("../../etc/passwd", "slider_target_1/../x", "load_name_0/set"):
        _send(office, key, "light.desk")
    assert not Path(office.mod.OVERRIDES).exists()
    assert office.mod.restarts == []
    assert _change(office) == ("none", None, None)


# ---------------------------------------------------------------- documentation


def test_the_manual_and_the_integration_guide_name_every_entity() -> None:
    manual = (ROOT / "docs" / "MANUAL.md").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "INTEGRATION.md").read_text(encoding="utf-8")
    for s in TABLE:
        assert f"**{s.name}**" in manual, s.name
        assert f"`{s.key}`" in guide, s.key
        assert f"`{s.var}`" in guide, s.var
    for name in ("Slider *n* controls", "Slider *n* gang", "Slider *n* feed", "Name for load #*n*"):
        assert f"**{name}**" in manual, name
    assert "**Last settings change**" in manual
    for key in ("slider_target_<n>", "slider_gang_<n>", "slider_feed_<n>", "load_name_<N>"):
        assert f"`{key}`" in guide, key


# ---------------------------------------------------------------- a value is one line

# What Python's str.splitlines() takes for the end of a line, and the shell does not.
SEPARATORS = ["\x1e", "\x85", "\u2028", "\u2029"]


@pytest.mark.parametrize("sep", SEPARATORS)
def test_a_name_cannot_carry_a_second_setting(office: Any, sep: str) -> None:
    """One value was written as one shell line and read back by Python as three, the middle
    one a setting of its own: a load name could set HA_URL, MQTT_HOST or TOUCH_DEVICE."""
    payload = f"a{sep}HA_URL=http://evil.example{sep}b"
    assert len(payload) <= 40
    _send(office, "slider_target_1", "light.desk")
    office.mod.restarts.clear()
    for key in ("load_name_0", "slider_target_1", "slider_feed_1"):
        _send(office, key, payload)
        assert _change(office)[0] == "refused", key
    assert _overrides(office) == {"SLIDER_TARGET_1": "light.desk"}
    assert sep not in Path(office.mod.OVERRIDES).read_text(encoding="utf-8")
    assert office.mod.restarts == []
    assert not office.mod.common.load_name(payload)
    assert not office.mod.common.load_label(payload)
    assert not office.mod.safe_override("LOAD_NAMES", payload)


def test_a_load_named_with_a_line_separator_in_brilliants_app_is_no_target(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    name = "a\u2028HA_URL=http://evil.example\u2028b"
    loads = {**OFFICE, "gangbox_peripheral_1": {**DIMMER, "display_name": name}}
    k = _panel(mqtt_mod, tmp_path, loads, strips=True)
    _send(k, "slider_target_1", name)
    assert _change(k) == ("refused", "slider_target_1", "not_a_load_of_this_panel")
    assert not Path(mqtt_mod.OVERRIDES).exists()


@pytest.mark.parametrize("sep", SEPARATORS)
def test_every_reader_takes_a_line_as_the_shell_does(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    sep: str,
) -> None:
    """A file that already holds such a value (written by hand, or by an older version): no
    reader finds a setting in the middle of it, and the next rewrite drops the line."""
    text = f'DIM_LEVEL="3"\nLOAD_NAMES="a{sep}HA_URL=http://evil.example{sep}b"\nSTOCK_ART="mix"\n'
    assert mqtt_mod.common.parse_env(text) == (
        {"DIM_LEVEL": "3", "STOCK_ART": "mix"},
        ["LOAD_NAMES"],
    )
    from tests.test_kiosk_env_readers import _load as load_script

    tool = load_script("ha_kiosk_setup_lines", "ha-kiosk-setup")
    values, errors = tool.parse_env(text)
    assert values == {"DIM_LEVEL": "3", "STOCK_ART": "mix"}
    assert len(errors) == 1 and errors[0].startswith("line 2: LOAD_NAMES contains")
    k = _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER})
    Path(mqtt_mod.OVERRIDES).parent.mkdir(parents=True, exist_ok=True)
    Path(mqtt_mod.OVERRIDES).write_text(text, encoding="utf-8")
    assert "HA_URL" not in k._settings()
    _send(k, "dim_level", "7")
    written = Path(mqtt_mod.OVERRIDES).read_text(encoding="utf-8")
    assert "HA_URL" not in written and sep not in written
    assert _overrides(k) == {"DIM_LEVEL": "7", "STOCK_ART": "mix"}


def test_a_file_with_windows_line_ends_is_read_as_before(
    mqtt_mod: types.ModuleType,  # noqa: F811
) -> None:
    assert mqtt_mod.common.parse_env('A="1"\r\nB=2\r\n\r\n# c\r\nC=3') == (
        {"A": "1", "B": "2", "C": "3"},
        [],
    )


# ---------------------------------------------------------------- a strip needs a load to drive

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


# ---------------------------------------------------------------- the slider unit's start limit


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
    # Only for the unit that has the limit.
    for other in ("capture", "voice", "intercom"):
        assert ["systemctl", "reset-failed", f"ha-kiosk-{other}.service"] not in on(other)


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
    for key, payload in (("photo_level", "3"), ("load_name_0", "Lamp"), ("slider_gang_1", "2")):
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
        ("", "capture_live_view", "capture_is_off"),
        ("CAPTURE_VIDEO=1", "capture_live_view", "capture_is_off"),
        ("KIOSK_CAPTURE=1", "capture_live_view", "capture_camera_is_off"),
        (
            "KIOSK_CAPTURE=1\nCAPTURE_VIDEO=1\nALLOW_CAMERA=0",
            "capture_live_view",
            "locked_by_allow_camera",
        ),
        ("", "capture_live_still_motion", "camera_still_every_is_0"),
        ("CAPTURE_LIVE_STILL_SECS=0", "capture_live_still_always", "camera_still_every_is_0"),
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
    panel.kiosk_env.write_text("ALLOW_MIC=0\n")
    _send(panel, "capture_video", "ON")
    assert panel.mod.restarts == off("capture")
    panel.mod.restarts.clear()
    _send(panel, "kiosk_capture", "ON")
    assert _change(panel) == ("applied", "kiosk_capture", None)
    assert panel.mod.restarts == [*on("capture"), UI]
    assert _state(panel, "kiosk_capture") == "ON"


@pytest.mark.parametrize(
    ("kiosk_env", "key", "shown"),
    [
        ("KIOSK_CAPTURE=1", "kiosk_capture", "ON"),
        ("KIOSK_CAPTURE=1\nALLOW_MIC=0", "kiosk_capture", "OFF"),  # its unit is not started
        ("KIOSK_CAPTURE=1\nALLOW_MIC=0\nCAPTURE_VIDEO=1", "kiosk_capture", "ON"),
        ("CAPTURE_LIVE_VIEW=1", "capture_live_view", "OFF"),
        ("CAPTURE_LIVE_VIEW=1\nKIOSK_CAPTURE=1", "capture_live_view", "OFF"),
        ("CAPTURE_LIVE_VIEW=1\nKIOSK_CAPTURE=1\nCAPTURE_VIDEO=1", "capture_live_view", "ON"),
        (
            "CAPTURE_LIVE_VIEW=1\nKIOSK_CAPTURE=1\nCAPTURE_VIDEO=1\nALLOW_CAMERA=off",
            "capture_live_view",
            "OFF",
        ),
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


def test_the_live_view_rule_is_the_capture_services(panel: Any) -> None:
    """switch_blocked against _live_config of ha-kiosk-capture.py, for every combination."""
    source = (KIOSK / "ha-kiosk-capture.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    keep = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name in ("_env_int", "_zero_or", "_live_config")
    ]
    scope: dict[str, Any] = {"_common": lambda: panel.mod.common}
    exec(compile(ast.Module(keep, []), "ha-kiosk-capture.py", "exec"), scope)  # noqa: S102
    assert '_common().denied(env.get("ALLOW_CAMERA"))' in source
    s = panel.mod.SETTING_BY_KEY["capture_live_view"]
    for bits in range(16):
        env = {
            "CAPTURE_LIVE_VIEW": str(bits & 1),
            "KIOSK_CAPTURE": str(bits >> 1 & 1),
            "CAPTURE_VIDEO": str(bits >> 2 & 1),
            "ALLOW_CAMERA": str(bits >> 3 & 1),
        }
        shown = panel.mod.setting_state(s, env, env)
        assert (shown == "ON") is scope["_live_config"](env)["on"], env


def test_switching_off_what_was_not_running_does_not_restart_the_ui(panel: Any) -> None:
    panel.kiosk_env.write_text("KIOSK_CAPTURE=1\nALLOW_MIC=0\nCAPTURE_LIVE_VIEW=1\n")
    _send(panel, "kiosk_capture", "OFF")
    assert _change(panel) == ("applied", "kiosk_capture", None)
    assert panel.mod.restarts == off("capture")  # the UI saw no capture service before either
    panel.mod.restarts.clear()
    _send(panel, "capture_live_view", "OFF")
    assert panel.mod.restarts == off("capture")
    assert _overrides(panel) == {"KIOSK_CAPTURE": "0", "CAPTURE_LIVE_VIEW": "0"}


# ---------------------------------------------------------------- the result outlives the restart


def test_the_result_is_said_before_the_ui_restart_ends_this_service(panel: Any) -> None:
    """Restarting the UI restarts the bridge (PartOf) and this service with it: "applied" is
    published before that call, and left in a file for the service that starts next."""
    seen: list[tuple[list[str], str | None]] = []
    panel.mod.subprocess = types.SimpleNamespace(
        run=lambda command, **_: seen.append((command, panel.last.get("settings_change")))
    )
    _send(panel, "kiosk_capture", "ON")
    assert [command for command, _ in seen] == [*on("capture"), UI]
    assert seen[-1] == (UI, "applied")
    assert json.loads(panel.last["settings_change/attributes"]) == {
        "entity": "kiosk_capture",
        "reason": None,
        "settings_topic": f"{panel.base}/settings/set",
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
    handed.write_text('{"at": 700, "entity": "capture_live_view"}')
    assert mqtt_mod.change_taken_over(str(handed), 1000) == ("applied", "capture_live_view", "")
    assert not handed.exists()
    assert mqtt_mod.change_taken_over(str(handed), 1000) == ("none", "", "")


# ---------------------------------------------------------------- retained commands, said once


def test_a_retained_command_does_not_hide_the_result_of_a_later_one(panel: Any) -> None:
    """The broker delivers it again at every reconnect, for as long as it is kept there."""
    _send(panel, "dim_level", "9", retain=True)
    assert _change(panel) == ("refused", "dim_level", "retained_command")
    _send(panel, "photo_level", "8")
    assert _change(panel) == ("applied", "photo_level", None)
    _send(panel, "dim_level", "9", retain=True)  # the reconnect
    assert _change(panel) == ("applied", "photo_level", None)
    assert _overrides(panel) == {"PHOTO_LEVEL": "8"}
    for name in ("MANUAL.md", "INTEGRATION.md"):
        text = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert "retained_command" in text, name
    assert "mosquitto_pub" in (ROOT / "docs" / "INTEGRATION.md").read_text(encoding="utf-8")


def test_the_motion_wake_switch_ignores_a_retained_command(
    panel: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """Applied at every reconnect, a retained ON put "day" back over an "off" chosen since, and
    restarted the display service each time."""
    _send(panel, "motion_wake", "OFF")
    panel.mod.restarts.clear()
    for _ in range(3):
        _send(panel, "motion_wake", "ON", retain=True)
    assert _overrides(panel) == {"MOTION_WAKE": "off"}
    assert panel.mod.restarts == []
    assert capsys.readouterr().out.count("a retained command was ignored") == 1
    assert _change(panel) == ("refused", "motion_wake", "retained_command")
    _send(panel, "motion_wake", "ON")  # not retained: as ever
    assert _overrides(panel) == {"MOTION_WAKE": "day"}
    assert panel.mod.restarts == [DISPLAY]


# ---------------------------------------------------------------- the levels stay in order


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


# ---------------------------------------------------------------- a plug-in panel: strips, no loads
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


def test_a_switch_that_is_kept_off_says_what_is_stored_and_why(panel: Any) -> None:
    """Its state is off while a lock or another switch keeps it from working. The choice that is
    kept for when it can again, and the reason, go beside it, so that a page can show both."""

    def said(key: str) -> tuple[str, dict[str, str]]:
        panel._poll_settings()
        attributes = json.loads(panel.last[f"{key}/attributes"])
        return panel.last[key], {k: attributes[k] for k in ("stored", "blocked_by")}

    panel.kiosk_env.write_text('KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="0"\nCAPTURE_LIVE_VIEW="1"\n')
    assert said("capture_live_view") == (
        "OFF",
        {"stored": "ON", "blocked_by": "capture_camera_is_off"},
    )
    panel.kiosk_env.write_text('KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="1"\nCAPTURE_LIVE_VIEW="1"\n')
    assert said("capture_live_view") == ("ON", {"stored": "ON", "blocked_by": ""})
    panel.kiosk_env.write_text('KIOSK_CAPTURE="1"\nCAPTURE_VIDEO="0"\nCAPTURE_LIVE_VIEW="0"\n')
    assert said("capture_live_view") == (
        "OFF",
        {"stored": "OFF", "blocked_by": ""},
    )  # off by choice
    assert said("screensaver")[1]["blocked_by"] == ""


def test_every_setting_says_what_it_does(panel: Any) -> None:
    said = {}
    for (_component, key), config in _configs(panel).items():
        if config.get("entity_category") != "config":
            continue
        if (
            "json_attributes_template" not in config
        ):  # a switch: its attributes have a topic of their own
            assert config["json_attributes_topic"] == f"{config['state_topic']}/attributes", key
            panel._poll_settings()
            attributes = json.loads(panel.last[f"{key}/attributes"])
            assert list(attributes) == ["explanation", "stored", "blocked_by"]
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


def test_an_explanation_is_for_a_setting_that_exists(panel: Any) -> None:
    others = {"live_view_allowed", "speaker_volume", "firmware_updates_disabled"}
    numbered = {"slider_target_#", "slider_gang_#", "slider_feed_#", "load_name_#"}
    # A setting of the table says what it does in its own line there; these are the others.
    assert set(panel.mod.common.EXPLANATIONS) == others | numbered
    assert all(s.says for s in TABLE)


def test_a_config_is_only_added_to_where_there_is_room(panel: Any) -> None:
    explain = panel.mod.common.explain
    assert explain("dim_level", {}) == {}
    assert explain("unheard_of", {"state_topic": "a"}) == {"state_topic": "a"}
    taken = {"state_topic": "a", "json_attributes_topic": "b"}
    assert explain("dim_level", dict(taken)) == taken
    assert (
        "explanation" in explain("slider_gang_2", {"state_topic": "a"})["json_attributes_template"]
    )


def test_a_first_generation_panel_has_no_photos_then_controls(panel: Any) -> None:
    """Its motion sensor does not say how strong a movement is."""
    (Path(panel.mod.BL) / "max_brightness").write_text("15\n")
    assert panel.mod.set_overrides({"MOTION_SHOWS": "screensaver_then_kiosk"}, ())
    configs = _configs(panel)
    for hour in ("motion_shows", "night_motion_shows"):
        assert configs[("select", hour)]["options"] == ["nothing", "kiosk", "screensaver"]
    assert not {("number", "motion_stay_score"), ("number", "motion_strong_secs")} & set(configs)
    assert _state(panel, "motion_shows") == "kiosk"
    _send(panel, "motion_shows", "screensaver_then_kiosk")
    assert _change(panel) == ("refused", "motion_shows", "not_an_option")


def test_the_night_of_a_first_generation_panel_shows_a_choice_it_offers(panel: Any) -> None:
    """It showed "screensaver_then_kiosk", which such a panel does not have: unknown in Home Assistant."""
    (Path(panel.mod.BL) / "max_brightness").write_text("15\n")
    both = {"MOTION_SHOWS": "screensaver_then_kiosk", "MOTION_WAKE": "always"}
    assert panel.mod.set_overrides(both, ())
    _configs(panel)
    assert _state(panel, "night_motion_shows") == "kiosk"
    _send(panel, "motion_shows", "screensaver")
    assert _overrides(panel)["NIGHT_MOTION_SHOWS"] == "kiosk"
    night = {"NIGHT_MOTION_SHOWS": "screensaver_then_kiosk", "MOTION_WAKE": "day"}
    assert panel.mod.set_overrides(night, ())
    assert _state(panel, "night_motion_shows") == "kiosk"  # as ha-kiosk-display.sh takes it


def test_the_wake_strength_shows_the_panels_own_level_until_one_is_set(panel: Any) -> None:
    """Brilliant calibrates each panel: 45 on one, 22 on another."""
    assert _state(panel, "motion_wake_score") == "25"  # not read yet
    panel.own_wake_score = "45"
    assert _state(panel, "motion_wake_score") == "45"
    _send(panel, "motion_wake_score", "20")
    assert _overrides(panel)["MOTION_WAKE_SCORE"] == "20"
    assert _state(panel, "motion_wake_score") == "20"
