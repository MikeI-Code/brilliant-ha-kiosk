"""How the UI follows Home Assistant's entities (native/Ha.qml): what the screens show first, the
rest in groups, and only what changed after that.

Ha.qml's own functions run in node against a small Home Assistant: ``house`` is its entities, and
``answer()`` answers what the panel has sent since the last time, by the filters it gave.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_hardening import _functions, _node

NATIVE = Path(__file__).resolve().parent.parent / "native"
HA_QML = (NATIVE / "Ha.qml").read_text(encoding="utf-8")

FUNCTIONS = (
    "get",
    "mayAsk",
    "want",
    "send",
    "_first",
    "_whenStarted",
    "_next",
    "_subscribe",
    "_take",
    "_handle",
    "_received",
    "_checkConnection",
    "_expectReply",
    "_noReply",
    "checkNow",
    "_timedOut",
    "callService",
    "_connectionLost",
)
HOUSE = r"""
var WebSocket = { Open: 1 }, sock = { status: 1, sendTextMessage: function (t) { out.push(JSON.parse(t)); } };
var out = [], told = [], loads = 0, all = 0, state = "RUNNING", refuse = false, due = 0;
var connected = false, status = "", downSince = 0, token = "t", rev = 0, states = {};
var _nextId = 1, _pending = {}, _svc = {}, _ring = {};
var _used = {}, _asked = {}, _seen = {}, _subs = {}, _groups = [], _all = false, _starting = false, loaded = false;
var _quietChecks = 0, current = false, reconnects = 0, reconnect = { restart: function () { reconnects++; } };
var waiting = false, _pinged = false, unlockPin = false;
var replyTimer = { running: false, interval: 0, left: 0, stop: function () { replyTimer.running = false; },
                   restart: function () { replyTimer.running = true; replyTimer.left = replyTimer.interval; } };
var nextGroup = { interval: 0, restart: function () { due = nextGroup.interval; }, stop: function () { due = 0; } };
console.log = function () {};
function entityUpdated(id) { told.push(id); }
function statesLoaded() { loads++; }
function allLoaded() { all++; }
function lovelaceUpdated() {}
function callFailed() {}
function callDone() {}
var house = {}, asked = [];
["light.hall", "light.den", "sun.sun", "camera.door", "cover.garage", "event.door_ding", "sensor.door_info",
 "sensor.attic", "sensor.wind", "sensor.7up", "switch.fan", "switch.pump", "number.level", "text.name",
 "todo.list", "scene.movie"].forEach(function (id) { house[id] = { s: "on", a: { friendly_name: id } }; });
function fits(f, id) {
  function named(p, key) { return !!p && !!p[key] && p[key].length > 0; }
  function glob(p) { return named(p, "entity_globs") && p.entity_globs.some(function (g) {
    return new RegExp("^" + g.replace(/\./g, "\\.").replace(/\*/g, ".*").replace(/\[!/g, "[^") + "$").test(id); }); }
  function has(p, key, x) { return named(p, key) && p[key].indexOf(x) >= 0; }
  var i = f.include, e = f.exclude, d = id.split(".")[0];
  if (has(i, "entities", id)) return true;
  if (has(e, "entities", id)) return false;
  if (i) return glob(i) || has(i, "domains", d);
  return !has(e, "domains", d);
}
function answer() {
  while (out.length) {
    var m = out.shift();
    if (m.type === "get_config") _handle({ id: m.id, type: "result", success: true, result: { state: state } });
    else if (m.type !== "subscribe_entities") _handle({ id: m.id, type: "result", success: true, result: null });
    else if (refuse && (m.include || m.exclude)) _handle({ id: m.id, type: "result", success: false, error: {} });
    else {
      var a = {};
      for (var id in house) if (fits(m, id)) a[id] = house[id];
      asked.push(Object.keys(a).sort());
      _handle({ id: m.id, type: "result", success: true, result: null });
      _handle({ id: m.id, type: "event", event: { a: a } });
      last = m.id;
    }
  }
}
var last = 0;
function connect() { _handle({ type: "auth_ok", ha_version: "1" }); answer(); }
function rest() { for (var n = 0; due && n < 50; n++) { due = 0; _next(); answer(); } }
function change(event) { told = []; _handle({ id: last, type: "event", event: event }); return told; }
"""


def _panel(script: str) -> Any:
    known = {}
    for name in ("_entityId", "_soon", "_ringMqtt", "_later"):
        end = r"/(?= )" if name == "_entityId" else r"\]$"
        found = re.search(rf"^    readonly property var {name}: (.*?{end})", HA_QML, re.M | re.S)
        assert found, name
        known[name] = found.group(1)
    return _node(
        "var log = console.log;\n"
        + "\n".join(f"var {name} = {value};" for name, value in known.items())
        + HOUSE
        + _functions("Ha.qml", *FUNCTIONS)
        + f"\nlog(JSON.stringify((function () {{ {script} }})()));"
    )


FIRST = [
    "camera.door",
    "cover.garage",
    "event.door_ding",
    "light.hall",
    "sensor.door_info",
    "sun.sun",
]


def test_what_the_screens_show_comes_first_and_with_it_what_they_look_up() -> None:
    got = _panel(
        """want('{"entity":"light.hall","weather":"weather.gone","name":"not an id"}');
        get("camera.no__such");
        connect();
        return [asked[0], loads, told, Object.keys(states).sort(), loaded];"""
    )
    # An id Home Assistant would refuse is left out: with it the whole request would be refused.
    assert got == [FIRST, 1, [], FIRST, False]


def test_the_rest_follows_in_groups_until_every_entity_is_there_once() -> None:
    got = _panel(
        """want('"light.hall"');
        connect();
        rest();
        const each = {};
        asked.forEach((ids) => ids.forEach((id) => (each[id] = (each[id] || 0) + 1)));
        return [Object.keys(states).sort().join() === Object.keys(house).sort().join(), loaded, all, loads,
                Object.keys(each).filter((id) => each[id] > 1), Math.max(...asked.slice(1).map((ids) => ids.length))];"""
    )
    # ring-mqtt's sensors come first by their names, and again with the sensors.
    assert got == [True, True, 1, 1, ["sensor.door_info"], 2]


def test_while_home_assistant_starts_only_the_first_group_is_asked_for() -> None:
    got = _panel(
        """state = "STARTING";
        connect();
        const waits = [due];
        for (let i = 0; i < 3; i++) { due = 0; _next(); answer(); waits.push(due); }
        const before = asked.length;
        state = "RUNNING";
        due = 0; _next(); answer();
        waits.push(due);
        const held = asked.length;
        rest();
        return [waits, before, held, loaded];"""
    )
    assert got == [[10000, 10000, 10000, 10000, 20000], 1, 1, True]


def test_a_change_alters_only_what_it_names_and_makes_a_new_state() -> None:
    got = _panel(
        """house["light.hall"].a = { brightness: 5, effect: "x" };
        want('"light.hall"');
        connect();
        const old = get("light.hall");
        const told = change({ c: { "light.hall": { "+": { a: { brightness: 9 } }, "-": { a: ["effect"] } } } });
        const dimmed = get("light.hall");
        change({ c: { "light.hall": { "+": { s: "off", lc: 1 } } } });
        return [told, old.attributes, dimmed, dimmed !== old, get("light.hall").state,
                change({ c: { "light.unheard_of": { "+": { s: "on" } } } })];"""
    )
    assert got == [
        ["light.hall"],
        {"brightness": 5, "effect": "x"},
        {"entity_id": "light.hall", "state": "on", "attributes": {"brightness": 9}},
        True,
        "off",
        [],
    ]


def test_entities_that_come_and_go_are_told_of() -> None:
    got = _panel(
        """connect();
        const came = change({ a: { "camera.new": { s: "idle", a: {} } } });
        const state = get("camera.new").state;
        return [came, state, change({ r: ["camera.new"] }), get("camera.new")];"""
    )
    assert got == [["camera.new"], "idle", ["camera.new"], None]


def test_after_a_lost_connection_old_states_stay_until_home_assistant_has_said_otherwise() -> None:
    got = _panel(
        """want('"light.hall","light.den"');
        connect();
        rest();
        delete house["light.den"]; delete house["todo.list"];
        connect();
        const soon = [get("light.den"), !!states["todo.list"], loaded];
        rest();
        return [...soon, "todo.list" in states, told.includes("todo.list"), loaded];"""
    )
    assert got == [None, True, False, False, True, True]


def test_a_picture_is_asked_for_only_once_home_assistant_has_its_camera_again() -> None:
    """It counts one of a camera it does not have as a failed sign-in, and can block the panel."""
    got = _panel(
        """const door = "http://ha/api/camera_proxy/camera.door?token=1&_=2", seen = [];
        const look = () => seen.push(mayAsk(door));
        look();
        connect(); look();                                   // it has named the camera
        _connectionLost(); look();
        const whole = house["camera.door"]; delete house["camera.door"];
        connect(); rest(); look();                           // back, but still without the camera
        change({ a: { "camera.door": { s: "unavailable", a: { restored: true } } } }); look();
        change({ a: { "camera.door": whole } }); look();
        change({ r: ["camera.door"] }); look();
        return seen;"""
    )
    assert got == [False, True, False, False, False, True, False]


def test_an_address_that_names_no_entity_may_always_be_asked_for() -> None:
    urls = ["", "http://ha/local/a.png", "https://x.example/cover.jpg", "qrc:/a.png"]
    asked = f"return {json.dumps(urls)}.map(mayAsk);"
    assert _panel(asked) == [True] * 4
    player = "http://ha/api/media_player_proxy/media_player.den/browse_media/x?token=1"
    assert _panel(f"return mayAsk({player!r});") is False


def test_a_dashboard_changed_meanwhile_does_not_wait_for_the_groups() -> None:
    got = _panel(
        """connect();
        want('"todo.list"');
        answer();
        const soon = !!states["todo.list"];
        rest();
        const before = asked.length;
        want('"scene.movie"');
        answer();
        return [soon, asked.length - before];"""
    )
    assert got == [True, 0]


def test_a_refused_filter_leaves_nothing_out() -> None:
    got = _panel(
        """refuse = true;
        connect();
        rest();
        return [asked.length, asked[0].length === Object.keys(house).length, loads, loaded];"""
    )
    assert got == [1, True, 1, True]


def test_messages_may_come_as_a_list_and_a_lost_connection_ends_the_groups() -> None:
    assert "coalesce_messages: 1" in _functions("Ha.qml", "_handle")
    assert "if (Array.isArray(m)) m.forEach(ha._handle); else ha._handle(m);" in HA_QML
    closed = HA_QML[HA_QML.index("onStatusChanged: {") :]
    assert "ha._connectionLost();" in closed[: closed.index("Timer {")]
    got = _panel("""connect();
        const before = [due > 0, Object.keys(_subs).length];
        _connectionLost();
        return [before, due, Object.keys(_subs).length, connected, current, status, reconnects];""")
    assert got == [[True, 1], 0, 0, False, False, "reconnecting", 1]


# look(n): n checks, 30 s apart. Returns what each one sent, or "down" once disconnected.
LOOKS = """
function look(n) {
  const seen = [];
  for (let i = 0; i < n; i++) {
    out = []; _checkConnection();
    seen.push(out.map((m) => m.type).join() || (connected ? "" : "down"));
  }
  return seen;
}
sock.active = true;
"""


def test_a_lost_connection_gets_one_ping_and_is_then_closed() -> None:
    """The socket never reports being closed: a ping after 1 minute, a reconnect after 2."""
    got = _panel(f"""{LOOKS} connect(); rest(); downSince = 0;
        return [current, look(5), current, status, sock.active, reconnects, downSince > 0];""")
    assert got == [True, ["", "", "ping", "", "down"], False, "reconnecting", False, 1, True]
    timer = "Timer { interval: 30000; running: ha.connected; repeat: true; onTriggered: ha._checkConnection() }"
    assert timer in HA_QML


# seconds(n): n seconds pass. Returns [second, event] for each ping, and for each change of the banner.
SECONDS = """
function banner() { return !connected ? "disconnected" : waiting ? "waiting" : ""; }
function seconds(n) {
  const seen = [];
  for (let s = 1; s <= n; s++) {
    const before = banner();
    out = [];
    if (replyTimer.running && (replyTimer.left -= 1000) <= 0) { replyTimer.running = false; _noReply(); }
    out.forEach((m) => seen.push([s, m.type]));
    if (banner() !== before) seen.push([s, banner()]);
  }
  return seen;
}
sock.active = true;
"""


def _reconnect() -> re.Match[str]:
    """The timer that connects again: [1] is its interval, and [2] is what it does."""
    timer = re.search(
        r"Timer \{\s+id: reconnect\s+interval: (\d+)\s+onTriggered: \{(.+?)\n        \}\n",
        HA_QML,
        re.DOTALL,
    )
    assert timer
    return timer


def _attempts(
    qt_gives_up: int, signed_in: int = 0, restarts: tuple[int, ...] = (), down: int = 0
) -> Any:
    """The seconds at which the UI starts to connect, in 5 minutes. Home Assistant never replies, or its
    ``auth_ok`` arrives ``signed_in`` seconds into an attempt. Qt reports an error after ``qt_gives_up``.
    At each of the ``restarts`` Home Assistant closes the connection, and for ``down`` seconds a proxy
    answers every attempt with an error. After an error, Qt reports "closed" only once the socket is
    switched off, while ``active = false`` is still being carried out."""
    limit = re.search(
        r"Timer \{ id: signIn; interval: (\d+); running: (.+?); onTriggered: (.+?) \}\n", HA_QML
    )
    again = _reconnect()
    assert limit
    return _panel(f"""
        const ha = {{ get connected() {{ return connected; }}, _timedOut: _timedOut }}, attempts = [];
        let now = 0, active = false, closed = true, started = 0, due = 0;
        Object.defineProperty(sock, "active", {{ get: () => active, set: (on) => {{
          if (on && !active) {{ attempts.push(now); started = now; closed = false; }}
          active = on;
          if (!on && !closed) {{ closed = true; _connectionLost(); }}
        }} }});
        reconnect.restart = () => {{ due = now + {again[1]} / 1000; }};
        const stop = () => {{ due = 0; }}, restarts = {list(restarts)};
        const again = () => {{ {again[2]}
        }};
        sock.active = true;
        for (now = 1; now <= 300; now++) {{
          if (now === due) again();
          const age = now - started;
          if (restarts.includes(now)) {{ closed = true; _connectionLost(); }}
          if (restarts.some((r) => now > r && now < r + {down})) {{
            if (active && !closed && age === 1) _connectionLost();
            continue;
          }}
          if (active && !connected && age && age === {signed_in}) connect();
          if (active && !connected && age && age === {qt_gives_up}) _connectionLost();
          if ({limit[2]} && age === {limit[1]} / 1000) {limit[3]};
        }}
        return [attempts, connected];""")


def test_a_sign_in_without_a_reply_is_started_again() -> None:
    """The network fails after the connection is open: Qt reports no error, and no message arrives."""
    assert _attempts(qt_gives_up=0) == [[0, 80, 160, 240], False]


def test_the_time_limit_does_not_end_an_attempt_that_qt_ends_itself() -> None:
    assert _attempts(qt_gives_up=60) == [[0, 65, 130, 195, 260], False]


def test_a_slow_sign_in_is_not_cut_off() -> None:
    assert _attempts(qt_gives_up=0, signed_in=70) == [[0], True]


@pytest.mark.parametrize("signed_in", [1, 4, 12])
def test_a_proxy_that_answers_for_home_assistant_does_not_start_a_loop(signed_in: int) -> None:
    """Three restarts: once Home Assistant is back, one connection is made, and it is left alone."""
    got = _attempts(qt_gives_up=0, signed_in=signed_in, restarts=(50, 130, 210), down=14)
    assert got == [[0, 55, 61, 67, 135, 141, 147, 215, 221, 227], True]


def test_a_connection_made_after_http_errors_is_kept() -> None:
    """A proxy answers 502 while Home Assistant restarts. Qt then reports the socket closed only when the
    timer deactivates it, so the timer is already running again when the next attempt connects."""
    again = _reconnect()
    got = _panel(f"""
        const stop = () => {{ due = 0; }}, attempts = [];
        let now = 0, active = true, due = 0;
        reconnect.restart = () => {{ due = now + {again[1]} / 1000; }};
        Object.defineProperty(sock, "active", {{ get: () => active, set: (on) => {{
          if (on === active) return;
          active = on;
          if (!on) return _connectionLost();
          attempts.push(now);
          if (now < 15) _connectionLost(); else connect();
        }} }});
        _connectionLost();
        for (now = 1; now <= 60; now++) if (now === due) {{ {again[2]}
        }}
        return [attempts, connected];""")
    assert got == [[5, 10, 15], True]


def test_a_tap_without_a_reply_shows_waiting_and_then_disconnected() -> None:
    got = _panel(f"""{SECONDS} connect(); rest();
        callService("light", "toggle", null, "light.den");
        const first = seconds(2);
        callService("light", "toggle", null, "light.den");  // does not start the wait again
        return [first, seconds(30), sock.active, reconnects];""")
    assert got == [[], [[1, "ping"], [3, "waiting"], [18, "disconnected"]], False, 1]


def test_the_banner_goes_away_when_a_busy_home_assistant_replies() -> None:
    got = _panel(f"""{SECONDS} connect(); rest();
        callService("light", "toggle", null, "light.den");
        const seen = seconds(15);
        _handle({{ id: 1, type: "pong" }});
        return [seen, banner(), seconds(60), connected];""")
    assert got == [[[3, "ping"], [5, "waiting"]], "", [], True]


def test_a_slow_script_is_no_lost_connection() -> None:
    """The script itself has not finished, but the ping is answered."""
    got = _panel(f"""{SECONDS} connect(); rest();
        callService("script", "good_night");
        const seen = seconds(3);
        _handle({{ id: 1, type: "pong" }});
        return [seen, seconds(60), connected];""")
    assert got == [[[3, "ping"]], [], True]


def test_a_tap_that_is_answered_sends_no_ping() -> None:
    got = _panel(f"""{SECONDS} connect(); rest();
        const id = callService("light", "toggle", null, "light.den");
        _handle({{ id: id, type: "result", success: true, result: null }});
        return seconds(60);""")
    assert got == []


def test_waking_the_screen_checks_a_quiet_connection() -> None:
    got = _panel(f"""{SECONDS} connect(); rest();
        out = []; checkNow();
        const active = out.length;
        _checkConnection();  // 30 s without a message
        out = []; checkNow(); checkNow();
        const quiet = out.map((m) => m.type);
        const seen = seconds(30);
        out = []; checkNow();  // nothing to check while disconnected
        return [active, quiet, seen, out.length];""")
    assert got == [0, ["ping"], [[2, "waiting"], [17, "disconnected"]], 0]
    main = (NATIVE / "main.qml").read_text(encoding="utf-8")
    assert '_prevDisplay !== "awake") { wakeFx.restart(); Ha.checkNow(); }' in main


def test_the_banner_says_waiting_in_the_background_too() -> None:
    got = _panel(f"""{SECONDS} connect(); rest();
        const seen = [];
        for (let i = 0; i < 5; i++) {{ _checkConnection(); seen.push(banner()); }}
        return seen;""")
    assert got == ["", "", "", "waiting", "disconnected"]
    main = (NATIVE / "main.qml").read_text(encoding="utf-8")
    assert 'if (Ha.connected) return "Waiting for Home Assistant to respond";' in main
    assert "visible: (!Ha.connected || Ha.waiting) &&" in main


def _contrast(a: str, b: str) -> float:
    def light(color: str) -> float:
        parts = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b_ = (p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_

    low, high = sorted((light(a), light(b)))
    return (high + 0.05) / (low + 0.05)


def test_the_banners_are_yellow_and_red_in_every_theme_and_easy_to_read() -> None:
    main = (NATIVE / "main.qml").read_text(encoding="utf-8")
    color = r'Ha\.connected \? "(#\w{6})" : "(#\w{6})"'
    found = re.search(rf"color tint: {color}\n\s+color: {color}; border\.color: tint", main)
    assert found
    yellow, red, behind_yellow, behind_red = found.groups()
    # WCAG asks for 4.5 for text of this size.
    assert _contrast(yellow, behind_yellow) > 10
    assert _contrast(red, behind_red) > 6.5


def test_a_quiet_connection_stays_open_when_the_ping_is_answered() -> None:
    got = _panel(f"""{LOOKS} connect(); rest();
        const seen = [];
        for (let i = 0; i < 20; i++) {{ seen.push(look(3).join()); _handle({{ id: 1, type: "pong" }}); }}
        return [Array.from(new Set(seen)), connected, reconnects];""")
    assert got == [[",,ping"], True, 0]


def test_no_ping_is_sent_while_messages_arrive() -> None:
    got = _panel(f"""{LOOKS} connect(); rest();
        const seen = [];
        for (let i = 0; i < 20; i++) {{
          seen.push(look(2).join());
          change({{ c: {{ "light.den": {{ "+": {{ s: "off" }} }} }} }});
        }}
        return [Array.from(new Set(seen)), connected, reconnects];""")
    assert got == [[","], True, 0]


def test_current_is_false_until_the_new_states_are_received() -> None:
    """After a reconnect, the states of the previous connection are still in memory."""
    got = _panel("""connect(); rest(); _connectionLost();
        const seen = [current, !!states["light.den"]];
        statesLoaded = function () { seen.push(current); };
        _handle({ type: "auth_ok", ha_version: "1" });
        seen.push(connected, current, !!states["light.den"]);
        answer();
        return seen;""")
    assert got == [False, True, True, False, True, True]


def test_what_is_used_without_being_on_a_dashboard_is_asked_for_too() -> None:
    """The room's speakers and the climate controller (Panel.qml), and the touch sliders' lights."""
    panel = (NATIVE / "Panel.qml").read_text(encoding="utf-8")
    assert "Ha.want(JSON.stringify(speakers.concat(climateController)));" in panel
    strips = (NATIVE / "StripOverlay.qml").read_text(encoding="utf-8")
    assert "strips = e.strips; Ha.want(JSON.stringify(strips));" in strips
    got = _panel(
        """connect();
        want(JSON.stringify(["media_player.den"].concat("")));
        want(JSON.stringify([{ strip: 1, label: "a.b c", entity: "light.den" }, { strip: 2, gang: 0 }]));
        const ids = out.map((m) => m.include.entities);
        answer();
        return [ids, get("light.den").state];"""
    )
    assert got == [[["media_player.den"], ["light.den"]], "on"]


def _layout(run: str) -> Any:
    """main.qml's layout from Home Assistant, with a dashboard that has one speaker."""
    return _node(
        f"""const log = [], names = {{}}, told = console.log; let answer = null;
        console.log = () => {{}};
        const Ha = {{ get: (id) => names[id] || null, want: (text) => log.push("want " + JSON.parse(text).pages[0]),
                     send: (m, cb) => cb(answer) }};
        const LovelaceLayout = {{ convert: (config, nameOf) => ({{ pages: [nameOf("media_player.den")] }}) }};
        class XMLHttpRequest {{ open() {{}} send() {{}} }}
        const cachePath = "";
        var layoutDashboard = "panel", layoutJson = "", layoutAgain = false, layout = {{}};
        var current = 0, captureEnabled = false;
        {_functions("main.qml", "setLayout", "fetchLayout")}
        {run}
        told(JSON.stringify(log));"""
    )


def test_the_dashboard_is_read_again_when_something_on_it_was_not_there_yet() -> None:
    got = _layout(
        """answer = { success: false }; fetchLayout(); log.push(layoutAgain);
        answer = { success: true, result: {} }; fetchLayout(); log.push(layoutAgain);
        names["media_player.den"] = { attributes: { friendly_name: "Den" } };
        fetchLayout(); log.push(layoutAgain, layout.pages[0]);"""
    )
    assert got == [True, "want media_player.den", True, "want Den", False, "Den"]
    main = (NATIVE / "main.qml").read_text(encoding="utf-8")
    assert "function onAllLoaded() { if (win.layoutAgain) win.fetchLayout(); }" in main


def _when_all_loaded(name: str, given: dict[str, Any], load: str) -> Any:
    text = (NATIVE / name).read_text(encoding="utf-8")
    found = re.search(r"^ *(function onAllLoaded\(\) \{.*\})$", text, re.M)
    assert found, name
    return _node(
        f"let asked = 0; const it = Object.assign({json.dumps(given)}, {{ {load}: () => asked++ }}), hero = it, page = it;"
        f"{found[1]} onAllLoaded(); console.log(asked);"
    )


def test_what_a_starting_home_assistant_could_not_answer_is_asked_once_more() -> None:
    for days, hours, asked in (([], [], 1), ([1], [], 1), ([1], [1], 0)):
        given = {"forecast": days, "hourly": hours}
        assert _when_all_loaded("Hero.qml", given, "loadForecast") == asked
    assert _when_all_loaded("MusicPage.qml", {"favorites": []}, "wantFavorites") == 1
    assert _when_all_loaded("MusicPage.qml", {"favorites": [1]}, "wantFavorites") == 0
