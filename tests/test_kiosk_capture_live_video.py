"""The compressed live view: H.264 and sound in a Matroska stream (``/live.mkv``).

Same rigs as the other live view tests. The encoder and the camera are stand-ins behind real
pipes, the microphone is a stand-in, and the stream is made here element by element. The
real pipeline was run on one i350 panel: 1280x720 at 30 a second with sound, even time stamps.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.test_kiosk_capture_camera import capture
from tests.test_kiosk_capture_live import (  # noqa: F401  (fixtures)
    FakeEncoder,
    LivePanel,
    Rig,
    camera,
    files,
    jpeg,
    notice,
    rig,
    said,
    threads_joined,
)
from tests.test_kiosk_capture_live_http import (  # noqa: F401  (fixtures)
    ENV_ON,
    HA,
    SECRET,
    STREAM_URL,
    Web,
    kiosk_env,
    web,
)

VIDEO_URL = f"/live.mkv?auth={SECRET}"
VIDEO, SOUND = 1, 2


# ---------- a Matroska stream ----------
def element(name: str, body: bytes = b"") -> bytes:
    """One element with a two-byte length."""
    return bytes.fromhex(name) + (0x4000 | len(body)).to_bytes(2, "big") + body


def track(number: int, kind: int) -> bytes:
    return element("ae", element("d7", bytes([number])) + element("83", bytes([kind])))


def start_of(*tracks: bytes) -> bytes:
    """The start of a live file: its header, a segment of unknown length, what is in it."""
    segment = bytes.fromhex("18538067") + b"\x01" + b"\xff" * 7
    return (
        element("1a45dfa3", b"matroska")
        + segment
        + element("1549a966", b"info")
        + element("1654ae6b", b"".join(tracks))
    )


HEAD = start_of(track(SOUND, 2), track(VIDEO, 1))
CLUSTER = bytes.fromhex("1f43b675") + b"\xff"  # of unknown length


def picture(text: str, *, key: bool = False) -> bytes:
    flags = b"\x80" if key else b"\x00"
    return element("a3", bytes([0x80 | VIDEO]) + b"\x00\x00" + flags + text.encode())


def sound(text: str) -> bytes:
    return element("a3", bytes([0x80 | SOUND]) + b"\x00\x00\x80" + text.encode())


def feed(start: Any, *parts: bytes) -> None:
    for part in parts:
        start.feed(part)


def parts_of(data: bytes, step: int) -> list[bytes]:
    left = bytearray(data)

    def read(_: int) -> bytes:
        piece = bytes(left[:step])
        del left[:step]
        return piece

    return list(capture._mkv_parts(read))


@pytest.mark.parametrize("step", [1, 7, 4096])
def test_the_stream_is_cut_into_whole_elements_however_it_arrives(step: int) -> None:
    time_code = element("e7", b"\x00")
    parts = [HEAD, CLUSTER, time_code, picture("K", key=True), sound("S"), CLUSTER, picture("P")]
    assert parts_of(b"".join(parts), step) == parts
    assert parts_of(b"".join(parts) + picture("cut off")[:-2], step) == parts


def test_nothing_is_handed_on_before_the_first_cluster() -> None:
    assert parts_of(HEAD, 4096) == []


@pytest.mark.parametrize(
    "bad", [b"\x00\x00", b"\xa3\x00", b"\xa3\x01" + b"\x00\x00\x00\x7f\xff\xff\xff"]
)
def test_what_is_not_matroska_ends_the_run(bad: bytes) -> None:
    assert parts_of(HEAD + CLUSTER + bad + picture("P"), 4096) == [HEAD, CLUSTER]


def test_someone_who_comes_later_starts_at_the_last_key_picture() -> None:
    start = capture._MkvStart()
    assert start.data() == b""
    first = [HEAD, CLUSTER, sound("S0"), picture("K1", key=True), picture("P1"), sound("S1")]
    feed(start, *first)
    assert start.data() == b"".join(first)
    # a cluster that does not open with a key picture is no place to start
    more = [CLUSTER, picture("P2"), picture("K?", key=True)]
    feed(start, *more)
    assert start.data() == b"".join(first + more)
    last = [CLUSTER, picture("K2", key=True), sound("S3")]
    feed(start, *last)
    assert start.data() == b"".join([HEAD, *last])


def test_nothing_is_kept_before_a_key_picture_or_without_a_video_track() -> None:
    start = capture._MkvStart()
    feed(start, HEAD, CLUSTER, picture("P"))
    assert start.data() == b""
    start = capture._MkvStart()
    feed(start, start_of(track(SOUND, 2)), CLUSTER, picture("K", key=True))
    assert start.video is None
    assert start.data() == b""


def test_a_stream_with_no_key_picture_for_long_is_not_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    key = picture("K", key=True)
    monkeypatch.setattr(capture, "LIVE_BACKLOG", len(CLUSTER + key + picture("P")))
    start = capture._MkvStart()
    feed(start, HEAD, CLUSTER, key, picture("P"))
    assert start.data()
    feed(start, picture("P"))
    assert start.data() == b""
    feed(start, picture("P"))
    assert start.data() == b""  # nor from the middle on
    feed(start, CLUSTER, key)
    assert start.data() == HEAD + CLUSTER + key


@pytest.mark.parametrize(
    "bad",
    [
        element("1a45dfa3") + b"\x00",
        element("1a45dfa3") + b"\x16\x54",
        start_of(b"\xae\x82\xd7\x00"),
    ],
)
def test_a_damaged_start_has_no_video_track(bad: bytes) -> None:
    start = capture._MkvStart()
    feed(start, bad, CLUSTER, element("a3"), picture("K", key=True))
    assert start.video is None


# ---------- the command ----------
def test_the_pipeline_with_and_without_sound() -> None:
    small_sound = " ".join(capture._live_h264_cmd(15, 7, "640x360", sound=9))
    plain = " ".join(capture._live_h264_cmd(30, 7, "1280x720"))
    assert "downsample" not in plain
    assert "video_bitrate=3000000,video_gop_size=30" in plain  # a key picture every second
    assert "videorate skip-to-first=true ! video/x-raw,framerate=30/1 ! v4l2h264enc" in plain
    assert "level=(string)3.1" in plain
    assert "lamemp3enc" not in plain
    assert "faac" not in small_sound  # Home Assistant cannot pass AAC on
    assert " -q " not in plain  # LiveVideoPipe reads "New clock"
    small = " ".join(capture._live_h264_cmd(15, 7, "640x360", sound=9))
    assert "bayer2yuv downsample=1 !" in small
    assert "video_bitrate=1000000,video_gop_size=15" in small
    assert "fdsrc fd=9 blocksize=2048 do-timestamp=true" in small
    assert "queue ! audiorate tolerance=100000000 !" in small
    assert "matroskamux name=mux streamable=true version=2 ! fdsink fd=7 " in small
    assert small.endswith("mono=true ! mpegaudioparse ! queue ! mux.")
    assert "video_bitrate=2000000" in " ".join(capture._live_h264_cmd(15, 7, "1280x720"))


def test_the_older_panels_encoder_and_its_16_line_blocks() -> None:
    small = " ".join(capture._live_h264_cmd(10, 7, "640x360", imx6=True))
    assert "videocrop bottom=8 ! videoconvert" in small
    assert (
        "height=352 ! imxvpuenc_h264 bitrate=400 gop-size=10 closed-gop-interval=1 ! h264parse"
        in small
    )
    large = " ".join(capture._live_h264_cmd(10, 7, "1280x720", imx6=True))
    assert (
        "framerate=10/1 ! imxvpuenc_h264 bitrate=2000 gop-size=10 closed-gop-interval=1 !" in large
    )


# ---------- the camera of an older panel ----------
LISTING = """
                       exposure 0x00980911 (int)    : min=40 max=12736 step=1 default=10240 value=9
                           gain 0x00980913 (int)    : min=16 max=248 step=1 default=32 value=32
                     frame_rate 0x00980918 (int)    : min=5 max=30 step=1 default=30 value=30
"""


@pytest.fixture
def older(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """An i.MX6 panel: no media device, everything on one capture node."""
    node, state = tmp_path / "video0", SimpleNamespace(listing=LISTING, asked=0)
    node.touch()

    def run(argv: list[str], **kwargs: Any) -> Any:
        assert argv == ["v4l2-ctl", "-d", str(node), "-l"]
        state.asked += 1
        return SimpleNamespace(returncode=0, stdout=state.listing)

    monkeypatch.setattr(capture, "CAM", str(node))
    monkeypatch.setattr(capture, "MEDIA_GLOB", str(tmp_path / "media*"))
    monkeypatch.setattr(capture, "_camera_found", [])
    monkeypatch.setattr(capture, "_live_imx6", [])
    monkeypatch.setattr(capture, "_stdbuf", lambda: False)
    monkeypatch.setattr(capture.subprocess, "run", run)
    return state


def test_an_older_panel_can_do_live_view_too(older: SimpleNamespace) -> None:
    assert capture._live_support() == ("yes", "", True)
    cam = capture._live_camera()
    assert cam["video"] == cam["sensor"] == capture.CAM
    assert older.asked == 1  # looked up once
    assert capture._camera() is None  # clips and pictures keep their own way
    text = " ".join(capture._live_source_cmd(cam, 50, 10, 64, 900))
    assert (
        f"v4l2-ctl -d {capture.CAM} --set-ctrl=frame_rate=10,gain=64,exposure=900 "
        "--set-fmt-video=width=1280,height=720,pixelformat=BA81" in text
    )


def test_an_older_panel_gets_ready_like_the_others(
    older: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    done: list[str] = []
    monkeypatch.setattr(capture, "LIVE_SECRET", str(tmp_path / "secret"))
    monkeypatch.setattr(capture, "LIVE_STATE", str(tmp_path / "state"))
    monkeypatch.setattr(capture, "_lock_memory", lambda: "")
    monkeypatch.setattr(capture, "_sensor_set", lambda cam, text, timeout=15: done.append(text))
    live = capture.Live(capture.Recorder(None, lambda *a: None))
    monkeypatch.setattr(live, "make_pictures", lambda: done.append("pictures"))
    live.mqtt = SimpleNamespace(announce_live=lambda: done.append("announced"))
    live._probe(live.clock())
    if live.painter:
        live.painter.join(5)
    assert live.support == "yes"
    assert {"pictures", "announced"} <= set(done)


def test_an_older_panel_whose_controls_cannot_be_read_is_asked_again(
    older: SimpleNamespace,
) -> None:
    older.listing = ""
    assert capture._live_support() == ("unknown", "the camera could not be read", False)
    older.listing = LISTING
    assert capture._live_support() == ("yes", "", True)
    older.listing = LISTING.replace("frame_rate", "other")
    capture._live_imx6.clear()
    assert capture._live_support() == ("no", "no media-controller camera", True)


def test_without_an_exposure_control_none_is_set(older: SimpleNamespace) -> None:
    older.listing = LISTING.replace("exposure", "other")
    text = " ".join(capture._live_source_cmd(capture._live_camera(), 50, 10, 64, 1))
    assert "--set-ctrl=frame_rate=10,gain=64 " in text


# ---------- the encoder's log ----------
@pytest.fixture
def log_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    debug, link = tmp_path / "dbg", tmp_path / "log-level-max"
    debug.write_text("Y\n")
    monkeypatch.setattr(capture, "ENCODER_DEBUG", str(debug))
    monkeypatch.setattr(capture, "VPUD_LOG_LEVEL", str(link))
    monkeypatch.setattr(capture, "_driver_was_quiet", [])
    monkeypatch.setattr(capture.LiveVideoPipe, "last_mic", None)
    yield SimpleNamespace(
        debug=lambda: debug.read_text()[0],
        link=lambda: os.readlink(link) if link.is_symlink() else None,
        set=lambda level: link.symlink_to(level),
        debug_file=debug,
    )


def test_the_encoders_log_is_turned_down_and_back_up(log_files: SimpleNamespace) -> None:
    capture._encoder_log(quiet=False)  # nothing was turned down: nothing is touched
    assert (log_files.debug(), log_files.link()) == ("Y", None)
    capture._encoder_log(quiet=True)
    assert (log_files.debug(), log_files.link()) == ("N", "5")
    capture._encoder_log(quiet=False)
    assert (log_files.debug(), log_files.link()) == ("Y", "7")  # 7, not gone: journald remembers
    capture._encoder_log(quiet=True)
    assert (log_files.debug(), log_files.link()) == ("N", "5")


def test_a_driver_that_was_quiet_already_is_not_switched_on(log_files: SimpleNamespace) -> None:
    log_files.debug_file.write_text("N\n")
    capture._encoder_log(quiet=True)
    capture._encoder_log(quiet=False)
    assert (log_files.debug(), log_files.link()) == ("N", "7")


def test_without_the_link_the_driver_is_not_touched_either(
    log_files: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    said: list[str],  # noqa: F811
) -> None:
    monkeypatch.setattr(capture, "VPUD_LOG_LEVEL", str(tmp_path / "none" / "link"))
    capture._encoder_log(quiet=True)
    assert log_files.debug() == "Y"  # else nothing would switch it back
    assert any("log level could not be set" in line for line in said)


def test_a_level_somebody_else_set_is_left_alone(log_files: SimpleNamespace) -> None:
    log_files.set("3")
    capture._encoder_log(quiet=True)
    capture._encoder_log(quiet=False)
    assert (log_files.debug(), log_files.link()) == ("Y", "3")


def test_a_panel_without_these_switches_is_no_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    said: list[str],  # noqa: F811
) -> None:
    monkeypatch.setattr(capture, "ENCODER_DEBUG", str(tmp_path / "none" / "dbg"))
    monkeypatch.setattr(capture, "VPUD_LOG_LEVEL", str(tmp_path / "none" / "link"))
    capture._encoder_log(quiet=True)
    assert any("log level could not be set" in line for line in said)


# ---------- the microphone ----------
class Mic:
    """alsaaudio.PCM: one block a read, until the test says otherwise."""

    def __init__(self) -> None:
        self.opened = self.closed = 0
        self.refuse = False
        self.fail = threading.Event()
        self.hang: threading.Event | None = None

    def module(self) -> SimpleNamespace:
        return SimpleNamespace(PCM=self._open, PCM_CAPTURE=1, PCM_FORMAT_S16_LE=2)

    def _open(self, *_args: Any, **_kwargs: Any) -> Mic:
        if self.refuse:
            raise OSError("Device or resource busy")
        self.opened += 1
        return self

    def read(self) -> tuple[int, bytes]:
        time.sleep(0.002)
        if self.hang:
            self.hang.wait(5)
        if self.fail.is_set():
            raise OSError("No such device")
        return 640, b"\x01\x00" * 640

    def close(self) -> None:
        self.closed += 1


@pytest.fixture
def mic(monkeypatch: pytest.MonkeyPatch) -> Mic:
    made = Mic()
    monkeypatch.setitem(sys.modules, "alsaaudio", made.module())
    monkeypatch.setattr(capture, "LIVE_AUDIO", True)
    return made


# ---------- one compressed camera run ----------
class VideoRun:
    """A ``LiveVideoPipe`` on the fake i350, and what came out of it."""

    def __init__(self, panel: LivePanel) -> None:
        self.camera, self.data, self.arrived = panel, b"", threading.Condition()
        self.go = True
        self.clock_line = b"Setting pipeline to PLAYING ...\nNew clock: GstSystemClock\n"
        self.passed: tuple[int, ...] = ()
        self.hold_stdout = False  # the encoder says no more, but lives
        self.held: list[int] = []
        self.sound_in: int | None = None
        popen = capture.subprocess.Popen

        def started(argv: list[str], **kwargs: Any) -> Any:
            if "matroskamux" not in argv:
                return popen(argv, **kwargs)
            panel.commands.append(argv)
            self.passed = kwargs["pass_fds"]
            assert all(f"fd={fd}" in argv for fd in self.passed)
            encoder = FakeEncoder(panel.events, self.passed[0], panel.encoder_overstays)
            if len(self.passed) == 2:
                self.sound_in = os.dup(self.passed[1])
            read_end, write_end = os.pipe()
            os.write(write_end, self.clock_line)
            if self.hold_stdout:
                self.held.append(write_end)
            else:
                os.close(write_end)
            encoder.stdout = os.fdopen(read_end, "rb", buffering=0)  # type: ignore[attr-defined]
            panel.encoders.append(encoder)
            panel.events.append("encoder started")
            return encoder

        capture.subprocess.Popen = started
        self.pipe = capture.LiveVideoPipe(
            capture._camera(), 10, 50, None, None, 60.0, self._got, lambda: self.go
        )

    def _got(self, pipe: Any, data: bytes) -> None:
        assert pipe is self.pipe
        with self.arrived:
            self.data += data
            self.arrived.notify_all()

    def wait(self, size: int) -> bytes:
        with self.arrived:
            assert self.arrived.wait_for(lambda: len(self.data) >= size, 5)
            return self.data

    def stop(self) -> bool:
        while self.held:
            os.close(self.held.pop())
        done = bool(self.pipe.stop())
        if self.sound_in is not None:
            os.close(self.sound_in)
            self.sound_in = None
        return done


@pytest.fixture
def video_run(camera: LivePanel, log_files: SimpleNamespace) -> Iterator[Callable[[], VideoRun]]:  # noqa: F811
    made: list[VideoRun] = []

    def make() -> VideoRun:
        made.append(VideoRun(camera))
        return made[-1]

    before = set(threading.enumerate())
    yield make
    for one in made:
        one.stop()
    threads_joined(before)


def test_a_compressed_run_hands_on_whole_elements_and_ends_its_input(
    video_run: Callable[[], VideoRun],
    camera: LivePanel,  # noqa: F811
    log_files: SimpleNamespace,
) -> None:
    r = video_run()
    r.pipe.start()
    assert camera.events[-2:] == ["encoder started", "source started"]
    assert len(r.passed) == 1  # no sound asked for
    assert log_files.debug() == "N"
    os.write(camera.encoder._output, HEAD + CLUSTER + picture("K", key=True)[:3])
    assert r.wait(len(HEAD + CLUSTER)) == HEAD + CLUSTER
    os.write(camera.encoder._output, picture("K", key=True)[3:])
    whole = HEAD + CLUSTER + picture("K", key=True)
    assert r.wait(len(whole)) == whole
    assert r.stop() is True
    assert "encoder ended by itself" in camera.events
    assert not any("terminated" in event or "encoder killed" in event for event in camera.events)
    assert log_files.debug() == "Y"
    assert r.stop() is True


def test_sound_goes_in_without_the_thump_and_the_microphone_is_closed_at_the_end(
    video_run: Callable[[], VideoRun], mic: Mic, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Settle:
        """The first two blocks are the thump a microphone makes while it switches on."""

        def __init__(self, rate: int) -> None:
            assert rate == capture.RATE
            self.blocks = 0

        def ready(self, _block: bytes) -> bool:
            self.blocks += 1
            return self.blocks > 2

    monkeypatch.setattr(capture._common(), "MicSettle", Settle)
    r = video_run()
    r.pipe.start()
    assert r.pipe.sound
    assert len(r.passed) == 2
    assert r.sound_in is not None
    heard = b""
    while len(heard) < 4 * 1280:
        heard += os.read(r.sound_in, 4 * 1280 - len(heard))
    assert heard == bytes(2 * 1280) + b"\x01\x00" * 1280  # silent, not left out: it keeps the time
    r.pipe.request_stop()
    while os.read(r.sound_in, 65536):  # to its end: an encoder waits for that before it finishes
        pass
    assert r.stop() is True
    assert (mic.opened, mic.closed) == (1, 1)
    assert not r.pipe.mic.thread.is_alive()


def test_no_sound_is_read_before_the_encoder_has_its_clock(
    video_run: Callable[[], VideoRun], mic: Mic
) -> None:
    """What went in before would be stamped hours too late, and hold the picture back."""
    r = video_run()
    r.clock_line, r.hold_stdout = b"Setting pipeline to PLAYING ...\n", True
    starting = threading.Thread(target=r.pipe.start)
    starting.start()
    deadline = time.monotonic() + 5
    while r.pipe.gst is None:
        assert time.monotonic() < deadline
        time.sleep(0.001)
    time.sleep(0.05)
    assert mic.opened == 1
    assert r.pipe.mic.thread.ident is None
    os.write(r.held[0], b"New clock: GstSystemClock\n")
    starting.join(5)
    assert r.pipe.mic.thread.is_alive()


def test_a_microphone_that_is_taken_means_a_picture_without_sound(
    video_run: Callable[[], VideoRun],
    mic: Mic,
    said: list[str],  # noqa: F811
) -> None:
    mic.refuse = True
    r = video_run()
    r.pipe.start()
    assert not r.pipe.sound
    assert len(r.passed) == 1
    assert any("no sound, the microphone is not available" in line for line in said)


def test_a_microphone_that_fails_later_ends_the_sound_only(
    video_run: Callable[[], VideoRun],
    mic: Mic,
    said: list[str],  # noqa: F811
) -> None:
    r = video_run()
    r.pipe.start()
    mic.fail.set()
    r.pipe.mic.thread.join(5)
    assert mic.closed == 1
    assert r.pipe.alive()
    assert any("sound ended" in line for line in said)


@pytest.mark.parametrize("line", [b"", b"WARNING: erroneous pipeline\n"])
def test_an_encoder_that_never_gets_its_clock_starts_neither_camera_nor_microphone(
    video_run: Callable[[], VideoRun],
    camera: LivePanel,  # noqa: F811
    mic: Mic,
    log_files: SimpleNamespace,
    line: bytes,
) -> None:
    r = video_run()
    r.clock_line = line
    with pytest.raises(RuntimeError, match="the encoder did not start"):
        r.pipe.start()
    assert camera.sources == []
    assert mic.closed == mic.opened == 1
    assert not r.pipe.sound
    assert log_files.debug() == "Y"


def test_an_encoder_that_cannot_be_started_closes_the_microphone(
    video_run: Callable[[], VideoRun], mic: Mic, log_files: SimpleNamespace
) -> None:
    r = video_run()

    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("Cannot allocate memory")

    capture.subprocess.Popen = refuse
    with pytest.raises(OSError, match="Cannot allocate"):
        r.pipe.start()
    assert mic.closed == mic.opened == 1
    assert log_files.debug() == "Y"


def test_a_compressed_start_that_is_called_off_leaves_nothing_on(
    video_run: Callable[[], VideoRun],
    camera: LivePanel,  # noqa: F811
    mic: Mic,
) -> None:
    r = video_run()
    r.go = False
    with pytest.raises(capture._LiveCancelled):
        r.pipe.start()
    assert camera.sources == camera.encoders == []
    assert mic.opened == 0  # not even for a moment


def test_a_stop_while_the_encoder_starts_closes_the_microphone_at_once(
    video_run: Callable[[], VideoRun],
    camera: LivePanel,  # noqa: F811
    mic: Mic,
) -> None:
    r = video_run()
    r.clock_line = b"PREROLLED\n"
    asked = threading.Timer(0.05, r.pipe.request_stop)
    asked.start()
    r.hold_stdout = True
    with pytest.raises(capture._LiveCancelled):
        r.pipe.start()
    asked.join(5)
    assert camera.sources == []
    assert mic.closed == mic.opened == 1


def test_stop_ends_the_sound_without_waiting_for_the_rest(
    video_run: Callable[[], VideoRun], mic: Mic
) -> None:
    r = video_run()
    r.pipe.start()
    r.pipe.request_stop()  # by the thread that takes the Stop, or by the backstop timer
    r.pipe.mic.thread.join(5)
    assert mic.closed == 1
    assert r.stop() is True
    assert mic.closed == 1


def test_an_error_inside_the_stop_still_closes_the_microphone(
    video_run: Callable[[], VideoRun],
    mic: Mic,
    monkeypatch: pytest.MonkeyPatch,
    said: list[str],  # noqa: F811
) -> None:
    r = video_run()
    r.pipe.start()
    source, wait = r.camera.source, r.camera.source.wait

    def broken(timeout: float | None = None) -> int:
        source.wait = wait  # type: ignore[method-assign]
        raise RuntimeError("can't start new thread")

    source.wait = broken  # type: ignore[method-assign]
    r.pipe.stop()
    assert mic.closed == 1
    assert not r.pipe.mic.thread.is_alive()
    source.end()
    r.pipe.relay_thread.join(5)
    r.camera.encoder.kill()
    r.pipe.reader_thread.join(5)


def test_a_microphone_that_does_not_close_is_said_and_not_opened_again(
    video_run: Callable[[], VideoRun],
    mic: Mic,
    monkeypatch: pytest.MonkeyPatch,
    said: list[str],  # noqa: F811
) -> None:
    r = video_run()
    r.pipe.start()
    join, release = r.pipe.mic.thread.join, threading.Event()
    mic.hang = release
    time.sleep(0.02)
    r.pipe.mic.thread.join = lambda timeout=None: join(0.05)
    r.stop()
    assert "live view: the microphone did not close" in said
    again = video_run()
    again.pipe.start()
    assert not again.pipe.sound
    assert mic.opened == 1
    release.set()
    join(5)


# ---------- who gets what ----------
@pytest.fixture
def video_rig(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> Rig:  # noqa: F811
    """The rig, whose stand-in pipeline also stands for the compressed one."""
    made = rig.make_pipe

    def pipe(*args: Any) -> Any:
        one = made(*args)
        one.sound, one.kind = False, "video"  # type: ignore[attr-defined]
        return one

    def plain(*args: Any) -> Any:
        one = made(*args)
        one.sound, one.kind = False, "jpeg"  # type: ignore[attr-defined]
        return one

    monkeypatch.setattr(capture, "LiveVideoPipe", pipe)
    monkeypatch.setattr(capture, "LivePipe", plain)
    return rig


def watch_video(rig: Rig) -> tuple[int, int]:  # noqa: F811
    cid, gen, why = rig.live.join(None, "h264")
    assert why is None
    for _ in range(3):
        rig.live.seen()
        rig.tick(1.0)
    assert rig.live.camera
    return cid, gen


def test_the_first_viewer_decides_the_kind_of_stream(video_rig: Rig) -> None:
    live = video_rig.live
    cid, _ = watch_video(video_rig)
    assert video_rig.pipe.kind == "video"
    assert live.join()[2] == "busy"  # pictures one by one, meanwhile
    live.leave(cid)
    video_rig.tick(3.0)
    assert not live.camera
    video_rig.watch()
    assert video_rig.pipe.kind == "jpeg"
    assert live.join(None, "h264")[2] == "busy"


def test_when_nobody_watches_any_more_the_other_kind_gets_in_at_the_next_try(
    video_rig: Rig,
) -> None:
    live = video_rig.live
    cid, _ = watch_video(video_rig)
    live.leave(cid)
    assert live.join()[2] == "busy"  # within the three seconds the camera stays on
    video_rig.tick()
    assert not live.camera
    assert live.join()[2] is None


def test_every_compressed_viewer_gets_everything_and_a_later_one_a_key_picture(
    video_rig: Rig,
) -> None:
    live = video_rig.live
    one, gen = watch_video(video_rig)
    for part in (HEAD, CLUSTER, picture("K", key=True), picture("P1")):
        live.put_video(live.pipe, part)
    assert live.wait_video(one, gen, 0) == (
        False,
        None,
        HEAD + CLUSTER + picture("K", key=True) + picture("P1"),
    )
    assert live.wait_video(one, gen, 0) == (False, None, b"")
    two, gen_two, _ = live.join(None, "h264")
    live.put_video(live.pipe, picture("P2"))
    assert live.wait_video(one, gen, 0)[2] == picture("P2")
    assert live.wait_video(two, gen_two, 0)[2] == HEAD + CLUSTER + picture("K", key=True) + picture(
        "P1"
    ) + picture("P2")


def test_a_viewer_gets_nothing_until_there_is_a_key_picture(video_rig: Rig) -> None:
    live = video_rig.live
    one, gen = watch_video(video_rig)
    for part in (HEAD, CLUSTER, sound("S")):
        live.put_video(live.pipe, part)
    two, _, _ = live.join(None, "h264")  # after the head, before the first key picture
    for cid in (one, two):
        assert live.wait_video(cid, gen, 0) == (False, None, b"")
    live.put_video(live.pipe, picture("K", key=True))
    live.put_video(live.pipe, picture("P"))
    whole = HEAD + CLUSTER + sound("S") + picture("K", key=True) + picture("P")
    for cid in (one, two):
        assert live.wait_video(cid, gen, 0)[2] == whole


def test_the_head_is_not_lost_when_it_comes_before_the_start_is_through(
    video_rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = video_rig.live
    parts = [HEAD, CLUSTER, picture("K", key=True)]
    dark = live._dark

    def early() -> str:
        if live.pending is not None and not live.early:
            for part in parts:
                live.put_video(live.pending, part)
        return str(dark())

    monkeypatch.setattr(live, "_dark", early)
    cid, gen = watch_video(video_rig)
    assert live.wait_video(cid, gen, 0)[2] == b"".join(parts)
    assert live.early == []


def test_a_viewer_who_falls_behind_is_let_go_and_the_others_stay(
    video_rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = video_rig.live
    slow, gen = watch_video(video_rig)
    for part in (HEAD, CLUSTER, picture("K", key=True)):
        live.put_video(live.pipe, part)
    live.wait_video(slow, gen, 0)
    quick, _, _ = live.join(None, "h264")
    live.wait_video(quick, gen, 0)
    monkeypatch.setattr(capture, "LIVE_BACKLOG", 2 * len(picture("P")))
    for _ in range(3):
        live.put_video(live.pipe, picture("P"))
        assert live.wait_video(quick, gen, 0)[2] == picture("P")
    assert live.wait_video(slow, gen, 0) == (True, "slow", b"")


def test_pieces_of_a_run_that_ended_go_to_nobody(video_rig: Rig) -> None:
    live = video_rig.live
    cid, gen = watch_video(video_rig)
    old = live.pipe
    live.deny()
    video_rig.tick()
    live.put_video(old, picture("late"))
    assert live.wait_video(cid, gen, 0) == (True, "off", b"")
    assert live.queues == {}
    live.allow("ha")
    new, new_gen = watch_video(video_rig)
    assert live.wait_video(cid, gen, 0)[0] is True
    live.put_video(old, picture("late"))
    assert live.wait_video(new, new_gen, 0) == (False, None, b"")


def test_a_compressed_viewing_without_pictures_ends(video_rig: Rig) -> None:
    live = video_rig.live
    watch_video(video_rig)
    for _ in range(4):
        video_rig.clock.step(1.0)
        live.seen()
        live.put_video(live.pipe, picture("P"))
        live.tick(video_rig.clock.now)
    assert live.camera
    for _ in range(6):
        video_rig.clock.step(1.0)
        live.seen()
        live.tick(video_rig.clock.now)
    assert not live.camera


def test_the_notice_says_nothing_of_a_microphone_that_is_off(video_rig: Rig) -> None:
    watch_video(video_rig)
    assert len(Path(capture.LIVE_NOTICE).read_text().split()) == 4


def test_the_notice_says_when_the_microphone_is_on_too(
    video_rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = capture.LiveVideoPipe

    def with_sound(*args: Any) -> Any:
        pipe = made(*args)
        pipe.sound = True  # as the real one says once it has the microphone
        return pipe

    monkeypatch.setattr(capture, "LiveVideoPipe", with_sound)
    watch_video(video_rig)
    assert Path(capture.LIVE_NOTICE).read_text().split()[4:] == ["sound"]
    video_rig.live.deny()
    video_rig.tick()
    assert len(Path(capture.LIVE_NOTICE).read_text().split()) == 4
    qml = (Path(__file__).resolve().parent.parent / "native" / "main.qml").read_text("utf-8")
    assert 'win.liveSound = p[4] === "sound"' in qml
    assert '"Camera and microphone live"' in qml


# ---------- the address ----------
@pytest.fixture
def video_web(web: Web, monkeypatch: pytest.MonkeyPatch) -> Web:  # noqa: F811
    join = web.live.join

    def either(secret: str | None = None, fmt: str = "mjpeg") -> Any:
        if fmt == "mjpeg":
            return join(secret)
        web.joins.append(capture.Live.join(web.live, secret, fmt))
        return web.joins[-1]

    web.live.join = either
    monkeypatch.setattr(capture, "LIVE_H264", True)
    made = web.rig.make_pipe

    def pipe(*args: Any) -> Any:
        one = made(*args)
        one.sound = False  # type: ignore[attr-defined]
        return one

    monkeypatch.setattr(capture, "LiveVideoPipe", pipe)
    wait = web.live.wait_video

    def waited(cid: int, gen: int, timeout: float) -> Any:
        web.waiting.add(threading.get_ident())
        return wait(cid, gen, 0.01)

    web.live.wait_video = waited
    return web


def video_watching(web: Web) -> Any:  # noqa: F811
    request = web.get(VIDEO_URL)
    web.viewers(len(web.live.clients) + 1)
    for _ in range(3):
        web.live.seen()
        web.rig.tick(1.0)
    assert web.live.camera
    return request


def test_the_compressed_address_exists_only_when_it_is_switched_on(web: Web) -> None:  # noqa: F811
    assert web.get(VIDEO_URL).response()[0] == 404
    assert web.joins == []


@pytest.mark.parametrize(
    "target", ["/live.mkv", "/live.mkv?auth=", "/live.mkv?auth=x", f"{VIDEO_URL}&auth={SECRET}"]
)
def test_the_compressed_address_needs_the_secret(video_web: Web, target: str) -> None:
    assert video_web.get(target).response()[0] == 404
    assert video_web.get(VIDEO_URL, source="10.0.0.77").response()[0] == 403
    assert video_web.joins == []


def test_a_compressed_viewer_gets_the_stream_as_it_is(video_web: Web) -> None:
    request = video_watching(video_web)
    assert request.nothing_waiting()  # no answer before there is a picture
    data = HEAD + CLUSTER + picture("K", key=True)
    for part in (HEAD, CLUSTER, picture("K", key=True)):
        video_web.live.put_video(video_web.live.pipe, part)
    while len(request.data.partition(b"\r\n\r\n")[2]) < len(data):
        assert request._more()
    head, _, body = request.data.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.0 200")
    assert b"Content-Type: video/x-matroska" in head
    assert body == data
    request.data = b""
    video_web.live.deny()
    video_web.rig.tick()
    assert request.ended()


@pytest.mark.parametrize(("ending", "text"), [("deny", "off"), ("block", "blocked")])
def test_a_refused_compressed_viewer_is_told_why(video_web: Web, ending: str, text: str) -> None:
    getattr(video_web.live, ending)()
    status, _, body = video_web.get(VIDEO_URL).response()
    assert (status, body.decode()) == (503, capture.LIVE_TEXT[text] + "\n")
    assert video_web.joins == []


def test_a_compressed_viewer_during_the_other_kind_is_told_busy(video_web: Web) -> None:
    video_web.watching()
    status, _, body = video_web.get(VIDEO_URL).response()
    assert (status, body.decode()) == (503, capture.LIVE_TEXT["busy"] + "\n")
    assert video_web.live.camera


def test_a_viewing_that_never_got_a_picture_is_a_503(video_web: Web) -> None:
    request = video_web.get(VIDEO_URL)
    video_web.viewers(1)
    video_web.rig.tick(capture.LIVE_START_WAIT)  # the notice was never confirmed
    status, _, body = request.response()
    assert (status, body.decode()) == (503, capture.LIVE_TEXT["unconfirmed"] + "\n")


def test_a_fifth_compressed_viewer_waits_a_moment_and_is_then_told_busy(video_web: Web) -> None:
    for _ in range(4):
        assert video_web.live.join(None, "h264")[2] is None
    del video_web.joins[:]
    status, _, body = video_web.get(VIDEO_URL).response()
    assert (status, body.decode()) == (503, capture.LIVE_TEXT["busy"] + "\n")
    assert len(video_web.joins) >= 2  # asked again while it waited
    assert {answer[2] for answer in video_web.joins} == {"full"}


def test_a_compressed_viewer_who_reconnects_gets_the_place_its_old_connection_frees(
    video_web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = [video_web.live.join(None, "h264")[0] for _ in range(4)]
    monkeypatch.setattr(capture, "LIVE_CONNECT_DELAY", 5.0)
    request = video_web.get(VIDEO_URL)
    deadline = time.monotonic() + 5
    while len(video_web.joins) < 5:
        assert time.monotonic() < deadline
        time.sleep(0.001)
    video_web.live.leave(old[0])
    while video_web.joins[-1][2] is not None:
        assert time.monotonic() < deadline
        time.sleep(0.001)
    assert len(video_web.live.clients) == 4
    assert request.nothing_waiting()


def test_a_compressed_viewer_who_never_gets_a_picture_is_not_kept_waiting(video_web: Web) -> None:
    """The camera can be on and the encoder silent. Then an answer after 17 s, not a request that
    hangs until the viewing ends."""
    request = video_web.get(VIDEO_URL)
    video_web.viewers(1)
    waited = capture.LIVE_START_WAIT + capture.LIVE_STALL
    while request.thread.ident not in video_web.waiting:
        time.sleep(0.001)
    video_web.rig.clock.step(waited)
    assert request.nothing_waiting()
    video_web.rig.clock.step(0.1)
    status, _, body = request.response()
    assert (status, body.decode()) == (503, capture.LIVE_TEXT["ended"] + "\n")
    assert video_web.live.clients == {}


def test_a_compressed_viewer_who_stops_reading_is_dropped(
    video_web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    video_watching(video_web)
    monkeypatch.setattr(capture, "LIVE_STALL", 0.1)
    monkeypatch.setattr(capture, "LIVE_BACKLOG", 1 << 30)  # not for falling behind
    for part in (HEAD, CLUSTER, picture("K", key=True), *[picture("P" * 10_000)] * 300):
        video_web.live.put_video(video_web.live.pipe, part)
    video_web.viewers(0)


def test_new_pieces_wake_the_compressed_viewer_that_waits_for_them(video_rig: Rig) -> None:
    live, got = video_rig.live, []
    cid, gen = watch_video(video_rig)
    waiting = threading.Thread(target=lambda: got.append(live.wait_video(cid, gen, 5.0)))
    started = time.monotonic()
    waiting.start()
    while not live.cond._waiters:
        time.sleep(0.001)
    for part in (HEAD, CLUSTER, picture("K", key=True)):
        live.put_video(live.pipe, part)
    waiting.join(6)
    assert time.monotonic() - started < 3
    assert got == [(False, None, HEAD + CLUSTER + picture("K", key=True))]


def test_a_compressed_viewer_who_hangs_up_leaves(video_web: Web) -> None:
    request = video_watching(video_web)
    for part in (HEAD, CLUSTER, picture("K", key=True)):
        video_web.live.put_video(video_web.live.pipe, part)
    assert request._more()
    request.hang_up()
    video_web.viewers(0)
    assert video_web.live.queues == {}


def test_a_compressed_connection_that_leaves_at_once_starts_nothing(
    video_web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capture, "LIVE_VIDEO_DELAY", 30.0)
    video_web.get(VIDEO_URL).hang_up()
    assert video_web.joins == []


def test_the_other_stream_is_unchanged_beside_it(video_web: Web) -> None:
    request = video_web.watching()
    video_web.rig.frame(jpeg("room"))
    assert request.part() == jpeg("room")
    assert STREAM_URL.startswith("/live.mjpg")
    assert HA


def test_live_url_shows_the_compressed_address_when_it_is_on(
    camera: LivePanel,  # noqa: F811
    kiosk_env: Callable[[dict[str, str]], None],  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    kiosk_env({**ENV_ON, "CAPTURE_LIVE_H264": "1"})
    assert capture._live_cli(False) == 0
    out = capsys.readouterr().out
    assert (
        f"Compressed URL:   http://10.0.0.9:10720/live.mkv?auth={capture._live_secret()}\n" in out
    )


@pytest.mark.parametrize(
    ("env", "h264", "audio"),
    [
        ({}, False, False),
        ({"CAPTURE_LIVE_H264": "1"}, True, False),
        ({"CAPTURE_LIVE_H264": "1", "CAPTURE_LIVE_AUDIO": "1"}, True, True),
        ({"CAPTURE_LIVE_AUDIO": "1", "ALLOW_MIC": "0"}, False, False),  # the privacy lock wins
    ],
)
def test_compressed_video_and_sound_are_each_asked_for(
    env: dict[str, str], h264: bool, audio: bool
) -> None:
    cfg = capture._live_config(env)
    assert (cfg["h264"], cfg["audio"]) == (h264, audio)
    assert capture.LIVE_H264 is False
