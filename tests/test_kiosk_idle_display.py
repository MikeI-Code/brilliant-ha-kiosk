"""The idle display (IDLE_BRIGHTNESS) and what motion brings up (MOTION_SHOWS).

With neither set the display manager behaves as it always did: that is what the main-loop and
backlight tests in test_kiosk_hardware.py pin, since they run the same loop and the same
``set_state`` with both settings absent, and what the "neither setting" tests below pin with the
real ``idle_state`` and ``motion_wake_allowed``. Here the real loop and the real functions run
under /bin/sh with a scripted clock, touchscreen and motion sensor.

The recordings are what one i350's faceplate reported (bus change notifications) while its owner
moved in front of it in a room 6 feet wide. They are sensor recordings: the display manager has
not been seen acting on them on a panel.
"""

from __future__ import annotations

import json
import re
import subprocess
import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_discovery_withdraw import NODE, _kiosk_mqtt
from tests.test_kiosk_hardware import KIOSK, _display_manager, _sh, _shell_function
from tests.test_kiosk_overrides import (
    mqtt_mod,  # noqa: F401  (fixture)
    set_override,
)
from tests.test_kiosk_settings_keys import _setup_keys

ROOT = Path(__file__).resolve().parent.parent
DISPLAY = (KIOSK / "ha-kiosk-display.sh").read_text(encoding="utf-8")
# The script's own reading of the settings: from its number check down to the STAGED line.
SETTINGS = DISPLAY[DISPLAY.index("whole() {") : DISPLAY.index("# Smart dimming")]
LOOP = DISPLAY[DISPLAY.index("wake_signal; wake_at=$got\nwhile true; do") :]

# (second, movement_detected, pir_motion_score) as the bus notified them. A value holds until
# the next notification, and the bridge reads the current one once a second.
SMALL_AT_4_FEET = [(0, 0, 22), (2, 1, 22), (6, 0, 7)]  # a small movement about 4 feet away
WALK_IN = [(0, 1, 56), (1, 1, 100), (5, 1, 76), (6, 1, 51), (7, 1, 23), (9, 0, 23), (19, 0, 8)]
STEP_TO_1_FOOT = [(0, 1, 23), (1, 1, 41), (5, 1, 20), (8, 0, 20), (10, 0, 2)]  # from 3 feet
WALK_AWAY = [(0, 0, 19), (4, 1, 42), (5, 1, 66), (6, 1, 81), (9, 1, 27), (10, 0, 10)]
UNLABELLED_1 = [  # nobody noted what these two movements were
    (0, 1, 77),
    (1, 1, 100),
    (6, 1, 80),
    (7, 1, 52),
    (10, 1, 35),
    (11, 1, 19),
    (12, 0, 19),
]
UNLABELLED_2 = [(0, 1, 76), (1, 1, 97), (4, 1, 81), (5, 1, 24), (12, 0, 7)]
# how many scores the bridge keeps in the presence line
PRESENCE_SCORES = int(
    re.findall(
        r"^PRESENCE_SCORES = (\d+)$",
        (KIOSK / "ha-kiosk-bridge.py").read_text(encoding="utf-8"),
        re.M,
    )[0]
)


def _readings(recording: list[tuple[int, int, int]]) -> list[int]:
    """The motion score the bridge reads each second while movement_detected is 1."""
    start = next(second for second, moved, _ in recording if moved)
    end = next(second for second, moved, _ in recording if second > start and not moved)
    return [
        [score for second, _, score in recording if second <= now][-1] for now in range(start, end)
    ]


# One line per wait for a touch: "<what> <presence> <motion>". what: none, touch, wake (a wake
# request), night or day (the hour changes), back (the clock is set back an hour), screen or
# noscreen (Brilliant's own screen signal goes on or off), strength=<n> (Home Assistant moves
# Kiosk motion strength). presence: the bridge's presence line with ":" for the spaces, or "-"
# for no new reading. motion: a new content of the motion file, or "-".
# A wait that ends without a touch moves the clock on by its length. LISTING=<value> in the
# settings: a movement starts (the motion file gets that value) while the photo list is built.
STUBS = """
D="$1"; CLOCK=1000; NIGHT=${NIGHT:-0}; SCREEN=0
HOLD_LOOK=${HOLD_LOOK:-1000}      # one wait for the whole hold, unless a test sets it
NIGHT_WAKE_SECS=180; IDLE_DIM_SECS=300; DIM_LEVEL=4; CPU_IDLE_GOV=schedutil
STATE_DIR="$D"; SHADOW="$D"; OVERRIDES="$D/overrides.env"
date() { echo "$CLOCK"; }
sleep() { echo "$((CLOCK - 1000)) pause $1"; }
set_gov() { :; }
set_state() { [ -z "$LIT" ] || echo "$1" >> "$D/no_pause"; echo "$((CLOCK - 1000)) $1"; echo "$1" > "$D/state"; }
touched_within() {
    read -r what presence motion <&3 || exit 0
    [ "$presence" = - ] || echo "$presence" | tr : ' ' > "$D/presence"
    [ "$motion" = - ] || echo "$motion" > "$D/motion"
    case "$what" in
        touch) echo "$((CLOCK - 1000)) touch"; return 0 ;;
        wake) echo "$CLOCK" > "$D/wake" ;;
        night) NIGHT=1 ;;
        day) NIGHT=0 ;;
        back) CLOCK=$((CLOCK - 3600)) ;;
        screen) SCREEN=1 ;;
        noscreen) SCREEN=0 ;;
        strength=*) echo "MOTION_STAY_SCORE=\\"${what#strength=}\\"" > "$OVERRIDES" ;;
    esac
    CLOCK=$((CLOCK + $1))
    return 1
}
is_night() { [ "$NIGHT" = 1 ]; }
build_photos() {
    echo "$((CLOCK - 1000)) photos listed"
    [ -z "$LISTING" ] || echo "$LISTING" > "$D/motion"
}
brilliant_screen_on() { [ "$SCREEN" = 1 ]; }
exec 3< "$2"
"""
SIGNALS = "\n".join(
    line
    for line in DISPLAY.splitlines()
    if line.startswith(("motion_signal()", "presence_signal()", "wake_signal()", "held_of()"))
)
FUNCTIONS = "\n".join(
    _shell_function("ha-kiosk-display.sh", name)
    for name in (
        "read_file",
        "idle_state",
        "motion_wake_allowed",
        "motion_continues",
        "new_readings",
        "watch_presence",
        "saver_ends",
        "saver_stage",
        "stay_while_used",
    )
)


def _display(tmp_path: Path, settings: str, waits: list[str], shell: str = "/bin/sh") -> list[str]:
    """What the display manager does with ``settings`` over the scripted ``waits``: one line
    "<seconds since start> <state it set>" per change, plus its own log lines."""
    script = (
        "SCREENSAVER=1; MOTION_WAKE=day; MOTION_ENDS_SCREENSAVER=0\n"
        f"{settings}\n{SETTINGS}\n{STUBS}\n{SIGNALS}\n{FUNCTIONS}\n{LOOP}"
    )
    plan = tmp_path / "waits"
    plan.write_text("".join(f"{wait}\n" for wait in waits))
    result = subprocess.run(  # noqa: S603
        [shell, "-c", script, "sh", str(tmp_path), str(plan)],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert result.stderr == ""
    return result.stdout.splitlines()


def _quiet(passes: int) -> list[str]:
    return ["none - -"] * passes


def _presence(scores: list[int] | None, held: int) -> str:
    """The bridge's presence line ``held`` s into a movement, with ":" for the spaces."""
    kept = scores[max(0, held + 1 - PRESENCE_SCORES) : held + 1] if scores else []
    history = ":".join(str(s) for s in reversed(kept)) or "-"
    return f"{held}000:{held}:{history}"


def _movement(
    scores: list[int] | None,
    seconds: int | None = None,
    first_pass: int = 1,
    motion: str = "5",
    *,
    step: int = 2,
) -> list[str]:
    """The waits of the idle loop during a movement the faceplate reports for ``seconds``, as
    the bridge writes it. The first pass falls ``first_pass`` s after it began. Then
    one pass every ``step`` s (1 with screensaver_then_kiosk while movement is reported, else 2)
    up to the one that finds the bridge's last line. ``scores`` are the motion scores per second,
    or None on a panel that records none. ``motion`` is what the motion file changes to."""
    if seconds is None:
        assert scores is not None
        seconds = len(scores)
    times = [first_pass]
    while times[-1] < seconds - 1:
        times.append(times[-1] + step)
    return [
        f"none {_presence(scores, min(at, seconds - 1))} {motion if n == 0 else '-'}"
        for n, at in enumerate(times)
    ]


IDLE = ["none - -"]  # the kiosk UI's hold runs out


# ---------- with neither setting, or with nonsense in them, nothing is in use ----------
@pytest.mark.parametrize(
    ("settings", "read_as"),
    [
        ("", "100 kiosk [] [] 60 1 1 12 60"),
        ("IDLE_BRIGHTNESS=100; MOTION_SHOWS=kiosk", "100 kiosk [] [] 60 1 1 12 60"),
        ("IDLE_BRIGHTNESS=bright; MOTION_SHOWS=Screensaver", "100 Screensaver [] [] 60 1 1 12 60"),
        (
            "IDLE_BRIGHTNESS=250; MOTION_STAY_SECS=x; SCREENSAVER_SECS=",
            "100 kiosk [] [] 60 1 1 12 60",
        ),
        ("IDLE_BRIGHTNESS=08; MOTION_HOLD_SECS=020", "8 kiosk [] [1] 60 1 1 20 60"),
        ("IDLE_BRIGHTNESS=0", "0 kiosk [] [1] 60 1 1 12 60"),
        (
            "MOTION_SHOWS=screensaver; SCREENSAVER_SECS=3",
            "100 screensaver [photos] [photos] 60 1 1 12 10",
        ),
        (
            "MOTION_SHOWS=screensaver_then_kiosk; SCREENSAVER=0",
            "100 screensaver_then_kiosk [dim] [dim] 60 1 1 12 60",
        ),
        # the motion strength is 15-100 and the strong seconds 0-30
        ("MOTION_STAY_SCORE=14; MOTION_STRONG_SECS=0", "100 kiosk [] [] 15 0 1 12 60"),
        ("MOTION_STAY_SCORE=15; MOTION_STRONG_SECS=30", "100 kiosk [] [] 15 30 30 12 60"),
        ("MOTION_STAY_SCORE=101; MOTION_STRONG_SECS=31", "100 kiosk [] [] 100 30 30 12 60"),
        ("MOTION_STAY_SCORE=strong; MOTION_STRONG_SECS=-1", "100 kiosk [] [] 60 1 1 12 60"),
        ("MOTION_STAY_SCORE=090; MOTION_STRONG_SECS=03", "100 kiosk [] [] 90 3 3 12 60"),
    ],
)
def test_the_settings_as_the_display_manager_reads_them(settings: str, read_as: str) -> None:
    """Empty SAVER and STAGED mean the old code runs. A number that is not one must not end the
    shell (``$(( ))`` on 08 would) nor print an error on every pass."""
    script = (
        f"SCREENSAVER=1\n{settings}\n{SETTINGS}\nis_night() {{ return 1; }}\ntake_hour\n"
        'echo "$IDLE_BRIGHTNESS $MOTION_SHOWS [$SAVER] [$STAGED] $MOTION_STAY_SCORE '
        '$MOTION_STRONG_SECS $MOTION_STAY_SECS $MOTION_HOLD_SECS $lit_secs"'
    )
    assert _sh(script) == read_as + "\n"


def test_the_example_file_leaves_the_display_as_it_was() -> None:
    """The example becomes the kiosk.env of a first install. The two choices are in it with
    today's behaviour; the calibration numbers are only named, so that a later change of their
    defaults reaches a panel installed from it."""
    text = (ROOT / "config" / "kiosk.env.example").read_text(encoding="utf-8")
    assert "\nIDLE_BRIGHTNESS=100\n" in text
    assert "\nMOTION_SHOWS=kiosk\n" in text
    script = (
        f"{SETTINGS}\n"
        'echo "#MOTION_STAY_SCORE=$MOTION_STAY_SCORE"; echo "#MOTION_STRONG_SECS=$MOTION_STRONG_SECS"\n'
        'echo "#MOTION_STAY_SECS=$MOTION_STAY_SECS"; echo "#MOTION_HOLD_SECS=$MOTION_HOLD_SECS"'
    )
    for default in _sh(script).splitlines():  # as the display manager has them
        assert f"\n{default}\n" in text
        assert f"\n{default[1:].split('=')[0]}=" not in text


def test_every_setting_is_one_the_setup_tool_accepts() -> None:
    """ha-kiosk-setup (and with it the integration's set_env) refuses a key that is not on its
    list. The four calibration keys are commented out in the example file, so the test that
    checks the example against the list does not see them."""
    assert {
        "IDLE_BRIGHTNESS",
        "MOTION_SHOWS",
        "MOTION_STAY_SCORE",
        "MOTION_STRONG_SECS",
        "MOTION_STAY_SECS",
        "MOTION_HOLD_SECS",
    } <= _setup_keys()


# ---------- with neither setting the real functions do what they always did ----------
@pytest.mark.parametrize("sign", ["none 5000:0:77 5", "screen - -"])
@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ("SCREENSAVER=0", ["0 awake", "300 dim", "display: motion", "306 awake", "606 dim"]),
        ("NIGHT=1", ["0 awake", "180 asleep"]),
        (
            "NIGHT=1; MOTION_WAKE=always",
            ["0 awake", "180 asleep", "display: motion", "184 awake", "364 asleep"],
        ),
        ("MOTION_WAKE=off; SCREENSAVER=0", ["0 awake", "300 dim"]),
        ("MOTION_WAKE=0; SCREENSAVER=0", ["0 awake", "300 dim"]),
        ("", ["0 awake", "300 photos listed", "300 photos"]),
    ],
)
def test_with_neither_setting_motion_wakes_what_it_always_woke(
    tmp_path: Path, settings: str, expected: list[str], sign: str
) -> None:
    """The lines are what the display manager printed before either setting existed, for the
    start of a movement and for Brilliant's own screen coming on. The bridge's presence line is
    there and is not looked at."""
    waits = [*IDLE, *_quiet(2), sign, *IDLE, "none 9000:40:100:100:100 -", *_quiet(2)]
    assert _display(tmp_path, settings, waits) == expected


# ---------- the idle display ----------
NO_SAVER = "SCREENSAVER_SECS=0"  # the idle screen follows the kiosk UI at once


def test_an_idle_screen_that_is_off_wakes_on_motion_and_on_a_touch(tmp_path: Path) -> None:
    waits = [
        *IDLE,
        *_quiet(2),
        "none 5000:0:77 5",
        *IDLE,
        *_quiet(2),
        "touch - -",
        *IDLE,
    ]
    assert _display(tmp_path, f"IDLE_BRIGHTNESS=0; {NO_SAVER}", waits) == [
        "0 awake",
        "300 asleep",  # by day: no screensaver, and no photo list to build
        "display: motion",  # the old rule: the start of a movement wakes a dark screen
        "304 awake",
        "604 asleep",
        "607 touch",
        "607 awake",
        "907 asleep",
    ]


def test_a_dimmed_idle_screen_wakes_on_motion_without_motion_ends_screensaver(
    tmp_path: Path,
) -> None:
    waits = [*IDLE, *_quiet(2), "none 5000:0:77 5", *IDLE]
    assert _display(tmp_path, f"IDLE_BRIGHTNESS=20; {NO_SAVER}", waits) == [
        "0 awake",
        "300 photos listed",
        "300 dimmed",
        "display: motion",
        "304 awake",
        "604 photos listed",
        "604 dimmed",
    ]


def test_brilliants_own_screen_coming_on_wakes_an_idle_screen_that_is_off(tmp_path: Path) -> None:
    # It stays on, and that is no new sign of someone: the screen goes off again and stays off.
    waits = [*IDLE, *_quiet(2), "screen - -", *IDLE, *_quiet(4)]
    assert _display(tmp_path, f"IDLE_BRIGHTNESS=0; {NO_SAVER}", waits) == [
        "0 awake",
        "300 asleep",
        "display: motion",
        "304 awake",
        "604 asleep",
    ]


def test_brilliants_own_screen_that_was_on_from_the_start_wakes_nothing(tmp_path: Path) -> None:
    waits = ["screen - -", *IDLE[1:], *_quiet(4)]
    assert _display(tmp_path, f"IDLE_BRIGHTNESS=0; {NO_SAVER}", waits) == ["0 awake", "300 asleep"]


def test_a_movement_that_starts_while_the_screen_goes_idle_still_wakes_it(tmp_path: Path) -> None:
    """Building the photo list can take seconds, and the motion file only changes when a movement
    starts. With IDLE_BRIGHTNESS in use it is read before the list is built, so a movement that
    starts meanwhile wakes the dimmed screen on the first pass instead of being missed until the
    next one starts."""
    waits = [*IDLE, "none - -", *IDLE, *_quiet(2)]
    assert _display(tmp_path, f"IDLE_BRIGHTNESS=20; LISTING=7; {NO_SAVER}", waits) == [
        "0 awake",
        "300 photos listed",
        "300 dimmed",
        "display: motion",
        "302 awake",
        "602 photos listed",  # the same movement still: the motion file does not change again
        "602 dimmed",
    ]
    # with neither setting the motion file is read where it always was, after the list
    (tmp_path / "unset").mkdir()
    settings = "LISTING=7; MOTION_ENDS_SCREENSAVER=1"
    assert _display(tmp_path / "unset", settings, [*IDLE, *_quiet(2)]) == [
        "0 awake",
        "300 photos listed",
        "300 photos",
    ]


@pytest.mark.parametrize(
    ("settings", "shown", "then"),
    [
        ("IDLE_BRIGHTNESS=0", "300 photos", "360 asleep"),
        ("IDLE_BRIGHTNESS=20", "300 photos", "360 dimmed"),
        ("IDLE_BRIGHTNESS=0; SCREENSAVER=0", "300 dim", "360 asleep"),
        ("IDLE_BRIGHTNESS=0; MOTION_WAKE=off", "300 photos", "360 asleep"),
        (
            "IDLE_BRIGHTNESS=0; MOTION_WAKE=off; MOTION_SHOWS=screensaver",
            "300 photos",
            "360 asleep",
        ),
        ("IDLE_BRIGHTNESS=0; MOTION_SHOWS=screensaver", "300 photos", "360 asleep"),
        ("IDLE_BRIGHTNESS=0; SCREENSAVER_SECS=20", "300 photos", "320 asleep"),
        ("IDLE_BRIGHTNESS=0; SCREENSAVER_SECS=3", "300 photos", "310 asleep"),
        ("IDLE_BRIGHTNESS=0; SCREENSAVER_SECS=0; MOTION_SHOWS=screensaver", "300 asleep", None),
        ("IDLE_BRIGHTNESS=0; NIGHT=1", "180 asleep", None),
        ("IDLE_BRIGHTNESS=100", "300 photos", None),
    ],
)
def test_the_screensaver_follows_the_kiosk_ui_for_its_own_time(
    tmp_path: Path, settings: str, shown: str, then: str | None
) -> None:
    waits = [*IDLE, *_quiet(60)]
    lines = [x for x in _display(tmp_path, settings, waits) if not x.endswith("listed")]
    assert lines == ["0 awake", shown, *([then] if then else [])]


@pytest.mark.parametrize(
    ("settings", "changes"),
    [
        # Movement cannot wake the screen: the time is fixed.
        ("MOTION_WAKE=off", ["360 asleep"]),
        ("MOTION_WAKE=off; MOTION_SHOWS=screensaver", ["360 asleep"]),
        # It starts the time over, or opens the kiosk UI as it would from the dark screen, with
        # MOTION_ENDS_SCREENSAVER off too (that is about photos that stay).
        ("MOTION_SHOWS=screensaver", ["402 asleep"]),
        ("MOTION_SHOWS=kiosk", ["display: motion", "342 awake"]),
    ],
)
def test_what_movement_does_to_the_screensaver_after_the_kiosk_ui(
    tmp_path: Path, settings: str, changes: list[str]
) -> None:
    waits = [*IDLE, *_quiet(20), "none 5000:0:20 5", *_quiet(50)]
    lines = _display(tmp_path, f"IDLE_BRIGHTNESS=0; {settings}", waits)
    after = lines[lines.index("300 photos") + 1 :][: len(changes)]
    assert after == changes


def test_a_touch_during_the_screensavers_time_opens_the_kiosk_ui(tmp_path: Path) -> None:
    waits = [*IDLE, *_quiet(5), "touch - -", *IDLE]
    lines = _display(tmp_path, "IDLE_BRIGHTNESS=0; MOTION_WAKE=off", waits)
    assert "310 awake" in lines


def test_at_night_the_kiosk_ui_stays_for_someone_moving_if_motion_wakes_at_night(
    tmp_path: Path,
) -> None:
    waits = ["none 7000:40:30:30 -", *IDLE, *_quiet(1)]
    settings = "IDLE_BRIGHTNESS=20; NIGHT=1; MOTION_WAKE=always; MOTION_KEEPS_OPEN=1"
    assert _display(tmp_path, settings, waits) == ["0 awake", "360 asleep"]


def test_the_night_is_dark_whatever_the_idle_brightness(tmp_path: Path) -> None:
    waits = [*IDLE, *_quiet(14), "day - -", *_quiet(15)]
    assert _display(tmp_path, "IDLE_BRIGHTNESS=20; NIGHT=1", waits) == [
        "0 awake",
        "180 asleep",
        "210 dimmed",  # the morning, at the schedule check
    ]


def test_a_lit_idle_screen_still_needs_motion_ends_screensaver(tmp_path: Path) -> None:
    waits = [*IDLE, *_quiet(2), "none 5000:0:77 5", *IDLE]
    (tmp_path / "off").mkdir()
    off = _display(tmp_path / "off", "", waits)
    assert off == ["0 awake", "300 photos listed", "300 photos"]
    assert _display(tmp_path, "MOTION_ENDS_SCREENSAVER=1; MOTION_KEEPS_OPEN=0", waits) == [
        "0 awake",
        "300 photos listed",
        "300 photos",
        "display: motion",
        "306 awake",
        "606 photos listed",
        "606 photos",
    ]


# ---------- motion shows the screensaver ----------
def test_motion_lights_the_screensaver_and_it_goes_dark_when_nobody_is_left(tmp_path: Path) -> None:
    waits = [
        *IDLE,
        *_quiet(31),
        *_movement(_readings(WALK_IN)),
        *_quiet(40),
        "touch - -",
        *IDLE,
        *_quiet(31),
    ]
    assert _display(tmp_path, "IDLE_BRIGHTNESS=0; MOTION_SHOWS=screensaver", waits) == [
        "0 awake",
        "300 photos listed",  # for the screensaver motion may light
        "300 photos",  # the screensaver follows the kiosk UI
        "360 asleep",  # nobody seen for SCREENSAVER_SECS
        "display: motion",
        "362 photos",  # on the pass that saw it: they were up behind the dark screen
        "430 asleep",  # 60 s after the last pass (every 2 s) that saw the faceplate report movement
        "440 touch",
        "440 awake",
        "740 photos listed",
        "740 photos",
        "800 asleep",
    ]


def test_a_tap_right_after_the_screensaver_was_lit_opens_the_kiosk_ui(tmp_path: Path) -> None:
    """Someone who has just been noticed at a dark panel is likely to tap it."""
    waits = [*IDLE, *_quiet(31), "none 5000:0:77 5", "touch - -", *IDLE]
    for folder, shows in (("a", "screensaver"), ("b", "screensaver_then_kiosk")):
        (tmp_path / folder).mkdir()
        settings = f"IDLE_BRIGHTNESS=0; MOTION_SHOWS={shows}"
        assert _display(tmp_path / folder, settings, waits)[3:] == [
            "360 asleep",
            "display: motion",
            "362 photos",
            "362 touch",
            "362 awake",
            "662 photos listed",
            "662 photos",
        ]


def test_a_dimmed_screensaver_brightens_for_whoever_comes_and_dims_again(tmp_path: Path) -> None:
    waits = [*IDLE, *_quiet(31), *_movement(_readings(STEP_TO_1_FOOT)), *_quiet(31)]
    assert _display(tmp_path, "IDLE_BRIGHTNESS=20; MOTION_SHOWS=screensaver", waits) == [
        "0 awake",
        "300 photos listed",
        "300 photos",
        "360 dimmed",
        "display: motion",
        "362 photos",  # the same screensaver, brighter: no pause
        "428 dimmed",
    ]


def test_the_screensaver_alone_never_opens_the_kiosk_ui(tmp_path: Path) -> None:
    waits = [*IDLE, *_movement([100] * 60), *_quiet(5)]
    assert _display(tmp_path, "MOTION_SHOWS=screensaver; MOTION_ENDS_SCREENSAVER=1", waits) == [
        "0 awake",
        "300 photos listed",
        "300 photos",
    ]


def test_without_the_photo_screensaver_the_dimmed_screen_takes_its_place(tmp_path: Path) -> None:
    settings = "SCREENSAVER=0; IDLE_BRIGHTNESS=0; MOTION_SHOWS=screensaver"
    waits = [*IDLE, *_quiet(31), "none 5000:0:77 5", *_quiet(31)]
    assert _display(tmp_path, settings, waits) == [
        "0 awake",
        "300 dim",
        "360 asleep",
        "display: motion",
        "362 dim",  # the UI itself, dimmed: nothing to cover, no pause
        "422 asleep",
    ]


def test_at_night_motion_counts_only_if_motion_wake_says_so(tmp_path: Path) -> None:
    waits = [*IDLE, *_quiet(31), *_movement(_readings(WALK_IN)), *_quiet(31)]
    settings = "IDLE_BRIGHTNESS=0; MOTION_SHOWS=screensaver; NIGHT=1"
    assert _display(tmp_path, settings, waits) == ["0 awake", "180 asleep"]
    assert _display(tmp_path, settings + "; MOTION_WAKE=always", waits) == [
        "0 awake",
        "180 photos listed",
        "180 asleep",  # by day the screensaver would follow the kiosk UI
        "display: motion",
        "213 photos",
        "281 asleep",
    ]


def test_the_night_can_have_the_same_steps_as_the_day(tmp_path: Path) -> None:
    """The photos for a time, then a dimmed screen that movement lights: all of the night's own,
    whatever the day has."""
    waits = [*IDLE, *_quiet(31), *_movement(_readings(WALK_IN)), *_quiet(31)]
    settings = (
        "NIGHT=1; MOTION_SHOWS=kiosk; NIGHT_IDLE_BRIGHTNESS=20; NIGHT_SCREENSAVER_SECS=20; "
        "NIGHT_MOTION_SHOWS=screensaver"
    )
    got = _display(tmp_path, settings, waits)
    assert got[:4] == ["0 awake", "180 photos listed", "180 photos", "200 dimmed"]
    assert [line.split(" ", 1)[1] for line in got[4:]] == ["motion", "photos", "dimmed"]
    # and the settings of the night do nothing by day
    (tmp_path / "day").mkdir()
    day = _display(tmp_path / "day", settings.replace("NIGHT=1; ", ""), waits)
    assert day == ["0 awake", "300 photos listed", "300 photos"]


@pytest.mark.parametrize(
    ("settings", "wakes"),
    [
        ("MOTION_SHOWS=nothing; NIGHT_MOTION_SHOWS=kiosk", False),
        ("MOTION_SHOWS=nothing; NIGHT_MOTION_SHOWS=kiosk; NIGHT=1", True),
        ("MOTION_WAKE=off; NIGHT_MOTION_SHOWS=kiosk; NIGHT=1", False),  # off is for both
        ("MOTION_WAKE=off; MOTION_SHOWS=kiosk", False),
    ],
)
def test_movement_can_be_for_the_night_alone_or_for_nothing(
    tmp_path: Path, settings: str, wakes: bool
) -> None:
    waits = [*IDLE, *_quiet(3), *_movement(_readings(WALK_IN))]
    got = _display(tmp_path, f"IDLE_BRIGHTNESS=0; SCREENSAVER_SECS=0; {settings}", waits)
    assert ("display: motion" in got) is wakes


def test_the_screen_takes_up_the_night_settings_at_nightfall(tmp_path: Path) -> None:
    """The photos that stay by day go to the night's dimmed screen, and back in the morning."""
    waits = [*IDLE, *_quiet(5), "night - -", *_quiet(15), "day - -", *_quiet(15)]
    got = _display(tmp_path, "NIGHT_IDLE_BRIGHTNESS=20", waits)
    assert [line.split()[1] for line in got] == ["awake", "photos", "photos", "dimmed", "photos"]


def test_a_screensaver_that_motion_lit_outlasts_nightfall_by_its_own_time(tmp_path: Path) -> None:
    """MOTION_WAKE=day: at night motion no longer counts, so the minute runs out and it is dark."""
    waits = [*IDLE, *_quiet(31), "none 5000:0:77 5", *_quiet(3), "night - -", *_quiet(40)]
    assert _display(tmp_path, "IDLE_BRIGHTNESS=20; MOTION_SHOWS=screensaver", waits) == [
        "0 awake",
        "300 photos listed",
        "300 photos",
        "360 dimmed",
        "display: motion",
        "362 photos",
        "390 photos",  # the schedule check: the same screensaver at the night's brightness
        "422 asleep",
    ]


def test_a_lit_screensaver_does_not_blink_at_nightfall_under_someone_who_is_there(
    tmp_path: Path,
) -> None:
    """A lit idle screensaver and MOTION_WAKE=always. Going dark at the schedule check and being
    lit again by the next movement, 2 s later, would be a blink: with someone seen in the last
    SCREENSAVER_SECS it stays, at the night's brightness, until nobody is."""
    settings = "MOTION_SHOWS=screensaver; MOTION_WAKE=always"
    moving = [f"none {n}000:{n}:30 -" for n in range(1, 15)]
    waits = [*IDLE, *moving, "night 15000:15:30 -", *_quiet(31)]
    assert _display(tmp_path, settings, waits) == [
        "0 awake",
        "300 photos listed",
        "300 photos",
        "330 photos",  # the schedule check: not dark, the night's brightness
        "390 asleep",  # 60 s after the last movement
    ]
    # nobody seen for more than a minute: dark at the check, as before
    empty = [*IDLE, *_quiet(44), "night - -", *_quiet(3)]
    assert _display(tmp_path, settings, empty) == [
        "0 awake",
        "300 photos listed",
        "300 photos",
        "390 asleep",
    ]
    # and where motion does not count at night it could not be lit again: dark at the check
    by_day = [*IDLE, *moving, "night 15000:15:30 -", *_quiet(3)]
    assert _display(tmp_path, "MOTION_SHOWS=screensaver", by_day) == [
        "0 awake",
        "300 photos listed",
        "300 photos",
        "330 asleep",
    ]


@pytest.mark.parametrize(("hour", "start"), [("night", ""), ("day", "; NIGHT=1")])
def test_a_screensaver_lit_over_an_idle_screen_that_is_off_follows_the_hour_too(
    tmp_path: Path, hour: str, start: str
) -> None:
    """IDLE_BRIGHTNESS=0: the idle screen is off by day and by night, so the hour changes nothing
    in it. A screensaver that motion lit is still shown at the new hour's brightness (set again
    at the schedule check), not at the day's level into the night or the night's into the day."""
    settings = f"IDLE_BRIGHTNESS=0; MOTION_SHOWS=screensaver; MOTION_WAKE=always{start}"
    moving = [f"none {n}000:{n}:30 -" for n in range(3, 40, 2)]
    waits = [*IDLE, *_quiet(31), "none 1000:1:30 5", *moving[:5]]
    waits += [f"{hour} 15000:15:30 -", *moving[6:], *_quiet(31)]
    # off once the kiosk UI's hold is over; by day the screensaver follows it for a minute
    dark, lit = (180, 213) if start else (360, 362)
    lines = _display(tmp_path, settings, waits)
    assert lines[lines.index(f"{dark} asleep") + 1 :] == [
        "display: motion",
        f"{lit} photos",
        f"{lit + 28} photos",  # the schedule check after the hour changed
        f"{lit + 98} asleep",  # 60 s after the last movement
    ]
    # nobody there: an idle screen that is off stays as it is
    (tmp_path / "empty").mkdir()
    empty = [*IDLE, *_quiet(40), f"{hour} - -", *_quiet(31)]
    assert _display(tmp_path / "empty", settings, empty)[-1] == f"{dark} asleep"


def test_a_wake_request_opens_the_kiosk_ui_from_a_dark_idle_screen(tmp_path: Path) -> None:
    waits = [*IDLE, *_quiet(31), "wake - -", *IDLE]
    assert _display(tmp_path, "IDLE_BRIGHTNESS=0; MOTION_SHOWS=screensaver", waits)[3:] == [
        "360 asleep",
        "display: wake requested",
        "362 awake",
        "662 photos listed",
        "662 photos",
    ]


def test_with_no_word_from_the_bridge_the_idle_display_stays_and_a_touch_wakes(
    tmp_path: Path,
) -> None:
    waits = [*IDLE, *_quiet(60), "touch - -", *IDLE]
    settings = "IDLE_BRIGHTNESS=0; MOTION_SHOWS=screensaver_then_kiosk"
    assert _display(tmp_path, settings, waits) == [
        "0 awake",
        "300 photos listed",
        "300 photos",
        "360 asleep",
        "390 touch",
        "390 awake",
        "690 photos listed",
        "690 photos",
    ]


def test_an_older_bridge_still_lights_the_screensaver(tmp_path: Path) -> None:
    """It writes the motion file only: the start of each movement lights and keeps the
    screensaver, and nothing but a touch opens the kiosk UI."""
    waits = [*IDLE, *_quiet(31), "none - 5", *_quiet(9), "none - 6", *_quiet(31)]
    settings = "IDLE_BRIGHTNESS=0; MOTION_SHOWS=screensaver_then_kiosk"
    assert _display(tmp_path, settings, waits)[3:] == [
        "360 asleep",
        "display: motion",
        "362 photos",
        "442 asleep",  # 60 s after the second start, at 382
    ]


def test_brilliants_own_screen_coming_on_counts_as_someone_seen(tmp_path: Path) -> None:
    """The fallback where the faceplate's own signal is missing. As always, not while the photo
    screensaver is the idle display."""
    waits = [*IDLE, *_quiet(31), "screen - -", *_quiet(2)]
    assert _display(tmp_path, "IDLE_BRIGHTNESS=0; MOTION_SHOWS=screensaver", waits)[3:] == [
        "360 asleep",
        "display: motion",
        "362 photos",
    ]
    lit = [*IDLE, *_quiet(31), "screen - -", *_quiet(31)]
    assert _display(tmp_path, "IDLE_BRIGHTNESS=20; MOTION_SHOWS=screensaver", lit)[3:] == [
        "360 dimmed",
        "display: motion",
        "362 photos",
        "422 dimmed",
    ]


# ---------- then the kiosk UI for whoever comes up to the panel ----------
STAGED = "MOTION_KEEPS_OPEN=1; IDLE_BRIGHTNESS=0; MOTION_SHOWS=screensaver_then_kiosk"
# motion lit the screensaver
LIT = ["360 asleep", "display: motion", "362 photos"]


def _walk_up(tmp_path: Path, settings: str, scores: list[int] | None, first_pass: int) -> list[str]:
    """What follows the screensaver that a movement lit from a dark idle screen. The movement's
    first reading is ``first_pass`` s before the pass that notices it, at 362; the screensaver is
    lit on that pass, and while the movement goes on the display manager looks every second."""
    moving = _movement(scores, first_pass=first_pass, step=1)
    waits = [*IDLE, *_quiet(31), *moving, *_quiet(2), *IDLE]
    lines = _display(tmp_path, settings, waits)
    assert lines[:3] == ["0 awake", "300 photos listed", "300 photos"]
    assert lines[3:6] == LIT
    return lines[6:]


def _strong_at(scores: list[int], strength: int, run: int = 2) -> int:
    """The reading (counted from 0) that completes the first ``run`` readings in a row at
    ``strength`` or more."""
    return next(
        at
        for at in range(run - 1, len(scores))
        if all(score >= strength for score in scores[at - run + 1 : at + 1])
    )


@pytest.mark.parametrize(
    ("recording", "strength", "opens", "first_pass"),
    [
        *((WALK_IN, 60, True, first) for first in range(4)),
        *((STEP_TO_1_FOOT, 60, False, first) for first in range(4)),
        (SMALL_AT_4_FEET, 60, False, 0),
        (WALK_AWAY, 60, True, 1),  # the sensor cannot tell coming from going
        (UNLABELLED_1, 60, True, 2),
        (UNLABELLED_2, 60, True, 3),
        # a room in which only a brisk walk should open it
        (STEP_TO_1_FOOT, 90, False, 0),
        (WALK_IN, 90, True, 2),
        (WALK_AWAY, 90, False, 1),
        # and one in which the step up to the panel should: every other recording does too
        (STEP_TO_1_FOOT, 20, True, 3),
        (SMALL_AT_4_FEET, 20, True, 0),
    ],
)
def test_strong_movement_opens_the_kiosk_ui_and_small_movement_does_not(
    tmp_path: Path,
    recording: list[tuple[int, int, int]],
    strength: int,
    opens: bool,
    first_pass: int,
) -> None:
    """The recordings, at the default motion strength and at two others, wherever the pass that
    notices the movement falls on the bridge's readings (one a second). Where the kiosk UI opens
    it does so with the reading that makes two strong ones in a row, or once the screensaver is
    lit (half a second after the movement was noticed) if that is later. In this scripted loop, in
    which the passes themselves take no time."""
    settings = f"{STAGED}; MOTION_STAY_SCORE={strength}"
    scores = _readings(recording)
    after = _walk_up(tmp_path, settings, scores, first_pass)
    if not opens:
        assert after == []
        return
    assert after[0].startswith(f"display: motion continues (score {strength} or more in ")
    first_reading = 362 - first_pass
    opened = first_reading + max(_strong_at(scores, strength), first_pass)
    assert after[1] == f"{opened} awake"
    # the rest of the movement keeps it open; then the screensaver follows
    assert [line.split(" ", 1)[1] for line in after[2:]] == ["photos listed", "photos"]


def test_the_log_says_what_opened_the_kiosk_ui(tmp_path: Path) -> None:
    """Walking in read 56, then 100 for four readings. Noticed at once, the kiosk UI opens with
    the second 100; noticed 3 s in, three strong readings are there when the screensaver is
    lit."""
    for first_pass, readings in ((0, 2), (3, 3)):
        folder = tmp_path / str(first_pass)
        folder.mkdir()
        assert _walk_up(folder, STAGED, _readings(WALK_IN), first_pass)[0] == (
            f"display: motion continues (score 60 or more in {readings} readings)"
        )


# The seconds of the movement at which the display manager looks at the presence signal: when
# it notices the movement and lights the screensaver, then pass by pass.
# Not one a second: a look comes late when the panel is busy, or where a pass takes time.
LATE_LOOKS = [
    (0, 0, 5),  # nothing new at the next look, then five readings at once
    (0, 1, 4),
    (1, 1, 4),  # both strong readings already there when the movement is noticed
    (2, 3, 6),
]


@pytest.mark.parametrize("looks", LATE_LOOKS)
@pytest.mark.parametrize(
    ("scores", "opens"),
    [
        ([70, 70, 30, 30, 30, 30, 30, 30, 30, 30], True),  # strong only in its first two readings
        ([30, 70, 70, 30, 30, 30, 30, 30, 30, 30], True),
        ([59, 61, 59, 61, 59, 61, 59, 61, 59, 61], False),  # never two in a row
    ],
)
def test_strong_movement_counts_however_late_the_display_manager_looks(
    tmp_path: Path, scores: list[int], opens: bool, looks: tuple[int, ...]
) -> None:
    """A movement that is strong for just MOTION_STRONG_SECS + 1 readings opens the kiosk UI
    however many readings arrive between two looks: every reading since the last look is judged,
    also on the pass that lights the screensaver. (With only the newest four judged, and none on
    that pass, 70 70 30 30 30 opened it at some phases and not at others.)"""
    settings = "IDLE_BRIGHTNESS=0; MOTION_SHOWS=screensaver_then_kiosk"
    moving = [f"none {_presence(scores, held)} {'-' if n else '5'}" for n, held in enumerate(looks)]
    more = [f"none {_presence(scores, held)} -" for held in range(looks[-1] + 1, len(scores))]
    lines = _display(tmp_path, settings, [*IDLE, *_quiet(31), *moving, *more, *_quiet(2)])
    assert any(line.startswith("display: motion continues") for line in lines) is opens


def test_a_new_movement_is_judged_from_its_first_reading(tmp_path: Path) -> None:
    """How many readings are new is told from the seconds in the presence line, which start
    again with every movement. A movement first seen 2 s in, after an earlier one that was last
    seen 1 s in, is new as a whole (the motion file changed): its first two readings count."""
    settings = "MOTION_SHOWS=screensaver_then_kiosk"
    earlier = ["none 1000:1:30:30 5", *_quiet(3)]
    waits = [*IDLE, *earlier, "none 9000:2:30:100:100 6", *IDLE]
    assert _display(tmp_path, settings, waits)[3:] == [
        "display: motion continues (score 60 or more in 2 readings)",
        "307 awake",  # looks at 302, 303, 304, 305 (every second while readings come), 307
        "607 photos listed",
        "607 photos",
    ]
    # The seconds starting again say so too, where the motion file is read a moment before the
    # bridge writes it: the new movement's readings all count, not "fewer than none".
    (tmp_path / "seconds").mkdir()
    waits = [*IDLE, "none 1000:5:30:30:30:30:30:30 5", *_quiet(3), "none 9000:1:100:100 -", *IDLE]
    assert _display(tmp_path / "seconds", settings, waits)[3:] == [
        "display: motion continues (score 60 or more in 2 readings)",
        "307 awake",
        "607 photos listed",
        "607 photos",
    ]


@pytest.mark.parametrize("first_pass", [0, 1])
def test_a_long_small_movement_never_opens_the_kiosk_ui(tmp_path: Path, first_pass: int) -> None:
    """Someone about in the room for a minute, never above the small movements recorded."""
    scores = [22, 41, 30, 41, 20, 35] * 10
    assert _walk_up(tmp_path, STAGED, scores, first_pass) == []


@pytest.mark.parametrize(
    ("settings", "scores", "opens"),
    [
        ("MOTION_STRONG_SECS=0", [30, 30, 61, 30, 30, 30], True),  # one strong reading is enough
        ("MOTION_STRONG_SECS=0", [30, 30, 59, 30, 30, 30], False),
        ("MOTION_STRONG_SECS=0", [61, 30, 30, 30, 30, 30], True),  # also the very first one
        ("MOTION_STRONG_SECS=4", [100] * 4 + [30] * 6, False),  # five in a row it takes
        ("MOTION_STRONG_SECS=4", [100] * 5 + [30] * 6, True),
        ("MOTION_STRONG_SECS=30", [100] * 30 + [30] * 6, False),
        ("MOTION_STRONG_SECS=30", [100] * 31 + [30] * 6, True),  # the most the bridge passes on
    ],
)
@pytest.mark.parametrize("first_pass", [0, 1])
def test_how_long_the_movement_has_to_be_strong_is_a_setting(
    tmp_path: Path, settings: str, scores: list[int], opens: bool, first_pass: int
) -> None:
    after = _walk_up(tmp_path, f"{STAGED}; {settings}", scores, first_pass)
    assert bool(after) is opens


def test_strong_readings_already_looked_at_do_not_open_the_kiosk_ui_later(tmp_path: Path) -> None:
    """The presence line stays as the bridge last wrote it. When only the motion file changes
    (a movement starts and the bridge has not written its first reading yet) or Brilliant's own
    screen comes on, the old line's strong readings must not count again."""
    settings = "MOTION_KEEPS_OPEN=1; MOTION_SHOWS=screensaver_then_kiosk"
    stale = "none 9000:40:100:100:100 -"  # movement while the kiosk UI was up: it stays for another hold
    for folder, sign in (("motion", "none - 6"), ("screen", "screen - -")):
        (tmp_path / folder).mkdir()
        waits = [stale, *_quiet(2), sign, *_quiet(2)]
        assert _display(tmp_path / folder, settings, waits) == [
            "0 awake",
            "600 photos listed",
            "600 photos",
        ]


def test_the_motion_strength_can_be_moved_without_restarting_the_display(tmp_path: Path) -> None:
    """Home Assistant's Kiosk motion strength writes overrides.env and leaves the display service
    running (a restart shows the kiosk UI for IDLE_DIM_SECS first). The value is read from there
    whenever readings are judged: the step to 1 foot (41 at most) opens the kiosk UI once the
    strength is 20, and no longer when it is back at 50."""
    step = _movement(_readings(STEP_TO_1_FOOT), step=1)
    waits = [*IDLE, *_quiet(31), *step, *_quiet(2)]
    assert _display(tmp_path, STAGED, waits)[3:] == LIT
    (tmp_path / "moved").mkdir()
    moved = [*IDLE, *_quiet(30), "strength=20 - -", *step, *IDLE]
    assert _display(tmp_path / "moved", STAGED, moved)[3:-2] == [
        *LIT,
        "display: motion continues (score 20 or more in 2 readings)",  # 23, 41
        "362 awake",
    ]
    (tmp_path / "back").mkdir()
    back = [*IDLE, *_quiet(30), "strength=50 - -", *step, *_quiet(2)]
    assert _display(tmp_path / "back", f"{STAGED}; MOTION_STAY_SCORE=20", back)[3:] == LIT
    # a value there that is no number, or out of range, is read as the display manager reads
    # the setting at its start
    script = (
        f"MOTION_STAY_SCORE=45\n{SETTINGS}\nOVERRIDES={tmp_path}/o.env\n"
        "for line in 'MOTION_STAY_SCORE=\"20\"' 'MOTION_STAY_SCORE=30' 'MOTION_STAY_SCORE=\"x\"' "
        "'MOTION_STAY_SCORE=\"7\"' 'MOTION_STAY_SCORE=\"0250\"' 'OTHER=\"1\"'; do\n"
        '    echo "$line" > "$OVERRIDES"; stay_score; echo "$stay"\n'
        'done\nrm "$OVERRIDES"; stay_score; echo "$stay"'
    )
    assert _sh(script).split() == ["20", "30", "45", "15", "100", "45", "45"]


def test_without_a_motion_score_movement_has_to_outlast_the_sensors_own_hold(
    tmp_path: Path,
) -> None:
    """movement_detected alone: up to 12 s is one movement (the faceplate holds it that long), so
    it takes MOTION_STRONG_SECS more than MOTION_HOLD_SECS, and a second at least (or
    MOTION_STAY_SECS, where that is set). MOTION_STAY_SCORE is not looked at."""
    once = [*IDLE, *_quiet(31), *_movement(None, seconds=12, step=1), *_quiet(3)]
    assert _display(tmp_path, STAGED, once)[3:] == LIT
    stays = [*IDLE, *_quiet(31), *_movement(None, seconds=30, step=1), *IDLE]
    opened = [
        *LIT,
        "display: motion continues (13 s)",
        "374 awake",
    ]
    assert _display(tmp_path, STAGED, stays)[3:-2] == opened
    # The time Home Assistant sets for a strong movement is the time here too.
    assert _display(tmp_path, STAGED + "; MOTION_STRONG_SECS=30", stays)[3:] == LIT
    assert (
        _display(tmp_path, STAGED + "; MOTION_STRONG_SECS=30; MOTION_STAY_SECS=1", stays)[3:-2]
        == opened
    )
    assert _display(tmp_path, STAGED + "; MOTION_HOLD_SECS=30", stays)[3:] == LIT
    assert _display(tmp_path, STAGED + "; MOTION_STAY_SECS=20", stays)[3:] == LIT


def test_a_motion_score_takes_the_place_of_the_seconds(tmp_path: Path) -> None:
    """Where the faceplate records a score, being in view for long does not open the kiosk UI:
    half a minute of small movement, with MOTION_STAY_SECS and MOTION_HOLD_SECS at nothing."""
    settings = STAGED + "; MOTION_STAY_SECS=0; MOTION_HOLD_SECS=0"
    assert _walk_up(tmp_path, settings, [30] * 30, 1) == []


def test_only_movement_over_a_lit_screensaver_opens_the_kiosk_ui_without_the_pause(
    tmp_path: Path,
) -> None:
    """After a tap the kiosk UI waits a second, so that the tap presses nothing in it. Movement
    brings no tap. The touch that opens it the next time gets its second again."""
    waits = [*IDLE, *_quiet(31), *_movement([100] * 5, step=1)[:2], *IDLE, "touch - -"]
    lines = _display(tmp_path, STAGED, waits)
    assert [line for line in lines if line.endswith((" awake", " touch"))] == [
        "0 awake",
        "362 awake",
        "962 touch",
        "962 awake",
    ]
    assert (tmp_path / "no_pause").read_text() == "awake\n"
    real = tmp_path / "real"
    real.mkdir()
    script = (
        f"{_display_manager(real, '100', 'levels', 'night_photos', 'hour_level', 'set_state')}\n"
        'sleep() { echo "pause $1"; }\n'
        "for LIT in '' 1; do echo photos > \"$STATE_DIR/state\"; set_state awake; "
        'cat "$STATE_DIR/state"; done | grep -v display:\n'
    )
    assert _sh(script).split("\n")[:3] == ["pause 1", "awake", "awake"]


@pytest.mark.parametrize(
    ("settings", "closed"),
    [
        ("MOTION_SHOWS=screensaver_then_kiosk", "350 photos"),  # 300 s after the last movement
        ("MOTION_SHOWS=screensaver_then_kiosk; IDLE_BRIGHTNESS=0", "350 photos"),
        ("MOTION_SHOWS=screensaver_then_kiosk; MOTION_WAKE=off", "350 photos"),  # a touch opened it
        ("NIGHT=1; MOTION_WAKE=always; MOTION_SHOWS=screensaver_then_kiosk", "230 asleep"),
        ("NIGHT=1; MOTION_WAKE=always; MOTION_SHOWS=screensaver", "230 asleep"),
        ("NIGHT=1; MOTION_WAKE=always", "230 asleep"),
        ("IDLE_BRIGHTNESS=0; SCREENSAVER_SECS=0", "350 asleep"),
        ("IDLE_BRIGHTNESS=20; SCREENSAVER_SECS=0", "350 dimmed"),
        ("IDLE_BRIGHTNESS=0", "350 photos"),
        ("SCREENSAVER=0", "350 dim"),
        ("MOTION_ENDS_SCREENSAVER=1", "350 photos"),
        ("", "350 photos"),
        ("IDLE_BRIGHTNESS=0; MOTION_WAKE=off", "350 photos"),
        ("MOTION_SHOWS=screensaver", "350 photos"),
        ("NIGHT=1; MOTION_SHOWS=screensaver_then_kiosk", "230 asleep"),  # MOTION_WAKE=day
        ("NIGHT=1", "230 asleep"),
    ],
)
def test_the_kiosk_ui_stays_as_long_as_there_is_movement(
    tmp_path: Path, settings: str, closed: str
) -> None:
    """Small movement for the first 50 s. The time the kiosk UI stays starts again with each,
    whatever movement may light; then the screensaver follows by day, and at night the screen is off."""
    moving = [f"none {n}000:{n}:20 -" for n in range(5, 55, 5)]
    lines = _display(
        tmp_path, f"HOLD_LOOK=5; MOTION_KEEPS_OPEN=1; {settings}", [*moving, *_quiet(61)]
    )
    assert next(line for line in lines[1:] if not line.endswith("listed")) == closed


@pytest.mark.parametrize(
    ("settings", "closed", "again"),
    [
        ("NIGHT=1; MOTION_WAKE=always; MOTION_SHOWS=screensaver_then_kiosk", "180 asleep", 181),
        ("IDLE_BRIGHTNESS=0; SCREENSAVER_SECS=0", "300 asleep", 301),
        ("IDLE_BRIGHTNESS=0", "300 photos", 301),
        ("NIGHT=1; MOTION_WAKE=always", "180 asleep", 181),
        ("MOTION_ENDS_SCREENSAVER=1", "300 photos", 301),
    ],
)
def test_with_motion_keeps_open_off_the_kiosk_ui_closes_and_movement_wakes_the_screen_again(
    tmp_path: Path, settings: str, closed: str, again: int
) -> None:
    """Someone moves strongly all the time, each reading a new movement as well. The kiosk UI
    closes in front of them, and the next movement opens it again, over photos too."""
    waits = [*(f"none {n}000:{n}:100:100 {n}" for n in range(1, 160)), *_quiet(1)]
    lines = _display(tmp_path, f"HOLD_LOOK=5; MOTION_KEEPS_OPEN=0; {settings}", waits)
    changes = [x for x in lines if x[0].isdigit() and not x.endswith("listed")]
    assert changes[:2] == ["0 awake", closed]
    first = next(x for x in changes[2:] if "awake" in x or "photos" in x)
    assert again <= int(first.split()[0]) <= again + 3
    assert any(x.endswith("awake") for x in changes[2:])


def test_out_of_the_box_a_dark_screen_wakes_at_the_next_movement(tmp_path: Path) -> None:
    """As before MOTION_KEEPS_OPEN, IDLE_BRIGHTNESS and MOTION_SHOWS: movement does not keep the
    kiosk UI up, and the screen that went off opens it again at once at the next one."""
    waits = ["none 5000:5:20 -", *_quiet(35), "none 9000:0:20 7", *_quiet(1)]
    lines = _display(tmp_path, "HOLD_LOOK=5; NIGHT=1; MOTION_WAKE=always", waits)
    assert lines[:3] == ["0 awake", "180 asleep", "display: motion"]
    assert int(lines[3].split()[0]) <= 184


@pytest.mark.parametrize("wake", ["MOTION_WAKE=off", "MOTION_SHOWS=screensaver"])
def test_off_closes_a_kiosk_ui_that_only_a_touch_opens(tmp_path: Path, wake: str) -> None:
    """The same movement as where it stays 50 s longer."""
    moving = [f"none {n}000:{n}:20 -" for n in range(5, 55, 5)]
    settings = f"HOLD_LOOK=5; MOTION_KEEPS_OPEN=0; {wake}"
    assert "300 photos" in _display(tmp_path, settings, [*moving, *_quiet(61)])


@pytest.mark.parametrize("use", ["touch - -", "wake - -"])
def test_a_touch_or_a_wake_request_starts_the_time_again_too(tmp_path: Path, use: str) -> None:
    settings = "HOLD_LOOK=5; MOTION_SHOWS=screensaver_then_kiosk"
    lines = _display(tmp_path, settings, [*_quiet(20), use, *_quiet(61)])
    assert lines[-1] == ("400 photos" if use.startswith("touch") else "405 photos")


def test_movement_opens_the_kiosk_ui_again_right_after_it_closed(tmp_path: Path) -> None:
    waits = [*IDLE, *_quiet(1), "none 9000:0:100 6", "none 9001:1:100:100 -", *IDLE]
    assert _display(tmp_path, "MOTION_SHOWS=screensaver_then_kiosk", waits)[2:5] == [
        "300 photos",
        "display: motion continues (score 60 or more in 2 readings)",
        "305 awake",
    ]


@pytest.mark.parametrize(
    ("fields", "opens"),
    [
        # <readings since the last look> <the presence line>
        ("2 9000 1 100 60", True),  # two readings at or above the motion strength
        ("2 9000 1 100 59", False),
        ("1 9000 0 100", False),  # one reading
        ("1 9000 9 100 100 59", True),  # the new reading makes two in a row
        ("1 9000 9 59 100 100", False),  # the two ended on a reading already looked at
        ("2 9000 9 59 100 100 59 59", True),  # they ended a reading ago, and two are new
        ("3 9000 9 59 59 100 100 59", True),  # two readings ago, three new
        ("3 9000 9 59 59 59 100 100", False),  # before the last look
        ("6 9000 9 59 59 59 59 59 100 100", True),  # a look that came six readings late
        ("5 9000 9 100 59 100 59 100", False),  # never two in a row
        ("3 9000 40 100 100 x", True),
        ("3 9000 40 100 x 100", False),  # what is not a number is not strong
        ("0 9000 40 100 100 100", False),  # nothing new
        ("x 9000 40 100 100 100", False),
        ("1 9000 12 -", False),
        ("1 9000 13 -", True),  # no score: MOTION_HOLD_SECS and a second more (MOTION_STRONG_SECS)
        ("1 9000 13", True),
        ("1 9000 x -", False),
        ("1 9000 40 high", True),  # what is not a score is no score: the time alone
        ("1 9000 3 high", False),
        ("1 9000", False),
        ("1 0", False),
        ("1", False),
        ("", False),
    ],
)
def test_what_opens_the_kiosk_ui(fields: str, opens: bool) -> None:
    script = (
        f"{SETTINGS}\nOVERRIDES=/nonexistent\n"
        f"{_shell_function('ha-kiosk-display.sh', 'motion_continues')}\n"
        f"if motion_continues {fields} > /dev/null; then echo opens; else echo no; fi"
    )
    done = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script], capture_output=True, text=True, check=True
    )
    assert (done.stdout, done.stderr) == ("opens\n" if opens else "no\n", "")


def test_a_clock_set_back_does_not_hold_the_screen_lit(
    tmp_path: Path,
) -> None:
    """A time sync can move the panel's clock by hours. A screen that motion lit then goes idle
    at once (the next movement lights it again)."""
    waits = [*IDLE, *_quiet(31), "none 5000:0:77 5", "back - -", *_quiet(2)]
    assert _display(tmp_path, "IDLE_BRIGHTNESS=0; MOTION_SHOWS=screensaver", waits)[3:] == [
        *LIT,
        "-3236 asleep",
    ]


def test_both_shells_agree(tmp_path: Path) -> None:
    """The panels run it with /bin/sh, whatever that is there; dash is the strictest at hand."""
    if not Path("/bin/dash").exists():
        pytest.skip("no dash here")
    for shell in ("/bin/sh", "/bin/dash"):
        done = subprocess.run(  # noqa: S603
            [shell, "-n", str(KIOSK / "ha-kiosk-display.sh")], capture_output=True, text=True
        )
        assert (done.returncode, done.stderr) == (0, "")
    waits = [
        *IDLE,
        *_quiet(31),
        *_movement(_readings(WALK_IN), step=1),
        *IDLE,
        "night - -",
        *_quiet(40),
    ]
    off = [
        *IDLE,
        "none 7000:40:30:30 -",
        *IDLE,
        *_quiet(2),
        "none 5000:0:77 5",
        *IDLE,
    ]
    for name, settings, plan in (("staged", STAGED, waits), ("off", "IDLE_BRIGHTNESS=0", off)):
        (tmp_path / name).mkdir()
        (tmp_path / f"{name}-dash").mkdir()
        lines = _display(tmp_path / name, settings, plan)
        assert len(lines) > 4
        assert lines == _display(tmp_path / f"{name}-dash", settings, plan, "/bin/dash")


# ---------- brightness: the real set_state and smart-dim loop on a fake backlight ----------
def _levels(tmp_path: Path, maximum: str, settings: str, states: str) -> list[str]:
    """ "<state> <state file> <brightness> <bl_power> <dimmed mark>" after each set_state."""
    script = (
        "sleep() { :; }\n"
        f"SCREENSAVER=1\n{settings}\n{SETTINGS}\n"
        f"{_display_manager(tmp_path, maximum, 'levels', 'night_photos', 'hour_level', 'set_state')}\n"
        f"{settings}\n"
        'is_night() { [ "$NIGHT" = 1 ]; }\ntake_hour\n'
        f"for state in {states}; do\n"
        '    set_state "$state" > /dev/null\n'
        '    mark=no; [ -e "$STATE_DIR/dimmed" ] && mark=mark\n'
        '    echo "$state $(cat "$STATE_DIR/state") $(cat "$BL/brightness") $(cat "$BL/bl_power") $mark"\n'
        "done"
    )
    return _sh(script).splitlines()


@pytest.mark.parametrize(
    ("maximum", "lit", "dimmed", "dim", "dimmed_dim"),
    [("1023", "818", "205", "273", "205"), ("15", "12", "3", "4", "3")],
)
def test_a_dimmed_idle_screen_is_a_share_of_the_full_backlight(
    tmp_path: Path, maximum: str, lit: str, dimmed: str, dim: str, dimmed_dim: str
) -> None:
    """20 % is level 3, whatever level the screen has before that. The UI and Home Assistant see the state
    it dims; going on to any other state removes the mark."""
    assert _levels(tmp_path, maximum, "IDLE_BRIGHTNESS=20", "photos dimmed photos asleep") == [
        f"photos photos {lit} 0 no",
        f"dimmed photos {dimmed} 0 mark",
        f"photos photos {lit} 0 no",
        "asleep asleep 0 4 no",
    ]
    (tmp_path / "second").mkdir()
    settings = "IDLE_BRIGHTNESS=20; SCREENSAVER=0"
    assert _levels(tmp_path / "second", maximum, settings, "dim dimmed awake") == [
        f"dim dim {dim} 0 no",
        f"dimmed dim {dimmed_dim} 0 mark",
        f"awake awake {maximum} 0 no",
    ]


@pytest.mark.parametrize(
    ("settings", "written"),
    [
        ("IDLE_BRIGHTNESS=1", "1"),  # never off
        ("IDLE_BRIGHTNESS=40", "6"),
        ("IDLE_BRIGHTNESS=99", "12"),  # no brighter than the screensaver
        ("IDLE_BRIGHTNESS=40; PHOTO_LEVEL=08", "6"),  # 08 is eight
        ("IDLE_BRIGHTNESS=50; PHOTO_LEVEL=max", "max"),  # left to the kernel, as ever
    ],
)
def test_the_dimmed_level_is_never_off_and_never_ends_the_shell(
    tmp_path: Path, settings: str, written: str
) -> None:
    assert _levels(tmp_path, "15", settings, "dimmed") == [f"dimmed photos {written} 0 mark"]


def test_at_night_the_screensaver_is_at_the_dim_level_unless_it_has_its_own(
    tmp_path: Path,
) -> None:
    night = "MOTION_SHOWS=screensaver; NIGHT=1"
    assert _levels(tmp_path, "15", night, "photos dim") == [
        "photos photos 4 0 no",
        "dim dim 4 0 no",
    ]
    for folder, settings, level in (
        ("day", "MOTION_SHOWS=screensaver; NIGHT=0", "12"),
        ("off", night + "; DIM_LEVEL=0", "1"),  # lit means lit
        ("own", night + "; NIGHT_PHOTO_LEVEL=9", "9"),  # a level of its own
    ):
        (tmp_path / folder).mkdir()
        assert _levels(tmp_path / folder, "15", settings, "photos") == [
            f"photos photos {level} 0 no"
        ]


@pytest.mark.parametrize(
    ("settings", "awake", "photos"),
    [
        ("NIGHT=1", "15", "4"),  # as it was
        ("NIGHT=1; NIGHT_LEVEL=6; NIGHT_PHOTO_LEVEL=14", "6", "14"),  # brighter than by day, too
        ("NIGHT=0; NIGHT_LEVEL=6; NIGHT_PHOTO_LEVEL=14", "15", "12"),
        ("NIGHT=1; PHOTO_LEVEL=2", "15", "2"),
        # Smart dimming has the day's 15 and 12 at 10 and 8, about half way down to MIN_LEVEL. It sets
        # the screen in use by the room at any hour: only the screensaver has a level for the night.
        ("NIGHT=1; SMART=10 8; NIGHT_LEVEL=9; NIGHT_PHOTO_LEVEL=7", "10", "6"),
        ("NIGHT=1; SMART=5 5; NIGHT_LEVEL=9; NIGHT_PHOTO_LEVEL=3", "5", "3"),
        ("NIGHT=1; SMART=15 12; NIGHT_LEVEL=9; NIGHT_PHOTO_LEVEL=7", "15", "7"),
    ],
)
def test_the_night_has_its_own_brightness(
    tmp_path: Path, settings: str, awake: str, photos: str
) -> None:
    smart = re.search(r"SMART=(\d+ \d+); ", settings)
    settings = re.sub(r"SMART=\d+ \d+; ", "", settings)
    if smart:
        settings += f"; SMART_DIM=1; levels() {{ echo {smart[1]}; }}"
    got = _levels(tmp_path, "15", settings, "awake photos")
    assert got == [f"awake awake {awake} 0 no", f"photos photos {photos} 0 no"]


@pytest.mark.parametrize("hour", ["day", "night"])
@pytest.mark.parametrize("screen", ["photos", "dim"])
def test_every_idle_brightness_is_what_it_says_under_every_maximum(
    tmp_path: Path, hour: str, screen: str
) -> None:
    """For each maximum and each percentage: that share of the full backlight, to the nearest level,
    never off and never above the maximum."""
    maximum = {
        "photos": "NIGHT_PHOTO_LEVEL" if hour == "night" else "PHOTO_LEVEL",
        "dim": "DIM_LEVEL",
    }
    by_day = "$PHOTO_LEVEL" if (hour, screen) == ("night", "photos") else "$top"
    script = (
        f"{_display_manager(tmp_path, '15', 'night_photos', 'hour_level')}\n{SETTINGS}\n"
        f"night={int(hour == 'night')}; MIN_LEVEL=1; touch $STATE_DIR/dimmed\n"
        "for top in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do\n"
        f"    {maximum[screen]}=$top; by_day={by_day}\n"
        "    for share in 1 3 4 7 13 20 33 40 50 53 67 80 93 96 97 99; do\n"
        f"        hour_level {screen} $by_day\n"
        "    done\n"
        "done"
    )
    shares = (1, 3, 4, 7, 13, 20, 33, 40, 50, 53, 67, 80, 93, 96, 97, 99)
    want = [max(1, min(top, int(n * 15 / 100 + 0.5))) for top in range(1, 16) for n in shares]
    assert [int(line) for line in _sh(script).split()] == want


def test_the_night_brightness_stays_within_what_the_backlight_has() -> None:
    script = (
        f"NIGHT_LEVEL=0; NIGHT_PHOTO_LEVEL=99\n{SETTINGS}\necho $NIGHT_LEVEL $NIGHT_PHOTO_LEVEL"
    )
    assert _sh(script) == "1 15\n"  # never off: someone is there


@pytest.mark.parametrize(
    ("settings", "mark", "written"),
    [
        ("", False, "7"),  # as before
        ("", True, "7"),  # a mark nothing made is not looked at
        ("IDLE_BRIGHTNESS=20", True, "2"),  # 3, as much lower as 7 is than 12
        ("IDLE_BRIGHTNESS=20", False, "7"),
        ("MOTION_SHOWS=screensaver; NIGHT=1", False, "4"),
    ],
)
def test_smart_dimming_keeps_a_dimmed_or_night_screensaver_low(
    tmp_path: Path, settings: str, mark: bool, written: str
) -> None:
    """One pass of the smart-dim loop over a photo screensaver it wants at level 7."""
    script = (
        f"SCREENSAVER=1\n{settings}\n{SETTINGS}\n"
        f"{_display_manager(tmp_path, '15', 'night_photos', 'hour_level', 'ambient_loop')}\n"
        f"{settings}\n"
        'is_night() { [ "$NIGHT" = 1 ]; }\ntake_hour\n'
        'python3() { echo "9 7 dusk 2 lights"; }\n'
        "sleep() { exit 0; }\n"
        'echo photos > "$STATE_DIR/state"\necho 12 > "$BL/brightness"\n'
        + ('touch "$STATE_DIR/dimmed"\n' if mark else "")
        + "AMBIENT_SECS=60\nambient_loop"
    )
    _sh(script)
    assert (tmp_path / "backlight" / "brightness").read_text() == written + "\n"
    assert (tmp_path / "state" / "levels").read_text() == "9 7\n"  # the levels themselves stay


@pytest.mark.parametrize(
    ("state", "written"), [("awake", "9"), ("photos", "7"), ("dim", "12"), ("asleep", "12")]
)
def test_smart_dimming_leaves_a_dimmed_or_dark_screen_alone(
    tmp_path: Path, state: str, written: str
) -> None:
    _sh(
        f"SCREENSAVER=1\n{SETTINGS}\n"
        f"{_display_manager(tmp_path, '15', 'night_photos', 'hour_level', 'ambient_loop')}\n"
        'python3() { echo "9 7 dusk 2 lights"; }\n'
        "sleep() { exit 0; }\n"
        f'echo {state} > "$STATE_DIR/state"\necho 12 > "$BL/brightness"\n'
        "AMBIENT_SECS=60\nambient_loop"
    )
    assert (tmp_path / "backlight" / "brightness").read_text().strip() == written


# ---------- Home Assistant: two numbers and a select on the panel's device ----------
def _config(k: Any, component: str, key: str) -> dict[str, Any]:
    topic = f"homeassistant/{component}/{NODE}/{key}/config"
    payloads = [p for t, p, _ in k.c.published if t == topic]
    assert len(payloads) == 1, topic
    config: dict[str, Any] = json.loads(payloads[0])
    return config


@pytest.mark.parametrize("env", [{}, {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"}])
def test_the_settings_are_offered_on_the_panels_device(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    env: dict[str, str],
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, env)
    k.publish_discovery()
    number = _config(k, "number", "idle_brightness")
    assert (number["name"], number["icon"]) == ("Idle brightness", "mdi:brightness-4")
    assert (number["min"], number["max"], number["step"], number["mode"]) == (0, 100, 1, "slider")
    assert number["unit_of_measurement"] == "%"
    select = _config(k, "select", "motion_shows")
    assert (select["name"], select["icon"]) == ("Motion shows", "mdi:walk")
    assert select["options"] == ["nothing", "kiosk", "screensaver", "screensaver_then_kiosk"]
    strength = _config(k, "number", "motion_stay_score")
    assert (strength["name"], strength["icon"]) == ("Kiosk motion strength", "mdi:motion-sensor")
    assert (strength["min"], strength["max"], strength["step"]) == (15, 100, 1)
    assert strength["mode"] == "slider"
    assert "unit_of_measurement" not in strength  # the faceplate's score has no unit
    for config, key in (
        (number, "idle_brightness"),
        (select, "motion_shows"),
        (strength, "motion_stay_score"),
    ):
        assert config["state_topic"] == f"{k.base}/{key}"
        assert config["command_topic"] == f"{k.base}/{key}/set"
        assert config["entity_category"] == "config"


def _set(k: Any, key: str, payload: str) -> None:
    k._on_message(
        None, None, types.SimpleNamespace(topic=f"{k.base}/{key}/set", payload=payload.encode())
    )


def test_home_assistant_sets_them_as_overrides(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    restart = ["systemctl", "restart", "ha-kiosk-display"]
    _set(k, "idle_brightness", "20")
    _set(k, "motion_shows", "screensaver_then_kiosk")
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == {
        "IDLE_BRIGHTNESS": "20",
        "MOTION_SHOWS": "screensaver_then_kiosk",
    }
    assert mqtt_mod.restarts == [restart] * 2
    _set(k, "idle_brightness", "20.0")  # the same value: nothing to apply
    _set(k, "motion_shows", "Kiosk")  # not an option
    _set(k, "motion_shows", "")
    _set(k, "idle_brightness", "bright")  # logged, nothing written
    assert mqtt_mod.restarts == [restart] * 2
    for payload, written in (("250", "100"), ("-3", "0"), ("12.6", "12")):
        _set(k, "idle_brightness", payload)
        assert mqtt_mod.read_env(mqtt_mod.OVERRIDES)["IDLE_BRIGHTNESS"] == written


def test_home_assistant_sets_the_motion_strength_within_its_range(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    _set(k, "motion_stay_score", "45")
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == {"MOTION_STAY_SCORE": "45"}
    _set(k, "motion_stay_score", "45.0")  # the same value: nothing to apply
    _set(k, "motion_stay_score", "strong")  # logged, nothing written
    _set(k, "motion_stay_score", "")
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == {"MOTION_STAY_SCORE": "45"}
    for payload, written in (
        ("14", "15"),
        ("16", "16"),
        ("0", "15"),
        ("-20", "15"),
        ("99", "99"),
        ("101", "100"),
        ("1e9", "100"),
        ("72.9", "72"),
    ):
        _set(k, "motion_stay_score", payload)
        assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == {"MOTION_STAY_SCORE": written}
    # The display service is left running: a restart shows the kiosk UI for IDLE_DIM_SECS first,
    # and it reads the strength from overrides.env whenever it judges a movement.
    assert mqtt_mod.restarts == []
    # the file as the display manager's stay_score reads it
    script = (
        f"MOTION_STAY_SCORE=60\n{SETTINGS}\nOVERRIDES={mqtt_mod.OVERRIDES}\n"
        'stay_score; echo "$stay"'
    )
    assert _sh(script) == "72\n"
    restart = ["systemctl", "restart", "ha-kiosk-display"]
    _set(k, "idle_brightness", "20")  # the other settings still restart it
    assert mqtt_mod.restarts == [restart]
    assert _sh(script) == "72\n"  # one line among others
    # and so does the strength when it clears unsafe lines out of the file: the display service
    # has to stop using those
    with Path(mqtt_mod.OVERRIDES).open("a", encoding="utf-8") as overrides:
        overrides.write("EVIL=$(touch pwned)\n")
    _set(k, "motion_stay_score", "73")
    assert mqtt_mod.restarts == [restart] * 2
    assert "EVIL" not in Path(mqtt_mod.OVERRIDES).read_text(encoding="utf-8")


def test_their_state_follows_the_settings(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})

    def shown() -> tuple[str, str, str]:
        k._poll_settings(k._poll_display())
        return k.last["idle_brightness"], k.last["motion_shows"], k.last["motion_stay_score"]

    assert shown() == ("100", "kiosk", "60")  # nothing configured: as it always was
    set_override(mqtt_mod, "IDLE_BRIGHTNESS", "0")
    set_override(mqtt_mod, "MOTION_SHOWS", "screensaver")
    set_override(mqtt_mod, "MOTION_STAY_SCORE", "35")
    assert shown() == ("0", "screensaver", "35")
    set_override(mqtt_mod, "MOTION_STAY_SCORE", "5")  # written by hand: read as the least
    assert shown() == ("0", "screensaver", "15")
    # written by hand: the display manager's reading
    set_override(mqtt_mod, "MOTION_SHOWS", "sideways")
    assert shown() == ("0", "kiosk", "15")


def test_their_state_is_kiosk_env_with_the_overrides_on_top(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What is set in kiosk.env shows without any override, in kiosk-only mode too; a value set
    from Home Assistant then wins, key by key."""
    kiosk_env = tmp_path / "kiosk.env"
    kiosk_env.write_text(
        'IDLE_BRIGHTNESS="30"\nMOTION_SHOWS="screensaver"\nMOTION_STAY_SCORE="40"\n'
    )
    read_env = mqtt_mod.read_env
    monkeypatch.setattr(
        mqtt_mod,
        "read_env",
        lambda path: read_env(str(kiosk_env) if path == "/etc/ha-kiosk/kiosk.env" else path),
    )
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"})
    k._poll_settings(k._poll_display())
    shown = (k.last["idle_brightness"], k.last["motion_shows"], k.last["motion_stay_score"])
    assert shown == ("30", "screensaver", "40")
    set_override(mqtt_mod, "IDLE_BRIGHTNESS", "0")
    k._poll_settings(k._poll_display())
    shown = (k.last["idle_brightness"], k.last["motion_shows"], k.last["motion_stay_score"])
    assert shown == ("0", "screensaver", "40")


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "0",
        "7",
        "08",
        "00050",
        "000050",  # six characters are no number here, whatever their value
        "0000050",
        "100",
        "101",
        "250",
        "99999",
        "100000",
        "1e2",
        "-5",
        "5 ",
        "x",
    ],
)
def test_the_numbers_shown_are_the_ones_the_display_manager_uses(
    mqtt_mod: types.ModuleType,  # noqa: F811
    raw: str,
) -> None:
    """Idle brightness and Kiosk motion strength show the setting as the script reads it, also
    where kiosk.env holds something that is not a number or is out of range."""
    script = (
        f'IDLE_BRIGHTNESS="$1"; MOTION_STAY_SCORE="$1"\n{SETTINGS}\n'
        'echo "$IDLE_BRIGHTNESS $MOTION_STAY_SCORE"'
    )
    done = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script, "sh", raw], capture_output=True, text=True, check=True
    )
    idle, score = (mqtt_mod.SETTING_BY_KEY[key] for key in ("idle_brightness", "motion_stay_score"))
    cfg = {"IDLE_BRIGHTNESS": raw, "MOTION_STAY_SCORE": raw}
    shown = f"{mqtt_mod.setting_state(idle, cfg)} {mqtt_mod.setting_state(score, cfg)}"
    assert shown == done.stdout.strip()
    assert mqtt_mod.setting_state(idle, {}) == "100"
    assert mqtt_mod.setting_state(score, {}) == "60"


# ---------- fewer processes in every pass of the idle loop ----------
READERS = """old_motion_signal() { cat "$SHADOW/motion" 2>/dev/null || echo 0; }
old_presence_signal() { cat "$SHADOW/presence" 2>/dev/null || echo 0; }
old_wake_signal() { cat "$STATE_DIR/wake" 2>/dev/null || echo 0; }
old_brilliant_screen_on() {
    [ "$(cat "$SHADOW/blank" 2>/dev/null)" != 1 ] && [ "$(cat "$SHADOW/brightness" 2>/dev/null || echo 0)" -gt 0 ] &&
        [ "$(cat "$SHADOW/bl_power" 2>/dev/null || echo 0)" = 0 ]
}"""
READERS = "\n".join(
    [
        _shell_function("ha-kiosk-display.sh", "read_file"),
        *(
            line
            for line in DISPLAY.splitlines()
            if line.startswith(("motion_signal()", "presence_signal()", "wake_signal()"))
        ),
        _shell_function("ha-kiosk-display.sh", "brilliant_screen_on"),
    ]
)


def _builtins_only(tmp_path: Path, script: str, *arguments: str) -> str:
    """Runs ``script`` where no program can be found: whatever it does, the shell does itself."""
    nothing = tmp_path / "no-programs"
    nothing.mkdir(exist_ok=True)
    done = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script, "sh", *arguments],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": str(nothing)},
    )
    assert done.stderr == ""
    return done.stdout


@pytest.mark.parametrize(
    ("content", "read_as"),
    [
        (b"1800000000123\n", "1800000000123"),  # the wake file: one line
        (b"1800000000123", "1800000000123"),  # the motion file: no line end (`read` fails on it)
        (b"5000 5 77 80 41 -", "5000 5 77 80 41 -"),  # the presence file
        (b" 5000  5 \t77 \n", " 5000  5 \t77 "),
        (b"", ""),  # there, and empty: not the default
        (b"\n", ""),
        (b"\n\n", ""),
        (b"1 on switch.night\n\n\n", "1 on switch.night"),
        (b"1 on\n2 on switch.night\n", "1 on\n2 on switch.night"),  # more than a line: all of it
        (b"\n1\n", "\n1"),
        (b"a\\tb\\\n", "a\\tb\\"),
        (b"* ?\n", "* ?"),
        (None, "0"),  # no such file: the default
    ],
)
def test_the_small_files_are_read_whole_and_without_a_program(
    tmp_path: Path, content: bytes | None, read_as: str
) -> None:
    for name in ("motion", "presence", "wake"):
        if content is not None:
            (tmp_path / name).write_bytes(content)
    setup = f"SHADOW={tmp_path}; STATE_DIR={tmp_path}\n{READERS}\n"
    for name in ("motion", "presence", "wake"):
        assert _builtins_only(tmp_path, f'{setup}{name}_signal; printf %s "$got"') == read_as
    # the default is the caller's: the night file's and the blank file's is nothing
    script = f'{setup}read_file "$1" ""; printf "[%s]" "$got"'
    assert _builtins_only(tmp_path, script, str(tmp_path / "wake")) == (
        "[]" if content is None else f"[{read_as}]"
    )


@pytest.mark.parametrize(
    ("blank", "brightness", "power", "on"),
    [
        ("0", "255", "0", True),
        (None, "1", None, True),  # a file that is not there says nothing against it
        ("", "4", "0", True),
        ("1", "255", "0", False),  # blanked
        ("0", "0", "0", False),
        ("0", None, "0", False),
        ("0", "255", "4", False),  # the backlight's power is off
        ("0", "255", "", False),
        ("0", "x", "0", False),
    ],
)
def test_when_brilliants_own_screen_counts_as_on(
    tmp_path: Path, blank: str | None, brightness: str | None, power: str | None, on: bool
) -> None:
    for name, value in (("blank", blank), ("brightness", brightness), ("bl_power", power)):
        if value is not None:
            (tmp_path / name).write_text(value + "\n")
    script = f"SHADOW='{tmp_path}'\n{READERS}\nbrilliant_screen_on 2>/dev/null && echo on || :"
    assert _builtins_only(tmp_path, script) == ("on\n" if on else "")


OWN = 60  # what the service started with: a file that names no strength changes nothing
STRENGTH_FILES: list[tuple[bytes, int]] = [
    (b'MOTION_STAY_SCORE="45"\n', 45),
    (b"MOTION_STAY_SCORE=45", 45),  # no quotes, no line end
    (b'IDLE_BRIGHTNESS="20"\nMOTION_STAY_SCORE="45"\nMOTION_SHOWS="kiosk"\n', 45),
    (b'MOTION_STAY_SCORE="45"\nMOTION_STAY_SCORE="70"\n', 70),  # the last one counts
    (b'MOTION_STAY_SCORE="45"\nMOTION_STAY_SCORE="strong"\n', 45),  # that is a number
    (b'MOTION_STAY_SCORE="45"\nMOTION_STAY_SCORE=""\n', 45),
    (b"MOTION_STAY_SCORE='45'\n", OWN),  # the kiosk writes double quotes
    (b'MOTION_STAY_SCORE="45"\r\n', OWN),
    (b' MOTION_STAY_SCORE="45"\n', OWN),
    (b'export MOTION_STAY_SCORE="45"\n', OWN),
    (b'MOTION_STAY_SCORE_2="45"\n', OWN),
    (b'MOTION_STAY_SCORE = "45"\n', OWN),
    (b'MOTION_STAY_SCORE="-45"\n', OWN),
    (b'MOTION_STAY_SCORE="45.0"\n', OWN),
    (b'MOTION_STAY_SCORE="*"\n', OWN),
    (b'MOTION_STAY_SCORE="0"\n', 15),  # at rest the sensor says up to 12
    (b'MOTION_STAY_SCORE="08"\n', 15),
    (b'MOTION_STAY_SCORE="00045"\n', 45),
    (b'MOTION_STAY_SCORE="000045"\n', OWN),  # six digits: no number here
    (b'MOTION_STAY_SCORE="101"\n', 100),
    (b"", OWN),
]


def test_the_strength_in_the_overrides(tmp_path: Path) -> None:
    for n, (content, _) in enumerate(STRENGTH_FILES):
        (tmp_path / f"{n}.env").write_bytes(content)
    script = (
        f"MOTION_STAY_SCORE={OWN}\n{SETTINGS}\nn=0\n"
        f"while [ $n -le {len(STRENGTH_FILES)} ]; do\n"  # the last one is no file at all
        f"    OVERRIDES='{tmp_path}'/$n.env; stay_score; echo $stay; n=$((n + 1))\n"
        "done"
    )
    answers = [int(line) for line in _sh(script).splitlines()]
    assert answers == [*(strength for _, strength in STRENGTH_FILES), OWN]


def test_a_new_strength_is_read_without_a_restart_and_without_a_process(tmp_path: Path) -> None:
    """Home Assistant's "Kiosk motion strength" is written to overrides.env and the display
    service is not restarted for it. Every look reads the file itself, so the value is the
    file's at once: also one written in the same second as the last, or with an older date
    than the last (the panel's clock was set back)."""
    env = tmp_path / "overrides.env"
    script = (
        f"MOTION_STAY_SCORE=60\n{SETTINGS}\nOVERRIDES='{env}'\n"
        'look() { stay_score; echo "$stay"; }\n'
        "look\n"  # no file yet: what the service started with
        'write() { echo "MOTION_STAY_SCORE=\\"$1\\"" > "$OVERRIDES.tmp"; mv "$OVERRIDES.tmp" "$OVERRIDES"; }\n'
        "write 45; look; look; look\n"  # nothing changed between the looks
        "write 30; look\n"  # within the same second
        'write 80; touch -t 200001010000 "$OVERRIDES"; look\n'  # older than the last one read
        'echo \'IDLE_BRIGHTNESS="20"\' >> "$OVERRIDES"; look\n'  # another setting: the same strength
        'rm "$OVERRIDES"; look'
    )
    assert _sh(script).split() == ["60", "45", "45", "45", "30", "80", "80", "60"]
    # no program at all is needed for a look: it is taken once a second for hours
    env.write_text('MOTION_STAY_SCORE="33"\n')
    script = 'MOTION_STAY_SCORE=60; OVERRIDES="$1"\n'
    script += _shell_function("ha-kiosk-display.sh", "stay_score") + '\nstay_score; echo "$stay"'
    assert _builtins_only(tmp_path, script, str(env)) == "33\n"


def _by_entity(tmp_path: Path, shows: str, word: str, waits: list[str]) -> list[str]:
    """As _display, with the night from an entity whose ``word`` the bridge wrote as the screen
    went idle (1300), and by the clock day. Each request for the time is noted in "dates"."""
    (tmp_path / "night").write_text(f"1300 {word} switch.night\n")
    night = "\n".join(
        _shell_function("ha-kiosk-display.sh", name) for name in ("night_entity", "is_night")
    )
    script = (
        "SCREENSAVER=1; MOTION_WAKE=day; MOTION_ENDS_SCREENSAVER=0\n"
        f"MOTION_SHOWS={shows}\n{SETTINGS}\n{STUBS}\n{SIGNALS}\n{FUNCTIONS}\n"
        "NIGHT_SOURCE=entity; NIGHT_ENTITY=switch.night; NIGHT_ENTITY_STALE=120\n"
        f"SLEEP_FROM=2100; SLEEP_TO=0630\n{night}\n"
        'date() { echo "$CLOCK $1" >> "$D/dates"; case "$1" in +%s) echo "$CLOCK" ;; *) echo 1200 ;; esac; }\n'
        f"{LOOP}"
    )
    plan = tmp_path / "waits"
    plan.write_text("".join(f"{wait}\n" for wait in waits))
    done = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script, "sh", str(tmp_path), str(plan)],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert done.stderr == ""
    return done.stdout.splitlines()


def test_a_pass_with_the_screensaver_staged_takes_the_time_once(tmp_path: Path) -> None:
    """Every `date` is a process, and there is a pass every second or two for hours. While Home
    Assistant's word is fresh the clock's hour (date +%H%M) is not asked for at all."""
    # the hold runs out; 20 quiet passes (the hour is looked at on the 15th); someone moves for
    # 4 s, weakly; quiet again
    weak = _movement([20, 22, 25, 21], step=1)
    waits = [*IDLE, *_quiet(20), *weak, *_quiet(5)]
    assert _by_entity(tmp_path, "screensaver_then_kiosk", "off", waits) == [
        "0 awake",
        "300 photos listed",
        "300 photos",
    ]
    asked: dict[int, list[str]] = {}
    for line in (tmp_path / "dates").read_text().splitlines():
        at, what = line.split()
        asked.setdefault(int(at), []).append(what)
    passes = {at: what for at, what in asked.items() if at > 1300}  # 1300: the screen went idle
    assert len(passes) == len(waits) - 1
    assert all(what == ["+%s"] for what in passes.values())
    assert max(passes) - 1300 < 120  # Home Assistant's word was fresh throughout


def test_the_time_of_a_pass_is_not_kept_beyond_it(tmp_path: Path) -> None:
    """The bridge's last word was "night". Three minutes after a touch it is too old and the clock
    says day: with the time of the last idle pass it would still look fresh, and the screen would
    go dark in the middle of the day."""
    waits = [*IDLE, *_quiet(2), "touch - -", *IDLE, *_quiet(1)]
    assert _by_entity(tmp_path, "screensaver", "on", waits) == [
        "0 awake",
        "300 asleep",
        "304 touch",
        "304 awake",
        "484 photos listed",
        "484 photos",
    ]


@pytest.mark.parametrize(
    ("backlight", "saver"), [("15", "kiosk -"), ("1023", "screensaver_then_kiosk photos")]
)
def test_photos_then_controls_is_for_the_second_generation(
    tmp_path: Path, backlight: str, saver: str
) -> None:
    (tmp_path / "max_brightness").write_text(f"{backlight}\n")
    settings = SETTINGS.replace("/sys/class/backlight/backlight_lcd", str(tmp_path))
    script = (
        "SCREENSAVER=1; MOTION_SHOWS=screensaver_then_kiosk\n"
        f"{settings}\nis_night() {{ return 1; }}\ntake_hour\n"
    )
    assert _sh(script + 'echo "$MOTION_SHOWS ${SAVER:--}"') == f"{saver}\n"


def test_the_photos_wait_behind_a_dark_screen_that_movement_lights_with_them(
    tmp_path: Path,
) -> None:
    """The native UI puts them up while $STATE_DIR/cover is there and the state is asleep. It is
    there before the state says so, and gone before a tap or a wake request lights the screen."""
    function = _shell_function("ha-kiosk-display.sh", "set_state")
    script = (
        f'STATE_DIR="{tmp_path}"; BL="{tmp_path}"; LIT=1; STAGED=1; SCREENSAVER=1; DIM_LEVEL=4\n'
        'SAVER=$1\nlevels() { echo "15 12"; }\nidle_level() { echo "$2"; }\nset_gpu() { :; }\n'
        'raw_level() { echo "$1"; }\n'
        "set_gov() { :; }\n"
        f"{function}\n"
        'shift; for to in "$@"; do set_state "$to" >/dev/null 2>&1\n'
        'echo "$to $([ -s "$STATE_DIR/cover" ] && echo covered)"; done'
    )
    out = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script, "sh", "photos", "awake", "photos", "asleep", "photos", "awake"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    # lit by movement, the photos stay up: the cover may go only when the controls come
    assert out == ["awake ", "photos ", "asleep covered", "photos covered", "awake "]
    for saver in ("", "dim"):
        out = subprocess.run(  # noqa: S603
            ["/bin/sh", "-c", script, "sh", saver, "asleep"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
        assert out == ["asleep "]
    cover, state = function.index("$STATE_DIR/cover"), function.index("$STATE_DIR/state")
    assert cover < state


def test_the_bridge_can_end_the_wait_for_a_touch(tmp_path: Path) -> None:
    """It sends SIGALRM to the process named in $STATE_DIR/waiting, which has to be `timeout`."""
    (tmp_path / "timeout").write_text("#!/bin/sh\nexec sleep 20\n")  # not on every dev machine
    (tmp_path / "timeout").chmod(0o755)
    script = (
        f'STATE_DIR="{tmp_path}"; TOUCH=/dev/null; touch_said=\n'
        f"{_shell_function('ha-kiosk-display.sh', 'touched_within')}\n"
        '(sleep 0.3; kill -ALRM "$(cat "$STATE_DIR/waiting")") &\n'
        "touched_within 20 && echo touched || echo no touch\n"
    )
    out = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
    ).stdout
    assert out == "no touch\n"
