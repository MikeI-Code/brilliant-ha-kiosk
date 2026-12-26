"""What changes with the screen's state besides its brightness (``set_state`` in
ha-kiosk-display.sh): the i.MX6's graphics speed, the processor's, Brilliant's own blanking, and
when the UI is told.

Brilliant's app leaves the graphics chip at 4/64 when the kiosk replaces it. Measured on a plug-in
panel: a scroll took 117 ms a frame at 4, 20-30 ms at 16 and up.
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
    line = DISPLAY[start : DISPLAY.index("\n", start)]
    return line if line.endswith("}") else DISPLAY[start : DISPLAY.index("\n}\n", start) + 2]


def _set_state(tmp_path: Path, state: str, scale: Path) -> subprocess.CompletedProcess[str]:
    (tmp_path / "bl_power").write_text("0")
    script = f"""
GPU_SCALE='{scale}'; BL='{tmp_path}'; STATE_DIR='{tmp_path}'; STAGED=''; SCREENSAVER=1; DIM_LEVEL=4
CPU_AWAKE_GOV=full; CPU_IDLE_GOV=calm; CPU_SLEEP_GOV=low
levels() {{ echo '15 5'; }}
raw_level() {{ echo "lit while the UI has $(cat "$STATE_DIR/state")" >> "$BL/order"; echo "$1"; }}
sleep() {{ echo "pause $1" >> "$BL/order"; }}
{_function("set_gov")}
{_function("set_gpu")}
{_function("set_state")}
set_state {state}
"""
    for place in ("/sys/devices/system/cpu/cpufreq", "/sys/class/graphics/fb0"):
        assert place in script
        script = script.replace(place, str(tmp_path))
    return subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script], capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(
    ("state", "speed"),
    [("awake", "32"), ("photos", "32"), ("dim", "32"), ("dimmed", "32"), ("asleep", "4")],
)
def test_the_graphics_chip_is_slow_only_while_the_screen_is_off(
    tmp_path: Path, state: str, speed: str
) -> None:
    scale = tmp_path / "gpu3DClockScale"
    scale.write_text("4" if speed == "32" else "32")
    assert _set_state(tmp_path, state, scale).returncode == 0
    assert scale.read_text().strip() == speed


@pytest.mark.parametrize(
    ("state", "speed", "blanked"),
    [
        ("awake", "full", "0"),
        ("photos", "calm", "0"),
        ("dim", "calm", "0"),
        ("dimmed", "calm", "0"),
        ("asleep", "low", "1"),
    ],
)
def test_the_processor_and_the_blanking_follow_the_screen(
    tmp_path: Path, state: str, speed: str, blanked: str
) -> None:
    """Brilliant's own software may have blanked the screen: lit again, it must show something."""
    for policy in ("policy0", "policy4"):
        (tmp_path / policy).mkdir()
        (tmp_path / policy / "scaling_governor").write_text("other")
    (tmp_path / "blank").write_text("1")
    _set_state(tmp_path, state, tmp_path / "none")
    for policy in ("policy0", "policy4"):
        assert (tmp_path / policy / "scaling_governor").read_text().strip() == speed
    assert (tmp_path / "blank").read_text().strip() == blanked


@pytest.mark.parametrize(
    ("state", "before", "order"),
    [
        # Going dark or to the photos: the UI hears it first, and swallows a touch from then on.
        ("photos", "awake", ["lit while the UI has photos"]),
        ("dim", "awake", ["lit while the UI has dim"]),
        # Waking: it hears it a second after the light, so the touch that woke it presses nothing.
        ("awake", "asleep", ["lit while the UI has asleep", "pause 1"]),
    ],
)
def test_the_ui_is_told_before_the_screen_goes_dark_and_after_it_is_lit(
    tmp_path: Path, state: str, before: str, order: list[str]
) -> None:
    (tmp_path / "state").write_text(f"{before}\n")
    _set_state(tmp_path, state, tmp_path / "none")
    assert (tmp_path / "order").read_text().splitlines() == order
    assert (tmp_path / "state").read_text().strip() == state


def test_a_panel_without_that_file_is_left_alone(tmp_path: Path) -> None:
    scale = tmp_path / "gpu3DClockScale"
    done = _set_state(tmp_path, "awake", scale)
    assert done.returncode == 0
    assert "gpu3D" not in done.stderr
    assert not scale.exists()
    assert (tmp_path / "state").read_text().strip() == "awake"
