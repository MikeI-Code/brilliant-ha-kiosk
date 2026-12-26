"""The kiosk finds its hardware instead of assuming the i.MX6 panel's layout.

The i350 panels (MediaTek, aarch64) differ from the i.MX6 ones where the kiosk touches hardware:
no Vivante Qt backend, two DRM devices, the touchscreen on event1 behind the power key, a backlight
that goes to 1023 instead of 15, a 24-byte input_event, and no ``fb@0`` platform device (binding
onto its path stopped message_bus with 226/NAMESPACE). The i350 trees below are as read from a
real panel. No i.MX6 panel was at hand: its trees are put together from this repository's notes
(the ``synaptics_dsx`` touchscreen on event0, the sysfs paths of the old drop-in), and the axes
value of its touchscreen is a stand-in.
"""

from __future__ import annotations

import ast
import ctypes
import fnmatch
import importlib
import importlib.util
import re
import struct
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
KIOSK = ROOT / "kiosk"

IMX6_INPUT = {"event0": ("synaptics_dsx", "6608000 3")}
I350_INPUT = {
    "event0": ("mtk-pmic-keys", "0"),
    "event1": ("Goodix Capacitive TouchScreen", "265800000000003"),
    "event2": ("brilliant_captouch", "260800001000003"),
}


def _common() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ha_kiosk_common", KIOSK / "ha-kiosk-common.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


common = _common()


# The probe the two shell scripts share: functions only, so its text can stand in for sourcing it.
HW = (KIOSK / "ha-kiosk-hw.sh").read_text(encoding="utf-8")


def _input_tree(root: Path, devices: dict[str, tuple[str, str]]) -> Path:
    for event, (name, axes) in devices.items():
        device = root / event / "device"
        (device / "capabilities").mkdir(parents=True)
        (device / "name").write_text(name + "\n")
        (device / "capabilities" / "abs").write_text(axes + "\n")
    return root


def _shell_function(script: str, name: str) -> str:
    """The text of one shell function of a kiosk script (they are single top-level blocks)."""
    src = (KIOSK / script).read_text(encoding="utf-8")
    match = re.search(rf"^{name}\(\) \{{.*?^\}}$", src, re.M | re.S)
    assert match, f"{name}() not found in {script}"
    if name != "touchscreen_device" and "touchscreen_device " in match.group(0):
        return f"{HW}\n{match.group(0)}"  # with the shared probe it calls, as the script sources it
    return match.group(0)


def _sh(script: str, env: dict[str, str] | None = None, *, file: Path | None = None) -> str:
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", str(file)] if file else ["/bin/sh", "-c", script],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin", **(env or {})},
    )
    return result.stdout


# ---------- touchscreen ----------
def test_the_imx6_touchscreen_is_event0(tmp_path: Path) -> None:
    assert common.touch_device({}, str(_input_tree(tmp_path, IMX6_INPUT))) == "/dev/input/event0"


def test_the_i350_touchscreen_is_behind_the_power_key_and_is_not_the_sliders(
    tmp_path: Path,
) -> None:
    assert common.touch_device({}, str(_input_tree(tmp_path, I350_INPUT))) == "/dev/input/event1"


def test_the_services_read_the_setting_themselves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(common, "read_settings", lambda: {"TOUCH_DEVICE": "/dev/input/event5"})
    assert common.touch_device(sys_input=str(tmp_path)) == "/dev/input/event5"
    for script in ("ha-kiosk-bridge.py", "ha-kiosk-mqtt.py"):  # both wake through common
        assert "wake_screen = common.wake_screen" in (KIOSK / script).read_text(encoding="utf-8")


def test_touch_device_setting_wins(tmp_path: Path) -> None:
    tree = str(_input_tree(tmp_path, I350_INPUT))
    assert common.touch_device({"TOUCH_DEVICE": " /dev/input/event7 "}, tree) == "/dev/input/event7"


def test_devices_are_tried_in_numeric_order_and_unreadable_ones_are_skipped(tmp_path: Path) -> None:
    devices = {f"event{n}": ("mtk-pmic-keys", "0") for n in range(2, 11)}
    devices["event10"] = ("Goodix Capacitive TouchScreen", "3")
    _input_tree(tmp_path, devices)
    (tmp_path / "event1").mkdir()  # no device node yet
    (tmp_path / "eventX").mkdir()
    (tmp_path / "mouse0").mkdir()
    assert common.touch_device({}, str(tmp_path)) == "/dev/input/event10"


def test_only_event_devices_are_candidates(tmp_path: Path) -> None:
    """/sys/class/input also lists inputN, mice and, on a kernel with mousedev, a mouseN for the
    touchscreen whose `device` link leads to the same capabilities and name. "mouse0" was read as
    event number 0, so the lookup could answer /dev/input/mouse0, which is not an event device."""
    i350 = tmp_path / "i350"
    _input_tree(
        i350, {**I350_INPUT, "mouse0": I350_INPUT["event1"], "mouse1": I350_INPUT["event2"]}
    )
    for other in ("input0", "input1", "input2", "mice"):
        (i350 / other).mkdir()
    assert common.touch_device({}, str(i350)) == "/dev/input/event1"
    imx6 = tmp_path / "imx6"
    _input_tree(imx6, {"mouse0": IMX6_INPUT["event0"], **IMX6_INPUT})
    assert common.touch_device({}, str(imx6)) == "/dev/input/event0"
    # the display manager only ever looks at eventN
    function = _shell_function("ha-kiosk-display.sh", "find_touch")
    for tree, expected in ((i350, "event1"), (imx6, "event0")):
        found = _sh(f"{function.replace('/sys/class/input', str(tree))}\nfind_touch")
        assert found.strip() == f"/dev/input/{expected}"
    only_a_mouse = _input_tree(tmp_path / "mouse", {"mouse0": IMX6_INPUT["event0"]})
    assert common.touch_device({}, str(only_a_mouse)) == "/dev/input/event0"  # the default


def test_without_a_touchscreen_or_sysfs_it_is_the_imx6_default(tmp_path: Path) -> None:
    only_sliders = {"event0": ("brilliant_captouch", "3")}
    assert common.touch_device({}, str(_input_tree(tmp_path, only_sliders))) == "/dev/input/event0"
    assert common.touch_device({}, str(tmp_path / "missing")) == "/dev/input/event0"


# Input devices are numbered as their drivers come up, so the strips can get a lower number than
# the screen. Both report absolute axes.
STRIPS_FIRST = {
    "event0": ("mtk-pmic-keys", "0"),
    "event1": ("brilliant_captouch", "260800001000003"),
    "event2": ("Goodix Capacitive TouchScreen", "265800000000003"),
}


def _find_touch(tree: Path) -> str:
    """What the display manager's find_touch answers for a fake /sys/class/input."""
    function = _shell_function("ha-kiosk-display.sh", "find_touch").replace(
        "/sys/class/input", str(tree)
    )
    return _sh(f"{function}\nfind_touch").strip()


def test_the_slider_strips_are_never_taken_for_the_touchscreen(tmp_path: Path) -> None:
    """Every lookup passes the strips over by name: the services, the display manager and the UI
    launcher (Qt would read the strips as a pointer)."""
    tree = _input_tree(tmp_path / "strips-first", STRIPS_FIRST)
    assert common.touch_device({}, str(tree)) == "/dev/input/event2"
    assert _find_touch(tree) == "/dev/input/event2"
    env = _ui_env(tmp_path, vivante=False, connected="card1-DSI-1")
    env["INPUT_CLASS_DIR"] = str(tree)
    assert _ui(env)["QT_QPA_EVDEV_TOUCHSCREEN_PARAMETERS"] == "/dev/input/event2"
    # Nothing but the strips: the i.MX6 default, never the strips' own device. The launcher
    # names no device then and leaves the choice to Qt.
    only = _input_tree(tmp_path / "strips-only", {"event3": STRIPS_FIRST["event1"]})
    assert common.touch_device({}, str(only)) == "/dev/input/event0"
    assert _find_touch(only) == "/dev/input/event0"
    env["INPUT_CLASS_DIR"] = str(only)
    assert "QT_QPA_EVDEV_TOUCHSCREEN_PARAMETERS" not in _ui(env)


def test_the_lowest_number_wins_not_the_first_name(tmp_path: Path) -> None:
    """As text "event10" sorts before "event2"."""
    screen = I350_INPUT["event1"]
    tree = _input_tree(tmp_path, {"event2": screen, "event10": ("another screen", "3")})
    assert common.touch_device({}, str(tree)) == "/dev/input/event2"
    assert _find_touch(tree) == "/dev/input/event2"


def test_the_shell_and_python_lookups_agree_when_an_event_number_is_missing(
    tmp_path: Path,
) -> None:
    """Input devices are numbered as they appear, and a number can be free or still without its
    sysfs files. Every lookup skips it, without an error in the journal."""
    tree = _input_tree(tmp_path / "gap", {"event1": I350_INPUT["event1"]})
    (tree / "event0").mkdir()  # no device node yet
    assert common.touch_device({}, str(tree)) == "/dev/input/event1"
    function = _shell_function("ha-kiosk-display.sh", "find_touch").replace(
        "/sys/class/input", str(tree)
    )
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", f"{function}\nfind_touch"],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert (result.stdout.strip(), result.stderr) == ("/dev/input/event1", "")
    env = _ui_env(tmp_path, vivante=False, connected="card1-DSI-1")
    env["INPUT_CLASS_DIR"] = str(tree)
    assert _ui(env)["QT_QPA_EVDEV_TOUCHSCREEN_PARAMETERS"] == "/dev/input/event1"


# ---------- backlight ----------
def test_levels_are_the_raw_values_on_the_imx6() -> None:
    for level in range(16):
        assert common.level_to_raw(level, 15) == level
        assert common.raw_to_level(level, 15) == level


def test_levels_scale_to_the_i350_backlight() -> None:
    assert common.level_to_raw(15, 1023) == 1023
    assert common.level_to_raw(0, 1023) == 0
    assert common.level_to_raw(4, 1023) == 273
    assert common.level_to_raw(99, 1023) == 1023
    assert common.level_to_raw(-3, 1023) == 0
    for level in range(16):
        assert common.raw_to_level(common.level_to_raw(level, 1023), 1023) == level


def test_a_lit_screen_never_rounds_to_off() -> None:
    assert common.level_to_raw(1, 7) == 1
    assert common.raw_to_level(3, 1023) == 1
    assert common.raw_to_level(0, 1023) == 0
    assert common.raw_to_level(5000, 1023) == 15
    assert common.raw_to_level(-1, 1023) == 0


def test_backlight_max_is_read_from_the_panel(tmp_path: Path) -> None:
    assert common.backlight_max(str(tmp_path)) == 15  # unreadable: the i.MX6 range
    (tmp_path / "max_brightness").write_text("1023\n")
    assert common.backlight_max(str(tmp_path)) == 1023
    (tmp_path / "max_brightness").write_text("junk\n")
    assert common.backlight_max(str(tmp_path)) == 15
    (tmp_path / "max_brightness").write_text("0\n")
    assert common.backlight_max(str(tmp_path)) == 1


@pytest.mark.parametrize("maximum", [7, 15, 255, 1023])  # 7: level 1 would round to off
def test_the_display_manager_scales_levels_like_the_python_services(maximum: int) -> None:
    function = _shell_function("ha-kiosk-display.sh", "raw_level")
    script = f"BL_MAX={maximum}\n{function}\nfor l in 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do raw_level $l; done"
    assert [int(v) for v in _sh(script).split()] == [
        common.level_to_raw(n, maximum) for n in range(16)
    ]


@pytest.mark.parametrize(
    ("maximum", "level", "written"),
    [
        # The i.MX6 scale: whatever the setting holds is written as it is, as before the i350.
        ("15", "08", "08"),
        # Scaled: a leading zero is not octal, and what is not a number is left to the kernel.
        ("1023", "08", "546"),
        ("1023", "00", "0"),
        ("1023", "max", "max"),
        ("1023", "7.5", "7.5"),
        ("1023", "", ""),
    ],
)
def test_a_level_that_is_not_a_plain_number_never_stops_the_display_manager(
    maximum: str, level: str, written: str
) -> None:
    """`$(( ))` on such a value ends a POSIX shell (and with it wake on touch); on bash a word
    like "max" counts as 0, which switched the backlight off while "awake"."""
    function = _shell_function("ha-kiosk-display.sh", "raw_level")
    script = f'BL_MAX="$1"\n{function}\nraw_level "$2"\necho survived'
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script, "sh", maximum, level],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert result.stdout == f"{written}\nsurvived\n"


def _display_manager(tmp_path: Path, maximum: str | None, *functions: str) -> str:
    """The display manager's own start-up lines (backlight range, touchscreen) and the named
    functions of it, with a fake panel under ``tmp_path`` in place of /sys and /run."""
    backlight = tmp_path / "backlight"
    backlight.mkdir()
    (tmp_path / "fb0").mkdir()
    if maximum is not None:
        (backlight / "max_brightness").write_text(maximum + "\n")
    src = (KIOSK / "ha-kiosk-display.sh").read_text(encoding="utf-8")
    start_up = src[
        src.index("BL=/sys/class/backlight/backlight_lcd\n") : src.index("list_images() {")
    ]
    text = start_up + "\n".join(_shell_function("ha-kiosk-display.sh", name) for name in functions)
    for real, fake in (
        ("/sys/class/backlight/backlight_lcd", backlight),
        ("/sys/class/input", _input_tree(tmp_path / "input", I350_INPUT)),
        ("/sys/class/graphics/fb0", tmp_path / "fb0"),
        ("/run/ha-kiosk-display", tmp_path / "state"),
    ):
        text = text.replace(real, str(fake))
    rest = text.replace(str(tmp_path), "")  # pytest's own folder may be under /run or /sys
    assert "/sys/" not in rest
    assert "/run/" not in rest
    return (
        "DAY_LEVEL=15 PHOTO_LEVEL=12 DIM_LEVEL=4 SMART_DIM=0 night=${night:-0} share=${share:-100}\n"
        f"set_gov() {{ :; }}\n{HW}\n{text}"
    )


def _set_states(tmp_path: Path, maximum: str | None) -> list[str]:
    """The touchscreen the display manager chose, then "<state> <brightness> <bl_power>" as its
    set_state left the backlight for each state."""
    script = (
        "sleep() { :; }\n"
        f"{_display_manager(tmp_path, maximum, 'levels', 'night_photos', 'hour_level', 'set_state')}\n"
        'echo "$TOUCH"\n'
        "for state in awake photos dim asleep; do\n"
        '    set_state "$state" > /dev/null\n'
        '    echo "$state $(cat "$BL/brightness") $(cat "$BL/bl_power")"\n'
        "done"
    )
    return _sh(script).splitlines()


def test_the_display_manager_writes_scaled_levels_to_an_i350_backlight(tmp_path: Path) -> None:
    assert _set_states(tmp_path, "1023") == [
        "/dev/input/event1",  # found, not assumed
        "awake 1023 0",
        f"photos {common.level_to_raw(12, 1023)} 0",
        f"dim {common.level_to_raw(4, 1023)} 0",
        "asleep 0 4",
    ]


@pytest.mark.parametrize("maximum", ["15", None, "junk"])
def test_the_display_manager_writes_the_levels_themselves_on_an_imx6(
    tmp_path: Path, maximum: str | None
) -> None:
    assert _set_states(tmp_path, maximum)[1:] == [
        "awake 15 0",
        "photos 12 0",
        "dim 4 0",
        "asleep 0 4",
    ]


def test_smart_dimming_writes_scaled_levels_too(tmp_path: Path) -> None:
    """One pass of the smart-dim loop on an awake i350 screen: level 9 of 15, not a raw 9."""
    script = (
        f"{_display_manager(tmp_path, '1023', 'hour_level', 'ambient_loop')}\n"
        "take_hour() { :; }\n"
        'python3() { echo "9 7 dusk 2 lights"; }\n'
        "sleep() { exit 0; }\n"
        'echo awake > "$STATE_DIR/state"\necho 1023 > "$BL/brightness"\n'
        "AMBIENT_SECS=60\nambient_loop"
    )
    assert _sh(script) == "display: smart dim -> awake 9, screensaver 7 (dusk 2 lights)\n"
    assert (tmp_path / "state" / "levels").read_text() == "9 7\n"
    written = (tmp_path / "backlight" / "brightness").read_text()
    assert written == f"{common.level_to_raw(9, 1023)}\n"


def test_the_backlight_sensor_reports_the_0_to_15_level() -> None:
    src = (KIOSK / "ha-kiosk-mqtt.py").read_text(encoding="utf-8")
    keep = [
        n
        for n in ast.parse(src).body
        if isinstance(n, ast.FunctionDef) and n.name == "backlight_level"
    ]
    scope: dict[str, Any] = {"common": common}
    exec(compile(ast.Module(keep, []), "ha-kiosk-mqtt.py", "exec"), scope)  # noqa: S102
    backlight_level = scope["backlight_level"]
    assert backlight_level("12", 15) == "12"
    assert backlight_level("1023", 1023) == "15"
    assert backlight_level("0", 1023) == "0"
    assert backlight_level("", 1023) == ""


# ---------- input events ----------
def test_slider_events_are_read_in_the_panels_own_layout() -> None:
    src = (KIOSK / "slider_worker.py").read_text(encoding="utf-8")
    match = re.search(r'^INPUT_EVENT = struct\.Struct\("([^"]+)"\)', src, re.M)
    assert match, "INPUT_EVENT not found"
    # Native layout: 16 bytes on the 32-bit i.MX6, 24 on the 64-bit i350; the same format string
    # the services use to write the wake event.
    assert match.group(1) == "llHHi"
    assert struct.calcsize(match.group(1)) in (16, 24)
    # One writer of the wake event, shared by the two services that send it.
    assert 'struct.pack("llHHi"' in (KIOSK / "ha-kiosk-common.py").read_text(encoding="utf-8")
    for script in ("ha-kiosk-bridge.py", "ha-kiosk-mqtt.py"):
        assert "wake_screen = common.wake_screen" in (KIOSK / script).read_text(encoding="utf-8")


class _KernelInputEvent(ctypes.Structure):
    """struct input_event as the C compiler of this machine lays it out (a timeval first)."""

    _fields_ = (
        ("sec", ctypes.c_long),
        ("usec", ctypes.c_long),
        ("type", ctypes.c_ushort),
        ("code", ctypes.c_ushort),
        ("value", ctypes.c_int),
    )


def test_the_slider_reader_decodes_events_as_the_kernel_lays_them_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A tap on strip 1 as bytes from the kernel (24 per event on a 64-bit machine, 16 on a
    32-bit one): the old fixed 16-byte layout read these as garbage on the i350."""
    monkeypatch.syspath_prepend(str(KIOSK))
    slider_worker = importlib.import_module("slider_worker")
    assert ctypes.sizeof(_KernelInputEvent) == slider_worker.INPUT_EVENT.size

    def frame(sec: int, usec: int, *pairs: tuple[int, int]) -> bytes:
        events = [_KernelInputEvent(sec, usec, 3, code, value) for code, value in pairs]
        return b"".join(bytes(event) for event in [*events, _KernelInputEvent(sec, usec, 0, 0, 0)])

    loads = slider_worker.MockLoads([500] * 3)
    worker = slider_worker.Worker(loads)
    slider_worker.feed_bytes(worker, frame(100, 0, (47, 1), (57, 10), (54, 400)))
    slider_worker.feed_bytes(worker, frame(100, 100_000, (57, -1)))  # lifted 0.1 s later: a tap
    assert loads.history == [(1, "toggle", 0)]


def test_the_display_manager_waits_for_a_touch_with_a_read_that_fits_any_event(
    tmp_path: Path,
) -> None:
    """`head -c 16` asked the i350 kernel for less than one 24-byte event: EINVAL, so no touch
    ever woke the screen. One read of several events' worth works on both panels."""
    function = _shell_function("ha-kiosk-display.sh", "touched_within")
    assert "head -c" not in function
    size = re.search(r"\bbs=(\d+) count=1\b", function)
    assert size
    assert int(size.group(1)) >= 24
    assert int(size.group(1)) % 16 == 0
    assert int(size.group(1)) % 24 == 0
    # One 24-byte event is enough for it to report a touch (`timeout` is not on every dev machine).
    device = tmp_path / "event"
    device.write_bytes(bytes(24))
    stub = tmp_path / "timeout"
    stub.write_text('#!/bin/sh\nshift\nexec "$@"\n')
    stub.chmod(0o755)
    (tmp_path / "sleep").write_text(f'#!/bin/sh\necho "$1" >> "{tmp_path}/slept"\n')
    (tmp_path / "sleep").chmod(0o755)
    script = f'STATE_DIR="{tmp_path}"; touch_said=; {function}\nfind_touch() {{ echo "$2"; }}\nTOUCH="$1"'
    script += '; touched_within "$3" && echo touched || echo "not touched"'

    def wait_for_touch(touch: Path, secs: float = 2, found: Path | None = None) -> list[str]:
        """What it says; the pauses it made are in ``slept``."""
        (tmp_path / "slept").write_text("")
        out = subprocess.run(  # noqa: S603
            [
                "/bin/sh",
                "-c",
                script.replace('"$2"', f'"{found or touch}"'),
                "sh",
                str(touch),
                "",
                str(secs),
            ],
            capture_output=True,
            text=True,
            check=True,
            env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
        )
        return out.stdout.splitlines()

    def slept() -> list[int]:
        return [int(line) for line in (tmp_path / "slept").read_text().split()]

    assert wait_for_touch(device) == ["touched"]
    assert slept() == []
    # A device that cannot be read (gone, or a read the kernel refuses) is not a touch, and the time
    # is waited all the same: this is the main loop's only pause. It is said once.
    for unreadable in (tmp_path / "missing", tmp_path):
        said = wait_for_touch(unreadable, 25)
        assert said == [
            f"display: cannot read the touchscreen ({unreadable}): looking for it again",
            "not touched",
        ]
        assert slept() == [10, 10, 5]
    # So is half a second, which the shell cannot count with.
    assert wait_for_touch(tmp_path / "missing", 0.5)[-1] == "not touched"
    assert (tmp_path / "slept").read_text() == "0.5\n"
    # A touchscreen that comes up late is found on the way.
    assert wait_for_touch(tmp_path / "missing", 300, found=device)[-1] == "touched"
    assert slept() == [10]
    # The end of the time is not a fault: nothing is said, nothing slept on top of it.
    stub.write_text("#!/bin/sh\nexit 124\n")
    assert wait_for_touch(device, 300) == ["not touched"]
    assert slept() == []


def test_a_wake_request_changes_the_wake_file(tmp_path: Path) -> None:
    wake = tmp_path / "wake"
    assert common.request_wake(str(wake)) is True
    first = wake.read_text()
    assert common.request_wake(str(wake)) is True
    assert wake.read_text() != first
    assert [p.name for p in tmp_path.iterdir()] == ["wake"]  # replaced whole, nothing left over
    assert common.request_wake(str(tmp_path / "missing" / "wake")) is False  # display not up yet


def test_a_wake_does_not_depend_on_the_touch_event_once_the_display_was_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file is what wakes an i350. A touchscreen that cannot be written to must not turn a
    wake that was requested into an error (the bridge answers /wake with 503 on OSError)."""
    asked: list[bool] = []
    device = tmp_path / "event"
    device.touch()
    monkeypatch.setattr(common, "request_wake", lambda: asked[-1])
    monkeypatch.setattr(common, "touch_device", lambda: str(device))
    wake_screen = common.wake_screen
    asked.append(True)
    wake_screen()
    assert device.read_bytes() == bytes(struct.calcsize("llHHi"))  # one empty event, as before
    device.unlink()
    device.mkdir()  # cannot be opened for writing
    wake_screen()
    asked.append(False)  # the display service is not up either: the caller hears about it
    with pytest.raises(OSError):
        wake_screen()


def test_an_input_device_with_unreadable_axes_is_skipped(tmp_path: Path) -> None:
    devices = {"event0": ("odd", "not-hex"), "event1": I350_INPUT["event1"]}
    assert common.touch_device({}, str(_input_tree(tmp_path, devices))) == "/dev/input/event1"


def test_the_services_and_the_display_manager_agree_on_the_wake_file() -> None:
    """No reader sees the empty touch event on the i350, so a wake must not depend on it alone."""
    display = (KIOSK / "ha-kiosk-display.sh").read_text(encoding="utf-8")
    state_dir = re.search(r"^STATE_DIR=(\S+)$", display, re.M)
    assert state_dir
    assert f"{state_dir.group(1)}/wake" == common.WAKE_FILE
    assert 'wake_signal() { read_file "$STATE_DIR/wake" 0; }' in display.splitlines()
    idle = display[display.index('while ! touched_within "$step"; do') :]  # every 2 s, or 1
    assert 'wake_signal\n        if [ "$got" != "$wake_at" ]; then' in idle[: idle.index("done")]
    src = (KIOSK / "ha-kiosk-common.py").read_text(encoding="utf-8")
    wake = src[src.index("def wake_screen():") :]
    assert "request_wake()" in wake[: wake.index("struct.pack")]


MAIN_LOOP_STUBS = """
WAKE="$1"; N=0; GOING_IDLE="$3"
NIGHT_WAKE_SECS=180; IDLE_DIM_SECS=300
request() { N=$((N + 1)); echo "$N" > "$WAKE"; }
wake_signal() { got=$(cat "$WAKE" 2>/dev/null || echo 0); }
set_state() {
    echo "state $1"
    if [ "$1" != awake ] && [ "$GOING_IDLE" = request ]; then GOING_IDLE=; request; fi
    if [ "$1" = awake ] && [ "$GOING_IDLE" = waking ]; then request; fi
}
touched_within() {
    read -r what <&3 || exit 0
    echo "wait $1: $what"
    case "$what" in touch) return 0 ;; request) request ;; both) request; return 0 ;; esac
    return 1
}
take_hour() { hold=$IDLE_DIM_SECS; show_secs=0; SAVER=; STAGED=; }
idle_state() { echo dim; }
build_photos() { :; }
brilliant_screen_on() { return 1; }
motion_signal() { got=0; }
motion_wake_allowed() { return 1; }
presence_signal() { got=0; }
HOLD_LOOK=1000      # one wait for the whole hold
exec 3< "$2"
"""


def _main_loop(tmp_path: Path, waits: list[str], going_idle: str = "") -> list[str]:
    """Runs the display manager's main loop with scripted waits for a touch: "touch" (one came),
    "none" (the time ran out), "request" (it ran out, and a wake request was made meanwhile) or
    "both" (a wake request was made and its touch event came, as on an i.MX6).
    ``going_idle="request"`` makes one while the screen goes idle, ``"waking"`` one every time it
    wakes. Ends when the waits run out."""
    src = (KIOSK / "ha-kiosk-display.sh").read_text(encoding="utf-8")
    loop = src[src.index("wake_signal; wake_at=$got\nwhile true; do") :]
    plan = tmp_path / "waits"
    plan.write_text("".join(f"{wait}\n" for wait in waits))
    result = subprocess.run(  # noqa: S603
        [
            "/bin/sh",
            "-c",
            f"{MAIN_LOOP_STUBS}\n{_shell_function('ha-kiosk-display.sh', 'stay_while_used')}\n{loop}",
            "sh",
            str(tmp_path / "wake"),
            str(plan),
            going_idle,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        env={"PATH": "/usr/bin:/bin"},
    )
    return result.stdout.splitlines()


def test_a_touch_keeps_the_screen_awake_and_no_touch_lets_it_idle(tmp_path: Path) -> None:
    assert _main_loop(tmp_path, ["touch", "none", "none"]) == [
        "state awake",
        "wait 300: touch",
        "wait 300: none",
        "state dim",
        "wait 2: none",
    ]


def test_a_wake_request_without_a_touch_event_keeps_an_awake_screen_awake(tmp_path: Path) -> None:
    """The i350 gets no touch event with a wake request. A doorbell pop-up on a screen that is
    about to idle must not be dimmed (or, at night, switched off) seconds later."""
    assert _main_loop(tmp_path, ["request", "none", "none"]) == [
        "state awake",
        "wait 300: request",
        "wait 300: none",
        "state dim",
        "wait 2: none",
    ]


def test_a_wake_request_made_while_the_screen_goes_idle_is_not_lost(tmp_path: Path) -> None:
    assert _main_loop(tmp_path, ["none", "none", "none"], going_idle="request") == [
        "state awake",
        "wait 300: none",
        "state dim",
        "wait 2: none",
        "display: wake requested",
        "state awake",
        "wait 300: none",
        "state dim",
    ]


def test_a_wake_request_whose_touch_event_arrives_holds_the_screen_once(tmp_path: Path) -> None:
    """The services rewrite the wake file and then send the empty touch event. Where the event
    reaches the display manager (the i.MX6) the touch wakes the idle screen as it always did; the
    request behind it must not add a second hold (6 minutes of a lit screen at night, not 3)."""
    assert _main_loop(tmp_path, ["none", "both", "none", "none"]) == [
        "state awake",
        "wait 300: none",
        "state dim",
        "wait 2: both",
        "state awake",
        "wait 300: none",
        "state dim",
        "wait 2: none",
    ]


def test_a_wake_request_made_while_the_screen_wakes_holds_it_once(tmp_path: Path) -> None:
    """A second request for the same wake (the bridge's Ring watcher and the doorbell pop-up, or
    the Wake button pressed twice) can arrive during the second the screen takes to wake. Its
    touch event has no reader then, as before; the request must not add a second hold either."""
    assert _main_loop(tmp_path, ["none", "touch", "none", "none"], going_idle="waking") == [
        "state awake",
        "wait 300: none",
        "state dim",
        "wait 2: touch",
        "state awake",
        "wait 300: none",
        "state dim",
        "wait 2: none",
    ]


# ---------- Qt display backend ----------
def _ui_env(tmp_path: Path, *, vivante: bool, connected: str | None) -> dict[str, str]:
    plugins = tmp_path / "plugins" / "egldeviceintegrations"
    plugins.mkdir(parents=True)
    (plugins / "libqeglfs-kms-integration.so").touch()
    if vivante:
        (plugins / "libqeglfs-viv-integration.so").touch()
    drm = tmp_path / "drm"
    for connector in ("card0-HDMI-A-1", "card1-DSI-1"):
        (drm / connector).mkdir(parents=True)
        (drm / connector / "status").write_text(
            "connected\n" if connector == connected else "disconnected\n"
        )
    (drm / "card0").mkdir()
    (drm / "card1").mkdir()
    runtime = tmp_path / "run"
    runtime.mkdir()
    return {
        "GALCORE_DEV": str(tmp_path / "galcore"),
        "QT_PLUGIN_DIR": str(tmp_path / "plugins"),
        "DRM_CLASS_DIR": str(drm),
        "INPUT_CLASS_DIR": str(_input_tree(tmp_path / "input", I350_INPUT)),
        "XDG_RUNTIME_DIR": str(runtime),
        "GST_INSPECT": str(tmp_path / "no-gst-inspect"),  # not this machine's GStreamer
        "HA_KIOSK_UI_DRY_RUN": "1",
    }


def _ui(env: dict[str, str]) -> dict[str, str]:
    out = _sh("", env, file=KIOSK / "ha-kiosk-ui.sh")
    return dict(line.split("=", 1) for line in out.splitlines() if line.startswith("QT_QPA_"))


def test_the_imx6_keeps_the_vivante_backend(tmp_path: Path) -> None:
    env = _ui_env(tmp_path, vivante=True, connected="card1-DSI-1")
    assert _ui(env) == {"QT_QPA_EGLFS_INTEGRATION": "eglfs_viv"}
    assert not (tmp_path / "run" / "eglfs-kms.json").exists()


def test_the_i350_draws_through_kms_on_the_card_with_the_screen(tmp_path: Path) -> None:
    env = _ui_env(tmp_path, vivante=False, connected="card1-DSI-1")
    config = tmp_path / "run" / "eglfs-kms.json"
    assert _ui(env) == {
        "QT_QPA_EGLFS_INTEGRATION": "eglfs_kms",
        "QT_QPA_EGLFS_KMS_CONFIG": str(config),
        "QT_QPA_EVDEV_TOUCHSCREEN_PARAMETERS": "/dev/input/event1",
    }
    assert config.read_text() == '{ "device": "/dev/dri/card1", "hwcursor": false }\n'


def test_without_a_connected_display_qt_chooses_the_device(tmp_path: Path) -> None:
    env = _ui_env(tmp_path, vivante=False, connected=None)
    env["TOUCH_DEVICE"] = "/dev/input/event9"
    assert _ui(env) == {
        "QT_QPA_EGLFS_INTEGRATION": "eglfs_kms",
        "QT_QPA_EVDEV_TOUCHSCREEN_PARAMETERS": "/dev/input/event9",
    }


def test_a_panel_that_is_not_clearly_kms_only_keeps_the_vivante_backend(tmp_path: Path) -> None:
    """eglfs_viv was fixed in the unit until the i350: nothing short of "KMS backend installed,
    no Vivante backend, no Vivante GPU driver" may take an i.MX6 panel off it."""
    viv = {"QT_QPA_EGLFS_INTEGRATION": "eglfs_viv"}
    # Qt's plugins are not where the launcher looks: nothing found is not a reason for KMS.
    env = _ui_env(tmp_path / "moved", vivante=False, connected="card1-DSI-1")
    env["QT_PLUGIN_DIR"] = str(tmp_path / "moved" / "elsewhere")
    assert _ui(env) == viv
    # The Vivante GPU driver is there, whatever the Qt plugin file is called.
    env = _ui_env(tmp_path / "galcore", vivante=False, connected="card1-DSI-1")
    Path(env["GALCORE_DEV"]).touch()
    assert _ui(env) == viv
    assert not (tmp_path / "galcore" / "run" / "eglfs-kms.json").exists()


def test_a_backend_set_for_the_unit_wins_over_the_detection(tmp_path: Path) -> None:
    env = _ui_env(tmp_path, vivante=False, connected="card1-DSI-1")
    env["QT_QPA_EGLFS_INTEGRATION"] = "eglfs_viv"
    assert _ui(env) == {"QT_QPA_EGLFS_INTEGRATION": "eglfs_viv"}


@pytest.mark.parametrize(
    ("mode", "started"),
    [(None, "native/main.qml"), ("native", "native/main.qml"), ("web", "kiosk.qml")],
)
def test_the_launcher_starts_the_ui_of_kiosk_mode(
    tmp_path: Path, mode: str | None, started: str
) -> None:
    """KIOSK_MODE was read in the unit's ExecStart until the launcher took that over."""
    src = (KIOSK / "ha-kiosk-ui.sh").read_text(encoding="utf-8")
    assert src.count("exec /usr/bin/qmlscene ") == 2
    launcher = tmp_path / "ha-kiosk-ui.sh"
    launcher.write_text(src.replace("exec /usr/bin/qmlscene ", "exec echo qmlscene "))
    (tmp_path / "ha-kiosk-hw.sh").write_text(HW)  # installed next to it, as on a panel
    env = _ui_env(tmp_path, vivante=True, connected="card1-DSI-1")
    del env["HA_KIOSK_UI_DRY_RUN"]
    if mode:
        env["KIOSK_MODE"] = mode
    assert _sh("", env, file=launcher).splitlines() == [f"qmlscene /etc/ha-kiosk/{started}"]


def test_the_ui_unit_leaves_the_backend_to_the_launcher() -> None:
    unit = (ROOT / "systemd" / "ha-kiosk.service").read_text(encoding="utf-8")
    assert "QT_QPA_EGLFS_INTEGRATION" not in unit
    assert "ExecStart=/bin/sh /etc/ha-kiosk/ha-kiosk-ui.sh" in unit
    assert "ha-kiosk-*.sh" in (ROOT / "scripts" / "build-bundle.sh").read_text(encoding="utf-8")


# ---------- message_bus display drop-in ----------
def _dropin(tmp_path: Path, *, blank: bool) -> list[str]:
    backlight = tmp_path / "devices" / "platform" / "backlight_lcd" / "backlight" / "backlight_lcd"
    backlight.mkdir(parents=True)
    (backlight / "brightness").touch()
    (backlight / "bl_power").touch()
    fb = tmp_path / "devices" / "platform" / "soc" / "mediatek-drm" / "graphics" / "fb0"
    fb.mkdir(parents=True)
    if blank:
        (fb / "blank").touch()
    (tmp_path / "class").mkdir()
    (tmp_path / "class" / "backlight_lcd").symlink_to(backlight)
    (tmp_path / "class" / "fb0").symlink_to(fb)
    function = "\n".join(
        _shell_function("install-local.sh", name) for name in ("real_dir", "render_dropin")
    )
    env = {
        "BUNDLE": str(ROOT),
        "SYS_BACKLIGHT": str(tmp_path / "class" / "backlight_lcd"),
        "SYS_FB": str(tmp_path / "class" / "fb0"),
    }
    lines = _sh(f"{function}\nrender_dropin", env).splitlines()
    assert lines[: lines.index("[Service]") + 1] == (
        (ROOT / "systemd" / "message_bus-ha-kiosk.conf").read_text(encoding="utf-8").splitlines()
    )
    real = str(tmp_path.resolve())
    return [line.replace(real, "") for line in lines[lines.index("[Service]") + 1 :]]


def test_the_dropin_binds_the_display_files_at_their_real_paths(tmp_path: Path) -> None:
    shadow = "BindPaths=-/run/ha-kiosk-shadow"
    backlight = "/devices/platform/backlight_lcd/backlight/backlight_lcd"
    assert _dropin(tmp_path, blank=True) == [
        f"{shadow}/brightness:{backlight}/brightness",
        f"{shadow}/bl_power:{backlight}/bl_power",
        f"{shadow}/blank:/devices/platform/soc/mediatek-drm/graphics/fb0/blank",
    ]


def test_the_dropin_never_binds_onto_a_file_the_panel_lacks(tmp_path: Path) -> None:
    binds = _dropin(tmp_path, blank=False)
    assert len(binds) == 2
    assert not any("blank" in line for line in binds)


def test_the_bundled_dropin_has_no_fixed_paths() -> None:
    template = (ROOT / "systemd" / "message_bus-ha-kiosk.conf").read_text(encoding="utf-8")
    assert "BindPaths=" not in template
    assert template.rstrip().endswith("[Service]")


# The BindPaths lines of the drop-in up to v1.7.3: a static file with the i.MX6 panel's paths.
V1_7_3_BINDS = """\
BindPaths=-/run/ha-kiosk-shadow/brightness:/sys/devices/platform/backlight_lcd/backlight/backlight_lcd/brightness
BindPaths=-/run/ha-kiosk-shadow/bl_power:/sys/devices/platform/backlight_lcd/backlight/backlight_lcd/bl_power
BindPaths=-/run/ha-kiosk-shadow/blank:/sys/devices/platform/fb@0/graphics/fb0/blank
"""


def _install_dropin(tmp_path: Path, fb_device: str, installed: str | None) -> tuple[str, str]:
    """Runs install_dropin on a fake sysfs whose fb0 sits under ``fb_device``; ``installed`` is
    the drop-in already on the panel, written with /sys for the fake root. Returns what the
    installer decided ("changed=0" or "changed=1") and the drop-in afterwards, /sys restored."""
    sys_root = tmp_path.resolve() / "sys"
    backlight = sys_root / "devices" / "platform" / "backlight_lcd" / "backlight" / "backlight_lcd"
    fb = sys_root / "devices" / "platform" / fb_device / "graphics" / "fb0"
    for directory in (
        backlight,
        fb,
        sys_root / "class" / "backlight",
        sys_root / "class" / "graphics",
    ):
        directory.mkdir(parents=True)
    for file in (backlight / "brightness", backlight / "bl_power", fb / "blank"):
        file.touch()
    (sys_root / "class" / "backlight" / "backlight_lcd").symlink_to(backlight)
    (sys_root / "class" / "graphics" / "fb0").symlink_to(fb)
    dropin = tmp_path / "ha-kiosk-display.conf"
    if installed is not None:
        dropin.write_text(installed.replace("/sys/", f"{sys_root}/"))
    functions = "\n".join(
        _shell_function("install-local.sh", name)
        for name in ("real_dir", "render_dropin", "dropin_settings", "install_dropin")
    )
    env = {
        "BUNDLE": str(ROOT),
        "SYS_BACKLIGHT": str(sys_root / "class" / "backlight" / "backlight_lcd"),
        "SYS_FB": str(sys_root / "class" / "graphics" / "fb0"),
        "DROPIN": str(dropin),
    }
    script = f'set -eu\nlog() {{ :; }}\n{functions}\ninstall_dropin\necho "changed=$DROPIN_CHANGED"'
    decided = _sh(script, env).strip()
    assert not dropin.with_name(dropin.name + ".new").exists()
    return decided, dropin.read_text().replace(f"{sys_root}/", "/sys/")


def test_an_upgrade_on_an_imx6_leaves_its_dropin_and_message_bus_alone(tmp_path: Path) -> None:
    """Restarting message_bus takes Brilliant's services (lights, HomeKit) down for a minute or
    more. On an i.MX6 panel the rendered binds are the ones v1.7.3 shipped, so an upgrade must
    not restart it, and must leave the file as it is so that a rollback does not either."""
    installed = "# the header as v1.7.3 worded it\n[Service]\n" + V1_7_3_BINDS
    assert _install_dropin(tmp_path, "fb@0", installed) == ("changed=0", installed)


def test_a_first_install_or_other_binds_restart_message_bus(tmp_path: Path) -> None:
    template = (ROOT / "systemd" / "message_bus-ha-kiosk.conf").read_text(encoding="utf-8")
    assert _install_dropin(tmp_path / "new", "fb@0", None) == ("changed=1", template + V1_7_3_BINDS)
    decided, dropin = _install_dropin(
        tmp_path / "i350", "soc/mediatek-drm", "[Service]\n" + V1_7_3_BINDS
    )
    assert decided == "changed=1"
    assert dropin.endswith("blank:/sys/devices/platform/soc/mediatek-drm/graphics/fb0/blank\n")
    assert "fb@0" not in dropin


def _start(
    tmp_path: Path, *, message_bus_restarts: bool, dropin_changed: bool = True
) -> tuple[int, list[str], bool]:
    """Runs install-local.sh's start() against a fake systemctl, after an install that changed
    the drop-in (or left it as it was). Returns its exit status, the systemctl calls, and
    whether the drop-in is still there."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    dropin = tmp_path / "ha-kiosk-display.conf"
    dropin.write_text("[Service]\n")
    (tmp_path / "kiosk.env").write_text("")
    calls = tmp_path / "calls"
    systemctl = bin_dir / "systemctl"
    # With the drop-in in place message_bus does not start (as with 226/NAMESPACE).
    refuses = (
        "false" if message_bus_restarts else '[ "$*" = "restart message_bus" ] && [ -e "$DROPIN" ]'
    )
    systemctl.write_text(f'#!/bin/sh\necho "$*" >> "$CALLS"\nif {refuses}; then exit 1; fi\n')
    (bin_dir / "sleep").write_text("#!/bin/sh\n")
    for stub in (systemctl, bin_dir / "sleep"):
        stub.chmod(0o755)
    script = (
        'log() { :; }\ndie() { echo "error: $*" >&2; exit 1; }\n'
        f"{_shell_function('install-local.sh', 'start')}\n"
        f"DROPIN_CHANGED={int(dropin_changed)}\nstart"
    )
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "DROPIN": str(dropin),
            "DEST": str(tmp_path),
            "CALLS": str(calls),
        },
    )
    return result.returncode, calls.read_text().splitlines(), dropin.exists()


def test_a_failed_message_bus_restart_removes_the_dropin(tmp_path: Path) -> None:
    status, calls, dropin_left = _start(tmp_path, message_bus_restarts=False)
    assert status == 1
    assert not dropin_left
    # Restarted again without the drop-in, and nothing of the kiosk is started after that.
    assert calls == ["restart message_bus", "daemon-reload", "restart message_bus"]


def test_an_unchanged_dropin_never_restarts_message_bus(tmp_path: Path) -> None:
    """What "left alone" comes down to on an i.MX6 upgrade: start() does not touch message_bus
    (here it would not even come back), and the kiosk's own services are restarted."""
    status, calls, dropin_left = _start(tmp_path, message_bus_restarts=False, dropin_changed=False)
    assert status == 0
    assert dropin_left
    assert not [call for call in calls if "message_bus" in call or call == "daemon-reload"]
    assert calls[0] == "disable --now switch_ui_app"
    assert any(call.startswith("restart ") and "ha-kiosk.service" in call for call in calls)


def test_the_install_carries_on_when_message_bus_restarts(tmp_path: Path) -> None:
    status, calls, dropin_left = _start(tmp_path, message_bus_restarts=True)
    assert status == 0
    assert dropin_left
    assert calls[:2] == ["restart message_bus", "disable --now switch_ui_app"]
    assert any(call.startswith("restart ") and "ha-kiosk.service" in call for call in calls)


# ---------- tools ----------
def _inject_touch_device(tmp_path: Path, common_source: str | None) -> str:
    """The device tools/inject_touch.py writes to when it is installed in ``tmp_path``."""
    src = (ROOT / "tools" / "inject_touch.py").read_text(encoding="utf-8")
    keep = [
        n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "touchscreen"
    ]
    assert keep, "touchscreen() not found"
    if common_source is not None:
        (tmp_path / "ha-kiosk-common.py").write_text(common_source)
    scope: dict[str, Any] = {"__file__": str(tmp_path / "inject_touch.py")}
    exec(compile(ast.Module(keep, []), "inject_touch.py", "exec"), scope)  # noqa: S102
    return str(scope["touchscreen"]())


def test_the_touch_injector_writes_to_the_touchscreen_the_services_found(tmp_path: Path) -> None:
    """It wrote to event0, which is the power key on the i350: every gesture was dropped."""
    found = 'def touch_device():\n    return "/dev/input/event1"\n'
    assert _inject_touch_device(tmp_path, found) == "/dev/input/event1"
    src = (ROOT / "tools" / "inject_touch.py").read_text(encoding="utf-8")
    assert 'open("/dev/input/event0"' not in src
    assert "open(touchscreen()," in src


def test_the_touch_injector_alone_keeps_the_imx6_device(tmp_path: Path) -> None:
    (tmp_path / "tools").mkdir()
    assert _inject_touch_device(tmp_path / "tools", None) == "/dev/input/event0"


def test_the_touch_injector_in_a_checkout_asks_the_shared_code_in_kiosk(tmp_path: Path) -> None:
    (tmp_path / "tools").mkdir()
    (tmp_path / "kiosk").mkdir()
    found = 'def touch_device():\n    return "/dev/input/event1"\n'
    (tmp_path / "kiosk" / "ha-kiosk-common.py").write_text(found)
    assert _inject_touch_device(tmp_path / "tools", None) == "/dev/input/event1"


def test_the_touch_injector_finds_the_shared_code_in_a_checkout_and_on_a_panel() -> None:
    """Flat in /etc/ha-kiosk on a panel (the bundle ships both), ../kiosk in the repository."""
    bundle = (ROOT / "scripts" / "build-bundle.sh").read_text(encoding="utf-8")
    assert '"$ROOT"/tools/inject_touch.py "$B/ha-kiosk/"' in bundle
    assert '"$ROOT"/kiosk/ha-kiosk-*.py "$B/ha-kiosk/"' in bundle
    assert (ROOT / "tools" / ".." / "kiosk" / "ha-kiosk-common.py").is_file()


# ---------- one touchscreen probe for the two shell scripts (ha-kiosk-hw.sh) ----------
GOODIX = I350_INPUT["event1"]
# (the fake /sys/class/input, what the display manager finds, what the UI launcher finds)
PROBE_TREES: list[tuple[dict[str, tuple[str, str]] | None, str, str]] = [
    (IMX6_INPUT, "/dev/input/event0", "/dev/input/event0"),
    (I350_INPUT, "/dev/input/event1", "/dev/input/event1"),
    (STRIPS_FIRST, "/dev/input/event2", "/dev/input/event2"),
    (
        {"event0": ("mtk-pmic-keys", "0"), "event3": GOODIX},
        "/dev/input/event3",
        "/dev/input/event3",
    ),
    ({"event10": GOODIX, "event9": GOODIX}, "/dev/input/event9", "/dev/input/event9"),
    ({"event31": GOODIX}, "/dev/input/event31", "/dev/input/event31"),
    # none found: the display manager falls back to the i.MX6's event0, the launcher says nothing
    ({"event32": GOODIX}, "/dev/input/event0", ""),
    ({"event0": ("brilliant_captouch", "3")}, "/dev/input/event0", ""),
    ({"event0": ("mtk-pmic-keys", "0")}, "/dev/input/event0", ""),
    ({"event0": ("no axes at all", "")}, "/dev/input/event0", ""),
    ({}, "/dev/input/event0", ""),
    (None, "/dev/input/event0", ""),  # no such folder
]


@pytest.mark.parametrize(("devices", "display", "launcher"), PROBE_TREES)
def test_each_script_finds_the_touchscreen_with_its_own_answer_for_none(
    tmp_path: Path, devices: dict[str, tuple[str, str]] | None, display: str, launcher: str
) -> None:
    tree = tmp_path / "input"
    if devices is not None:
        tree.mkdir()
        _input_tree(tree, devices)
    find_touch = _shell_function("ha-kiosk-display.sh", "find_touch")
    assert "/sys/class/input" in find_touch
    script = (
        f"INPUT='{tree}'\n"
        f"{find_touch.replace('/sys/class/input', str(tree))}\n"
        f"{_shell_function('ha-kiosk-ui.sh', 'touch_device')}\n"
        'echo "[$(find_touch)] [$(touch_device)]"'
    )
    done = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script], capture_output=True, text=True, check=True
    )
    assert (done.stdout, done.stderr) == (f"[{display}] [{launcher}]\n", "")
    # The services' lookup falls back as the display manager does. (It has no upper number: an
    # event32 it would find, the shell lookups never did.)
    if devices is not None and "event32" not in devices:
        assert common.touch_device({}, str(tree)) == display


def test_sourcing_the_shared_probe_does_nothing_but_define_it(tmp_path: Path) -> None:
    assert not HW.startswith("#!")  # not a program
    rest = re.sub(r"^touchscreen_device\(\) \{.*?^\}$", "", HW, flags=re.M | re.S)
    assert all(not line.strip() or line.startswith("#") for line in rest.splitlines())
    done = subprocess.run(  # noqa: S603
        [
            "/bin/sh",
            "-c",
            'set > "$2"; . "$1"; echo "sourced $?"; set > "$3"',
            "sh",
            str(KIOSK / "ha-kiosk-hw.sh"),
            str(tmp_path / "before"),
            str(tmp_path / "after"),
        ],
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert (done.stdout, done.stderr) == ("sourced 0\n", "")
    assert sorted(file.name for file in tmp_path.iterdir()) == ["after", "before"]
    # no variable is set by it ("_" and PIPESTATUS are the shell's own)
    names = [
        {
            line.split("=", 1)[0]
            for line in (tmp_path / name).read_text().splitlines()
            if re.match(r"^\w+=", line)
        }
        - {"_", "PIPESTATUS"}
        for name in ("before", "after")
    ]
    assert names[0] == names[1]
    assert "PATH" in names[0]


@pytest.mark.parametrize(
    ("script", "says"),
    [
        ("ha-kiosk-display.sh", "display: {hw} is missing, so the display is not managed: "),
        ("ha-kiosk-ui.sh", "ui: {hw} is missing, so the UI is not started: "),
    ],
)
def test_without_the_shared_probe_a_script_says_so_and_stops(
    tmp_path: Path, script: str, says: str
) -> None:
    """A script that went on without it would find no touchscreen: the display manager would wait
    on nothing, Qt would take the touch sliders for a pointer."""
    copy = tmp_path / script
    copy.write_text((KIOSK / script).read_text(encoding="utf-8"))
    for command, hw in (
        (["/bin/sh", str(copy)], f"{tmp_path}/ha-kiosk-hw.sh"),
        (["/bin/sh", script], "./ha-kiosk-hw.sh"),  # started by its bare name, from its folder
    ):
        done = subprocess.run(  # noqa: S603
            command,
            capture_output=True,
            text=True,
            check=False,
            cwd=tmp_path,
            timeout=20,
            env={"PATH": "/usr/bin:/bin", "HA_KIOSK_UI_DRY_RUN": "1"},
        )
        assert done.returncode == 1
        assert done.stdout == ""
        assert done.stderr == says.format(hw=hw) + "install the kiosk again\n"
    assert list(tmp_path.iterdir()) == [copy]  # and it did nothing before it stopped


def test_the_scripts_look_for_the_shared_probe_next_to_themselves(tmp_path: Path) -> None:
    """/etc/ha-kiosk on a panel (the units start them by their full path), kiosk/ in a checkout:
    wherever the script is, never a fixed folder."""
    found = (
        'case "$0" in */*) HW="${0%/*}/ha-kiosk-hw.sh" ;; *) HW=./ha-kiosk-hw.sh ;; esac\n'
        '[ -r "$HW" ] || { echo "'
    )
    for script, unit in (
        ("ha-kiosk-display.sh", "ha-kiosk-display.service"),
        ("ha-kiosk-ui.sh", "ha-kiosk.service"),
    ):
        src = (KIOSK / script).read_text(encoding="utf-8")
        assert src.count(found) == 1
        assert src.count('\n. "$HW"\n') == 1
        assert "/etc/ha-kiosk/ha-kiosk-hw.sh" not in src
        assert src.index(found) < src.index('\n. "$HW"\n') < src.index("touchscreen_device ")
        text = (ROOT / "systemd" / unit).read_text(encoding="utf-8")
        assert f"ExecStart=/bin/sh /etc/ha-kiosk/{script}" in text
    # the display manager looks before it does anything else
    display = (KIOSK / "ha-kiosk-display.sh").read_text(encoding="utf-8")
    first = next(line for line in display.splitlines() if line and not line.startswith("#"))
    assert found.startswith(first + "\n")
    # the launcher started by its bare name from its own folder finds it too
    for name in ("ha-kiosk-ui.sh", "ha-kiosk-hw.sh"):
        (tmp_path / name).write_text((KIOSK / name).read_text(encoding="utf-8"))
    env = _ui_env(tmp_path, vivante=False, connected="card1-DSI-1")
    done = subprocess.run(
        ["/bin/sh", "ha-kiosk-ui.sh"],
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin", **env},
    )
    assert "QT_QPA_EVDEV_TOUCHSCREEN_PARAMETERS=/dev/input/event1\n" in done.stdout


def test_the_shared_probe_is_shipped_and_installed_with_the_scripts(tmp_path: Path) -> None:
    """The bundle takes every kiosk/ha-kiosk-*.sh and the installer copies every file of the
    bundle's ha-kiosk folder, so the probe needs no line of its own in either. The installer
    refuses a bundle without it, and leaves it readable but not executable: it is not a program."""
    bundle = (ROOT / "scripts" / "build-bundle.sh").read_text(encoding="utf-8")
    assert (
        'cp "$ROOT"/kiosk/kiosk.qml "$ROOT"/kiosk/ha-kiosk-*.sh "$ROOT"/kiosk/ha-kiosk-*.py'
        ' "$B/ha-kiosk/"\n'
    ) in bundle
    shipped = sorted(
        path.name for path in KIOSK.iterdir() if fnmatch.fnmatch(path.name, "ha-kiosk-*.sh")
    )
    assert shipped == [
        "ha-kiosk-display.sh",
        "ha-kiosk-hw.sh",
        "ha-kiosk-swap.sh",
        "ha-kiosk-ui.sh",
    ]
    install = _shell_function("install-local.sh", "install_files")
    refuses = (
        '[ -f "$BUNDLE/ha-kiosk/ha-kiosk-hw.sh" ] || '
        'die "bundle is incomplete (no ha-kiosk/ha-kiosk-hw.sh next to this script)"'
    )
    assert refuses in install
    assert install.index(refuses) < install.index("mkdir -p")  # before anything is written
    # The installer's own copying lines, run on a bundle folder as build-bundle.sh leaves it.
    start = install.index('    for f in "$BUNDLE"/ha-kiosk/*; do\n')
    end = install.index('    chmod 644 "$DEST/ha-kiosk-hw.sh"')
    copying = install[start : install.index("\n", end)]
    assert copying.count("\n") == 4
    source = tmp_path / "bundle" / "ha-kiosk"
    (source / "native").mkdir(parents=True)
    for name in [*shipped, "ha-kiosk-common.py"]:
        (source / name).write_text((KIOSK / name).read_text(encoding="utf-8"))
        (source / name).chmod(0o755)
    dest = tmp_path / "etc"
    dest.mkdir()
    done = subprocess.run(  # noqa: S603
        [
            "/bin/sh",
            "-c",
            f'set -eu; BUNDLE="$1"; DEST="$2"\n{copying}',
            "sh",
            str(source.parent),
            str(dest),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert (done.stdout, done.stderr) == ("", "")
    modes = {path.name: path.stat().st_mode & 0o777 for path in dest.iterdir()}
    assert modes == {
        "ha-kiosk-common.py": 0o755,
        "ha-kiosk-display.sh": 0o755,
        "ha-kiosk-hw.sh": 0o644,
        "ha-kiosk-swap.sh": 0o755,
        "ha-kiosk-ui.sh": 0o755,
    }
    assert (dest / "ha-kiosk-hw.sh").read_text(encoding="utf-8") == HW
    # and the installed scripts find it there: the launcher runs from the installed folder
    env = _ui_env(tmp_path / "panel", vivante=False, connected="card1-DSI-1")
    out = _sh("", env, file=dest / "ha-kiosk-ui.sh")
    assert "QT_QPA_EVDEV_TOUCHSCREEN_PARAMETERS=/dev/input/event1\n" in out
