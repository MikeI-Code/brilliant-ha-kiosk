"""The voice satellite and the intercom: when they open the microphone, and what closes it again.

Plain pytest: both services loaded whole, with a stand-in for ALSA that counts what is open. No
microphone, speaker or network is used.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import struct
import sys
import threading
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

KIOSK = Path(__file__).resolve().parent.parent / "kiosk"
QUIET_BLOCKS = [struct.pack("<h", 40) * 320] * 2  # 20 ms of a quiet room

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


def test_a_retained_target_and_volume_still_count(
    monkeypatch: pytest.MonkeyPatch, alsa: Alsa
) -> None:
    """They say how something is set, and start nothing."""
    mod = _intercom(monkeypatch)
    _said_over_mqtt(mod.mqtt, "b/brilliant_me/intercom/target/set", "Office", True)
    assert mod.ic.target == "Office"

    voice = _voice(monkeypatch)
    written: list[dict[str, str]] = []
    link = voice.VoiceMqtt.__new__(voice.VoiceMqtt)
    link.base, link.disc, link.sat = "b/n", "homeassistant", voice.sat
    link.Bus = lambda **_k: types.SimpleNamespace(
        set=lambda _p, values: written.append(values), close=lambda: None
    )
    monkeypatch.setattr(voice, "bus_name", lambda: "x")
    monkeypatch.setattr(link, "publish_volume", lambda: None)
    _said_over_mqtt(link, "b/n/voice/volume/set", "35", True)
    assert written == [{"output_volume": "35"}]
