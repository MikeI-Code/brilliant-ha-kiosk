"""A run of changes from Home Assistant must not leave a service off. systemd starts a unit five
times in ten seconds and refuses the sixth, and Restart=always does not bring back a unit whose
start was refused: the display service would then be gone, and with it dimming, night, and wake
on motion. So the count is cleared before each restart, and changes that come quickly are
collected into one restart."""

from __future__ import annotations

import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import DIMMER
from tests.test_kiosk_ha_settings import DISPLAY, UI, _change, _overrides, _panel, _send, off, on
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)

# The six settings of the display service, as a user who sets up the night would send them.
SIX = [
    ("sleep_start", "22:30"),
    ("sleep_end", "06:30"),
    ("idle_dim_secs", "45"),
    ("night_wake_secs", "20"),
    ("dim_level", "3"),
    ("photo_level", "9"),
]


@pytest.fixture
def panel(mqtt_mod: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    """A panel whose clock the test moves: ``panel.clock[0]`` is time.monotonic() in seconds."""
    k = _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER})
    k.mod.RESTART_GAP = 3.0
    k.clock = [1000.0]
    monkeypatch.setattr(k.mod.time, "monotonic", lambda: k.clock[0])
    k.timers = []  # (seconds, what to call) for each timer that was set; the test fires them

    class Timer:
        daemon = False

        def __init__(self, seconds: float, call: Any) -> None:
            self.set = (seconds, call)

        def start(self) -> None:
            k.timers.append(self.set)

    monkeypatch.setattr(k.mod.threading, "Timer", Timer)
    return k


def test_every_restart_clears_the_units_count_of_starts_first(mqtt_mod: types.ModuleType) -> None:  # noqa: F811
    base: dict[str, str] = {"ALLOW_MIC": "1"}
    cfg = {
        **base,
        "KIOSK_VOICE": "1",
        "KIOSK_INTERCOM": "1",
        "KIOSK_CAPTURE": "1",
        "SLIDER_TARGET_1": "light.a",
    }
    units = (
        "ha-kiosk-display",
        "ha-kiosk",
        *(f"ha-kiosk-{u}.service" for u in ("voice", "intercom", "capture", "sliders")),
    )
    for unit in units:
        commands = mqtt_mod.unit_commands(unit, base, cfg)
        at = next(i for i, c in enumerate(commands) if "restart" in c)
        assert commands[at - 1] == ["systemctl", "reset-failed", unit]


def test_six_quick_changes_restart_the_display_service_twice_not_six_times(panel: Any) -> None:
    for key, payload in SIX:
        _send(panel, key, payload)
        assert _change(panel) == ("applied", key, None)
        panel.clock[0] += 0.4
    assert len(_overrides(panel)) == 6  # all written at once
    assert panel.mod.restarts == DISPLAY  # the first change at once, the others wait
    panel._restart_waiting()
    assert panel.mod.restarts == DISPLAY  # 2.4 s after that restart: not yet
    panel.clock[0] += 1
    panel._restart_waiting()
    assert panel.mod.restarts == DISPLAY * 2  # once, for the five that waited
    panel.clock[0] += 10
    panel._restart_waiting()
    assert panel.mod.restarts == DISPLAY * 2  # nothing waits any more


def test_one_change_is_applied_at_once_and_so_is_the_next_after_the_gap(panel: Any) -> None:
    _send(panel, "dim_level", "3")
    assert panel.mod.restarts == DISPLAY
    panel.clock[0] += 3
    _send(panel, "dim_level", "4")
    assert panel.mod.restarts == DISPLAY * 2
    assert not panel.waiting


def test_a_timer_of_its_own_restarts_what_waits(panel: Any) -> None:
    """Not the poll loop: that waits for Brilliant's bus, as long as it likes. One timer per
    restart that waits, for what is left of the gap."""
    assert panel.timers == []
    _send(panel, "dim_level", "3")
    assert panel.timers == []  # applied at once: nothing to wait for
    panel.clock[0] += 1
    _send(panel, "dim_level", "4")
    assert [seconds for seconds, _ in panel.timers] == [2.0]
    assert panel.mod.restarts == DISPLAY
    panel.clock[0] += 2
    panel.timers[0][1]()  # the timer fires
    assert panel.mod.restarts == DISPLAY * 2
    source = Path(panel.mod.__file__).read_text(encoding="utf-8")
    loop = source[source.index("def _poll_loop") : source.index("def _pub_gangbox")]
    assert "_restart_waiting" not in loop


def test_a_timer_that_is_early_or_fails_comes_back(
    panel: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing else would restart a unit that still waits, and nothing else catches an error on
    the timer's thread."""
    _send(panel, "dim_level", "3")
    panel.clock[0] += 1
    _send(panel, "dim_level", "4")
    panel.clock[0] += 1.9  # the timer fires a moment early
    panel.timers.pop()[1]()
    assert panel.mod.restarts == DISPLAY  # not yet
    assert [round(seconds, 1) for seconds, _ in panel.timers] == [0.1]  # but it comes back
    panel.clock[0] += 0.1

    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("no systemctl")

    panel.mod.subprocess = types.SimpleNamespace(run=broken)
    panel.timers.pop()[1]()  # raises nothing
    assert "mqtt: restart after a wait: no systemctl" in capsys.readouterr().out
    assert panel.timers == []  # nothing waits any more


def test_turning_something_off_never_waits(panel: Any) -> None:
    panel.kiosk_env.write_text("ALLOW_MIC=1\n")
    _send(panel, "kiosk_voice", "ON")
    assert panel.mod.restarts == on("voice")
    panel.mod.restarts.clear()
    _send(panel, "kiosk_voice", "OFF")
    assert panel.mod.restarts == off("voice")  # at once, half a moment after it was turned on
    _send(panel, "kiosk_voice", "ON")
    assert panel.mod.restarts == off("voice")  # back on: that is a start, and waits
    panel.clock[0] += 3
    panel._restart_waiting()
    assert panel.mod.restarts == [*off("voice"), *on("voice")]


def test_what_waits_is_restarted_as_the_settings_are_by_then(panel: Any) -> None:
    """A unit that was turned off while its restart waited is not started again."""
    panel.kiosk_env.write_text("ALLOW_MIC=1\nKIOSK_INTERCOM=1\n")
    _send(panel, "intercom_mic", "ON")
    _send(panel, "intercom_mic", "OFF")  # waits
    _send(panel, "kiosk_intercom", "OFF")  # stops it at once
    panel.mod.restarts.clear()
    panel.clock[0] += 3
    panel._restart_waiting()
    assert panel.mod.restarts == off("intercom")


def test_a_restart_of_the_ui_takes_along_what_waits(panel: Any) -> None:
    """The UI's restart ends this service: a restart that waited here would be forgotten."""
    panel.kiosk_env.write_text("ALLOW_MIC=1\n")
    _send(panel, "kiosk_voice", "ON")
    _send(panel, "dim_level", "3")
    panel.clock[0] += 1
    _send(panel, "dim_level", "4")  # waits
    _send(panel, "kiosk_voice", "OFF")
    _send(panel, "kiosk_voice", "ON")  # waits
    panel.mod.restarts.clear()
    _send(panel, "kiosk_capture", "ON")
    # Capture, then what waited, then the UI last. The UI's restart restarts the display service.
    assert panel.mod.restarts == [*on("capture"), *on("voice"), *UI]
    assert not panel.waiting


def test_a_restart_that_fails_later_is_said(panel: Any, capsys: pytest.CaptureFixture[str]) -> None:
    _send(panel, "dim_level", "3")
    _send(panel, "dim_level", "4")
    assert _change(panel) == ("applied", "dim_level", None)
    refuse = lambda cmd, **_: types.SimpleNamespace(returncode=int("restart" in cmd))  # noqa: E731
    panel.mod.subprocess = types.SimpleNamespace(run=refuse)
    panel.clock[0] += 3
    panel.c.published.clear()
    panel._restart_waiting()
    said = [
        payload
        for topic, payload, _ in panel.c.published
        if topic.endswith("/settings_change/attributes")
    ]
    assert said and '"restart_failed"' in said[-1]  # said at once, not at the next look
    assert _change(panel) == ("applied", "dim_level", "restart_failed")
    assert "systemctl restart ha-kiosk-display: failed" in capsys.readouterr().out
