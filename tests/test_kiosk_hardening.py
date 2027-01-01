"""Commands reach the panel only from its own screen, and values from outside stay plain values.

The services' real HTTP handlers and message handlers run here, and the screen's own JavaScript is
taken out of the QML files and run in Node.
"""

from __future__ import annotations

import contextlib
import http.client
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from tests.test_kiosk_always_on_load import load_bridge  # noqa: F401  (fixture)
from tests.test_kiosk_discovery_withdraw import NODE, _kiosk_mqtt
from tests.test_kiosk_every_gang import _gangs
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent
REPEATS = range(3)
UI = {"X-Kiosk": "1"}
WEBSITE = {"Content-Type": "text/plain", "Origin": "https://unrelated.example"}


def _load(name: str) -> Any:
    sys.modules.setdefault("alsaaudio", types.ModuleType("alsaaudio"))  # only on the panel
    spec = importlib.util.spec_from_file_location(
        f"{name}_hardening", ROOT / "kiosk" / f"ha-kiosk-{name}.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@contextlib.contextmanager
def _serving(httpd: Any) -> Iterator[Any]:
    """ask(method, path, headers, body) -> (status, JSON answer or None)."""
    port = httpd.server_address[1]

    def ask(method: str, path: str, headers: dict[str, str], body: Any = None) -> Any:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            c.request(method, path, None if body is None else json.dumps(body), headers)
            r = c.getresponse()
            text = r.read()
            return r.status, json.loads(text) if text.startswith(b"{") else None
        finally:
            c.close()

    try:
        yield ask
    finally:
        httpd.shutdown()
        httpd.server_close()


# ---------- the services on 127.0.0.1 ----------
@pytest.fixture
def bridge(load_bridge: Any) -> Any:  # noqa: F811
    return load_bridge(_gangs())


@pytest.fixture
def ask_bridge(bridge: Any, socket_enabled: None) -> Iterator[Any]:
    httpd = bridge.ThreadingHTTPServer(("127.0.0.1", 0), bridge.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    with _serving(httpd) as ask:
        yield ask


def test_only_the_screen_can_command_the_bridge(
    bridge: Any, ask_bridge: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    done: list[str] = []
    monkeypatch.setattr(bridge, "lock_command", lambda _: done.append("/lock") or {"ok": True})
    monkeypatch.setattr(bridge, "alarm_command", lambda _: done.append("/alarm") or {"ok": True})
    monkeypatch.setattr(bridge.control, "apply", lambda *_: done.append("/load") or {"ok": True})
    monkeypatch.setattr(bridge.common, "wake_screen", lambda: done.append("/wake"))
    paths = ["/lock", "/alarm", "/load", "/wake"]
    for _ in REPEATS:
        for path in paths:
            assert ask_bridge("POST", path, WEBSITE, {})[0] == 403
            assert ask_bridge("POST", path, {**UI, "Host": "rebound.example:8765"}, {})[0] == 403
        assert done == []
        for path in paths:
            assert ask_bridge("POST", path, UI, {}) == (200, {"ok": True})
        assert done == paths
        done.clear()


def test_the_bridge_is_read_only_at_its_own_address(ask_bridge: Any) -> None:
    for _ in REPEATS:
        assert ask_bridge("GET", "/load", {})[0] == 200
        assert ask_bridge("GET", "/load", {"Host": "localhost:8765"})[0] == 200
        for host in ("rebound.example", "127.0.0.1.rebound.example", "127.0.0.1:1@x", ""):
            assert ask_bridge("GET", "/load", {"Host": host})[0] == 403


def test_the_strip_service_identifies_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(ROOT / "kiosk"))
    import slider_overlay

    sent: list[Any] = []

    def urlopen(req: Any, timeout: float) -> Any:
        sent.append(req)
        return contextlib.nullcontext()

    monkeypatch.setattr(slider_overlay.urllib.request, "urlopen", urlopen)
    slider_overlay.post_to_bridge({})
    assert sent[0].get_header("X-kiosk") == "1"


def test_only_the_screen_can_start_a_recording(socket_enabled: None) -> None:
    capture = _load("capture")
    capture.PORT = -1  # the control port is PORT + 1: any free one
    rec = Mock()
    rec.start.return_value = (True, "")
    rec.status.return_value = {"state": "idle"}
    rec.preview_frame.return_value = (200, {"jpeg": ""})
    paths = ["/start?kind=video", "/snapshot", "/stop", "/cancel", "/preview"]
    with _serving(capture.control_server(rec)) as ask:
        for _ in REPEATS:
            for path in paths:
                assert ask("GET", path, WEBSITE)[0] == 404
                assert ask("POST", path, WEBSITE)[0] == 403
                assert ask("POST", path, {**UI, "Host": "rebound.example"})[0] == 403
            for call in (rec.start, rec.stop, rec.cancel, rec.preview_frame):
                call.assert_not_called()
            assert ask("GET", "/status", {}) == (200, {"state": "idle"})
            assert ask("GET", "/status", {"Host": "rebound.example"})[0] == 403
            assert ask("POST", "/nothing", UI)[0] == 404
            answer = ask("POST", "/start?kind=video", UI)
            assert answer == (200, {"state": "idle", "ok": True, "reason": None})
            rec.start.assert_called_once_with("video", "panel")
            for path in paths[1:]:
                assert ask("POST", path, UI)[0] == 200
            assert rec.start.call_count == 2
            for call in (rec.stop, rec.cancel, rec.preview_frame):
                call.assert_called_once_with()
            for call in (rec.start, rec.stop, rec.cancel, rec.preview_frame):
                call.reset_mock()


def test_only_the_screen_can_open_the_intercom(socket_enabled: None) -> None:
    intercom = _load("intercom")
    intercom.PORT = -1
    ic = Mock(state="idle", target="All panels", mqtt=None)
    ic.talk.return_value = True
    ic.talking.is_set.return_value = False
    ic.target_options.return_value = ["All panels", "Kitchen"]
    with _serving(intercom.http_server(ic)) as ask:
        for _ in REPEATS:
            ic.target = "All panels"
            for path in ("/talk?on=1", "/tone", "/target?name=Kitchen"):
                assert ask("GET", path, WEBSITE)[0] == 404
                assert ask("POST", path, WEBSITE)[0] == 403
            ic.talk.assert_not_called()
            assert ic.target == "All panels"
            assert ask("GET", "/status", {"Host": "rebound.example"})[0] == 403
            assert ask("GET", "/status", {})[1]["target"] == "All panels"
            assert ask("POST", "/nothing", UI)[0] == 404
            assert ask("POST", "/target?name=Kitchen", UI)[1]["target"] == "Kitchen"
            assert ask("POST", "/talk?on=1", UI)[1]["ok"] is True
            ic.talk.assert_called_once_with(True, press="")
            assert ask("POST", "/talk?on=0", UI)[0] == 200
            ic.talk.assert_called_with(False, press="")
            ic.talk.reset_mock()


# ---------- alarm codes ----------
@pytest.fixture
def alarm(bridge: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The bridge with a fake armed alarm. Results come when the test calls ``results()``."""
    a = types.SimpleNamespace(state="armed_home", sent=0, waiting=[], now=1000.0, key="key")

    def send(*_: Any) -> None:
        a.sent += 1

    class Thread:
        def __init__(self, target: Any, daemon: bool) -> None:
            self.start = lambda: a.waiting.append(target)

    def sleep(secs: float) -> None:
        a.now += secs

    def results() -> None:
        waiting, a.waiting = a.waiting, []
        for check in waiting:
            check()

    a.results = results
    a.code = lambda: bridge.alarm_command({"mode": "disarmed", "pin": "0000"})
    a.health = bridge.health
    monkeypatch.setattr(
        bridge.ring, "raw_alarm", lambda: {"id": "x", "name": "A", "state": a.state}
    )
    monkeypatch.setattr(bridge.access, "check_control", lambda _: None)
    monkeypatch.setattr(bridge.control, "var", lambda *_: a.key)
    monkeypatch.setattr(bridge.control, "set_on", send)
    monkeypatch.setattr(bridge, "_encrypt_pin", lambda *_: "code")
    monkeypatch.setattr(bridge, "SEC_STATE", os.devnull)
    # The module's own names only: the real threading and time must keep working.
    # Timer: the word to the UI when a pause is over (tell_security), which these tests do not wait for.
    timer = types.SimpleNamespace(start=lambda: None)
    monkeypatch.setattr(
        bridge, "threading", types.SimpleNamespace(Thread=Thread, Timer=lambda *_: timer)
    )
    monkeypatch.setattr(bridge, "time", types.SimpleNamespace(time=lambda: a.now, sleep=sleep))
    bridge.health.caps["disarm"] = True
    return a


def test_codes_sent_quickly_get_no_extra_tries(alarm: Any) -> None:
    for _ in range(3):
        alarm.code()
    for _ in range(50):
        with pytest.raises(ValueError, match="still checking"):
            alarm.code()
    assert alarm.sent == 3
    alarm.results()
    with pytest.raises(ValueError, match="too many failed attempts"):
        alarm.code()

    for lockout in REPEATS:  # afterwards: one try per lockout
        alarm.now += 301
        alarm.code()
        with pytest.raises(ValueError, match="still checking"):
            alarm.code()
        alarm.results()
        with pytest.raises(ValueError, match="too many failed attempts"):
            alarm.code()
        assert alarm.sent == 4 + lockout


def test_the_right_code_always_clears_the_count(alarm: Any) -> None:
    for _ in range(5):
        alarm.state = "armed_home"
        alarm.code()
        alarm.results()
        alarm.code()
        alarm.state = "disarmed"
        alarm.results()
        assert (alarm.health.fails, alarm.health.pending) == (0, 0)
        assert alarm.health.last_disarm == "accepted"


def test_a_code_that_was_never_sent_is_not_counted(alarm: Any) -> None:
    alarm.key = ""
    for _ in range(5):
        with pytest.raises(ValueError, match="alarm key not available"):
            alarm.code()
    assert (alarm.health.fails, alarm.health.pending, alarm.sent) == (0, 0, 0)


def test_a_code_that_may_have_been_sent_is_counted(
    alarm: Any, bridge: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bridge.control, "set_on", Mock(side_effect=TimeoutError("bus")))
    for _ in range(3):
        with pytest.raises(TimeoutError):
            alarm.code()
    monkeypatch.setattr(bridge.ring, "raw_alarm", Mock(side_effect=RuntimeError("bus")))
    alarm.results()
    assert (alarm.health.fails, alarm.health.pending) == (3, 0)
    assert alarm.health.lockout_until > alarm.now


# ---------- retained MQTT messages ----------
def _message(topic: str, payload: str, retain: bool) -> Any:
    return types.SimpleNamespace(topic=topic, payload=payload.encode(), retain=retain)


class _Now:
    """threading.Thread that runs its target at once."""

    def __init__(self, target: Any, args: tuple[Any, ...] = (), daemon: bool = False) -> None:
        self.start = lambda: target(*args)


def _voice(monkeypatch: pytest.MonkeyPatch) -> Any:
    module = _load("voice")
    did = Mock()
    monkeypatch.setattr(module, "announce", did.announce)
    monkeypatch.setattr(module, "threading", types.SimpleNamespace(Thread=_Now))
    return module, types.SimpleNamespace(base="b", disc="h", c=Mock(), sat=did), did


def _capture(monkeypatch: pytest.MonkeyPatch) -> Any:
    did = Mock()
    did.start.return_value = (True, "")
    return _load("capture"), types.SimpleNamespace(base="b", disc="h", rec=did), did


def _intercom(monkeypatch: pytest.MonkeyPatch) -> Any:
    did = Mock()
    return _load("intercom"), types.SimpleNamespace(base="b", disc="h", peer_topic="p", ic=did), did


@pytest.mark.parametrize(
    ("load", "topic", "payload", "call"),
    [
        (_voice, "b/voice/talk", "", "talk"),
        (_voice, "b/voice/announce", "http://ha/a.wav", "announce"),
        (_capture, "b/capture/command", '{"action": "record", "kind": "audio"}', "start"),
        (_intercom, "b/intercom/talk/set", "ON", "talk"),
        (_intercom, "b/intercom/tone", "", "talk"),
    ],
)
def test_a_retained_command_does_not_use_the_microphone_or_speaker(
    monkeypatch: pytest.MonkeyPatch, load: Any, topic: str, payload: str, call: str
) -> None:
    module, link, did = load(monkeypatch)
    handler = next(
        c._on_message
        for c in vars(module).values()
        if isinstance(c, type) and hasattr(c, "_on_message")
    )
    for n in REPEATS:
        handler(link, None, None, _message(topic, payload, retain=True))
        assert getattr(did, call).call_count == n
        handler(link, None, None, _message(topic, payload, retain=False))
        assert getattr(did, call).call_count == n + 1


def test_a_retained_command_does_not_switch_lights_or_wake(
    mqtt_mod: types.ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    wake, control = Mock(), Mock()
    monkeypatch.setattr(mqtt_mod.common, "wake_screen", wake)
    link = _kiosk_mqtt(mqtt_mod, tmp_path, {})
    link.control = control
    link.extra = {1: {}}
    monkeypatch.setattr(link, "has_load", lambda: True, raising=False)
    base = f"brilliant_kiosk/{NODE}"
    for n in REPEATS:
        for retain in (True, False):
            for key in ("load/set", "load_1/set"):
                link._on_message(None, None, _message(f"{base}/{key}", '{"state":"ON"}', retain))
            link._on_message(None, None, _message(f"{base}/wake/press", "PRESS", retain))
            seen = n if retain else n + 1
            assert (control.apply.call_count, wake.call_count) == (2 * seen, seen)
    link._on_message(None, None, _message(f"{base}/screensaver/set", "ON", retain=True))
    assert mqtt_mod.read_env(mqtt_mod.OVERRIDES) == {"SCREENSAVER": "1"}  # a setting, not an act


# ---------- the screen's JavaScript ----------
def _node(script: str) -> Any:
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("Node is needed to test the screen's JavaScript")
        pytest.skip("Node is not installed")
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)  # noqa: S603
    return json.loads(done.stdout)


def _functions(name: str, *wanted: str) -> str:
    """Functions of a QML file, as they stand there."""
    text = (ROOT / "native" / name).read_text(encoding="utf-8")
    found = []
    for function in wanted:
        m = re.search(rf"^    function {function}\(.*?^    }}$", text, re.MULTILINE | re.DOTALL)
        assert m, function
        found.append(m.group(0))
    return "\n".join(found)


GOOD_STREAMS = [
    "rtsp://brilliant:aB3_-x@addon:8554/abc123_live",
    "rtsp://192.0.2.7/cam?channel=1&subtype=0#x",
    "rtsps://[2001:db8::1]:322/a%20b",
]
BAD_STREAMS = [
    "rtsp://addon/x ! fakesink",
    "rtsp://addon/x\tname=y",
    "rtsp://addon/x\n! fakesink",
    'rtsp://addon/"x"',
    "rtsp://addon/'x'",
    "rtsp://addon/x\\ y",
    "x ! rtsp://addon/x",
    "file:///etc/hostname",
]


def test_only_a_plain_stream_address_reaches_the_video_player() -> None:
    script = f"""
      var sensor, camera = {{ attributes: {{ friendly_name: "Front Door" }} }}, liveOn = true, liveMap = {{}};
      var Ha = {{ baseUrl: "http://192.0.2.1:8123", states: {{}}, _ring: {{}},
                 get: function (id) {{ return Ha.states[id] || null; }} }};
      console.log = function () {{}};
      with (Ha) {{ {_functions("Ha.qml", "ringBase", "ring")}
        Ha.ring = ring; }}
      {_functions("Doorbell.qml", "liveUrl", "safeUrl", "findLiveUrl")}
      var out = {{ ring: [], setting: [], cubo: [] }};
      {json.dumps(GOOD_STREAMS + BAD_STREAMS)}.forEach(function (url) {{
        Ha._ring = {{}}; liveMap = {{}};
        Ha.states = {{ "camera.front_door": camera, "sensor.front_door_info":
          {{ attributes: {{ friendly_name: "Front Door Info", stream_Source: url }} }} }};
        with (Ha) {{ out.ring.push(liveUrl("camera.front_door")); }}
        liveMap = {{ "camera.x": url }};
        out.setting.push(liveUrl("camera.x"));
        liveMap = {{}};
        Ha.states["camera.c"] = {{ attributes: {{ h264_transcode: true, rtsp_port: 8555, uid: url }} }};
        out.cubo.push(liveUrl("camera.c"));
      }});
      process.stdout.write(JSON.stringify(out));
    """
    out = _node(script)
    bad = [""] * len(BAD_STREAMS)
    assert out["setting"] == GOOD_STREAMS + bad
    assert out["ring"][0] == "rtsp://brilliant:aB3_-x@192.0.2.1:8554/abc123_live"
    assert out["ring"][len(GOOD_STREAMS) :] == bad
    assert not any(re.search(r"[\s\"'\\!]", url) for url in out["cubo"])
    assert out["cubo"][0].startswith("rtsp://192.0.2.1:8555/cuboai_h264_")


def test_the_sign_in_is_given_to_home_assistant_only() -> None:
    qml = (ROOT / "kiosk" / "kiosk.qml").read_text(encoding="utf-8")
    m = re.search(r'property string bootstrapJs: (.*?;")$', qml, re.MULTILINE | re.DOTALL)
    assert m
    script = f"""
      var token = "SECRET", stored;
      function visit(homeUrl, page) {{
        var js = {m.group(1)};
        stored = {{}};
        var location = {{ origin: page }};
        var localStorage = {{ getItem: function (k) {{ return stored[k] || null; }},
                             setItem: function (k, v) {{ stored[k] = v; }} }};
        eval(js);
        return JSON.stringify(stored).indexOf("SECRET") >= 0;
      }}
      var out = [];
      for (var i = 0; i < 3; i++) out.push([
        visit("http://192.0.2.1:8123", "http://192.0.2.1:8123"),
        visit("https://ha.example/lovelace/0?kiosk", "https://ha.example"),
        visit("http://192.0.2.1:8123", "https://unrelated.example"),
        visit("http://192.0.2.1:8123", "http://192.0.2.1:9000"),
        visit("https://ha.example", "https://ha.example.unrelated.example"),
        visit("about:blank", "null"),
        visit("nonsense", "https://unrelated.example")]);
      process.stdout.write(JSON.stringify(out));
    """
    assert _node(script) == [[True, True, False, False, False, False, False]] * 3


def test_the_screen_sends_the_header_with_every_command() -> None:
    for path in sorted((ROOT / "native").glob("*.qml")):
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"\w+\.open\((.*)", text):
            if '"POST"' in m.group(1) or "method," in m.group(1):
                assert '.setRequestHeader("X-Kiosk", "1")' in text[m.start() : m.start() + 220], (
                    path
                )
