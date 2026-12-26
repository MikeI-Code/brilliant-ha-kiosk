"""Voice and video clips: what may be recorded, how a recording ends, and where a clip goes.

Plain pytest: the capture service's own ``Recorder``, ``Clips`` and ``CaptureMqtt`` with stand-ins for
the microphone, the camera (``FakePanel``) and the broker. Nothing is recorded.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import types
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_capture_camera import FakePanel, _load, capture, panel  # noqa: F401
from tests.test_kiosk_capture_live import said  # noqa: F401  (fixture)
from tests.test_kiosk_photo_sync import _open, photos

KINDS = ["audio", "video", "snapshot"]
DONE = {"audio": "audio_clip", "video": "video_clip", "snapshot": "snapshot"}


# ---------- the privacy locks ----------
@pytest.mark.parametrize(
    ("settings", "allowed"),
    [
        ({"CAPTURE_VIDEO": "1"}, {"audio", "video", "snapshot"}),
        ({}, {"audio"}),
        ({"CAPTURE_VIDEO": "1", "ALLOW_MIC": "0"}, {"video", "snapshot"}),
        ({"CAPTURE_VIDEO": "1", "ALLOW_MIC": "locked"}, {"video", "snapshot"}),
        ({"CAPTURE_VIDEO": "1", "ALLOW_CAMERA": "off"}, {"audio"}),
        ({"CAPTURE_VIDEO": "1", "ALLOW_CAMERA": "0 # no"}, {"audio"}),
        ({"CAPTURE_VIDEO": "1", "ALLOW_MIC": "No", "ALLOW_CAMERA": "FALSE"}, set()),
    ],
)
@pytest.mark.parametrize("source", ["panel", "ha"])
def test_a_locked_microphone_or_camera_records_nothing(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, str], allowed: set[str], source: str
) -> None:
    for key in ("ALLOW_MIC", "ALLOW_CAMERA", "CAPTURE_VIDEO"):
        monkeypatch.delenv(key, raising=False)
    for key, value in {**settings, "KIOSK_CAPTURE": "1", "CAPTURE_LIVE_VIEW": "1"}.items():
        monkeypatch.setenv(key, value)
    mod: Any = _load()
    started: list[str] = []
    monkeypatch.setattr(
        mod,
        "threading",
        types.SimpleNamespace(
            Lock=mod.threading.Lock,
            Event=mod.threading.Event,
            Thread=lambda target, args, daemon: types.SimpleNamespace(
                start=lambda: started.append(rec.kind)
            ),
        ),
    )
    for kind in KINDS:
        rec = mod.Recorder(None, None)
        ok, why = rec.start(kind, source)
        assert ok is (kind in allowed)
        assert ok or ("locked" in why or "CAPTURE_VIDEO" in why)
        assert rec.state == (
            "idle" if not ok else "processing" if kind == "snapshot" else "recording"
        )
    assert set(started) == allowed
    assert mod.LIVE is ("video" in allowed)


def test_the_service_does_not_run_with_everything_locked(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in {
        "KIOSK_CAPTURE": "1",
        "ALLOW_MIC": "0",
        "CAPTURE_VIDEO": "1",
        "ALLOW_CAMERA": "0",
    }.items():
        monkeypatch.setenv(key, value)
    mod: Any = _load()
    monkeypatch.setattr(mod.sys, "argv", ["ha-kiosk-capture.py"])
    monkeypatch.setattr(mod, "Clips", lambda: pytest.fail("started"))
    assert mod.main() == 0


# ---------- a recording ----------
class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def time(self) -> float:
        return self.now

    monotonic = time

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def strftime(self, _form: str) -> str:
        return "20261225-120000"


@pytest.fixture
def studio(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    panel: FakePanel,  # noqa: F811
    said: list[str],  # noqa: F811
) -> Iterator[Any]:
    """A recorder whose work runs when ``go`` is called. ``during`` is called while the source runs
    (a read of the microphone, a look at the camera), ``states`` and ``events`` are what it said."""
    clock = Clock()
    made = types.SimpleNamespace(
        clock=clock,
        states=[],
        events=[],
        work=[],
        during=lambda: None,
        folder=tmp_path / "clips",
        panel=panel,
        said=said,
        opened=[],
    )

    def read() -> tuple[int, bytes]:
        clock.sleep(0.064)
        made.during()
        return 1024, b"\x10\x00" * 1024

    def pcm(*_a: Any, **_k: Any) -> Any:
        mic = types.SimpleNamespace(closed=False, read=read)
        mic.close = lambda: setattr(mic, "closed", True)
        made.opened.append(mic)
        return mic

    monkeypatch.setitem(
        sys.modules,
        "alsaaudio",
        types.SimpleNamespace(PCM=pcm, PCM_CAPTURE=1, PCM_FORMAT_S16_LE=2),
    )
    monkeypatch.setattr(capture, "time", clock)
    monkeypatch.setattr(capture, "VIDEO", True)
    monkeypatch.setattr(capture, "AUDIO", True)
    monkeypatch.setattr(capture, "CLIP_DIR", str(made.folder))
    monkeypatch.setattr(
        capture,
        "threading",
        types.SimpleNamespace(
            Lock=capture.threading.Lock,
            Event=capture.threading.Event,
            Thread=lambda target, args=(), daemon=False: types.SimpleNamespace(
                start=lambda: made.work.append(lambda: target(*args))
            ),
        ),
    )
    made.clips = capture.Clips()
    made.work.clear()  # its endless clean-up
    made.rec = capture.Recorder(made.clips, lambda kind, info: made.events.append((kind, info)))
    made.rec.state_cb = made.states.append
    made.go = lambda: made.work.pop(0)()
    made.files = lambda: sorted(p.suffix for p in made.folder.iterdir())
    yield made


class Running:
    """A camera or encoder process that runs until it is ended."""

    returncode: int | None = None

    def __init__(self, during: Callable[[], None]) -> None:
        self.during = during

    def poll(self) -> int | None:
        self.during()
        return self.returncode

    def terminate(self) -> None:
        self.returncode = self.returncode or 0

    def kill(self) -> None:
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        self.during()
        if self.returncode is None:
            raise subprocess.TimeoutExpired("camera", timeout or 0)
        return self.returncode

    def communicate(self, timeout: float | None = None) -> tuple[None, bytes]:
        self.wait(timeout)
        return None, b""


def _runs(studio: Any, monkeypatch: pytest.MonkeyPatch, program: str) -> None:
    """``program`` (v4l2-ctl or gst-launch-1.0) keeps running until the recorder ends it."""
    popen = studio.panel.popen

    def start(argv: list[str], **options: Any) -> Any:
        done = popen(argv, **options)
        if argv[0] != program:
            return done
        return Running(studio.during)

    monkeypatch.setattr(capture.subprocess, "Popen", start)


@pytest.mark.parametrize("kind", KINDS)
def test_a_clip_is_stored_and_said_once(studio: Any, kind: str) -> None:
    assert studio.rec.start(kind, "ha", 1, "r1") == (True, "")
    studio.go()
    ((said_, info),) = studio.events
    assert said_ == DONE[kind] == capture.EVENT[kind]
    assert (info["source"], info["request_id"], info["error"]) == ("ha", "r1", None)
    assert info["duration"] == (0 if kind == "snapshot" else 1.0)
    assert studio.clips.get(info["name"])["bytes"] == info["bytes"] > 0
    assert studio.states[-1] == "idle"
    assert all(mic.closed for mic in studio.opened)


@pytest.mark.parametrize("kind", ["audio", "video"])
def test_stop_keeps_what_was_recorded_so_far(
    studio: Any, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    _runs(studio, monkeypatch, "v4l2-ctl")
    studio.rec.start(kind, secs=8)
    studio.during = lambda: studio.clock.now > 1_000_002 and studio.rec.stop()
    if kind == "video":
        studio.during = lambda: (
            studio.clock.sleep(0.1),
            studio.clock.now > 1_000_002 and studio.rec.stop(),
        )
    studio.go()
    assert [kind_ for kind_, _ in studio.events] == [DONE[kind]]
    assert studio.clock.now - 1_000_000 < 3.5
    assert studio.states[-1] == "idle"


@pytest.mark.parametrize(
    ("kind", "program"),
    [
        ("audio", ""),
        ("video", "v4l2-ctl"),
        ("video", "gst-launch-1.0"),
        ("snapshot", "v4l2-ctl"),
        ("snapshot", "gst-launch-1.0"),
    ],
)
def test_cancel_discards_the_clip_and_is_not_an_error(
    studio: Any, monkeypatch: pytest.MonkeyPatch, kind: str, program: str
) -> None:
    _runs(studio, monkeypatch, program)
    # The snapshot's camera has no frame to give when it is ended early.
    studio.panel.streaming = program != "v4l2-ctl"
    monkeypatch.setattr(capture, "_auto_gain", lambda *_a: capture.GAIN_DEFAULT)
    studio.rec.start(kind)
    studio.during = studio.rec.cancel
    studio.go()
    assert studio.events == []
    assert studio.states[-1] == "idle"
    assert "error" not in studio.states
    assert studio.files() == []
    assert f"{kind} cancelled" in studio.said
    assert studio.rec.start("audio") == (True, "")


@pytest.mark.parametrize("kind", ["video", "snapshot"])
def test_an_encoder_that_fails_is_said_and_leaves_no_file(studio: Any, kind: str) -> None:
    run = studio.panel._execute
    monkey = types.SimpleNamespace(returncode=1, poll=lambda: 1, wait=lambda timeout=None: 1)
    monkey.communicate = lambda timeout=None: (None, b'no element "mp4mux"\n')
    monkey.kill = monkey.terminate = lambda: None

    def popen(argv: list[str], **_: Any) -> Any:
        run(argv)
        return monkey if argv[0] == "gst-launch-1.0" else FakePanel.popen(studio.panel, argv)

    capture.subprocess.Popen = popen
    studio.rec.start(kind, request_id="r2")
    studio.go()
    ((said_, info),) = studio.events
    assert (said_, info["error"], info["request_id"]) == (
        "capture_error",
        'no element "mp4mux"',
        "r2",
    )
    assert studio.states[-2:] == ["error", "idle"]
    assert studio.files() == []


def test_an_encoder_that_hangs_is_ended(studio: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _runs(studio, monkeypatch, "gst-launch-1.0")
    studio.rec.start("snapshot")
    studio.go()
    assert [info["error"] for _, info in studio.events] == ["encoder timed out"]


@pytest.mark.parametrize(
    ("kind", "asked", "taken"),
    [
        ("audio", 3600, 30.0),
        ("audio", 0, 1.0),
        ("audio", "x", 30.0),
        ("audio", None, 30.0),
        ("video", 60, 10.0),
    ],
)
def test_no_recording_is_longer_than_its_limit(
    studio: Any, monkeypatch: pytest.MonkeyPatch, kind: str, asked: Any, taken: float
) -> None:
    monkeypatch.setattr(capture, "MAX_SECS", 30.0)
    studio.rec.start(kind, secs=asked)
    assert studio.rec.max == taken


def test_one_thing_at_a_time_and_not_too_often_from_home_assistant(studio: Any) -> None:
    assert studio.rec.start("audio", "ha") == (True, "")
    assert studio.rec.start("snapshot", "panel") == (False, "busy")
    studio.rec.cancel()
    studio.go()
    assert studio.rec.start("audio", "ha") == (False, "rate limited")
    assert studio.rec.start("audio", "panel") == (True, "")
    studio.rec.cancel()
    studio.go()
    studio.clock.sleep(capture.HA_INTERVAL)
    assert studio.rec.start("audio", "ha") == (True, "")


@pytest.mark.parametrize("hidden", ["0", "1"])
def test_without_the_tab_home_assistant_starts_no_recording_nobody_would_see(
    monkeypatch: pytest.MonkeyPatch, hidden: str
) -> None:
    settings = {"KIOSK_CAPTURE": "1", "CAPTURE_VIDEO": "1", "CAPTURE_LIVE_VIEW": "1"}
    for key in ("ALLOW_MIC", "ALLOW_CAMERA"):
        monkeypatch.delenv(key, raising=False)
    for key, value in {**settings, "CAPTURE_HIDE_TAB": hidden}.items():
        monkeypatch.setenv(key, value)
    mod: Any = _load()
    monkeypatch.setattr(mod.Recorder, "_run", lambda self, target: None)
    answers = [mod.Recorder(None, None).start(kind, "ha") for kind in KINDS]
    refused = (False, "the Capture tab is off (CAPTURE_HIDE_TAB=1)")
    assert answers == [refused if hidden == "1" else (True, "")] * len(KINDS)
    assert mod.LIVE is True  # the live view is as it was


# ---------- where the clips are kept ----------
def _clip(studio: Any, text: bytes = b"clip") -> str:
    path = studio.clips.tmp_path("jpg")
    Path(path).write_bytes(text)
    return str(studio.clips.add(path, "jpg")[0])


def test_a_clip_has_a_name_nobody_can_guess(studio: Any) -> None:
    names = {_clip(studio) for _ in range(20)}
    assert len(names) == 20
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{32}\.jpg", name) for name in names)
    assert studio.folder.stat().st_mode & 0o777 == 0o700
    assert studio.clips.get("other.jpg") is None


def test_a_clip_is_gone_when_its_time_is_up(studio: Any) -> None:
    name = _clip(studio)
    studio.clock.sleep(capture.TTL - 1)
    assert studio.clips.get(name)
    studio.clock.sleep(1)
    assert studio.clips.get(name) is None  # before the clean-up came by
    assert studio.files() == [".jpg"]
    studio.clips.sweep()
    assert studio.files() == []


def test_the_clean_up_takes_what_a_crash_left_and_nothing_in_use(studio: Any) -> None:
    kept = _clip(studio)
    for name, age in ((".tmp-old.wav", 121), (".tmp-now.wav", 10)):
        path = studio.folder / name
        path.write_bytes(b"x")
        os.utime(path, (studio.clock.now - age,) * 2)
    studio.clips.sweep()
    assert {p.name for p in studio.folder.iterdir()} == {kept, ".tmp-now.wav"}


def test_the_oldest_clip_makes_room(studio: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capture, "CAP_BYTES", 10)
    names = []
    for _ in range(3):
        names.append(_clip(studio, b"1234"))
        studio.clock.sleep(1)
    assert [bool(studio.clips.get(name)) for name in names] == [False, True, True]


# ---------- Home Assistant's commands ----------
@pytest.fixture
def link(studio: Any) -> Any:
    made = capture.CaptureMqtt.__new__(capture.CaptureMqtt)
    made.rec, made.node, made.room, made.url_base = studio.rec, "n", "Den", "http://10.0.0.1:1"
    made.base, made.disc, made.published = "b/n", "homeassistant", []
    made.c = types.SimpleNamespace(
        publish=lambda topic, payload="", qos=0, retain=False: made.published.append(
            (topic, json.loads(payload), retain)
        )
    )
    made.asked = []

    def start(*what: Any) -> tuple[bool, str]:
        made.asked.append(what)
        return made.answer

    made.answer = True, ""
    studio.rec.start = start
    studio.rec.stop = lambda: made.asked.append("stop")
    studio.rec.cancel = lambda: made.asked.append("cancel")
    made.says = lambda topic, payload, retain=False: made._on_message(
        None,
        None,
        types.SimpleNamespace(
            topic=f"b/n/capture/{topic}", payload=payload.encode(), retain=retain
        ),
    )
    return made


COMMANDS = [
    ('{"action": "record", "kind": "video", "secs": 5, "request_id": 7}', ("video", "ha", 5, "7")),
    ("record", ("audio", "ha", None, None)),
    ("stop", "stop"),
    ('{"action": "CANCEL"}', "cancel"),
]


@pytest.mark.parametrize(("payload", "asked"), COMMANDS)
def test_a_command_of_home_assistant_is_carried_out(link: Any, payload: str, asked: Any) -> None:
    link.says("command", payload)
    assert link.asked == [asked]
    assert link.published == []


@pytest.mark.parametrize("payload", [payload for payload, _ in COMMANDS])
def test_a_command_the_broker_kept_is_not(link: Any, studio: Any, payload: str) -> None:
    """It comes again at every reconnect, with nobody asking for a recording."""
    link.says("command", payload, retain=True)
    assert link.asked == []
    assert "a retained command was ignored" in studio.said[-1]


@pytest.mark.parametrize("payload", ["", "{", '{"kind": "audio"}', "[1]", "dance"])
def test_something_that_is_no_command_does_nothing(link: Any, payload: str) -> None:
    link.says("command", payload)
    assert (link.asked, link.published) == ([], [])


def test_home_assistant_is_told_why_there_is_no_clip(link: Any) -> None:
    link.answer = False, "microphone locked"
    link.says("command", '{"action": "record", "request_id": "r3"}')
    ((topic, info, retain),) = link.published
    assert (topic, retain) == ("b/n/capture/event", False)
    assert (info["event_type"], info["error"], info["request_id"], info["url"]) == (
        "capture_error",
        "microphone locked",
        "r3",
        None,
    )


@pytest.mark.parametrize(
    ("payload", "secs"),
    [
        ("Coming!", 30),
        ('{"text": "Coming!", "clear_after": 5}', 5),
        ('{"text": "Coming!", "clear_after": 0}', None),
    ],
)
def test_a_reply_is_shown_for_its_time(
    link: Any, studio: Any, payload: str, secs: int | None
) -> None:
    link.says("reply", payload)
    studio.clock.sleep((secs or 100_000) - 1)
    assert studio.rec.status()["reply"]["text"] == "Coming!"
    studio.clock.sleep(2)
    assert bool(studio.rec.status()["reply"]) is (secs is None)
    link.says("reply", "")
    assert studio.rec.status()["reply"] is None


# ---------- the upload to Home Assistant ----------
def test_a_clip_is_uploaded_to_home_assistant_with_the_token_and_nowhere_else(
    studio: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    asked: list[urllib.request.Request] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> Any:
        asked.append(request)
        return io.BytesIO(b'{"media_content_id": "media-source://x"}')

    token = tmp_path / "token"
    token.write_text("secret\n")
    monkeypatch.setattr(capture, "ENV", {"HA_URL": "http://ha.local:8123/lovelace/0?kiosk"})
    monkeypatch.setattr(capture, "open", _open(token), raising=False)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    clip = tmp_path / "clip.jpg"
    clip.write_bytes(b"picture")
    clip_id = "0123456789ab"
    assert capture.upload_to_ha(str(clip), "snapshot", "jpg", clip_id) == "media-source://x"
    (request,) = asked
    assert request.full_url == "http://ha.local:8123/api/media_source/local_source/upload"
    assert request.headers["Authorization"] == "Bearer secret"
    assert b"picture" in request.data  # type: ignore[operator]
    assert not any("secret" in line for line in studio.said)
    # The name it gets is one the photo sync knows as a clip, and keeps off the screensaver.
    name = re.search(rb'filename="([^"]+)"', request.data).group(1).decode()  # type: ignore[arg-type,union-attr]
    assert photos.CAPTURE_NAME.search(f"media-source://media_source/local/{name}")


# ---------- the firewall ----------
OURS = 'tcp dport 10720 accept comment "ha-kiosk-capture" # handle {}'
RULES = f"""table inet firewall {{
 chain filter-input {{
  tcp dport 22 accept # handle 4
  {OURS.format(17)}
  tcp dport 10700 accept comment "ha-kiosk-voice" # handle 18
  ip saddr {{ 10.0.0.5 }} {OURS.format(23)}
"""


@pytest.fixture
def nft(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    ran: list[list[str]] = []

    def run(argv: list[str], **_: Any) -> Any:
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 0, RULES if "list" in argv else "", "")

    fake = types.SimpleNamespace(run=run, SubprocessError=subprocess.SubprocessError)
    monkeypatch.setattr(capture, "subprocess", fake)
    return ran


CHAIN = ["rule", "inet", "firewall", "filter-input"]


def test_only_the_hosts_that_may_ask_get_through_the_firewall(nft: list[list[str]]) -> None:
    capture.firewall_open(10720, {"10.0.0.9", "10.0.0.5"})
    assert nft[1:3] == [["nft", "delete", *CHAIN, "handle", handle] for handle in ("17", "23")]
    assert nft[3:] == [
        [
            "nft",
            "insert",
            *CHAIN,
            "ip",
            "saddr",
            "{ 10.0.0.5, 10.0.0.9 }",
            "tcp",
            "dport",
            "10720",
            "accept",
            "comment",
            '"ha-kiosk-capture"',
        ]
    ]


def test_closing_the_firewall_removes_our_rules_and_does_nothing_else(
    nft: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capture.sys, "argv", ["ha-kiosk-capture.py", "--close-firewall"])
    assert capture.main() == 0
    assert [argv[-1] for argv in nft[1:]] == ["17", "23"]
