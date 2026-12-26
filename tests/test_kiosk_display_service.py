"""ha-kiosk-display.sh: the graphics speed of an i.MX6, and waiting for a touch.

The functions are cut out of the real script and run in a shell with stand-ins.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

DISPLAY = (Path(__file__).parent.parent / "kiosk" / "ha-kiosk-display.sh").read_text(
    encoding="utf-8"
)


def _function(name: str) -> str:
    start = DISPLAY.index(f"\n{name}() {{") + 1
    return DISPLAY[start : DISPLAY.index("\n}\n", start) + 2]


def _run(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script], capture_output=True, text=True, check=False, timeout=30
    )


# ---------- graphics speed ----------
def _set_state(root: Path, state: str) -> subprocess.CompletedProcess[str]:
    script = f"""
GPU_SCALE='{root}/scale'; BL='{root}'; STATE_DIR='{root}'; DIM_LEVEL=4
CPU_AWAKE_GOV=a; CPU_IDLE_GOV=b; CPU_SLEEP_GOV=c
levels() {{ echo '15 5'; }}
set_gov() {{ :; }}
sleep() {{ :; }}
{_function("raise_gpu")}
{_function("set_state")}
set_state {state}
"""
    return _run(script.replace("/sys/class/graphics/fb0", str(root)))


@pytest.mark.parametrize("state", ["awake", "photos", "dim"])
@pytest.mark.parametrize(
    ("before", "after"), [("4", "32"), ("31", "32"), ("32", "32"), ("64", "64")]
)
def test_a_lit_screen_only_ever_raises_the_graphics_speed(
    tmp_path: Path, state: str, before: str, after: str
) -> None:
    (tmp_path / "scale").write_text(before + "\n")
    assert _set_state(tmp_path, state).returncode == 0
    assert (tmp_path / "scale").read_text().strip() == after


def test_a_dark_screen_leaves_the_graphics_speed_alone(tmp_path: Path) -> None:
    (tmp_path / "scale").write_text("4\n")
    _set_state(tmp_path, "asleep")
    assert (tmp_path / "scale").read_text().strip() == "4"


def test_a_panel_without_that_file_is_left_alone(tmp_path: Path) -> None:
    done = _set_state(tmp_path, "awake")
    assert "scale" not in done.stderr
    assert not (tmp_path / "scale").exists()
    assert (tmp_path / "state").read_text().strip() == "awake"


# ---------- waiting for a touch ----------
def _touched(root: Path, code: int, seconds: int, wake_after: int = 99) -> list[str]:
    """What touched_within does when reading the touchscreen ends with ``code``.

    A wake request comes during the ``wake_after``-th sleep; 0 is before the wait.
    """
    done = _run(f"""
EVENT_BYTES=16; TOUCH=/dev/input/event0; TOUCH_DEVICE=; touch_said=; slept=0
WAKE={int(wake_after == 0)}
timeout() {{ echo "read $TOUCH for $1" >> '{root}/did'; return {code}; }}
sleep() {{ echo "sleep $1" >> '{root}/did'; slept=$((slept + 1)); [ $slept != {wake_after} ] || WAKE=1; }}
find_touchscreen() {{ echo /dev/input/event7; }}
{_function("touched_within").replace(">/dev/null 2>&1", "")}
touched_within {seconds}; echo "result $?" >> '{root}/did'
""")
    assert done.stderr == ""
    return (root / "did").read_text().splitlines()


@pytest.mark.parametrize(("code", "result"), [(0, 0), (124, 1), (137, 1), (143, 1)])
def test_a_touch_and_the_end_of_the_time_are_told_apart(
    tmp_path: Path, code: int, result: int
) -> None:
    assert _touched(tmp_path, code, 300) == ["read /dev/input/event0 for 300", f"result {result}"]


def test_a_touchscreen_that_cannot_be_read_does_not_end_the_wait(tmp_path: Path) -> None:
    """It ended at once: the screen went to the photos or dark a second after it was woken."""
    assert _touched(tmp_path, 1, 25) == [
        "read /dev/input/event0 for 25",
        "sleep 10",
        "read /dev/input/event7 for 15",
        "sleep 10",
        "read /dev/input/event7 for 5",
        "sleep 5",
        "result 1",
    ]


def test_a_wake_request_ends_the_wait_for_a_touchscreen_that_cannot_be_read(
    tmp_path: Path,
) -> None:
    assert _touched(tmp_path, 1, 300, wake_after=1) == [
        "read /dev/input/event0 for 300",
        "sleep 10",
        "result 1",
    ]


def test_a_wake_request_that_is_already_there_skips_the_wait(tmp_path: Path) -> None:
    assert _touched(tmp_path, 0, 300, wake_after=0) == ["result 1"]
