"""The live view of the panel camera: when the camera may run, and for how long.

``CAPTURE_LIVE_VIEW=1`` lets Home Assistant's MJPEG IP Camera integration pull a stream from the
capture service of a panel. What the service promises a person in the room is tested here
against the service's own code, with no camera: it is off unless asked for, nothing but a viewer
who stays starts the camera, the panel's notice is up on a lit screen first and the whole time,
the camera time of a viewing is counted on the panel and ends it, Stop at the panel wins, and
snapshots, clips and the preview get the camera back afterwards.

``Live`` is driven with a clock the test owns by calling ``tick(now)``; ``LivePipe`` is a stand-in
in those tests and the real one, with real pipes between stand-in processes, in its own. The HTTP,
MQTT and command-line sides are in ``test_kiosk_capture_live_http.py``.

Every test ends the threads it starts: the Home Assistant test plug-in fails a test that leaves
one running.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import select
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.test_kiosk_capture_camera import (
    I350_CAMERA_MEDIA,
    I350_LOOKUP,
    I350_PADS,
    I350_SCALER_MEDIA,
    I350_SENSOR_CONTROLS,
    LAMP,
    OWN,
    FakePanel,
    capture,
    seen_with,
)

ROOT = Path(__file__).resolve().parent.parent
FRAME = 4096  # a small raw frame: the pipes of every system take it whole
SECRET = "kB3x" * 11  # the shape of a real one (43 URL-safe characters); not one
SENSOR = ["v4l2-ctl", "-d", "/dev/v4l-subdev2"]
SENSOR_DEFAULTS = [*SENSOR, "--set-ctrl=frame_frequency=30,gain=32"]
REAL_LOG = capture.log  # the `said` fixture replaces it


def jpeg(text: str) -> bytes:
    """Something with a JPEG's first and last bytes that says what it is."""
    return b"\xff\xd8" + text.encode() + b"\xff\xd9"


PICTURES = {key: jpeg(f"notice:{key}") for key in capture.LIVE_TEXT}


class Clock:
    """The service's two clocks, moved by the test only."""

    def __init__(self) -> None:
        self.now = 5000.0
        self.epoch = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now

    def wall(self) -> float:
        return self.epoch

    def step(self, secs: float) -> None:
        self.now += secs
        self.epoch += secs


def threads_joined(before: set[threading.Thread]) -> None:
    """Wait for every thread that was started since ``before`` was taken."""
    for thread in set(threading.enumerate()) - before:
        thread.join(5)
        assert not thread.is_alive(), thread.name


# ---------- stand-ins for the processes of one camera run ----------
class FakeSource:
    """``v4l2-ctl --stream-to=-``: the test writes the frames. A signal ends the stream, as the
    kernel does for the real one (which handles no signal itself)."""

    def __init__(self, events: list[str], ignores_signal: bool) -> None:
        read_end, self._write_end = os.pipe()
        self.stdout = os.fdopen(read_end, "rb", buffering=0)
        self.events, self.ignores_signal = events, ignores_signal
        self.code: int | None = None

    def frame(self, level: int = 105) -> None:
        os.write(self._write_end, bytes([level]) * FRAME)

    def write(self, data: bytes) -> None:
        os.write(self._write_end, data)

    def end(self) -> None:
        if self.code is None:
            os.close(self._write_end)
            self.code = 0

    def poll(self) -> int | None:
        return self.code

    def terminate(self) -> None:
        self.events.append("source signalled")
        if not self.ignores_signal:
            self.end()

    def kill(self) -> None:
        self.events.append("source killed")
        self.end()

    def wait(self, timeout: float | None = None) -> int:
        if self.code is None:
            raise subprocess.TimeoutExpired("v4l2-ctl", timeout or 0)
        return self.code


class FakeEncoder:
    """``gst-launch-1.0 fdsrc ! ... ! fdsink``: the test takes the raw frames it was given and
    says when a JPEG comes out. It ends by itself when its input ends, unless told to overstay."""

    def __init__(self, events: list[str], out_fd: int, overstays: str) -> None:
        self._input, write_end = os.pipe()
        self.stdin = os.fdopen(write_end, "wb", buffering=0)
        self._output = os.dup(out_fd)  # as a child process keeps its copy of a passed descriptor
        self.events, self.overstays = events, overstays
        self.gone = threading.Event()
        self.code: int | None = None

    def take(self, size: int = FRAME) -> bytes:
        """The next ``size`` bytes of its input; less at the end of the input."""
        data = b""
        while len(data) < size:
            assert select.select([self._input], [], [], 5)[0], "the relay forwarded nothing"
            chunk = os.read(self._input, size - len(data))
            if not chunk:
                break
            data += chunk
        return data

    def input_waiting(self) -> bool | None:
        """True: bytes are waiting. False: nothing yet. None: the input was closed."""
        os.set_blocking(self._input, False)
        try:
            return None if os.read(self._input, 1) == b"" else True
        except BlockingIOError:
            return False
        finally:
            os.set_blocking(self._input, True)

    def emit(self, picture: bytes) -> None:
        head = b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(picture)
        os.write(self._output, head + picture + b"\r\n")

    def _exit(self, code: int) -> None:
        if self.code is None:
            os.close(self._input)
            os.close(self._output)
            self.code = code
            self.gone.set()

    def poll(self) -> int | None:
        return self.code

    def wait(self, timeout: float | None = None) -> int:
        if self.code is None:
            if self.overstays:
                raise subprocess.TimeoutExpired("gst-launch-1.0", timeout or 0)
            ended = self.take(1) == b""
            self.events.append("encoder ended by itself" if ended else "encoder still had input")
            self._exit(0)
        assert self.code is not None
        return self.code

    def terminate(self) -> None:
        self.events.append("encoder signalled")
        if self.overstays != "for ever":
            self._exit(-15)

    def kill(self) -> None:
        self.events.append("encoder killed")
        self._exit(-9)


class LivePanel(FakePanel):
    """An i350 as ``FakePanel`` has it, plus the commands of the live view: the two processes of
    a camera run get pipes instead of files, and a status picture comes back on standard output.
    (``FakePanel`` itself would write files named ``-``, ``false`` and ``1`` for them.)"""

    def __init__(self) -> None:
        super().__init__({"/dev/media0": I350_CAMERA_MEDIA, "/dev/media1": I350_SCALER_MEDIA})
        self.events: list[str] = []
        self.sources: list[FakeSource] = []
        self.encoders: list[FakeEncoder] = []
        self.source_ignores_signal = False
        self.source_does_not_start = False
        self.encoder_overstays = ""
        self.picture: bytes = jpeg("made by gst-launch")

    @property
    def source(self) -> FakeSource:
        return self.sources[-1]

    @property
    def encoder(self) -> FakeEncoder:
        return self.encoders[-1]

    def _execute(self, argv: list[str]) -> subprocess.CompletedProcess[Any]:
        live = (
            argv[0] == "stdbuf"
            or argv[-1] == "--stream-to=-"
            or (argv[0] == "gst-launch-1.0" and "fdsink" in argv)
        )
        if not live:
            done = super()._execute(argv)
            if any(a.startswith("--set-ctrl=") for a in argv):
                self.events.append("sensor " + argv[-1].split("=", 1)[1])
            return done
        self.commands.append(list(argv))
        if argv[0] in self.missing:
            raise FileNotFoundError(argv[0])
        failed = argv[0] in self.failing
        return subprocess.CompletedProcess(argv, int(failed), b"" if failed else self.picture, b"")

    def popen(self, argv: list[str], **kwargs: Any) -> Any:
        if argv[-1] == "--stream-to=-":
            if self.source_does_not_start:
                self.commands.append(list(argv))
                raise OSError(errno.ENOMEM, "Cannot allocate memory")
            self._execute(argv)
            self.sources.append(FakeSource(self.events, self.source_ignores_signal))
            self.events.append("source started")
            return self.source
        if "fdsrc" in argv:
            self._execute(argv)
            (out_fd,) = kwargs["pass_fds"]
            assert f"fd={out_fd}" in argv
            self.encoders.append(FakeEncoder(self.events, out_fd, self.encoder_overstays))
            self.events.append("encoder started")
            return self.encoder
        return super().popen(argv, **kwargs)

    def sensor_commands(self) -> list[str]:
        return [c[-1].split("=", 1)[1] for c in self.commands if c[-1].startswith("--set-ctrl=")]


@pytest.fixture
def files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The files of the live view, under the test's own directory; nothing logged or looked up yet."""
    (tmp_path / "var").mkdir()
    (tmp_path / "run").mkdir()
    monkeypatch.setattr(capture, "LIVE_SECRET", str(tmp_path / "var" / "capture-live-secret"))
    monkeypatch.setattr(capture, "LIVE_STATE", str(tmp_path / "var" / "capture-live-state"))
    monkeypatch.setattr(capture, "LIVE_ANNOUNCE", 2.0)  # long enough to be seen in steps of 1 s
    monkeypatch.setattr(capture, "LIVE_NOTICE", str(tmp_path / "run" / "live"))
    monkeypatch.setattr(capture, "DISPLAY_STATE", str(tmp_path / "run" / "display-state"))
    monkeypatch.setattr(capture, "_live_said", set())
    monkeypatch.setattr(capture, "_stdbuf_found", [True])
    return tmp_path


@pytest.fixture
def said(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the service wrote to its journal."""
    lines: list[str] = []
    monkeypatch.setattr(capture, "log", lines.append)
    return lines


@pytest.fixture
def camera(files: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[LivePanel]:
    """An i350 whose camera run the test drives by hand."""
    fake = LivePanel()
    monkeypatch.setattr(capture, "_camera_found", [])
    monkeypatch.setattr(capture, "glob", SimpleNamespace(glob=fake.glob))
    monkeypatch.setattr(
        capture,
        "subprocess",
        SimpleNamespace(
            run=fake.run,
            Popen=fake.popen,
            DEVNULL=subprocess.DEVNULL,
            PIPE=subprocess.PIPE,
            TimeoutExpired=subprocess.TimeoutExpired,
            SubprocessError=subprocess.SubprocessError,
        ),
    )
    monkeypatch.setattr(capture, "_stream_state", lambda cam: "stream off")
    monkeypatch.setattr(capture, "LIVE_FRAME", FRAME)
    monkeypatch.setattr(capture, "CAM", str(files / "no-video0"))  # not this computer's webcam
    yield fake
    for process in (*fake.sources, *fake.encoders):  # a test that failed half way leaks nothing
        process.kill()


def state_file() -> dict[str, Any]:
    return dict(json.loads(Path(capture.LIVE_STATE).read_text(encoding="utf-8")))


def notice() -> str:
    """The first word of the file the panel's UI reads: what its bar has to show."""
    return Path(capture.LIVE_NOTICE).read_text(encoding="utf-8").split()[0]


# ---------- settings ----------
ANNOUNCE = capture.LIVE_ANNOUNCE  # as it ships; the ``files`` fixture has another
ON = {"CAPTURE_LIVE_VIEW": "1", "KIOSK_CAPTURE": "1", "CAPTURE_VIDEO": "1"}


def test_live_view_is_off_with_nothing_set() -> None:
    cfg = capture._live_config({})
    assert cfg["on"] is False
    assert cfg["why"] == "CAPTURE_LIVE_VIEW is not 1"


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"CAPTURE_LIVE_VIEW": "0"}, "CAPTURE_LIVE_VIEW is not 1"),
        ({"CAPTURE_LIVE_VIEW": "true"}, "CAPTURE_LIVE_VIEW is not 1"),
        ({"CAPTURE_LIVE_VIEW": ""}, "CAPTURE_LIVE_VIEW is not 1"),
        ({"KIOSK_CAPTURE": "0"}, "KIOSK_CAPTURE is not 1"),
        ({"CAPTURE_VIDEO": "0"}, "CAPTURE_VIDEO is not 1"),
        ({"ALLOW_CAMERA": "0"}, "the camera is locked (ALLOW_CAMERA=0)"),
        ({"ALLOW_CAMERA": " Off "}, "the camera is locked (ALLOW_CAMERA=0)"),
    ],
)
def test_live_view_needs_its_own_key_capture_video_and_an_unlocked_camera(
    change: dict[str, str], why: str
) -> None:
    assert capture._live_config(ON)["on"] is True
    cfg = capture._live_config({**ON, **change})
    assert (cfg["on"], cfg["why"]) == (False, why)


def test_the_service_as_the_tests_load_it_has_live_view_off() -> None:
    """The module read this process's environment, which sets none of the keys."""
    assert capture.LIVE is False
    assert "CAPTURE_LIVE_VIEW" not in os.environ


@pytest.mark.parametrize(
    ("key", "name", "given", "taken"),
    [
        ("max", "CAPTURE_LIVE_MAX_SECS", None, 600),
        ("max", "CAPTURE_LIVE_MAX_SECS", "", 600),
        ("max", "CAPTURE_LIVE_MAX_SECS", "soon", 600),
        ("max", "CAPTURE_LIVE_MAX_SECS", "1", 30),
        ("max", "CAPTURE_LIVE_MAX_SECS", "86400", 7200),
        ("max", "CAPTURE_LIVE_MAX_SECS", " 120 ", 120),
        ("quality", "CAPTURE_LIVE_QUALITY", None, 50),
        ("quality", "CAPTURE_LIVE_QUALITY", "5", 30),
        ("quality", "CAPTURE_LIVE_QUALITY", "100", 85),
        ("quality", "CAPTURE_LIVE_QUALITY", "7.5", 50),
        ("fps", "CAPTURE_LIVE_FPS", None, 10),
        ("fps", "CAPTURE_LIVE_FPS", "5", 5),
        ("fps", "CAPTURE_LIVE_FPS", "15", 15),
        ("fps", "CAPTURE_LIVE_FPS", "12", 10),  # a rate the sensor was never run at
        ("fps", "CAPTURE_LIVE_FPS", "60", 30),
        ("fps", "CAPTURE_LIVE_FPS", "1", 5),
        ("port", "CAPTURE_PORT", None, 10720),
        ("port", "CAPTURE_PORT", "10800", 10800),
    ],
)
def test_a_number_outside_its_range_is_clamped_and_rubbish_is_the_default(
    key: str, name: str, given: str | None, taken: int
) -> None:
    env = dict(ON) if given is None else {**ON, name: given}
    assert capture._live_config(env)[key] == taken


def test_the_web_ui_is_told_apart_because_it_has_no_camera_notice() -> None:
    assert capture._live_config(ON)["web"] is False
    assert capture._live_config({**ON, "KIOSK_MODE": " Web "})["web"] is True


# ---------- the secret ----------
def test_a_new_secret_is_256_random_bits_in_a_file_only_root_reads(files: Path) -> None:
    os.rmdir(files / "var")  # the directory is made too
    old_mask = os.umask(0)  # whatever the caller's mask
    try:
        secret = capture._new_secret()
    finally:
        os.umask(old_mask)
    path = Path(capture.LIVE_SECRET)
    assert len(secret) == 43
    assert capture._SECRET.fullmatch(secret)
    assert path.read_text(encoding="ascii") == secret + "\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert capture._live_secret() == secret
    assert capture._new_secret() != secret
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_a_leftover_temporary_file_with_a_wider_mode_is_never_reused(files: Path) -> None:
    leftover = Path(capture.LIVE_SECRET + ".tmp")
    leftover.write_text("someone else's\n", encoding="ascii")
    leftover.chmod(0o644)
    secret = capture._new_secret()
    assert not leftover.exists()
    assert stat.S_IMODE(Path(capture.LIVE_SECRET).stat().st_mode) == 0o600
    assert capture._live_secret() == secret


@pytest.mark.parametrize("content", ["x" * 31, "has space " * 5, "é" * 40])
def test_a_secret_file_that_is_not_a_secret_counts_as_none(files: Path, content: str) -> None:
    Path(capture.LIVE_SECRET).write_bytes(content.encode())
    assert capture._live_secret() == ""


def test_no_secret_file_is_no_secret(files: Path) -> None:
    assert capture._live_secret() == ""


def test_the_still_address_has_its_own_key_which_does_not_give_the_secret_away() -> None:
    key = capture._still_key(SECRET)
    assert key != SECRET
    assert key == capture._still_key(SECRET)
    assert key != capture._still_key(SECRET[:-1] + "A")
    assert len(key) == 43
    assert SECRET not in key
    assert capture._SECRET.fullmatch(key)


# ---------- memory and disk ----------
def test_the_services_memory_is_locked_as_it_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    import ctypes

    asked: list[int] = []
    libc = SimpleNamespace(mlockall=lambda flags: asked.append(flags) or 0)
    monkeypatch.setattr(ctypes, "CDLL", lambda name, use_errno: libc)
    assert capture._lock_memory() == ""
    assert asked == [1 | 2 | 4]  # MCL_CURRENT | MCL_FUTURE | MCL_ONFAULT


def test_memory_that_cannot_be_locked_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    import ctypes

    monkeypatch.setattr(
        ctypes, "CDLL", lambda name, use_errno: SimpleNamespace(mlockall=lambda _: -1)
    )
    monkeypatch.setattr(ctypes, "get_errno", lambda: errno.EPERM)
    assert capture._lock_memory() == os.strerror(errno.EPERM)

    def no_libc(name: Any, use_errno: bool) -> Any:
        raise OSError("no C library")

    monkeypatch.setattr(ctypes, "CDLL", no_libc)
    assert capture._lock_memory() == "no C library"


class _Files:
    """Stands in for ``open`` inside the service: the named paths are these texts, and what is
    written to a path is kept. Any other path is missing."""

    def __init__(self, texts: dict[str, str]) -> None:
        self.texts = texts
        self.written: dict[str, str] = {}
        self.refuse: set[str] = set()

    def __call__(self, path: str, mode: str = "r", **_: Any) -> Any:
        if path in self.refuse:
            raise PermissionError(errno.EACCES, "Permission denied", path)
        if "w" in mode:
            files = self

            class Out:
                def __enter__(self) -> Out:
                    return self

                def __exit__(self, *_: object) -> None:
                    return None

                def write(self, text: str) -> None:
                    files.written[path] = files.written.get(path, "") + text

            return Out()
        if path not in self.texts:
            raise FileNotFoundError(errno.ENOENT, "No such file", path)
        import io

        return io.StringIO(self.texts[path])


CGROUP = (
    "12:pids:/system.slice/x\n5:memory:/system.slice/ha-kiosk-capture.service\n1:name=systemd:/x\n"
)
SWAPPINESS = "/sys/fs/cgroup/memory/system.slice/ha-kiosk-capture.service/memory.swappiness"


def test_no_core_file_and_no_swapping_in_the_services_own_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import resource

    limits: list[tuple[int, tuple[int, int]]] = []
    monkeypatch.setattr(resource, "setrlimit", lambda what, limit: limits.append((what, limit)))
    fake = _Files({"/proc/self/cgroup": CGROUP})
    monkeypatch.setattr(capture, "open", fake, raising=False)
    capture._keep_off_disk()
    assert limits == [(resource.RLIMIT_CORE, (0, 0))]
    assert fake.written == {SWAPPINESS: "0\n"}


@pytest.mark.parametrize(
    "cgroup",
    [
        "5:memory:/user.slice/user-0.slice/session-3.scope\n",  # a root shell, not the service
        "0::/system.slice/ha-kiosk-capture.service\n",  # no memory controller of its own
        "",
    ],
)
def test_the_swappiness_of_anything_but_the_service_is_left_alone(
    monkeypatch: pytest.MonkeyPatch, cgroup: str
) -> None:
    fake = _Files({"/proc/self/cgroup": cgroup})
    monkeypatch.setattr(capture, "open", fake, raising=False)
    capture._keep_off_disk()
    assert fake.written == {}


def test_a_system_that_refuses_either_is_not_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import resource

    def refused(what: int, limit: tuple[int, int]) -> None:
        raise ValueError("not allowed")

    monkeypatch.setattr(resource, "setrlimit", refused)
    fake = _Files({"/proc/self/cgroup": CGROUP})
    fake.refuse.add(SWAPPINESS)
    monkeypatch.setattr(capture, "open", fake, raising=False)
    capture._keep_off_disk()
    fake.texts.clear()  # no /proc at all
    capture._keep_off_disk()
    assert fake.written == {}


# ---------- can this panel do it ----------
def test_an_i350_with_the_native_ui_can(camera: LivePanel) -> None:
    assert capture._live_support() == ("yes", "", True)
    assert camera.commands == I350_LOOKUP


def test_the_web_ui_cannot_and_nothing_is_run_to_find_that_out(camera: LivePanel) -> None:
    assert capture._live_support(web=True) == ("no", "the web UI has no camera notice", True)
    assert camera.commands == []


def test_a_panel_with_no_camera_device_cannot_and_nothing_is_run_or_remembered(
    camera: LivePanel,
) -> None:
    camera.media = {}
    assert capture._live_support() == ("no", "no media device", False)
    assert camera.commands == []
    assert capture._camera_found == []  # a media device that shows up later is still found


def test_a_camera_that_could_not_be_read_is_undecided(camera: LivePanel) -> None:
    camera.failing.add("media-ctl")
    assert capture._live_support() == ("unknown", "the camera could not be read", False)
    camera.failing.clear()
    assert capture._live_support() == ("yes", "", True)


@pytest.mark.parametrize(
    "listing",
    [
        I350_SCALER_MEDIA,  # no sensor behind it
        I350_CAMERA_MEDIA.replace("SBGGR8_1X8", "SGRBG10_1X10"),  # a layout the debayer cannot take
    ],
)
def test_a_media_device_without_a_usable_camera_cannot(camera: LivePanel, listing: str) -> None:
    camera.media = {"/dev/media0": listing}
    assert capture._live_support() == ("no", "no media-controller camera", True)


def test_a_sensor_whose_frame_rate_cannot_be_set_cannot(camera: LivePanel) -> None:
    camera.controls = "\n".join(
        line for line in camera.controls.splitlines() if "frame_frequency" not in line
    )
    assert capture._live_support() == ("no", "no media-controller camera", True)


# ---------- is the notice visible ----------
@pytest.fixture
def screen(files: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Set what the display service and the backlight report (an i350: raw values up to 1023)."""
    backlight = files / "backlight"
    backlight.mkdir()
    common = capture._common()
    highest = common.backlight_max
    monkeypatch.setattr(common, "BACKLIGHT_DIR", str(backlight))
    monkeypatch.setattr(common, "backlight_max", lambda: highest(str(backlight)))
    (backlight / "max_brightness").write_text("1023\n")

    def set_screen(state: str | None, power: str | None = "0", raw: str | None = "682") -> None:
        for path, text in (
            (Path(capture.DISPLAY_STATE), state),
            (backlight / "bl_power", power),
            (backlight / "brightness", raw),
        ):
            if text is None:
                path.unlink(missing_ok=True)
            else:
                path.write_text(text + "\n")

    return set_screen


def test_an_awake_screen_with_the_backlight_up_shows_the_notice(
    screen: Callable[..., None],
) -> None:
    screen("awake")
    assert capture._screen_dark() == ""
    screen("awake", raw="341")  # level 5 of 15
    assert capture._screen_dark() == ""


@pytest.mark.parametrize("state", ["asleep", "dimmed", None])
def test_a_screen_the_display_service_does_not_call_awake_is_dark(
    screen: Callable[..., None], state: str | None
) -> None:
    screen(state)
    assert capture._screen_dark() == "screen"


@pytest.mark.parametrize(
    ("power", "raw"),
    [("4", "682"), ("0", "0"), (None, "682"), ("0", None), ("on", "682"), ("0", "bright")],
)
def test_a_backlight_that_is_off_or_cannot_be_read_is_dark(
    screen: Callable[..., None], power: str | None, raw: str | None
) -> None:
    screen("awake", power, raw)
    assert capture._screen_dark() == "screen"


@pytest.mark.parametrize("raw", ["68", "273"])  # levels 1 and 4: Home Assistant can set them
def test_a_backlight_turned_down_too_far_does_not_count_as_showing_it(
    screen: Callable[..., None], raw: str
) -> None:
    screen("awake", raw=raw)
    assert capture._screen_dark() == "dim"


# ---------- small parts of the pipeline ----------
def test_the_kernels_stream_state_is_read_for_the_cameras_own_node(
    files: Path, monkeypatch: pytest.MonkeyPatch, said: list[str]
) -> None:
    fake = _Files({"/sys/class/video4linux/video0/stream": "stream on\n"})
    monkeypatch.setattr(capture, "open", fake, raising=False)
    cam = {"video": "/dev/video0"}
    assert capture._stream_state(cam) == "stream on"
    assert said == []
    fake.texts.clear()
    assert capture._stream_state(cam) == ""
    assert capture._stream_state(cam) == ""
    assert len(said) == 1  # said once: "checked" and "could not check" differ in the journal
    assert "cannot be read" in said[0]


def _parts(*chunks: bytes) -> list[bytes]:
    left = list(chunks)
    return list(capture._jpeg_parts(lambda n: left.pop(0) if left else b""))


def _part(picture: bytes) -> bytes:
    return b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(picture) + (
        picture + b"\r\n"
    )


def test_whole_jpegs_come_out_of_the_encoders_multipart_stream() -> None:
    one, two = jpeg("one"), jpeg("two" * 50)
    stream = _part(one) + _part(two)
    assert _parts(stream) == [one, two]  # two parts in one read
    assert _parts(*(stream[i : i + 7] for i in range(0, len(stream), 7))) == [one, two]
    assert _parts(_part(one), _part(two)[:-40]) == [one]  # the stream ended inside a picture
    assert _parts() == []


def test_a_stream_that_is_not_multipart_ends_instead_of_filling_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(capture, "LIVE_FRAME", 1000)
    reads: list[int] = []

    def garbage(n: int) -> bytes:
        reads.append(n)
        return b"\0" * 1000

    assert list(capture._jpeg_parts(garbage)) == []
    assert len(reads) == 6  # stopped once more than four frames' worth had no part in it


LIMITS = {"g_min": 16, "g_max": 248, "e_min": 40, "e_max": 10240}


@pytest.mark.parametrize(
    ("gain", "exposure", "level", "new"),
    [
        (32, 10240, 105, None),  # on target
        (32, 10240, 85, None),  # close enough, both ways
        (32, 10240, 130, None),
        (32, 10240, 10, (64, 10240)),  # dark: one stop of gain at a time
        (128, 10240, 10, (248, 10240)),  # up to the sensor's most
        (248, 10240, 10, None),  # nothing left to raise: exposure never goes past its default
        (32, 10240, 250, (16, 10240)),  # bright: gain down first
        (16, 10240, 250, (16, 5120)),  # then a shorter exposure
        (16, 50, 250, (16, 40)),  # not below the sensor's least
        (16, 40, 250, None),
        (16, 5120, 10, (16, 10240)),  # back up: exposure first
        (16, 10240, 10, (32, 10240)),  # and only then gain
        (32, 10240, 0, (64, 10240)),  # an all-black frame is no division by zero
    ],
)
def test_the_exposure_loop_moves_gain_first_and_exposure_only_when_it_must(
    gain: int, exposure: int, level: float, new: tuple[int, int] | None
) -> None:
    assert capture._live_exposure(gain, exposure, level, LIMITS) == new


def test_a_dark_room_is_lifted_and_a_lit_one_is_left_alone() -> None:
    assert [capture._dark_curve(level) for level in (105, 85)] == [1.0, 1.0]
    assert capture._dark_curve(80) >= 0.95  # no jump where it begins
    assert 0.55 < capture._dark_curve(40) < 0.7
    assert capture._dark_curve(20) == capture._dark_curve(0) == capture.LIVE_CURVE_MIN
    table = capture._curve_table(capture.LIVE_CURVE_MIN)
    assert list(table) == sorted(table)
    assert (table[0], table[3], table[255]) == (0, 0, 255)
    assert 55 < table[13] < 75  # the middle of a living room at night, which was 13


def test_the_picture_does_not_flicker_between_two_curves(run: Callable[..., Run]) -> None:
    pipe = run().pipe
    view = memoryview(bytearray(b"\x0d" * 8))
    pipe.level = 40.0
    assert pipe._tone(view) is view  # the gain can still go up
    pipe.gain = 248
    lifted = pipe._tone(view)
    assert lifted[0] > 13
    curve, pipe.level = pipe.curve, 44.0
    assert pipe._tone(view) == lifted and pipe.curve == curve
    pipe.level = 100.0
    assert pipe._tone(view) is view
    pipe.level = 20.0
    assert pipe._tone(view)[0] > lifted[0]
    pipe.gain = 200  # somebody switched the light on
    assert pipe._tone(view) is view


def test_the_live_view_balances_the_light_with_the_exposure_and_the_next_one_begins_there(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    camera.controls = I350_SENSOR_CONTROLS
    frame = seen_with(OWN, LAMP)
    white = capture._white_next(OWN, frame)
    text = "red_balance={},gamma={},blue_balance={}".format
    pipe = run(gain=32).pipe
    pipe.start()
    assert camera.sensor_commands()[-1].endswith(text(*OWN))
    pipe.level = 30.0
    assert pipe._expose(frame) is True
    assert camera.sensor_commands()[-1] == f"gain=64,{text(*white)}"
    pipe.level = 105.0
    assert pipe._expose(seen_with(white, LAMP)) is False
    assert pipe.steady
    count = len(camera.commands)
    pipe.n["read"] = 11
    pipe._expose(frame)  # another light: looked at once in ten frames only
    assert len(camera.commands) == count
    pipe.n["read"] = 20
    pipe._expose(frame)
    assert len(camera.commands) == count + 1
    kept = pipe.white
    pipe.stop()
    assert camera.sensor_commands()[-1].endswith(text(*OWN))
    again = run().pipe
    again.start()
    assert camera.sensor_commands()[-1].endswith(text(*kept))


def test_a_recording_in_a_dark_room_is_lifted_with_one_curve(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    dark = b"\x0d" * FRAME + b"\x20" * FRAME
    raw.write_bytes(dark)
    capture._brighten_file(str(raw), FRAME, 100)  # not at the sensor's limit
    assert raw.read_bytes() == dark
    capture._brighten_file(str(raw), FRAME, 248)
    table = capture._curve_table(capture.LIVE_CURVE_MIN)
    assert raw.read_bytes() == dark.translate(table)
    raw.write_bytes(b"\x69" * FRAME)
    capture._brighten_file(str(raw), FRAME, 248)
    assert raw.read_bytes() == b"\x69" * FRAME
    capture._brighten_file(str(tmp_path / "none"), FRAME, 248)


def test_a_sensor_without_an_exposure_control_moves_gain_only() -> None:
    lim = {**LIMITS, "e_min": 1, "e_max": 1}
    assert capture._live_exposure(32, 1, 10, lim) == (64, 1)
    assert capture._live_exposure(32, 1, 250, lim) == (16, 1)
    assert capture._live_exposure(16, 1, 250, lim) is None


def test_stdbuf_is_used_only_when_it_really_runs(
    camera: LivePanel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The binary without its library is no use: it is run once and must succeed."""
    found = {"stdbuf": "/usr/bin/stdbuf"}
    monkeypatch.setattr(capture, "shutil", SimpleNamespace(which=lambda name: found.get(name)))
    monkeypatch.setattr(capture, "_stdbuf_found", [])
    assert capture._stdbuf() is True
    assert capture._stdbuf() is True
    assert camera.commands == [["stdbuf", "-o0", "true"]]  # looked up once

    for broken in ("failing", "missing"):
        monkeypatch.setattr(capture, "_stdbuf_found", [])
        getattr(camera, broken).add("stdbuf")
        assert capture._stdbuf() is False
        getattr(camera, broken).clear()

    found.clear()
    camera.commands.clear()
    monkeypatch.setattr(capture, "_stdbuf_found", [])
    assert capture._stdbuf() is False
    assert camera.commands == []


def test_a_status_picture_is_made_by_gstreamer_without_a_file(camera: LivePanel) -> None:
    assert capture._notice_jpeg("Live view is on") == camera.picture
    assert camera.commands == [
        [
            "gst-launch-1.0",
            "-q",
            "videotestsrc",
            "num-buffers=1",
            "pattern=black",
            "!",
            "video/x-raw,width=640,height=360",
            "!",
            "textoverlay",
            "text=Live view is on",  # the whole text is one argument: no shell, no quotes
            "valignment=center",
            "halignment=center",
            "font-desc=Sans 22",
            "!",
            "jpegenc",
            "quality=60",
            "!",
            "fdsink",
            "fd=1",
        ]
    ]


def test_a_status_picture_that_is_no_jpeg_is_not_used(camera: LivePanel) -> None:
    camera.picture = b"WARNING: erroneous pipeline"
    assert capture._notice_jpeg("x") is None
    camera.picture = jpeg("fine")
    camera.failing.add("gst-launch-1.0")
    assert capture._notice_jpeg("x") is None
    camera.failing.clear()
    camera.missing.add("gst-launch-1.0")
    assert capture._notice_jpeg("x") is None


def test_the_blank_picture_used_until_then_is_a_jpeg() -> None:
    assert capture._BLANK_JPEG[:2] == b"\xff\xd8"
    assert capture._BLANK_JPEG[-2:] == b"\xff\xd9"


# ---------- LivePipe: one camera run ----------
class Run:
    """One ``LivePipe`` on the fake i350 and what came out of it."""

    def __init__(self, camera: LivePanel, limit: float = 60.0, **kwargs: Any) -> None:
        self.camera = camera
        self.pictures: list[bytes] = []
        self.arrived = threading.Semaphore(0)
        self.go = True
        self.pipe = capture.LivePipe(
            capture._camera(),
            kwargs.pop("fps", 10),
            kwargs.pop("quality", 50),
            kwargs.pop("gain", None),
            kwargs.pop("exposure", None),
            limit,
            self._picture,
            lambda: self.go,
            **kwargs,
        )
        camera.commands.clear()

    def _picture(self, pipe: Any, picture: bytes) -> None:
        assert pipe is self.pipe
        self.pictures.append(picture)
        self.arrived.release()

    def forwarded(self, level: int = 105) -> bytes:
        """Give the camera one frame and take it from the encoder's input."""
        self.camera.source.frame(level)
        return self.camera.encoder.take()

    def picture(self, picture: bytes) -> None:
        self.camera.encoder.emit(picture)
        assert self.arrived.acquire(timeout=5)


@pytest.fixture
def run(camera: LivePanel) -> Iterator[Callable[..., Run]]:
    made: list[Run] = []

    def make(**kwargs: Any) -> Run:
        made.append(Run(camera, **kwargs))
        return made[-1]

    before = set(threading.enumerate())
    yield make
    for one in made:
        one.pipe.stop()
    threads_joined(before)


def test_an_older_panels_input_is_not_selected_by_the_command_that_writes_the_frames(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    """v4l2-ctl answers --set-input on its standard output: before the first frame, that line shifts
    all of them, and the panel makes purple pictures."""
    r = run()
    r.pipe.cam = {**r.pipe.cam, "imx6": True}
    r.pipe.start()
    select = ["v4l2-ctl", "-d", r.pipe.cam["video"], "--set-input=1"]
    (stream,) = [c for c in camera.commands if c[-1] == "--stream-to=-"]
    assert camera.commands.index(select) < camera.commands.index(stream)
    assert not any("input" in word for word in stream)


def test_a_camera_run_starts_the_encoder_first_and_the_camera_last(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run(limit=60.0, gain=64, exposure=5120)
    r.pipe.start()
    out_fd = int(camera.commands[3][-2].split("=")[1])
    assert camera.commands == [
        I350_PADS,
        [*SENSOR, "--set-ctrl=frame_frequency=10,gain=64"],
        [*SENSOR, "--set-ctrl=exposure=5120"],
        [
            "gst-launch-1.0",
            "-q",
            "fdsrc",
            "fd=0",
            f"blocksize={FRAME}",
            "!",
            "video/x-bayer,format=bggr,width=1280,height=720,framerate=10/1",
            "!",
            "bayer2yuv",
            "downsample=1",
            "!",
            "jpegenc",
            "quality=50",
            "!",
            "multipartmux",
            "boundary=frame",
            "!",
            "fdsink",
            f"fd={out_fd}",
            "sync=false",
        ],
        [
            "stdbuf",
            "-o0",
            "v4l2-ctl",
            "-d",
            "/dev/video0",
            "--set-fmt-video=width=1280,height=720,pixelformat=BA81",
            "--stream-mmap",
            "--stream-count=652",  # (60 + 5) s at 10 a second, and the two frames that are skipped
            "--stream-to=-",
        ],
    ]
    assert camera.events[-2:] == ["encoder started", "source started"]
    assert r.pipe.alive()


def test_the_real_frame_is_the_sensors_1280_by_720() -> None:
    assert capture.LIVE_FRAME == 1280 * 720
    assert "blocksize=921600" in capture._live_encode_cmd(10, 50, 9)


def test_without_stdbuf_the_camera_is_started_directly(
    camera: LivePanel, run: Callable[..., Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capture, "_stdbuf_found", [False])
    r = run()
    r.pipe.start()
    assert camera.commands[-1][:3] == ["v4l2-ctl", "-d", "/dev/video0"]


def test_the_camera_itself_counts_the_time_limit_once_more(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    """A frozen service cannot stop anything: v4l2-ctl ends the stream after this many frames."""
    r = run(limit=12.5, fps=15)
    r.pipe.start()
    assert "--stream-count=264" in camera.commands[-1]  # int(17.5 * 15) + 2


def test_a_timer_signals_the_camera_soon_after_the_limit(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run(limit=30.0)
    r.pipe.start()
    assert r.pipe.backstop.interval == 35.0
    assert r.pipe.backstop.is_alive()
    r.pipe.backstop.function()
    assert camera.events[-1] == "source signalled"
    assert r.pipe.stop() is True
    assert not r.pipe.backstop.is_alive()


@pytest.mark.parametrize("name", ["LivePipe", "LiveVideoPipe"])
def test_signalling_the_camera_waits_for_no_lock(camera: LivePanel, name: str) -> None:
    """The timer and a Stop must get through whatever another thread holds: every lock of a pipe
    is taken here. The second kind has the microphone, which stops first."""
    pipe = getattr(capture, name)(capture._camera(), 10, 50, None, None, 60.0, None, None)
    done: list[str] = []
    pipe.src = SimpleNamespace(terminate=lambda: done.append("camera"), poll=lambda: None)
    if name == "LiveVideoPipe":
        pipe.mic = SimpleNamespace(over=SimpleNamespace(set=lambda: done.append("microphone")))
    for value in list(vars(pipe).values()):
        if hasattr(value, "acquire"):
            assert value.acquire(blocking=False)
    asking = threading.Thread(target=pipe.request_stop, daemon=True)
    asking.start()
    asking.join(2)
    assert not asking.is_alive()
    assert done == ["microphone", "camera"][name == "LivePipe" :]


def test_whole_frames_reach_the_encoder_and_the_first_two_do_not(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    """The sensor's first two frames after a start are black."""
    r = run()
    r.pipe.start()
    camera.source.frame(0)
    camera.source.frame(0)
    camera.source.write(bytes([105]) * 1000)  # a frame arrives in several reads
    assert camera.encoder.input_waiting() is False
    camera.source.write(bytes([105]) * (FRAME - 1000))
    assert camera.encoder.take() == bytes([105]) * FRAME
    assert r.forwarded(90) == bytes([90]) * FRAME
    assert r.pipe.n["read"] == 4
    assert r.pipe.n["sent"] >= 1


def test_a_frame_is_dropped_while_the_encoder_still_holds_the_one_before(
    camera: LivePanel, run: Callable[..., Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked of the pipe itself (FIONREAD), which answers differently on a Mac: the answer is
    given here."""
    answers = iter([True, False, False, True])
    monkeypatch.setattr(capture, "_pipe_empty", lambda fd: next(answers))
    r = run()
    r.pipe.start()
    for level in (0, 0, 101, 102, 103):
        camera.source.frame(level)
    assert r.forwarded(104) == bytes([101]) * FRAME  # taken first: the one that was sent
    assert camera.encoder.take() == bytes([104]) * FRAME
    r.pipe.stop()  # the relay counts a frame after its write returned: wait for it
    assert r.pipe.n["dropped"] == 2
    assert r.pipe.n["sent"] == 2


def test_whether_the_encoder_took_a_frame_is_read_from_the_pipe() -> None:
    read_end, write_end = os.pipe()
    try:
        assert capture._pipe_empty(read_end) is True
        os.write(write_end, b"frame")
        assert capture._pipe_empty(read_end) is False
        os.read(read_end, 5)
        assert capture._pipe_empty(read_end) is True
    finally:
        os.close(read_end)
        os.close(write_end)


def test_a_frame_goes_out_whole_even_when_the_pipe_takes_it_in_pieces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    taken: list[bytes] = []

    def write(fd: int, data: Any) -> int:
        taken.append(bytes(data[:3]))
        return len(taken[-1])

    monkeypatch.setattr(capture.os, "write", write)
    capture._write_all(7, memoryview(b"12345678"))
    assert taken == [b"123", b"456", b"78"]


def test_pictures_from_the_encoder_are_handed_on_one_by_one(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run()
    r.pipe.start()
    r.picture(jpeg("first"))
    r.picture(jpeg("second"))
    assert r.pictures == [jpeg("first"), jpeg("second")]
    assert r.pipe.n["jpegs"] == 2


def test_the_end_of_the_stream_inside_a_frame_discards_it_and_closes_both_ends(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run()
    r.pipe.start()
    camera.source.frame(0)
    camera.source.frame(0)
    assert r.forwarded() == bytes([105]) * FRAME
    camera.source.write(bytes([105]) * 100)
    camera.source.end()
    r.pipe.relay_thread.join(5)
    assert camera.encoder.take() == b""  # the part was not forwarded, and the input was closed
    assert r.pipe.src.stdout.closed
    assert r.pipe.gst.stdin.closed
    assert not r.pipe.alive()


def test_an_encoder_that_went_away_stops_the_camera(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run()
    r.pipe.start()
    camera.source.frame(0)
    camera.source.frame(0)
    camera.encoder.kill()
    camera.source.frame()
    r.pipe.relay_thread.join(5)
    assert not r.pipe.relay_thread.is_alive()
    assert "source signalled" in camera.events
    assert r.pipe.stop_asked.is_set()


def test_a_dark_room_raises_the_gain_and_waits_three_frames_after_each_change(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run()
    r.pipe.start()
    camera.commands.clear()
    camera.source.frame(0)
    camera.source.frame(0)
    changes = []
    for _ in range(9):  # frames 3 to 11
        r.forwarded(10)
        changes.append(camera.sensor_commands())
        camera.commands.clear()
    assert changes == [[], [], ["gain=64"], [], [], ["gain=128"], [], [], ["gain=248"]]
    assert (r.pipe.gain, r.pipe.exposure) == (248, 10240)
    assert r.pipe.n["changes"] == 3
    assert round(r.pipe.level) == 10


def test_a_bright_room_lowers_the_gain_and_then_shortens_the_exposure(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run()
    r.pipe.start()
    r.pipe.level = 250.0
    assert r.pipe._expose() is True
    assert r.pipe._expose() is True
    assert camera.sensor_commands()[-2:] == ["gain=16", "exposure=5120"]
    r.pipe.gain, r.pipe.exposure = 20, 10240
    assert r.pipe._expose() is True
    assert camera.sensor_commands()[-1] == "gain=16,exposure=6400"  # both in one call
    r.pipe.level = 105.0
    assert r.pipe._expose() is False


def test_a_sensor_that_refuses_a_change_keeps_the_values_it_has(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run()
    r.pipe.start()
    r.pipe.level = 10.0
    camera.failing_args.add("--set-ctrl=gain=64")
    assert r.pipe._expose() is True  # asked: the frames are still left to settle
    assert (r.pipe.gain, r.pipe.exposure) == (32, 10240)
    assert r.pipe.n["changes"] == 0
    camera.failing_args.clear()
    camera.missing.add("v4l2-ctl")
    assert r.pipe._expose() is True
    assert r.pipe.gain == 32
    camera.missing.clear()


def test_a_frame_that_arrives_after_a_stop_was_asked_for_goes_nowhere(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run()
    r.pipe.start()
    camera.source.frame(0)
    camera.source.frame(0)
    r.forwarded(10)
    camera.commands.clear()
    r.pipe.stop_asked.set()  # as Stop sets it, the moment before the signal reaches the camera
    camera.source.frame(10)  # one: the relay leaves after it, and a second would meet a closed pipe
    r.pipe.relay_thread.join(5)
    assert camera.encoder.take() == b""
    assert camera.sensor_commands() == []  # and the sensor is not touched for it


def test_the_limits_of_the_exposure_loop_come_from_the_sensor(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    pipe = run().pipe
    assert pipe.lim == {"g_min": 16, "g_max": 248, "e_min": 40, "e_max": 10240}
    assert (pipe.gain, pipe.exposure) == (32, 10240)
    assert (run(gain=999, exposure=20000).pipe.gain, run(gain=1, exposure=1).pipe.exposure) == (
        248,
        40,
    )


def test_a_sensor_with_neither_control_is_left_as_it_is(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    cam = capture._camera()
    for name in ("gain", "exposure"):
        del cam["ctrls"][name]
    r = run()
    assert r.pipe.lim == {"g_min": 32, "g_max": 32, "e_min": 1, "e_max": 1}
    r.pipe.start()
    r.pipe.level = 10.0
    assert r.pipe._expose() is False
    assert r.pipe.stop() is True
    assert all("exposure" not in text for text in camera.sensor_commands())


def test_a_stop_signals_the_camera_first_and_lets_the_encoder_end_by_itself(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run(exposure=5120)
    r.pipe.start()
    camera.source.frame(0)
    camera.source.frame(0)
    r.forwarded()
    r.picture(jpeg("room"))
    assert camera.encoder.input_waiting() is False  # open: the stream has not ended
    del camera.events[:]
    assert r.pipe.stop() is True
    assert camera.events == [
        "source signalled",
        "encoder ended by itself",  # its input was closed only after the camera's end of stream
        "sensor exposure=10240",  # exposure first: the defaults below do not include it
        "sensor frame_frequency=30,gain=32",
    ]
    assert not r.pipe.relay_thread.is_alive()
    assert not r.pipe.reader_thread.is_alive()
    assert not r.pipe.backstop.is_alive()
    assert not r.pipe.alive()
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(r.pipe.out_r)


def test_a_second_stop_does_nothing_and_answers_the_same(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run()
    r.pipe.start()
    assert r.pipe.stop() is True
    del camera.events[:]
    camera.commands.clear()
    assert r.pipe.stop() is True
    assert (camera.events, camera.commands) == ([], [])


def test_a_camera_that_ignores_the_signal_is_killed(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    camera.source_ignores_signal = True
    r = run()
    r.pipe.start()
    del camera.events[:]
    assert r.pipe.stop() is True
    assert camera.events[:2] == ["source signalled", "source killed"]
    assert "encoder signalled" not in camera.events


@pytest.mark.parametrize(
    ("overstays", "ending"),
    [
        ("until signalled", ["encoder signalled"]),
        ("for ever", ["encoder signalled", "encoder killed"]),
    ],
)
def test_an_encoder_that_overstays_is_terminated_and_then_killed(
    camera: LivePanel, run: Callable[..., Run], overstays: str, ending: list[str]
) -> None:
    camera.encoder_overstays = overstays
    r = run()
    r.pipe.start()
    del camera.events[:]
    assert r.pipe.stop() is True
    assert camera.events[:-1] == ["source signalled", *ending]
    assert camera.events[-1] == "sensor frame_frequency=30,gain=32"


class _Impatient:
    """A thread whose first join gives up at once, as a real one does after its time-out."""

    def __init__(self, thread: threading.Thread) -> None:
        self.thread = thread
        self.joins: list[float | None] = []

    def join(self, timeout: float | None = None) -> None:
        self.joins.append(timeout)
        if len(self.joins) > 1:
            self.thread.join(5)

    def is_alive(self) -> bool:
        return self.thread.is_alive()


def test_a_relay_stuck_in_a_write_is_freed_by_ending_the_encoder_not_by_closing_its_pipe(
    camera: LivePanel, run: Callable[..., Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the relay closes the pipe ends it writes to: closed under it, their numbers could go
    to a viewer's connection, and the rest of a camera frame with them."""
    r = run()
    r.pipe.start()
    encoder, writing = camera.encoder, threading.Event()

    def stuck(fd: int, view: Any) -> None:
        writing.set()
        assert encoder.gone.wait(5)
        raise BrokenPipeError(errno.EPIPE, "Broken pipe")

    monkeypatch.setattr(capture, "_write_all", stuck)
    for _ in range(3):
        camera.source.frame()
    assert writing.wait(5)
    del camera.events[:]
    relay = r.pipe.relay_thread
    r.pipe.relay_thread = _Impatient(relay)
    assert not r.pipe.gst.stdin.closed
    assert r.pipe.stop() is True
    assert r.pipe.relay_thread.joins == [3, 6]  # the second wait outlasts a sensor call (5 s)
    assert camera.events[:2] == ["source signalled", "encoder signalled"]
    assert not relay.is_alive()
    assert r.pipe.gst.stdin.closed  # by the relay, on its way out


def test_a_start_that_is_called_off_never_starts_the_camera(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    """Asked once more right before the camera: Stop may have been pressed during the set-up."""
    r = run()
    r.go = False
    with pytest.raises(capture._LiveCancelled):
        r.pipe.start()
    assert camera.sources == []
    assert camera.events == [
        "sensor frame_frequency=10,gain=32",
        "sensor exposure=10240",
        "encoder started",
        "encoder ended by itself",
        "sensor frame_frequency=30,gain=32",
    ]
    assert r.pipe.gst.stdin.closed
    assert r.pipe.out_r is None
    assert r.pipe.stopped is True


def test_a_stop_asked_for_during_the_set_up_never_starts_the_camera(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run()
    r.pipe.request_stop()  # nothing to signal yet; it must not raise
    with pytest.raises(capture._LiveCancelled):
        r.pipe.start()
    assert camera.sources == []


def test_a_stop_that_arrives_while_the_camera_is_being_started_still_reaches_it(
    camera: LivePanel, run: Callable[..., Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    r = run()
    real = camera.popen

    def popen(argv: list[str], **kwargs: Any) -> Any:
        process = real(argv, **kwargs)
        if argv[-1] == "--stream-to=-":
            r.pipe.stop_asked.set()  # Stop, between the two halves of request_stop()
            r.pipe.signalled = True
        return process

    monkeypatch.setattr(capture.subprocess, "Popen", popen)
    r.pipe.start()
    assert camera.events[-1] == "source signalled"


@pytest.fixture
def pipes(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int]]:
    """The two ends of every pipe that is opened, the encoder's first."""
    opened: list[tuple[int, int]] = []
    real = os.pipe

    def pipe() -> tuple[int, int]:
        opened.append(real())
        return opened[-1]

    monkeypatch.setattr(os, "pipe", pipe)
    return opened


def _closed(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError:
        return True
    return False


def test_a_camera_that_does_not_start_leaves_nothing_behind(
    camera: LivePanel, run: Callable[..., Run], pipes: list[tuple[int, int]]
) -> None:
    camera.source_does_not_start = True
    r = run(exposure=5120)
    with pytest.raises(OSError, match="Cannot allocate memory"):
        r.pipe.start()
    assert camera.events[-3:] == [
        "encoder ended by itself",
        "sensor exposure=10240",
        "sensor frame_frequency=30,gain=32",
    ]
    assert r.pipe.gst.stdin.closed
    assert r.pipe.out_r is None
    assert _closed(pipes[0][0])  # else every failed start would keep one more open
    assert r.pipe.backstop is None
    assert not r.pipe.alive()


@pytest.mark.parametrize("missing", ["reader", "relay"])
def test_a_thread_that_cannot_be_started_leaves_no_encoder_and_no_pipe_behind(
    camera: LivePanel,
    run: Callable[..., Run],
    said: list[str],
    monkeypatch: pytest.MonkeyPatch,
    missing: str,
    pipes: list[tuple[int, int]],
) -> None:
    real = threading.Thread.start

    def start(thread: threading.Thread) -> None:
        if getattr(getattr(thread, "_target", None), "__name__", "") == f"_{missing}":
            raise RuntimeError("can't start new thread")
        real(thread)

    monkeypatch.setattr(threading.Thread, "start", start)
    r = run()
    with pytest.raises(RuntimeError, match="can't start new thread"):
        r.pipe.start()
    assert "source signalled" in camera.events
    assert "encoder ended by itself" in camera.events
    assert r.pipe.gst.stdin.closed
    assert r.pipe.src.stdout.closed
    assert r.pipe.relay_thread is None
    assert (r.pipe.reader_thread is None) == (missing == "reader")
    assert _closed(pipes[0][0])
    assert not [line for line in said if "live view: stop:" in line]
    assert camera.events[-1] == "sensor frame_frequency=30,gain=32"


def test_pads_that_refuse_the_format_start_nothing(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run()
    camera.failing.add("media-ctl")
    with pytest.raises(RuntimeError, match="camera setup failed"):
        r.pipe.start()
    assert camera.sources == []
    assert camera.encoders == []
    r.pipe.kill_source()  # nothing to kill; it must not raise


def test_a_stop_reports_a_camera_the_kernel_still_calls_on(
    camera: LivePanel, run: Callable[..., Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    naps: list[float] = []
    monkeypatch.setattr(
        capture, "time", SimpleNamespace(sleep=naps.append, monotonic=time.monotonic)
    )
    states = iter(["stream on"] * 3 + ["stream off"])
    monkeypatch.setattr(capture, "_stream_state", lambda cam: next(states))
    r = run()
    r.pipe.start()
    assert r.pipe.stop() is True  # it took a moment
    assert naps == [0.05] * 3

    monkeypatch.setattr(capture, "_stream_state", lambda cam: "stream on")
    del naps[:]
    stuck = run()
    stuck.pipe.start()
    assert stuck.pipe.stop() is False
    assert naps == [0.05] * 20  # asked for a second
    assert stuck.pipe.stop() is False


def test_a_camera_that_still_streams_can_be_killed_again(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    camera.source_ignores_signal = True
    r = run()
    r.pipe.start()
    r.pipe.request_stop()
    r.pipe.request_stop()
    assert camera.events.count("source signalled") == 1  # signalled once
    r.pipe.kill_source()
    assert camera.events[-1] == "source killed"
    r.pipe.kill_source()
    assert camera.events.count("source killed") == 1


def test_signals_to_a_camera_that_is_already_gone_are_not_errors(
    camera: LivePanel, run: Callable[..., Run]
) -> None:
    r = run()
    r.pipe.start()

    def gone() -> None:
        raise ProcessLookupError(errno.ESRCH, "No such process")

    r.pipe.src.terminate = gone
    r.pipe.request_stop()
    r.pipe.src.kill, kill = gone, r.pipe.src.kill
    r.pipe.kill_source()
    r.pipe.src.kill = kill
    camera.source.end()


def test_a_failure_inside_a_stop_still_restores_the_sensor(
    camera: LivePanel, run: Callable[..., Run], said: list[str]
) -> None:
    r = run(exposure=5120)
    r.pipe.start()
    wait = r.pipe.gst.wait

    def broken(timeout: float | None = None) -> int:
        wait(timeout)
        raise RuntimeError("wait failed")

    r.pipe.gst.wait = broken
    assert r.pipe.stop() is True
    assert camera.events[-2:] == ["sensor exposure=10240", "sensor frame_frequency=30,gain=32"]
    assert said[-1] == "live view: stop: wait failed"
    r.pipe.reader_thread.join(5)


def test_a_sensor_that_cannot_be_restored_is_said_and_the_stop_still_answers(
    camera: LivePanel, run: Callable[..., Run], said: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    r = run()
    r.pipe.start()

    def broken() -> None:
        raise RuntimeError("no sensor")

    monkeypatch.setattr(capture, "_v4l2_restore", broken)
    assert r.pipe.stop() is True
    assert said[-1] == "live view: restore failed: no sensor"


def test_a_pipe_end_that_fails_to_close_is_not_an_error() -> None:
    def refuse() -> None:
        raise OSError(errno.EIO, "Input/output error")

    capture._shut(SimpleNamespace(close=refuse))
    capture._shut(None)


def test_a_reader_whose_pipe_fails_closes_it(
    camera: LivePanel, run: Callable[..., Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    r = run()
    read_end, write_end = os.pipe()
    r.pipe.out_r = read_end
    os.close(write_end)

    def failing(read: Callable[[int], bytes]) -> Iterator[bytes]:
        raise OSError(errno.EIO, "Input/output error")
        yield b""

    monkeypatch.setattr(capture, "_jpeg_parts", failing)
    r.pipe._reader()
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(read_end)
    r.pipe.out_r = None


# ---------- Live: who may watch, and when the camera runs ----------
class FakePipe:
    """Stands in for ``LivePipe`` where the test is about ``Live``: no process, no thread."""

    def __init__(self, rig: Rig, cam: Any, limit: float, on_jpeg: Any, go: Any) -> None:
        self.rig, self.cam, self.limit, self.on_jpeg, self.go = rig, cam, limit, on_jpeg, go
        self.gain, self.exposure = 48, 5120  # what its exposure loop ended on
        self.hints: tuple[Any, Any] = (None, None)  # and what it was told to start from
        self.n = {"jpegs": 0, "dropped": 0}
        self.camera_on = False
        self.sound = False
        self.is_alive = True
        self.calls: list[str] = []
        self.seen_at_start = ""
        self.seen_at_stop: tuple[str, dict[str, Any]] | None = None

    def start(self) -> None:
        self.calls.append("start")
        self.rig.during_setup()
        if self.rig.start_error:
            raise self.rig.start_error
        if "stop asked" in self.calls or not self.go():
            raise capture._LiveCancelled("called off")
        self.seen_at_start = notice()
        self.camera_on = True
        self.rig.after_start()

    def alive(self) -> bool:
        return self.camera_on and self.is_alive

    def request_stop(self) -> None:
        if (
            "stop asked" not in self.calls
        ):  # the camera is signalled once, however often it is asked
            self.calls.append("stop asked")
        self.camera_on = False

    def kill_source(self) -> None:
        self.calls.append("killed")

    def stop(self) -> bool:
        self.calls.append("stop")
        with contextlib.suppress(OSError):
            self.seen_at_stop = (notice(), state_file())
        self.camera_on = False
        return self.rig.camera_stops


class Rig:
    """A ``Live`` on a recorder, with the clock, the screen and the camera in the test's hands."""

    def __init__(self, clock: Clock, max_secs: float) -> None:
        self.clock, self.max_secs = clock, max_secs
        self.pipes: list[FakePipe] = []
        self.wakes: list[float] = []
        self.exits: list[int] = []
        self.locks: list[str] = []  # each call of the memory lock (the `unprobed` fixture)
        self.lock_error = ""
        self.expected_exits: list[int] = []
        self.dark = ""
        self.start_error: Exception | None = None
        self.camera_stops = True
        self.during_setup: Callable[[], None] = lambda: None
        self.after_start: Callable[[], None] = lambda: None
        self.rec = capture.Recorder(SimpleNamespace(), lambda *_: None)
        self.live = self.restart()

    def restart(self) -> Any:
        """The service was restarted: a new ``Live`` reads the state file."""
        self.live = capture.Live(
            self.rec, max_secs=self.max_secs, clock=self.clock, wall=self.clock.wall
        )
        self.live.support, self.live.final = "yes", True
        self.live.pictures = dict(PICTURES)
        self.live.exit = self.exits.append  # never this test process
        self.rec.live = self.live
        return self.live

    def make_pipe(self, cam: Any, fps: int, quality: int, *rest: Any) -> FakePipe:
        """Called as ``LivePipe`` is: ..., gain, exposure, limit, on_jpeg, go."""
        gain, exposure, limit, on_jpeg, go = rest
        self.pipes.append(FakePipe(self, cam, limit, on_jpeg, go))
        self.pipes[-1].hints = (gain, exposure)
        return self.pipes[-1]

    @property
    def pipe(self) -> FakePipe:
        return self.pipes[-1]

    def tick(self, secs: float = 0.0) -> None:
        self.clock.step(secs)
        self.live.tick(self.clock.now)

    def viewer(self) -> int:
        cid, _gen, why = self.live.join()
        assert why is None, why
        return int(cid)

    def frame(self, picture: bytes = b"") -> None:
        self.live.put_jpeg(self.live.pipe, picture or jpeg("room"))

    def watch(self) -> int:
        """A viewer who stays, the notice confirmed for two seconds: the camera is on."""
        cid = self.viewer()
        self.tick()
        self.live.seen()
        self.tick(1.0)
        self.live.seen()
        self.tick(1.0)
        assert self.live.camera, self.live.end_reason
        return cid

    def run(self, secs: float) -> None:
        """Time passes as in a healthy viewing: the UI confirms and a frame arrives every second."""
        for _ in range(round(secs)):
            self.clock.step(1.0)
            self.live.seen()
            if self.live.pipe is not None:
                self.frame()
            self.live.tick(self.clock.now)

    def camera_seconds(self) -> float:
        return float(self.live.used)


@pytest.fixture
def rig(camera: LivePanel, monkeypatch: pytest.MonkeyPatch, said: list[str]) -> Iterator[Rig]:
    made = Rig(Clock(), 60.0)
    monkeypatch.setattr(capture, "LivePipe", made.make_pipe)
    monkeypatch.setattr(capture, "_screen_dark", lambda: made.dark)
    monkeypatch.setattr(
        capture._common(), "request_wake", lambda: made.wakes.append(made.clock.now)
    )
    monkeypatch.setattr(capture, "VIDEO", True)
    monkeypatch.setattr(capture, "AUDIO", True)
    yield made
    assert made.exits == made.expected_exits


# --- what starts the camera, and what does not
def test_nothing_but_a_viewer_ever_starts_the_camera(rig: Rig) -> None:
    """Not time, not the switch, not the panel's UI, not a refused or an undecided request."""
    live = rig.live
    for _ in range(3):
        rig.tick(1200.0)
        live.seen()
        live.allow("ha")
        live.allow("panel")
        assert live.check() is None  # a connection that has not yet stayed its second
        assert live.status()["state"] == "idle"
        assert live.snapshot()["viewers"] == 0
        assert live.still_key() == "idle"
        rig.tick()
    live.deny()
    live.allow("ha")
    live.block()
    live.allow("panel")
    rig.tick(5.0)
    assert rig.pipes == []
    assert rig.wakes == []
    assert not live.session
    assert notice() == "idle"


def test_a_viewer_who_stays_gets_the_camera_only_after_the_notice_was_up_for_a_while(
    rig: Rig, said: list[str]
) -> None:
    live = rig.live
    rig.viewer()
    rig.tick()
    assert notice() == "starting"  # the bar goes up first
    assert rig.wakes == [rig.clock.now]  # and the screen is asked to light
    rig.tick(1.0)
    assert rig.pipes == []  # the UI has not said that the bar is showing
    live.seen()
    rig.tick()
    rig.tick(1.9)
    live.seen()
    rig.tick()
    assert rig.pipes == []  # confirmed 1.9 s ago
    rig.tick(0.1)
    assert len(rig.pipes) == 1
    assert rig.pipe.seen_at_start == "starting"
    assert rig.pipe.camera_on
    assert live.camera
    assert notice() == "live"
    assert rig.pipe.limit == 60.0
    assert "live view: camera on (1 viewer(s), 60 s left)" in said


@pytest.mark.parametrize(
    ("missing", "picture"),
    [
        ("lit screen", "screen"),
        ("bright enough screen", "dim"),
        ("confirmation", "unconfirmed"),
        ("confirmation newer than three seconds", "unconfirmed"),
        ("camera free of a snapshot", "busy"),
        ("camera free of a clip", "busy"),
        ("camera free of the preview", "busy"),
    ],
)
def test_without_any_one_of_its_conditions_the_camera_never_starts(
    rig: Rig, missing: str, picture: str
) -> None:
    live = rig.live
    if missing == "lit screen":
        rig.dark = "screen"
    elif missing == "bright enough screen":
        rig.dark = "dim"
    elif missing == "camera free of a snapshot":
        rig.rec.state, rig.rec.kind = "processing", "snapshot"
    elif missing == "camera free of a clip":
        rig.rec.state, rig.rec.kind = "recording", "video"
    elif missing == "camera free of the preview":
        rig.rec.previewing = True
    elif missing == "confirmation newer than three seconds":
        rig.rec.previewing = True  # for the first four seconds; the UI confirmed once and went away
    rig.viewer()
    rig.tick()
    if missing != "confirmation":
        live.seen()
    for n in range(47):  # to 11.75 s
        rig.tick(0.25)
        if missing == "confirmation newer than three seconds":
            rig.rec.previewing = n < 16
        elif missing != "confirmation":
            live.seen()
        assert live.session
        assert notice() == "starting"
    rig.tick(0.25)
    assert not live.session
    assert live.end_reason == picture
    assert rig.pipes == []  # the camera never ran
    assert rig.camera_seconds() == 0.0
    assert notice() == "idle"
    assert live.allowed  # nothing was switched off: the next try may work


def test_a_viewing_that_meets_a_snapshot_starts_when_the_snapshot_is_done(rig: Rig) -> None:
    rig.rec.state, rig.rec.kind = "processing", "snapshot"
    rig.viewer()
    rig.tick()
    for _ in range(5):
        rig.live.seen()
        rig.tick(1.0)
    assert rig.pipes == []
    rig.rec.state, rig.rec.kind = "idle", None
    rig.tick()
    assert rig.live.camera


def test_a_voice_clip_does_not_hold_up_a_viewing(rig: Rig) -> None:
    rig.rec.state, rig.rec.kind = "recording", "audio"
    rig.watch()
    assert rig.live.camera


def test_viewers_who_all_leave_before_the_camera_started_end_it_silently(rig: Rig) -> None:
    cid = rig.viewer()
    rig.tick()
    rig.live.seen()
    rig.live.leave(cid)
    rig.tick(2.0)
    assert not rig.live.session
    assert rig.pipes == []
    assert notice() == "idle"
    assert rig.live.end_reason == "ended"


def test_a_second_viewer_shares_the_camera_run_and_the_fifth_is_turned_away(rig: Rig) -> None:
    rig.watch()
    for _ in range(3):
        rig.viewer()
    rig.run(2)
    assert len(rig.pipes) == 1
    assert rig.live.snapshot()["viewers"] == 4
    assert rig.live.join() == (None, None, "full")
    assert rig.live.check() is None  # it may wait a moment for a place
    assert len(rig.live.clients) == 4


def test_the_camera_stops_three_seconds_after_the_last_viewer_left(
    rig: Rig, said: list[str]
) -> None:
    cid = rig.watch()
    rig.run(10)
    rig.live.leave(cid)
    rig.run(2)
    assert rig.live.camera
    assert rig.pipe.calls == ["start"]
    rig.clock.step(0.9)
    rig.tick(0.1)
    assert not rig.live.camera
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert notice() == "idle"
    assert rig.live.end_reason == "ended"
    assert rig.camera_seconds() == 13.0
    assert said[-1] == (
        "live view: stopped after 13 s (last viewer left; frames 0, dropped 0, gain 48, exposure 5120)"
    )


def test_a_viewer_who_is_back_within_three_seconds_keeps_the_same_camera_run(rig: Rig) -> None:
    """Home Assistant opens a new connection every five minutes and drops the old one."""
    cid = rig.watch()
    rig.run(5)
    rig.live.leave(cid)
    rig.run(2)
    rig.viewer()
    rig.run(10)
    assert len(rig.pipes) == 1
    assert rig.pipe.calls == ["start"]
    assert rig.live.camera


def test_viewers_of_a_viewing_that_ended_do_not_count_for_the_next_one(rig: Rig) -> None:
    """One of them may still be stuck in a send for seconds: the next viewing must not be kept
    alive, or kept full, by it."""
    stuck = [rig.watch(), rig.viewer(), rig.viewer(), rig.viewer()]
    rig.live.deny()
    rig.tick()
    assert rig.live.clients == {}
    assert rig.live.allow("ha") is True
    cid = rig.watch()  # not "full"
    assert list(rig.live.clients) == [cid]
    for old in stuck:
        rig.live.leave(old)  # when they do go, nothing changes
    assert list(rig.live.clients) == [cid]
    rig.live.leave(cid)
    rig.run(3)
    assert not rig.live.camera  # the grace ran from the one real viewer


def test_the_next_camera_run_starts_from_the_exposure_the_last_one_found(rig: Rig) -> None:
    cid = rig.watch()
    assert rig.pipe.hints == (None, None)
    rig.live.leave(cid)
    rig.run(4)
    rig.watch()
    assert rig.pipes[1].hints == (48, 5120)


# --- the notice
def test_the_camera_stops_on_the_first_tick_the_screen_is_not_lit(rig: Rig) -> None:
    """A short screen hold must not leave the camera running behind a dark screen."""
    rig.watch()
    rig.run(5)
    rig.dark = "screen"
    rig.live.seen()
    rig.tick(0.25)
    assert not rig.live.camera
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert rig.live.end_reason == "notice"
    assert rig.live.allowed


def test_the_camera_stops_when_the_backlight_is_turned_down_during_a_viewing(rig: Rig) -> None:
    rig.watch()
    rig.dark = "dim"
    rig.live.seen()
    rig.tick(0.25)
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert rig.live.end_reason == "notice"


def test_the_camera_stops_three_seconds_after_the_ui_last_confirmed_its_notice(rig: Rig) -> None:
    """The UI crashed or was restarted: nobody is drawing the bar."""
    rig.watch()
    rig.run(5)
    rig.frame()
    rig.tick(3.0)
    assert rig.live.camera  # exactly 3 s: one more tick
    rig.frame()
    rig.tick(0.25)
    assert not rig.live.camera
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert rig.live.end_reason == "notice"
    assert rig.camera_seconds() == 8.25


def test_the_shipped_notice_is_up_for_half_a_second_before_the_camera_is_on(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capture, "LIVE_ANNOUNCE", ANNOUNCE)
    rig.viewer()
    rig.tick()
    rig.live.seen()
    rig.tick(0.4)
    assert rig.pipes == []
    rig.tick(0.1)
    assert rig.live.camera


def test_a_confirmation_from_before_the_viewing_does_not_count_for_it(rig: Rig) -> None:
    rig.live.seen()
    rig.viewer()
    rig.tick()
    rig.tick(2.5)
    assert rig.pipes == []
    assert rig.live.confirmed_at is None


def test_the_time_of_the_notice_starts_again_after_the_screen_went_dark(rig: Rig) -> None:
    """The bar must be up that long on a lit screen, not on one that slept in between."""
    rig.viewer()
    rig.tick()
    rig.live.seen()
    rig.tick(1.0)
    rig.dark = "screen"
    rig.tick(1.0)
    rig.tick(2.0)
    rig.dark = ""  # the wake request lit it again
    rig.live.seen()
    rig.tick(0.1)
    assert rig.pipes == []
    rig.clock.step(1.0)
    rig.live.seen()
    rig.tick(0.8)
    assert rig.pipes == []  # 1.9 s after the first confirmation on the lit screen
    rig.tick(0.1)
    assert rig.live.camera


def test_the_time_of_the_notice_starts_again_after_the_ui_stopped_confirming(rig: Rig) -> None:
    rig.rec.previewing = True  # the camera is not free yet
    rig.viewer()
    rig.tick()
    rig.live.seen()
    rig.tick(4.0)  # no confirmation for four seconds
    rig.rec.previewing = False
    rig.live.seen()
    rig.tick(0.1)
    assert rig.pipes == []
    rig.clock.step(1.0)
    rig.live.seen()
    rig.tick(0.8)
    assert rig.pipes == []
    rig.tick(0.1)
    assert rig.live.camera


def test_the_notice_says_live_until_the_camera_has_really_stopped(rig: Rig) -> None:
    cid = rig.watch()
    rig.live.leave(cid)
    rig.run(3)
    assert rig.pipe.seen_at_stop is not None
    assert rig.pipe.seen_at_stop[0] == "live"  # while the pipeline was being stopped
    assert notice() == "idle"


def test_the_screen_is_asked_to_stay_lit_every_five_seconds_of_a_viewing(rig: Rig) -> None:
    """The display service looks at a wake request only when its hold runs out."""
    start = rig.clock.now
    rig.watch()
    rig.run(20)
    assert rig.wakes == [start, start + 5, start + 10, start + 15, start + 20]
    cid = next(iter(rig.live.clients))
    rig.live.leave(cid)
    rig.run(30)
    assert len(rig.wakes) == 5  # and never without one


def test_a_notice_file_that_cannot_be_written_ends_the_viewing(
    rig: Rig, said: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the file the bar cannot be trusted."""
    rig.watch()
    rig.run(2)
    monkeypatch.setattr(
        capture, "LIVE_NOTICE", str(Path(capture.LIVE_NOTICE).parent / "gone" / "live")
    )
    rig.live.sent.pop("notice")
    rig.live.seen()
    rig.tick(0.25)
    assert rig.pipe.calls == ["start", "stop asked"]  # the camera is released at once
    rig.live.seen()
    rig.tick(0.25)
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert not rig.live.session
    assert rig.live.end_reason == "notice"
    assert sum("the notice file cannot be written" in line for line in said) == 1
    rig.tick(30.0)  # with no viewing it is only said, once a minute
    rig.tick(31.0)
    assert sum("the notice file cannot be written" in line for line in said) == 2


def test_without_a_notice_file_the_camera_never_starts(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        capture, "LIVE_NOTICE", str(Path(capture.LIVE_NOTICE).parent / "gone" / "live")
    )
    rig.viewer()
    rig.tick()
    rig.live.seen()  # even a UI that confirmed something
    rig.tick(2.0)
    assert rig.pipes == []
    assert not rig.live.session
    assert rig.live.end_reason == "notice"


# --- the time limit
def test_the_time_limit_ends_the_viewing_and_switches_live_view_off(
    rig: Rig, said: list[str]
) -> None:
    rig.watch()
    rig.run(59)
    assert rig.live.camera
    rig.run(1)
    assert not rig.live.camera
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert rig.camera_seconds() == 60.0
    assert rig.live.end_reason == "limit"
    assert rig.live.allowed is False
    assert rig.live.snapshot() == {
        "state": "off",
        "allowed": False,
        "viewers": 0,
        "ends": 0.0,
        "blocked_until": 0.0,
        "reason": "time_limit",
    }
    assert notice() == "off"
    assert rig.live.still_key() == "limit"
    # saved before the pipeline's slow stop, while the bar still said live
    assert rig.pipe.seen_at_stop is not None
    at_stop_notice, at_stop_state = rig.pipe.seen_at_stop
    assert at_stop_notice == "live"
    assert (at_stop_state["allowed"], at_stop_state["reason"]) == (False, "time_limit")


def test_the_limit_is_counted_on_the_panels_clock_not_in_frames(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A camera that delivers nothing at all is still limited (the stall rule apart)."""
    monkeypatch.setattr(capture, "LIVE_STALL", 1000.0)
    rig.watch()
    for _ in range(59):
        rig.live.seen()
        rig.tick(1.0)
    assert rig.live.camera
    rig.live.seen()
    rig.tick(1.0)
    assert rig.live.end_reason == "limit"
    assert rig.live.seq == 0  # not one frame


def test_after_the_limit_nobody_gets_the_camera_until_someone_switches_it_on_again(
    rig: Rig,
) -> None:
    rig.watch()
    rig.run(60)
    for _ in range(4):  # a forgotten card reconnects every five minutes
        rig.tick(300.0)
        assert rig.live.check() == "limit"
        assert rig.live.join() == (None, None, "limit")
        rig.live.seen()
        rig.tick()
    assert len(rig.pipes) == 1
    assert rig.wakes[-1] < rig.clock.now - 1200
    assert notice() == "off"
    assert rig.live.allow("ha") is True
    rig.watch()
    assert rig.pipes[1].limit == 60.0  # switched on again: a new viewing with its full time


def test_camera_time_adds_up_across_reconnects(rig: Rig) -> None:
    """Leaving and coming back does not buy more than the limit."""
    cid = rig.watch()
    rig.run(22)
    rig.live.leave(cid)
    rig.run(3)
    assert rig.camera_seconds() == 25.0
    rig.tick(120.0)
    cid = rig.watch()
    assert rig.pipes[1].limit == 35.0
    rig.run(10)
    rig.live.leave(cid)
    rig.run(3)
    assert rig.camera_seconds() == 38.0
    rig.tick(500.0)
    rig.watch()
    assert rig.pipes[2].limit == 22.0
    rig.run(21)
    assert rig.live.camera
    rig.run(1)
    assert rig.live.end_reason == "limit"
    assert rig.camera_seconds() == 60.0
    assert rig.live.allowed is False


def test_ten_quiet_minutes_after_a_viewing_give_the_next_one_its_full_time(rig: Rig) -> None:
    cid = rig.watch()
    rig.run(27)
    rig.live.leave(cid)
    rig.run(3)
    assert rig.camera_seconds() == 30.0
    rig.tick(599.0)
    assert rig.live.check() is None  # 599 s after the end: still the same viewing
    assert rig.camera_seconds() == 30.0
    rig.tick(599.0)  # and that request counted: the quiet starts again
    assert rig.live.check() is None
    assert rig.camera_seconds() == 30.0
    rig.tick(600.0)
    rig.watch()
    assert rig.pipes[1].limit == 60.0
    assert state_file()["used"] == 0.0


def test_a_request_that_is_refused_does_not_bring_the_time_back(rig: Rig) -> None:
    rig.watch()
    rig.run(60)
    for _ in range(5):
        rig.tick(550.0)
        assert rig.live.check() == "limit"
    assert rig.camera_seconds() == 60.0


def test_with_too_little_time_left_the_limit_trips_without_a_camera_start(rig: Rig) -> None:
    """Under five seconds the camera would come on for a moment and nothing would be seen."""
    cid = rig.watch()
    rig.run(53)
    rig.live.leave(cid)
    rig.run(3)
    assert rig.camera_seconds() == 56.0
    wakes = list(rig.wakes)
    rig.viewer()
    rig.tick()
    assert rig.live.end_reason == "limit"
    assert rig.wakes == wakes  # and the screen is not lit for a camera that cannot start
    assert notice() == "off"  # nor the bar shown
    assert rig.live.allowed is False
    assert rig.live.reason == "time_limit"
    rig.live.seen()
    rig.tick(2.0)
    assert len(rig.pipes) == 1


# --- stop at the panel, the switch in Home Assistant
def test_stop_at_the_panel_releases_the_camera_at_once_and_blocks_for_thirty_minutes(
    rig: Rig, said: list[str]
) -> None:
    rig.watch()
    rig.run(8)
    rig.live.block()
    assert rig.pipe.calls == ["start", "stop asked"]  # before the manager's next tick
    assert state_file()["allowed"] is False  # and already saved: a restart must not undo it
    assert state_file()["blocked_until"] == rig.clock.epoch + 1800
    assert state_file()["reason"] == "panel"
    rig.tick(0.25)
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert rig.live.end_reason == "blocked"
    assert notice() == "blocked"
    assert rig.live.status()["blocked_for"] == 1800
    assert rig.live.join() == (None, None, "blocked")
    assert rig.live.check() == "blocked"
    assert "live view: stopped at the panel, blocked for 30 min" in said


def test_stop_said_again_during_its_block_moves_no_end_and_writes_nothing(
    rig: Rig, said: list[str]
) -> None:
    """The UI repeats Stop every second until the camera is off."""
    rig.watch()
    rig.live.block()
    rig.tick(0.25)
    until = rig.live.blocked_until
    saved = Path(capture.LIVE_STATE).stat().st_mtime_ns
    asked: list[str] = []
    rig.live.pending = SimpleNamespace(request_stop=lambda: asked.append("stop asked"))
    del said[:]
    for _ in range(5):
        rig.clock.step(200.0)
        rig.live.block()
    rig.live.pending = None
    assert asked == ["stop asked"] * 5  # a camera that is still on its way is signalled each time
    assert rig.live.blocked_until == until
    assert said == []
    assert Path(capture.LIVE_STATE).stat().st_mtime_ns == saved
    rig.tick(800.0)  # the block has run out
    rig.live.block()
    assert rig.live.blocked_until == rig.clock.epoch + 1800
    assert said[-1] == "live view: stopped at the panel, blocked for 30 min"


def test_home_assistant_cannot_lift_a_block_set_at_the_panel(rig: Rig) -> None:
    rig.live.block()
    rig.tick()
    assert rig.live.allow("ha") is False
    assert rig.live.snapshot()["state"] == "blocked"
    rig.tick(1799.0)
    assert rig.live.allow("ha") is False
    assert rig.live.join() == (None, None, "blocked")


def test_when_a_block_runs_out_live_view_stays_off_until_someone_allows_it(rig: Rig) -> None:
    rig.live.block()
    rig.tick(1800.0)
    assert rig.live.snapshot()["state"] == "off"
    assert notice() == "off"
    assert state_file()["blocked_until"] == 0.0
    assert rig.live.join() == (None, None, "off")
    assert rig.pipes == []
    assert rig.live.allow("ha") is True
    assert rig.live.snapshot()["state"] == "idle"


def test_the_person_at_the_panel_can_lift_their_own_block(rig: Rig, said: list[str]) -> None:
    rig.live.block()
    rig.tick(60.0)
    assert rig.live.allow("panel") is True
    assert rig.live.snapshot()["state"] == "idle"
    assert state_file() == {
        "allowed": True,
        "blocked_until": 0.0,
        "reason": None,
        "used": 0.0,
        "ended": None,
        "running_since": None,
    }
    assert said[-1] == "live view: allowed (panel)"
    rig.watch()


def test_a_block_and_a_switch_off_outlive_a_restart_of_the_service(rig: Rig) -> None:
    rig.live.block()
    live = rig.restart()
    assert live.snapshot()["state"] == "blocked"
    assert live.allow("ha") is False
    rig.clock.step(1800.0)
    live = rig.restart()
    assert live.snapshot()["state"] == "off"
    assert live.reason == "panel"
    live.allow("panel")
    live.deny()
    assert rig.restart().snapshot()["state"] == "off"
    assert rig.live.reason == "ha"


def test_switching_it_off_in_home_assistant_stops_the_camera_and_stays_off(rig: Rig) -> None:
    rig.watch()
    rig.run(4)
    rig.live.deny()
    assert rig.pipe.calls == ["start", "stop asked"]
    assert state_file()["allowed"] is False
    rig.tick(0.25)
    assert rig.live.end_reason == "off"
    assert notice() == "off"
    assert rig.live.still_key() == "off"
    rig.tick(86400.0)
    assert rig.live.join() == (None, None, "off")
    assert len(rig.pipes) == 1


def test_switching_off_what_is_already_off_changes_nothing_and_keeps_the_reason(
    rig: Rig, said: list[str]
) -> None:
    """An automation that sends OFF every minute must not write to the flash each time, and
    "time limit reached" must not turn into "switched off"."""
    rig.watch()
    rig.run(60)
    saved = Path(capture.LIVE_STATE).stat().st_mtime_ns
    del said[:]
    for _ in range(5):
        rig.live.deny()
    assert rig.live.reason == "time_limit"
    assert rig.live.still_key() == "limit"
    assert said == []
    assert Path(capture.LIVE_STATE).stat().st_mtime_ns == saved
    assert rig.live.allow("ha") is True
    rig.live.block()
    rig.tick()
    rig.live.deny()
    assert rig.live.reason == "panel"
    assert state_file()["reason"] == "panel"
    assert rig.live.snapshot()["state"] == "blocked"


def test_switching_on_what_is_already_on_changes_nothing_and_resets_no_time(
    rig: Rig, said: list[str]
) -> None:
    """An automation that sends ON every minute must not keep the budget at zero."""
    cid = rig.watch()
    rig.run(27)
    rig.live.leave(cid)
    rig.run(3)
    saved = Path(capture.LIVE_STATE).stat().st_mtime_ns
    del said[:]
    for _ in range(5):
        assert rig.live.allow("ha") is True
        assert rig.live.allow("panel") is True
    assert rig.camera_seconds() == 30.0
    assert said == []
    assert Path(capture.LIVE_STATE).stat().st_mtime_ns == saved
    rig.watch()
    assert rig.pipes[1].limit == 30.0


def test_stop_pressed_while_the_camera_is_being_set_up_means_it_never_comes_on(rig: Rig) -> None:
    rig.during_setup = rig.live.block
    rig.viewer()
    rig.tick()
    rig.live.seen()
    rig.tick(2.0)
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert not rig.pipe.camera_on
    assert not rig.live.camera
    assert rig.live.pipe is None
    assert rig.live.pending is None
    assert rig.live.end_reason == "blocked"
    assert notice() == "blocked"
    assert rig.camera_seconds() == 0.0


@pytest.mark.parametrize("what", ["block", "deny", "leave", "shutdown"])
def test_a_camera_that_came_on_just_as_the_viewing_was_called_off_shows_nobody_anything(
    rig: Rig, what: str
) -> None:
    """Between the camera's start and the moment a frame may be handed out it is asked again."""
    cid = rig.viewer()
    calls = {
        "block": rig.live.block,
        "deny": rig.live.deny,
        "leave": lambda: rig.live.leave(cid),
        "shutdown": lambda: setattr(rig.live, "closing", True),
    }
    rig.after_start = calls[what]
    rig.tick()
    rig.live.seen()
    rig.tick(2.0)
    assert rig.pipe.calls[-1] == "stop"
    assert not rig.live.camera
    assert not rig.live.session
    rig.live.put_jpeg(rig.pipe, jpeg("room"))
    assert rig.live.jpeg is None
    assert rig.live.seq == 0
    assert rig.camera_seconds() == 0.0


@pytest.mark.parametrize("lost", ["screen", "dim", "confirmation"])
def test_a_notice_lost_during_a_slow_set_up_means_the_camera_never_comes_on(
    rig: Rig, lost: str
) -> None:
    """Setting up the sensor can take seconds; the last check before the camera is started asks
    for the lit screen and the UI's confirmation again."""

    def slow() -> None:
        rig.clock.step(8.0)
        if lost == "confirmation":
            return  # the UI died: nothing for eight seconds
        rig.live.seen()
        rig.dark = lost

    rig.during_setup = slow
    rig.viewer()
    rig.tick()
    rig.live.seen()
    rig.tick(2.0)
    assert rig.pipe.calls == ["start", "stop"]
    assert rig.pipe.seen_at_start == ""  # never got as far as the camera
    assert not rig.live.camera
    assert not rig.live.session
    assert rig.live.end_reason == "notice"
    assert rig.camera_seconds() == 0.0


@pytest.mark.parametrize("lost", ["screen", "confirmation"])
def test_a_notice_lost_just_as_the_camera_came_on_shows_nobody_anything(
    rig: Rig, lost: str
) -> None:
    def late() -> None:
        rig.clock.step(3.5)
        if lost == "screen":
            rig.live.seen()
            rig.dark = "screen"

    rig.after_start = late
    rig.viewer()
    rig.tick()
    rig.live.seen()
    rig.tick(2.0)
    assert rig.pipe.calls == ["start", "stop"]
    assert not rig.live.camera
    assert rig.live.end_reason == "notice"
    rig.live.put_jpeg(rig.pipe, jpeg("room"))
    assert rig.live.jpeg is None
    assert rig.camera_seconds() == 0.0


def test_a_camera_that_fails_to_start_ends_the_viewing(rig: Rig, said: list[str]) -> None:
    rig.start_error = RuntimeError("camera setup failed: refused")
    rig.viewer()
    rig.tick()
    rig.live.seen()
    rig.tick(2.0)
    assert not rig.live.session
    assert rig.live.end_reason == "ended"
    assert rig.pipe.calls == ["start", "stop"]
    assert "live view: camera start failed: camera setup failed: refused" in said
    assert notice() == "idle"


def test_a_camera_that_is_gone_when_the_viewing_starts_ends_it(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capture, "_live_camera", lambda again=False: None)
    rig.viewer()
    rig.tick()
    rig.live.seen()
    rig.tick(2.0)
    assert rig.pipes == []
    assert rig.live.end_reason == "ended"


# --- a camera run that goes wrong
def test_a_camera_or_encoder_that_died_ends_the_viewing(rig: Rig) -> None:
    rig.watch()
    rig.run(3)
    rig.pipe.is_alive = False
    rig.run(1)
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert rig.live.end_reason == "ended"
    assert rig.live.allowed


def test_five_seconds_without_a_picture_end_the_viewing(rig: Rig) -> None:
    rig.watch()
    rig.run(3)
    for _ in range(5):
        rig.live.seen()
        rig.tick(1.0)
    assert rig.live.camera
    rig.live.seen()
    rig.tick(0.25)
    assert rig.live.end_reason == "ended"
    assert rig.camera_seconds() == 8.25


def test_a_picture_that_arrives_after_the_end_is_shown_to_nobody(rig: Rig) -> None:
    cid = rig.watch()
    rig.frame(jpeg("room 1"))
    assert (rig.live.seq, rig.live.jpeg) == (1, jpeg("room 1"))
    old = rig.pipe
    rig.live.leave(cid)
    rig.run(3)
    assert rig.live.jpeg is None  # the slot is emptied
    rig.live.put_jpeg(old, jpeg("late"))
    assert rig.live.jpeg is None
    rig.watch()
    count = rig.live.seq
    rig.live.put_jpeg(old, jpeg("from the run before"))
    assert rig.live.jpeg is None
    assert rig.live.seq == count


def test_a_camera_that_did_not_stop_keeps_the_notice_up_and_everybody_else_out(
    rig: Rig, said: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = ["stream on"]
    monkeypatch.setattr(capture, "_stream_state", lambda cam: kernel[0])
    rig.camera_stops = False
    cid = rig.watch()
    rig.live.leave(cid)
    rig.run(3)
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert notice() == "stuck"  # the bar stays: "Camera did not stop"
    assert rig.live.snapshot()["state"] == "live"
    assert rig.live.still_key() == "stuck"
    assert rig.live.join() == (None, None, "busy")
    assert rig.rec.start("snapshot") == (False, "busy")
    assert rig.rec.preview_frame() == (409, {})
    rig.tick(1.0)
    rig.tick(1.0)
    assert rig.pipe.calls == [
        "start",
        "stop asked",
        "stop",
        "killed",
        "killed",
    ]  # again at every tick
    assert sum("still streaming after the stop" in line for line in said) == 1
    kernel[0] = "stream off"
    rig.tick(1.0)
    assert notice() == "idle"
    assert said[-1] == "live view: the camera has stopped"
    assert rig.live.join()[2] is None


def test_a_camera_that_did_not_stop_after_a_start_that_was_called_off_is_stuck_too(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capture, "_stream_state", lambda cam: "stream on")
    rig.camera_stops = False
    rig.after_start = rig.live.block
    rig.viewer()
    rig.tick()
    rig.live.seen()
    rig.tick(2.0)
    assert rig.live.stuck is rig.pipe
    assert notice() == "stuck"


def test_a_viewer_who_arrives_while_the_last_camera_run_is_stuck_is_told_busy(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.viewer()
    rig.tick()
    rig.live.stuck = SimpleNamespace(cam={}, kill_source=lambda: None)
    monkeypatch.setattr(capture, "_stream_state", lambda cam: "stream on")
    for _ in range(12):
        rig.live.seen()
        rig.tick(1.0)
    assert rig.live.end_reason == "busy"
    assert rig.pipes == []


# --- the manager thread
def test_an_error_in_a_tick_ends_the_viewing_instead_of_leaving_the_camera_on(
    rig: Rig, said: list[str]
) -> None:
    rig.watch()
    rig.run(2)

    def broken(now: float | None = None) -> None:
        rig.live.done.set()  # the loop ends after this round
        rig.live.kick.set()
        raise RuntimeError("a bug")

    rig.live.tick = broken
    rig.live.run()
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert not rig.live.session
    assert rig.live.end_reason == "ended"
    assert "live view: a bug" in said


def test_an_error_while_nobody_watches_ends_nothing_and_resets_no_quiet_time(rig: Rig) -> None:
    cid = rig.watch()
    rig.live.leave(cid)
    rig.run(3)
    ended, generation = rig.live.last_active, rig.live.gen
    rig.clock.step(100.0)
    rig.live.pending = SimpleNamespace(stop=lambda: True, request_stop=lambda: None)
    rig.live._bail()
    assert (rig.live.last_active, rig.live.gen) == (ended, generation)
    assert rig.live.pending is None


def test_the_service_leaves_if_its_manager_thread_ever_ends(rig: Rig, said: list[str]) -> None:
    """Nothing else would end a viewing: systemd then stops the camera with the whole service."""

    def broken(now: float | None = None) -> None:
        raise RuntimeError("a bug")

    def worse() -> None:
        raise RuntimeError("and one in the clean-up")

    rig.live.tick, rig.live._bail = broken, worse
    with pytest.raises(RuntimeError, match="clean-up"):
        rig.live.run()
    assert rig.exits == [70]
    rig.expected_exits = [70]
    assert "the manager thread ended" in said[-1]


def test_the_service_leaves_even_when_it_cannot_say_so(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(now: float | None = None) -> None:
        raise RuntimeError("a bug")

    def no_journal(line: str) -> None:
        raise BrokenPipeError(errno.EPIPE, "Broken pipe")

    monkeypatch.setattr(capture, "log", no_journal)
    rig.live.tick = broken
    with pytest.raises(BrokenPipeError):
        rig.live.run()
    assert rig.exits == [70]
    rig.expected_exits = [70]


@pytest.mark.parametrize(
    "error",
    [BrokenPipeError(errno.EPIPE, "Broken pipe"), ValueError("I/O operation on closed file")],
)
def test_a_journal_that_cannot_be_written_to_is_not_an_error(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def broken(*args: Any, **kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(capture, "print", broken, raising=False)
    REAL_LOG("a line")


def test_viewers_are_counted_in_and_out_when_the_journal_cannot_be_written_to(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A viewer whose leave was lost would keep the camera on to the time limit for nobody."""

    def broken(*args: Any, **kwargs: Any) -> None:
        raise BrokenPipeError(errno.EPIPE, "Broken pipe")

    monkeypatch.setattr(capture, "log", REAL_LOG)
    monkeypatch.setattr(capture, "print", broken, raising=False)
    one, two = rig.viewer(), rig.viewer()
    assert set(rig.live.clients) == {one, two}
    rig.live.leave(one)
    rig.live.leave(two)
    assert rig.live.clients == {}


@pytest.mark.parametrize(
    "ending",
    ["time limit", "dark screen", "ui gone", "last viewer gone", "camera died", "error in a tick"],
)
def test_the_camera_is_signalled_before_the_state_file_is_written(rig: Rig, ending: str) -> None:
    """Every end the manager decides itself: the write waits for the flash, the camera must not."""
    cid = rig.watch()
    rig.run(2)
    save, at_save = rig.live._save, []

    def saving() -> bool:
        at_save.append(list(rig.pipe.calls))
        return bool(save())

    rig.live._save = saving
    if ending == "time limit":
        rig.run(58)
    elif ending == "dark screen":
        rig.dark = "screen"
        rig.tick(0.25)
    elif ending == "ui gone":
        rig.tick(3.25)
    elif ending == "last viewer gone":
        rig.live.leave(cid)
        rig.tick(3.0)
    elif ending == "camera died":
        rig.pipe.is_alive = False
        rig.tick(0.25)
    else:

        def broken(now: float | None = None) -> None:
            rig.live.done.set()
            rig.live.kick.set()
            raise RuntimeError("a bug")

        rig.live.tick = broken
        rig.live.run()
    assert not rig.live.session
    assert at_save[0] == ["start", "stop asked"]
    assert rig.pipe.calls == ["start", "stop asked", "stop"]


def test_a_save_that_raises_still_stops_the_camera_and_frees_it(rig: Rig) -> None:
    rig.watch()
    rig.run(2)

    def broken() -> bool:
        raise RuntimeError("not an OSError")

    rig.live._save = broken
    rig.dark = "screen"
    with pytest.raises(RuntimeError, match="not an OSError"):
        rig.tick(0.25)
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert not rig.live.stopping
    assert not rig.live.camera_taken()


def test_the_manager_thread_runs_a_viewing_and_a_shutdown_ends_both(rig: Rig) -> None:
    before = set(threading.enumerate())
    rig.viewer()
    rig.tick()
    rig.live.seen()
    rig.live.confirmed_at = rig.clock.now - 5  # as if confirmed long enough
    started = threading.Event()
    rig.after_start = started.set
    rig.live.start()
    assert started.wait(5)
    rig.live.shutdown()
    assert not rig.live.thread.is_alive()
    assert rig.pipe.calls[-1] == "stop"
    assert "stop asked" in rig.pipe.calls
    assert not rig.live.session
    assert rig.live.end_reason == "ended"
    assert rig.live.join() == (None, None, "ended")
    assert rig.live.check() == "ended"
    assert rig.live.allow("panel") is False
    threads_joined(before)


def test_a_shutdown_while_nobody_watches_just_ends_the_thread(rig: Rig) -> None:
    before = set(threading.enumerate())
    rig.live.start()
    rig.live.shutdown()
    assert not rig.live.thread.is_alive()
    assert rig.pipes == []
    assert notice() == "idle"
    threads_joined(before)


def test_a_start_that_is_abandoned_after_the_viewing_was_closed_changes_nothing_else(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capture, "_stream_state", lambda cam: "stream on")
    generation = rig.live.gen
    pipe = SimpleNamespace(stop=lambda: False, cam={}, kill_source=lambda: None)
    rig.live._abandon(rig.clock.now, "ended", pipe)
    assert rig.live.gen == generation
    assert rig.live.stuck is pipe  # but a camera that did not stop is never forgotten
    assert rig.live.join() == (None, None, "busy")


def test_a_shutdown_without_the_thread_stops_the_camera_itself(rig: Rig) -> None:
    rig.watch()
    rig.live.shutdown()
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert rig.live.join() == (None, None, "ended")
    assert not rig.live.camera


def test_a_shutdown_stops_a_camera_the_manager_did_not_get_to(rig: Rig, said: list[str]) -> None:
    rig.watch()

    def broken(now: float | None = None) -> None:
        raise RuntimeError("a bug")

    rig.live.tick = broken
    rig.live.shutdown()
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert rig.live.pipe is None
    assert "live view: a bug" in said


def test_the_manager_looks_again_sooner_while_a_viewing_exists(rig: Rig) -> None:
    assert rig.live._nap() == 1.0
    rig.viewer()
    assert rig.live._nap() == 0.25
    rig.tick()
    rig.live.seen()
    rig.tick(2.0)
    rig.run(57)
    assert rig.live._nap() == 0.25
    rig.clock.step(2.9)
    assert round(rig.live._nap(), 3) == 0.1  # never past the moment the limit is due
    rig.clock.step(0.2)
    assert rig.live._nap() == 0.01


# --- what is reported
def test_the_notice_line_and_the_reported_state_for_every_state(rig: Rig) -> None:
    live, epoch = rig.live, rig.clock.epoch
    rig.tick()
    assert Path(capture.LIVE_NOTICE).read_text() == "idle 0 0 0\n"
    assert live.status() == {
        "state": "idle",
        "allowed": True,
        "viewers": 0,
        "left": 60,
        "max": 60,
        "reason": None,
        "blocked_for": 0,
    }
    rig.viewer()
    rig.tick()
    assert Path(capture.LIVE_NOTICE).read_text() == "starting 0 0 1\n"
    assert live.status()["state"] == "starting"
    assert live.still_key() == "starting"
    live.seen()
    rig.tick(2.0)
    assert Path(capture.LIVE_NOTICE).read_text() == f"live {int(epoch + 62)} 0 1\n"
    assert live.snapshot() == {
        "state": "live",
        "allowed": True,
        "viewers": 1,
        "ends": epoch + 62,
        "blocked_until": 0.0,
        "reason": None,
    }
    assert live.still_key() == "live"
    rig.run(20)
    assert live.status()["left"] == 40
    live.block()
    rig.tick()
    assert Path(capture.LIVE_NOTICE).read_text() == f"blocked 0 {int(epoch + 22 + 1800)} 0\n"
    assert live.snapshot()["reason"] == "panel"
    assert live.still_key() == "blocked"
    live.support = "no"
    rig.tick()
    assert Path(capture.LIVE_NOTICE).read_text() == f"unsupported 0 {int(epoch + 22 + 1800)} 0\n"
    assert live.snapshot()["allowed"] is False
    assert live.still_key() == "wait"


def test_home_assistant_is_told_each_change_once_and_never_an_address(rig: Rig) -> None:
    Path(capture.LIVE_SECRET).write_text(SECRET + "\n")
    told: list[dict[str, Any]] = []
    rig.live.mqtt = SimpleNamespace(publish_live=lambda payload: told.append(dict(payload)))
    rig.tick()
    rig.tick(1.0)
    cid = rig.watch()
    rig.run(5)
    rig.live.leave(cid)
    rig.run(4)
    assert [(p["state"], p["viewers"]) for p in told] == [
        ("idle", 0),
        ("starting", 1),
        ("live", 1),
        ("live", 0),
        ("idle", 0),
    ]
    everything = json.dumps([told, rig.live.status(), rig.live.snapshot()])
    everything += Path(capture.LIVE_NOTICE).read_text() + Path(capture.LIVE_STATE).read_text()
    assert SECRET not in everything
    assert capture._still_key(SECRET) not in everything
    assert "auth" not in everything


def test_a_broker_that_fails_does_not_end_a_viewing_and_is_tried_again(
    rig: Rig, said: list[str]
) -> None:
    told: list[str] = []

    def publish(payload: dict[str, Any]) -> None:
        told.append(payload["state"])
        if len(told) < 3:
            raise RuntimeError("not connected")

    rig.live.mqtt = SimpleNamespace(publish_live=publish)
    rig.watch()
    rig.run(3)
    assert rig.live.camera
    assert told == ["starting", "starting", "live"]
    assert sum("live view: mqtt: not connected" in line for line in said) == 1


def test_the_log_says_who_came_and_went_as_numbers_only(rig: Rig, said: list[str]) -> None:
    Path(capture.LIVE_SECRET).write_text(SECRET + "\n")
    cid = rig.watch()
    rig.viewer()
    rig.run(5)
    rig.live.leave(cid)
    rig.live.block()
    rig.tick()
    rig.live.check()
    assert "live view: a viewer joined (1 connected)" in said
    assert "live view: a viewer joined (2 connected)" in said
    assert "live view: a viewer left (1 connected)" in said
    assert "live view: a viewer was refused (blocked)" in said


def test_a_refusal_is_said_once_a_minute_at_most(rig: Rig, said: list[str]) -> None:
    rig.live.deny()
    del said[:]
    for _ in range(30):
        rig.clock.step(10.0)
        rig.live.check()
    assert said == ["live view: a viewer was refused (off)"] * 5


def test_a_viewer_waits_for_a_picture_or_the_end_without_spinning(rig: Rig) -> None:
    """After an earlier viewing the frame counter is not zero: that alone must not wake it."""
    cid = rig.watch()
    rig.frame()
    rig.live.leave(cid)
    rig.run(3)
    rig.viewer()
    waits: list[Callable[[], bool]] = []
    rig.live.cond.wait_for = lambda ready, timeout: waits.append(ready)
    gen = rig.live.gen
    assert rig.live.seq > 0
    assert rig.live.wait_frame(gen, 0, 1.0) == (False, "ended", rig.live.seq, None)
    assert waits[0]() is False  # no picture yet, although the counter differs from the viewer's
    rig.live.jpeg, rig.live.seq = jpeg("room"), 2
    assert waits[0]() is True
    assert rig.live.wait_frame(gen, 2, 1.0)[2:] == (2, jpeg("room"))
    assert waits[1]() is False  # that picture was sent already
    rig.live.gen += 1
    assert waits[1]() is True  # the viewing ended
    assert rig.live.wait_frame(gen, 2, 1.0)[0] is True


def test_the_status_pictures_are_made_once_and_a_grey_one_fills_in(
    rig: Rig, camera: LivePanel
) -> None:
    rig.live.pictures = {}
    assert rig.live.picture("limit") == capture._BLANK_JPEG
    camera.commands.clear()
    rig.live.make_pictures()
    assert rig.live.pictures == dict.fromkeys(capture.LIVE_TEXT, camera.picture)
    assert [c[9] for c in camera.commands] == [f"text={t}" for t in capture.LIVE_TEXT.values()]
    assert rig.live.picture("limit") == camera.picture

    rig.live.pictures = {}
    camera.failing.add("gst-launch-1.0")
    rig.live.make_pictures()
    assert rig.live.pictures == {}
    camera.commands.clear()
    rig.live.done.set()  # the service is stopping: no more are made
    rig.live.make_pictures()
    assert camera.commands == []


def test_every_reason_a_viewing_can_end_with_has_a_picture() -> None:
    reasons = {"limit", "blocked", "off", "busy", "screen", "dim", "unconfirmed", "notice", "ended"}
    refusals = {"wait", "busy", "blocked", "limit", "off", "ended"}
    bars = {"idle", "starting", "live", "stuck", "off", "blocked"}
    assert reasons | refusals | bars <= set(capture.LIVE_TEXT)
    assert all(text.isascii() for text in capture.LIVE_TEXT.values())


# --- the state that outlives a restart
def test_a_first_start_without_a_state_file_allows_live_view(rig: Rig) -> None:
    assert not Path(capture.LIVE_STATE).exists()
    assert rig.restart().allowed is True
    assert rig.live.dirty is False


@pytest.mark.parametrize(
    "content",
    [
        "",
        "[]",
        '"allowed"',
        '{"blocked_until": 0}',
        '{"allowed": 1}',
        '{"allowed": true, "blocked_until": "soon"}',
        '{"allowed": true, "used": [1]}',
        '{"allowed": true, "ended": true}',
        "\xff\xfe",
    ],
)
def test_a_state_file_that_cannot_be_read_means_not_allowed(
    rig: Rig, said: list[str], content: str
) -> None:
    """It may have held a block or a time-limit switch-off."""
    Path(capture.LIVE_STATE).write_bytes(content.encode("latin-1"))
    live = rig.restart()
    assert live.allowed is False
    assert sum("the state file cannot be read" in line for line in said) == 1
    assert live.join() == (None, None, "off")
    rig.tick()
    assert state_file()["allowed"] is False  # written again, readable
    assert rig.restart().allowed is False


def test_a_state_file_that_is_a_directory_means_not_allowed(rig: Rig) -> None:
    Path(capture.LIVE_STATE).mkdir()
    assert rig.restart().allowed is False


def test_the_state_file_is_private_and_holds_states_and_times_only(rig: Rig) -> None:
    cid = rig.watch()
    path = Path(capture.LIVE_STATE)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert state_file() == {
        "allowed": True,
        "blocked_until": 0.0,
        "reason": None,
        "used": 0.0,
        "ended": None,
        "running_since": rig.clock.epoch,
    }
    rig.run(7)
    rig.live.leave(cid)
    rig.run(3)
    assert state_file() == {
        "allowed": True,
        "blocked_until": 0.0,
        "reason": None,
        "used": 10.0,
        "ended": rig.clock.epoch,
        "running_since": None,
    }
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name]


def test_a_restart_does_not_hand_out_a_new_time_budget(rig: Rig) -> None:
    cid = rig.watch()
    rig.run(37)
    rig.live.leave(cid)
    rig.run(3)
    rig.clock.step(200.0)
    rig.restart()
    assert rig.camera_seconds() == 40.0
    rig.clock.step(399.0)  # 599 s after the viewing ended
    rig.watch()
    assert rig.pipes[1].limit == 20.0


def test_a_restart_long_after_the_last_viewing_starts_with_the_full_time(rig: Rig) -> None:
    cid = rig.watch()
    rig.run(37)
    rig.live.leave(cid)
    rig.run(3)
    rig.clock.step(600.0)
    rig.restart()
    assert rig.camera_seconds() == 0.0


def test_a_service_that_died_mid_viewing_counts_the_whole_budget_as_spent(rig: Rig) -> None:
    """How long the camera ran is unknown, so the next viewing in the same ten minutes gets none."""
    rig.watch()
    rig.run(5)
    assert state_file()["running_since"] is not None
    rig.restart()  # no clean end was written
    assert rig.camera_seconds() == 60.0
    rig.restart()  # and once more before anything was saved
    assert rig.camera_seconds() == 60.0
    rig.tick()
    assert state_file()["used"] == 60.0
    assert state_file()["ended"] == rig.clock.epoch
    rig.clock.step(599.0)
    rig.restart()  # a third time: the spent budget is in the file now
    assert rig.camera_seconds() == 60.0
    rig.viewer()
    rig.tick()
    rig.live.seen()
    rig.tick(2.0)
    assert len(rig.pipes) == 1  # no camera
    assert rig.live.reason == "time_limit"
    assert rig.live.allowed is False
    assert state_file()["running_since"] is None


def test_the_reason_live_view_is_off_is_kept_and_an_unknown_one_is_dropped(rig: Rig) -> None:
    rig.watch()
    rig.run(60)
    assert rig.restart().reason == "time_limit"
    assert rig.live.still_key() == "limit"
    state = state_file()
    Path(capture.LIVE_STATE).write_text(json.dumps({**state, "reason": "because"}))
    assert rig.restart().reason is None
    assert rig.live.allowed is False


def test_a_state_that_cannot_be_saved_is_said_once_a_minute_and_tried_again(
    rig: Rig, said: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    good = capture.LIVE_STATE
    monkeypatch.setattr(capture, "LIVE_STATE", str(Path(good).parent / "gone" / "state"))
    rig.live.deny()
    assert rig.live.dirty is True
    rig.tick(1.0)
    rig.tick(1.0)
    assert sum("state not saved" in line for line in said) == 1
    assert rig.live.allowed is False  # in force all the same
    monkeypatch.setattr(capture, "LIVE_STATE", good)
    rig.tick(1.0)
    assert rig.live.dirty is False
    assert state_file()["allowed"] is False


# --- a new secret
def test_a_new_secret_ends_the_viewing_that_runs_on_the_old_one(rig: Rig) -> None:
    """``--live-rotate`` after the address leaked: whoever watches with the old one is cut off."""
    Path(capture.LIVE_SECRET).write_text(SECRET + "\n", encoding="ascii")
    rig.watch()
    rig.run(3)
    assert rig.live.key == SECRET
    capture._new_secret()
    rig.tick(0.25)
    assert not rig.live.camera
    assert rig.pipe.calls == ["start", "stop asked", "stop"]
    assert rig.live.end_reason == "ended"
    assert rig.live.clients == {}
    rig.watch()  # live view itself stays allowed
    rig.run(3)
    assert rig.live.camera


def test_a_secret_replaced_between_a_request_and_the_managers_next_look_ends_the_viewing(
    rig: Rig,
) -> None:
    Path(capture.LIVE_SECRET).write_text(SECRET + "\n", encoding="ascii")
    _cid, _gen, why = rig.live.join(SECRET)  # the request was checked against this one
    assert why is None
    capture._new_secret()
    rig.tick()
    assert not rig.live.session
    assert rig.live.end_reason == "ended"
    assert rig.pipes == []


def test_a_secret_file_that_went_missing_ends_the_viewing(rig: Rig) -> None:
    Path(capture.LIVE_SECRET).write_text(SECRET + "\n", encoding="ascii")
    rig.watch()
    os.unlink(capture.LIVE_SECRET)
    rig.tick(0.25)
    assert not rig.live.camera
    assert rig.live.end_reason == "ended"


# --- can this panel do it: looked up by the manager, while nothing has the camera
@pytest.fixture
def unprobed(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> Rig:
    """A ``Live`` as the service makes it: whether the panel can do it is not yet known."""
    rig.live.support, rig.live.final = "unknown", False
    rig.live.pictures = {}
    rig.locks, rig.lock_error = [], ""

    def lock_memory() -> str:
        rig.locks.append(f"{len(rig.pipes)} camera runs so far")
        return rig.lock_error

    monkeypatch.setattr(capture, "_lock_memory", lock_memory)
    return rig


def test_the_first_tick_finds_the_camera_locks_the_memory_and_makes_the_secret(
    unprobed: Rig, camera: LivePanel, said: list[str]
) -> None:
    rig = unprobed
    announced: list[str] = []
    rig.live.mqtt = SimpleNamespace(
        announce_live=lambda: announced.append(rig.live.support), publish_live=lambda p: None
    )
    assert rig.live.snapshot()["state"] == "unsupported"
    assert not Path(capture.LIVE_SECRET).exists()
    before = set(threading.enumerate())
    rig.tick()
    threads_joined(before)  # the status pictures are made in a thread of their own
    assert rig.live.support == "yes"
    assert rig.locks == ["0 camera runs so far"]
    assert len(capture._live_secret()) == 43
    assert camera.commands[:3] == [*I350_LOOKUP, [*SENSOR, "--set-ctrl=exposure=10240"]]
    assert rig.live.pictures.keys() == capture.LIVE_TEXT.keys()
    assert announced == ["yes"]  # the switch can now be offered
    assert "live view: ready (60 s per viewing, 10 fps, 640x360)" in said
    assert notice() == "idle"
    camera.commands.clear()
    rig.tick(3600.0)
    assert camera.commands == []  # decided: never looked up again
    assert rig.locks == ["0 camera runs so far"]


def test_memory_that_cannot_be_locked_means_no_live_view(
    unprobed: Rig, camera: LivePanel, said: list[str]
) -> None:
    """Pictures of the room could be paged out to the swap file on the panel's flash."""
    rig = unprobed
    rig.lock_error = "Operation not permitted"
    rig.tick()
    assert rig.live.support == "no"
    assert rig.live.snapshot()["state"] == "unsupported"
    assert said[-1] == (
        "live view: not supported on this panel (memory cannot be locked: Operation not permitted)"
    )
    assert rig.live.join() == (None, None, "wait")
    assert rig.live.allow("ha") is False
    assert not Path(capture.LIVE_SECRET).exists()
    assert rig.live.painter is None
    assert notice() == "unsupported"
    rig.tick(10.0)
    assert rig.pipes == []


def test_an_existing_secret_is_kept_and_a_camera_found_streaming_is_said(
    unprobed: Rig, said: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    Path(capture.LIVE_SECRET).write_text(SECRET + "\n")
    monkeypatch.setattr(capture, "_stream_state", lambda cam: "stream on")
    before = set(threading.enumerate())
    unprobed.tick()
    threads_joined(before)
    assert capture._live_secret() == SECRET
    assert "live view: the camera is streaming at start; something else has it" in said


def test_a_shutdown_waits_for_the_status_pictures_to_be_done(unprobed: Rig) -> None:
    before = set(threading.enumerate())
    may_end = threading.Event()
    unprobed.live.make_pictures = lambda: may_end.wait(5)
    unprobed.tick()
    assert unprobed.live.painter.is_alive()
    threading.Timer(0.1, may_end.set).start()
    unprobed.live.shutdown()
    assert not unprobed.live.painter.is_alive()
    threads_joined(before)


def test_a_sensor_without_an_exposure_control_is_not_asked_to_reset_it(
    unprobed: Rig, camera: LivePanel
) -> None:
    camera.controls = "\n".join(
        line for line in camera.controls.splitlines() if " exposure " not in line
    )
    before = set(threading.enumerate())
    unprobed.tick()
    threads_joined(before)
    assert unprobed.live.support == "yes"
    assert camera.sensor_commands() == []


def test_a_secret_that_cannot_be_written_is_said_and_live_view_answers_nobody(
    unprobed: Rig, said: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    var = Path(capture.LIVE_SECRET).parent
    monkeypatch.setattr(capture, "LIVE_SECRET", str(var / "capture-live-state" / "secret"))
    Path(capture.LIVE_STATE).write_text('{"allowed": true}')  # a file where a directory is needed
    before = set(threading.enumerate())
    unprobed.tick()
    threads_joined(before)
    assert any("the secret could not be written" in line for line in said)
    assert capture._live_secret() == ""


def test_an_undecided_lookup_is_repeated_once_a_minute_and_when_a_viewer_asks(
    unprobed: Rig, camera: LivePanel, said: list[str]
) -> None:
    rig = unprobed
    camera.failing.add("media-ctl")
    rig.tick()
    assert rig.live.support == "unknown"
    assert said[-1] == "live view: not ready (the camera could not be read)"
    assert rig.live.still_key() == "wait"
    lookups = len(camera.commands)
    rig.tick(30.0)
    rig.tick(29.0)
    assert len(camera.commands) == lookups  # not at every tick
    rig.tick(1.0)
    assert len(camera.commands) == 2 * lookups
    assert len(said) == 1  # nothing changed, nothing said
    assert rig.live.check() == "wait"  # a viewer: told to try again, and it is looked up now
    rig.tick(1.0)
    assert len(camera.commands) == 3 * lookups
    camera.failing.clear()
    before = set(threading.enumerate())
    rig.live.check()
    rig.tick(1.0)
    threads_joined(before)
    assert rig.live.support == "yes"
    assert rig.live.check() is None


def test_a_panel_with_no_camera_device_is_asked_again_later_but_runs_no_command(
    unprobed: Rig, camera: LivePanel, said: list[str]
) -> None:
    rig = unprobed
    camera.media = {}
    for _ in range(5):
        rig.tick(60.0)
    assert rig.live.support == "no"
    assert rig.live.final is False
    assert camera.commands == []
    assert said == ["live view: not supported on this panel (no media device)"]
    assert not Path(capture.LIVE_SECRET).exists()
    assert rig.locks == []


def test_the_lookup_waits_for_a_snapshot_and_the_recorder_waits_for_the_lookup(
    unprobed: Rig, camera: LivePanel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Redone in the middle of a capture it could change the camera stack under it."""
    rig = unprobed
    rig.rec.state, rig.rec.kind = "processing", "snapshot"
    rig.tick()
    assert camera.commands == []
    assert rig.live.support == "unknown"
    rig.rec.state, rig.rec.kind = "idle", None
    during: list[Any] = []
    real = capture._live_support

    def lookup() -> Any:
        during.append(rig.rec.start("snapshot"))
        during.append(rig.rec.preview_frame())
        return real()

    monkeypatch.setattr(capture, "_live_support", lookup)
    before = set(threading.enumerate())
    rig.tick()
    threads_joined(before)
    assert during == [(False, "busy"), (409, {})]
    assert rig.live.probing is False
    assert rig.live.support == "yes"


def test_a_lookup_that_raises_does_not_leave_the_recorder_locked_out(
    unprobed: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> Any:
        raise RuntimeError("lookup failed")

    monkeypatch.setattr(capture, "_live_support", broken)
    with pytest.raises(RuntimeError):
        unprobed.tick()
    assert unprobed.live.probing is False


def test_a_broker_that_fails_at_the_announcement_is_only_said(
    unprobed: Rig, camera: LivePanel, said: list[str]
) -> None:
    def broken() -> None:
        raise RuntimeError("not connected")

    camera.media = {}
    unprobed.live.mqtt = SimpleNamespace(announce_live=broken, publish_live=lambda p: None)
    unprobed.tick()
    assert "live view: mqtt: not connected" in said


def test_the_web_ui_is_never_looked_up_at_all(rig: Rig, camera: LivePanel) -> None:
    live = capture.Live(
        rig.rec, clock=rig.clock, wall=rig.clock.wall, no="the web UI has no camera notice"
    )
    camera.commands.clear()
    live.tick(rig.clock.now)
    assert (live.support, live.final) == ("no", True)
    assert live.max == float(capture.LIVE_MAX)
    assert camera.commands == []
    assert live.snapshot()["state"] == "unsupported"
    assert live.join() == (None, None, "wait")


# ---------- sharing the one camera ----------
def _no_worker(rig: Rig) -> None:
    """The recorder's worker thread does nothing here: what is tested is who gets the camera."""
    rig.rec._run = lambda target: None


def _free(rig: Rig) -> None:
    rig.rec.state, rig.rec.kind = "idle", None


@pytest.mark.parametrize("phase", ["starting", "live", "stopping"])
def test_snapshot_clip_and_preview_answer_busy_during_a_viewing(rig: Rig, phase: str) -> None:
    before = set(threading.enumerate())
    _no_worker(rig)
    answers: list[Any] = []

    def ask() -> bool:
        answers.extend(
            [rig.rec.start("snapshot"), rig.rec.start("video", "ha"), rig.rec.preview_frame()]
        )
        return True

    cid = rig.viewer()
    rig.tick()
    if phase == "starting":
        ask()
    else:
        rig.live.seen()
        rig.tick(2.0)
        if phase == "live":
            ask()
        else:
            rig.pipe.stop = ask  # asked while the pipeline is being stopped; "the camera is off"
            rig.live.leave(cid)
            rig.run(3)
            assert not rig.live.session
    assert answers == [(False, "busy"), (False, "busy"), (409, {})]
    assert rig.rec.state == "idle"
    assert rig.rec.last_ha == 0.0  # a refused command from Home Assistant uses up no rate limit
    threads_joined(before)


def test_a_voice_clip_starts_during_a_viewing(rig: Rig) -> None:
    before = set(threading.enumerate())
    _no_worker(rig)
    rig.watch()
    assert rig.rec.start("audio") == (True, "")
    assert rig.rec.state == "recording"
    rig.run(3)
    assert rig.live.camera  # and the viewing goes on
    threads_joined(before)


def test_snapshot_clip_and_preview_work_again_after_a_viewing(rig: Rig, files: Path) -> None:
    before = set(threading.enumerate())
    _no_worker(rig)
    cid = rig.watch()
    rig.run(3)
    rig.live.leave(cid)
    rig.run(3)
    assert rig.rec.start("snapshot") == (True, "")
    _free(rig)
    assert rig.rec.start("video") == (True, "")
    _free(rig)
    still = files / "run" / "preview.jpg"

    def snapshot() -> tuple[str, str, int]:
        still.write_bytes(jpeg("preview"))
        return str(still), "jpg", 0

    rig.rec._snapshot = snapshot
    code, body = rig.rec.preview_frame()
    assert code == 200
    assert body["jpeg"]
    threads_joined(before)


def test_without_live_view_the_recorder_asks_nobody(rig: Rig) -> None:
    """``CAPTURE_LIVE_VIEW`` unset: there is no ``Live``, and the recorder is as it always was."""
    before = set(threading.enumerate())
    rec = capture.Recorder(SimpleNamespace(), lambda *_: None)
    rec._run = lambda target: None
    assert rec.live is None
    assert rec.status()["live"] is None
    assert rec.start("snapshot") == (True, "")
    assert rec.start("video") == (False, "busy")
    threads_joined(before)


def test_the_recorders_status_carries_the_live_view_for_the_panels_ui(rig: Rig) -> None:
    Path(capture.LIVE_SECRET).write_text(SECRET + "\n")
    rig.watch()
    rig.run(10)
    status = rig.rec.status()
    assert status["live"] == {
        "state": "live",
        "allowed": True,
        "viewers": 1,
        "left": 50,
        "max": 60,
        "reason": None,
        "blocked_for": 0,
    }
    assert SECRET not in json.dumps(status)
