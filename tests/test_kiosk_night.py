"""The night: its hours per panel, a Home Assistant entity in place of the clock, the red tint.

With none of the new settings (NIGHT_SOURCE, NIGHT_ENTITY, NIGHT_TINT, NIGHT_TINT_STRENGTH) the
display manager decides the night by the clock alone. The shell functions run under /bin/sh with a
scripted clock; the bridge's watcher runs with a fake Home Assistant. Of the QML the JavaScript that
reads the settings runs in node; the rest is only read: there is no QML engine here.
"""

from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest
from pybrilliantkiosk.env import KNOWN_KEYS

from tests.test_kiosk_discovery_withdraw import NODE, _kiosk_mqtt
from tests.test_kiosk_hardware import KIOSK, _sh, _shell_function
from tests.test_kiosk_overrides import (
    mqtt_mod,  # noqa: F401  (fixture)
    set_override,
)
from tests.test_kiosk_qml_env import READ_STDIN, _function, _node, needs_node
from tests.test_kiosk_settings_keys import _setup_keys

ROOT = Path(__file__).resolve().parent.parent
DISPLAY = (KIOSK / "ha-kiosk-display.sh").read_text(encoding="utf-8")
MAIN_QML = (ROOT / "native" / "main.qml").read_text(encoding="utf-8")
# The script's own defaults for the settings the night is decided from.
DEFAULTS = "\n".join(
    line
    for line in DISPLAY.splitlines()
    if line.startswith(
        (
            "SLEEP_START=",
            "SLEEP_END=",
            "NIGHT_SOURCE=",
            "NIGHT_ENTITY=",
            "NIGHT_ENTITY_STALE=",
            # the two times as numbers, worked out once at the start (SLEEP_FROM, SLEEP_TO)
            "hhmm() {",
            'hhmm "$SLEEP_',
        )
    )
)
# night_entity, with the reader of the night file it calls
NIGHT_ENTITY = "\n".join(
    _shell_function("ha-kiosk-display.sh", name) for name in ("read_file", "night_entity")
)
IS_NIGHT = _shell_function("ha-kiosk-display.sh", "is_night")
# The clock (HHMM) and the time (epoch seconds) are $HHMM and $EPOCH.
CLOCK = 'date() { case "$1" in +%s) echo "$EPOCH" ;; *) echo "$HHMM" ;; esac; }'
SWITCH = "switch.adaptive_lighting_sleep_mode_house"
NOW = 1_800_000_000


def _night(tmp_path: Path, settings: str, hhmm: str, line: str | None = None) -> str:
    """What the display manager's is_night says ("night" or "day") at ``hhmm``, with ``line`` in the
    bridge's night file (None: no file) and the time at NOW."""
    shadow = tmp_path / "shadow"
    shadow.mkdir(exist_ok=True)
    if line is None:
        (shadow / "night").unlink(missing_ok=True)
    else:
        (shadow / "night").write_text(line + "\n")
    script = (
        f"SHADOW={shadow}; EPOCH={NOW}; HHMM={hhmm}\n{CLOCK}\n{settings}\n{DEFAULTS}\n"
        f"{NIGHT_ENTITY}\n{IS_NIGHT}\n"
        "if is_night; then echo night; else echo day; fi"
    )
    return _sh(script).strip()


# ---------- the clock ----------
@pytest.mark.parametrize(
    ("hours", "hhmm", "expected"),
    [
        ("SLEEP_START=21:00; SLEEP_END=06:30", "2059", "day"),
        ("SLEEP_START=21:00; SLEEP_END=06:30", "2100", "night"),
        ("SLEEP_START=21:00; SLEEP_END=06:30", "0000", "night"),
        ("SLEEP_START=21:00; SLEEP_END=06:30", "0629", "night"),
        ("SLEEP_START=21:00; SLEEP_END=06:30", "0630", "day"),
        ("SLEEP_START=01:00; SLEEP_END=09:00", "0059", "day"),
        ("SLEEP_START=01:00; SLEEP_END=09:00", "0100", "night"),
        ("SLEEP_START=01:00; SLEEP_END=09:00", "0859", "night"),
        ("SLEEP_START=01:00; SLEEP_END=09:00", "0900", "day"),
        ("SLEEP_START=01:00; SLEEP_END=09:00", "2359", "day"),
        ("", "2100", "night"),  # the defaults
        ("", "0630", "day"),
        ("SLEEP_START=09:00; SLEEP_END=09:00", "0900", "day"),  # the same time: no night at all
        ("SLEEP_START=09:00; SLEEP_END=09:00", "0859", "day"),
        ("SLEEP_START=00:00; SLEEP_END=00:01", "0000", "night"),
        ("SLEEP_START=21:00; SLEEP_END=06:30; NIGHT_MODE=0", "2300", "day"),
        # What only a kiosk.env written by hand can hold (Home Assistant's are HH:MM).
        ("SLEEP_START=2100; SLEEP_END=0630", "2100", "night"),
        ("SLEEP_START=0900; SLEEP_END=08:00", "0859", "day"),  # 09 is no octal number
        # Settings that name no other source.
        (f"NIGHT_SOURCE=clock; NIGHT_ENTITY={SWITCH}", "2100", "night"),
        ("NIGHT_SOURCE=Entity", "2100", "night"),
        ("NIGHT_SOURCE=entity", "2100", "night"),
        ("NIGHT_SOURCE=entity", "0630", "day"),
    ],
)
def test_the_hours_of_the_night(tmp_path: Path, hours: str, hhmm: str, expected: str) -> None:
    assert _night(tmp_path, hours, hhmm) == expected


# ---------- a Home Assistant entity in place of the clock ----------
ENTITY = f"NIGHT_SOURCE=entity; NIGHT_ENTITY={SWITCH}"
BY_DAY, BY_NIGHT = "1200", "2300"  # by the clock's default hours


@pytest.mark.parametrize("hhmm", [BY_DAY, BY_NIGHT])
def test_the_entity_decides_whatever_the_clock_says(tmp_path: Path, hhmm: str) -> None:
    assert _night(tmp_path, ENTITY, hhmm, f"{NOW} on {SWITCH}") == "night"
    assert _night(tmp_path, ENTITY, hhmm, f"{NOW} off {SWITCH}") == "day"
    # the oldest word that still counts, and one from this very second
    assert _night(tmp_path, ENTITY, hhmm, f"{NOW - 120} on {SWITCH}") == "night"
    assert _night(tmp_path, ENTITY, hhmm, f"{NOW - 120} off {SWITCH}") == "day"


UNUSABLE = [
    None,  # no file: the bridge has not asked yet, or is not running
    "",  # an empty file
    f"{NOW} unknown {SWITCH}",  # unavailable, unknown, or not an on/off entity
    f"{NOW} unavailable {SWITCH}",  # never written like this; not believed either
    f"{NOW} ON {SWITCH}",
    f"{NOW} 1 {SWITCH}",
    f"{NOW - 121} on {SWITCH}",  # too old: Home Assistant has not answered for 2 minutes
    f"{NOW - 121} off {SWITCH}",
    f"{NOW - 86400} on {SWITCH}",
    f"{NOW + 1} on {SWITCH}",  # from the future: the clock was set back
    f"{NOW + 1} off {SWITCH}",
    f"{NOW} on input_boolean.other",  # written for the entity that was set before
    f"{NOW} off input_boolean.other",
    f"{NOW} on",  # damaged
    f"{NOW} off",
    f"{NOW} on {SWITCH} extra",
    f"on {SWITCH}",
    f"0{NOW} on {SWITCH}",  # $(( )) would take a leading zero for octal and end the shell
    f"08 on {SWITCH}",
    f"0 on {SWITCH}",
    f"-5 on {SWITCH}",
    f"{NOW}.5 on {SWITCH}",
    f"soon on {SWITCH}",
    f"99999999999 on {SWITCH}",  # eleven digits
    f"999999999999999999999999 on {SWITCH}",
    f"* on {SWITCH}",
]


def test_without_a_fresh_on_or_off_the_clock_decides(tmp_path: Path) -> None:
    """Never a night or a day that lasts for ever: it is the clock again. In one shell, as in the
    script, which still has the last good word when a line it cannot use comes."""
    for number, line in enumerate(UNUSABLE):
        if line is not None:
            (tmp_path / f"bad{number}").write_text(line + "\n")
    for word in ("on", "off"):
        (tmp_path / word).write_text(f"{NOW} {word} {SWITCH}\n")
    script = (
        f"cd '{tmp_path}'; SHADOW=.; EPOCH={NOW}\n{CLOCK}\n{ENTITY}\n{DEFAULTS}\n"
        f"{NIGHT_ENTITY}\n{IS_NIGHT}\n"
        "say() { if is_night; then echo night; else echo day; fi; }\n"
        f"n=0; while [ $n -lt {len(UNUSABLE)} ]; do\n"
        f"    HHMM={BY_DAY}; cp on night; a=$(say); is_night\n"
        "    rm night; [ ! -e bad$n ] || cp bad$n night; b=$(say)\n"
        f"    HHMM={BY_NIGHT}; cp off night; c=$(say); is_night\n"
        "    rm night; [ ! -e bad$n ] || cp bad$n night; d=$(say)\n"
        '    echo "$a $b $c $d"; n=$((n + 1))\n'
        "done"
    )
    said = _sh(script).splitlines()
    wrong = [line for line, got in zip(UNUSABLE, said, strict=True) if got != "night day day night"]
    assert wrong == []


@pytest.mark.parametrize("stamp", ["08", "0777", "018", f"0{NOW}", "x", ""])
def test_a_damaged_night_file_prints_nothing_and_does_not_end_the_shell(
    tmp_path: Path, stamp: str
) -> None:
    """08 is no octal number: ``$(( ))`` on it prints an error and, in dash, ends the script."""
    (tmp_path / "night").write_text(f"{stamp} on {SWITCH}\n")
    script = (
        f"SHADOW={tmp_path}; EPOCH={NOW}; HHMM=1200\n{CLOCK}\n{ENTITY}\n{DEFAULTS}\n"
        f"{NIGHT_ENTITY}\n{IS_NIGHT}\n"
        "is_night; echo $?; night_entity; echo $?; rm $SHADOW/night; night_entity; echo $?"
    )
    done = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script], capture_output=True, text=True, check=True
    )
    assert (done.stdout.split(), done.stderr) == (["1", "1", "1"], "")


@pytest.mark.parametrize("hhmm", [BY_DAY, BY_NIGHT])
def test_the_entity_is_not_looked_at_with_the_clock_as_the_source(
    tmp_path: Path, hhmm: str
) -> None:
    by_clock = "night" if hhmm == BY_NIGHT else "day"
    for word in ("on", "off"):
        line = f"{NOW} {word} {SWITCH}"
        assert _night(tmp_path, f"NIGHT_ENTITY={SWITCH}", hhmm, line) == by_clock
        assert (
            _night(tmp_path, f"NIGHT_SOURCE=clock; NIGHT_ENTITY={SWITCH}", hhmm, line) == by_clock
        )
        # an entity file without the setting that names the entity
        assert _night(tmp_path, "NIGHT_SOURCE=entity", hhmm, line) == by_clock


def test_night_mode_off_is_no_night_whatever_the_entity_says(tmp_path: Path) -> None:
    assert _night(tmp_path, f"{ENTITY}; NIGHT_MODE=0", BY_NIGHT, f"{NOW} on {SWITCH}") == "day"


# ---------- the night flag for the UI's red tint ----------
def _start_up(settings: str) -> str:
    """What the display manager starts for the tint, with these settings."""
    lines = [line for line in DISPLAY.splitlines() if line.startswith("NIGHT_TINT=")]
    start = DISPLAY[
        DISPLAY.index('NIGHT_PID=""') : DISPLAY.index("wake_signal; wake_at=$got\nwhile")
    ]
    script = (
        f"{settings}\n{lines[0]}\nnight_loop() {{ echo started; }}\n{start}\n"
        'wait; echo "pid=${NIGHT_PID:+set}"'
    )
    return _sh(script)


def test_the_night_flag_is_kept_only_for_the_tint() -> None:
    assert _start_up("") == "pid=\n"  # nothing new set: no loop, no file
    assert _start_up("NIGHT_TINT=0") == "pid=\n"
    assert _start_up("NIGHT_TINT=on") == "pid=\n"
    assert _start_up("NIGHT_TINT=1") == "started\npid=set\n"


def test_the_night_flag_follows_the_night_and_is_written_when_it_changes(tmp_path: Path) -> None:
    plan = tmp_path / "plan"
    plan.write_text("0\n1\n1\n0\n")  # what is_night says at each later look
    script = (
        f"STATE_DIR={tmp_path}; NIGHT=0\n"
        'is_night() { [ "$NIGHT" = 1 ]; }\n'
        'mv() { echo wrote; command mv "$@"; }\n'
        'sleep() { echo "$(cat "$STATE_DIR/night") for $1 s"; read -r NIGHT <&3 || exit 0; }\n'
        f"exec 3< {plan}\n" + _shell_function("ha-kiosk-display.sh", "night_loop") + "\nnight_loop"
    )
    assert _sh(script).splitlines() == [
        "wrote",
        "0 for 15 s",
        "0 for 15 s",
        "wrote",
        "1 for 15 s",
        "1 for 15 s",
        "wrote",
        "0 for 15 s",
    ]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["night", "plan"]  # no .tmp left


def test_a_stopped_display_manager_leaves_a_lit_screen_and_no_night_flag(tmp_path: Path) -> None:
    """``systemctl stop``, from its trap line on. Whatever shows next has a screen that is on, and
    no loop is left behind that would write the flag again."""
    start = DISPLAY[DISPLAY.index("\ntrap '") : DISPLAY.index("wake_signal; wake_at=$got\nwhile")]
    script = (
        f"STATE_DIR='{tmp_path}'; SMART_DIM=1; NIGHT_TINT=1\n"
        'set_state() { echo "state $1"; }; set_gov() { echo "speed $1"; }\n'
        "build_photos() { :; }; ambient_loop() { exec sleep 60; }\n"
        'night_loop() { echo 1 > "$STATE_DIR/night"; exec sleep 60; }\n'
        f"{start}\n"
        'while [ ! -s "$STATE_DIR/night" ]; do sleep 0.01; done\n'
        'echo "$AMB_PID $NIGHT_PID" > "$STATE_DIR/loops"\n'
        "kill -TERM $$\necho 'went on'\n"
    )
    assert _sh(script).splitlines() == ["state awake", "speed schedutil"]
    assert not (tmp_path / "night").exists()
    for pid in (tmp_path / "loops").read_text().split():
        assert _ended(int(pid))


def _ended(pid: int) -> bool:
    for _ in range(500):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.01)
    return False


# ---------- the bridge asks Home Assistant ----------
class _Stop(Exception):
    pass


@pytest.fixture
def bridge(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """ha-kiosk-bridge.py with Brilliant's bus stubbed (nothing here touches the bus)."""
    stub = types.ModuleType("brilliant_bus")
    stub.Bus = object  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "brilliant_bus", stub)
    monkeypatch.setattr(sys, "path", sys.path[:])
    loader = importlib.machinery.SourceFileLoader(
        "ha_kiosk_bridge_night", str(KIOSK / "ha-kiosk-bridge.py")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _watch_night(
    bridge: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    polls: list[tuple[dict[str, str], Any]],
    capsys: pytest.CaptureFixture[str],
    has_token: bool = True,
) -> tuple[list[str | None], list[str], list[tuple[str, str, str]]]:
    """Runs the bridge's watch_night for one poll per entry: (the settings then, what Home
    Assistant answers: a state, or an exception). Returns the night file after each poll, what
    was logged, and what Home Assistant was asked. ``has_token=False``: the panel has no token file."""
    night_file = tmp_path / "shadow" / "night"
    if has_token:
        (tmp_path / "token").write_text("the-token\n")
    monkeypatch.setattr(bridge, "NIGHT_FILE", str(night_file))
    monkeypatch.setattr(bridge, "TOKEN_FILE", str(tmp_path / "token"))
    left = list(polls)
    seen: list[str | None] = []
    asked: list[tuple[str, str, str]] = []
    clock = [float(NOW)]

    def read_kiosk_env() -> dict[str, str]:
        return left[0][0]

    def ha_state(ha_url: str, token: str, entity: str) -> str:
        asked.append((ha_url, token, entity))
        answer = left[0][1]
        if isinstance(answer, Exception):
            raise answer
        return str(answer)

    def sleep(seconds: float) -> None:
        assert seconds == bridge.NIGHT_POLL_SECS
        seen.append(night_file.read_text() if night_file.exists() else None)
        left.pop(0)
        clock[0] += seconds
        if not left:
            raise _Stop

    monkeypatch.setattr(bridge, "read_kiosk_env", read_kiosk_env)
    monkeypatch.setattr(bridge, "ha_state", ha_state)
    monkeypatch.setattr(bridge, "time", types.SimpleNamespace(sleep=sleep, time=lambda: clock[0]))
    with pytest.raises(_Stop):
        bridge.watch_night()
    return seen, capsys.readouterr().out.splitlines(), asked


FOLLOWS = {"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": SWITCH, "HA_URL": "http://ha.test:8123/x"}


def test_the_bridge_writes_what_home_assistant_says(
    bridge: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    polls = [(FOLLOWS, "off"), (FOLLOWS, "off"), (FOLLOWS, "on"), (FOLLOWS, "unavailable")]
    seen, logged, asked = _watch_night(bridge, monkeypatch, tmp_path, polls, capsys)
    assert seen == [
        f"{NOW} off {SWITCH}",
        f"{NOW + 15} off {SWITCH}",  # rewritten with every answer: the time is what keeps it fresh
        f"{NOW + 30} on {SWITCH}",
        f"{NOW + 45} unknown {SWITCH}",
    ]
    assert asked == [("http://ha.test:8123/x", "the-token", SWITCH)] * 4
    assert logged == [  # changes only
        f"bridge: night follows {SWITCH}: off",
        f"bridge: night follows {SWITCH}: on",
        f"bridge: night follows {SWITCH}: unknown",
    ]
    assert not (tmp_path / "shadow" / "night.tmp").exists()


@pytest.mark.parametrize(
    "settings",
    [
        {},  # none of the new settings: Home Assistant is never asked, nothing is written
        {"NIGHT_SOURCE": "clock", "NIGHT_ENTITY": SWITCH},
        {"NIGHT_ENTITY": SWITCH},
        {"NIGHT_SOURCE": "entity"},
        {"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": ""},
        {"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": "switch.a, switch.b"},
        {"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": "Switch.Sleep"},
        {"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": "switch.sleep/../../config"},
        {"NIGHT_SOURCE": "Entity", "NIGHT_ENTITY": SWITCH},
        # written by hand with a space inside the quotes: the display manager would never take
        # a line about the trimmed id for this one, so nothing is asked and nothing is claimed
        {"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": SWITCH + " "},
        {"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": " " + SWITCH},
    ],
)
def test_the_bridge_asks_nothing_unless_an_entity_is_the_source(
    bridge: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    settings: dict[str, str],
) -> None:
    seen, logged, asked = _watch_night(
        bridge, monkeypatch, tmp_path, [(settings, "on")] * 2, capsys
    )
    assert (seen, logged, asked) == ([None, None], [], [])


def test_home_assistant_away_writes_nothing_and_is_said_once(
    bridge: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The file is left to go stale: the display manager then goes by its clock."""
    away = OSError("connection refused")
    polls = [(FOLLOWS, "on"), (FOLLOWS, away), (FOLLOWS, away), (FOLLOWS, "on")]
    seen, logged, _ = _watch_night(bridge, monkeypatch, tmp_path, polls, capsys)
    assert seen == [f"{NOW} on {SWITCH}"] * 3 + [f"{NOW + 45} on {SWITCH}"]
    assert logged == [
        f"bridge: night follows {SWITCH}: on",
        "bridge: night entity: connection refused (the display goes by its clock)",
        f"bridge: night follows {SWITCH}: on",
    ]


def test_the_bridge_follows_a_change_of_the_settings_without_a_restart(
    bridge: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    other = {**FOLLOWS, "NIGHT_ENTITY": "input_boolean.night"}
    polls = [({}, "on"), (FOLLOWS, "on"), (other, "off"), ({"NIGHT_SOURCE": "clock"}, "on")]
    seen, _, asked = _watch_night(bridge, monkeypatch, tmp_path, polls, capsys)
    assert seen == [
        None,
        f"{NOW + 15} on {SWITCH}",
        f"{NOW + 30} off input_boolean.night",
        f"{NOW + 30} off input_boolean.night",  # left behind; not for the clock, and going stale
    ]
    assert [entity for _, _, entity in asked] == [SWITCH, "input_boolean.night"]


def test_a_missing_token_is_reported_and_nothing_is_written(
    bridge: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seen, logged, asked = _watch_night(
        bridge, monkeypatch, tmp_path, [(FOLLOWS, "on")], capsys, has_token=False
    )
    assert (seen, asked) == ([None], [])
    assert len(logged) == 1
    assert logged[0].startswith("bridge: night entity: ")


@pytest.mark.parametrize(
    ("state", "word"),
    [
        ("on", "on"),
        ("off", "off"),
        ("unavailable", "unknown"),
        ("unknown", "unknown"),
        ("On", "unknown"),
        ("true", "unknown"),
        ("home", "unknown"),
        ("1", "unknown"),
        ("", "unknown"),
        ("on off", "unknown"),  # nothing with a blank reaches the three-field line
    ],
)
def test_only_on_and_off_are_a_night_and_a_day(
    bridge: types.ModuleType, state: str, word: str
) -> None:
    assert bridge.night_word(state) == word
    assert bridge.night_line(NOW + 0.9, word, SWITCH) == f"{NOW} {word} {SWITCH}"


class _Reply:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def __enter__(self) -> _Reply:
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def read(self, *_: Any) -> bytes:
        return self.body


def test_the_state_is_asked_of_home_assistants_rest_api_with_the_token(
    bridge: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests: list[tuple[str, str | None, float]] = []

    def urlopen(request: Any, timeout: float) -> _Reply:
        requests.append((request.full_url, request.get_header("Authorization"), timeout))
        return _Reply(json.dumps({"entity_id": SWITCH, "state": "on"}).encode())

    monkeypatch.setattr(bridge.urllib.request, "urlopen", urlopen)
    assert bridge.ha_state("http://ha.test:8123/wall-panel/home", "tok", SWITCH) == "on"
    assert requests == [(f"http://ha.test:8123/api/states/{SWITCH}", "Bearer tok", 5)]
    for no_url in ("", None, "ha.test:8123"):
        with pytest.raises(ValueError, match="no HA_URL"):
            bridge.ha_state(no_url, "tok", SWITCH)
    assert len(requests) == 1


def test_the_display_manager_reads_the_line_the_bridge_writes(
    bridge: types.ModuleType, tmp_path: Path
) -> None:
    for state, expected in (("on", "night"), ("off", "day"), ("unavailable", "day")):
        line = bridge.night_line(NOW - 30, bridge.night_word(state), SWITCH)
        assert _night(tmp_path, ENTITY, BY_DAY, line) == expected
    assert bridge.NIGHT_FILE == "/run/ha-kiosk-shadow/night"
    assert 'read_file "$SHADOW/night" ""; set -- $got' in NIGHT_ENTITY
    assert "\nSHADOW=/run/ha-kiosk-shadow\n" in DISPLAY


def test_a_few_polls_may_fail_before_the_display_manager_goes_back_to_the_clock(
    bridge: types.ModuleType,
) -> None:
    stale = int(re.findall(r"^NIGHT_ENTITY_STALE=(\d+)$", DISPLAY, re.M)[0])
    assert stale == 120
    assert stale >= 3 * (bridge.NIGHT_POLL_SECS + 5)  # three polls, each with its 5 s timeout


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("00:00", True),
        ("06:30", True),
        ("21:00", True),
        ("23:59", True),
        ("24:00", False),
        ("23:60", False),
        ("7:00", False),
        ("07:0", False),
        ("0700", False),
        ("07:00:00", False),
        (" 07:00", False),
        ("07:00\n", False),
        ("07.00", False),
        ("7pm", False),
        ("", False),
        ("$(reboot)", False),
        (None, False),
    ],
)
def test_a_night_time_is_hh_mm(bridge: types.ModuleType, value: Any, ok: bool) -> None:
    assert bridge.common.night_time(value) is ok
    if ok:  # and such a time is one the display manager's clock handles
        hours = f"SLEEP_START={value}; SLEEP_END=12:00"
        script = f"HHMM=1200\n{CLOCK}\n{hours}\n{DEFAULTS}\n{NIGHT_ENTITY}\n{IS_NIGHT}\nis_night"
        done = subprocess.run(  # noqa: S603
            ["/bin/sh", "-c", script], capture_output=True, text=True, check=False
        )
        assert done.stderr == ""


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        (SWITCH, True),
        ("input_boolean.night", True),
        ("schedule.night_2", True),
        ("binary_sensor.is_night", True),
        ("switch.", False),
        (".sleep", False),
        ("switch", False),
        ("switch.a.b", False),
        ("Switch.sleep", False),
        ("switch.sleep mode", False),
        ("switch.a,switch.b", False),
        ("switch.sleep\n", False),
        ("switch.sleep/../x", False),
        ("switch.sleep?x=1", False),
        ("switch." + "a" * 248, True),  # 255 characters
        ("switch." + "a" * 249, False),
        ("", False),
        (None, False),
    ],
)
def test_the_night_entity_is_one_entity_id(bridge: types.ModuleType, value: Any, ok: bool) -> None:
    assert bridge.common.night_entity_id(value) is ok


# ---------- Home Assistant: the entities on the panel's device ----------
def _config(k: Any, component: str, key: str) -> dict[str, Any]:
    topic = f"homeassistant/{component}/{NODE}/{key}/config"
    payloads = [p for t, p, _ in k.c.published if t == topic]
    assert len(payloads) == 1, topic
    config: dict[str, Any] = json.loads(payloads[0])
    return config


def _set(k: Any, key: str, payload: str) -> None:
    k._on_message(
        None, None, types.SimpleNamespace(topic=f"{k.base}/{key}/set", payload=payload.encode())
    )


NEW = ["sleep_start", "sleep_end", "night_source", "night_entity", "night_tint"]
NEW += ["night_tint_strength"]
RESTART = ["systemctl", "restart", "ha-kiosk-display"]


@pytest.mark.parametrize("env", [{}, {"KIOSK_MQTT": "kiosk", "MQTT_DEVICE_ID": "other"}])
def test_the_night_settings_are_offered_on_the_panels_device(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    env: dict[str, str],
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, env)
    k.publish_discovery()
    start, end = _config(k, "text", "sleep_start"), _config(k, "text", "sleep_end")
    assert (start["name"], end["name"]) == ("Night start", "Night end")
    for text in (start, end):  # MQTT discovery has no time entity
        assert (text["mode"], text["min"], text["max"]) == ("text", 5, 5)
        assert text["pattern"] == "([01][0-9]|2[0-3]):[0-5][0-9]"
    source = _config(k, "select", "night_source")
    assert (source["name"], source["options"]) == ("Night source", ["clock", "entity"])
    entity = _config(k, "text", "night_entity")
    assert (entity["name"], entity["min"], entity["max"]) == ("Night entity", 0, 255)
    assert re.fullmatch(entity["pattern"], "")  # it can be emptied in Home Assistant
    assert re.fullmatch(entity["pattern"], SWITCH)
    assert not re.fullmatch(entity["pattern"], "switch.a, switch.b")
    tint = _config(k, "switch", "night_tint")
    assert tint["name"] == "Night red tint"
    strength = _config(k, "number", "night_tint_strength")
    assert strength["name"] == "Night red tint strength"
    assert (strength["min"], strength["max"], strength["step"]) == (10, 100, 1)
    assert (strength["mode"], strength["unit_of_measurement"]) == ("slider", "%")
    for config, key in zip((start, end, source, entity, tint, strength), NEW, strict=True):
        assert config["state_topic"] == f"{k.base}/{key}"
        assert config["command_topic"] == f"{k.base}/{key}/set"
        assert config["entity_category"] == "config"
        assert config["unique_id"] == f"{NODE}_{key}"
    texts = {t.split("/")[-2] for t in k.c.configs() if t.split("/")[1] == "text"}
    # "Load 1 name" came later (test_kiosk_ha_settings.py): the wired light's name, not in kiosk mode.
    assert texts - {
        "load_name_0",
        "gesture_lights",
        "light_sensor",
        "ha_photo_folder",
        "screensaver_color",
        "custom_theme",
    } == {
        "sleep_start",
        "sleep_end",
        "night_entity",
    }


def test_home_assistant_sets_the_night_hours_and_only_as_hh_mm(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    _set(k, "sleep_start", "01:00")
    _set(k, "sleep_end", "09:00")
    hours = {"SLEEP_START": "01:00", "SLEEP_END": "09:00"}
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == hours
    assert mqtt_mod.restarts == [RESTART] * 2
    for payload in ("1:00", "25:00", "09:60", "0900", "09:00:00", "nine", "", "09:00; reboot"):
        _set(k, "sleep_start", payload)
        _set(k, "sleep_end", payload)
    _set(k, "sleep_end", "09:00")  # the same value: nothing to apply
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == hours  # the old times stay
    assert mqtt_mod.restarts == [RESTART] * 2
    _set(k, "sleep_start", "00:00")
    _set(k, "sleep_end", "23:59")
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == {"SLEEP_START": "00:00", "SLEEP_END": "23:59"}
    # the file as the display manager sources it
    script = (
        f". {mqtt_mod.OVERRIDES}\nHHMM=1200\n{CLOCK}\n{DEFAULTS}\n{NIGHT_ENTITY}\n{IS_NIGHT}\n"
        'is_night && echo "night $SLEEP_START $SLEEP_END"'
    )
    assert _sh(script) == "night 00:00 23:59\n"


def test_home_assistant_sets_the_night_source_and_entity(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    _set(k, "night_source", "entity")
    _set(k, "night_entity", SWITCH)
    follows = {"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": SWITCH}
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == follows
    assert mqtt_mod.restarts == [RESTART] * 2
    for payload in ("Entity", "sun", "", "clock entity"):
        _set(k, "night_source", payload)
    for payload in ("switch.a, switch.b", "Switch.Sleep", "sleep", "switch.x; reboot", "$(reboot)"):
        _set(k, "night_entity", payload)
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == follows
    assert mqtt_mod.restarts == [RESTART] * 2
    _set(k, "night_entity", "")  # emptied in Home Assistant: no entity, so the clock
    _set(k, "night_source", "clock")
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == {"NIGHT_SOURCE": "clock", "NIGHT_ENTITY": ""}
    assert mqtt_mod.restarts == [RESTART] * 4


def test_home_assistant_sets_the_tint_and_its_strength(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    _set(k, "night_tint_strength", "60")
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == {"NIGHT_TINT_STRENGTH": "60"}
    for payload, written in (
        ("9", "10"),
        ("0", "10"),
        ("-4", "10"),
        ("101", "100"),
        ("72.9", "72"),
    ):
        _set(k, "night_tint_strength", payload)
        assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == {"NIGHT_TINT_STRENGTH": written}
    _set(k, "night_tint_strength", "strong")  # logged, nothing written
    _set(k, "night_tint_strength", "")
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == {"NIGHT_TINT_STRENGTH": "72"}
    # Only the UI uses the strength, and it reads the file itself: the display is left running.
    assert mqtt_mod.restarts == []
    _set(k, "night_tint", "ON")  # the display manager starts keeping the night flag
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES)["NIGHT_TINT"] == "1"
    _set(k, "night_tint", "OFF")
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES)["NIGHT_TINT"] == "0"
    assert mqtt_mod.restarts == [RESTART] * 2


def test_the_night_entities_show_the_settings(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})

    def shown() -> list[str | None]:
        k.last = {}
        k._poll_settings(k._poll_display())
        return [k.last.get(key) for key in NEW]

    # nothing configured: the display manager's defaults, no entity, no tint
    assert shown() == ["21:00", "06:30", "clock", "", "OFF", "100"]
    for var, value in (
        ("SLEEP_START", "01:00"),
        ("SLEEP_END", "09:00"),
        ("NIGHT_SOURCE", "entity"),
        ("NIGHT_ENTITY", SWITCH),
        ("NIGHT_TINT", "1"),
        ("NIGHT_TINT_STRENGTH", "40"),
    ):
        set_override(mqtt_mod, var, value)
    assert shown() == ["01:00", "09:00", "entity", SWITCH, "ON", "40"]
    # written by hand: what the services make of it
    for var, value in (
        ("SLEEP_START", "9:00"),  # the text entity could not show it: left unpublished
        ("NIGHT_SOURCE", "sun"),
        ("NIGHT_ENTITY", "switch.a, switch.b"),
        ("NIGHT_TINT", "yes"),
        ("NIGHT_TINT_STRENGTH", "5"),
    ):
        set_override(mqtt_mod, var, value)
    assert shown() == [None, "09:00", "clock", "", "OFF", "10"]


def test_nothing_else_the_panel_publishes_changes(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """With none of the new settings: the states of every entity there was before."""
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    k._poll_settings(k._poll_display())
    new = [*NEW, "night_decided_by", "night_decided_by/attributes"]
    before = {
        "display_state": "unknown",
        "backlight": "",
        "screensaver": "ON",
        "night_mode": "ON",
        "motion_wake": "ON",
        "smart_dim": "ON",
        "motion_ends_screensaver": "OFF",
        "day_level": "15",
        "idle_brightness": "100",
        "motion_shows": "kiosk",
        "motion_stay_score": "60",
        "tab_labels": "auto",
        "text_scale": "1.0",
    }
    assert {key: k.last.get(key) for key in before} == before
    assert sorted(set(k.last) & set(new)) == sorted(new)


def test_the_tools_and_the_library_know_the_night_settings(
    mqtt_mod: types.ModuleType,  # noqa: F811
) -> None:
    """ha-kiosk-setup refuses a key that is not on its list, and the library validates the keys
    it is given against its own."""
    keys = {"SLEEP_START", "SLEEP_END", "NIGHT_SOURCE", "NIGHT_ENTITY", "NIGHT_TINT"}
    keys.add("NIGHT_TINT_STRENGTH")
    assert keys <= _setup_keys()
    k = _kiosk_mqtt(mqtt_mod, Path(mqtt_mod.OVERRIDES).parent.parent, {})
    for key, payload in zip(NEW, ("21:30", "07:00", "entity", SWITCH, "ON", "50"), strict=True):
        _set(k, key, payload)
    assert set(mqtt_mod.read_env(mqtt_mod.OVERRIDES)) == keys
    assert keys <= KNOWN_KEYS


def test_the_example_file_leaves_the_night_as_it_was() -> None:
    text = (ROOT / "config" / "kiosk.env.example").read_text(encoding="utf-8")
    for line in ("NIGHT_SOURCE=clock", "NIGHT_ENTITY=", "NIGHT_TINT=0", "NIGHT_TINT_STRENGTH=100"):
        assert f"\n{line}\n" in text
    assert "\nSLEEP_START=21:00\nSLEEP_END=06:30\n" in text


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        (None, "100"),
        ("", "100"),
        ("100", "100"),
        ("101", "100"),
        ("55", "55"),
        ("055", "55"),
        ("10", "10"),
        ("9", "10"),
        ("0", "10"),
        ("-5", "100"),
        ("5.5", "100"),
        ("strong", "100"),
        ("000055", "100"),  # six characters are no number here
    ],
)
def test_the_strength_shown_is_10_to_100(
    mqtt_mod: types.ModuleType,  # noqa: F811
    raw: str | None,
    shown: str,
) -> None:
    strength = mqtt_mod.SETTING_BY_KEY["night_tint_strength"]
    cfg = {} if raw is None else {"NIGHT_TINT_STRENGTH": raw}
    assert mqtt_mod.setting_state(strength, cfg) == shown


# ---------- the red tint in the native UI (read, not run) ----------
def test_the_tint_needs_nothing_the_panels_lack() -> None:
    """QtGraphicalEffects may not be installed: the tint is a plain ShaderEffect of QtQuick."""
    imports = set()
    for qml in (ROOT / "native").glob("*.qml"):
        imports |= set(re.findall(r"^import (Qt\S+)", qml.read_text(encoding="utf-8"), re.M))
    assert imports == {"QtQuick", "QtQuick.Window", "QtQuick.Particles", "QtMultimedia"} | {
        "QtWebSockets"
    }
    assert re.findall(r"^import (\S+ \S+)", MAIN_QML, re.M)[:2] == [
        "QtQuick 2.15",
        "QtQuick.Window 2.15",
    ]


def test_the_tint_costs_nothing_while_it_is_off() -> None:
    """The layer exists only while the screen is tinted; off, the scene is drawn straight to the
    window. And it is off unless NIGHT_TINT=1 and the display manager says that it is night."""
    assert MAIN_QML.count("layer.enabled") == 1
    assert "        layer.enabled: win.tintOn\n" in MAIN_QML
    assert "    readonly property bool tintOn: nightTint && night\n" in MAIN_QML
    assert "    property bool nightTint: false\n" in MAIN_QML
    assert "    property bool night: false\n" in MAIN_QML
    # the background the tinted scene brings along is not drawn either
    assert "Rectangle { anchors.fill: parent; color: Theme.bg; visible: win.tintOn }" in MAIN_QML
    # the night file is not even read without the setting
    assert 'var night = tint && Ha.readFile("/run/ha-kiosk-display/night").trim() === "1";' in (
        MAIN_QML
    )
    assert MAIN_QML.count("ShaderEffect") == 1  # and nothing else in the UI is a layer
    for qml in (ROOT / "native").glob("*.qml"):
        if qml.name != "main.qml":
            assert not re.search(r"\blayer\.", qml.read_text(encoding="utf-8"))


def test_everything_the_window_draws_is_in_the_tinted_scene() -> None:
    """Every page, overlay, the screensaver and the "Camera live" bar: the window itself holds
    only the scene, and timers and connections, which draw nothing."""
    direct = re.findall(r"^    ([A-Z]\w*) \{", MAIN_QML, re.M)
    assert sorted(set(direct)) == ["Connections", "Item", "Timer"]
    assert direct.count("Item") == 1
    scene = MAIN_QML[MAIN_QML.index("    Item {\n        id: scene\n") :]
    assert scene.rstrip().endswith("    }\n}")
    for part in (
        "        ListView {\n            id: pages",
        "        Rectangle {\n            id: tabs",
        "        Rectangle {\n            id: failToast",
        "        Item {\n            id: gest",
        "        Intercom {",
        "        Doorbell { anchors.fill: parent; z: 120 }",
        "        AlarmPad { anchors.fill: parent; z: 115 }",
        "        Rectangle {\n            id: liveBar",
        "        Screensaver {",
        "        Loader {\n            id: weatherPage",
    ):
        assert part in scene, part
    # nothing but the closing braces after the scene, and no line of it left at the window's level
    assert not re.search(
        r"^ {0,7}\S", scene[scene.index("\n") + 1 : scene.rindex("    }\n}")], re.M
    )


def _tint(strength: float) -> list[list[float]]:
    """The UI's colour matrix at a strength (0.1 to 1), row by row, from its own expression."""
    source = re.search(r"tintMatrix: Qt\.matrix4x4\((.*?)\)\n", MAIN_QML, re.S)
    assert source
    cells = [cell.strip() for cell in source.group(1).split(",")]
    assert len(cells) == 16
    values = []
    for cell in cells:
        cell = cell.replace("nightTintStrength", repr(strength))
        assert re.fullmatch(r"[0-9. +*-]+", cell)  # numbers, the strength, and + - * alone
        tree = ast.parse(cell, mode="eval")
        values.append(float(_number(tree.body)))
    return [values[row * 4 : row * 4 + 4] for row in range(4)]


def _number(node: ast.expr) -> float:
    if isinstance(node, ast.Constant):
        return float(node.value)
    assert isinstance(node, ast.BinOp)
    left, right = _number(node.left), _number(node.right)
    if isinstance(node.op, ast.Add):
        return left + right
    if isinstance(node.op, ast.Sub):
        return left - right
    assert isinstance(node.op, ast.Mult)
    return left * right


def _through(matrix: list[list[float]], colour: str) -> list[float]:
    pixel = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)] + [1.0]
    return [sum(cell * value for cell, value in zip(row, pixel, strict=True)) for row in matrix]


def test_the_tint_is_one_matrix_red_from_the_brightness() -> None:
    red_only = _tint(1.0)
    assert red_only == [
        [pytest.approx(0.299), 0.587, 0.114, 0],
        [0, 0, 0, 0],
        [0, 0, 0, 0],
        [0, 0, 0, 1],
    ]
    assert _through(red_only, "#ffffff") == [pytest.approx(1.0), 0, 0, 1]  # white: full red
    assert _through(red_only, "#000000") == [0, 0, 0, 1]
    # the "Camera live" bar: its red, white text, on the dark background; and blue stays visible
    bar, text, background = (_through(red_only, c)[0] for c in ("#ff6b6b", "#ffffff", "#0e1013"))
    assert background < 0.07 < 0.5 < bar < 0.7 < text
    assert _through(red_only, "#5ec2e8")[0] > 0.6
    for strength in (0.1, 0.25, 0.5, 0.75, 1.0):
        matrix = _tint(strength)
        keep = 1 - strength
        assert matrix[1] == [0, pytest.approx(keep), 0, 0]
        assert matrix[2] == [0, 0, pytest.approx(keep), 0]
        assert matrix[3] == [0, 0, 0, 1]  # nothing but colour changes
        assert sum(matrix[0]) == pytest.approx(1.0)  # white keeps its red: nothing gets brighter
        for colour in ("#ffffff", "#ff6b6b", "#5ec2e8", "#7bd88f", "#f5b54a", "#0e1013"):
            before = _through(matrix=[[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]], colour=colour)
            after = _through(matrix, colour)
            assert all(0 <= channel <= 1 + 1e-9 for channel in after)
            assert after[1] <= before[1]
            assert after[2] <= before[2]  # never more green or blue
    assert _tint(0.1)[0][0] == pytest.approx(0.9299)


def test_the_shader_is_one_multiply_in_plain_gles2() -> None:
    effect = MAIN_QML[MAIN_QML.index("layer.effect: ShaderEffect {") :]
    effect = effect[: effect.index("\n        }\n")]
    shader = "".join(re.findall(r'"([^"]*)"', effect))
    assert shader == (
        "varying highp vec2 qt_TexCoord0;"
        "uniform sampler2D source;"
        "uniform lowp float qt_Opacity;"
        "uniform mediump mat4 tint;"
        "void main() { gl_FragColor = (tint * texture2D(source, qt_TexCoord0)) * qt_Opacity; }"
    )
    assert "property matrix4x4 tint: win.tintMatrix" in effect
    assert "vertexShader" not in effect  # Qt's own


@needs_node
def test_the_ui_reads_the_tint_settings_as_the_services_write_them(
    mqtt_mod: types.ModuleType,  # noqa: F811
) -> None:
    """main.qml's own lines, with Ha.qml's own reader, on the overrides file the MQTT service
    writes and on some that a person did."""
    set_override(mqtt_mod, "NIGHT_TINT", "1")
    set_override(mqtt_mod, "NIGHT_TINT_STRENGTH", "40")
    texts = {
        Path(mqtt_mod.OVERRIDES).read_text(encoding="utf-8"): [True, 0.4],
        "NIGHT_TINT='1'\nNIGHT_TINT_STRENGTH='40'\n": [True, 0.4],
        "NIGHT_TINT=1\n": [True, 1],
        "NIGHT_TINT=11\nNIGHT_TINT_STRENGTH=3\n": [False, 0.1],
        "NIGHT_TINT=1\nNIGHT_TINT_STRENGTH=99999\n": [True, 1],
        "NIGHT_TINT=1\nNIGHT_TINT_STRENGTH=4x\n": [True, 1],
        # The services take "#" for a part of the value, the shell does not: no tint then.
        "NIGHT_TINT=1 # red at night\n": [False, 1],
        "": [False, 1],
    }
    made = re.search(r"^ +var tint = .*?;\n +var strength = .*?;$", MAIN_QML, re.M | re.S)
    assert made
    script = (
        f"{_function('parseEnv')}\n{READ_STDIN}"
        "console.log(JSON.stringify(input.map(function (text) { var conf = parseEnv(text);\n"
        f"{made.group()}\nreturn [tint, strength]; }})));"
    )
    assert _node(script, list(texts)) == list(texts.values())
    assert "var conf = Ha.settings()" in MAIN_QML


def test_the_web_ui_is_left_alone() -> None:
    web = (KIOSK / "kiosk.qml").read_text(encoding="utf-8")
    assert not re.search(r"\blayer\.", web)
    assert "NIGHT_TINT" not in web
    manual = (ROOT / "docs" / "MANUAL.md").read_text(encoding="utf-8")
    assert "The web UI (`KIOSK_MODE=web`) is not tinted." in manual


def test_the_night_flag_does_not_outlive_a_killed_display_manager() -> None:
    """The trap cannot run after SIGKILL or the OOM killer; systemd's ExecStopPost still does."""
    unit = (ROOT / "systemd" / "ha-kiosk-display.service").read_text(encoding="utf-8")
    service = unit[unit.index("[Service]") : unit.index("[Install]")].splitlines()
    assert "ExecStopPost=-/bin/rm -f /run/ha-kiosk-display/night" in service
    assert "ExecStart=/bin/sh /etc/ha-kiosk/ha-kiosk-display.sh" in service  # as before
    assert "STATE_DIR=/run/ha-kiosk-display" in DISPLAY


def test_a_night_file_that_cannot_be_written_is_said_once_and_not_called_followed(
    bridge: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "shadow").write_text("in the way\n")  # no directory can be made here
    seen, logged, asked = _watch_night(bridge, monkeypatch, tmp_path, [(FOLLOWS, "on")] * 3, capsys)
    assert seen == [None, None, None]
    assert len(asked) == 3  # it keeps trying
    assert len(logged) == 1
    assert logged[0].startswith("bridge: night signal: ")
    assert not any("follows" in line for line in logged)


def test_a_night_file_that_can_be_written_again_is_followed_and_a_new_failure_said(
    bridge: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    written: list[tuple[str, bool]] = []
    works = [False, False, True, False, False]

    def write_signal(path: str, text: str, quiet: bool = False) -> bool:
        written.append((text.split()[1], quiet))
        return works[len(written) - 1]

    monkeypatch.setattr(bridge, "write_signal", write_signal)
    polls = [(FOLLOWS, "on"), (FOLLOWS, "on"), (FOLLOWS, "on"), (FOLLOWS, "off"), ({}, "on")]
    polls += [(FOLLOWS, "off")]
    _, logged, _ = _watch_night(bridge, monkeypatch, tmp_path, polls, capsys)
    # quiet only straight after a failure; the clock in between (the fifth poll) starts afresh,
    # so the failure after it is said again
    assert written == [("on", False), ("on", True), ("on", True), ("off", False), ("off", False)]
    assert logged == [f"bridge: night follows {SWITCH}: on"]  # the one line that was written


WORDS = [
    f"{NOW} on {SWITCH}",
    f"{NOW} off {SWITCH}",
    f"{NOW - 120} on {SWITCH}",
    f"{NOW - 120} off {SWITCH}",
    f"{NOW - 121} on {SWITCH}",
    f"{NOW - 121} off {SWITCH}",
    f"{NOW + 1} on {SWITCH}",
    f"{NOW} unknown {SWITCH}",
    f"{NOW} ON {SWITCH}",
    f"{NOW} 1 {SWITCH}",
    f"{NOW} on input_boolean.other",
    f"{NOW} on",
    f"{NOW} on {SWITCH} extra",
    f"{NOW} on\n{NOW} on {SWITCH}",
    f"on {SWITCH}",
    f"0{NOW} on {SWITCH}",
    f"08 on {SWITCH}",
    f"0 on {SWITCH}",
    f"-5 on {SWITCH}",
    f"{NOW}.5 on {SWITCH}",
    f"soon on {SWITCH}",
    f"99999999999 on {SWITCH}",
    f"\u0661\u0668\u0660\u0660\u0660\u0660\u0660\u0660\u0660\u0660 on {SWITCH}",  # digits, not ASCII
    "",
]


@pytest.mark.parametrize("line", WORDS)
def test_the_mqtt_service_reads_the_night_file_as_the_display_manager_does(
    bridge: types.ModuleType, tmp_path: Path, line: str
) -> None:
    """What Home Assistant is told decides the night must be what does: the Python reading of
    the bridge's line against the shell's night_entity, line by line."""
    (tmp_path / "night").write_text(line + "\n", encoding="utf-8")
    script = (
        f"SHADOW={tmp_path}; EPOCH={NOW}; HHMM=1200\n{CLOCK}\n{ENTITY}\n{DEFAULTS}\n"
        f'{NIGHT_ENTITY}\nnight_entity && echo "$night_word" || true'
    )
    shell = _sh(script).strip()
    word = bridge.common.night_entity_word(line + "\n", SWITCH, NOW)
    assert (word if word in ("on", "off") else "") == shell
    assert word in ("on", "off", "unknown", "")
    source = bridge.common.night_decided_by(
        {"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": SWITCH}, line + "\n", NOW
    )[0]
    assert source == ("entity" if shell else "clock_fallback")
    assert _night(tmp_path, ENTITY, BY_DAY, line) == {"on": "night", "off": "day", "": "day"}[shell]
    stale = re.search(r"^NIGHT_ENTITY_STALE=(\d+)$", DISPLAY, re.M)
    assert stale
    assert int(stale.group(1)) == bridge.common.NIGHT_ENTITY_STALE


FRESH_ON, FRESH_OFF = f"{NOW} on {SWITCH}\n", f"{NOW} off {SWITCH}\n"
BY_ENTITY = {"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": SWITCH}


@pytest.mark.parametrize(
    ("cfg", "text", "expected"),
    [
        ({}, "", ("clock", "", "", "")),  # nothing set
        ({}, FRESH_ON, ("clock", "", "", "")),  # a file left behind is not looked at
        ({"NIGHT_SOURCE": "clock", "NIGHT_ENTITY": SWITCH}, FRESH_ON, ("clock", "", "", "")),
        ({"NIGHT_SOURCE": "Entity", "NIGHT_ENTITY": SWITCH}, FRESH_ON, ("clock", "", "", "")),
        ({"NIGHT_SOURCE": "", "NIGHT_ENTITY": SWITCH}, FRESH_ON, ("clock", "", "", "")),
        (BY_ENTITY, FRESH_ON, ("entity", SWITCH, "on", "")),
        (BY_ENTITY, FRESH_OFF, ("entity", SWITCH, "off", "")),
        (BY_ENTITY, "", ("clock_fallback", SWITCH, "", "no_answer")),  # no file
        (BY_ENTITY, f"{NOW - 121} on {SWITCH}\n", ("clock_fallback", SWITCH, "", "no_answer")),
        (BY_ENTITY, f"{NOW} on switch.other\n", ("clock_fallback", SWITCH, "", "no_answer")),
        (
            BY_ENTITY,
            f"{NOW} unknown {SWITCH}\n",
            ("clock_fallback", SWITCH, "unknown", "not_on_or_off"),
        ),
        ({"NIGHT_SOURCE": "entity"}, FRESH_ON, ("clock_fallback", "", "", "no_entity")),
        (
            {"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": SWITCH + " "},
            FRESH_ON,
            ("clock_fallback", "", "", "no_entity"),
        ),
        ({**BY_ENTITY, "NIGHT_MODE": "0"}, FRESH_ON, ("none", "", "", "")),
        ({"NIGHT_MODE": "0"}, "", ("none", "", "", "")),
        (
            {**BY_ENTITY, "NIGHT_MODE": ""},
            FRESH_ON,
            ("entity", SWITCH, "on", ""),
        ),  # ${NIGHT_MODE:-1}
        ({**BY_ENTITY, "NIGHT_MODE": "1"}, FRESH_OFF, ("entity", SWITCH, "off", "")),
    ],
)
def test_what_decides_the_night(
    bridge: types.ModuleType, cfg: dict[str, str], text: str, expected: tuple[str, ...]
) -> None:
    assert bridge.common.night_decided_by(cfg, text, NOW) == expected
    assert bridge.common.night_decided_by(cfg, text, NOW + 0.9) == expected  # whole seconds


def test_home_assistant_is_shown_what_decides_the_night(
    mqtt_mod: types.ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A panel set to follow an entity that does not answer goes by its clock: without this
    Home Assistant showed "entity" and the id as if it worked."""
    k = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    k.publish_discovery()
    config = _config(k, "sensor", "night_decided_by")
    assert config["name"] == "Night decided by"
    assert (config["entity_category"], config["device_class"]) == ("diagnostic", "enum")
    assert config["options"] == ["none", "clock", "entity", "clock_fallback"]
    assert config["state_topic"] == f"{k.base}/night_decided_by"
    assert config["json_attributes_topic"] == f"{k.base}/night_decided_by/attributes"
    assert "command_topic" not in config
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    monkeypatch.setattr(mqtt_mod, "SHADOW", str(shadow))
    clock = [float(NOW)]
    monkeypatch.setattr(mqtt_mod.time, "time", lambda: clock[0])

    def shown() -> tuple[str, dict[str, Any]]:
        k._poll_display()
        return k.last["night_decided_by"], json.loads(k.last["night_decided_by/attributes"])

    nothing = {"entity": None, "entity_state": None, "reason": None}
    assert shown() == ("clock", nothing)  # none of the new settings
    set_override(mqtt_mod, "NIGHT_SOURCE", "entity")
    assert shown() == ("clock_fallback", {**nothing, "reason": "no_entity"})
    set_override(mqtt_mod, "NIGHT_ENTITY", SWITCH)  # well formed, and nobody answers for it
    assert shown() == ("clock_fallback", {**nothing, "entity": SWITCH, "reason": "no_answer"})
    (shadow / "night").write_text(FRESH_ON)
    assert shown() == ("entity", {"entity": SWITCH, "entity_state": "on", "reason": None})
    published = len(k.c.published)
    clock[0] += 120
    assert shown()[0] == "entity"
    assert len(k.c.published) == published  # nothing new to say: nothing is sent again
    clock[0] += 1  # Home Assistant has not answered for over two minutes
    assert shown() == ("clock_fallback", {**nothing, "entity": SWITCH, "reason": "no_answer"})
    (shadow / "night").write_text(f"{int(clock[0])} unknown {SWITCH}\n")
    assert shown() == (
        "clock_fallback",
        {"entity": SWITCH, "entity_state": "unknown", "reason": "not_on_or_off"},
    )
    (shadow / "night").write_text(f"{int(clock[0])} off {SWITCH}\n")
    assert shown() == ("entity", {"entity": SWITCH, "entity_state": "off", "reason": None})
    set_override(mqtt_mod, "NIGHT_MODE", "0")
    assert shown() == ("none", nothing)
    state = [p for t, p, _ in k.c.published if t == f"{k.base}/night_decided_by"]
    assert state == ["clock", "clock_fallback", "entity", "clock_fallback", "entity", "none"]
    assert all(r for t, _, r in k.c.published if "night_decided_by" in t)  # retained


def _luminance(pixel: list[float]) -> float:
    """Relative luminance (WCAG) of an sRGB pixel with channels 0 to 1."""
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in pixel[:3]]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(one: list[float], other: list[float]) -> float:
    high, low = sorted((_luminance(one), _luminance(other)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _hex(pixel: list[float]) -> str:
    return "#" + "".join(f"{round(max(0.0, min(1.0, c)) * 255):02x}" for c in pixel[:3])


def test_the_camera_live_bar_reads_well_under_the_tint() -> None:
    """Arithmetic on the UI's own matrix and colours; not seen on a screen."""
    start = MAIN_QML.index("        Rectangle {\n            id: liveBar")
    bar = MAIN_QML[start : MAIN_QML.index("\n        }\n", start)]
    assert "color: win.liveOn ? Theme.red : Theme.card" in bar  # untinted: as it was
    assert "readonly property bool tinted: win.liveOn && win.tintOn" in bar
    ink = 'readonly property color ink: tinted ? "black" : win.liveOn ? Theme.onRed : Theme.text'
    assert ink in bar
    assert bar.count("color: liveBar.ink") == 3  # the dot and both lines of text
    assert '"white"; visible: win.liveOn' not in bar
    fill = re.search(
        r"Rectangle \{ anchors\.fill: parent; visible: liveBar\.tinted\n\s+"
        r"color: Qt\.rgba\(1, (.+?), (.+?), 1\) \}",
        bar,
    )
    assert fill
    assert fill.group(1) == fill.group(2) == "0.42 + 0.58 * win.nightTintStrength"
    assert bar.index(fill.group(0)) < bar.index("id: liveDot")  # under the text, not over it
    assert (
        'color: liveBar.tinted ? (liveStopMa.pressed ? "#404040" : "black") '
        ': liveStopMa.pressed ? "#e0e0e0" : "white"'
    ) in bar
    assert 'color: liveBar.tinted ? "white" : "#b3261e"; text: "Stop"' in bar
    # what the review found: white text on the bar's usual red, both through the full tint
    red_only = _tint(1.0)
    assert _contrast(_through(red_only, "#ff6b6b"), _through(red_only, "#ffffff")) < 2.5
    for strength in (0.1, 0.25, 0.5, 0.75, 1.0):
        matrix = _tint(strength)
        level = 0.42 + 0.58 * strength
        shown = _through(matrix, _hex([1.0, level, level]))
        ink, background = _through(matrix, "#000000"), _through(matrix, "#0e1013")
        assert shown[0] > 0.89  # brighter than its usual red would come out
        assert shown[0] > _through(matrix, "#ff6b6b")[0] + 0.02 * strength
        assert shown[0] - shown[1] > 0.5  # and red, not white or pink, at every strength
        assert _contrast(shown, ink) > 5  # its text and dot
        assert _contrast(shown, background) > 4.5  # the bar against the page
        button, label = ink, _through(matrix, "#ffffff")
        assert _contrast(button, label) > 5  # "Stop" on its button
        assert _contrast(button, shown) > 5  # and the button on the bar
