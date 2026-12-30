"""The touchscreen is found by name, the same way by the Python services and the display service."""

from __future__ import annotations

import importlib.util
import re
import shutil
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


def test_wake_signals_only_the_main_process_of_the_display_service(
    common: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(common.subprocess, "run", lambda cmd, **_: calls.append(cmd))
    common.wake_screen()
    unit = "ha-kiosk-display.service"
    assert calls == [["systemctl", "kill", "--kill-who=main", "--signal=USR1", unit]]
    service = (ROOT / "systemd" / unit).read_text(encoding="utf-8")
    assert "ExecStart=/bin/sh /etc/ha-kiosk/ha-kiosk-display.sh" in service  # the main process


@pytest.mark.parametrize(
    "error",
    [subprocess.CalledProcessError(1, "systemctl"), subprocess.TimeoutExpired("systemctl", 5)],
)
def test_a_failed_wake_is_an_oserror(
    common: types.ModuleType, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def run(*_: object, **__: object) -> None:
        raise error

    monkeypatch.setattr(common.subprocess, "run", run)
    with pytest.raises(OSError, match="could not be signalled"):
        common.wake_screen()


def _part(start: str, end: str) -> str:
    return DISPLAY[DISPLAY.index(start) : DISPLAY.index(end)]


TRAP = _part("WAKE=0\n", "\n[ -f /etc/ha-kiosk/kiosk.env ]")
WAITS = _part("touched_within() {", "idle_state() {")
MAIN_LOOP = DISPLAY[DISPLAY.index("while true; do\n    set_state awake") :]


# The panel's sh is bash.
SHELLS = pytest.mark.parametrize("shell", ["sh", "bash --posix"])


def _sh(shell: str, script: str) -> list[str]:
    r = subprocess.run(  # noqa: S603
        [*shell.split(), "-c", script],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert r.stderr == ""
    return r.stdout.split()


def _touch_device(tmp_path: Path) -> str:
    fifo = f"{tmp_path}/touch"
    return f"mkfifo '{fifo}'; exec 4<>'{fifo}'; TOUCH='{fifo}'; EVENT_BYTES=16\n"


@pytest.mark.skipif(
    not shutil.which("timeout"),
    reason="needs the timeout command, as on the panels (macOS: brew install coreutils)",
)
@SHELLS
def test_every_wake_signal_arrives_not_only_the_first(tmp_path: Path, shell: str) -> None:
    """Real waits and signals. The bash on the panels kept the signal blocked after the first one
    when it interrupted "wait"; the shells here do not, so see the next test too."""
    script = """
for n in 1 2 3; do
    (sleep 0.3; kill -USR1 $$) &
    touched_within 1 && echo touched
    wake_requested && echo "wake$n"
    wake_requested && echo twice
done
WAKE=1; start=$(date +%s)
touched_within 50 && echo touched
[ $(( $(date +%s) - start )) -lt 25 ] && echo skipped
wake_requested && echo wake
printf 0123456789abcdef >&4
touched_within 50 && echo touched
touched_within 1 || echo untouched
"""
    out = _sh(shell, TRAP + _touch_device(tmp_path) + WAITS + script)
    assert out == ["wake1", "wake2", "wake3", "skipped", "wake", "touched", "untouched"]


def test_the_display_service_never_uses_wait() -> None:
    """The bug above only shows with the panels' own build of bash."""
    code = [line.split("#")[0] for line in DISPLAY.splitlines()]
    assert not [line for line in code if re.search(r"(^|[\s;&|(])wait($|[\s;&|)])", line)]


STUBS = """
NIGHT_WAKE_SECS=180; IDLE_DIM_SECS=300
timeout() {  # stands in for the touchscreen's reader: the next scripted wait
    printf '%s:' "$1"
    read -r what <&3 || { kill -TERM $$; exit 1; }
    echo "$what"
    case "$what" in touch) return 0 ;; signal) kill -USR1 $$ ;; esac
    return 124
}
set_state() {
    echo "$1"
    if [ "$1" != awake ] && [ "$GOING_IDLE" = 1 ]; then GOING_IDLE=0; kill -USR1 $$; fi
}
is_night() { [ "$NIGHT" = 1 ]; }
read_night() { night_word=; }
idle_state() { if is_night; then echo asleep; else echo photos; fi; }
build_photos() { :; }
brilliant_screen_on() { return 1; }
motion_signal() { echo 0; }
motion_wake_allowed() { return 1; }
trap 'exit 0' TERM
"""


@SHELLS
@pytest.mark.parametrize(
    ("waits", "night", "going_idle", "expected"),
    [
        ("touch none none", 0, 0, "awake 300:touch 300:none photos 2:none 2:"),
        ("none signal none", 0, 0, "awake 300:none photos 2:signal awake 300:none photos 2:"),
        (
            "none signal none signal none signal none",
            0,
            0,
            "awake 300:none photos 2:signal " * 3 + "awake 300:none photos 2:",
        ),
        ("none signal none", 1, 0, "awake 180:none asleep 2:signal awake 180:none asleep 2:"),
        ("signal none none", 0, 0, "awake 300:signal 300:none photos 2:none 2:"),
        ("none none", 0, 1, "awake 300:none photos awake 300:none photos 2:"),
    ],
    ids=["touch", "screensaver", "three times", "night", "already awake", "while going idle"],
)
def test_the_display_service_wakes_on_a_signal(
    tmp_path: Path, shell: str, waits: str, night: int, going_idle: int, expected: str
) -> None:
    """The real trap, waits and main loop, with real signals and scripted touches."""
    (tmp_path / "waits").write_text(waits.replace(" ", "\n") + "\n", encoding="utf-8")
    setup = f"NIGHT={night}; GOING_IDLE={going_idle}; EVENT_BYTES=16; TOUCH=x\n"
    # The stub's output is wanted, so its redirection to /dev/null goes.
    waits_code = WAITS.replace(" >/dev/null 2>&1", "")
    script = f"{TRAP}{setup}exec 3< '{tmp_path}/waits'\n{STUBS}{waits_code}{MAIN_LOOP}"
    assert _sh(shell, script) == expected.split()


def test_the_signal_is_handled_before_anything_else_runs() -> None:
    code = [line for line in DISPLAY.splitlines() if line and not line.startswith("#")]
    assert code[:2] == ["WAKE=0", "trap 'WAKE=1' USR1"]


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
