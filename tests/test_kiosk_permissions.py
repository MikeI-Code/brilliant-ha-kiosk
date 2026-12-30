"""What Home Assistant may only set where the panel's own kiosk.env allows it (common.PERMISSIONS)."""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import DIMMER
from tests.test_kiosk_ha_settings import _change, _configs, _overrides, _panel, _send, _state
from tests.test_kiosk_overrides import _setup_tool, mqtt_mod  # noqa: F401  (fixture)

# (entity, what it needs to be set at all, what takes a permission, the permission, the way back)
GUARDED = [
    ("capture_video", "KIOSK_CAPTURE=1\n", "ON", "ALLOW_CAMERA", "OFF"),
    ("kiosk_voice", "", "ON", "ALLOW_MIC", "OFF"),
    ("intercom_mic", "KIOSK_INTERCOM=1\n", "ON", "ALLOW_MIC", "OFF"),
    ("kiosk_capture", "", "ON", "ALLOW_MIC", "OFF"),
    ("ha_photo_folder", "HA_PHOTO_FOLDER=Kitchen\n", "Office", "ALLOW_ANY_PHOTO_FOLDER", "Kitchen"),
]


@pytest.fixture
def panel(mqtt_mod: types.ModuleType, tmp_path: Path) -> Any:  # noqa: F811
    return _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER})


def _var(panel: Any, key: str) -> str:
    return str(panel.mod.SETTING_BY_KEY[key].var)


@pytest.mark.parametrize(("key", "env", "wanted", "permission", "back"), GUARDED)
def test_it_takes_the_panels_permission_and_the_way_back_does_not(
    panel: Any, key: str, env: str, wanted: str, permission: str, back: str
) -> None:
    panel.kiosk_env.write_text(env)
    before = _state(panel, key)
    _send(panel, key, wanted)
    assert _change(panel) == ("refused", key, "not_allowed_on_this_panel")
    assert (_state(panel, key), _overrides(panel)) == (before, {})
    assert panel.mod.restarts == []
    panel.kiosk_env.write_text(f"{env}{permission}=1\n")
    _send(panel, key, wanted)
    assert _change(panel) == ("applied", key, None)
    assert _state(panel, key) == wanted
    panel.kiosk_env.write_text(env)
    _send(panel, key, back)
    assert _change(panel)[0] != "refused"
    assert _state(panel, key) == back


@pytest.mark.parametrize(("key", "env", "wanted", "permission", "_back"), GUARDED)
def test_a_permission_that_came_over_mqtt_is_none(
    panel: Any, key: str, env: str, wanted: str, permission: str, _back: str
) -> None:
    """overrides.env is all that a command can write: neither the permission nor the setting counts there."""
    panel.kiosk_env.write_text(env)
    value = {"ON": "1", "OFF": "0"}.get(wanted, wanted)
    Path(panel.mod.OVERRIDES).write_text(f'{permission}="1"\n{_var(panel, key)}="{value}"\n')
    common = panel.mod.common
    assert _state(panel, key) != wanted
    in_force = common.read_settings((panel.mod.KIOSK_ENV, panel.mod.OVERRIDES))
    assert in_force.get(_var(panel, key)) != value
    service = common.service_env(
        common.read_env(panel.mod.KIOSK_ENV), (_var(panel, key),), panel.mod.OVERRIDES
    )
    assert service.get(_var(panel, key)) != value


@pytest.mark.parametrize("word", ["0", "off", "no", "", "locked", "maybe"])
def test_only_a_plain_yes_is_one(panel: Any, word: str) -> None:
    for var, value, permission in (
        ("CAPTURE_VIDEO", "1", "ALLOW_CAMERA"),
        ("KIOSK_VOICE", "1", "ALLOW_MIC"),
        ("INTERCOM_MIC", "1", "ALLOW_MIC"),
        ("HA_PHOTO_FOLDER", "Office", "ALLOW_ANY_PHOTO_FOLDER"),
    ):
        base = {permission: word, "HA_PHOTO_FOLDER": "Kitchen"}
        assert not panel.mod.common.may_set(base, var, value)
        assert panel.mod.common.may_set({**base, permission: " Yes "}, var, value)


@pytest.mark.parametrize("key", ["capture_video", "kiosk_voice", "intercom_mic", "kiosk_capture"])
def test_what_the_panels_own_file_turns_on_needs_no_permission(panel: Any, key: str) -> None:
    panel.kiosk_env.write_text(
        "KIOSK_CAPTURE=1\nCAPTURE_VIDEO=1\nKIOSK_VOICE=1\nKIOSK_INTERCOM=1\nINTERCOM_MIC=1\n"
    )
    assert _state(panel, key) == "ON"
    for payload in ("OFF", "ON"):
        _send(panel, key, payload)
        assert _change(panel)[0] == "applied"
        assert _state(panel, key) == payload


def test_a_setting_without_a_permission_is_anyones_to_set(panel: Any) -> None:
    common = panel.mod.common
    assert common.may_set({}, "DAY_LEVEL", "9")
    assert common.may_set(
        {"ALLOW_MIC": "0"}, "KIOSK_INTERCOM", "1"
    )  # it only listens to other panels
    assert common.with_overrides({"A": "1"}, {"A": "2", "CAPTURE_VIDEO": "1"}) == {"A": "2"}


@pytest.mark.parametrize("word", ["0", "off", "no", "", "locked", "maybe"])
def test_capture_takes_the_microphones_permission(panel: Any, word: str) -> None:
    """It records sound as soon as it is on, with or without its camera."""
    common = panel.mod.common
    base = {"ALLOW_MIC": word} if word else {}
    locked = common.denied(word)
    assert common.permission(base, "KIOSK_CAPTURE") == ("ALLOW_CAMERA" if locked else "ALLOW_MIC")
    assert not common.may_set(base, "KIOSK_CAPTURE", "1")
    assert not common.may_set({**base, "CAPTURE_VIDEO": "1"}, "KIOSK_CAPTURE", "1")
    assert common.may_set(base, "KIOSK_CAPTURE", "0")
    assert common.may_set({**base, "KIOSK_CAPTURE": "1"}, "KIOSK_CAPTURE", "1")


def test_with_the_microphone_locked_capture_takes_the_cameras_permission(panel: Any) -> None:
    """Capture then has only the camera to turn on, and ALLOW_MIC cannot lock and say yes at once."""
    panel.kiosk_env.write_text("ALLOW_MIC=0\nCAPTURE_VIDEO=1\n")
    panel._poll_settings()
    assert json.loads(panel.last["kiosk_capture/attributes"])["needs_permission"] == "ALLOW_CAMERA"
    _send(panel, "kiosk_capture", "ON")
    assert _change(panel) == ("refused", "kiosk_capture", "not_allowed_on_this_panel")
    assert (_state(panel, "kiosk_capture"), _overrides(panel), panel.mod.restarts) == (
        "OFF",
        {},
        [],
    )
    panel.kiosk_env.write_text("ALLOW_MIC=0\nCAPTURE_VIDEO=1\nALLOW_CAMERA=1\n")
    _send(panel, "kiosk_capture", "ON")
    assert _change(panel) == ("applied", "kiosk_capture", None)
    assert _state(panel, "kiosk_capture") == "ON"
    assert json.loads(panel.last["kiosk_capture/attributes"])["needs_permission"] == ""
    panel.kiosk_env.write_text("ALLOW_MIC=0\nALLOW_CAMERA=0\nCAPTURE_VIDEO=1\n")  # both locked
    panel._poll_settings()
    assert json.loads(panel.last["kiosk_capture/attributes"])["needs_permission"] == ""


@pytest.mark.parametrize(
    ("own", "wanted", "may"),
    [
        ("", "Office", True),
        ("Kitchen", "Kitchen/Summer", True),
        ("Kitchen/", "Kitchen", True),
        ("Kitchen", "Kitchen 2", False),
        ("Kitchen/Summer", "Kitchen", False),
        ("Kitchen", "", False),
    ],
)
def test_photos_may_come_from_inside_the_panels_own_folder(
    panel: Any, own: str, wanted: str, may: bool
) -> None:
    assert panel.mod.common.may_set({"HA_PHOTO_FOLDER": own}, "HA_PHOTO_FOLDER", wanted) is may


@pytest.mark.parametrize(("key", "env", "_wanted", "permission", "_back"), GUARDED)
def test_the_entity_says_which_permission_is_missing(
    panel: Any, key: str, env: str, _wanted: str, permission: str, _back: str
) -> None:
    said = []
    for extra in ("", f"{permission}=1\n"):
        panel.kiosk_env.write_text(env + extra)
        panel._poll_settings()
        said.append(json.loads(panel.last[f"{key}/attributes"])["needs_permission"])
    assert said == [permission, ""]
    kinds = {k: config for (_component, k), config in _configs(panel).items()}
    assert kinds[key]["json_attributes_topic"].endswith(f"/{key}/attributes")


def test_the_photo_folder_says_what_it_may_be_set_within(panel: Any) -> None:
    panel.kiosk_env.write_text("HA_PHOTO_FOLDER=/Kitchen/\n")
    panel._poll_settings()
    said = json.loads(panel.last["ha_photo_folder/attributes"])
    assert (said["within"], said["needs_permission"]) == ("Kitchen", "ALLOW_ANY_PHOTO_FOLDER")
    assert said["explanation"] == panel.mod.SETTING_BY_KEY["ha_photo_folder"].says


def test_a_locked_camera_is_not_one_that_lacks_a_permission(panel: Any) -> None:
    panel.kiosk_env.write_text("KIOSK_CAPTURE=1\nALLOW_CAMERA=0\n")
    panel._poll_settings()
    assert json.loads(panel.last["capture_video/attributes"])["needs_permission"] == ""
    _send(panel, "capture_video", "ON")
    assert _change(panel) == ("refused", "capture_video", "locked_by_allow_camera")


@pytest.mark.parametrize("key", ["kiosk_voice", "intercom_mic"])
def test_a_locked_microphone_is_not_one_that_lacks_a_permission(panel: Any, key: str) -> None:
    panel.kiosk_env.write_text("KIOSK_INTERCOM=1\nALLOW_MIC=0\n")
    panel._poll_settings()
    assert json.loads(panel.last[f"{key}/attributes"])["needs_permission"] == ""
    _send(panel, key, "ON")
    assert _change(panel) == ("refused", key, "locked_by_allow_mic")


def test_a_microphone_that_was_never_allowed_is_dropped_when_the_kiosk_starts(
    panel: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    over = 'KIOSK_VOICE="1"\nINTERCOM_MIC="1"\nKIOSK_CAPTURE="1"\nKIOSK_INTERCOM="1"\n'
    file = Path(panel.mod.OVERRIDES)
    file.write_text(over)
    panel.kiosk_env.write_text("KIOSK_VOICE=1\n")  # its own stays, and so does what needs none
    panel.mod.drop_not_allowed()
    assert _overrides(panel) == {"KIOSK_VOICE": "1", "KIOSK_INTERCOM": "1"}
    assert "INTERCOM_MIC, KIOSK_CAPTURE: set from Home Assistant" in capsys.readouterr().out
    file.write_text(over)
    panel.kiosk_env.write_text("ALLOW_MIC=1\n")
    panel.mod.drop_not_allowed()
    assert len(_overrides(panel)) == 4


def test_what_was_never_allowed_is_dropped_when_the_kiosk_starts(
    panel: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    over = 'CAPTURE_VIDEO="1"\nDAY_LEVEL="9"\n'
    file = Path(panel.mod.OVERRIDES)
    file.write_text(over)
    panel.kiosk_env.write_text("")
    panel.mod.drop_not_allowed()  # no settings file to go by: nothing is thrown away
    assert file.read_text() == over
    panel.kiosk_env.write_text("KIOSK_CAPTURE=1\n")
    panel.mod.drop_not_allowed()
    assert _overrides(panel) == {"DAY_LEVEL": "9"}
    assert "CAPTURE_VIDEO: set from Home Assistant" in capsys.readouterr().out
    file.write_text(over)
    panel.kiosk_env.write_text("KIOSK_CAPTURE=1\nALLOW_CAMERA=1\n")
    panel.mod.drop_not_allowed()
    assert _overrides(panel) == {"DAY_LEVEL": "9", "CAPTURE_VIDEO": "1"}


def test_the_service_drops_them_when_it_starts(panel: Any) -> None:
    from tests.test_kiosk_discovery_withdraw import FakeClient

    class Client(FakeClient):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__()

        def will_set(self, *args: Any, **kwargs: Any) -> None:
            pass

        def reconnect_delay_set(self, *args: Any) -> None:
            pass

    panel.mod.mqtt.Client = Client
    panel.mod.mqtt.CallbackAPIVersion = types.SimpleNamespace(VERSION2=2)
    Path(panel.mod.OVERRIDES).write_text('HA_PHOTO_FOLDER="Office"\n')
    panel.kiosk_env.write_text("HA_PHOTO_FOLDER=Kitchen\n")
    panel.mod.KioskMqtt({}, panel.control, {"device_id": "0123456789abcdef"})
    assert _overrides(panel) == {}


def test_the_setup_tool_and_the_example_know_every_permission(panel: Any) -> None:
    names = set(panel.mod.common.PERMISSIONS.values())
    assert names <= _setup_tool().KEYS
    example = (Path(__file__).resolve().parent.parent / "config" / "kiosk.env.example").read_text()
    for name in names:
        assert f"#{name}=1" in example, name
