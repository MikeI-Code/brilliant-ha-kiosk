"""Nothing looks every second for what its source can tell: the kernel tells of files that were written,
Brilliant's bus of peripherals that changed, and the bridge passes that on to the MQTT service and the UI.
A reader without notifications keeps polling.

Plain pytest; the screen's JavaScript runs in Node.
"""

from __future__ import annotations

import json
import re
import struct
import sys
import threading
import time
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

import pytest

from tests.test_kiosk_bluetooth_scan import (  # noqa: F401  (radio and scan are fixtures)
    QUIET,
    STOCK,
    Radio,
    _published,
    _settings,
    radio,
    scan,
)
from tests.test_kiosk_bridge_bus import bridge  # noqa: F401  (fixture)
from tests.test_kiosk_display_service import _function, _run
from tests.test_kiosk_every_gang import _gangs, kiosk  # noqa: F401  (kiosk is a fixture)
from tests.test_kiosk_hardening import ROOT, UI, _functions, _node
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)
from tests.test_kiosk_requests import _bridge
from tests.test_kiosk_security import _peripheral

NATIVE = ROOT / "native"
BRIDGE = (ROOT / "kiosk" / "ha-kiosk-bridge.py").read_text(encoding="utf-8")


class Stop(BaseException):
    """Ends a loop that would never end, and that goes on after any ordinary error."""


@pytest.fixture
def changes(bridge: types.ModuleType) -> Any:  # noqa: F811
    c = bridge.Changes()
    c.LATE_SECS = 0.05
    c.source("files", True)
    c.source("bus", True)
    c.source("ring", True)
    c.counts = dict.fromkeys(c.SOURCE, 0)  # connecting counts as a change of each kind
    return c


# ---------- the counts ----------
def test_a_reader_that_knows_nothing_is_answered_at_once(changes: Any) -> None:
    start = time.monotonic()
    assert changes.wait({}, ("load", "motion"), 30, 30) == {"load": 0, "motion": 0}
    assert time.monotonic() - start < 1


def test_a_reader_waits_until_its_kind_changes(changes: Any) -> None:
    seen = changes.wait({}, ("load",), 30, 30)
    threading.Timer(0.05, changes.mark, ("motion",)).start()  # not its kind
    threading.Timer(0.15, changes.mark, ("load",)).start()
    start = time.monotonic()
    assert changes.wait(seen, ("load",), 30, 30) == {"load": 1}
    assert 0.1 < time.monotonic() - start < 5


def test_without_a_word_it_looks_after_the_quiet_time(changes: Any) -> None:
    seen = changes.wait({}, ("load",), 30, 30)
    start = time.monotonic()
    assert changes.wait(seen, ("load",), 0.1, 30) == seen
    assert 0.08 < time.monotonic() - start < 5


def test_a_source_that_is_not_connected_means_looking_by_the_clock(changes: Any) -> None:
    changes.source("bus", False)
    seen = changes.wait({}, ("load", "display"), 30, 30)
    assert seen == {"load": 1, "display": 0}
    start = time.monotonic()
    assert changes.wait(seen, ("load", "display"), 30, 0.1) == seen  # one of them is not told
    assert time.monotonic() - start < 5
    assert changes.state(("load", "display"))["told"] == {"load": False, "display": True}


def test_a_source_that_goes_away_ends_the_long_wait(changes: Any) -> None:
    seen = changes.wait({}, ("motion",), 30, 30)
    threading.Timer(0.05, changes.source, ("bus", False)).start()
    start = time.monotonic()
    assert changes.wait(seen, ("motion",), 30, 30) == {"motion": 1}
    assert time.monotonic() - start < 5


def test_a_change_found_while_the_source_is_disconnected_was_not_missed(
    changes: Any, capsys: Any
) -> None:
    changes.source("bus", False)
    changes.found("load", changes.wait({}, ("load",), 30, 30))
    seen = changes.wait({}, ("load",), 30, 30)
    changes.source("bus", True)
    assert changes.told("load") and capsys.readouterr().out == ""
    # What changed just before the connection was back is read now, and not found later.
    assert changes.wait(seen, ("load",), 30, 30) != seen


def test_a_missed_notification_wakes_the_other_readers(changes: Any) -> None:
    changes.found("load", changes.wait({}, ("load",), 30, 30))
    assert changes.counts["load"] == 1
    changes.found("load", {"load": 1})  # not trusted any more: polled anyway
    assert changes.counts["load"] == 1


def test_a_change_nobody_told_of_is_looked_for_by_the_clock_for_an_hour(
    changes: Any, capsys: Any, monkeypatch: Any
) -> None:
    seen = changes.wait({}, ("load",), 30, 30)
    changes.found("load", seen)
    assert not changes.told("load") and changes.told("motion")  # only that kind
    assert capsys.readouterr().out.count("missed notification for") == 1
    changes.found("load", seen)
    assert capsys.readouterr().out == ""  # said once
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now + changes.DISTRUST_SECS + 1)
    assert changes.told("load")


def test_a_word_that_comes_a_moment_late_is_a_word(changes: Any, capsys: Any) -> None:
    changes.LATE_SECS = 5
    seen = changes.wait({}, ("ring",), 30, 30)
    threading.Timer(0.05, changes.mark, ("ring",)).start()
    changes.found("ring", seen)
    assert changes.told("ring") and capsys.readouterr().out == ""


# ---------- files ----------
def _event(watch: int, mask: int, name: str) -> bytes:
    padded = name.encode() + b"\0" * (16 - len(name) % 16)
    return struct.pack("iIII", watch, mask, 0, len(padded)) + padded


def test_the_kernels_word_of_a_written_file_becomes_its_kind(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
) -> None:
    watch = bridge.FileWatch(changes)
    watch.folders = {1: "/run/ha-kiosk-display", 2: "/var/lib/ha-kiosk", 3: "/etc/ha-kiosk"}
    data = (
        _event(1, watch.CLOSE_WRITE, "state")
        + _event(1, watch.CLOSE_WRITE, "gpu")  # nobody waits for that one
        + _event(2, watch.MOVED_TO, "overrides.env")
        + _event(2, watch.MOVED_TO, "overrides.env.tmp")
        + _event(3, watch.CLOSE_WRITE, "token")
    )
    assert [e[2] for e in watch.events(data)] == [
        "state",
        "gpu",
        "overrides.env",
        "overrides.env.tmp",
        "token",
    ]
    assert watch.kinds(watch.events(data)) == {"display", "settings"}
    assert watch.kinds(watch.events(_event(3, watch.MOVED_TO, "kiosk.env"))) == {"settings"}
    # The screen's copy of the dashboard. Each page has a switch (KioskMqtt._look_for_pages).
    assert watch.kinds(watch.events(_event(2, watch.CLOSE_WRITE, "layout-cache.json"))) == {
        "settings"
    }
    assert watch.kinds(watch.events(_event(1, watch.MOVED_TO, "levels"))) == {"display"}
    assert watch.kinds(watch.events(_event(1, watch.CLOSE_WRITE, "page"))) == {"display"}


def test_a_folder_that_is_removed_is_looked_for_again(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
) -> None:
    watch = bridge.FileWatch(changes)
    watch.folders = {1: "/run/ha-kiosk-display", 2: "/var/lib/ha-kiosk"}
    assert watch.kinds(watch.events(struct.pack("iIII", 1, watch.IGNORED, 0, 0))) == set()
    assert watch.folders == {2: "/var/lib/ha-kiosk"}
    # run() then tries the folder again every RETRY_SECS, and says that the files do not tell meanwhile.
    assert 'self.changes.source("files", whole)' in BRIDGE
    assert "None if whole else self.RETRY_SECS" in BRIDGE


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="inotify is the Linux kernel's")
def test_on_linux_a_written_file_is_told(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
    tmp_path: Path,
) -> None:
    # The watcher's loop never ends by itself. Here it is ended after the test: once `stop` is set,
    # its next turn (the next written file) leaves the thread, so none is left behind for the next test.
    stop = threading.Event()

    def source(name: str, telling: bool) -> None:
        if stop.is_set():
            raise SystemExit
        changes.source(name, telling)

    watch = bridge.FileWatch(types.SimpleNamespace(mark=changes.mark, source=source))
    watch.WATCHED = {str(tmp_path): {"state": "display"}}
    changes.source("files", False)
    thread = threading.Thread(target=watch.run, daemon=True)
    thread.start()
    seen = changes.wait({}, ("display",), 5, 5)
    deadline = time.monotonic() + 5
    while not changes.told("display") and time.monotonic() < deadline:
        time.sleep(0.01)
    seen = changes.wait(
        seen, ("display",), 0.2, 0.2
    )  # a folder that is newly watched counts as changed
    (tmp_path / "state").write_text("awake\n")
    assert changes.wait(seen, ("display",), 5, 5)["display"] == seen["display"] + 1
    stop.set()
    (tmp_path / "state").write_text("photos\n")
    thread.join(5)
    assert not thread.is_alive()


# ---------- the bus ----------
@pytest.mark.parametrize(
    ("peripheral", "values", "kind"),
    [
        ("gangbox_peripheral_0", {"on": "1"}, "load"),
        ("gangbox_peripheral_3", {"power": "412"}, "load"),
        ("faceplate_peripheral", {"movement_detected": "1"}, "motion"),
        ("faceplate_peripheral", {"movement_detected": "0"}, "motion"),
        ("faceplate_peripheral", {"lux": "12"}, None),
        ("130806030", {"last_ding": "1767100000"}, "ring"),
        ("130806031", {"current_system_mode": "2"}, "ring"),
        ("130806032", {"battery_level": "80"}, None),
        ("ble_peripheral", {"bluetooth_devices_nearby": "x"}, None),
    ],
)
def test_what_the_bus_tells_of_becomes_a_kind_of_change(
    bridge: types.ModuleType,  # noqa: F811
    peripheral: str,
    values: dict[str, str],
    kind: str | None,
) -> None:
    assert bridge.notice_kind(peripheral, values) == kind


class TellingBus:
    """A bus that tells of what it is given, then loses its connection."""

    told: ClassVar[list[tuple[str, dict[str, str]]]] = []
    opened: ClassVar[list[str]] = []
    subscribed: ClassVar[list[str | None]] = []
    has_ring: ClassVar[bool] = True

    def __init__(self, name: str = "") -> None:
        type(self).opened.append(name)

    def subscribe(self, device_id: str | None = None, glob: str = "*") -> list[str]:
        type(self).subscribed.append(device_id)
        if device_id and not self.has_ring:
            raise RuntimeError(f"subscribe: Unknown device '{device_id}' (code 4)")
        return []

    def notices(self) -> Iterator[tuple[str, dict[str, str]]]:
        yield from type(self).told
        raise EOFError("message bus closed the connection")

    def close(self) -> None:
        pass


@pytest.mark.parametrize("has_ring", [True, False])
def test_the_bridge_marks_what_the_bus_tells_and_looks_by_the_clock_without_it(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
    monkeypatch: Any,
    capsys: Any,
    has_ring: bool,
) -> None:
    TellingBus.opened, TellingBus.subscribed = [], []
    monkeypatch.setattr(TellingBus, "has_ring", has_ring)
    connected: list[tuple[str, bool]] = []
    source = changes.source
    monkeypatch.setattr(
        changes, "source", lambda name, on: (connected.append((name, on)), source(name, on))
    )
    TellingBus.told = [
        ("gangbox_peripheral_0", {"on": "1"}),
        ("faceplate_peripheral", {"lux": "3"}),
        ("faceplate_peripheral", {"movement_detected": "1"}),
        ("130806030", {"last_ding": "5"}),
    ]
    source("bus", False)
    source("ring", False)
    changes.counts = dict.fromkeys(changes.SOURCE, 0)
    told_while = []

    def retry(_: float) -> None:
        told_while.append(changes.told("load"))
        raise Stop

    monkeypatch.setattr(bridge, "Bus", TellingBus)
    monkeypatch.setattr(bridge, "changes", changes)
    monkeypatch.setattr(bridge.time, "sleep", retry)
    with pytest.raises(Stop):
        bridge.bus_notices()
    assert TellingBus.opened == ["ha_kiosk_notices"]  # a connection of its own, never the bridge's
    assert TellingBus.subscribed == [None, "ring_virtual_device"]  # Ring may be refused
    assert connected == [("bus", True), ("ring", has_ring), ("bus", False), ("ring", False)]
    # Each notification, and connecting and disconnecting.
    counts = changes.state(("load", "motion", "ring", "display"))["counts"]
    assert counts == {"load": 3, "motion": 3, "ring": 3 if has_ring else 1, "display": 0}
    assert told_while == [False]  # the connection is gone: its readers look by the clock
    assert "no notifications from the bus" in capsys.readouterr().out


def test_the_bus_library_subscribes_and_passes_on_what_it_is_told(monkeypatch: Any) -> None:
    """tools/brilliant_bus.py with stand-ins for Brilliant's libraries, which only a panel has."""
    serialization = types.ModuleType("lib.serialization")
    serialization.deserialize = lambda _kind, text: text  # type: ignore[attr-defined]
    service = types.SimpleNamespace(handle_notification_args="args")
    ttypes = types.SimpleNamespace(SubscriptionRequest=lambda **kw: kw)
    protocol = types.SimpleNamespace(MessageType=types.SimpleNamespace(REQUEST=1, RESPONSE=2))
    for name, module in {
        "lib": types.ModuleType("lib"),
        "lib.serialization": serialization,
        "thrift_types": types.ModuleType("thrift_types"),
        "thrift_types.message_bus": types.SimpleNamespace(MessageBusService=service, ttypes=ttypes),
        "thrift_types.protocol": types.SimpleNamespace(ttypes=protocol),
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    scope: dict[str, Any] = {"__name__": "brilliant_bus_under_test"}
    exec(  # noqa: S102
        compile(
            (ROOT / "tools" / "brilliant_bus.py").read_text(encoding="utf-8"),
            "brilliant_bus.py",
            "exec",
        ),
        scope,
    )
    bus = scope["Bus"].__new__(scope["Bus"])
    bus.device_id, calls, timeouts = "panel", [], []
    bus.call = lambda method, **kw: calls.append((method, kw))
    bus.subscribe()
    bus.subscribe("ring_virtual_device")
    assert calls == [
        ("subscribe", {"subscription_request": {"device_id": "panel", "peripheral_id_glob": "*"}}),
        (
            "subscribe",
            {
                "subscription_request": {
                    "device_id": "ring_virtual_device",
                    "peripheral_id_glob": "*",
                }
            },
        ),
    ]

    def variable(name: str, value: str) -> Any:
        return types.SimpleNamespace(
            variable_name=name, variable=types.SimpleNamespace(value=value)
        )

    def notice(command: str, *peripherals: Any) -> Any:
        told = types.SimpleNamespace(
            notification=types.SimpleNamespace(modified_peripherals=list(peripherals))
        )
        request = types.SimpleNamespace(command=command, args_serialized=told)
        return types.SimpleNamespace(
            message_type=1, body_union=types.SimpleNamespace(request=request)
        )

    load = types.SimpleNamespace(
        peripheral_id="gangbox_peripheral_0",
        modified_variables=[variable("on", "1"), variable("intensity", "700")],
    )
    gone = types.SimpleNamespace(peripheral_id="x", modified_variables=None)
    messages = [
        types.SimpleNamespace(
            message_type=2, body_union=None
        ),  # an answer to somebody: not a notice
        notice("something_else", load),
        notice("handle_notification", load, gone),
    ]
    bus.s = types.SimpleNamespace(settimeout=timeouts.append)
    bus._recv = lambda: messages.pop(0)
    told = bus.notices()
    assert next(told) == ("gangbox_peripheral_0", {"on": "1", "intensity": "700"})
    assert next(told) == ("x", {})
    assert timeouts == [None]  # nothing may change for hours
    with pytest.raises(
        IndexError
    ):  # the stand-in has no more; the real one waits, or fails with its connection
        next(told)


# ---------- movement ----------
def _movement(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
    monkeypatch: Any,
    tmp_path: Path,
    readings: list[str],
    woken: list[bool],
) -> list[tuple[float, float]]:
    """watch_motion over these readings of the faceplate; each wait is told (True) or runs out (False)."""
    waits: list[tuple[float, float]] = []
    left = list(readings)

    def variables(_: str) -> dict[str, str]:
        if not left:
            raise Stop
        return {"movement_detected": left.pop(0)}

    def wait(seen: dict[str, int], kinds: Any, quiet: float, blind: float) -> dict[str, int]:
        assert kinds == ("motion",)
        waits.append((quiet, blind))
        if woken.pop(0):
            changes.mark("motion")
        return {"motion": changes.counts["motion"]}

    monkeypatch.setattr(bridge, "changes", changes)
    monkeypatch.setattr(changes, "wait", wait)
    monkeypatch.setattr(changes, "found", lambda kind, seen: found.append(kind))
    monkeypatch.setattr(bridge.control, "variables", variables)
    monkeypatch.setattr(bridge, "MOTION_FILE", str(tmp_path / "shadow" / "motion"))
    found: list[str] = []
    with pytest.raises(Stop):
        bridge.watch_motion()
    waits.append((len(found), 0))
    return waits


def test_movement_is_read_when_the_bus_tells_of_it(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    waits = _movement(bridge, changes, monkeypatch, tmp_path, ["0", "1", "1", "0"], [True] * 4)
    assert (tmp_path / "shadow" / "motion").read_text().isdigit()  # the display service wakes on it
    assert waits[:-1] == [(bridge.MOTION_QUIET_SECS, bridge.MOTION_BLIND_SECS)] * 4
    assert waits[-1] == (0, 0)  # each movement was told of
    assert bridge.MOTION_QUIET_SECS > bridge.MOTION_BLIND_SECS == 1


def test_a_movement_that_the_bus_did_not_tell_of_is_noted(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    # The first answer always counts as a word (the reader knew nothing), so it starts with two looks.
    readings = ["0", "0", "1", "1", "0", "1"]
    waits = _movement(bridge, changes, monkeypatch, tmp_path, readings, [False] * 6)
    assert waits[-1] == (2, 0)  # twice it began, found by the clock: Changes.found decides


# ---------- the doorbell and the alarm ----------
def test_a_look_at_ring_says_whether_it_found_a_press_or_a_new_mode(
    bridge: types.ModuleType,  # noqa: F811
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(bridge.common, "wake_screen", lambda: None)
    watch = bridge.RingWatch()
    bell = {"display_name": "Front door"}
    assert watch._scan({"1": _peripheral(2, last_ding="5", **bell)}) is False  # the first look
    assert watch._scan({"1": _peripheral(2, last_ding="5", **bell)}) is False
    assert watch._scan({"1": _peripheral(2, last_ding="6", **bell)}) is True
    alarm = {"display_name": "Alarm"}
    assert watch._scan({"2": _peripheral(89, current_system_mode="1", **alarm)}) is False
    assert watch._scan({"2": _peripheral(89, current_system_mode="3", **alarm)}) is True
    assert watch._scan({"2": _peripheral(89, current_system_mode="3", **alarm)}) is False


def _ring_loop(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
    monkeypatch: Any,
    looks: list[bool],
    woken: list[bool],
    locks: bool = False,
) -> tuple[list[tuple[float, float]], list[str]]:
    waits: list[tuple[float, float]] = []
    found: list[str] = []
    watch = bridge.RingWatch()

    def wait(seen: dict[str, int], kinds: Any, quiet: float, blind: float) -> dict[str, int]:
        assert kinds == ("ring",)
        waits.append((round(quiet), blind))
        if not woken:
            raise Stop
        if woken.pop(0):
            changes.mark("ring")
        return {"ring": changes.counts["ring"]}

    monkeypatch.setattr(bridge, "changes", changes)
    monkeypatch.setattr(bridge, "tell_security", lambda: None)
    monkeypatch.setattr(changes, "wait", wait)
    monkeypatch.setattr(changes, "found", lambda kind, seen: found.append(kind))
    monkeypatch.setattr(watch, "_check_owner", lambda: None)
    monkeypatch.setattr(watch, "_scan_locks", lambda: locks)
    monkeypatch.setattr(watch, "_scan", lambda peripherals: looks.pop(0))
    device = types.SimpleNamespace(peripherals={"1": object()})
    monkeypatch.setattr(bridge.control, "device", lambda _: device)

    def give_up(_: float) -> None:
        raise Stop

    monkeypatch.setattr(bridge.time, "sleep", give_up)
    with pytest.raises(Stop):
        watch.run()
    return waits, found


def test_ring_is_read_when_the_bus_tells_and_seldom_behind_that(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
    monkeypatch: Any,
) -> None:
    waits, found = _ring_loop(bridge, changes, monkeypatch, [False, True, False], [True, False])
    quiet, blind = bridge.RingWatch.QUIET_SECS, bridge.RingWatch.BLIND_SECS
    assert waits == [(quiet, blind)] * 3 and quiet > blind == 1
    assert found == []  # the press was told of


def test_a_press_that_the_bus_did_not_tell_of_is_noted(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
    monkeypatch: Any,
) -> None:
    _, found = _ring_loop(bridge, changes, monkeypatch, [False, False, True], [False, False])
    assert found == ["ring"]


def test_a_home_without_locks_is_asked_for_them_once_a_minute(
    bridge: types.ModuleType,  # noqa: F811
    monkeypatch: Any,
) -> None:
    watch = bridge.RingWatch()

    def unknown(_: str) -> None:
        raise RuntimeError("get_device: Unknown device 'schlage' (code 4)")

    monkeypatch.setattr(bridge.control, "device", unknown)
    assert watch._scan_locks() is False
    assert bridge.RingWatch.NO_LOCK_SECS == 60 > bridge.RingWatch.LOCK_SECS

    def away(_: str) -> None:
        raise OSError("the bus is away")

    monkeypatch.setattr(bridge.control, "device", away)
    assert watch._scan_locks() is True  # not known: asked again soon

    def starting(_: str) -> None:
        raise RuntimeError("get_device: not ready (code 1)")

    monkeypatch.setattr(bridge.control, "device", starting)
    assert watch._scan_locks() is True  # another error says nothing about the locks
    lock = types.SimpleNamespace(
        peripheral_type=1, variables={"locked": types.SimpleNamespace(value="1")}
    )
    monkeypatch.setattr(
        bridge.control, "device", lambda _: types.SimpleNamespace(peripherals={"9": lock})
    )
    assert watch._scan_locks() is True
    assert watch.locks[0]["state"] == "locked"


def test_brilliant_locks_off_never_asks_the_bus_for_locks(
    bridge: types.ModuleType,  # noqa: F811
    monkeypatch: Any,
    capsys: Any,
) -> None:
    watch = bridge.RingWatch()
    asked: list[str] = []
    lock = types.SimpleNamespace(
        peripheral_type=1, variables={"locked": types.SimpleNamespace(value="1")}
    )

    def device(name: str) -> Any:
        asked.append(name)
        return types.SimpleNamespace(peripherals={"9": lock})

    monkeypatch.setattr(bridge.control, "device", device)
    settings: dict[str, str] = {}
    monkeypatch.setattr(bridge.common, "read_settings", lambda: settings)
    watch._read_locks()  # the default: on
    assert asked == ["schlage"] and len(watch.locks) == 1
    assert watch.next_lock <= time.time() + bridge.RingWatch.LOCK_SECS
    assert "Brilliant's locks" not in capsys.readouterr().out  # the default is not news
    settings["BRILLIANT_LOCKS"] = "0"
    watch.follow()  # the settings file was written
    assert watch.next_lock == 0  # read at the next turn of the loop
    watch._read_locks()
    assert asked == ["schlage"]  # not asked again
    assert watch.locks == [] and watch.next_lock == float("inf")
    assert "off (BRILLIANT_LOCKS=0)" in capsys.readouterr().out
    settings["BRILLIANT_LOCKS"] = "1"
    watch.follow()
    watch._read_locks()
    assert asked == ["schlage", "schlage"] and len(watch.locks) == 1
    assert "read again" in capsys.readouterr().out

    def broken() -> dict[str, str]:
        raise OSError("no settings")

    monkeypatch.setattr(bridge.common, "read_settings", broken)
    watch.follow()
    assert watch.want_locks is True  # unreadable settings: the default
    assert "ring.follow()" in BRIDGE  # follow_settings calls it when a settings file is written


def test_the_brilliant_locks_switch_is_on_by_default_and_restarts_nothing(
    mqtt_mod: types.ModuleType,  # noqa: F811
    kiosk: Any,  # noqa: F811
) -> None:
    k = kiosk(_gangs())
    k.publish_discovery()
    assert _published(k, f"homeassistant/switch/{k.node}/brilliant_locks/config")
    type(k)._poll_display(k)
    state = f"{k.base}/brilliant_locks"
    assert _published(k, state) == ["ON"]
    message = types.SimpleNamespace(topic=f"{state}/set", payload=b"OFF", retain=False)
    k._on_message(None, None, message)
    assert mqtt_mod.parse_env(Path(mqtt_mod.OVERRIDES).read_text())[0] == {"BRILLIANT_LOCKS": "0"}
    assert mqtt_mod.restarts == []  # the bridge is notified that the file was written
    type(k)._poll_display(k)
    assert _published(k, state) == ["ON", "OFF"]


def test_the_ui_is_told_when_its_answer_about_security_has_changed(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(bridge, "changes", changes)
    bridge.tell_security()
    first = changes.counts["security"]
    bridge.tell_security()
    assert changes.counts["security"] == first  # the same answer: not a word
    with bridge.ring.lock:
        bridge.ring.alarm = {"id": "2", "name": "Alarm", "mode": 3, "state": "armed_away"}
    bridge.tell_security()
    assert changes.counts["security"] == first + 1
    bridge.health.publish()  # the health check, and a disarm that was or was not accepted
    assert changes.counts["security"] == first + 1
    with bridge.health.lock:
        bridge.health.last_disarm = "not_accepted"
    bridge.health.publish()
    assert changes.counts["security"] == first + 2
    assert (
        "threading.Timer(LOCKOUT_SECS + 1, tell_security)" in BRIDGE
    )  # the pause ends without an event


# ---------- the UI's question ----------
@pytest.fixture
def ask(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
    monkeypatch: Any,
    socket_enabled: None,
) -> Iterator[Any]:
    monkeypatch.setattr(bridge, "changes", changes)
    with _bridge(bridge) as asked:
        yield asked


def test_the_ui_is_answered_when_something_it_shows_has_changed(ask: Any, changes: Any) -> None:
    changes.HOLD_SECS = 5
    status, first = ask("GET", "/changes", UI)
    assert status == 200
    assert first == {
        "counts": {"display": 0, "settings": 0, "load": 0, "security": 0},
        "told": {"display": True, "settings": True, "load": True, "security": True},
    }
    changes.mark("motion")  # not the UI's
    threading.Timer(0.1, changes.mark, ("display",)).start()
    start = time.monotonic()
    status, second = ask("GET", "/changes?display=0&settings=0&load=0&security=0", UI)
    assert 0.08 < time.monotonic() - start < 4
    assert second["counts"] == {"display": 1, "settings": 0, "load": 0, "security": 0}
    # A count the UI does not have, or one that is not a number: answered at once.
    start = time.monotonic()
    assert ask("GET", "/changes?display=1&settings=0", UI)[1]["counts"]["display"] == 1
    assert ask("GET", "/changes?display=x&settings=0&load=0&security=0", UI)[0] == 200
    assert time.monotonic() - start < 2


def test_the_ui_is_answered_anyway_after_a_while_and_learns_who_is_not_told(
    ask: Any, changes: Any
) -> None:
    changes.HOLD_SECS = 0.1
    changes.source("bus", False)
    start = time.monotonic()
    answer = ask("GET", "/changes?display=0&settings=0&load=1&security=0", UI)[1]
    assert 0.08 < time.monotonic() - start < 4
    assert answer["told"] == {"display": True, "settings": True, "load": False, "security": True}
    # A source that is lost ends the held request, so the UI polls again at once.
    changes.source("bus", True)
    changes.HOLD_SECS = 30
    counts = "&".join(f"{k}={changes.counts[k]}" for k in changes.UI)
    threading.Timer(0.1, changes.source, ("bus", False)).start()
    start = time.monotonic()
    answer = ask("GET", f"/changes?{counts}", UI)[1]
    assert time.monotonic() - start < 5 and answer["told"]["load"] is False


# ---------- the MQTT service ----------
def test_the_mqtt_service_waits_for_a_change_instead_of_a_second(
    bridge: types.ModuleType,  # noqa: F811
    mqtt_mod: types.ModuleType,  # noqa: F811
    kiosk: Any,  # noqa: F811
    monkeypatch: Any,
) -> None:
    k = kiosk(_gangs())
    asked: list[tuple[Any, float, float]] = []

    class Told(bridge.Changes):  # type: ignore[name-defined, misc]
        def wait(self, seen: Any, kinds: Any, quiet: float, blind: float) -> dict[str, int]:
            asked.append((kinds, round(quiet, 1), blind))
            return {"load": 1}

    slept: list[float] = []
    monkeypatch.setattr(mqtt_mod.time, "sleep", slept.append)
    assert k.reader is None  # an older bridge, or the tests: a look every second, as it always was
    assert k._wait() is False and slept == [1]
    kinds = ("load", "motion", "display", "settings")
    k.reader = Told().reader(kinds)
    assert k._wait() is True  # woken by a word
    assert k._wait() is False  # the same counts: the time to look anyway had come
    k.motion_until = time.time() + 3  # a movement is said to be over then: that needs a look
    k._wait()
    k.motion_until, k.look_again = 0.0, time.time() + 2  # and once more after a change has settled
    k._wait()
    assert asked == [
        (kinds, 10, 1),
        (kinds, 10, 1),
        (kinds, 3.0, 1),
        (kinds, 2.0, 1),
    ]
    # LOAD_POLL_SECS sets the fallback poll: 1 to 60 seconds, and the default for anything else.
    k.look_again = 0.0
    polls = []
    for value in ("1", "2.5", "0", "600", "", "often", "nan"):
        k.env = {"LOAD_POLL_SECS": value}
        polls.append(k._quiet_secs())
    assert polls == [1.0, 2.5, 1.0, 60.0, 10.0, 10.0, 10.0]
    k.env = {"LOAD_POLL_SECS": "3"}
    k._wait()
    assert asked[-1] == (kinds, 3.0, 1)
    k.env = {}
    assert k._quiet_secs() == k.QUIET_SECS == 10
    # Another integration has the loads and the movement: then only what the kiosk itself decides.
    source = (ROOT / "kiosk" / "ha-kiosk-mqtt.py").read_text(encoding="utf-8")
    assert (
        'changes.reader(("display", "settings", "night") if self.kiosk_only else self.KINDS)'
        in source
    )


def test_a_state_that_changed_without_a_word_is_found(mqtt_mod: types.ModuleType) -> None:  # noqa: F811
    found = mqtt_mod.KioskMqtt._found
    off, on = '{"state": "OFF"}', '{"state": "ON"}'
    assert found({"load/state": off}, {"load/state": on}) == ["load"]
    assert found({"load_2/state": off}, {"load_2/state": on, "load/state": off}) == ["load"]
    assert (
        found({}, {"load/state": on}) == []
    )  # not known before: the first look, or HA asked again
    assert (
        found({"load_power": "3"}, {"load_power": "9"}) == []
    )  # the bus sends no notification for small ones
    assert found({"display_state": "awake"}, {"display_state": "dim"}) == ["display"]
    assert (
        found(
            {"display_state": "awake", "motion": "OFF"}, {"display_state": "awake", "motion": "ON"}
        )
        == []
    )


def test_the_loop_notes_what_it_found_by_the_clock_and_looks_again_after_a_word(
    bridge: types.ModuleType,  # noqa: F811
    mqtt_mod: types.ModuleType,  # noqa: F811
    kiosk: Any,  # noqa: F811
    monkeypatch: Any,
) -> None:
    k = kiosk(_gangs())
    gathered: list[float] = []
    monkeypatch.setattr(mqtt_mod.time, "sleep", gathered.append)
    off, on = '{"state": "OFF"}', '{"state": "ON"}'
    states = iter([off, off, on, on, off])
    # The first answer counts as a word (the loop knew nothing); then: the clock, a word, the clock.
    woken = iter([False, False, True, False])
    found: list[str] = []

    class Told(bridge.Changes):  # type: ignore[name-defined, misc]
        count = 0

        def wait(self, seen: Any, kinds: Any, quiet: float, blind: float) -> dict[str, int]:
            try:
                self.count += next(woken)
            except StopIteration:
                raise Stop from None
            return {"load": self.count}

        def found(self, kind: str, seen: Any) -> None:
            found.append(kind)

    k.reader = Told().reader(k.KINDS)
    compared: list[Any] = []
    real = k._found
    monkeypatch.setattr(k, "_found", lambda b, a: (compared.append(a), real(b, a))[1])
    again: list[float] = []

    def poll() -> None:
        again.append(k.look_again)
        k.last["load/state"] = next(states)

    monkeypatch.setattr(k, "_poll", poll)
    with pytest.raises(Stop):
        k._poll_loop()
    # Reads: two at the start; a fallback poll that finds ON unannounced; one after a notification; a fallback poll that finds OFF.
    assert found == ["load", "load"]
    assert all(
        after is not k.last for after in compared
    )  # the MQTT thread changes k.last meanwhile
    assert again[0] == 0 < again[1] == again[2] < again[3] == again[4]  # set anew by each word
    # It looked at once after the first word. The second came right after it, as in a dimming: gathered.
    assert gathered == [k.GATHER_SECS]


# ---------- Bluetooth ----------
def test_an_imx6_panel_listens_less_for_as_long_as_it_is_set(
    bridge: types.ModuleType,  # noqa: F811
    scan: Any,  # noqa: F811
    radio: Radio,  # noqa: F811
    monkeypatch: Any,
    capsys: Any,
) -> None:
    monkeypatch.setattr(bridge.common, "backlight_max", lambda *_: 15)
    cfg = _settings(bridge, monkeypatch)
    scan.follow()
    assert (radio.config, radio.commands) == (STOCK, []) and not Path(scan.STATE).exists()
    cfg["BLUETOOTH_SCAN_LESS"] = "1"
    scan.follow()
    scan.follow()  # every time a settings file is written
    scan.view(True)  # live video changes nothing here, neither when it opens nor when it closes
    scan.view(False)
    # Only the kernel's values: it starts its scan anew with them. Not a command to the controller.
    assert (radio.config, radio.commands, radio.scan) == (QUIET, [], STOCK)
    assert json.loads(Path(scan.STATE).read_text()) == list(STOCK)
    assert capsys.readouterr().out.count("Bluetooth scanning reduced") == 1
    cfg["BLUETOOTH_SCAN_LESS"] = "0"
    scan.follow()
    assert (radio.config, radio.commands) == (STOCK, []) and not Path(scan.STATE).exists()


def test_a_bridge_that_stops_gives_an_imx6_its_values_back_and_takes_them_again_at_its_start(
    bridge: types.ModuleType,  # noqa: F811
    scan: Any,  # noqa: F811
    radio: Radio,  # noqa: F811
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(bridge.common, "backlight_max", lambda *_: 15)
    _settings(bridge, monkeypatch, BLUETOOTH_SCAN_LESS="1")
    scan.follow()
    assert radio.config == QUIET
    scan.restore()  # at the stop, and at the start after a crash
    assert (radio.config, radio.commands) == (STOCK, []) and not Path(scan.STATE).exists()
    scan.follow()
    assert radio.config == QUIET
    main = BRIDGE[BRIDGE.index("def main():") :]
    assert main.index("bluetooth_scan.restore()") < main.index("target=follow_settings")
    follow = BRIDGE[BRIDGE.index("def follow_settings():") : BRIDGE.index("def watch_motion():")]
    assert 'changes.reader(("settings",))' in follow and "bluetooth_scan.follow()" in follow


def test_an_i350_is_left_alone_by_that_setting(
    bridge: types.ModuleType,  # noqa: F811
    scan: Any,  # noqa: F811
    radio: Radio,  # noqa: F811
    monkeypatch: Any,
) -> None:
    _settings(bridge, monkeypatch, BLUETOOTH_SCAN_LESS="1")  # the scan fixture is an i350
    scan.follow()
    assert (radio.config, radio.commands) == (STOCK, []) and not Path(scan.STATE).exists()


def test_values_that_the_kernel_refuses_leave_bluetooth_as_it_is(
    bridge: types.ModuleType,  # noqa: F811
    scan: Any,  # noqa: F811
    radio: Radio,  # noqa: F811
    monkeypatch: Any,
    capsys: Any,
) -> None:
    monkeypatch.setattr(bridge.common, "backlight_max", lambda *_: 15)
    _settings(bridge, monkeypatch, BLUETOOTH_SCAN_LESS="1")
    radio.refuse_config = True
    scan.follow()
    assert radio.config == STOCK
    assert "Bluetooth stays as it is (BLUETOOTH_SCAN_LESS)" in capsys.readouterr().out


@pytest.mark.parametrize(("maximum", "offered"), [(15, True), (1023, False)])
def test_only_an_imx6_offers_the_switch_and_it_is_off(
    mqtt_mod: types.ModuleType,  # noqa: F811
    kiosk: Any,  # noqa: F811
    monkeypatch: Any,
    maximum: int,
    offered: bool,
) -> None:
    monkeypatch.setattr(mqtt_mod.common, "backlight_max", lambda *_: maximum)
    k = kiosk(_gangs())
    k.publish_discovery()
    configs = _published(k, f"homeassistant/switch/{k.node}/bluetooth_scan_less/config")
    assert bool(configs) is offered
    type(k)._poll_display(k)
    state = f"{k.base}/bluetooth_scan_less"
    assert _published(k, state) == (["OFF"] if offered else [])
    if not offered:
        return
    message = types.SimpleNamespace(topic=f"{state}/set", payload=b"ON", retain=False)
    k._on_message(None, None, message)
    assert mqtt_mod.parse_env(Path(mqtt_mod.OVERRIDES).read_text())[0] == {
        "BLUETOOTH_SCAN_LESS": "1"
    }
    assert mqtt_mod.restarts == []  # the bridge is told that the file was written
    type(k)._poll_display(k)
    assert _published(k, state) == ["OFF", "ON"]


# ---------- the screen ----------
LISTEN = """
  var sent = [], kinds = [], timer = null, told = {}, counts = {};
  var listenAgain = { interval: 0, start() { timer = this.interval; } };
  function kindChanged(kind) { kinds.push(kind); }
  var Qt = { callLater(f) { f(); } };
  __ANSWERED__
  var Ha = { answered };
  function XMLHttpRequest() {
    this.open = function (method, url) { sent.push(method + " " + url); };
    this.send = function () { last = this; };
    this.abort = function () {};
  }
  XMLHttpRequest.DONE = 4;
  var last = null;
  function answer(status, body) {
    last.readyState = 4; last.status = status; last.responseText = body === null ? "" : JSON.stringify(body);
    last.onreadystatechange();
  }
"""


def test_the_screen_asks_what_changed_and_tells_its_parts() -> None:
    out: Any = _node(f"""
      {LISTEN.replace("__ANSWERED__", _functions("Ha.qml", "answered"))}
      {_functions("Panel.qml", "listen")}
      var steps = [];
      function step() {{ steps.push({{ kinds: kinds.slice(), told: told, timer: timer }}); kinds = []; }}
      listen();
      answer(200, {{ counts: {{ display: 4, settings: 1, load: 2, security: 9 }},
                    told: {{ display: true, settings: true, load: false, security: true }} }});
      step();
      listen();
      answer(200, {{ counts: {{ display: 5, settings: 1, load: 2, security: 9 }},
                    told: {{ display: true, settings: true, load: false, security: true }} }});
      step();
      listen();
      answer(0, null);                                   // the bridge is away
      step();
      listen();
      answer(404, {{ error: "not found" }});               // an older bridge
      step();
      process.stdout.write(JSON.stringify({{ sent, steps }}));""")
    where = "GET http://127.0.0.1:8765/changes?"
    assert out["sent"][0] == where  # it knows nothing yet: answered at once
    assert out["sent"][1] == where + "display=4&settings=1&load=2&security=9"
    assert out["sent"][2] == where + "display=5&settings=1&load=2&security=9"
    told = {"display": True, "settings": True, "load": False, "security": True}
    first, second, away, older = out["steps"]
    assert first == {
        "kinds": ["display", "settings", "load", "security"],
        "told": told,
        "timer": 50,
    }
    assert second == {"kinds": ["display"], "told": told, "timer": 50}
    # Without the bridge everything is looked for by the clock, and it is asked again after 5 s.
    assert away == {"kinds": [], "told": {}, "timer": 5000}
    assert older == {"kinds": [], "told": {}, "timer": 5000}


def test_the_screens_timers_only_run_for_what_it_is_not_told_of() -> None:
    main = (NATIVE / "main.qml").read_text(encoding="utf-8")
    panel = (NATIVE / "Panel.qml").read_text(encoding="utf-8")
    doorbell = (NATIVE / "Doorbell.qml").read_text(encoding="utf-8")
    assert "running: !destinations.moving && (!Panel.told.display || wakeLook.running)" in main
    assert (
        "interval: 5000; running: !destinations.moving && !Panel.told.settings; repeat: true"
        in main
    )
    assert 'if (kind === "settings") win.readSettings();' in main
    assert 'else if (kind === "display") win.readDisplay(true);' in main
    assert (
        "interval: 1500; repeat: true; running: !Panel.told.security; triggeredOnStart: true"
        in doorbell
    )
    assert 'function onKindChanged(kind) { if (kind === "security") db.pollRing(); }' in doorbell
    assert "interval: panel.noLoad < 40 && !panel.told.load ? 3000 : 60000" in panel
    assert 'onKindChanged: if (kind === "load") loadChanged()' in panel
    assert re.search(r"Component\.onCompleted: \{.*?refresh\(\);\s+listen\(\);\s+\}", panel, re.S)
    # A touch on the dark screen reads the state for three seconds, should the word of the waking not come.
    assert "MouseArea { anchors.fill: parent; onPressed: wakeLook.restart() }" in main
    assert "Timer { id: wakeLook; interval: 3000 }" in main
    shut = main[main.index("id: shut") :]
    assert (
        '|| win.displayState === "photos" || justWoken.running' in shut[: shut.index("MouseArea")]
    )


@pytest.mark.parametrize(
    ("before", "state", "touched", "shut"),
    [
        ("asleep", "awake", True, True),  # the second tap of a double tap presses nothing
        ("asleep", "awake", False, False),  # movement or the doorbell woke it: a tap works at once
        ("asleep", "asleep", True, False),
        ("awake", "dim", True, False),
    ],
)
def test_touches_rest_for_a_moment_after_a_touch_woke_the_screen(
    before: str, state: str, touched: bool, shut: bool
) -> None:
    assert _node(f"""
      var order = [], lastPage = "", wakeLook = {{ running: {str(touched).lower()} }};
      var justWoken = {{ running: false, restart() {{ this.running = true; order.push("rest"); }} }};
      var win = {{ get displayState() {{ return "{before}"; }}, set displayState(s) {{ order.push(s); }} }};
      var Ha = {{ readFile() {{ return "{state}"; }} }};
      {_functions("main.qml", "readDisplay")}
      readDisplay(false);
      process.stdout.write(JSON.stringify([justWoken.running, order]));
    """) == [shut, (["rest"] if shut else []) + ([state] if state != before else [])]


def test_the_display_state_and_the_page_are_read_as_before() -> None:
    out: Any = _node(f"""
      var files = {{ "/run/ha-kiosk-display/state": "asleep\\n", "/run/ha-kiosk-display/page": "" }}, reads = [];
      var Ha = {{ readFile(path) {{ reads.push(path.split("/").pop()); return files[path]; }} }};
      var win = {{ displayState: "awake", current: 0, openDestination(p) {{ this.current = parseInt(p); }} }}, lastPage = "";
      {_functions("main.qml", "readDisplay")}
      var steps = [];
      function step() {{ steps.push([win.displayState, win.current, reads.join(",")]); reads = []; }}
      readDisplay(false); step();
      files["/run/ha-kiosk-display/state"] = ""; readDisplay(false); step();   // read while it is written
      files["/run/ha-kiosk-display/page"] = "2\\n"; readDisplay(true); step();
      win.current = 1; readDisplay(true); step();                             // not pulled back
      process.stdout.write(JSON.stringify(steps));""")
    assert out == [
        ["asleep", 0, "state"],
        ["asleep", 0, "state"],
        ["asleep", 2, "state,page"],
        ["asleep", 1, "state,page"],
    ]


def test_the_settings_are_read_from_each_file_once() -> None:
    out: Any = _node(f"""
      var reads = [], files = {{
        "/var/lib/ha-kiosk/overrides.env": 'TEXT_SCALE="1.25"\\n',
        "/etc/ha-kiosk/kiosk.env": 'TEXT_SCALE=1.0\\nTAB_LABELS=on\\nCLOCK_WEIGHT=bold\\n' }};
      var Ha = {{ readFile(path) {{ reads.push(path); return files[path]; }}, settings() {{}} }};
      var Font = {{ Normal: 50, DemiBold: 63, Bold: 75, Light: 25 }};
      var Theme = {{ textScale: 1, clockWeight: 25 }}, win = {{ tabLabelsMode: "auto", readNav() {{}} }};
      {_functions("main.qml", "readSettings")}
      readSettings();
      process.stdout.write(JSON.stringify([Theme.textScale, win.tabLabelsMode, Theme.clockWeight, reads.length]));""")
    assert out == [1.25, "on", 75, 2]


def test_the_clocks_tick_at_the_full_minute() -> None:
    minute = (NATIVE / "Minute.qml").read_text(encoding="utf-8")
    body = re.search(r"function set\(\) (\{.*\})\n", minute)
    assert body
    out: Any = _node(f"""
      var at = new Date(2026, 11, 30, 5, 59, 42, 300), now = null, interval = 0;
      var RealDate = Date;
      Date = function () {{ return at; }};
      (function () {body[1]})();
      process.stdout.write(JSON.stringify([interval, new RealDate(at.getTime() + interval).getSeconds()]));""")
    assert out == [17750, 0]  # 17.7 s to the minute, and a little past it
    assert (
        "onRunningChanged: if (running) set()" in minute
    )  # a screensaver that opens shows the time of now
    for name, running, now in (
        ("Hero.qml", "true", "property date now: minute.now"),
        ("SaverForeground.qml", "front.active", "return minute.now;"),
    ):
        text = (NATIVE / name).read_text(encoding="utf-8")
        assert f"Minute {{ id: minute; running: {running} }}" in text
        assert now in text
        assert "interval: 1000" not in text


# ---------- waking at once ----------
DISPLAY = (ROOT / "kiosk" / "ha-kiosk-display.sh").read_text(encoding="utf-8")


def test_the_wait_of_an_idle_screen_is_marked_and_no_other(tmp_path: Path) -> None:
    script = f"""
EVENT_BYTES=16; TOUCH=/dev/null; WAKE=0; touch_said=
timeout() {{ echo "[$KIOSK_WAIT]" >> '{tmp_path}/did'; return 124; }}
{_function("touched_within")}
touched_within 2 idle; touched_within 30; touched_within 2 idle
"""
    assert _run(script).stderr == ""
    assert (tmp_path / "did").read_text().split() == ["[idle]", "[]", "[idle]"]
    assert DISPLAY.count("while ! touched_within 2 idle && ! wake_requested; do") == 1
    assert (
        'while touched_within "$1" || wake_requested; do' in DISPLAY
    )  # the lit screen's wait: never ended


def test_waking_takes_full_speed_first_and_does_not_pause(tmp_path: Path) -> None:
    script = f"""
BL='{tmp_path}'; STATE_DIR='{tmp_path}'; DIM_LEVEL=4; CPU_AWAKE_GOV=fast; CPU_IDLE_GOV=calm; CPU_SLEEP_GOV=slow
did() {{ echo "$*" >> '{tmp_path}/did'; }}
levels() {{ did levels; echo '15 5'; }}
set_gov() {{ did "gov $1"; }}
set_gpu() {{ did "gpu $1"; }}
raw_level() {{ echo "$1"; }}
sleep() {{ did "sleep $1"; }}
{_function("set_state")}
set_state awake > /dev/null; did "state $(cat '{tmp_path}/state')"; set_state asleep > /dev/null
"""
    assert _run(script.replace("/sys/class/graphics/fb0", str(tmp_path))).stderr == ""
    did = (tmp_path / "did").read_text().splitlines()
    assert did[:2] == ["gov fast", "gpu awake"]  # the rest of the waking runs at full speed
    assert "sleep 1" not in did  # the lit screen is not deaf for a second
    assert did[did.index("state awake") + 1 :] == [
        "gpu asleep",
        "gov slow",
    ]  # going dark: as before


@pytest.fixture
def proc(bridge: types.ModuleType, tmp_path: Path, monkeypatch: Any) -> Any:  # noqa: F811
    """A /proc and a display state for nudge_display; add(pid, comm, *environ) makes a process."""
    common = bridge.common
    monkeypatch.setattr(common, "PROC", str(tmp_path / "proc"))
    monkeypatch.setattr(common, "DISPLAY_STATE", str(tmp_path / "state"))
    (tmp_path / "proc" / "self").mkdir(parents=True)
    (tmp_path / "state").write_text("asleep\n")
    common.killed, common.naps = [], []
    monkeypatch.setattr(common.os, "kill", lambda pid, sig: common.killed.append((pid, sig)))
    monkeypatch.setattr(common.time, "sleep", common.naps.append)

    def add(pid: int, comm: str, *environ: str, exe: str = "/usr/bin/timeout.coreutils") -> None:
        (tmp_path / "proc" / str(pid)).mkdir()
        (tmp_path / "proc" / str(pid) / "exe").symlink_to(exe)
        (tmp_path / "proc" / str(pid) / "comm").write_text(comm + "\n")
        (tmp_path / "proc" / str(pid) / "environ").write_bytes("\0".join(environ).encode() + b"\0")

    common.add, common.state = add, tmp_path / "state"
    return common


def test_the_idle_wait_is_ended_at_once_and_only_that_one(proc: Any) -> None:
    proc.add(
        700, "timeout", "PATH=/bin", "KIOSK_WAIT="
    )  # the wait of a lit screen: how long it is unused
    proc.add(701, "head", "KIOSK_WAIT=idle")  # its reader: timeout ends that itself
    proc.add(702, "timeout", "PATH=/bin", "KIOSK_WAIT=idle", "TZ=EST5EDT")
    proc.add(703, "timeout", "NOT_KIOSK_WAIT=idle", "KIOSK_WAIT=idler")
    (Path(proc.PROC) / "704").mkdir()  # a process that ended while it was looked at
    assert proc.idle_wait() == 702
    proc.nudge_display()
    assert proc.killed == [(702, proc.signal.SIGALRM)]  # what timeout gets when the time is up
    assert proc.naps == []


@pytest.mark.parametrize("exe", ["/bin/busybox.nosuid", "/bin/busybox", "/usr/bin/toybox"])
def test_a_timeout_that_is_not_gnus_is_left_alone(proc: Any, exe: str) -> None:
    """BusyBox's is a watcher beside the wait: without it the wait has no time limit."""
    proc.add(702, "timeout", "KIOSK_WAIT=idle", exe=exe)
    proc.nudge_display()
    assert proc.killed == []


@pytest.mark.parametrize("state", ["awake", ""])
def test_a_lit_screen_is_never_nudged(proc: Any, state: str) -> None:
    proc.add(702, "timeout", "KIOSK_WAIT=idle")
    proc.state.write_text(state)
    proc.nudge_display()
    assert (proc.killed, proc.naps) == ([], [])


def test_between_two_waits_it_tries_for_a_moment_and_then_lets_it_be(proc: Any) -> None:
    proc.nudge_display()
    assert proc.killed == []
    assert proc.naps == [proc.NUDGE_RETRY_SECS] * proc.NUDGE_TRIES
    assert proc.NUDGE_RETRY_SECS * proc.NUDGE_TRIES <= 1
    proc.state.unlink()  # no display service: nothing to nudge, and no error
    proc.nudge_display()
    assert len(proc.naps) == proc.NUDGE_TRIES


def test_a_wake_request_and_a_movement_both_end_the_wait(
    bridge: types.ModuleType,  # noqa: F811
    changes: Any,
    proc: Any,
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    proc.add(702, "timeout", "KIOSK_WAIT=idle")
    monkeypatch.setattr(proc.subprocess, "run", lambda *a, **k: None)
    proc.wake_screen()  # the doorbell, the Wake button, POST /wake
    assert proc.killed == [(702, proc.signal.SIGALRM)]
    proc.killed.clear()
    _movement(bridge, changes, monkeypatch, tmp_path, ["0", "1", "1", "0", "1"], [True] * 5)
    assert (
        proc.killed == [(702, proc.signal.SIGALRM)] * 2
    )  # each time a movement began, not while it lasts


# ---------- one reader ----------
def test_a_reader_knows_which_kinds_it_was_woken_for(changes: Any) -> None:
    missed: list[str] = []
    changes.found = lambda kind, seen: missed.append(kind)
    reader = changes.reader(("load", "display"))
    reader.found(
        "load"
    )  # before its first wait: it knew nothing, so that look is not one by the clock
    assert reader.wait(5) is True and reader.told == {
        "load",
        "display",
    }  # the first answer: all of them
    changes.mark("display")
    assert reader.wait(5) is True and reader.told == {"display"}
    reader.found("display")  # the word had come
    reader.found("load")  # nobody told of that one, though the same wait was woken
    assert missed == ["load"]
    assert reader.wait(0.05, 0.05) is False and reader.told == set()
    reader.found("display")
    assert missed == ["load", "display"]


def test_a_source_that_says_the_same_again_wakes_nobody(changes: Any) -> None:
    woken: list[bool] = []
    changes.cv.notify_all = lambda: woken.append(True)
    changes.source("files", True)  # it was telling already
    assert woken == []
    changes.source("files", False)
    assert woken == [True]


def test_the_tiles_are_asked_at_steps_of_the_scroll_and_never_too_late() -> None:
    theme = (NATIVE / "Theme.qml").read_text(encoding="utf-8")
    step = re.search(r"    function step\(scrolled, window\) \{.*?\n    \}\n", theme, re.S)
    in_view = re.search(
        r"    function inView\(top, height, scrolled, window\) \{.*?\n    \}\n", theme, re.S
    )
    assert step and in_view
    out: Any = _node(f"""
      {step[0]} {in_view[0]}
      var window = 1280, steps = new Set(), late = 0;
      for (var y = -200; y <= 4000; y++) {{
        var s = step(y, window);
        steps.add(s);
        if (s > y || y - s >= window / 8) late++;
        // What shows on the screen at this pixel of the scroll is counted as in sight at its step.
        for (var top = y - 300; top <= y + window; top += 97)
          if (top + 300 > y && top < y + window && !inView(top, 300, s, window)) late++;
      }}
      process.stdout.write(JSON.stringify([steps.size, late, step(500, 0)]));""")
    # 28 steps for 4,200 pixels of scrolling, none of them late; and a page that has no size yet.
    assert out == [28, 0, 500]
    for name in ("Page.qml", "MusicPage.qml", "SecurityApp.qml"):
        text = (NATIVE / name).read_text(encoding="utf-8")
        assert "readonly property real scrolled: Theme.step(contentY, height)" in text
        assert "page.contentY, page.height)" not in text


def test_the_levels_are_written_only_when_they_change(tmp_path: Path) -> None:
    loop = _function("ambient_loop")
    assert 'if [ "$awake $saver" != "$last" ] || [ ! -s "$STATE_DIR/levels" ]; then' in loop
    writes = tmp_path / "writes"
    script = f"""
STATE_DIR='{tmp_path}'; BL='{tmp_path}'; AMBIENT_SECS=0; echo 5 > '{tmp_path}/brightness'
raw_level() {{ echo "$1"; }}
python3() {{ printf '5 4 a\\n5 4 b\\n6 4 c\\n6 4 d\\n'; }}
mv() {{ echo moved >> '{writes}'; command mv "$@"; }}
sleep() {{ exit 0; }}
{loop}
ambient_loop
"""
    assert _run(script).stderr == ""
    assert writes.read_text().split() == ["moved", "moved"]  # four readings, two different ones
    assert (tmp_path / "levels").read_text() == "6 4\n"


def test_a_tap_on_the_wall_is_asked_for_at_once_and_a_dimming_is_gathered() -> None:
    panel = (NATIVE / "Panel.qml").read_text(encoding="utf-8")
    timer = re.search(
        r"Timer \{ id: loadSoon; interval: (\d+); property bool more: false\n\s+onTriggered: (.*) \}\n",
        panel,
    )
    assert timer and timer[1] == "300"
    out: Any = _node(f"""
      var asked = 0, more = false;
      function refresh() {{ asked++; }}
      var panel = {{ refresh }};
      var loadSoon = {{ running: false, get more() {{ return more; }}, set more(v) {{ more = v; }},
        restart() {{ this.running = true; }}, fire() {{ this.running = false; {timer[2]} }} }};
      {_functions("Panel.qml", "loadChanged")}
      var steps = [];
      loadChanged(); steps.push(asked);                      // a tap on the wall: at once
      loadSoon.fire(); steps.push(asked);                    // nothing followed: not asked again
      loadChanged(); steps.push(asked);                      // a dimming begins: at once
      for (var i = 0; i < 6; i++) loadChanged();             // its steps, each within 0.3 s of the last
      steps.push(asked);
      loadSoon.fire(); steps.push(asked);                    // they have stopped coming: once more
      loadSoon.fire(); steps.push(asked);
      process.stdout.write(JSON.stringify(steps));""")
    assert out == [1, 1, 2, 2, 3, 3]
