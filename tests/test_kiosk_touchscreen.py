"""The touchscreen is found by name, the same way by the Python services and the display service."""

from __future__ import annotations

import importlib.util
import re
import struct
import subprocess
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DISPLAY = (ROOT / "kiosk" / "ha-kiosk-display.sh").read_text(encoding="utf-8")

IMX6 = {"event0": "synaptics_dsx"}
IMX6_STRIPS = {"event0": "brilliant_captouch", "event1": "synaptics_dsx"}
I350 = {
    "event0": "mtk-pmic-keys",
    "event1": "Goodix Capacitive TouchScreen",
    "event2": "brilliant_captouch",
}


@pytest.fixture
def common(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(
        "ha_kiosk_common_touch", ROOT / "kiosk" / "ha-kiosk-common.py"
    )
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "SYS_INPUT", str(tmp_path / "sys"))
    monkeypatch.setattr(module, "KIOSK_ENV", str(tmp_path / "kiosk.env"))
    monkeypatch.setattr(module, "OVERRIDES_ENV", str(tmp_path / "overrides.env"))
    return module


def _devices(tmp_path: Path, names: dict[str, str]) -> None:
    for event, name in names.items():
        device = tmp_path / "sys" / event / "device"
        device.mkdir(parents=True)
        (device / "name").write_text(name + "\n", encoding="utf-8")
    (tmp_path / "sys" / "event9").mkdir(parents=True)  # no name: skipped
    (tmp_path / "sys" / "mice").mkdir()


def _shell(tmp_path: Path, tail: str, before: str = "") -> str:
    """Run the display service's own touchscreen lines against the fake /sys."""
    block = re.search(r"^find_touchscreen\(\) \{.*?^case \"\$\(uname[^\n]*\n", DISPLAY, re.M | re.S)
    assert block
    script = before + block.group(0).replace("/sys/class/input", str(tmp_path / "sys")) + tail
    done = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script], capture_output=True, text=True, check=True, timeout=10
    )
    assert done.stderr == ""
    return done.stdout.strip()


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (IMX6, "event0"),
        (IMX6_STRIPS, "event1"),
        (I350, "event1"),
        ({"event0": "something else"}, "event0"),
    ],
)
def test_python_and_shell_find_the_same_touchscreen(
    common: types.ModuleType, tmp_path: Path, names: dict[str, str], expected: str
) -> None:
    _devices(tmp_path, names)
    assert common.touchscreen() == f"/dev/input/{expected}"
    assert _shell(tmp_path, 'echo "$TOUCH"') == f"/dev/input/{expected}"


def test_no_input_devices_falls_back_to_event0(common: types.ModuleType, tmp_path: Path) -> None:
    assert common.touchscreen() == "/dev/input/event0"
    assert _shell(tmp_path, 'echo "$TOUCH"') == "/dev/input/event0"


def test_touch_device_setting_wins(common: types.ModuleType, tmp_path: Path) -> None:
    _devices(tmp_path, I350)
    (tmp_path / "kiosk.env").write_text('TOUCH_DEVICE="/dev/input/event5"\n', encoding="utf-8")
    assert common.touchscreen() == "/dev/input/event5"
    before = "TOUCH_DEVICE=/dev/input/event5\n"
    assert _shell(tmp_path, 'echo "$TOUCH"', before) == "/dev/input/event5"


def test_wake_writes_one_sync_event_and_never_creates_the_device(
    common: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _devices(tmp_path, I350)
    dev = tmp_path / "dev"
    dev.mkdir()
    monkeypatch.setattr(common, "DEV_INPUT", str(dev))
    with pytest.raises(FileNotFoundError):
        common.wake_screen()
    (dev / "event1").touch()
    common.wake_screen()
    assert (dev / "event1").read_bytes() == bytes(struct.calcsize("llHHi"))


@pytest.mark.parametrize(("machine", "size"), [("armv7l", "16"), ("aarch64", "24"), ("", "16")])
def test_the_display_service_reads_whole_events(tmp_path: Path, machine: str, size: str) -> None:
    before = f"uname() {{ echo {machine}; }}\n"
    assert _shell(tmp_path, 'echo "$EVENT_BYTES"', before) == size
    assert 'head -c "$EVENT_BYTES" "$TOUCH"' in DISPLAY


def test_no_service_assumes_event0() -> None:
    for name in ("ha-kiosk-bridge.py", "ha-kiosk-mqtt.py"):
        text = (ROOT / "kiosk" / name).read_text(encoding="utf-8")
        assert "/dev/input" not in text
        assert "common.wake_screen()" in text
