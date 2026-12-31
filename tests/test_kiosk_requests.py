"""The screen asks only for what the panel has, and lets go of every request that fails.

Qt keeps the memory of a failed XMLHttpRequest until ``abort()`` is called on it, also after it has
ended. A panel that repeats such a request every few seconds runs out of memory in the end.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import (  # noqa: F401  (load_bridge is a fixture)
    ALWAYS_ON,
    DIMMER,
    load_bridge,
)
from tests.test_kiosk_hardening import _functions, _node, _serving

ROOT = Path(__file__).resolve().parent.parent
NATIVE = ROOT / "native"
GANG = "gangbox_peripheral_0"

REQUESTS = """
const log = [], later = [];
const Qt = { callLater: (f) => later.push(f) };
class XMLHttpRequest {
    open(method, url) { this.asked = [method, url]; }
    setRequestHeader() {}
    send() { if (given.status < 0) throw new Error("no such file");
             log.push(this.asked);
             this.readyState = 4; this.status = given.status; this.responseText = given.text;
             if (this.onreadystatechange) this.onreadystatechange(); }
    abort() { log.push("abort"); this.status = 0; this.responseText = ""; }
}
XMLHttpRequest.DONE = 4;
"""


# ---------- letting go ----------
def _ask(run: str, **given: Any) -> Any:
    script = (
        f"const given = {json.dumps(given)};{REQUESTS}{_functions('Ha.qml', 'readUrl', 'answered')}"
    )
    return _node(f"{script}\n{run}\nlater.forEach((f) => f()); console.log(JSON.stringify(log));")


ANSWERED = """
const x = new XMLHttpRequest(); x.readyState = given.ready; x.status = given.status; x.responseText = "text";
log.push(answered(x), x.status, x.responseText);
"""


@pytest.mark.parametrize("status", [0, 403, 404, 503])
def test_a_failed_answer_is_let_go_after_it_was_read(status: int) -> None:
    assert _ask(ANSWERED, status=status, ready=4) == [True, status, "text", "abort"]


def test_a_good_answer_is_left_alone() -> None:
    assert _ask(ANSWERED, status=200, ready=4) == [True, 200, "text"]


def test_a_request_still_under_way_is_not_cut_off() -> None:
    assert _ask(ANSWERED, status=503, ready=3) == [False, 503, "text"]


def test_a_file_is_let_go_and_its_text_kept() -> None:
    read = 'log.push(readUrl("file:///x"));'
    assert _ask(read, status=0, text="text") == [["GET", "file:///x"], "abort", "text"]


def test_a_missing_file_is_let_go() -> None:
    assert _ask('log.push(readUrl("file:///x"));', status=-1) == ["abort", ""]


def test_every_request_goes_through_the_two_that_let_go() -> None:
    """A handler that checks readyState itself, or a request without a handler, would leak."""
    # Not repeated: the icon table, and the write of the layout cache in main.qml. In Ha.qml it is
    # readUrl, tested above.
    once = {"Icons.qml": 1, "main.qml": 1, "Ha.qml": 1}
    for file in sorted(NATIVE.glob("*.qml")):
        text = file.read_text(encoding="utf-8")
        made = text.count("new XMLHttpRequest()") - once.get(file.name, 0)
        assert len(re.findall(r"(?<!function )\banswered\(\w+\)", text)) == made, file.name
        assert text.count("XMLHttpRequest.DONE") == (file.name == "Ha.qml"), file.name


# ---------- the wired load ----------
@contextmanager
def _bridge(module: Any) -> Iterator[Any]:
    httpd = module.ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    with _serving(httpd) as ask:
        yield ask


@pytest.mark.parametrize("gangs", [{}, {GANG: ALWAYS_ON}], ids=["plug-in", "always-on"])
def test_a_panel_without_a_load_says_so(
    load_bridge: Any,  # noqa: F811
    socket_enabled: None,
    gangs: dict[str, dict[str, str]],
) -> None:
    with _bridge(load_bridge(gangs)) as ask:
        assert ask("GET", "/load", {}) == (200, {"load": False})


def test_a_panel_with_a_load_answers_with_its_state(
    load_bridge: Any,  # noqa: F811
    socket_enabled: None,
) -> None:
    with _bridge(load_bridge({GANG: DIMMER})) as ask:
        status, state = ask("GET", "/load", {})
    assert (status, state["on"], state["brightness"]) == (200, True, 50)
    assert "load" not in state


def test_a_bus_that_is_away_is_not_a_panel_without_a_load(
    load_bridge: Any,  # noqa: F811
    socket_enabled: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def away(*_: Any) -> None:
        raise ConnectionError("the bus is starting")

    module = load_bridge({GANG: DIMMER})
    monkeypatch.setattr(module.control, "_with_bus", away)
    with _bridge(module) as ask:
        assert ask("GET", "/load", {})[0] == 503


def _panel(run: str, status: int, answer: Any) -> Any:
    given = {"status": status, "text": json.dumps(answer)}
    return _node(
        f"const given = {json.dumps(given)};{REQUESTS}"
        f"{_functions('Ha.qml', 'answered')} const Ha = {{ answered }}, bridge = '/load';"
        "var wired = true, noLoad = 0, available = true, on = true, level = 1, name = 'Lamp', dims = true;"
        "var told = {};"
        f"function changed() {{}} {_functions('Panel.qml', '_req')}\n{run}\n"
        "console.log(JSON.stringify([wired, available, log]));"
    )


def test_without_a_load_the_screen_has_nothing_to_switch() -> None:
    """A two-finger tap is load.toggle unless it is set to something else."""
    run = '_req("GET"); _req("POST", { toggle: true });'
    assert _panel(run, 200, {"load": False}) == [False, False, [["GET", "/load"]]]


def test_a_load_made_switchable_later_is_used() -> None:
    run = 'wired = available = false; _req("GET"); _req("POST", { toggle: true });'
    state = {"on": True, "brightness": 50, "has_level": True, "name": "Lamp"}
    assert _panel(run, 200, state) == [True, True, [["GET", "/load"], ["POST", "/load"]]]


def test_a_bridge_that_is_away_is_asked_again() -> None:
    assert _panel('_req("GET");', 503, {"error": "x"})[:2] == [True, False]


def _interval() -> str:
    text = (NATIVE / "Panel.qml").read_text(encoding="utf-8")
    timer = re.search(r"Timer \{ interval: (.*?);.*panel\.refresh\(\)", text)
    assert timer
    return timer[1].replace("panel.", "")


def test_without_a_load_the_screen_looks_once_a_minute_after_a_while() -> None:
    run = f"""const seen = []; for (let i = 0; i < 45; i++) {{ seen.push({_interval()}); _req("GET"); }}
        log.length = 0; log.push(...seen);"""
    assert _panel(run, 200, {"load": False}) == [False, False, [3000] * 40 + [60000] * 5]


def test_a_bridge_that_is_told_of_the_load_is_asked_once_a_minute() -> None:
    """The bridge says when the load changed (Panel.kindChanged): the look by the clock is only behind that."""
    run = f"""const seen = [{_interval()}]; told = {{ load: true }}; seen.push({_interval()});
        told = {{ load: false }}; seen.push({_interval()}); log.length = 0; log.push(...seen);"""
    assert _panel(run, 200, {"load": False})[2] == [3000, 60000, 3000]


def test_a_load_that_appears_late_after_a_restart_is_used_within_seconds() -> None:
    """Three restarts in one run: each time the first answers come before the load is there."""
    load = json.dumps({"on": True, "brightness": 50, "has_level": True, "name": "Lamp"})
    run = f"""const none = given.text, seen = [];
        for (let round = 0; round < 3; round++) {{
            given.text = none; for (let i = 0; i < 20; i++) _req("GET");
            seen.push(wired, {_interval()});
            given.text = {json.dumps(load)}; _req("GET"); seen.push(wired, noLoad, {_interval()});
        }}
        log.length = 0; log.push(...seen);"""
    assert _panel(run, 200, {"load": False}) == [True, True, [False, 3000, True, 0, 3000] * 3]


def test_an_answer_that_fails_starts_the_count_again() -> None:
    """Three times in one run: 39 answers without a load, a restart of the bridge, one more."""
    run = f"""const none = given.text, seen = [];
        for (let round = 0; round < 3; round++) {{
            given.status = 200; for (let i = 0; i < 39; i++) _req("GET");
            given.status = [0, 503, 500][round]; _req("GET");
            given.status = 200; _req("GET"); seen.push(noLoad, {_interval()});
            given.status = 503; _req("GET");
        }}
        log.length = 0; log.push(...seen);"""
    assert _panel(run, 200, {"load": False})[2] == [1, 3000] * 3


# ---------- what is not there ----------
def test_the_files_the_screen_keeps_reading_are_always_there(tmp_path: Path) -> None:
    """Qt also keeps a little memory for each file that is not there, whatever is done about it."""
    script = (ROOT / "kiosk" / "ha-kiosk-display.sh").read_text(encoding="utf-8")
    line = next(row for row in script.splitlines() if row.startswith("for f in "))
    line = line.replace("/var/lib/ha-kiosk/", f"{tmp_path}/")
    (tmp_path / "page").write_text("2")
    for _ in range(2):
        subprocess.run(["/bin/sh", "-ec", f'STATE_DIR="{tmp_path}"\n{line}'], check=True)  # noqa: S603
        found = {f.name: f.read_text() for f in tmp_path.iterdir()}
        assert found == {"page": "2", "overrides.env": ""}


def test_a_folder_that_cannot_be_written_does_not_stop_the_display_service(tmp_path: Path) -> None:
    script = (ROOT / "kiosk" / "ha-kiosk-display.sh").read_text(encoding="utf-8")
    line = next(row for row in script.splitlines() if row.startswith("for f in "))
    line = line.replace("/var/lib/ha-kiosk/", f"{tmp_path}/missing/")
    done = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", f'STATE_DIR="{tmp_path}/missing"\n{line}\necho went on'],
        capture_output=True,
        text=True,
        check=True,
    )
    assert (done.stdout, done.stderr) == ("went on\n", "")


def test_the_intercom_is_only_called_where_it_is_on() -> None:
    text = (NATIVE / "Intercom.qml").read_text(encoding="utf-8")
    calls = re.findall(r"^\s*(.*ic\.call\(\"/status\"\).*)$", text, re.MULTILINE)
    assert len(calls) == 1
    # What Home Assistant's "Intercom" switch stored in overrides.env wins; without it, kiosk.env.
    pattern = re.match(
        r"if \(set \? set\[1\] === \"1\" : /(.*)/m\.test\(Ha\.readFile\(.*kiosk\.env\"\)\)\)",
        calls[0],
    )
    assert pattern
    for env, on in {"KIOSK_INTERCOM=1": 1, 'A=2\nKIOSK_INTERCOM="1"': 1, "KIOSK_INTERCOM='1'": 1, "KIOSK_INTERCOM=0": 0,
                    "#KIOSK_INTERCOM=1": 0, "": 0}.items():  # fmt: skip
        assert bool(re.search(pattern[1], env, re.MULTILINE)) == bool(on), env
