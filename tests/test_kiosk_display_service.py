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
{_function("set_gpu")}
{_function("set_state")}
set_state {state}
"""
    return _run(script.replace("/sys/class/graphics/fb0", str(root)))


CALM = ["photos", "dim", "asleep"]


def _speeds(tmp_path: Path, steps: list[str], start: str) -> list[str]:
    """The graphics speed after each step: a state of the screen, or a speed somebody sets."""
    scale = tmp_path / "scale"
    scale.write_text(f"{start}\n")
    seen = []
    for step in steps:
        if step.isdigit():
            scale.write_text(f"{step}\n")
        else:
            assert _set_state(tmp_path, step).returncode == 0
        seen.append(scale.read_text().strip())
    return seen


@pytest.mark.parametrize(
    ("start", "least"), [("4", "32"), ("31", "32"), ("32", "32"), ("48", "48"), ("64", "64")]
)
def test_full_speed_for_the_controls_and_at_least_half_for_the_rest(
    tmp_path: Path, start: str, least: str
) -> None:
    """Half is the least: a chip that already ran faster is not slowed down."""
    for calm in CALM:
        steps = [calm, "awake", calm, "awake", calm]
        want = [least, "64", least, "64", least]
        assert _speeds(tmp_path, steps, start) == want, calm
        (tmp_path / "gpu").unlink()


@pytest.mark.parametrize("calm", CALM)
def test_a_higher_speed_that_somebody_set_is_not_lowered(tmp_path: Path, calm: str) -> None:
    steps = [calm, "48", calm, "awake", calm, "64", calm, "awake", calm]
    assert _speeds(tmp_path, steps, "4") == ["32", "48", "48", "64", "48", "64", "64", "64", "64"]


def test_a_lower_speed_that_somebody_set_ends_the_higher_one(tmp_path: Path) -> None:
    assert _speeds(tmp_path, ["photos", "64", "photos", "8", "photos", "awake"], "4") == [
        "32", "64", "64", "8", "32", "64",
    ]  # fmt: skip


@pytest.mark.parametrize("record", ["", "x y", "64", "32 "])
def test_a_damaged_record_does_not_stop_the_screen(tmp_path: Path, record: str) -> None:
    (tmp_path / "gpu").write_text(record)
    assert _speeds(tmp_path, ["awake"], "4") == ["64"]
    assert (tmp_path / "state").read_text().strip() == "awake"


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


# ---------- staying awake while the screen is used ----------
def _stayed(root: Path, touches: int, wakes: int = 0) -> list[str]:
    """What stay_while_used does when ``touches`` waits end with a touch, then ``wakes`` wake requests come."""
    done = _run(f"""
left={touches}; WAKE=0; wakes={wakes}
touched_within() {{
    echo "wait $1" >> '{root}/did'
    if [ $left -gt 0 ]; then left=$((left - 1)); return 0; fi
    if [ $wakes -gt 0 ]; then wakes=$((wakes - 1)); WAKE=1; fi
    return 1
}}
sleep() {{ echo "rest $1" >> '{root}/did'; }}
{_function("wake_requested")}
TOUCH_REST=1
{_function("stay_while_used")}
stay_while_used 30; echo "unused" >> '{root}/did'
""")
    assert done.stderr == ""
    return (root / "did").read_text().splitlines()


def test_after_a_touch_it_rests_before_it_waits_for_the_next(tmp_path: Path) -> None:
    """Waiting anew after every touch event started 10 to 20 processes a second under a finger."""
    assert _stayed(tmp_path, 3) == ["wait 30", "rest 1"] * 3 + ["wait 30", "unused"]


def test_an_unused_screen_ends_the_stay_at_once(tmp_path: Path) -> None:
    assert _stayed(tmp_path, 0) == ["wait 30", "unused"]


def test_a_wake_request_starts_the_time_again(tmp_path: Path) -> None:
    assert _stayed(tmp_path, 1, wakes=2) == [
        "wait 30", "rest 1", "wait 30", "rest 1", "wait 30", "rest 1", "wait 30", "unused",
    ]  # fmt: skip


def test_the_main_loop_stays_awake_that_way() -> None:
    assert DISPLAY.count('stay_while_used "$hold"') == 1
    assert "do :; done" not in DISPLAY
