"""The experimental "Disable firmware updates" switch: Brilliant's own updater, off or on from Home Assistant.

Plain pytest: systemctl is recorded and never run, the unit files are stand-ins in a temp folder.
Seen on one i350 panel only, by hand: `systemctl disable --now update_manager.service`.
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

from tests.test_kiosk_always_on_load import DIMMER
from tests.test_kiosk_discovery_withdraw import NODE
from tests.test_kiosk_ha_settings import _change, _configs, _panel, _send
from tests.test_kiosk_overrides import _setup_tool, mqtt_mod  # noqa: F401  (fixture)

UNIT = "update_manager.service"


@pytest.fixture
def panel(mqtt_mod: types.ModuleType, tmp_path: Path) -> Any:  # noqa: F811
    """A panel whose updater unit exists and is enabled; systemctl calls land in ``panel.ran``."""
    unit, wanted = tmp_path / UNIT, tmp_path / "wants" / UNIT
    unit.write_text("[Unit]\n")
    wanted.parent.mkdir()
    wanted.symlink_to(unit)
    mqtt_mod.UPDATE_UNIT_FILE, mqtt_mod.UPDATE_WANTED = str(unit), str(wanted)
    k = _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER})
    k.ran = []

    def run(command: list[str], **_: Any) -> Any:
        k.ran.append(command)
        if command[1] == "disable":
            wanted.unlink(missing_ok=True)
        elif command[1] == "enable" and not wanted.is_symlink():
            wanted.symlink_to(unit)
        return types.SimpleNamespace(returncode=0)

    mqtt_mod.subprocess = types.SimpleNamespace(run=run)
    return k


def _shown(k: Any) -> str:
    k._poll_display()
    return str(k.last["firmware_updates_disabled"])


def test_the_switch_is_announced_as_experimental_under_configuration(panel: Any) -> None:
    config = _configs(panel)[("switch", "firmware_updates_disabled")]
    assert config["name"] == "Disable firmware updates (experimental)"
    assert config["entity_category"] == "config"
    assert config["command_topic"].endswith("/firmware_updates_disabled/set")


def test_the_entity_with_the_opposite_meaning_is_withdrawn_once(panel: Any, tmp_path: Path) -> None:
    old = f"homeassistant/switch/{NODE}/firmware_updates/config"
    panel.mod.topics = panel.mod.common.DiscoveryTopics(str(tmp_path / "topics"))
    panel.mod.topics.add(old)
    assert _configs(panel)["switch", "firmware_updates"] == {}
    assert ("switch", "firmware_updates") not in _configs(panel)


def test_a_panel_without_the_updater_gets_no_switch_and_runs_nothing(panel: Any) -> None:
    Path(panel.mod.UPDATE_UNIT_FILE).unlink()
    assert ("switch", "firmware_updates_disabled") not in _configs(panel)
    _send(panel, "firmware_updates_disabled", "ON")
    panel._poll_display()
    assert panel.ran == []
    assert "firmware_updates_disabled" not in panel.last
    assert _change(panel) == ("refused", "firmware_updates_disabled", "no_updater")


def test_on_disables_and_stops_the_updater_and_off_brings_it_back(panel: Any) -> None:
    assert _shown(panel) == "OFF"
    _send(panel, "firmware_updates_disabled", "ON")
    assert panel.ran == [["systemctl", "disable", "--now", UNIT]]
    assert _shown(panel) == "ON"
    assert _change(panel) == ("applied", "firmware_updates_disabled", None)
    _send(panel, "firmware_updates_disabled", "OFF")
    assert panel.ran[-1] == ["systemctl", "enable", "--now", UNIT]
    assert _shown(panel) == "OFF"


def test_the_state_it_already_has_runs_nothing(panel: Any) -> None:
    _send(panel, "firmware_updates_disabled", "OFF")
    assert panel.ran == []
    assert _change(panel) == ("unchanged", "firmware_updates_disabled", None)


@pytest.mark.parametrize("payload", ["", "off", "1", "ON; reboot", "disable"])
def test_anything_but_on_or_off_is_refused(panel: Any, payload: str) -> None:
    _send(panel, "firmware_updates_disabled", payload)
    assert panel.ran == []
    assert _shown(panel) == "OFF"
    assert _change(panel) == ("refused", "firmware_updates_disabled", "not_on_or_off")


def test_a_retained_command_is_ignored(panel: Any) -> None:
    _send(panel, "firmware_updates_disabled", "ON", retain=True)
    assert panel.ran == []
    assert _shown(panel) == "OFF"
    assert _change(panel) == ("refused", "firmware_updates_disabled", "retained_command")


def test_a_failing_systemctl_is_said(panel: Any) -> None:
    panel.mod.subprocess = types.SimpleNamespace(
        run=lambda command, **_: types.SimpleNamespace(returncode=1)
    )
    _send(panel, "firmware_updates_disabled", "ON")
    assert _change(panel) == ("refused", "firmware_updates_disabled", "systemctl_failed")
    assert _shown(panel) == "OFF"


def test_a_switch_that_worked_although_systemctl_complained_is_applied(panel: Any) -> None:
    run = panel.mod.subprocess.run

    def complains(*args: Any, **more: Any) -> Any:
        run(*args, **more)
        return types.SimpleNamespace(returncode=1)

    panel.mod.subprocess = types.SimpleNamespace(run=complains)
    _send(panel, "firmware_updates_disabled", "ON")
    assert _change(panel) == ("applied", "firmware_updates_disabled", "restart_failed")
    assert _shown(panel) == "ON"


# ---------------------------------------------------------------- removing the kiosk

ROOT = Path(__file__).parent.parent
TURN_ON = ("systemctl", "enable", "--now", UNIT)


@pytest.fixture
def tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """ha-kiosk-setup on a panel whose updater is there and off; systemctl calls land in ``ran``."""
    mod: Any = _setup_tool()
    units = tmp_path / "units"
    (units / "multi-user.target.wants").mkdir(parents=True)
    (units / UNIT).write_text("[Unit]\n")
    mod.UNITS, mod.ran, mod.said = str(units), [], []
    for name in ("ETC", "VAR", "KEEP"):
        setattr(mod, name, str(tmp_path / name))
    mod.REL, mod.RESULT = f"{mod.VAR}/releases", str(tmp_path / "result.json")
    mod.LOCK = str(tmp_path / "lock")
    mod.active = lambda _unit: True  # Brilliant's own UI, once it has the screen back

    def sh(*command: str, **_: Any) -> None:
        mod.ran.append(command)
        if command == TURN_ON:
            (units / "multi-user.target.wants" / UNIT).symlink_to(units / UNIT)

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
    assert (TURN_ON in tool.ran) is on
    out, err = capsys.readouterr()
    assert err.count("Turn Brilliant's firmware updates back on?") == 1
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


def test_with_nobody_to_ask_updates_stay_off_and_the_log_says_so(
    tool: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _types(monkeypatch, tool, "y\n", terminal=False)
    assert tool.main(["uninstall"]) == 0
    assert TURN_ON not in tool.ran
    assert "Turn Brilliant's firmware updates back on?" not in capsys.readouterr().err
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
    assert "Turn Brilliant's firmware updates back on?" not in capsys.readouterr().err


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


@pytest.mark.parametrize("command", ["disable", "status"])
def test_other_commands_do_not_ask(
    tool: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    _types(monkeypatch, tool, "y\n")
    monkeypatch.setattr(tool, "cmd_disable", lambda _args: None)
    assert tool.main([command]) == 0
    assert "Turn Brilliant's firmware updates back on?" not in capsys.readouterr().err


def _from_a_computer(tmp_path: Path, off: bool, answer: str | None) -> tuple[int, str, list[str]]:
    """scripts/uninstall.sh with a stand-in for ssh: its exit code, what it printed and ran there."""
    (tmp_path / "panel1.env").write_text("PANEL_HOST=panel.test\n")
    ran, ssh = tmp_path / "ran", tmp_path / "bin" / "ssh"
    ssh.parent.mkdir()
    ssh.write_text(
        f"#!/bin/sh\ncase \"$2\" in '[ -e'*) exit {0 if off else 1};; esac\n"
        f"printf '%s\\n' \"$2\" | head -1 >> '{ran}'\n"
    )
    ssh.chmod(0o755)
    ours, theirs = pty.openpty() if answer is not None else (None, subprocess.DEVNULL)
    if ours is not None:
        os.write(ours, (answer or "").encode())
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
    assert "--uninstall --purge" in ran[0]
    assert ran[1:] == (["systemctl enable --now update_manager.service"] if on else [])


def test_the_script_for_a_computer_removes_nothing_without_an_answer(tmp_path: Path) -> None:
    code, said, ran = _from_a_computer(tmp_path, True, "\n\x04")  # Enter, then Ctrl-D
    assert code == 1
    assert "nothing was removed" in said
    assert ran == []


def test_both_ways_to_uninstall_ask_the_same(tool: Any) -> None:
    script = (ROOT / "scripts" / "uninstall.sh").read_text("utf-8")
    assert tool.ASK_UPDATES in script
    assert f'"{tool.ASK_Y_OR_N}"' in script


def test_the_switch_says_that_the_choice_outlives_the_kiosk(panel: Any) -> None:
    config = _configs(panel)[("switch", "firmware_updates_disabled")]
    assert "keeps this choice when the kiosk" in config["json_attributes_template"]
