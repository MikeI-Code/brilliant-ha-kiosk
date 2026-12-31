"""Night by a Home Assistant entity (NIGHT_SOURCE=entity, NIGHT_ENTITY).

The way of an answer: the screen (main.qml) hears of a change over its connection to Home Assistant
and tells the bridge, the bridge writes a file, and ha-kiosk-display.sh goes by it. The real code of
each runs here: the screen's in node, the bridge's behind its HTTP server, the display service's in a
shell.
"""

from __future__ import annotations

import json
import re
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import DIMMER, load_bridge  # noqa: F401  (fixture)
from tests.test_kiosk_every_gang import _gangs
from tests.test_kiosk_ha_entities import _panel as _connection
from tests.test_kiosk_ha_settings import _change, _configs, _overrides, _panel, _send
from tests.test_kiosk_hardening import UI, _functions, _node
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)
from tests.test_kiosk_requests import _bridge
from tests.test_kiosk_touchscreen import DISPLAY, MAIN_LOOP, ROOT, SHELLS, STUBS, _part, _sh

ENTITY = "input_boolean.night"
FOLLOW = {"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": ENTITY}
NOW = 1_800_000_000
MAIN_QML = (ROOT / "native" / "main.qml").read_text("utf-8")


# ---------- the bridge ----------
@pytest.fixture
def bridge(load_bridge: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    """The bridge, with its file in ``tmp_path``, a clock (``bridge.clock``), and settings
    (``bridge.cfg``)."""
    module = load_bridge(_gangs())
    module.clock, module.cfg = [float(NOW)], dict(FOLLOW)
    monkeypatch.setattr(module.Night, "FILE", str(tmp_path / "shadow" / "night"))
    monkeypatch.setattr(module.time, "time", lambda: module.clock[0])
    monkeypatch.setattr(module.common, "read_settings", lambda: dict(module.cfg))
    module.night = module.Night()
    module.night.settings()
    return module


def _file(bridge: Any) -> str | None:
    path = Path(bridge.Night.FILE)
    return path.read_text() if path.exists() else None


def _hear(bridge: Any, state: str | None, entity: str = ENTITY) -> None:
    bridge.night.heard({"entity": entity, "state": state})


def _decided(bridge: Any) -> tuple[str, str | None]:
    source, about = bridge.night.decided_by(bridge.cfg)
    return source, about["reason"]


@pytest.fixture
def ask(bridge: Any, socket_enabled: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    # The heartbeat's own file is for a panel only: not written here, as on a full disk.
    makedirs = bridge.os.makedirs

    def no_run(path: str, **kw: Any) -> None:
        if path.startswith("/run/"):
            raise PermissionError(path)
        makedirs(path, **kw)

    monkeypatch.setattr(bridge.os, "makedirs", no_run)
    with _bridge(bridge) as asked:
        yield asked


def test_a_heartbeat_names_the_entity_and_brings_its_state(bridge: Any, ask: Any) -> None:
    answer = (200, {"ok": True, "night": ENTITY})
    assert ask("POST", "/heartbeat", UI, {"ha": "connected"}) == answer
    assert _file(bridge) is None
    for state in ("on", "off"):
        said = {"ha": "connected", "night": {"entity": ENTITY, "state": state}}
        assert ask("POST", "/heartbeat", UI, said) == answer
        assert _file(bridge) == f"{NOW} {state} {ENTITY}\n"


def test_only_the_screen_can_say_it(bridge: Any, ask: Any) -> None:
    said = {"ha": "connected", "night": {"entity": ENTITY, "state": "on"}}
    assert ask("POST", "/heartbeat", {}, said)[0] == 403
    assert _file(bridge) is None


@pytest.mark.parametrize(
    "said", [[], "x", None, {"night": "on"}, {"night": ["on"]}, {"night": {"state": "on"}}]
)
def test_a_damaged_heartbeat_is_answered_and_changes_nothing(
    bridge: Any, ask: Any, said: Any
) -> None:
    _hear(bridge, "off")
    assert ask("POST", "/heartbeat", UI, said) == (200, {"ok": True, "night": ENTITY})
    assert _file(bridge) == f"{NOW} off {ENTITY}\n"


@pytest.mark.parametrize("state", ["unavailable", "unknown", "home", "21", "", "ON", None])
def test_any_other_answer_keeps_the_last_one_for_ten_minutes(
    bridge: Any, state: str | None
) -> None:
    _hear(bridge, "on")
    bridge.clock[0] += 600
    _hear(bridge, state)
    assert _file(bridge) == f"{NOW} on {ENTITY}\n"
    assert _decided(bridge)[0] == "entity"
    bridge.clock[0] += 1
    assert _decided(bridge)[0] == "clock_fallback"


def test_the_sensor_says_why_the_clock_decides(bridge: Any) -> None:
    assert _decided(bridge) == ("clock_fallback", "no_answer")
    for state, why in [(None, "not_found"), ("unavailable", "not_on_or_off")]:
        _hear(bridge, state)
        assert _decided(bridge) == ("clock_fallback", why)
    _hear(bridge, "on")
    assert _decided(bridge) == ("entity", None)
    bridge.night.heard(None)  # the screen lost Home Assistant
    assert _decided(bridge) == ("entity", None)
    bridge.clock[0] += 601
    assert _decided(bridge) == ("clock_fallback", "no_answer")
    _hear(bridge, "off")
    bridge.clock[0] += 601  # the screen itself is gone
    assert _decided(bridge) == ("clock_fallback", "no_answer")
    bridge.clock[0] -= 700  # the clock was set back
    assert _decided(bridge)[0] == "clock_fallback"


@pytest.mark.parametrize(
    ("cfg", "expected"),
    [
        ({}, ("clock", None)),
        ({"NIGHT_ENTITY": ENTITY}, ("clock", None)),
        ({"NIGHT_SOURCE": "Entity", "NIGHT_ENTITY": ENTITY}, ("clock", None)),
        ({"NIGHT_SOURCE": "entity"}, ("clock_fallback", "no_entity")),
        ({"NIGHT_SOURCE": "entity", "NIGHT_ENTITY": "night"}, ("clock_fallback", "no_entity")),
        ({**FOLLOW, "NIGHT_MODE": "0"}, ("none", None)),
        ({**FOLLOW, "NIGHT_MODE": ""}, ("clock_fallback", "no_answer")),
    ],
)
def test_what_decides_by_the_settings(
    bridge: Any, cfg: dict[str, str], expected: tuple[str, str | None]
) -> None:
    bridge.cfg = cfg
    bridge.night.settings()
    assert _decided(bridge) == expected


@pytest.mark.parametrize(
    "cfg", [{"NIGHT_SOURCE": "clock", "NIGHT_ENTITY": ENTITY}, {"NIGHT_SOURCE": "entity"}, {}]
)
def test_without_an_entity_the_file_goes_and_nothing_is_written(
    bridge: Any, cfg: dict[str, str]
) -> None:
    _hear(bridge, "on")
    bridge.cfg = cfg
    bridge.settings_written({"NIGHT_SOURCE": "", "NIGHT_ENTITY": ""})
    assert bridge.night.entity == ""
    assert _file(bridge) is None
    _hear(bridge, "on")
    assert _file(bridge) is None


def test_another_entity_does_not_inherit_the_answer(bridge: Any) -> None:
    _hear(bridge, "on")
    bridge.cfg["NIGHT_ENTITY"] = "switch.sleep"
    bridge.settings_written({"NIGHT_ENTITY": "switch.sleep"})
    assert _file(bridge) is None
    _hear(bridge, "on")  # on its way when the setting changed
    assert _file(bridge) is None
    _hear(bridge, "off", "switch.sleep")
    assert _file(bridge) == f"{NOW} off switch.sleep\n"


def test_another_setting_leaves_the_answer(bridge: Any) -> None:
    _hear(bridge, "on")
    bridge.settings_written({"DAY_LEVEL": "9"})
    bridge.settings_written({"NIGHT_SOURCE": "entity"})
    assert _file(bridge) == f"{NOW} on {ENTITY}\n"
    assert _decided(bridge) == ("entity", None)


def test_a_restarted_bridge_goes_on_with_the_answer(bridge: Any) -> None:
    _hear(bridge, "on")
    bridge.night = bridge.Night()
    bridge.night.settings()
    assert _file(bridge) == f"{NOW} on {ENTITY}\n"
    assert _decided(bridge) == ("entity", None)
    bridge.cfg["NIGHT_ENTITY"] = "switch.sleep"  # changed while it was stopped
    bridge.night = bridge.Night()
    bridge.night.settings()
    assert _file(bridge) is None


@pytest.mark.parametrize("text", ["", "x", "x on " + ENTITY, f"{NOW} maybe {ENTITY}", "1 2 3 4"])
def test_a_damaged_file_does_not_stop_the_bridge(bridge: Any, text: str) -> None:
    Path(bridge.Night.FILE).parent.mkdir()
    Path(bridge.Night.FILE).write_text(text)
    bridge.night = bridge.Night()
    bridge.night.settings()
    assert _file(bridge) is None


def test_a_file_that_cannot_be_written_is_said_once_and_not_followed(
    bridge: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "shadow").write_text("not a folder")
    _hear(bridge, "on")
    _hear(bridge, "on")
    assert capsys.readouterr().out.count("night signal") == 1
    assert _decided(bridge)[0] == "clock_fallback"
    (tmp_path / "shadow").unlink()
    _hear(bridge, "on")
    assert _decided(bridge)[0] == "entity"


def test_only_news_is_passed_on(bridge: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The sensor's reader is woken by a new state, and the display's wait is ended by a new answer.
    The heartbeats that say the same again do neither."""
    did: list[str] = []
    monkeypatch.setattr(bridge.common, "nudge_display", lambda: did.append(_file(bridge) or ""))
    monkeypatch.setattr(bridge.changes, "mark", did.append)
    for state in ("off", "off", "on", "on"):
        _hear(bridge, state)
    # The answer is in the file before the display is told to look.
    assert did == ["night", f"{NOW} off {ENTITY}\n", "night", f"{NOW} on {ENTITY}\n"]
    did.clear()
    _hear(bridge, "unavailable")  # the last answer stays: only the sensor has something to say
    _hear(bridge, "unavailable")
    bridge.night.heard(None)
    _hear(bridge, "on")
    assert did == ["night"] * 3
    bridge.cfg.clear()
    bridge.night.settings()
    did.clear()
    _hear(bridge, "off")  # no entity decides
    assert did == []


def test_the_sensors_reader_waits_for_the_night(
    bridge: Any,
    mqtt_mod: types.ModuleType,  # noqa: F811
) -> None:
    assert "night" in mqtt_mod.KioskMqtt.KINDS
    reader = bridge.changes.reader(("night",))
    reader.wait(0, 0)
    assert reader.wait(0, 0) is False
    _hear(bridge, "on")
    assert reader.wait(0, 0) is True


def test_the_bridge_looks_at_the_settings_when_it_starts_and_when_they_change() -> None:
    source = (ROOT / "kiosk" / "ha-kiosk-bridge.py").read_text("utf-8")
    main = source[source.index("\ndef main():") :]
    assert main.index("night.settings()") < main.index("serve_forever()")
    assert "mqtt_link.night_decided_by = night.decided_by\n" in source


# ---------- the display service ----------
NIGHT = _part("NIGHT_STALE=", "# Returns 0 if the touchscreen produced")


def _is_night(root: Path, shell: str, line: str | None, clock: str = "1200", mode: str = "") -> str:
    if line is not None:
        (root / "night").write_text(line)
    out = _sh(
        shell,
        f"""SHADOW='{root}'; SLEEP_START=21:00; SLEEP_END=06:30; NIGHT_MODE={mode}
date() {{ case "$1" in +%s) echo {NOW} ;; *) echo {clock} ;; esac; }}
{NIGHT}
if is_night; then echo night; else echo day; fi""",
    )
    return " ".join(out)


@SHELLS
def test_the_entity_decides_whatever_the_time(tmp_path: Path, shell: str) -> None:
    for clock in ("1200", "2300", "0005"):
        assert _is_night(tmp_path, shell, f"{NOW} on {ENTITY}\n", clock) == "night"
        assert _is_night(tmp_path, shell, f"{NOW} off {ENTITY}\n", clock) == "day"
        assert _is_night(tmp_path, shell, f"{NOW} on {ENTITY}\n", clock, "0") == "day"


@SHELLS
@pytest.mark.parametrize(("age", "counts"), [(0, True), (600, True), (601, False), (-1, False)])
def test_an_answer_counts_for_ten_minutes(
    tmp_path: Path, shell: str, age: int, counts: bool
) -> None:
    assert _is_night(tmp_path, shell, f"{NOW - age} on x.y\n") == ("night" if counts else "day")
    clock = "day" if counts else "night"
    assert _is_night(tmp_path, shell, f"{NOW - age} off x.y\n", "2300") == clock


@SHELLS
@pytest.mark.parametrize(
    "line", [None, "", "\n", "on", f"{NOW}", f"{NOW} maybe x.y", "08 on x.y", "x on x.y",
             "-5 on x.y", "99999999999999999999 on x.y", "$(id) on x.y", "\x00\xff"],
)  # fmt: skip
def test_without_a_good_answer_the_clock_decides(
    tmp_path: Path, shell: str, line: str | None
) -> None:
    assert _is_night(tmp_path, shell, line) == "day"
    assert _is_night(tmp_path, shell, line, "2300") == "night"


def test_the_display_service_reads_what_the_bridge_writes(bridge: Any) -> None:
    root = Path(bridge.Night.FILE).parent
    for state, expected in (("on", "night"), ("off", "day"), ("unavailable", "day")):
        _hear(bridge, state)
        for clock in ("1200", "2300"):
            assert _is_night(root, "sh", None, clock) == expected
    assert f"\nNIGHT_STALE={bridge.Night.STALE}\n" in DISPLAY
    assert "\nSHADOW=/run/ha-kiosk-shadow\n" in DISPLAY


def _idle(root: Path, shell: str, looks: str) -> list[str]:
    """The real main loop with its real is_night: ``looks`` are what is in the file from each wait on
    (one word a wait: on, off, gone, or same)."""
    (root / "looks").write_text(looks.replace(" ", "\n") + "\n")
    return _sh(
        shell,
        f"""SHADOW='{root}'; SLEEP_START=21:00; SLEEP_END=06:30; SCREENSAVER=1
exec 3< '{root}/looks'
{STUBS}
date() {{ case "$1" in +%s) echo {NOW} ;; *) echo 1200 ;; esac; }}
{NIGHT}
{_part("TOUCH_REST=", "# Motion wake.")}
touched_within() {{
    read -r what <&3 || exit 0
    case "$what" in on|off) echo "{NOW} $what x.y" > "$SHADOW/night" ;; gone) rm "$SHADOW/night" ;; esac
    echo "$1"; return 1
}}
wake_requested() {{ return 1; }}
{MAIN_LOOP}""",
    )


@SHELLS
def test_an_idle_screen_follows_at_its_next_look(tmp_path: Path, shell: str) -> None:
    """The looks for a touch are 2 s apart: an answer shows after one, not after the clock's 30 s."""
    out = _idle(tmp_path, shell, "same same on same same off gone on")
    assert " ".join(out) == "awake 300 photos 2 2 asleep 2 2 2 photos 2 2 asleep"


@SHELLS
def test_a_screen_in_use_finishes_its_time_first(tmp_path: Path, shell: str) -> None:
    assert " ".join(_idle(tmp_path, shell, "on same")) == "awake 300 asleep 2"


@SHELLS
def test_without_an_entity_the_clock_is_looked_at_as_before(tmp_path: Path, shell: str) -> None:
    """Every 15th look, and no look costs a process more than before."""
    out = _idle(tmp_path, shell, " ".join(["same"] * 40))
    assert out == ["awake", "300", "photos", *["2"] * 39]
    read_night = _part("read_night() {", "night_entity() {")
    assert "$(" not in read_night
    assert "|" not in read_night


# ---------- the screen ----------
SCREEN = f"""
var sent = [], asked = [], reply = [], nightEntity = "", nightSaid = null, win = null, beatRun = 5, beats = 0;
var Ha = {{ status: "connected", connected: true, states: {{}}, get(id) {{ return Ha.states[id] || null; }},
           want(text) {{ asked.push(text); }}, ping() {{}}, live() {{ return Ha.connected; }} }};
var Panel = {{ bridgePost(path, body, cb) {{ sent.push([path, body]); reply.push(cb); }} }};
{_functions("main.qml", "nightState", "beat")}
function answer(r) {{ var all = reply; reply = []; all.forEach(function (cb) {{ cb(r); }}); }}
"""


def _screen(script: str) -> Any:
    return _node(f"{SCREEN}\n{script}\nprocess.stdout.write(JSON.stringify(sent));")


def test_the_screen_learns_the_entity_and_says_its_state() -> None:
    out = _node(f"""{SCREEN}
      beat(); answer({{ ok: true, night: "{ENTITY}" }});
      Ha.states["{ENTITY}"] = {{ state: "on" }};
      answer({{ ok: true, night: "{ENTITY}" }}); beat(); answer({{ ok: true, night: "{ENTITY}" }});
      Ha.connected = false; Ha.status = "reconnecting"; beat();
      process.stdout.write(JSON.stringify([sent, asked, nightSaid]));""")
    connected = {"ha": "connected"}
    assert out == [
        [
            ["/heartbeat", connected],
            [
                "/heartbeat",
                {**connected, "order": [5, 1], "night": {"entity": ENTITY, "state": None}},
            ],
            [
                "/heartbeat",
                {**connected, "order": [5, 2], "night": {"entity": ENTITY, "state": "on"}},
            ],
            ["/heartbeat", {"ha": "reconnecting", "order": [5, 3]}],
        ],
        [f'"{ENTITY}"'],
        "on",
    ]


@pytest.mark.parametrize(
    "reply", ["{ ok: true }", '{ ok: false, error: "x" }', '{ ok: true, night: "" }']
)
def test_the_screen_says_nothing_more_without_an_entity(reply: str) -> None:
    """The first two: an older bridge, and one that did not answer."""
    assert _screen(f"beat(); answer({reply}); beat();") == [["/heartbeat", {"ha": "connected"}]] * 2


def test_the_screen_stops_when_the_entity_is_taken_back() -> None:
    out = _screen(
        f"""nightEntity = "{ENTITY}"; beat(); answer({{ ok: true, night: "" }}); beat();"""
    )
    assert [set(body) for _, body in out] == [{"ha", "order", "night"}, {"ha"}]


def test_a_change_is_said_at_once_and_only_a_change_of_the_state() -> None:
    handler = re.search(
        r"function onEntityUpdated\(id\) \{ (if \(id === win\.nightEntity.*) \}\n", MAIN_QML
    )
    assert handler
    out = _screen(f"""win = {{ beat, nightState, get nightEntity() {{ return nightEntity; }}, get nightSaid() {{ return nightSaid; }} }};
      nightEntity = "{ENTITY}";
      function changed(id, state) {{ Ha.states[id] = {{ state: state }}; {handler.group(1)} }}
      changed("light.x", "on"); changed("{ENTITY}", "on"); changed("{ENTITY}", "on");
      changed("{ENTITY}", "off"); delete Ha.states["{ENTITY}"];
      (function (id) {{ {handler.group(1)} }})("{ENTITY}");""")
    assert [body["night"]["state"] for _, body in out] == ["on", "off", None]


def _beats(script: str) -> list[dict[str, Any]]:
    """The heartbeats of the screen, with the real code of its connection to the small Home Assistant
    of test_kiosk_ha_entities. ``pong()`` is Home Assistant answering what was sent since the last time."""
    out = _connection(
        _functions("Ha.qml", "ping", "live")
        + _functions("main.qml", "nightState", "beat")
        + f"""
var sent = [], beatRun = 5, beats = 0, nightSaid = null, nightEntity = "{ENTITY}";
var Ha = {{ get: get, want: want, ping: ping, live: live, get status() {{ return status; }} }};
var Panel = {{ bridgePost(path, body) {{ sent.push(body); }} }};
house[nightEntity] = {{ s: "on", a: {{}} }};
_used[nightEntity] = true;
statesLoaded = beat;
function pong() {{
  var pings = out.filter(function (m) {{ return m.type === "ping"; }});
  out = out.filter(function (m) {{ return m.type !== "ping"; }});
  answer();
  pings.forEach(function (m) {{ _handle({{ id: m.id, type: "pong" }}); }});
}}
function open() {{ out = []; _handle({{ type: "auth_ok", ha_version: "1" }}); }}
{script}
return sent;"""
    )
    assert isinstance(out, list)
    return out


def _states(beats: list[dict[str, Any]]) -> list[Any]:
    return [beat["night"]["state"] if "night" in beat else "-" for beat in beats]


def test_a_connection_that_died_silently_is_noticed_within_a_minute(bridge: Any) -> None:
    """It never reports being closed, so the screen goes on looking connected. The clock decides
    11 minutes later at most, and the entity again once Home Assistant is back."""
    beats = _beats("""open(); pong();
      for (var i = 0; i < 30; i++) { beat(); pong(); }
      for (i = 0; i < 4 * 360; i++) beat();
      pong(); beat();""")
    assert {beat["ha"] for beat in beats} == {"connected"}
    said = _states(beats)
    dead = said[31:-1]
    assert said[:31] == ["on"] * 31
    assert dead == ["on"] * 5 + ["-"] * (4 * 360 - 5)
    assert said[-1] == "on"

    decided = []
    for beat in beats:
        bridge.night.heard(beat.get("night"), beat["order"])
        decided.append(_decided(bridge)[0])
        bridge.clock[0] += 10
    assert decided.index("clock_fallback") - 31 <= 66
    assert set(decided[31 + 66 : -1]) == {"clock_fallback"}
    assert decided[-1] == "entity"


def test_any_message_shows_that_the_connection_lives() -> None:
    """A Home Assistant that is slow to answer a ping, but goes on telling of its entities."""
    said = _states(
        _beats("""open(); pong();
      for (var i = 0; i < 20; i++) { beat(); if (i % 4 === 3) _handle({ type: "event" }); }""")
    )
    assert said == ["on"] * 21


def test_an_old_state_is_not_said_before_the_new_ones_have_come() -> None:
    """After an outage the states of the last connection are still there when it is back."""
    beats = _beats("""open(); pong();
      connected = false; status = "reconnecting"; beat();
      house[nightEntity] = { s: "off", a: {} };
      open(); beat(); pong(); beat();""")
    assert _states(beats) == ["on", "-", "-", "off", "off"]
    assert [beat["order"] for beat in beats] == [[5, n] for n in range(1, 6)]


def test_no_ping_before_the_sign_in_is_done() -> None:
    """Home Assistant takes any message but the token for a bad sign-in, and ends the connection."""
    beats = _beats("""beat(); beat();
      sent.push(out.length);
      open(); beat();
      sent.push(out.filter(function (m) { return m.type === "ping"; }).length);""")
    assert (beats[2], beats[-1]) == (0, 1)


def test_the_connection_is_new_before_anyone_hears_that_it_is_there() -> None:
    handle = _functions("Ha.qml", "_handle")
    assert handle.index("_current = false;") < handle.index("connected = true;")
    first = _functions("Ha.qml", "_first")
    assert first.index("_current = true;") < first.index("statesLoaded();")


def test_a_heartbeat_that_was_overtaken_does_not_count(bridge: Any, ask: Any) -> None:
    def beat(state: str | None, order: Any) -> str | None:
        said = {"ha": "connected", "order": order}
        if state:
            said["night"] = {"entity": ENTITY, "state": state}
        assert ask("POST", "/heartbeat", UI, said) == (200, {"ok": True, "night": ENTITY})
        return (_file(bridge) or "").split(" ")[1]

    assert beat("off", [100, 7]) == "off"
    assert beat("on", [100, 9]) == "on"
    assert beat("off", [100, 8]) == "on"  # the older one
    assert beat(None, [100, 8]) == "on"
    assert _decided(bridge) == ("entity", None)
    assert beat("off", [90, 1]) == "off"  # the screen was started again, and its clock set back
    for damaged in (None, 3, [], [90], [90, "0"], [90, 0, 0], {"90": 0}):
        assert beat("on", damaged) == "on"
        assert beat("off", damaged) == "off"
    assert beat("on", [90, 2]) == "on"


def test_the_heartbeat_is_the_one_there_was() -> None:
    """Every 10 s and at once, as ha-kiosk-setup needs it: no timer was added for the night."""
    timer = "Timer { interval: 10000; running: true; repeat: true; triggeredOnStart: true\n"
    assert re.search(re.escape(timer) + r"\s+onTriggered: win\.beat\(\) \}", MAIN_QML)
    assert MAIN_QML.count('"/heartbeat"') == 1
    assert "function onStatesLoaded() { win.beat(); }" in MAIN_QML


# ---------- Home Assistant ----------
@pytest.fixture
def panel(mqtt_mod: types.ModuleType, tmp_path: Path) -> Any:  # noqa: F811
    return _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER})


def test_a_change_restarts_nothing_and_tells_the_bridge(panel: Any) -> None:
    told: list[dict[str, str]] = []
    panel.on_written = told.append
    _send(panel, "night_entity", ENTITY)
    _send(panel, "night_source", "entity")
    assert _change(panel) == ("applied", "night_source", None)
    assert _overrides(panel) == FOLLOW
    assert told == [{"NIGHT_ENTITY": ENTITY}, {"NIGHT_SOURCE": "entity"}]
    assert panel.mod.restarts == []


@pytest.mark.parametrize(
    "payload",
    ["night", "Switch.Night", "switch.a b", "switch.a,switch.b", "a.b.c", "x." + "a" * 254],
)
def test_what_is_not_one_entity_is_refused(panel: Any, payload: str) -> None:
    _send(panel, "night_entity", payload)
    assert _change(panel) == ("refused", "night_entity", "not_an_entity")
    assert _overrides(panel) == {}


def test_the_sensor_follows_the_bridge(panel: Any) -> None:
    config = _configs(panel)[("sensor", "night_decided_by")]
    assert config["options"] == ["none", "clock", "entity", "clock_fallback"]
    assert config["entity_category"] == "diagnostic"
    panel._poll_display()  # no bridge: nothing is said
    assert "night_decided_by" not in panel.last
    about = {"entity": ENTITY, "entity_state": "on", "reason": None}
    panel.night_decided_by = lambda cfg: ("entity", about)
    panel._poll_display()
    assert panel.last["night_decided_by"] == "entity"
    assert json.loads(panel.last["night_decided_by/attributes"]) == about
