"""Motion: the Motion sensor follows the faceplate's movement_detected, and the bridge holds the
faceplate's motion score on.

The kiosk scripts have hyphens in their names and import paho (not installed here), so the pure
function under test is cut out of the source and run on its own (as the other kiosk tests do).
"""

from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import itertools
import os
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from tests.test_kiosk_idle_display import WALK_IN, _movement, _readings

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, *functions: str) -> dict[str, Any]:
    src = (ROOT / "kiosk" / name).read_text(encoding="utf-8")
    tree = ast.parse(src)
    keep = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in functions]
    assert {n.name for n in keep} == set(functions)
    scope: dict[str, Any] = {}
    exec(compile(ast.Module(keep, []), name, "exec"), scope)  # noqa: S102
    return scope


motion_window = _load("ha-kiosk-mqtt.py", "motion_window")["motion_window"]


def test_detection_opens_the_clear_window() -> None:
    until, detected = motion_window("1", 1000.0, 0.0, 60)
    assert detected is True
    assert until == 1060.0


def test_still_holds_the_existing_window() -> None:
    until, detected = motion_window("0", 1000.0, 1050.0, 60)
    assert detected is False
    assert until == 1050.0


def test_absent_or_non_one_values_are_not_motion() -> None:
    for value in (None, "", "0", "2"):
        until, detected = motion_window(value, 5.0, 9.0, 60)
        assert detected is False
        assert until == 9.0


# ---------- the faceplate's motion detector (ha-kiosk-bridge) ----------
# faceplate_peripheral as read from an i350 on Brilliant OS v26.12.02.1 whose "motion turns the
# display on" setting is off: every detector switch is "0" and movement_detected never changes.
DETECTION_OFF = {
    "enable_screen_motion_detection": "0",
    "enable_light_motion_detection": "0",
    "enable_pir_motion_score": "0",
    "movement_detected": "0",
    "pir_motion_score": "0",
}
HELD_ON = {**DETECTION_OFF, "enable_pir_motion_score": "1"}
# The same panel with Brilliant's setting on (the state the i.MX6 notes describe): Brilliant's
# own logic holds the screen detector on.
BRILLIANT_SCREEN = {**DETECTION_OFF, "enable_screen_motion_detection": "1"}
BRILLIANT_LIGHT = {**DETECTION_OFF, "enable_light_motion_detection": "1"}
# Brilliant clears enable_pir_motion_score this long after the last write (measured on the i350).
BRILLIANT_CLEARS_AFTER = 300


def _load_names(name: str, *names: str) -> dict[str, Any]:
    """Functions, classes and constants of a kiosk script, cut out by name."""
    src = (ROOT / "kiosk" / name).read_text(encoding="utf-8")

    def wanted(node: ast.stmt) -> bool:
        if isinstance(node, ast.Assign):
            return any(isinstance(t, ast.Name) and t.id in names for t in node.targets)
        return isinstance(node, ast.FunctionDef | ast.ClassDef) and node.name in names

    keep = [node for node in ast.parse(src).body if wanted(node)]
    scope: dict[str, Any] = {}
    exec(compile(ast.Module(keep, []), name, "exec"), scope)  # noqa: S102
    assert set(names) <= set(scope)
    return scope


_bridge = _load_names(
    "ha-kiosk-bridge.py",
    "MOTION_OWNED_BY_BRILLIANT",
    "MOTION_KEEPALIVE",
    "MOTION_RENEW_SECS",
    "MOTION_RETRY_SECS",
    "MOTION_KEEPALIVE_NOT_ON_SOC",
    "motion_keepalive_wanted",
    "motion_keepalive_supported",
    "MotionDetection",
)
motion_keepalive_wanted = _bridge["motion_keepalive_wanted"]
motion_keepalive_supported = _bridge["motion_keepalive_supported"]
MotionDetection = _bridge["MotionDetection"]


# hardware_peripheral.soc: SoC in Brilliant's thrift_types.hardware (UNKNOWN 0, IMX6 1, I350 2).
I350 = {"soc": "2"}
IMX6 = {"soc": "1"}


class _Faceplate:
    """Records what MotionDetection writes and says."""

    def __init__(
        self, error: Exception | None = None, hardware: dict[str, str] | Exception = I350
    ) -> None:
        self.writes: list[dict[str, str]] = []
        self.lines: list[str] = []
        self.error = error
        self.hardware = hardware
        self.hardware_reads = 0
        self.detection = MotionDetection(self.write, self.read_hardware, self.log)

    def read_hardware(self) -> dict[str, str]:
        self.hardware_reads += 1
        if isinstance(self.hardware, Exception):
            raise self.hardware
        return self.hardware

    def write(self, values: dict[str, str]) -> None:
        if self.error:
            raise self.error
        self.writes.append(values)

    def log(self, line: str, flush: bool = False) -> None:
        self.lines.append(line)


def test_the_score_is_wanted_whether_brilliant_has_its_detection_on_or_off() -> None:
    """With Brilliant's own detection on, movement was reported without its strength."""
    for state in (DETECTION_OFF, HELD_ON, BRILLIANT_SCREEN, BRILLIANT_LIGHT):
        assert motion_keepalive_wanted(state) is True


def test_a_faceplate_without_the_switches_is_left_alone() -> None:
    assert motion_keepalive_wanted({}) is False
    assert motion_keepalive_wanted({"movement_detected": "0"}) is False
    for missing in DETECTION_OFF:
        if missing.startswith("enable_"):
            partial = {k: v for k, v in DETECTION_OFF.items() if k != missing}
            assert motion_keepalive_wanted(partial) is False
    assert motion_keepalive_wanted({**DETECTION_OFF, "enable_pir_motion_score": ""}) is False


def test_the_keepalive_is_for_the_generation_it_was_measured_on() -> None:
    assert motion_keepalive_supported(I350) is True
    assert motion_keepalive_supported({"soc": "3"}) is True  # a later generation
    assert motion_keepalive_supported(IMX6) is False
    # a panel that does not say what it is counts as an i.MX6
    for unknown in ({}, {"soc": ""}, {"soc": "0"}, {"cpu_temperature": "35"}):
        assert motion_keepalive_supported(unknown) is False


def test_an_imx6_panel_is_never_written_to() -> None:
    for hardware in (IMX6, {}, {"soc": "0"}):
        faceplate = _Faceplate(hardware=hardware)
        for second in range(0, 1000, 7):
            state = HELD_ON if second > 500 else DETECTION_OFF  # whoever set it, it is not ours
            assert faceplate.detection.check(state, float(second)) is False
        assert faceplate.writes == []
        assert faceplate.lines == []
        assert faceplate.hardware_reads == 1  # asked once, not with every reading


def test_the_panel_generation_is_asked_once() -> None:
    faceplate = _Faceplate()
    assert faceplate.detection.check(DETECTION_OFF, 100.0) is True
    for second in range(101, 1000):
        faceplate.detection.check(HELD_ON, float(second))
    assert faceplate.hardware_reads == 1


def test_an_unreadable_panel_generation_is_asked_again_after_a_minute() -> None:
    faceplate = _Faceplate(hardware=RuntimeError("get_peripheral: timed out (code 2)"))
    wrote = [faceplate.detection.check(DETECTION_OFF, float(second)) for second in range(120)]
    assert not any(wrote)
    assert faceplate.writes == []
    assert faceplate.hardware_reads == 2  # at 0 s and at 60 s
    assert len(faceplate.lines) == 1
    assert "timed out" in faceplate.lines[0]
    faceplate.hardware = I350
    assert faceplate.detection.check(DETECTION_OFF, 120.0) is True
    assert faceplate.writes == [{"enable_pir_motion_score": "1"}]


def test_detection_is_switched_on_and_renewed_before_brilliant_clears_it() -> None:
    faceplate = _Faceplate()
    assert faceplate.detection.check(DETECTION_OFF, 1000.0) is True
    assert faceplate.writes == [{"enable_pir_motion_score": "1"}]
    wrote_at = [1000.0]
    for second in range(1, 1200):  # the bridge reads the faceplate every second
        if faceplate.detection.check(HELD_ON, 1000.0 + second):
            wrote_at.append(1000.0 + second)
    gaps = [later - earlier for earlier, later in itertools.pairwise(wrote_at)]
    assert len(wrote_at) == 10
    assert max(gaps) == _bridge["MOTION_RENEW_SECS"]
    # one refused renewal and its retry still fit before Brilliant clears the switch
    assert _bridge["MOTION_RENEW_SECS"] + 2 * _bridge["MOTION_RETRY_SECS"] < BRILLIANT_CLEARS_AFTER
    assert all(write == {"enable_pir_motion_score": "1"} for write in faceplate.writes)
    assert len(faceplate.lines) == 1  # said once, not with every renewal
    assert "enable_pir_motion_score" in faceplate.lines[0]


def test_a_panel_without_the_switches_is_never_written_to() -> None:
    for state in ({}, {"movement_detected": "1"}, {"enable_pir_motion_score": "0"}):
        faceplate = _Faceplate()
        for second in range(0, 1000, 7):
            assert faceplate.detection.check(state, float(second)) is False
        assert faceplate.writes == []
        assert faceplate.lines == []


def test_a_switch_cleared_under_the_bridge_is_set_again_at_once() -> None:
    faceplate = _Faceplate()
    assert faceplate.detection.check(DETECTION_OFF, 0.0) is True
    assert faceplate.detection.check(HELD_ON, 1.0) is False
    # message_bus restarted: the switch is back at "0" long before the renewal was due
    assert faceplate.detection.check(DETECTION_OFF, 2.0) is True
    assert len(faceplate.writes) == 2
    assert len(faceplate.lines) == 1


def test_a_switch_that_does_not_stay_on_is_not_written_with_every_reading() -> None:
    """Brilliant undoes a write to its own two switches within seconds. Should it ever do that to
    this one (another release, another panel generation), the bridge must not answer with a
    write a second for as long as it runs."""
    for stays_on in (0, 2):  # never takes effect / undone two seconds later
        faceplate = _Faceplate()
        wrote_at: list[int] = []
        for second in range(600):
            on = bool(wrote_at) and second < wrote_at[-1] + stays_on
            if faceplate.detection.check(HELD_ON if on else DETECTION_OFF, float(second)):
                wrote_at.append(second)
        assert wrote_at[:2] == [0, max(1, stays_on)]  # set again at once, one time
        assert len(wrote_at) <= 2 * 600 // _bridge["MOTION_RETRY_SECS"] + 2
        assert len(faceplate.lines) == 1


def test_a_switch_left_on_by_an_earlier_bridge_is_renewed_at_once() -> None:
    faceplate = _Faceplate()  # a restarted bridge cannot know how old the switch is
    assert faceplate.detection.check(HELD_ON, 5000.0) is True
    assert faceplate.writes == [{"enable_pir_motion_score": "1"}]
    assert len(faceplate.lines) == 1
    assert faceplate.detection.check(HELD_ON, 5001.0) is False


def test_renewals_go_on_when_brilliants_own_detection_comes_on() -> None:
    faceplate = _Faceplate()
    assert faceplate.detection.check(DETECTION_OFF, 0.0) is True
    both = {**BRILLIANT_SCREEN, "enable_pir_motion_score": "1"}
    wrote = [second for second in range(1, 400) if faceplate.detection.check(both, float(second))]
    assert wrote == [120, 240, 360]
    assert all(write == {"enable_pir_motion_score": "1"} for write in faceplate.writes)
    assert len(faceplate.lines) == 1


def test_a_refused_write_is_retried_after_a_minute_and_reported_once() -> None:
    faceplate = _Faceplate(error=ValueError("not settable: enable_pir_motion_score"))
    wrote = [faceplate.detection.check(DETECTION_OFF, float(second)) for second in range(180)]
    assert not any(wrote)
    assert len(faceplate.lines) == 1
    assert "not settable" in faceplate.lines[0]
    faceplate.error = None
    assert faceplate.detection.check(DETECTION_OFF, 179.0) is False  # still waiting to retry
    assert faceplate.detection.check(DETECTION_OFF, 180.0) is True
    assert faceplate.writes == [{"enable_pir_motion_score": "1"}]
    assert len(faceplate.lines) == 2
    faceplate.error = ValueError("not settable: enable_pir_motion_score")
    assert faceplate.detection.check(DETECTION_OFF, 181.0) is False
    assert len(faceplate.lines) == 3  # it had worked in between: the same failure is news again
    faceplate.error = RuntimeError("set_variables_request: timed out (code 2)")
    assert faceplate.detection.check(DETECTION_OFF, 241.0) is False
    assert len(faceplate.lines) == 4  # and so is a different one


class _StopWatching(BaseException):
    """Ends watch_motion's endless loop from its sleep."""


class _PanelBus:
    """A fake brilliant_bus.Bus whose faceplate behaves like the real one: movement_detected
    follows the PIR only while a detector switch is on."""

    faceplate: dict[str, str]
    hardware: dict[str, str]
    pir_sees_someone = False
    sets: list[tuple[str, dict[str, str]]]

    def __init__(self, name: str = "") -> None:
        self.name = name

    def peripheral(self, name: str) -> Any:
        if name == "hardware_peripheral":
            hardware = type(self).hardware
            return SimpleNamespace(
                variables={k: SimpleNamespace(value=v, timestamp=1) for k, v in hardware.items()}
            )
        assert name == "faceplate_peripheral"
        state = dict(type(self).faceplate)
        on = any(v == "1" for k, v in state.items() if k.startswith("enable_"))
        state["movement_detected"] = "1" if on and type(self).pir_sees_someone else "0"
        return SimpleNamespace(
            variables={k: SimpleNamespace(value=v, timestamp=1) for k, v in state.items()}
        )

    def set(self, peripheral: str, values: dict[str, str]) -> None:
        type(self).sets.append((peripheral, values))
        type(self).faceplate.update(values)

    def close(self) -> None:
        pass


def _watch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    faceplate: dict[str, str],
    polls: int,
    hardware: dict[str, str] = I350,
    clock: Any = None,
    clocks: dict[str, Any] | None = None,
) -> tuple[list[tuple[str, dict[str, str]]], Path]:
    """Runs the bridge's watch_motion for ``polls`` readings of a fake faceplate.

    ``clock(seconds)`` is called with the length of every sleep, and ``clocks`` replaces the
    bridge's ``time`` and ``monotonic``, for a test that runs its own clocks.
    """
    _PanelBus.faceplate, _PanelBus.hardware, _PanelBus.sets = dict(faceplate), hardware, []
    stub = ModuleType("brilliant_bus")
    stub.Bus = _PanelBus  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "brilliant_bus", stub)
    monkeypatch.setattr(sys, "path", sys.path[:])
    loader = importlib.machinery.SourceFileLoader(
        "ha_kiosk_bridge_motion", str(ROOT / "kiosk" / "ha-kiosk-bridge.py")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec
    bridge = importlib.util.module_from_spec(spec)
    loader.exec_module(bridge)
    motion_file = tmp_path / "shadow" / "motion"
    monkeypatch.setattr(bridge, "MOTION_FILE", str(motion_file))
    left = [polls]

    def sleep(seconds: float) -> None:
        if clock:
            clock(seconds)
        left[0] -= 1
        if left[0] <= 0:
            raise _StopWatching

    # The bridge's own reference only: bridge.time is the time module of every thread.
    own = {"time": bridge.time.time, "monotonic": bridge.time.monotonic, **(clocks or {})}
    monkeypatch.setattr(bridge, "time", SimpleNamespace(sleep=sleep, **own))
    monkeypatch.setattr(bridge, "MOVED", SimpleNamespace(wait=sleep, clear=lambda: None))
    monkeypatch.setattr(bridge, "DISPLAY_DIR", str(tmp_path / "display"))
    monkeypatch.setattr(bridge, "PROC", str(tmp_path / "proc"))
    monkeypatch.setattr(bridge.common, "read_settings", lambda: {})
    with pytest.raises(_StopWatching):
        bridge.watch_motion()
    return _PanelBus.sets, motion_file


def test_the_bridge_gets_motion_from_a_panel_whose_brilliant_detection_is_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(_PanelBus, "pir_sees_someone", True)
    sets, motion_file = _watch(monkeypatch, tmp_path, DETECTION_OFF, polls=3)
    assert sets == [("faceplate_peripheral", {"enable_pir_motion_score": "1"})]
    assert motion_file.read_text().isdigit()  # what ha-kiosk-display.sh wakes on


def test_the_bridge_asks_for_the_strength_where_brilliant_detects_motion_itself(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(_PanelBus, "pir_sees_someone", True)
    sets, motion_file = _watch(monkeypatch, tmp_path, BRILLIANT_SCREEN, polls=3)
    assert sets == [("faceplate_peripheral", {"enable_pir_motion_score": "1"})]
    assert motion_file.read_text().isdigit()


def test_no_motion_no_wake_signal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(_PanelBus, "pir_sees_someone", False)
    sets, motion_file = _watch(monkeypatch, tmp_path, DETECTION_OFF, polls=3)
    assert sets == [("faceplate_peripheral", {"enable_pir_motion_score": "1"})]
    assert not motion_file.exists()


def test_the_bridge_leaves_an_imx6_panel_as_it_was(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(_PanelBus, "pir_sees_someone", True)
    # Brilliant's detection off: no motion there before, none now, and nothing is written
    sets, motion_file = _watch(monkeypatch, tmp_path, DETECTION_OFF, polls=5, hardware=IMX6)
    assert sets == []
    assert not motion_file.exists()
    # Brilliant's detection on: motion wakes the screen as before
    sets, motion_file = _watch(monkeypatch, tmp_path, BRILLIANT_SCREEN, polls=3, hardware=IMX6)
    assert sets == []
    assert motion_file.read_text().isdigit()


def test_the_keepalive_does_not_follow_the_wall_clock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A refused write is retried a minute later even if the panel's clock was set back by a
    day in between (a time sync): on the wall clock the retry would be a day away."""
    elapsed = [0.0]
    refused = [True]

    def clock(slept: float) -> None:
        elapsed[0] += slept

    def set_once_refused(self: _PanelBus, peripheral: str, values: dict[str, str]) -> None:
        type(self).sets.append((peripheral, values))
        if refused[0]:
            refused[0] = False
            raise RuntimeError("set_variables_request: timed out (code 2)")
        type(self).faceplate.update(values)

    monkeypatch.setattr(_PanelBus, "set", set_once_refused)
    monkeypatch.setattr(_PanelBus, "pir_sees_someone", False)
    clocks = {
        "monotonic": lambda: 5000.0 + elapsed[0],
        # the wall clock: set back by a day right after the first reading
        "time": lambda: 1.8e9 + elapsed[0] - (86400 if elapsed[0] else 0),
    }
    retry = _bridge["MOTION_RETRY_SECS"]
    sets, _ = _watch(
        monkeypatch, tmp_path, DETECTION_OFF, polls=2 * retry + 5, clock=clock, clocks=clocks
    )
    assert sets == [("faceplate_peripheral", {"enable_pir_motion_score": "1"})] * 2


# ---------- who is still there: the presence signal beside the motion file ----------
_presence = _load_names(
    "ha-kiosk-bridge.py",
    "MOTION_KEEPALIVE",
    "PRESENCE_SCORES",
    "live_motion_score",
    "presence_line",
)
live_motion_score = _presence["live_motion_score"]
presence_line = _presence["presence_line"]


def test_movement_with_nothing_but_zeros_counts_as_without_a_score() -> None:
    """The display service then goes by the time, instead of waiting for a strength that never comes."""
    assert presence_line(7, 3, ["0", "0"]) == "7 3 -"
    assert presence_line(7, 3, ["0", "31"]) == "7 3 0 31"


def test_the_motion_score_counts_only_while_the_faceplate_records_it() -> None:
    held_on = {**HELD_ON, "movement_detected": "1", "pir_motion_score": "77"}
    assert live_motion_score(held_on) == "77"
    assert live_motion_score({**held_on, "pir_motion_score": "0"}) == "0"
    # an i.MX6, or a panel on which Brilliant's own detector is on: the variable keeps an old value
    for faceplate in (
        {**BRILLIANT_SCREEN, "movement_detected": "1", "pir_motion_score": "93"},
        {**held_on, "pir_motion_score": ""},
        {**held_on, "pir_motion_score": "high"},
        {**held_on, "pir_motion_score": "46.5"},
        {"movement_detected": "1"},
    ):
        assert live_motion_score(faceplate) is None


def test_the_presence_line_is_a_stamp_the_seconds_and_the_scores() -> None:
    assert presence_line(5003000, 2.96, ["52", "100", "77"]) == "5003000 2 52 100 77"
    assert presence_line(5003000, 0.0, []) == "5003000 0 -"  # no live score


def _signals(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    faceplate: dict[str, str],
    readings: list[tuple[bool, str] | None],
    hardware: dict[str, str] = I350,
) -> tuple[list[str], list[str]]:
    """What the presence and the motion file hold after each of the bridge's readings.

    ``readings`` are (someone in front of the PIR, the faceplate's motion score), or None for a
    reading that fails. The bridge's monotonic clock starts at 5000 s, its wall clock at 1.8e9.
    """
    elapsed = [0.0]
    presence: list[str] = []
    motion: list[str] = []
    failing = [False]
    real_peripheral = _PanelBus.peripheral

    def peripheral(self: _PanelBus, name: str) -> Any:
        if failing[0] and name == "faceplate_peripheral":
            raise RuntimeError("get_peripheral: timed out (code 2)")
        return real_peripheral(self, name)

    def reading(number: int) -> None:
        this = readings[number]
        failing[0] = this is None
        if this is not None:
            monkeypatch.setattr(_PanelBus, "pir_sees_someone", this[0])
            _PanelBus.faceplate["pir_motion_score"] = this[1]

    def clock(slept: float) -> None:
        elapsed[0] += slept
        if slept == 5:  # the extra wait after a reading that failed
            return
        for name, held in (("presence", presence), ("motion", motion)):
            file = tmp_path / "shadow" / name
            held.append(file.read_text() if file.exists() else "")
        if len(presence) < len(readings):
            reading(len(presence))

    monkeypatch.setattr(_PanelBus, "peripheral", peripheral)
    first = readings[0]
    assert first is not None
    monkeypatch.setattr(_PanelBus, "pir_sees_someone", first[0])
    clocks = {"monotonic": lambda: 5000.0 + elapsed[0], "time": lambda: 1.8e9 + elapsed[0]}
    _watch(
        monkeypatch,
        tmp_path,
        {**faceplate, "pir_motion_score": first[1]},
        len(readings) + readings.count(None),  # a failed reading sleeps twice
        hardware,
        clock,
        clocks,
    )
    return presence, motion


def test_the_bridge_says_while_someone_is_there_and_how_strongly_they_move(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    readings: list[tuple[bool, str] | None] = [
        (False, "3"),
        (True, "77"),
        (True, "100"),
        (True, "52"),
        (False, "19"),
        (True, "80"),
    ]
    presence, motion = _signals(monkeypatch, tmp_path, HELD_ON, readings)
    assert presence == [
        "",  # nobody yet: no file, and nothing is written while nobody moves
        "5000500 0 77",  # read twice a second until someone moves, then once a second
        "5001500 1 100 77",  # rewritten with every reading while the movement goes on
        "5002500 2 52 100 77",
        "5002500 2 52 100 77",  # over: left as it was
        "5004000 0 80",  # a new movement starts from nothing
    ]
    # The wake signal is what it was: one new value at the start of each movement, none while
    # it goes on, none when it ends.
    assert motion == [
        "",
        "1800000000500",
        "1800000000500",
        "1800000000500",
        "1800000000500",
        "1800000004000",
    ]


def test_presence_without_scores_on_a_panel_that_records_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Brilliant's own detector reports the movement; pir_motion_score is a leftover there."""
    presence, motion = _signals(
        monkeypatch, tmp_path, BRILLIANT_SCREEN, [(True, "93"), (True, "93"), (True, "93")], IMX6
    )
    assert presence == ["5000000 0 -", "5001000 1 -", "5002000 2 -"]
    assert motion == ["1800000000000"] * 3


def test_a_reading_that_fails_ends_the_movement_it_was_counting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    readings: list[tuple[bool, str] | None] = [(True, "90"), (True, "95"), None, (True, "97")]
    presence, motion = _signals(monkeypatch, tmp_path, HELD_ON, readings)
    assert presence == ["5000000 0 90", "5001000 1 95 90", "5001000 1 95 90", "5007500 0 97"]
    assert motion[2] == motion[0] != motion[3]  # and, as before, the next reading is a new start


def test_the_presence_signal_keeps_as_many_scores_as_the_display_manager_looks_at(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """MOTION_STRONG_SECS is 30 at most, and the display manager looks at that many and the
    readings since its last look: three of them still fit."""
    assert _presence["PRESENCE_SCORES"] == 33
    readings: list[tuple[bool, str] | None] = [(True, str(n)) for n in range(40)]
    presence, _ = _signals(monkeypatch, tmp_path, HELD_ON, readings)
    assert presence[-1].split() == ["5039000", "39", *(str(n) for n in range(39, 6, -1))]


def test_a_reading_the_presence_signal_cannot_take_does_not_end_motion_wake(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The presence signal is extra: whatever goes wrong with it, the watcher goes on and the
    next movement still changes the motion file."""
    not_text: Any = 77  # no bus value is anything but text today
    readings: list[tuple[bool, str] | None] = [
        (True, "90"),
        (True, not_text),
        (True, "95"),
        (False, "20"),
        (True, "97"),
    ]
    presence, motion = _signals(monkeypatch, tmp_path, HELD_ON, readings)
    assert presence == [
        "5000000 0 90",
        "5000000 0 90",  # left as it was
        "5002000 2 95",  # the scores start again; the movement has not stopped
        "5002000 2 95",
        "5003500 0 97",
    ]
    assert motion[0] == motion[3] != motion[4]
    assert capsys.readouterr().out.count("bridge: presence signal: ") == 1


@pytest.mark.parametrize("first_pass", [0, 1])
def test_the_display_tests_script_a_movement_as_the_bridge_writes_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, first_pass: int
) -> None:
    """test_kiosk_idle_display.py feeds the display manager presence lines made from the recorded
    scores. Here the same recording (walking in to 3 feet from an i350) goes through the bridge:
    its lines are those, the stamp aside."""
    scores = _readings(WALK_IN)
    assert scores == [56, 100, 100, 100, 100, 76, 51, 23, 23]
    readings: list[tuple[bool, str] | None] = [(True, str(score)) for score in scores]
    presence, motion = _signals(monkeypatch, tmp_path, HELD_ON, [*readings, (False, "23")])
    assert presence[-1] == presence[-2] == "5008000 8 23 23 51 76 100 100 100 100 56"
    assert len(set(motion)) == 1  # one movement: one wake signal
    for wait in _movement(scores, first_pass=first_pass):
        _, held, *history = wait.split()[1].split(":")
        assert presence[int(held)].split()[1:] == [held, *history]


def test_the_scores_stop_when_the_faceplate_stops_recording_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Brilliant clears the score switch by itself after a while. From then on pir_motion_score
    is a leftover: the scores of the movement so far are dropped, not passed on as if they were
    still being recorded, and they start again when the switch is back."""
    # Brilliant's own detector is on as well, so movement goes on being reported meanwhile
    faceplate = {**HELD_ON, "enable_screen_motion_detection": "1", "pir_motion_score": "90"}
    elapsed = [0.0]
    presence: list[str] = []

    def clock(slept: float) -> None:
        elapsed[0] += slept
        presence.append((tmp_path / "shadow" / "presence").read_text())
        reading = len(presence)  # the next one
        _PanelBus.faceplate["enable_pir_motion_score"] = "0" if reading in (3, 4) else "1"
        _PanelBus.faceplate["pir_motion_score"] = str(90 + reading)

    monkeypatch.setattr(_PanelBus, "pir_sees_someone", True)
    clocks = {"monotonic": lambda: 5000.0 + elapsed[0], "time": lambda: 1.8e9 + elapsed[0]}
    sets, _ = _watch(monkeypatch, tmp_path, faceplate, 7, I350, clock, clocks)
    # taken over at the first reading, and switched on again when Brilliant had cleared it
    assert sets == [("faceplate_peripheral", {"enable_pir_motion_score": "1"})] * 2
    assert presence == [
        "5000000 0 90",
        "5001000 1 91 90",
        "5002000 2 92 91 90",
        "5003000 3 -",
        "5004000 4 -",
        "5005000 5 95",
        "5006000 6 96 95",
    ]


def test_a_faceplate_without_the_score_switch_has_no_live_score(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """What decides is the switch, not the panel generation: a faceplate that has no
    enable_pir_motion_score but a number in pir_motion_score is not recording that number."""
    faceplate = {
        "enable_screen_motion_detection": "1",
        "enable_light_motion_detection": "0",
        "movement_detected": "0",
    }
    assert (
        live_motion_score({**faceplate, "movement_detected": "1", "pir_motion_score": "93"}) is None
    )
    presence, motion = _signals(
        monkeypatch, tmp_path, faceplate, [(True, "93"), (True, "93")], IMX6
    )
    assert presence == ["5000000 0 -", "5001000 1 -"]
    assert motion == ["1800000000000"] * 2


def test_a_signal_folder_that_cannot_be_written_does_not_end_the_watcher(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The motion file's failure is logged as it always was, once per movement. The presence
    file is written with every reading: its failure is logged once, and again only after a write
    has worked in between."""
    shadow = tmp_path / "shadow"
    shadow.write_text("a file where the folder should be")
    readings = [0]

    def clock(slept: float) -> None:
        readings[0] += 1
        if readings[0] == 3:  # the folder is there for the fourth and fifth reading
            shadow.unlink()
        if readings[0] == 5:
            for file in shadow.iterdir():
                file.unlink()
            shadow.rmdir()
            shadow.write_text("gone again")

    monkeypatch.setattr(_PanelBus, "pir_sees_someone", True)
    faceplate = {**HELD_ON, "pir_motion_score": "80"}
    _watch(monkeypatch, tmp_path, faceplate, 8, I350, clock)  # all eight readings are taken
    log = [line for line in capsys.readouterr().out.splitlines() if " signal: " in line]
    assert [line.split(" signal: ")[0] for line in log] == [
        "bridge: motion",  # the start of the movement
        "bridge: presence",  # the first reading, and not the second or third
        "bridge: presence",  # the sixth, after two that were written
    ]
    assert all("shadow" in line for line in log)  # the error names the path


def test_the_signal_files_are_replaced_whole(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """ha-kiosk-display.sh reads them at any moment: each is written beside itself and moved
    into place, never opened for writing under its own name (a reader could find it empty)."""
    import builtins

    written: list[str] = []
    real_open = builtins.open

    def recording_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if str(file).startswith(str(tmp_path / "shadow")) and mode != "r":
            written.append(Path(file).name)
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording_open)
    monkeypatch.setattr(_PanelBus, "pir_sees_someone", True)
    _watch(monkeypatch, tmp_path, {**HELD_ON, "pir_motion_score": "80"}, polls=3)
    monkeypatch.undo()
    assert written == ["motion.tmp", "presence.tmp", "presence.tmp", "presence.tmp"]
    assert sorted(file.name for file in (tmp_path / "shadow").iterdir()) == ["motion", "presence"]


# ---------- a movement reaches the screen at once ----------
def _bridge_module(monkeypatch: pytest.MonkeyPatch, bus: Any = _PanelBus) -> Any:
    stub = ModuleType("brilliant_bus")
    stub.Bus = bus  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "brilliant_bus", stub)
    monkeypatch.setattr(sys, "path", sys.path[:])
    loader = importlib.machinery.SourceFileLoader(
        "ha_kiosk_bridge_at_once", str(ROOT / "kiosk" / "ha-kiosk-bridge.py")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec
    bridge = importlib.util.module_from_spec(spec)
    loader.exec_module(bridge)
    return bridge


@pytest.mark.parametrize(
    ("state", "nudged"), [("asleep", [71]), ("photos", [71]), ("dim", [71]), ("awake", [])]
)
def test_movement_ends_the_display_managers_wait_for_a_touch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, state: str, nudged: list[int]
) -> None:
    """Only while the screen is idle: with the kiosk UI up the waits count how long it has gone
    unused."""
    bridge = _bridge_module(monkeypatch)
    (tmp_path / "state").write_text(f"{state}\n")
    (tmp_path / "waiting").write_text("71\n")
    (tmp_path / "proc" / "71").mkdir(parents=True)
    comm = tmp_path / "proc" / "71" / "comm"
    comm.write_text("timeout\n")
    sent: list[tuple[int, int]] = []
    monkeypatch.setattr(bridge, "DISPLAY_DIR", str(tmp_path))
    monkeypatch.setattr(bridge, "PROC", str(tmp_path / "proc"))
    monkeypatch.setattr(bridge.os, "kill", lambda pid, sig: sent.append((pid, sig)))
    bridge.nudge_display()
    assert sent == [(pid, bridge.signal.SIGALRM) for pid in nudged]
    # That wait is over and its number is another program's now: the next one is waited for.
    comm.write_text("python3\n")
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 3:
            comm.write_text("timeout\n")

    monkeypatch.setattr(bridge, "time", SimpleNamespace(sleep=sleep))
    bridge.nudge_display()
    assert len(sent) == 2 * len(nudged)
    assert len(waits) == 3 * len(nudged)
    # and not for ever
    comm.unlink()
    bridge.nudge_display()
    assert len(sent) == 2 * len(nudged)
    assert sum(waits) < 1


def test_a_nudge_without_a_display_manager_does_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bridge = _bridge_module(monkeypatch)
    monkeypatch.setattr(bridge, "DISPLAY_DIR", str(tmp_path))
    monkeypatch.setattr(bridge.os, "kill", lambda *_: pytest.fail("nobody to nudge"))
    bridge.nudge_display()  # no state file
    (tmp_path / "state").write_text("asleep")
    bridge.nudge_display()  # not waiting
    (tmp_path / "waiting").write_text("")
    bridge.nudge_display()  # just being written


def test_the_display_manager_is_nudged_once_per_movement_with_both_signals_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """It looks as soon as it is nudged, so what it reads has to be there by then."""
    display, shadow = tmp_path / "display", tmp_path / "shadow"
    display.mkdir()
    (display / "state").write_text("asleep")
    (display / "waiting").write_text("71")
    (tmp_path / "proc" / "71").mkdir(parents=True)
    (tmp_path / "proc" / "71" / "comm").write_text("timeout")
    found: list[tuple[bool, str]] = []
    monkeypatch.setattr(
        os,
        "kill",
        lambda *_: found.append(((shadow / "motion").exists(), (shadow / "presence").read_text())),
    )
    readings: list[tuple[bool, str] | None] = [(False, "3"), (True, "77"), (True, "90")]
    _signals(monkeypatch, tmp_path, HELD_ON, [*readings, (False, "9"), (True, "50")])
    assert found == [(True, "5000500 0 77"), (True, "5003000 0 50")]


def test_the_bus_says_when_a_movement_begins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every "1" has the faceplate read at once; other changes do not. When the connection ends,
    the watcher is told to look for itself again, and another one is made later."""
    heard: list[tuple[str, bool, bool]] = []
    closed: list[str] = []

    class Told:
        def __init__(self, name: str) -> None:
            assert name == "ha_kiosk_motion"  # a connection of its own

        def changes(self, peripheral: str) -> Any:
            assert peripheral == "faceplate_peripheral"
            for change in ({"lux": "3"}, {"movement_detected": "0"}, {"movement_detected": "1"}):
                yield change
                heard.append((str(change), bridge.told.is_set(), bridge.MOVED.is_set()))
            raise EOFError("message bus closed the connection")

        def close(self) -> None:
            closed.append("closed")

    bridge = _bridge_module(monkeypatch, Told)
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        assert not bridge.told.is_set()
        waits.append(seconds)
        if len(waits) == 2:
            raise _StopWatching

    monkeypatch.setattr(bridge, "time", SimpleNamespace(sleep=sleep))
    with pytest.raises(_StopWatching):
        bridge.movement_notices()
    assert [moved for _, _, moved in heard[:3]] == [False, False, True]
    assert all(told for _, told, _ in heard)
    assert closed == ["closed"] * 2
    assert waits == [bridge.MOTION_TOLD_RETRY_SECS] * 2


# ---------- how strong a movement must be to count (MOTION_WAKE_SCORE) ----------
HIGH = "pir_motion_detection_high_threshold"
LOW = "pir_motion_detection_low_threshold"


@pytest.mark.parametrize(
    ("setting", "score"),
    [
        ({}, None),
        ({"MOTION_WAKE_SCORE": ""}, None),
        ({"MOTION_WAKE_SCORE": "low"}, None),
        ({"MOTION_WAKE_SCORE": "-20"}, None),
        ({"MOTION_WAKE_SCORE": "\u00b2"}, None),
        ({"MOTION_WAKE_SCORE": "20"}, 20),
        ({"MOTION_WAKE_SCORE": "3"}, 15),  # nobody there reads up to 12
        ({"MOTION_WAKE_SCORE": "99"}, 60),
    ],
)
def test_the_wake_score_as_the_faceplate_takes_it(
    monkeypatch: pytest.MonkeyPatch, setting: dict[str, str], score: int | None
) -> None:
    assert _bridge_module(monkeypatch).wake_score(setting) == score


class _Threshold:
    """A faceplate with its motion thresholds, and the bridge's WakeScore looking after them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, setting: str = "") -> None:
        self.settings = {"MOTION_WAKE_SCORE": setting} if setting else {}
        self.faceplate = {HIGH: "45", LOW: "18"}  # as Brilliant calibrated one panel
        self.writes: list[tuple[str, str]] = []
        self.lines: list[str] = []
        self.error: Exception | None = None
        self.kept = tmp_path / "motion-level"
        self.bridge = _bridge_module(monkeypatch)
        monkeypatch.setattr(self.bridge, "WAKE_SCORE_KEPT", str(self.kept))
        self.start()

    def start(self) -> None:
        self.keeper = self.bridge.WakeScore(
            self.write, lambda: self.settings, lambda line, **_: self.lines.append(line)
        )

    def write(self, values: dict[str, str]) -> None:
        self.writes.append((values[HIGH], values[LOW]))
        if self.error:
            raise self.error
        self.faceplate.update(values)

    def look(self, now: float) -> tuple[str, str]:
        self.keeper.check(self.faceplate, now)
        return self.faceplate[HIGH], self.faceplate[LOW]


def test_the_panels_own_thresholds_are_left_alone_without_the_setting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    panel = _Threshold(monkeypatch, tmp_path)
    assert {panel.look(now) for now in range(0, 60, 2)} == {("45", "18")}
    assert panel.writes == []
    assert not panel.kept.exists()


def test_the_threshold_follows_the_setting_and_the_panels_own_comes_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    panel = _Threshold(monkeypatch, tmp_path, "30")
    assert [panel.look(now) for now in (0, 1, 2, 4)] == [("30", "18")] * 4
    panel.settings = {"MOTION_WAKE_SCORE": "15"}
    assert panel.look(5) == ("30", "18")  # looks every 2 s
    assert panel.look(6) == ("15", "15")  # never ending above where it begins
    panel.start()  # the bridge was killed: what the panel had is still known
    panel.settings = {"MOTION_WAKE_SCORE": "50"}
    assert panel.look(8) == ("50", "18")
    panel.settings = {}
    assert panel.look(10) == ("45", "18")
    panel.look(12)
    assert not panel.kept.exists()
    assert len(panel.writes) == 4


def test_a_threshold_that_does_not_stay_is_written_once_a_minute(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    panel = _Threshold(monkeypatch, tmp_path, "20")
    for now in range(0, 121, 2):
        panel.look(now)
        panel.faceplate[HIGH] = "45"
    assert len(panel.writes) == 3  # at 0, at 2, and once a minute from then on
    assert len(panel.lines) == 1


def test_a_refused_threshold_is_said_once_and_tried_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    panel = _Threshold(monkeypatch, tmp_path, "20")
    panel.error = ValueError("not settable")
    assert [panel.look(now)[0] for now in (0, 2, 59, 60, 61)] == ["45"] * 5
    assert (len(panel.writes), len(panel.lines)) == (2, 1)
    panel.error = None
    assert panel.look(121)[0] == "20"


def test_nothing_is_changed_that_could_not_be_given_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    panel = _Threshold(monkeypatch, tmp_path, "20")
    monkeypatch.setattr(panel.bridge, "write_signal", lambda *_: False)  # the disk is full
    assert panel.look(0) == ("45", "18")
    assert panel.writes == []


def test_a_faceplate_without_thresholds_is_not_written_to(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    panel = _Threshold(monkeypatch, tmp_path, "20")
    assert panel.keeper.check({"movement_detected": "0"}, 0) is False
    assert panel.writes == []


@pytest.mark.parametrize(
    ("kept", "bus_works", "given_back", "still_kept"),
    [
        ("45 18", True, [("45", "18")], False),
        ("45 18", False, [("45", "18")], True),  # then at the next start
        ("", True, [], False),
    ],
)
def test_the_panels_own_thresholds_go_back_when_the_kiosk_stops(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    kept: str,
    bus_works: bool,
    given_back: list[tuple[str, str]],
    still_kept: bool,
) -> None:
    written: list[tuple[str, str]] = []

    class Stopping:
        def __init__(self, name: str) -> None:
            self.s = SimpleNamespace(settimeout=lambda secs: None)

        def set(self, peripheral: str, values: dict[str, str]) -> None:
            written.append((values[HIGH], values[LOW]))
            if not bus_works:
                raise EOFError("the bus is stopping too")

    bridge = _bridge_module(monkeypatch, Stopping)
    file = tmp_path / "motion-level"
    if kept:
        file.write_text(kept)
    monkeypatch.setattr(bridge, "WAKE_SCORE_KEPT", str(file))
    left: list[int] = []
    monkeypatch.setattr(bridge.os, "_exit", left.append)
    bridge.stop()
    assert (written, left, file.exists()) == (given_back, [0], still_kept)
