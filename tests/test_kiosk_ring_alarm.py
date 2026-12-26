"""Ring alarm: a home whose Ring account lists more than one base station shows one alarm.

Brilliant's Ring device can hold several security systems (a replaced base station stays listed
and reports no mode). The bridge took whichever it read last, so the alarm changed between them on
every reading, once a second: two log lines a second, and a Ring alarm sensor in Home Assistant
that kept changing state.
"""

from __future__ import annotations

import ast
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SECURITY_SYSTEM = 89


def _bridge(lines: list[str], published: list[str]) -> dict[str, Any]:
    """pick_alarm, ALARM_MODES and RingWatch, cut out of the bridge (it imports paho)."""
    src = (ROOT / "kiosk" / "ha-kiosk-bridge.py").read_text(encoding="utf-8")

    def wanted(node: ast.stmt) -> bool:
        if isinstance(node, ast.Assign):
            return any(isinstance(t, ast.Name) and t.id == "ALARM_MODES" for t in node.targets)
        return isinstance(node, ast.FunctionDef | ast.ClassDef) and node.name in (
            "pick_alarm",
            "RingWatch",
        )

    keep = [node for node in ast.parse(src).body if wanted(node)]
    assert len(keep) == 3
    scope: dict[str, Any] = {
        "threading": threading,
        "print": lambda line, flush=False: lines.append(line),
        "mqtt_link": SimpleNamespace(ring_alarm=published.append),
    }
    exec(compile(ast.Module(keep, []), "ha-kiosk-bridge.py", "exec"), scope)  # noqa: S102
    return scope


def _system(mode: str, name: str = "Alarm Base Station") -> SimpleNamespace:
    variables = {
        "current_system_mode": SimpleNamespace(value=mode),
        "display_name": SimpleNamespace(value=name),
    }
    return SimpleNamespace(peripheral_type=SECURITY_SYSTEM, variables=variables)


def test_a_system_that_reports_a_mode_wins_then_the_lowest_id() -> None:
    pick_alarm = _bridge([], [])["pick_alarm"]
    known = {"id": "b", "state": "disarmed"}
    silent = {"id": "a", "state": "unknown"}
    assert pick_alarm([known, silent]) is known
    assert pick_alarm([silent, known]) is known
    other = {"id": "c", "state": "armed_away"}
    assert pick_alarm([other, known]) is known
    assert pick_alarm([silent]) is silent


def test_two_base_stations_show_one_alarm_and_say_so_once() -> None:
    lines: list[str] = []
    published: list[str] = []
    watch = _bridge(lines, published)["RingWatch"]()
    watch.owner = True
    for order in (("old", "new"), ("new", "old")) * 5:  # whichever Brilliant lists first
        systems = {"old": _system("0"), "new": _system("1")}
        watch._scan({pid: systems[pid] for pid in order})
        assert watch.raw_alarm()["id"] == "new"
        assert watch.raw_alarm()["state"] == "disarmed"
    assert lines == ["ring: alarm disarmed"]
    assert set(published) == {"disarmed"}


def test_a_single_alarm_is_followed_as_before() -> None:
    lines: list[str] = []
    published: list[str] = []
    watch = _bridge(lines, published)["RingWatch"]()
    watch.owner = True
    for mode in ("1", "1", "3", "x", "1"):
        watch._scan({"only": _system(mode, name="")})
    assert lines == [
        "ring: alarm disarmed",
        "ring: alarm armed_away",
        "ring: alarm unknown",
        "ring: alarm disarmed",
    ]
    assert published == ["disarmed", "disarmed", "armed_away", "unknown", "disarmed"]
    assert watch.raw_alarm() == {"id": "only", "name": "Doorbell", "mode": 1, "state": "disarmed"}


def test_a_reading_without_a_security_system_keeps_the_last_alarm() -> None:
    lines: list[str] = []
    watch = _bridge(lines, [])["RingWatch"]()
    watch._scan({"only": _system("2")})
    watch._scan({})
    assert watch.raw_alarm()["state"] == "armed_home"
    assert lines == ["ring: alarm armed_home"]
