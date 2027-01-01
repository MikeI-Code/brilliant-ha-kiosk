"""The experimental "Firmware updates" select: Brilliant's own updater, allowed or blocked in two ways.

Plain pytest: systemctl is never run. ``Brilliant`` stands in for its software and its updater, as
seen on an i350 and an i.MX6 panel (v26.12.02.1): writing software_update_enabled starts or stops
the updater, but only when the value changes; it never enables or disables the unit; and what
systemctl does does not show in the value.
"""

from __future__ import annotations

import io
import json
import os
import pty
import subprocess
import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import DIMMER, Control
from tests.test_kiosk_env_readers import bridge  # noqa: F401  (fixture)
from tests.test_kiosk_ha_settings import _change, _configs, _overrides, _panel, _send
from tests.test_kiosk_microphones import Clock
from tests.test_kiosk_overrides import _setup_tool, mqtt_mod  # noqa: F401  (fixture)

ROOT = Path(__file__).parent.parent
UNIT = "update_manager.service"


class Brilliant(Control):
    def __init__(self, wants: Path) -> None:
        super().__init__({"gangbox_peripheral_0": DIMMER})
        self.wanted, self.value, self.runs = wants / UNIT, "1", True
        self.written: list[str] = []
        self.deaf = False  # the updater does not follow the setting
        self.stuck = False  # nor systemctl
        self.direct: list[str] = []  # what systemctl was told without Brilliant's setting
        self.ran = True  # since the panel started
        self.wanted.symlink_to("x")

    def variables(self, peripheral: str = "gangbox_peripheral_0") -> dict[str, str]:
        if peripheral != "hardware_peripheral":
            return super().variables(peripheral)
        return {} if self.value is None else {"software_update_enabled": self.value}

    def set(self, peripheral: str, values: dict[str, str]) -> None:
        assert peripheral == "hardware_peripheral"
        ((name, value),) = values.items()
        assert name == "software_update_enabled"
        self.written.append(value)
        if value != self.value and not self.deaf:
            self.runs = value == "1"
            self.ran = self.ran or self.runs
        self.value = value

    def systemctl(self, command: list[str], **_: Any) -> Any:
        if command == ["systemctl", "enable", UNIT]:
            self.wanted.symlink_to("x")
        elif command == ["systemctl", "disable", "--now", UNIT]:
            self.wanted.unlink()
            self.runs = False
        elif command in (["systemctl", "start", UNIT], ["systemctl", "stop", UNIT]):
            self.direct.append(command[1])
            if not self.stuck:
                self.runs = command[1] == "start"
                self.ran = self.ran or self.runs
        else:
            assert command[:3] == ["systemctl", "show", UNIT]
        said = f"ActiveState={'active' if self.runs else 'inactive'}\n"
        said += f"ActiveEnterTimestampMonotonic={11000000 if self.ran else 0}\n"
        return types.SimpleNamespace(returncode=0, stdout=said)

    def restarts(self, value: str = "1") -> None:
        """The panel restarts: systemd starts what is enabled, and Brilliant reads that, or misses it."""
        self.runs = self.ran = self.wanted.is_symlink()
        self.value = value if self.runs else "0"
        self.written.clear()


def with_updater(k: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Brilliant:
    """Gives the panel ``k`` Brilliant's updater, as start_mqtt in the bridge does."""
    common = k.mod.common
    (tmp_path / "wants").mkdir()
    brilliant = Brilliant(tmp_path / "wants")
    monkeypatch.setattr(common, "UPDATES_OFF", str(tmp_path / "updates-off"))
    monkeypatch.setattr(common, "UPDATER_WANTED", str(brilliant.wanted))
    monkeypatch.setattr(common, "subprocess", types.SimpleNamespace(run=brilliant.systemctl))
    monkeypatch.setattr(common, "time", Clock())
    k.updates = common.FirmwareUpdates(brilliant)
    return brilliant


@pytest.fixture
def panel(mqtt_mod: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    """A panel whose updater is on, as Brilliant delivers it; ``panel.b`` is Brilliant's side."""
    k = _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER})
    k.control = k.b = with_updater(k, tmp_path, monkeypatch)
    k.kiosk_env.write_text("ALLOW_FIRMWARE_BLOCK=1\n")
    return k


KEY = "firmware_update_block"


def _look(k: Any) -> None:
    k.next_updates = 0.0
    k._poll_updates()


def _shown(k: Any) -> str:
    _look(k)
    return str(k.last[KEY])


def _offer(k: Any) -> dict[str, Any] | None:
    """The config a fresh discovery and the first look after it publish; None = not offered."""
    assert ("select", KEY) not in _configs(k)  # it waits for Brilliant's answer
    k.c.published.clear()
    _look(k)
    sent = [json.loads(p) for topic, p, _ in k.c.published if topic.endswith(f"/{KEY}/config")]
    assert len(sent) <= 1
    return sent[0] if sent else None


def _kept(k: Any) -> str:
    """The option whose block is to stay, "" for none."""
    return f"{k.updates.kept()} block" if k.updates.kept() else ""


def test_it_is_announced_as_experimental_under_configuration(panel: Any) -> None:
    config = _offer(panel)
    assert config
    assert config["name"] == "Firmware updates (experimental)"
    assert config["options"] == ["allowed", "lighter block", "stronger block"]
    assert config["entity_category"] == "config"
    assert config["command_topic"].endswith(f"/{KEY}/set")


def test_a_panel_without_brilliants_setting_does_not_offer_it(panel: Any) -> None:
    panel.b.value = None
    assert _offer(panel) is None
    _send(panel, KEY, "lighter block")
    _look(panel)
    assert panel.b.written == []
    assert KEY not in panel.last
    assert _change(panel) == ("refused", KEY, "no_updater")


@pytest.mark.parametrize("permission", ["", "ALLOW_FIRMWARE_BLOCK=0", "ALLOW_CAMERA=1"])
@pytest.mark.parametrize("block", ["lighter block", "stronger block"])
def test_a_block_needs_the_panels_own_permission(panel: Any, permission: str, block: str) -> None:
    panel.kiosk_env.write_text(f"MQTT_HOST=x\n{permission}\n")
    Path(panel.mod.OVERRIDES).write_text('ALLOW_FIRMWARE_BLOCK="1"\n')  # what MQTT can write
    _send(panel, KEY, block)
    assert (panel.b.written, panel.b.runs, _kept(panel)) == ([], True, "")
    assert _change(panel) == ("refused", KEY, "not_allowed_on_this_panel")
    assert _shown(panel) == "allowed"


def test_updates_can_be_allowed_again_without_the_permission(panel: Any) -> None:
    _send(panel, KEY, "stronger block")
    panel.kiosk_env.write_text("")
    _send(panel, KEY, "allowed")
    assert _change(panel) == ("applied", KEY, None)
    assert panel.b.runs is True


def test_the_page_hears_of_the_missing_permission_until_it_is_there(panel: Any) -> None:
    _shown(panel)
    said = []
    for text in ("", "ALLOW_FIRMWARE_BLOCK=1\n"):
        panel.kiosk_env.write_text(text)
        panel._poll_display()  # at the next look, not after DIAG_SECS
        said.append(json.loads(panel.last[f"{KEY}/attributes"])["needs_permission"])
    assert said == ["ALLOW_FIRMWARE_BLOCK", ""]


def test_the_lighter_block_goes_through_brilliants_own_setting(panel: Any) -> None:
    assert _shown(panel) == "allowed"
    _send(panel, KEY, "lighter block")
    assert (panel.b.written, panel.b.runs) == (["0"], False)
    assert panel.b.wanted.is_symlink()  # the service itself stays as Brilliant set it up
    assert _shown(panel) == "lighter block"
    assert _change(panel) == ("applied", KEY, None)
    _send(panel, KEY, "allowed")
    assert (panel.b.written, panel.b.runs) == (["0", "1"], True)
    assert _shown(panel) == "allowed"


def test_the_stronger_block_holds_without_the_kiosk(panel: Any) -> None:
    _send(panel, KEY, "stronger block")
    assert (panel.b.value, panel.b.runs, panel.b.wanted.is_symlink()) == ("0", False, False)
    panel.b.restarts()
    assert panel.b.runs is False
    assert _shown(panel) == "stronger block"
    assert panel.updates.keep_off() is False
    _send(panel, KEY, "allowed")  # and everything is as it was
    assert (panel.b.value, panel.b.runs, panel.b.wanted.is_symlink()) == ("1", True, True)
    assert _kept(panel) == ""


@pytest.mark.parametrize(
    ("first", "then"), [("lighter block", "stronger block"), ("stronger block", "lighter block")]
)
def test_one_block_can_become_the_other_without_an_update_between(
    panel: Any, first: str, then: str
) -> None:
    _send(panel, KEY, first)
    panel.b.written.clear()
    _send(panel, KEY, then)
    assert (_shown(panel), _kept(panel), panel.b.runs) == (then, then, False)
    assert panel.b.written == []  # the updater was never started


@pytest.mark.parametrize("value", ["1", "0"])
def test_after_a_restart_the_lighter_block_is_applied_again(panel: Any, value: str) -> None:
    """Also where Brilliant looked before the updater ran: its setting then says "0" already."""
    _send(panel, KEY, "lighter block")
    panel.b.restarts(value)
    assert _shown(panel) == "allowed"
    assert panel.updates.keep_off() is True
    assert (panel.b.runs, panel.b.value) == (False, "0")
    assert _shown(panel) == "lighter block"
    panel.b.written.clear()
    assert panel.updates.keep_off() is False
    assert panel.b.written == []


def test_a_service_that_came_back_is_disabled_again(panel: Any) -> None:
    _send(panel, KEY, "stronger block")
    panel.b.wanted.symlink_to("x")  # something enabled it
    panel.b.restarts()
    assert panel.updates.keep_off() is True
    assert _shown(panel) == "stronger block"


def test_an_updater_that_was_disabled_by_hand_comes_back_for_good(panel: Any) -> None:
    """An uninstall that kept updates off left it so."""
    panel.b.wanted.unlink()
    panel.b.restarts()
    assert _shown(panel) == "stronger block"
    _send(panel, KEY, "allowed")
    assert panel.b.runs is True
    panel.b.restarts()
    assert _shown(panel) == "allowed"


def test_the_state_it_already_has_writes_nothing(panel: Any) -> None:
    for state in ("allowed", "lighter block", "stronger block"):
        _send(panel, KEY, state)
        panel.b.written.clear()
        _send(panel, KEY, state)
        assert panel.b.written == []
        assert _change(panel) == ("unchanged", KEY, None)


@pytest.mark.parametrize(
    "payload", ["", "ON", "lighter", "Lighter block", "stronger block; reboot"]
)
def test_anything_else_is_refused(panel: Any, payload: str) -> None:
    _send(panel, KEY, payload)
    assert panel.b.written == []
    assert _shown(panel) == "allowed"
    assert _change(panel) == ("refused", KEY, "not_an_option")


def test_a_retained_command_is_ignored(panel: Any) -> None:
    """It would come back at every reconnect, also after updates were allowed again."""
    _send(panel, KEY, "lighter block", retain=True)
    assert panel.b.written == []
    assert _shown(panel) == "allowed"
    assert _change(panel) == ("none", None, None)


@pytest.mark.parametrize("block", ["lighter block", "stronger block"])
@pytest.mark.parametrize("fails", ["the updater runs on", "the bus is away"])
def test_a_change_that_did_not_work_is_said_and_not_kept(
    panel: Any, monkeypatch: pytest.MonkeyPatch, fails: str, block: str
) -> None:
    if fails == "the bus is away":
        monkeypatch.setattr(panel.b, "set", lambda *_a: (_ for _ in ()).throw(OSError("no bus")))
    panel.b.deaf = panel.b.stuck = True
    _send(panel, KEY, block)
    assert _change(panel) == ("refused", KEY, "updater_did_not_follow")
    assert _shown(panel) == "allowed"
    assert panel.b.wanted.is_symlink()
    assert _kept(panel) == ""


@pytest.mark.parametrize("kiosk_only", [False, True])
def test_the_poll_shows_it_in_either_mode(panel: Any, kiosk_only: bool) -> None:
    panel.c.is_connected = lambda: True
    panel.motion_until = 0.0
    panel.kiosk_only, panel.next_diag, panel.next_updates = kiosk_only, float("inf"), 0.0
    panel._poll()
    assert panel.last[KEY] == "allowed"
    assert json.loads(panel.last[f"{KEY}/attributes"])["needs_permission"] == ""


def _everything(k: Any) -> tuple[Any, ...]:
    """All that a block touches on a panel."""
    b, link = k.b, k.b.wanted
    place = os.readlink(link) if link.is_symlink() else None
    return b.value, b.runs, place, Path(k.mod.common.UPDATES_OFF).exists(), _overrides(k)


@pytest.mark.parametrize("block", ["lighter", "stronger"])
def test_the_file_holds_the_word_the_setup_tool_looks_for(panel: Any, block: str) -> None:
    _send(panel, KEY, f"{block} block")
    assert Path(panel.mod.common.UPDATES_OFF).read_text("utf-8") == f"{block}\n"


@pytest.mark.parametrize("restarted", [False, True])
@pytest.mark.parametrize(
    "blocks",
    [
        ["lighter block"],
        ["stronger block"],
        ["lighter block", "stronger block"],
        ["stronger block", "lighter block"],
    ],
)
def test_allowed_puts_everything_back_as_it_was(
    panel: Any, blocks: list[str], restarted: bool
) -> None:
    before = _everything(panel)
    for block in blocks:
        _send(panel, KEY, block)
        assert _everything(panel) != before
        if restarted:
            panel.b.restarts()
            panel.updates.keep_off()
    _send(panel, KEY, "allowed")
    assert _everything(panel) == before
    panel.b.restarts()
    assert panel.updates.keep_off() is False
    assert _everything(panel) == before


@pytest.mark.parametrize("block", ["lighter block", "stronger block"])
def test_a_block_that_fails_half_way_puts_everything_back(
    panel: Any, monkeypatch: pytest.MonkeyPatch, block: str
) -> None:
    """The updater stopped, but its service would not follow."""
    before = _everything(panel)
    service = panel.updates._service
    asked: list[bool] = []

    def refuses_once(on: bool) -> bool:
        asked.append(on)
        return False if len(asked) == 1 else bool(service(on))

    monkeypatch.setattr(panel.updates, "_service", refuses_once)
    _send(panel, KEY, block)
    assert _change(panel) == ("refused", KEY, "updater_did_not_follow")
    assert _everything(panel) == before


def test_a_stronger_block_that_fails_leaves_the_lighter_one(
    panel: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _send(panel, KEY, "lighter block")
    panel.b.written.clear()
    monkeypatch.setattr(panel.updates, "_service", lambda _on: False)
    _send(panel, KEY, "stronger block")
    assert _change(panel) == ("refused", KEY, "updater_did_not_follow")
    assert (_shown(panel), _kept(panel), panel.b.written) == ("lighter block", "lighter block", [])


def _full_disk(monkeypatch: pytest.MonkeyPatch, common: Any) -> None:
    """/var is full: a file can be made and opened there, and nothing fits in it."""

    def opens(path: str, mode: str = "r", **kw: Any) -> Any:
        file = open(path, mode, **kw)  # noqa: SIM115
        if "w" in mode:
            file.write = lambda _text: (_ for _ in ()).throw(OSError(28, "No space left"))
        return file

    monkeypatch.setattr(common, "open", opens, raising=False)


@pytest.mark.parametrize("before", ["allowed", "lighter block", "stronger block"])
@pytest.mark.parametrize("block", ["lighter block", "stronger block"])
def test_a_block_that_a_full_disk_refused_does_not_come_after_a_restart(
    panel: Any, monkeypatch: pytest.MonkeyPatch, before: str, block: str
) -> None:
    _send(panel, KEY, before)
    was, kept = _everything(panel), _kept(panel)
    _full_disk(monkeypatch, panel.mod.common)
    _send(panel, KEY, block)
    assert _change(panel)[0] == ("unchanged" if block == before else "refused")
    assert (_everything(panel), _kept(panel), _shown(panel)) == (was, kept, before)
    assert not list(Path(panel.mod.common.UPDATES_OFF).parent.glob("*.tmp"))
    panel.b.restarts()
    panel.updates.keep_off()  # which needs no room: a block that was chosen before still holds
    assert (_shown(panel), panel.b.runs) == (before, before == "allowed")


def test_what_was_kept_stays_until_the_new_block_works(
    panel: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The power can go at any moment, and a refused block must leave nothing behind."""
    seen: list[str] = []
    put = panel.updates._put
    monkeypatch.setattr(panel.updates, "_put", lambda on: seen.append(_kept(panel)) or put(on))
    _send(panel, KEY, "lighter block")
    assert (seen, _kept(panel)) == ([""], "lighter block")


def test_an_updater_that_stopped_by_itself_is_not_a_block(panel: Any) -> None:
    panel.b.runs = False  # it crashed
    assert _shown(panel) == "allowed"
    _send(panel, KEY, "allowed")  # and choosing it starts the updater again
    assert (_change(panel)[0], panel.b.runs) == ("applied", True)
    _send(panel, KEY, "allowed")
    assert _change(panel)[0] == "unchanged"


def test_updates_turned_off_with_brilliants_own_setting_show_as_blocked(panel: Any) -> None:
    panel.b.set("hardware_peripheral", {"software_update_enabled": "0"})
    assert (_shown(panel), _kept(panel)) == ("lighter block", "")


def test_updates_turned_off_by_hand_are_not_started_by_a_block_that_fails(
    panel: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel.b.wanted.unlink()
    panel.b.restarts()
    monkeypatch.setattr(panel.updates, "_service", lambda _on: False)
    _send(panel, KEY, "lighter block")
    assert (panel.b.runs, panel.b.written, _kept(panel)) == (False, [], "")


@pytest.mark.parametrize("block", ["lighter block", "stronger block"])
def test_a_block_stays_when_the_permission_goes(panel: Any, block: str) -> None:
    _send(panel, KEY, block)
    panel.kiosk_env.write_text("")
    panel.b.restarts()
    panel.updates.keep_off()
    assert (_shown(panel), panel.b.runs) == (block, False)


def test_it_is_offered_once_brilliant_answers(panel: Any) -> None:
    """At the panel's start the bus can still be away."""
    answers = panel.b.variables
    panel.b.variables = lambda _p="": (_ for _ in ()).throw(OSError("no bus"))
    assert _offer(panel) is None
    panel.b.variables = answers
    assert _offer(panel)


class Over(BaseException):
    """Ends the bridge's endless watch, which goes on after any Exception."""


def _watch(
    monkeypatch: pytest.MonkeyPatch,
    bridge: Any,  # noqa: F811
    updates: Any,
    naps: int,
) -> tuple[list[int], list[str]]:
    """The bridge's watch_updates over ``naps`` looks: its sleeps, and when it waited for a block."""
    slept: list[int] = []
    waited: list[str] = []

    def sleep(secs: int) -> None:
        slept.append(secs)
        if len(slept) == naps:
            raise Over

    def wait() -> None:
        waited.append("waits")
        if not updates.kept():
            raise Over

    monkeypatch.setattr(bridge, "firmware_updates", updates)
    monkeypatch.setattr(bridge, "time", types.SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(updates.chosen, "wait", wait)
    with pytest.raises(Over):
        bridge.watch_updates()
    return slept, waited


def test_the_bridge_applies_the_block_again_after_a_restart(
    panel: Any,
    bridge: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _send(panel, KEY, "lighter block")
    panel.b.restarts()
    slept, waited = _watch(monkeypatch, bridge, panel.updates, naps=2)
    assert (panel.b.runs, waited) == (False, [])
    assert max(slept) < 300  # the updater's first look is 5 minutes after its start


def test_a_bus_that_is_not_there_yet_does_not_end_the_watch(
    panel: Any,
    bridge: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _send(panel, KEY, "lighter block")
    panel.b.restarts()
    write, tries = panel.b.set, []

    def late(peripheral: str, values: dict[str, str]) -> None:
        tries.append(values)
        panel.b.stuck = len(tries) == 1
        if panel.b.stuck:
            raise OSError("no bus")
        write(peripheral, values)

    monkeypatch.setattr(panel.b, "set", late)
    _watch(monkeypatch, bridge, panel.updates, naps=2)
    assert (panel.b.runs, _kept(panel)) == (False, "lighter block")


def test_without_a_block_the_bridge_looks_at_nothing(
    panel: Any,
    bridge: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _watch(monkeypatch, bridge, panel.updates, naps=1) == ([], ["waits"])
    _send(panel, KEY, "lighter block")
    assert panel.updates.chosen.is_set()


def _passes(k: Any, monkeypatch: pytest.MonkeyPatch, secs: int) -> str:
    """The poll ``secs`` later, without a reason to look again; what the entity shows then."""
    now = k.mod.time.time() + secs
    monkeypatch.setattr(k.mod.time, "time", lambda: now)
    k._poll_updates()
    return str(k.last.get(KEY))


@pytest.mark.parametrize("option", ["allowed", "lighter block", "stronger block"])
def test_the_state_is_not_read_all_the_time(
    panel: Any, monkeypatch: pytest.MonkeyPatch, option: str
) -> None:
    _send(panel, KEY, option)
    panel._poll_updates()  # a command is a reason to look
    asked: list[str] = []
    monkeypatch.setattr(panel.updates, "state", lambda: asked.append("again"))
    assert _passes(panel, monkeypatch, 86400) == option
    assert asked == []
    panel.publish_discovery()  # and so is Home Assistant's restart
    panel._poll_updates()
    assert asked == ["again"]


def test_a_refused_choice_is_corrected_at_once(panel: Any) -> None:
    assert _shown(panel) == "allowed"
    panel.kiosk_env.write_text("")
    _send(panel, KEY, "stronger block")
    panel.c.published.clear()
    panel._poll_updates()
    assert [p for topic, p, _ in panel.c.published if topic.endswith(f"/{KEY}")] == ["allowed"]


@pytest.mark.parametrize("before", ["None", "allowed"])
def test_an_updater_that_still_starts_is_not_shown_as_blocked(
    panel: Any, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    """Enabled, and the panel has not come to it yet: what was said stays until it is known."""
    if before == "allowed":
        assert _shown(panel) == before
    panel.b.runs = panel.b.ran = False
    panel.next_updates = 0.0
    assert _passes(panel, monkeypatch, 0) == before
    assert panel.updates_offered  # the entity itself does not wait
    assert _passes(panel, monkeypatch, 61) == before
    panel.b.runs = panel.b.ran = True
    assert _passes(panel, monkeypatch, 61) == "allowed"


@pytest.mark.parametrize("block", ["lighter block", "stronger block"])
def test_a_chosen_block_is_shown_before_the_updater_starts(panel: Any, block: str) -> None:
    _send(panel, KEY, block)
    panel.b.runs = panel.b.ran = False
    assert _shown(panel) == block


def test_allowed_can_be_chosen_while_the_updater_still_starts(panel: Any) -> None:
    panel.b.runs = panel.b.ran = False
    _send(panel, KEY, "allowed")
    assert (_change(panel), panel.b.runs) == (("applied", KEY, None), True)
    assert _shown(panel) == "allowed"


REFUSALS = [
    RuntimeError(
        "set_variables_request: No client available for 0196"
    ),  # an i350, 39 s after its start
    RuntimeError(
        "Check-and-set timestamp stale for 'software_update_enabled'"
    ),  # an i.MX6, at 98 s
    OSError("no bus"),
]


def _refuses(panel: Any, monkeypatch: pytest.MonkeyPatch, refusal: Exception) -> None:
    def refused(_peripheral: str, _values: dict[str, str]) -> None:
        raise refusal

    monkeypatch.setattr(panel.b, "set", refused)


@pytest.mark.parametrize("refusal", REFUSALS)
@pytest.mark.parametrize("block", ["lighter block", "stronger block"])
def test_a_block_does_not_wait_for_brilliants_software(
    panel: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    block: str,
    refusal: Exception,
) -> None:
    """Right after a restart it is not ready yet, and nobody knows for how long."""
    now = panel.mod.common.time.monotonic
    start = now()
    _refuses(panel, monkeypatch, refusal)
    _send(panel, KEY, block)
    assert _change(panel) == ("applied", KEY, None)
    assert (_shown(panel), _kept(panel), panel.b.direct) == (block, block, ["stop"])
    assert str(refusal) in capsys.readouterr().out
    _send(panel, KEY, "allowed")
    assert _change(panel) == ("applied", KEY, None)
    assert (_shown(panel), _kept(panel), panel.b.runs) == ("allowed", "", True)
    assert now() - start < 5


@pytest.mark.parametrize("refusal", REFUSALS)
def test_after_a_restart_the_first_look_already_turns_the_updater_off(
    panel: Any,
    bridge: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    refusal: Exception,
) -> None:
    _send(panel, KEY, "lighter block")
    panel.b.restarts()
    _refuses(panel, monkeypatch, refusal)
    _watch(monkeypatch, bridge, panel.updates, naps=1)
    assert (panel.b.runs, _shown(panel), panel.b.direct) == (False, "lighter block", ["stop"])


def test_an_updater_brilliant_starts_later_is_turned_off_again(
    panel: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as m:
        _refuses(panel, m, REFUSALS[0])
        _send(panel, KEY, "lighter block")
    panel.b.runs = True
    assert panel.updates.keep_off() is True
    assert (panel.b.runs, panel.b.value, panel.b.direct) == (False, "0", ["stop"])


@pytest.mark.parametrize("block", ["lighter block", "stronger block"])
def test_an_updater_that_does_not_follow_the_setting_is_stopped_directly(
    panel: Any, block: str
) -> None:
    before = _everything(panel)
    panel.b.deaf = True
    _send(panel, KEY, block)
    assert (_shown(panel), panel.b.direct) == (block, ["stop"])
    _send(panel, KEY, "allowed")
    assert (_everything(panel), panel.b.direct) == (before, ["stop", "start"])


def test_where_brilliant_does_as_told_nothing_is_done_directly(panel: Any) -> None:
    for option in ("lighter block", "allowed", "stronger block", "lighter block", "allowed"):
        _send(panel, KEY, option)
    panel.b.restarts()
    assert panel.b.direct == []


@pytest.mark.parametrize("works", [True, False])
def test_the_entity_follows_what_the_watch_does(
    panel: Any,
    bridge: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    works: bool,
) -> None:
    """The updater came back by itself: shown as blocked only if the block works again."""
    _send(panel, KEY, "lighter block")
    panel._poll_updates()
    panel.b.restarts()
    panel.b.deaf = panel.b.stuck = not works
    _watch(monkeypatch, bridge, panel.updates, naps=1)
    assert _passes(panel, monkeypatch, 1) == ("lighter block" if works else "allowed")


def test_the_command_and_the_watch_share_one_lock() -> None:
    """Else a look after a restart could put back a block that was just turned off."""
    text = (ROOT / "kiosk" / "ha-kiosk-bridge.py").read_text("utf-8")
    assert "mqtt_link.updates = firmware_updates\n" in text


# ---------------------------------------------------------------- removing the kiosk

TURN_ON = ("systemctl", "enable", "--now", UNIT)
KEEP_OFF = ("systemctl", "disable", "--now", UNIT)
QUESTION = "Turn Brilliant's firmware updates back on?"


@pytest.fixture
def tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """ha-kiosk-setup on a panel whose updater is there and off; systemctl calls land in ``ran``."""
    mod: Any = _setup_tool()
    units = tmp_path / "units"
    (units / "multi-user.target.wants").mkdir(parents=True)
    (units / UNIT).write_text("[Unit]\n")
    mod.UNITS, mod.ran, mod.said, mod.fails = str(units), [], [], False
    for name in ("ETC", "VAR", "KEEP"):
        setattr(mod, name, str(tmp_path / name))
    mod.REL, mod.RESULT = f"{mod.VAR}/releases", str(tmp_path / "result.json")
    mod.LOCK = str(tmp_path / "lock")
    mod.active = lambda _unit: True  # Brilliant's own UI, once it has the screen back

    def sh(*command: str, **_: Any) -> Any:
        mod.ran.append(command)
        if mod.fails and UNIT in command:
            return types.SimpleNamespace(returncode=1)
        if command == TURN_ON:
            (units / "multi-user.target.wants" / UNIT).symlink_to(units / UNIT)
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(mod, "sh", sh)
    monkeypatch.setattr(mod, "log", mod.said.append)
    monkeypatch.setattr(mod, "mqtt_state", lambda _state: None)
    monkeypatch.setattr(mod, "status", dict)
    monkeypatch.setattr(mod, "job_running", lambda: False)
    monkeypatch.setattr(mod.os, "getuid", lambda: 0)
    return mod


def _types(monkeypatch: pytest.MonkeyPatch, tool: Any, answer: str, terminal: bool = True) -> None:
    stdin = io.StringIO(answer)
    stdin.isatty = lambda: terminal  # type: ignore[method-assign]
    monkeypatch.setattr(tool.sys, "stdin", stdin)


@pytest.mark.parametrize("command", ["uninstall", "purge"])
@pytest.mark.parametrize(
    ("answer", "on"),
    [("y\n", True), ("Yes\n", True), ("n\n", False), ("NO\n", False), ("\nsure\n\ny\n", True)],
)
def test_removing_the_kiosk_asks_whether_updates_come_back(
    tool: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
    answer: str,
    on: bool,
) -> None:
    _types(monkeypatch, tool, answer)
    assert tool.main([command]) == 0
    assert [c for c in tool.ran if UNIT in c] == [TURN_ON if on else KEEP_OFF]
    out, err = capsys.readouterr()
    assert err.count(QUESTION) == 1
    asked = "Type y to re-enable firmware updates, or type n to keep them disabled: "
    assert err.count(asked) == answer.count("\n")  # asked again until it is y or n
    assert json.loads(out) == {}  # the question is not in what other tools read
    word = "are on again" if on else "are off. To turn them on: systemctl enable"
    assert [line for line in tool.said if word in line]


@pytest.mark.parametrize("answer", ["", "\n", "maybe\n"])
def test_without_an_answer_nothing_is_removed(
    tool: Any, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    _types(monkeypatch, tool, answer)
    monkeypatch.setattr(tool, "cmd_uninstall", lambda *_args, **_kw: tool.ran.append("uninstall"))
    assert tool.main(["uninstall"]) == tool.EXIT["usage"]
    assert tool.ran == []


def _keeps(tool: Any, block: str, enabled: bool = True) -> Path:
    """What a block leaves on the panel; the service is enabled unless it is the stronger one."""
    if enabled:
        (Path(tool.UNITS) / "multi-user.target.wants" / UNIT).symlink_to(UNIT)
    kept = Path(tool.VAR) / tool.UPDATES_OFF
    kept.parent.mkdir(exist_ok=True)
    kept.write_text(block)
    return kept


@pytest.mark.parametrize("command", [["uninstall"], ["purge"], ["uninstall", "--detach"]])
@pytest.mark.parametrize("block", ["lighter\n", ""])  # empty: older versions
def test_with_nobody_to_ask_a_lighter_block_ends_with_the_kiosk(
    tool: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    block: str,
) -> None:
    kept = _keeps(tool, block)
    _types(monkeypatch, tool, "", terminal=False)
    monkeypatch.setattr(tool.time, "sleep", lambda _secs: None)
    assert tool.main(command) == 0
    if "--detach" in command:  # the job in the background gets no answer, and decides the same
        assert "--firmware-updates" not in tool.ran[-1]
        return
    assert [c for c in tool.ran if UNIT in c] == []  # the service stays enabled
    assert not kept.exists()
    assert tool.UPDATES_RETURN in tool.said
    assert QUESTION not in capsys.readouterr().err


@pytest.mark.parametrize("enabled", [False, True])  # True: something enabled it again
def test_with_nobody_to_ask_a_stronger_block_stays(
    tool: Any, monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    _keeps(tool, "stronger\n", enabled)
    _types(monkeypatch, tool, "", terminal=False)
    assert tool.main(["uninstall"]) == 0
    assert [c for c in tool.ran if UNIT in c] == [KEEP_OFF]
    assert tool.UPDATES_RETURN not in tool.said


def test_keep_also_keeps_what_the_lighter_block_kept_off(
    tool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _keeps(tool, "lighter\n")
    _types(monkeypatch, tool, "", terminal=False)
    assert tool.main(["uninstall", "--firmware-updates", "keep"]) == 0
    assert [c for c in tool.ran if UNIT in c] == [KEEP_OFF]


def test_with_nobody_to_ask_a_disabled_updater_stays_off_and_the_log_says_so(
    tool: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _types(monkeypatch, tool, "y\n", terminal=False)
    assert tool.main(["uninstall"]) == 0
    assert TURN_ON not in tool.ran
    assert QUESTION not in capsys.readouterr().err
    assert [line for line in tool.said if "firmware updates are off" in line]


@pytest.mark.parametrize(("choice", "on"), [("on", True), ("keep", False)])
def test_the_option_answers_in_advance(
    tool: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    choice: str,
    on: bool,
) -> None:
    _types(monkeypatch, tool, "")
    assert tool.main(["uninstall", "--firmware-updates", choice]) == 0
    assert (TURN_ON in tool.ran) is on
    assert QUESTION not in capsys.readouterr().err


def test_another_word_for_the_option_removes_nothing(tool: Any) -> None:
    assert tool.main(["uninstall", "--firmware-updates", "off"]) == tool.EXIT["usage"]
    assert tool.ran == []


def test_the_answer_reaches_a_job_in_the_background(
    tool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _types(monkeypatch, tool, "y\n")
    monkeypatch.setattr(tool.time, "sleep", lambda _secs: None)
    assert tool.main(["uninstall", "--detach"]) == 0
    assert tool.ran[-1][-3:] == ("uninstall", "--firmware-updates", "on")


@pytest.mark.parametrize("case", ["on", "no updater"])
def test_where_updates_are_not_off_nothing_is_asked_or_said(
    tool: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: str,
) -> None:
    unit = Path(tool.UNITS) / UNIT
    if case == "on":
        (unit.parent / "multi-user.target.wants" / UNIT).symlink_to(unit)
    else:
        unit.unlink()
    _types(monkeypatch, tool, "y\n")
    assert tool.main(["uninstall"]) == 0
    assert TURN_ON not in tool.ran
    assert "firmware" not in capsys.readouterr().err + " ".join(tool.said)


BACK = "v1 cannot block Brilliant's firmware updates: they come back when the panel restarts"
STAY = (
    "Brilliant's firmware updates stay off, and v1 cannot show or change that. "
    f"To turn them on: systemctl enable --now {UNIT}"
)


@pytest.mark.parametrize("knows", [False, True])  # whether the version it goes to has the blocks
@pytest.mark.parametrize("command", ["rollback", "an older version"])
@pytest.mark.parametrize(
    ("block", "warning"), [("lighter\n", BACK), ("stronger\n", STAY), (None, "")]
)
def test_a_version_without_the_blocks_warns_about_the_one_in_force(
    tool: Any,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    block: str | None,
    warning: str,
    knows: bool,
) -> None:
    for version in ("v1", "v2"):
        (Path(tool.REL) / version).mkdir(parents=True)
    common = (ROOT / "kiosk" / "ha-kiosk-common.py").read_text("utf-8")
    (Path(tool.REL) / "v1" / "ha-kiosk-common.py").write_text(common if knows else "# older\n")
    if block:
        _keeps(tool, block, enabled=block == "lighter\n")
    else:
        (Path(tool.UNITS) / "multi-user.target.wants" / UNIT).symlink_to(UNIT)
    tool.write(f"{tool.VAR}/current", "v2")
    tool.write(f"{tool.VAR}/previous", "v1")
    monkeypatch.setattr(tool, "activate", lambda *_: (True, "UI up"))
    if command == "rollback":
        tool.cmd_rollback({})
    else:
        tool.switch_to("v1", False)
    said = [line for line in tool.said if "firmware updates" in line]
    assert said == ([warning] if warning and not knows else [])


@pytest.mark.parametrize("command", ["disable", "status"])
def test_other_commands_do_not_ask(
    tool: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    _types(monkeypatch, tool, "y\n")
    monkeypatch.setattr(tool, "cmd_disable", lambda _args: None)
    assert tool.main([command]) == 0
    assert QUESTION not in capsys.readouterr().err


def _from_a_computer(
    tmp_path: Path, off: bool, answer: str | None, lighter: bool = False
) -> tuple[int, str, list[str]]:
    """scripts/uninstall.sh with a stand-in for ssh: its exit code, what it printed and ran there."""
    (tmp_path / "panel1.env").write_text("PANEL_HOST=panel.test\n")
    ran, ssh = tmp_path / "ran", tmp_path / "bin" / "ssh"
    ssh.parent.mkdir()
    ssh.write_text(
        f"#!/bin/sh\ncase \"$2\" in '[ -e'*) exit {0 if off else 1};; "
        f"'[ -L'*) exit {0 if lighter else 1};; esac\n"
        f"printf '%s\\n' \"$2\" | head -1 >> '{ran}'\n"
    )
    ssh.chmod(0o755)
    ours, theirs = pty.openpty() if answer is not None else (None, subprocess.DEVNULL)
    if ours is not None and answer is not None:
        os.write(ours, answer.encode())
    done = subprocess.run(  # noqa: S603
        ["/bin/bash", str(ROOT / "scripts" / "uninstall.sh"), "panel1", "--purge"],
        stdin=theirs,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env={"PATH": f"{ssh.parent}:/usr/bin:/bin", "PRIVATE_DIR": str(tmp_path)},
    )
    if ours is not None:
        os.close(ours)
        os.close(theirs)
    lines = ran.read_text().splitlines() if ran.exists() else []
    return done.returncode, done.stdout + done.stderr, lines


@pytest.mark.parametrize(
    ("off", "answer", "on"),
    [
        (True, "y\n", True),
        (True, "\nperhaps\nYES\n", True),
        (True, "\nn\n", False),
        (True, None, False),
        (False, "y\n", False),
    ],
    ids=["yes", "yes at last", "enter, then no", "no terminal", "updates are on"],
)
def test_the_script_for_a_computer_asks_too(
    tmp_path: Path, off: bool, answer: str | None, on: bool
) -> None:
    code, said, ran = _from_a_computer(tmp_path, off, answer)
    assert code == 0
    assert ("stay off after the kiosk is removed" in said) is off
    assert said.count("or type n to keep them disabled: ") == (
        answer.count("\n") if off and answer else 0
    )
    assert "--uninstall --purge" in ran[-1]
    kept = "rm -f /var/lib/ha-kiosk/firmware-updates-off; systemctl"
    verb = "enable" if on else "disable"
    assert ran[:-1] == ([f"{kept} {verb} --now update_manager.service"] if off else [])


def test_the_script_for_a_computer_lets_a_lighter_block_end_too(tmp_path: Path) -> None:
    code, said, ran = _from_a_computer(tmp_path, True, None, lighter=True)
    assert code == 0
    assert ran[0] == "rm -f /var/lib/ha-kiosk/firmware-updates-off"
    assert "--uninstall --purge" in ran[1]
    assert "come back when the panel restarts without the kiosk" in said
    assert "stay off" not in said


@pytest.mark.parametrize("block", ["lighter", "", "stronger"])
@pytest.mark.parametrize("enabled", [True, False])
def test_the_script_knows_a_lighter_block_as_the_setup_tool_does(
    tool: Any, tmp_path: Path, block: str, enabled: bool
) -> None:
    """Its own check, run by a real shell on the files a block leaves."""
    kept = _keeps(tool, f"{block}\n" if block else "", enabled)
    script = (ROOT / "scripts" / "uninstall.sh").read_text("utf-8")
    check = script.split('elif remote "')[1].split('" </dev/null')[0]
    wanted = Path(tool.UNITS) / "multi-user.target.wants" / UNIT
    check = check.replace("$WANTED", f"'{wanted}'").replace("$KEPT_OFF", f"'{kept}'")
    done = subprocess.run(["/bin/sh", "-c", check], check=False)  # noqa: S603
    assert (
        (done.returncode == 0) is tool.only_the_kiosk_blocks() is (enabled and block != "stronger")
    )


def test_the_script_for_a_computer_removes_nothing_without_an_answer(tmp_path: Path) -> None:
    code, said, ran = _from_a_computer(tmp_path, True, "\n\x04")  # Enter, then Ctrl-D
    assert code == 1
    assert "nothing was removed" in said
    assert ran == []


def test_both_ways_to_uninstall_ask_the_same(tool: Any) -> None:
    script = (ROOT / "scripts" / "uninstall.sh").read_text("utf-8")
    assert tool.ASK_UPDATES in script
    assert f'"{tool.ASK_Y_OR_N}"' in script


def test_updates_the_kiosk_keeps_off_are_asked_about_too(
    tool: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The service is enabled then: only the kiosk stops it, so without it that has to change."""
    _keeps(tool, "")
    _types(monkeypatch, tool, "n\n")
    assert tool.main(["uninstall"]) == 0
    assert QUESTION in capsys.readouterr().err
    assert KEEP_OFF in tool.ran


def test_the_choice_has_one_place(mqtt_mod: types.ModuleType, tool: Any) -> None:  # noqa: F811
    script = (ROOT / "scripts" / "uninstall.sh").read_text("utf-8")
    place = f"/var/lib/ha-kiosk/{tool.UPDATES_OFF}"
    assert place == mqtt_mod.common.UPDATES_OFF
    assert f"KEPT_OFF={place} " in script


@pytest.mark.parametrize(("block", "said"), [("lighter", 1), ("stronger", 0)])
def test_disabling_the_kiosk_says_when_updates_come_back(
    tool: Any, monkeypatch: pytest.MonkeyPatch, block: str, said: int
) -> None:
    for name in ("need_current", "restore_stock"):
        monkeypatch.setattr(tool, name, lambda: True)
    _keeps(tool, f"{block}\n", enabled=block == "lighter")
    tool.cmd_disable({})
    assert len([line for line in tool.said if "updates come back" in line]) == said


def test_an_uninstall_does_not_claim_what_systemctl_refused(
    tool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _types(monkeypatch, tool, "y\n")
    tool.fails = True
    assert tool.main(["uninstall"]) == 0
    assert not [line for line in tool.said if "are on again" in line]
    assert [line for line in tool.said if "that did not work" in line]
