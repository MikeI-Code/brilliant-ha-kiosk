"""The physical touch sliders: when the service refuses to start, and what it must never do to a light.

Plain pytest: the real reader, output and strip objects, with a stand-in for the panel's bus and a
clock of its own. No input device, thread or network.
"""

from __future__ import annotations

import io
import json
import struct
import sys
import threading
import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_hardware import KIOSK

sys.path.insert(0, str(KIOSK))
import slider_output
import slider_worker
from slider_output import GestureOutput, LiveOutput
from slider_worker import INPUT_EVENT, UPDATE_INTERVAL, MockLoads, SetupError, Worker
from strips import FULL, HaLight, HaLightStrip, WiredStrip

SLOT, ID, Y = 47, 57, 54


def _frame(worker: Worker, now: float, *pairs: tuple[int, int]) -> None:
    for code, value in pairs:
        worker.feed(now, 3, code, value)
    worker.feed(now, 0, 0, 0)


# ---------- gestures ----------
def test_a_hand_that_rests_on_a_strip_does_nothing() -> None:
    loads = MockLoads([500] * 3)
    worker = Worker(loads)
    _frame(worker, 1, (SLOT, 1), (ID, 1), (Y, 400))
    _frame(worker, 2.0, (ID, -1))
    assert loads.history == []
    _frame(worker, 3, (ID, 2), (Y, 400))
    _frame(worker, 3.9, (ID, -1))
    assert loads.history == [(1, "toggle", 0)]


def test_two_fingers_do_nothing() -> None:
    loads = MockLoads([500] * 3)
    worker = Worker(loads)
    _frame(worker, 1, (SLOT, 1), (ID, 1), (Y, 400))
    _frame(worker, 1.1, (SLOT, 2), (ID, 2), (Y, 400))
    _frame(worker, 1.2, (SLOT, 1), (ID, -1), (SLOT, 2), (ID, -1))
    assert loads.history == []


@pytest.mark.parametrize("y", [-1, 1001, 65535])
def test_a_position_outside_the_strip_spoils_the_touch(y: int) -> None:
    loads = MockLoads([500] * 3)
    worker = Worker(loads)
    _frame(worker, 1, (SLOT, 1), (ID, 1), (Y, 400))
    _frame(worker, 1.1, (Y, y))
    _frame(worker, 1.2, (Y, 700))
    _frame(worker, 1.3, (ID, -1))
    assert loads.history == []


def test_a_slide_writes_no_faster_than_the_light_can_follow_and_ends_where_the_finger_does() -> (
    None
):
    loads = MockLoads([500] * 3)
    worker = Worker(loads)
    _frame(worker, 1, (SLOT, 1), (ID, 1), (Y, 300))
    _frame(worker, 1.1, (Y, 400))
    _frame(worker, 1.11, (Y, 410))  # too soon
    assert len(loads.history) == 1
    _frame(worker, 1.1 + UPDATE_INTERVAL + 0.005, (Y, 420))
    assert len(loads.history) == 2
    _frame(worker, 1.18, (Y, 430), (ID, -1))  # the last one counts at once
    assert [level for _, _, level in loads.history] == [552, 582, 598]


def test_a_finger_that_was_there_at_the_start_is_not_a_touch() -> None:
    loads = MockLoads([500] * 3)
    worker = Worker(loads, slot=1)
    worker.inherited = {1: 7}
    _frame(worker, 1, (ID, 7), (Y, 400))
    _frame(worker, 1.1, (ID, -1))
    assert loads.history == []


# ---------- output ----------
@pytest.fixture
def output(monkeypatch: pytest.MonkeyPatch) -> Any:
    """``made.run()`` carries out what was submitted, at the time ``made.now``, until none is left."""

    class Emptied(threading.Condition):
        def wait(self, timeout: float | None = None) -> bool:
            made.sink.closed = True
            return True

    made = types.SimpleNamespace(now=0.0, said=[], loads=MockLoads([500] * 3))
    monkeypatch.setattr(slider_output, "monotonic", lambda: made.now)
    monkeypatch.setattr(slider_output, "Condition", Emptied)
    monkeypatch.setattr(
        slider_output, "Thread", lambda **_: types.SimpleNamespace(start=lambda: None)
    )
    made.sink = LiveOutput(made.loads, made.said.append)

    def run() -> None:
        made.sink.closed = False
        made.sink._run()
        made.sink.closed = False

    made.run = run
    return made


def test_a_late_position_gives_way_to_a_newer_one_of_the_same_finger(output: Any) -> None:
    output.sink.submit((1, 4, 100))
    output.sink.submit((2, 5, None))
    output.now = 0.4
    output.sink.submit((1, 4, 200))
    output.now = 0.6
    output.run()
    assert output.loads.history == [(1, "level", 700)]
    assert output.said == ["Skipped expired slider command"] * 2


def test_after_lost_events_a_slide_starts_from_the_level_the_light_has_now(output: Any) -> None:
    output.sink.submit((1, 4, 100))
    output.run()
    output.sink.cancel()
    output.loads.levels[1] = 200  # changed in Home Assistant meanwhile
    output.sink.submit((1, 4, 100))
    output.run()
    assert output.loads.history[-1] == (1, "level", 300)


def test_what_was_cancelled_is_not_carried_out(output: Any) -> None:
    output.sink.submit((1, 4, None))
    output.sink.cancel()
    output.run()
    assert output.loads.history == []


def test_a_backlog_is_dropped_as_a_whole(output: Any) -> None:
    for finger in range(16):
        output.sink.submit((1, finger, None))
    assert len(output.sink.pending) == 16
    output.sink.submit((1, 16, None))
    assert len(output.sink.pending) == 0
    assert output.said == ["Overloaded output: dropped backlog"]


# ---------- a wired light ----------
class Bus:
    device_id = "test"

    def __init__(self, error: str = "", settable: bool = True, **values: str) -> None:
        self.error, self.settable = error, settable
        self.values = {
            "display_name": "Hall",
            "dimmable": "1",
            "on": "1",
            "intensity": "500",
            "max_intensity_value": "1000",
            **values,
        }
        self.written: list[dict[str, str]] = []

    def peripheral(self, name: str) -> Any:
        assert name == "gangbox_peripheral_0"
        return types.SimpleNamespace(
            variables={
                k: types.SimpleNamespace(value=v, timestamp=1, externally_settable=self.settable)
                for k, v in self.values.items()
            }
        )

    def call(self, _method: str, variables: dict[str, str], **_: Any) -> None:
        self.written.append(variables)
        if self.error:
            raise RuntimeError(self.error)
        self.values.update(variables)


@pytest.mark.parametrize(
    ("slide_off", "written"), [(True, {"on": "0"}), (False, {"intensity": "10"})]
)
def test_sliding_to_the_bottom_switches_a_light_off_or_only_dims_it(
    slide_off: bool, written: dict[str, str]
) -> None:
    bus = Bus()

    class Loads:
        def level(self, _slot: int) -> tuple[int, int]:
            return WiredStrip(bus, 0, "Hall").level()

        def set_level(self, _slot: int, level: int) -> None:
            WiredStrip(bus, 0, "Hall").set_level(level)

    out = GestureOutput(Loads(), slide_off=slide_off)
    out.apply((1, 1, -1000))
    assert bus.written == [written]


def test_a_level_is_not_sent_again_after_an_unclear_failure() -> None:
    bus = Bus(error="timed out")
    with pytest.raises(RuntimeError):
        WiredStrip(bus, 0, "Hall").set_level(300)
    assert len(bus.written) == 1


@pytest.mark.parametrize(
    "bus",
    [
        Bus(settable=False),
        Bus(max_intensity_value="255"),
        Bus(display_name="Office"),  # the gang was wired or named anew
    ],
)
def test_a_load_that_is_not_as_expected_is_left_alone(bus: Bus) -> None:
    with pytest.raises(ValueError, match=r"unavailable|calibration|assignment"):
        WiredStrip(bus, 0, "Hall").set_level(300)
    assert bus.written == []


# ---------- a Home Assistant light ----------
def test_a_strip_talks_to_home_assistant_with_its_token() -> None:
    asked: list[Any] = []

    def opener(request: Any, timeout: float) -> io.BytesIO:
        asked.append((request, timeout))
        return io.BytesIO(json.dumps({"state": "on", "attributes": {"brightness": 128}}).encode())

    light = HaLight("http://ha.local:8123/", "secret", "light.hall", opener=opener)
    assert light.state() == ("on", 502)
    light.turn_on(5)
    light.turn_off()
    assert [r.full_url for r, _ in asked] == [
        "http://ha.local:8123/api/states/light.hall",
        "http://ha.local:8123/api/services/light/turn_on",
        "http://ha.local:8123/api/services/light/turn_off",
    ]
    assert all(r.headers["Authorization"] == "Bearer secret" for r, _ in asked)
    assert [json.loads(r.data) for r, _ in asked[1:]] == [
        {"entity_id": "light.hall", "brightness_pct": 1},
        {"entity_id": "light.hall"},
    ]


def test_a_circuit_that_is_off_counts_as_a_dark_light() -> None:
    circuit = types.SimpleNamespace(is_on=lambda: False)
    light = types.SimpleNamespace(state=lambda: ("on", 800))  # Home Assistant does not know yet
    assert HaLightStrip(circuit, light).level() == (0, FULL)


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
def test_the_level_of_a_light_that_is_gone_is_not_made_up(state: str) -> None:
    light = types.SimpleNamespace(state=lambda: (state, 0))
    with pytest.raises(ValueError, match=state):
        HaLightStrip(None, light).level()


# ---------- the start ----------
@pytest.fixture
def start(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """``start(settings, names, units, slots)`` runs the service up to its first read of a touch and
    returns the map of input slots to strips it reads with."""

    def run(
        settings: dict[str, str],
        names: tuple[str, ...] = ("touchscreen", "brilliant_captouch"),
        units: tuple[str, str] = ("inactive", "active"),
        apply: bool = True,
    ) -> dict[int, int]:
        for n, name in enumerate(names):
            folder = tmp_path / "class" / f"event{n}" / "device"
            folder.mkdir(parents=True)
            (folder / "name").write_text(name + "\n")
            (tmp_path / "dev").mkdir(exist_ok=True)
            (tmp_path / "dev" / f"event{n}").write_bytes(b"")
        places = {"/sys/class/input": tmp_path / "class", "/dev/input": tmp_path / "dev"}
        monkeypatch.setattr(slider_worker, "Path", lambda p: places[p])
        states = dict(zip(("switch_ui_app.service", "ha-kiosk.service"), units, strict=True))
        monkeypatch.setattr(
            slider_worker, "active_state", lambda unit: f"ActiveState={states[unit]}".encode()
        )
        monkeypatch.setattr(slider_worker, "read_settings", lambda: settings)
        bus = Bus()
        bus.close = lambda: None  # type: ignore[attr-defined]
        module = types.ModuleType("brilliant_bus")
        module.Bus = lambda name: bus  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "brilliant_bus", module)
        monkeypatch.setattr(sys, "path", sys.path[:])
        asked: list[dict[int, int]] = []

        def snapshot(_stream: Any, slots: dict[int, int]) -> tuple[int, dict[int, int]]:
            asked.append(slots)
            return 0, {}

        monkeypatch.setattr(slider_worker, "snapshot_slots", snapshot)
        with pytest.raises(OSError, match="disconnected"):  # the empty file ends the reading
            slider_worker.device_run(apply)
        return asked[0]

    return run


HALL = {"SLIDER_TARGET_1": "Hall"}


def test_the_service_starts_beside_the_kiosk(start: Any) -> None:
    assert start(HALL) == {1: 1}


def test_the_slots_of_the_strips_can_be_set(start: Any) -> None:
    two = {**HALL, "SLIDER_TARGET_2": "Hall", "SLIDER_GANG_2": "1", "SLIDER_SLOTS": "3, 1"}
    assert start(two) == {3: 1, 1: 2}


@pytest.mark.parametrize("units", [("active", "active"), ("inactive", "activating")])
def test_it_does_not_act_beside_brilliants_own_screen(start: Any, units: tuple[str, str]) -> None:
    """Both would answer the strips, and every tap would count twice. systemd tries again."""
    with pytest.raises(RuntimeError, match=r"inactive|not active yet"):
        start(HALL, units=units)


@pytest.mark.parametrize(
    ("settings", "names"),
    [
        (HALL, ("touchscreen",)),
        (HALL, ("brilliant_captouch", "brilliant_captouch")),
        ({}, ("brilliant_captouch",)),
        ({**HALL, "SLIDER_SLOTS": "one"}, ("brilliant_captouch",)),
        ({"SLIDER_TARGET_2": "Hall", "SLIDER_SLOTS": "1"}, ("brilliant_captouch",)),
        ({"SLIDER_TARGET_2": "Hall", "SLIDER_SLOTS": "1,1"}, ("brilliant_captouch",)),
        ({"SLIDER_TARGET_1": "Attic"}, ("brilliant_captouch",)),
        ({**HALL, "SLIDER_GANG_1": "x"}, ("brilliant_captouch",)),
        ({"SLIDER_TARGET_1": "light.a"}, ("brilliant_captouch",)),  # and no HA_URL
    ],
)
def test_a_setup_that_cannot_work_is_said_and_not_tried_again(
    start: Any, settings: dict[str, str], names: tuple[str, ...]
) -> None:
    with pytest.raises(SetupError):
        start(settings, names)


@pytest.mark.parametrize(("highest", "fits"), [(9, True), (2, False), (32, False)])
def test_the_fingers_down_at_the_start_are_read_from_the_kernel(
    monkeypatch: pytest.MonkeyPatch, highest: int, fits: bool
) -> None:
    down = {1: 40, 3: -1, 7: 41}  # slot 7 is no strip

    def ioctl(_fd: int, request: int, buffer: bytearray) -> None:
        if request == 0x8018456F:  # EVIOCGABS(ABS_MT_SLOT)
            struct.pack_into("<3i", buffer, 0, 2, 0, highest)
            return
        assert request == 0x8000450A | (len(buffer) << 16)  # EVIOCGMTSLOTS
        assert struct.unpack_from("<I", buffer) == (ID,)
        for slot in range(highest + 1):
            struct.pack_into("<i", buffer, 4 + 4 * slot, down.get(slot, -1))

    monkeypatch.setattr("fcntl.ioctl", ioctl)
    stream = types.SimpleNamespace(fileno=lambda: 0)
    if fits:
        assert slider_worker.snapshot_slots(stream) == (2, {1: 40})
    else:
        with pytest.raises(SetupError, match="input slots up to"):
            slider_worker.snapshot_slots(stream)


def test_the_bus_is_waited_for_at_boot(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(slider_worker.time, "sleep", waits.append)

    def factory(name: str) -> str:
        if len(waits) < 2:
            raise (FileNotFoundError, ConnectionRefusedError)[len(waits)]
        return name

    assert slider_worker.open_bus(factory) == "ha_kiosk_sliders"
    assert waits == [1, 1]


def test_an_input_event_is_read_in_the_layout_of_this_machine() -> None:
    loads = MockLoads([500] * 3)
    worker = Worker(loads)
    events = [(1, 0, 3, SLOT, 2), (1, 0, 3, ID, 1), (1, 0, 3, Y, 400), (1, 0, 0, 0, 0)]
    events += [(1, 200000, 3, ID, -1), (1, 200000, 0, 0, 0)]
    slider_worker.feed_bytes(worker, b"".join(INPUT_EVENT.pack(*event) for event in events))
    assert loads.history == [(2, "toggle", 0)]
