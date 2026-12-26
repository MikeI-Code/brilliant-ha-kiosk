"""The microphone services hold back the thump a microphone makes while it switches on.

Voice, intercom and capture open ALSA ``default`` (Brilliant's capture chain: DC removal and a
30 dB amplifier) for each request. The i350 powers its microphones only while a capture stream is
open, so every open starts with about half a second that is clipped and far off centre. The
block means below were read on a real i350 (640-sample blocks, 40 ms each); a panel whose
microphone opens settled must get every block, as before.

The kiosk scripts have hyphens in their names and import alsaaudio (only on the panel), so the
functions under test are cut out of the source and run on their own (as the other kiosk tests do).
"""

from __future__ import annotations

import ast
import importlib.util
import itertools
import math
import os
import struct
import sys
import threading
import time
import wave
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
KIOSK = ROOT / "kiosk"
SERVICES = ("ha-kiosk-voice.py", "ha-kiosk-intercom.py", "ha-kiosk-capture.py")
RATE = 16000
BLOCK = 640

# ALSA "default" on an i350, from the moment it opens: the mean of each 40 ms block.
I350_OPENING = [32767, 22099, -12891, -29726, -31591, -30651, -27378, -22614, -18159, -14167]
I350_OPENING += [-11454, -9388, -7379, -6245, -5098, -4347, -4094, -3192, -3022, -2558]
I350_THUMP = 12  # blocks more than a quarter of full scale off centre: 480 ms
I350_HELD = I350_THUMP + 1  # and the first calm block after them, which only shows it is over


def _common() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ha_kiosk_common", KIOSK / "ha-kiosk-common.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


common = _common()


def _block(offset: int, swing: int = 300) -> bytes:
    """One 40 ms block of mono 16-bit samples around ``offset``."""
    low, high = max(-32768, offset - swing), min(32767, offset + swing)
    return struct.pack(f"<{BLOCK}h", *itertools.islice(itertools.cycle((low, high)), BLOCK))


def _samples(data: bytes) -> tuple[int, ...]:
    return struct.unpack(f"<{len(data) // 2}h", data)


I350_BLOCKS = [_block(offset) for offset in I350_OPENING]
QUIET_BLOCKS = [_block(0, swing) for swing in (40, 900, 12000, 60)]  # room, speech, a shout, room


class FakeMic:
    """alsaaudio.PCM for capture: hands out the given blocks, then runs ``at_end``."""

    def __init__(self, blocks: list[bytes], at_end: Callable[[], tuple[int, bytes]]) -> None:
        self.blocks = list(blocks)
        self.at_end = at_end
        self.closed = False

    def read(self) -> tuple[int, bytes]:
        if not self.blocks:
            return self.at_end()
        block = self.blocks.pop(0)
        return len(block) // 2, block

    def close(self) -> None:
        self.closed = True


def _alsaaudio(mic: FakeMic) -> SimpleNamespace:
    opened: list[dict[str, Any]] = []

    def pcm(kind: str, **settings: Any) -> FakeMic:
        opened.append({"kind": kind, **settings})
        return mic

    return SimpleNamespace(
        PCM=pcm, PCM_CAPTURE="capture", PCM_FORMAT_S16_LE="S16_LE", opened=opened
    )


def _cut(filename: str, function: str, constants: tuple[str, ...], **scope: Any) -> Any:
    """One function or method of a service script, with the module constants it reads."""
    tree = ast.parse((KIOSK / filename).read_text(encoding="utf-8"))
    keep: list[ast.stmt] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            keep += [n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == function]
        elif isinstance(node, ast.FunctionDef):
            keep += [node] if node.name == function else []
        elif isinstance(node, ast.Assign):
            names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
            keep += [node] if names & set(constants) else []
    assert function in {n.name for n in keep if isinstance(n, ast.FunctionDef)}, filename
    scope = {"ENV": {}, "_common": lambda: common, **scope}
    exec(compile(ast.Module(keep, []), filename, "exec"), scope)  # noqa: S102
    return scope[function]


# ---------- the shared rule ----------
def test_the_i350_switch_on_thump_is_held_back() -> None:
    settle = common.MicSettle(RATE)
    passed = [block for block in I350_BLOCKS if settle.ready(block)]
    assert passed == I350_BLOCKS[I350_HELD:]
    assert settle.held == I350_HELD * BLOCK  # 520 ms
    assert max(abs(sample) for block in passed for sample in _samples(block)) < 32767


def test_the_swing_through_the_centre_does_not_end_the_thump() -> None:
    # The thump goes from the top rail to the bottom one. A block read in the middle of that
    # swing has a mean near the centre; it must not let the clipped half second after it through.
    swing = struct.pack(
        f"<{BLOCK}h", *(round(30000 - 60000 * i / (BLOCK - 1)) for i in range(BLOCK))
    )
    assert abs(common.pcm_offset(swing)) < 1
    blocks = [_block(32767), swing, _block(-30000), _block(-20000), _block(-5000), _block(-4000)]
    settle = common.MicSettle(RATE)
    assert [settle.ready(block) for block in blocks] == [False, False, False, False, False, True]
    assert settle.held == 5 * BLOCK
    assert settle.ready(_block(-30000)) is True  # settled once, settled for good


def test_calm_audio_after_a_thump_must_last() -> None:
    settle = common.MicSettle(RATE, calm=0.1)  # 100 ms: three 40 ms blocks
    answers = [settle.ready(_block(offset)) for offset in (20000, 0, 0, -20000, 0, 0, 0, 0)]
    assert answers == [False, False, False, False, False, False, False, True]
    short = common.MicSettle(RATE)  # 20 ms blocks, as an i.MX6 intercom reads them
    half = BLOCK  # bytes: 320 samples
    reads = [_block(20000)[:half], *[_block(0)[:half]] * 3]
    assert [short.ready(block) for block in reads] == [False, False, False, True]
    assert common.MicSettle(RATE, calm=0).ready(_block(20000)) is False
    now = common.MicSettle(RATE, calm=0)
    assert [now.ready(_block(offset)) for offset in (20000, 0)] == [False, True]


def test_a_microphone_that_opens_settled_loses_nothing() -> None:
    settle = common.MicSettle(RATE)
    assert all(settle.ready(block) for block in QUIET_BLOCKS)
    assert settle.held == 0
    assert settle.settled is True


def test_only_the_opening_is_ever_held_back() -> None:
    settle = common.MicSettle(RATE)
    assert settle.ready(_block(0)) is True
    assert settle.ready(_block(30000)) is True  # whatever this is, it is not the switch-on thump
    assert settle.held == 0


def test_a_microphone_that_never_settles_is_passed_on_after_the_limit() -> None:
    settle = common.MicSettle(RATE)
    stuck = _block(-20000)
    answers = [settle.ready(stuck) for _ in range(60)]
    held = int(common.MIC_SETTLE_SECS * RATE) // BLOCK
    assert answers == [False] * held + [True] * (60 - held)
    assert settle.held == held * BLOCK <= common.MIC_SETTLE_SECS * RATE


def test_the_limit_and_the_offset_can_be_set() -> None:
    settle = common.MicSettle(RATE, limit=0.1, offset=100)
    assert [settle.ready(_block(500)) for _ in range(4)] == [False, False, True, True]
    assert common.MicSettle(RATE, limit=0).ready(_block(30000)) is True


def test_the_offset_of_a_block() -> None:
    assert common.pcm_offset(b"") == 0.0
    assert common.pcm_offset(b"\x01") == 0.0  # not one whole sample
    assert common.pcm_offset(struct.pack("<3h", -100, 0, 400)) == 100.0
    assert common.pcm_offset(struct.pack("<2h", 7, 9) + b"\x7f") == 8.0  # a stray byte is ignored
    assert common.MicSettle(RATE).ready(b"") is True


# ---------- the three services ----------
@pytest.mark.parametrize("filename", SERVICES)
def test_each_service_loads_the_shared_module_once(filename: str) -> None:
    tree = ast.parse((KIOSK / filename).read_text(encoding="utf-8"))
    keep = [
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ("_common", "_topics")
    ]
    scope: dict[str, Any] = {"__file__": str(KIOSK / filename), "os": os}
    scope.update(_COMMON=None, _TOPICS=None)
    exec(compile(ast.Module(keep, []), filename, "exec"), scope)  # noqa: S102
    module = scope["_common"]()
    assert scope["_common"]() is module
    assert module.MicSettle(RATE).ready(QUIET_BLOCKS[0]) is True
    topics = scope["_topics"]()
    assert isinstance(topics, module.DiscoveryTopics)
    assert scope["_topics"]() is topics


@pytest.mark.parametrize(
    ("blocks", "expected"),
    [(I350_BLOCKS, I350_BLOCKS[I350_HELD:]), (QUIET_BLOCKS, QUIET_BLOCKS)],
    ids=["i350", "settled"],
)
def test_the_intercom_sends_no_thump(blocks: list[bytes], expected: list[bytes]) -> None:
    def at_end() -> tuple[int, bytes]:
        raise EOFError

    mic = FakeMic(blocks, at_end)
    alsa = _alsaaudio(mic)
    frames_mic = _cut(
        "ha-kiosk-intercom.py",
        "_frames_mic",
        ("RATE", "FRAME", "PKT"),
        alsaaudio=alsa,
        time=time,
    )
    talking = threading.Event()
    talking.set()
    packets = []
    with pytest.raises(EOFError):
        for packet in frames_mic(SimpleNamespace(talking=talking, talk_end=float("inf"))):
            packets.append(packet)
    assert b"".join(packets) == b"".join(expected)
    assert {len(packet) for packet in packets} == {640}  # 20 ms each
    assert mic.closed
    assert alsa.opened == [
        {
            "kind": "capture",
            "device": "default",
            "rate": RATE,
            "channels": 1,
            "format": "S16_LE",
            "periodsize": 320,
        }
    ]


def test_letting_go_while_the_microphone_settles_ends_the_call() -> None:
    talking = threading.Event()
    talking.set()
    reads = 0

    def at_end() -> tuple[int, bytes]:
        raise AssertionError("the microphone was read after the button was let go")

    class Mic(FakeMic):
        def read(self) -> tuple[int, bytes]:
            nonlocal reads
            reads += 1
            if reads == 3:
                talking.clear()  # the button is let go 120 ms in, during the thump
            return super().read()

    mic = Mic(I350_BLOCKS, at_end)
    frames_mic = _cut(
        "ha-kiosk-intercom.py",
        "_frames_mic",
        ("RATE", "FRAME", "PKT"),
        alsaaudio=_alsaaudio(mic),
        time=time,
    )
    assert list(frames_mic(SimpleNamespace(talking=talking, talk_end=float("inf")))) == []
    assert reads == 3
    assert mic.closed


@pytest.mark.parametrize(
    ("blocks", "expected"),
    [(I350_BLOCKS, I350_BLOCKS[I350_HELD:]), (QUIET_BLOCKS, QUIET_BLOCKS)],
    ids=["i350", "settled"],
)
def test_the_voice_satellite_streams_no_thump(blocks: list[bytes], expected: list[bytes]) -> None:
    class Done(BaseException):
        pass

    class Streaming:
        on, waits = True, 0

        def wait(self) -> None:
            self.waits += 1
            if self.waits > 1:
                raise Done

        def is_set(self) -> bool:
            return self.on

        def clear(self) -> None:
            self.on = False

    streaming = Streaming()

    def at_end() -> tuple[int, bytes]:
        streaming.clear()  # Home Assistant heard enough
        return 0, b""

    mic = FakeMic(blocks, at_end)
    alsa = _alsaaudio(mic)
    sent: list[tuple[str, bytes | None]] = []

    def send(etype: str, data: Any = None, payload: bytes | None = None) -> bool:
        sent.append((etype, payload))
        return True

    satellite = SimpleNamespace(
        streaming=streaming,
        speaker=SimpleNamespace(busy=threading.Event()),
        stream_until=0,
        _send=send,
    )
    mic_loop = _cut(
        "ha-kiosk-voice.py",
        "_mic_loop",
        ("RATE", "WIDTH", "CHANNELS", "CHUNK"),
        alsaaudio=alsa,
        time=time,
        log=lambda message: pytest.fail(message),
    )
    with pytest.raises(Done):
        mic_loop(satellite)
    assert [etype for etype, _ in sent] == [
        "audio-start",
        *["audio-chunk"] * len(expected),
        "audio-stop",
    ]
    assert [payload for etype, payload in sent if etype == "audio-chunk"] == expected
    assert mic.closed
    assert alsa.opened[0]["device"] == "default"
    assert alsa.opened[0]["periodsize"] == 1024


@pytest.mark.parametrize(
    ("blocks", "expected"),
    [(I350_BLOCKS, I350_BLOCKS[I350_HELD:]), (QUIET_BLOCKS, QUIET_BLOCKS)],
    ids=["i350", "settled"],
)
def test_a_voice_clip_starts_after_the_thump(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocks: list[bytes], expected: list[bytes]
) -> None:
    stop = threading.Event()

    def at_end() -> tuple[int, bytes]:
        stop.set()  # the person tapped stop
        return 0, b""

    mic = FakeMic(blocks, at_end)
    alsa = _alsaaudio(mic)
    monkeypatch.setitem(sys.modules, "alsaaudio", alsa)
    states: list[str] = []
    recorder = SimpleNamespace(
        clips=SimpleNamespace(tmp_path=lambda ext: str(tmp_path / f"clip.{ext}")),
        max=30.0,
        stop_ev=stop,
        level=0.0,
        _set=states.append,
    )
    audio = _cut(
        "ha-kiosk-capture.py",
        "_audio",
        ("RATE", "CHUNK"),
        MIC="default",
        wave=wave,
        struct=struct,
        math=math,
    )
    path, ext, seconds = audio(recorder)
    with wave.open(path, "rb") as clip:
        assert (clip.getnchannels(), clip.getsampwidth(), clip.getframerate()) == (1, 2, RATE)
        assert clip.readframes(clip.getnframes()) == b"".join(expected)
    assert (ext, seconds) == ("wav", round(len(expected) * BLOCK / RATE, 1))
    assert states == ["processing"]
    assert mic.closed
    assert alsa.opened[0]["device"] == "default"


def _stopped_early(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocks: list[bytes], *, cancelled: bool
) -> tuple[Callable[[], tuple[str, str, float]], Path, FakeMic, list[str]]:
    """A voice clip that is stopped 200 ms after the microphone opened (during the i350's thump)."""
    stop, cancel = threading.Event(), threading.Event()

    def at_end() -> tuple[int, bytes]:
        raise AssertionError("the microphone was read after the clip was stopped")

    class Mic(FakeMic):
        def read(self) -> tuple[int, bytes]:
            if len(self.blocks) == len(blocks) - 4:
                stop.set()
                if cancelled:
                    cancel.set()
            return super().read()

    mic = Mic(blocks, at_end)
    monkeypatch.setitem(sys.modules, "alsaaudio", _alsaaudio(mic))
    states: list[str] = []
    recorder = SimpleNamespace(
        clips=SimpleNamespace(tmp_path=lambda ext: str(tmp_path / f"clip.{ext}")),
        max=30.0,
        stop_ev=stop,
        cancel_ev=cancel,
        level=0.0,
        _set=states.append,
    )
    audio = _cut(
        "ha-kiosk-capture.py",
        "_audio",
        ("RATE", "CHUNK"),
        MIC="default",
        wave=wave,
        struct=struct,
        math=math,
        os=os,
    )
    return (lambda: audio(recorder)), tmp_path / "clip.wav", mic, states


def test_a_clip_stopped_while_the_microphone_settles_is_not_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every block so far was the thump, so the clip would be an empty WAV file. Its header alone
    # passes the service's "nothing was recorded" size check, and it would be published.
    audio, clip, mic, states = _stopped_early(tmp_path, monkeypatch, I350_BLOCKS, cancelled=False)
    with pytest.raises(RuntimeError, match="nothing was recorded"):
        audio()
    assert not clip.exists()
    assert states == []
    assert mic.closed


def test_a_clip_cancelled_while_the_microphone_settles_is_not_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio, clip, mic, states = _stopped_early(tmp_path, monkeypatch, I350_BLOCKS, cancelled=True)
    assert audio() == (str(clip), "wav", 0.0)  # the service drops a cancelled clip itself
    assert states == ["processing"]
    assert mic.closed


def test_a_settled_microphone_keeps_a_clip_however_short(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocks = [_block(0, 900)] * 8
    audio, clip, mic, states = _stopped_early(tmp_path, monkeypatch, blocks, cancelled=False)
    assert audio() == (str(clip), "wav", 0.2)
    with wave.open(str(clip), "rb") as recorded:
        assert recorded.readframes(recorded.getnframes()) == b"".join(blocks[:5])
    assert states == ["processing"]
    assert mic.closed
