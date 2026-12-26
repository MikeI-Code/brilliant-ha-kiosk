"""A strip bound to a BLE-mesh light keeps working while Home Assistant reads it as "unknown".

brilliant-mqtt holds a mesh light's state at unknown for 80 s after each command, until it has
confirmed the write (seen on a 2-gang panel, Brilliant OS v26.11.18.1). The light itself switches
at once, so the strip must keep toggling from its own last command instead of refusing the tap.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
CONFIRM_S = 80  # brilliant-mqtt's MESH_CONFIRM_SECONDS


def _strips():
    spec = importlib.util.spec_from_file_location("strips", ROOT / "kiosk" / "strips.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class MeshLight:
    """HA view of a mesh light: real state flips at once, HA shows unknown until confirmed."""

    def __init__(self, clock: list[float], on: bool = False) -> None:
        self.clock, self.on, self.pending_until = clock, on, -1.0
        self.calls: list[str] = []

    def state(self) -> tuple[str, int]:
        if self.clock[0] < self.pending_until:
            return "unknown", 1000 if self.on else 0
        return ("on", 1000) if self.on else ("off", 0)

    def _command(self, on: bool, name: str) -> None:
        self.on, self.pending_until = on, self.clock[0] + CONFIRM_S
        self.calls.append(name)

    def turn_on(self, level: int | None = None) -> None:
        self._command(True, "on")

    def turn_off(self) -> None:
        self._command(False, "off")


def _strip(on: bool = False):
    mod = _strips()
    clock = [1000.0]
    light = MeshLight(clock, on)
    return (
        mod,
        clock,
        light,
        mod.HaLightStrip(None, light, report=lambda _m: None, clock=lambda: clock[0]),
    )


def test_taps_during_confirmation_window_keep_toggling() -> None:
    _, clock, light, strip = _strip(on=False)
    strip.toggle()  # off -> on; HA now reads unknown for 80 s
    clock[0] += 5
    strip.toggle()  # still unknown: must turn it off, not refuse
    clock[0] += 5
    strip.toggle()
    assert light.calls == ["on", "off", "on"]
    assert light.on is True


def test_level_during_window_follows_own_command() -> None:
    mod, clock, _light, strip = _strip(on=False)
    strip.toggle()
    clock[0] += 3
    assert strip.level() == (1000, mod.FULL)


def test_unknown_without_a_recent_command_still_refuses() -> None:
    mod, clock, light, strip = _strip(on=False)
    strip.toggle()
    clock[0] += mod.PENDING_GRACE_S + 1
    light.pending_until = clock[0] + 10  # unknown for a reason this strip did not cause
    with pytest.raises(ValueError):
        strip.toggle()
    assert light.calls == ["on"]


def test_confirmed_state_wins_after_window() -> None:
    _, clock, light, strip = _strip(on=False)
    strip.toggle()
    clock[0] += CONFIRM_S + 1
    light.on = False  # someone switched it off at the wall meanwhile; HA confirmed it
    strip.toggle()
    assert light.calls == ["on", "on"]


@pytest.mark.parametrize("state", ["unavailable", ""])
def test_a_light_that_is_gone_is_not_taken_for_one_that_is_confirming(state: str) -> None:
    """Right after a tap too: the tap then goes to the panel's own circuit instead."""
    mod, clock, light, _ = _strip(on=False)
    presses: list[bool] = []
    circuit = SimpleNamespace(is_on=lambda: True, switch=presses.append)
    strip = mod.HaLightStrip(circuit, light, report=lambda _m: None, clock=lambda: clock[0])
    strip.toggle()
    clock[0] += 5
    light.state = lambda: (state, 0)
    strip.toggle()
    assert (light.calls, presses) == (["on"], [False])
