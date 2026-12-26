"""The voice satellite and the intercom: when they open the microphone, and what closes it again.

Plain pytest: both services loaded whole, with a stand-in for ALSA that counts what is open. No
microphone, speaker or network is used.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import threading
import types
from collections.abc import Callable
from typing import Any

import pytest

from tests.test_kiosk_audio import QUIET_BLOCKS
from tests.test_kiosk_hardware import KIOSK

LOCKED = ["0", "off", "False", " no ", "locked", "0 # lock the mic"]
OPEN = [None, "", "1", "Yes"]


class Alsa(types.ModuleType):
    """alsaaudio: ``microphones`` is every capture device opened, each saying whether it is closed."""

    PCM_CAPTURE, PCM_PLAYBACK, PCM_FORMAT_S16_LE = "capture", "playback", "S16_LE"

    def __init__(self) -> None:
        super().__init__("alsaaudio")
        self.microphones: list[Any] = []
        self.reads = 0
        self.on_read: Callable[[int], None] = lambda _n: None
        self.silent = False

    def PCM(self, kind: str, **_settings: Any) -> Any:
        assert kind == self.PCM_CAPTURE
        mic = types.SimpleNamespace(closed=False, read=self._read)
        mic.close = lambda: setattr(mic, "closed", True)
        self.microphones.append(mic)
        return mic

    def _read(self) -> tuple[int, bytes]:
        self.reads += 1
        assert self.reads < 5000, "the microphone stays open"
        self.on_read(self.reads)
        block = QUIET_BLOCKS[self.reads % len(QUIET_BLOCKS)]
        return (-32, b"") if self.silent else (len(block) // 2, block)

    @property
    def still_open(self) -> int:
        return sum(not mic.closed for mic in self.microphones)


@pytest.fixture
def alsa(monkeypatch: pytest.MonkeyPatch) -> Alsa:
    made = Alsa()
    monkeypatch.setitem(sys.modules, "alsaaudio", made)
    monkeypatch.setattr(sys, "path", sys.path[:])
    return made


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    time = monotonic

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _load(monkeypatch: pytest.MonkeyPatch, name: str, **env: str | None) -> Any:
    """The service with ``env`` as its unit's environment; its threads run where they are started."""
    for key in ("ALLOW_MIC", "INTERCOM_MIC", "KIOSK_VOICE", "HA_URL", "INTERCOM_MAX_SECS"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        if value is not None:
            monkeypatch.setenv(key, value)
    loader = importlib.machinery.SourceFileLoader(
        f"{name}_under_test", str(KIOSK / f"ha-kiosk-{name}.py")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec
    module: Any = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    module.clock = Clock()
    monkeypatch.setattr(module, "time", module.clock)
    module.said = []
    monkeypatch.setattr(module, "log", module.said.append)
    return module


# ---------- intercom ----------
class Threads:
    """Keeps what a service would run on its own; ``go`` runs it."""

    def __init__(self) -> None:
        self.waiting: list[Callable[[], None]] = []
        self.Lock, self.Event = threading.Lock, threading.Event

    def Thread(self, target: Any, args: tuple[Any, ...] = (), daemon: bool = False) -> Any:
        return types.SimpleNamespace(start=lambda: self.waiting.append(lambda: target(*args)))

    def go(self) -> None:
        while self.waiting:
            self.waiting.pop(0)()


def _intercom(monkeypatch: pytest.MonkeyPatch, **env: str | None) -> Any:
    """The service with one other panel to talk to; ``sent`` is what went to it."""
    mod = _load(monkeypatch, "intercom", **env)
    mod.threads, mod.sent = Threads(), []
    monkeypatch.setattr(mod, "threading", mod.threads)
    link = types.SimpleNamespace(
        bind=lambda _a: None, sendto=lambda data, to: mod.sent.append((data, to))
    )
    monkeypatch.setattr(
        mod, "socket", types.SimpleNamespace(socket=lambda *_a: link, AF_INET=0, SOCK_DGRAM=0)
    )
    mod.ic = mod.Intercom("brilliant_me", "Hall", "10.0.0.1")
    mod.threads.waiting.clear()  # its two endless loops: receiving and playing
    mod.ic.peers["brilliant_other"] = {"name": "Office", "host": "10.0.0.2", "port": 10710}
    mod.mqtt = mod.IntercomMqtt.__new__(mod.IntercomMqtt)
    mod.mqtt.ic, mod.mqtt.base, mod.mqtt.disc = mod.ic, "b/brilliant_me", "homeassistant"
    mod.mqtt.peer_topic = "b/intercom/peers"
    mod.mqtt.c = types.SimpleNamespace(publish=lambda *_a, **_k: None)
    return mod


def _said_over_mqtt(service: Any, topic: str, payload: str, retain: bool) -> None:
    message = types.SimpleNamespace(topic=topic, payload=payload.encode(), retain=retain)
    service._on_message(None, None, message)


@pytest.mark.parametrize("lock", LOCKED)
def test_a_locked_intercom_never_opens_the_microphone(
    monkeypatch: pytest.MonkeyPatch, alsa: Alsa, lock: str
) -> None:
    mod = _intercom(monkeypatch, INTERCOM_MIC="1", ALLOW_MIC=lock)
    assert mod.ic.talk(True) is False
    _said_over_mqtt(mod.mqtt, "b/brilliant_me/intercom/talk/set", "ON", False)
    mod.threads.go()
    assert (alsa.microphones, mod.sent) == ([], [])


def test_home_assistant_cannot_lift_the_lock(
    monkeypatch: pytest.MonkeyPatch, alsa: Alsa, tmp_path: Any
) -> None:
    """INTERCOM_MIC may come from overrides.env, ALLOW_MIC never does."""
    overrides = tmp_path / "overrides.env"
    overrides.write_text('INTERCOM_MIC="1"\nALLOW_MIC="1"\nKIOSK_VOICE="1"\n')
    mod = _intercom(monkeypatch, INTERCOM_MIC="1", ALLOW_MIC="0")
    env = mod._common().service_env({"ALLOW_MIC": "0"}, mod.HA_KEYS, str(overrides))
    assert (env["INTERCOM_MIC"], env["ALLOW_MIC"]) == ("1", "0")
    assert alsa.microphones == []


@pytest.mark.parametrize("allow", OPEN)
def test_talking_sends_to_the_other_panel_until_the_button_is_let_go(
    monkeypatch: pytest.MonkeyPatch, alsa: Alsa, allow: str | None
) -> None:
    mod = _intercom(monkeypatch, INTERCOM_MIC="1", ALLOW_MIC=allow)
    alsa.on_read = lambda n: mod.ic.talk(False) if n == 60 else None
    assert mod.ic.talk(True) is True
    mod.threads.go()
    assert mod.sent
    assert {to for _, to in mod.sent} == {("10.0.0.2", 10710)}
    assert (len(alsa.microphones), alsa.still_open) == (1, 0)
    assert mod.ic.state == "idle"


@pytest.mark.parametrize("silent", [False, True])
def test_a_button_that_is_never_let_go_stops_at_the_limit(
    monkeypatch: pytest.MonkeyPatch, alsa: Alsa, silent: bool
) -> None:
    """Also with a microphone that gives errors instead of sound."""
    mod = _intercom(monkeypatch, INTERCOM_MIC="1", INTERCOM_MAX_SECS="5")
    alsa.silent = silent
    alsa.on_read = lambda _n: mod.clock.sleep(0.02)
    mod.ic.talk(True, secs=3600)
    mod.threads.go()
    assert 5 <= mod.clock.now - 1000 < 5.1
    assert (alsa.still_open, mod.ic.talking.is_set()) == (0, False)
    assert mod.ic.talk(True) is True  # and it can be pressed again


def test_a_release_that_arrives_before_its_press_wins(
    monkeypatch: pytest.MonkeyPatch, alsa: Alsa
) -> None:
    mod = _intercom(monkeypatch, INTERCOM_MIC="1")
    mod.ic.talk(False, press="a")
    assert mod.ic.talk(True, press="a") is False
    mod.threads.go()
    assert alsa.microphones == []
    assert mod.ic.talk(True, press="b") is True


def test_the_button_names_each_press_in_both_requests() -> None:
    page = (KIOSK.parent / "native" / "Intercom.qml").read_text(encoding="utf-8")
    assert 'call("/talk?on=" + on + "&press=" + press)' in page
    assert "ic.press = Date.now()" in page.split("onPressed:")[1].split("onReleased:")[0]
    service = (KIOSK / "ha-kiosk-intercom.py").read_text(encoding="utf-8")
    assert 'ic.talk(q.get("on") == "1", press=q.get("press", ""))' in service
    # The service answers the screen on the port after its own.
    assert 'Number(Ha.setting("INTERCOM_PORT", "") || 10710) + 1' in page
    assert '("127.0.0.1", PORT + 1)' in service


@pytest.mark.parametrize(("retain", "talks"), [(False, True), (True, False)])
@pytest.mark.parametrize(("topic", "payload"), [("talk/set", "ON"), ("tone", "PRESS")])
def test_a_retained_command_does_not_start_the_intercom(
    monkeypatch: pytest.MonkeyPatch, alsa: Alsa, topic: str, payload: str, retain: bool, talks: bool
) -> None:
    mod = _intercom(monkeypatch, INTERCOM_MIC="1")
    _said_over_mqtt(mod.mqtt, f"b/brilliant_me/intercom/{topic}", payload, retain)
    assert bool(mod.threads.waiting) is mod.ic.talking.is_set() is talks
    assert any("retained command was ignored" in line for line in mod.said) is retain
    assert alsa.microphones == []


def test_the_other_panels_are_known_from_retained_messages(
    monkeypatch: pytest.MonkeyPatch, alsa: Alsa
) -> None:
    mod = _intercom(monkeypatch)
    den = json.dumps({"name": "Den", "host": "10.0.0.3", "port": 10710, "group": ""})
    _said_over_mqtt(mod.mqtt, "b/intercom/peers/brilliant_den", den, True)
    assert mod.ic.target_options() == ["All panels", "Den", "Office"]


# ---------- voice ----------
class Done(Exception):
    """Ends a service loop."""


def _voice(monkeypatch: pytest.MonkeyPatch, **env: str | None) -> Any:
    """The satellite with Home Assistant connected to it; ``sent`` is what it sends there."""
    mod = _load(monkeypatch, "voice", KIOSK_VOICE="1", **env)
    mod.threads, mod.sent = Threads(), []
    monkeypatch.setattr(mod, "threading", mod.threads)
    monkeypatch.setattr(mod, "send_event", lambda _s, kind, *_a, **_k: mod.sent.append(kind))
    mod.sat = mod.Satellite()
    mod.sat.sock, mod.sat.running = object(), True
    return mod


def _listen(mod: Any) -> None:
    """The microphone loop, until it waits for the next time to listen."""
    wait, waits = mod.sat.streaming.wait, []

    def once() -> None:
        waits.append(1)
        if len(waits) > 1:
            raise Done
        assert wait(0)

    mod.sat.streaming.wait = once
    with pytest.raises(Done):
        mod.sat._mic_loop()


@pytest.mark.parametrize("lock", LOCKED)
def test_a_locked_satellite_does_not_even_start(
    monkeypatch: pytest.MonkeyPatch, alsa: Alsa, lock: str
) -> None:
    mod = _load(monkeypatch, "voice", KIOSK_VOICE="1", ALLOW_MIC=lock)
    monkeypatch.setattr(mod, "Satellite", lambda: pytest.fail("started"))
    monkeypatch.setattr(mod.sys, "argv", ["ha-kiosk-voice.py"])
    assert mod.main() == 0
    assert mod.said == ["microphone locked by ALLOW_MIC=0"]
    assert alsa.microphones == []


def _times_out(mod: Any, alsa: Alsa) -> None:
    alsa.on_read = lambda _n: mod.clock.sleep(0.064)


def _heard(mod: Any, alsa: Alsa) -> None:
    alsa.on_read = lambda n: (
        mod.sat.handle(mod.sat.sock, "transcript", {"text": "hi"}, b"") if n == 40 else None
    )


def _paused(mod: Any, alsa: Alsa) -> None:
    alsa.on_read = lambda n: (
        mod.sat.handle(mod.sat.sock, "pause-satellite", {}, b"") if n == 40 else None
    )


def _speaks(mod: Any, alsa: Alsa) -> None:
    def read(n: int) -> None:
        if n == 40:
            mod.sat.speaker.busy.set()

    alsa.on_read = read
    monotonic = mod.clock.sleep

    def sleep(seconds: float) -> None:  # the wait for the speaker: it falls silent in the meantime
        monotonic(seconds)
        mod.sat.speaker.busy.clear()

    mod.clock.sleep = sleep


def _hangs_up(mod: Any, alsa: Alsa) -> None:
    connection = types.SimpleNamespace(
        setsockopt=lambda *_a: None,
        makefile=lambda _m: types.SimpleNamespace(readline=lambda: b""),
        close=lambda: None,
    )
    mod.sat.sock = connection
    alsa.on_read = lambda n: mod.sat._client(connection, ("10.0.0.9", 1)) if n == 40 else None


@pytest.mark.parametrize("silent", [False, True])
@pytest.mark.parametrize("ending", [_times_out, _heard, _paused, _speaks, _hangs_up])
def test_whatever_ends_listening_closes_the_microphone(
    monkeypatch: pytest.MonkeyPatch, alsa: Alsa, ending: Any, silent: bool
) -> None:
    mod = _voice(monkeypatch, VOICE_LISTEN_SECS="15")
    ending(mod, alsa)
    alsa.silent = silent
    mod.sat.talk()
    _listen(mod)
    assert (len(alsa.microphones), alsa.still_open) == (1, 0)
    assert mod.clock.now - 1000 < 15.2
    assert ("audio-chunk" in mod.sent) is not silent


@pytest.mark.parametrize(("retain", "talks"), [(False, 1), (True, 0)])
@pytest.mark.parametrize(("topic", "payload"), [("talk", "PRESS"), ("announce", "Dinner")])
def test_a_retained_command_does_not_start_the_satellite(
    monkeypatch: pytest.MonkeyPatch, alsa: Alsa, topic: str, payload: str, retain: bool, talks: int
) -> None:
    mod = _voice(monkeypatch)
    mod.threads.waiting.clear()
    link = mod.VoiceMqtt.__new__(mod.VoiceMqtt)
    link.base, link.disc, link.sat = "b/n", "homeassistant", mod.sat
    link.c = types.SimpleNamespace(publish=lambda *_a, **_k: None)
    _said_over_mqtt(link, f"b/n/voice/{topic}", payload, retain)
    assert len(mod.threads.waiting) == talks
    assert alsa.microphones == []


def test_only_home_assistant_may_connect(monkeypatch: pytest.MonkeyPatch, alsa: Alsa) -> None:
    mod = _voice(monkeypatch)
    mod.threads.waiting.clear()
    closed: list[str] = []
    callers = iter(["10.0.0.66", "10.0.0.9"])

    def accept() -> Any:
        host = next(callers, None)
        if host is None:
            raise Done
        return types.SimpleNamespace(close=lambda: closed.append(host)), (host, 1)

    server = types.SimpleNamespace(
        setsockopt=lambda *_a: None, bind=lambda _a: None, listen=lambda _n: None, accept=accept
    )
    fake = types.SimpleNamespace(
        socket=lambda *_a: server, AF_INET=0, SOCK_STREAM=0, SOL_SOCKET=0, SO_REUSEADDR=0
    )
    monkeypatch.setattr(mod, "socket", fake)
    with pytest.raises(Done):
        mod.sat.serve("10.0.0.1", 10700, {"10.0.0.9"})
    assert (closed, len(mod.threads.waiting)) == (["10.0.0.66"], 1)


@pytest.mark.parametrize(
    ("url", "token"),
    [
        ("http://ha.local:8123/api/tts_proxy/a.mp3", True),
        ("http://ha.local/a.mp3", False),
        ("https://ha.local:8123/a.mp3", False),
        ("http://ha.local:8123.evil.example/a.mp3", False),
        ("http://ha.local:8123@evil.example/a.mp3", False),
    ],
)
def test_the_token_goes_to_home_assistant_only(
    monkeypatch: pytest.MonkeyPatch, alsa: Alsa, url: str, token: bool
) -> None:
    mod = _voice(monkeypatch, HA_URL="http://ha.local:8123/lovelace/0")
    asked: list[Any] = []

    def urlopen(request: Any, timeout: float) -> Any:
        asked.append(request)
        raise Done

    monkeypatch.setattr(mod, "ha_token", lambda: "secret")
    monkeypatch.setattr(mod.urllib.request, "urlopen", urlopen)
    with pytest.raises(Done):
        mod.sat.speaker._play_url(url)
    assert asked[0].headers == ({"Authorization": "Bearer secret"} if token else {})
