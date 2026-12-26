"""The Capture service finds the panel camera and its encoders instead of assuming the i.MX6 ones.

The i.MX6 panels have the sensor on ``/dev/video0`` (mxc_v4l2: input 1 switches it on, and frame
rate and gain are controls of that node) and the VPU encoders. The i350 has the same sensor behind
a media-controller pipeline (sensor -> seninf -> camsv -> ``/dev/video0``) whose pads must be given
the sensor's format before the stream starts, the sensor's controls on its own sub-device, and V4L2
and software encoders. The listings below are ``media-ctl -p`` and ``v4l2-ctl -l`` as read from an
i350 (Brilliant OS v26.12.02.1); the i.MX6 commands are the ones the service has always run.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("capture", ROOT / "kiosk" / "ha-kiosk-capture.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


capture = _load()

I350_CAMERA_MEDIA = """\
Media controller API version 5.15.42

Media device information
------------------------
driver          mtk-seninf
model           mtk-camsys-3.0
serial
bus info        platform:15040000.seninf
hw revision     0x0
driver version  5.15.42

Device topology
- entity 1: 15040000.seninf (8 pads, 2 links)
            type V4L2 subdev subtype Unknown flags 0
            device node name /dev/v4l-subdev0
\tpad0: Sink
\t\t[fmt:SGRBG10_1X10/1920x1080 field:none colorspace:srgb quantization:full-range]
\t\t<- "ov9732_mipi 2-0036":0 [ENABLED,IMMUTABLE]
\tpad1: Sink
\t\t[fmt:SGRBG10_1X10/1920x1080 field:none colorspace:srgb quantization:full-range]
\tpad2: Sink
\t\t[fmt:SGRBG10_1X10/1920x1080 field:none colorspace:srgb quantization:full-range]
\tpad3: Sink
\t\t[fmt:SGRBG10_1X10/1920x1080 field:none colorspace:srgb quantization:full-range]
\tpad4: Source
\t\t[fmt:SGRBG10_1X10/1920x1080 field:none colorspace:srgb quantization:full-range]
\t\t-> "15050000.camsv":0 [ENABLED,IMMUTABLE]
\tpad5: Source
\t\t[fmt:SGRBG10_1X10/1920x1080 field:none colorspace:srgb quantization:full-range]
\tpad6: Source
\t\t[fmt:SGRBG10_1X10/1920x1080 field:none colorspace:srgb quantization:full-range]
\tpad7: Source
\t\t[fmt:SGRBG10_1X10/1920x1080 field:none colorspace:srgb quantization:full-range]

- entity 10: 15050000.camsv (2 pads, 2 links)
             type V4L2 subdev subtype Unknown flags 0
             device node name /dev/v4l-subdev1
\tpad0: Sink
\t\t[fmt:SGRBG10_1X10/1920x1080 field:none colorspace:srgb quantization:full-range]
\t\t<- "15040000.seninf":4 [ENABLED,IMMUTABLE]
\tpad1: Source
\t\t[fmt:SGRBG10_1X10/1920x1080 field:none colorspace:srgb quantization:full-range]
\t\t-> "15050000.camsv video stream":0 [ENABLED,IMMUTABLE]

- entity 13: 15050000.camsv video stream (1 pad, 1 link)
             type Node subtype V4L flags 0
             device node name /dev/video0
\tpad0: Sink
\t\t<- "15050000.camsv":1 [ENABLED,IMMUTABLE]

- entity 21: ov9732_mipi 2-0036 (1 pad, 1 link)
             type V4L2 subdev subtype Sensor flags 0
             device node name /dev/v4l-subdev2
\tpad0: Source
\t\t[fmt:SBGGR8_1X8/1280x720 field:none colorspace:srgb xfer:srgb ycbcr:601
\t\t crop.bounds:(0,0)/1280x720
\t\t crop:(0,0)/1280x720]
\t\t-> "15040000.seninf":0 [ENABLED,IMMUTABLE]
"""

I350_SCALER_MEDIA = """\
Media controller API version 5.15.42

Media device information
------------------------
driver          mtk-mdp
model           mtk-mdp
serial
bus info        platform:14004000.mdp_rdma0
hw revision     0x0
driver version  5.15.42

Device topology
- entity 1: mtk-mdp:m2m-source (1 pad, 1 link)
            type Node subtype V4L flags 0
            device node name /dev/video3
\tpad0: Source
\t\t-> "mtk-mdp:m2m-proc":0 [ENABLED,IMMUTABLE]

- entity 3: mtk-mdp:m2m-proc (2 pads, 2 links)
            type Node subtype Unknown flags 0
\tpad0: Sink
\t\t<- "mtk-mdp:m2m-source":0 [ENABLED,IMMUTABLE]
\tpad1: Source
\t\t-> "mtk-mdp:m2m-sink":0 [ENABLED,IMMUTABLE]

- entity 6: mtk-mdp:m2m-sink (1 pad, 1 link)
            type Node subtype V4L flags 0
            device node name /dev/video3
\tpad0: Sink
\t\t<- "mtk-mdp:m2m-proc":1 [ENABLED,IMMUTABLE]
"""

I350_SENSOR_CONTROLS = """\

User Controls

                    red_balance 0x0098090e (int)    : min=16 max=1023 step=1 default=1023 value=1023 flags=slider
                   blue_balance 0x0098090f (int)    : min=16 max=1023 step=1 default=994 value=994 flags=slider
                          gamma 0x00980910 (int)    : min=16 max=1023 step=1 default=562 value=562 flags=slider
                       exposure 0x00980911 (int)    : min=40 max=12992 step=1 default=10240 value=10240
                           gain 0x00980913 (int)    : min=16 max=248 step=1 default=32 value=32
                horizontal_flip 0x00980914 (bool)   : default=0 value=0
                  vertical_flip 0x00980915 (bool)   : default=0 value=0
                frame_frequency 0x00981a70 (int)    : min=5 max=30 step=1 default=30 value=30

Camera Controls

                  auto_exposure 0x009a0901 (menu)   : min=0 max=1 default=0 value=0 (Auto Mode)
             camera_orientation 0x009a0922 (menu)   : min=0 max=1 default=0 value=0 (Front) flags=read-only
         camera_sensor_rotation 0x009a0923 (int)    : min=0 max=270 step=90 default=0 value=0 flags=read-only

Image Source Controls

              vertical_blanking 0x009e0901 (int)    : min=4 max=4 step=1 default=4 value=4
            horizontal_blanking 0x009e0902 (int)    : min=11 max=11 step=1 default=11 value=11
                  analogue_gain 0x009e0903 (int)    : min=16 max=248 step=1 default=32 value=32

Image Processing Controls

                     pixel_rate 0x009f0902 (int64)  : min=36000000 max=36000000 step=1 default=36000000 value=36000000 flags=read-only
                   test_pattern 0x009f0903 (menu)   : min=0 max=1 default=0 value=0 (Disabled)
"""

# What the tests that are not about the white balance have: a sensor without those three controls.
I350_PLAIN_CONTROLS = "\n".join(
    line
    for line in I350_SENSOR_CONTROLS.split("\n")
    if not re.search(r"^ *(red_balance|blue_balance|gamma) ", line)
)

FRAME = 1280 * 720
I350_CAMERA = {
    "media": "/dev/media0",
    "video": "/dev/video0",
    "sensor": "/dev/v4l-subdev2",
    "code": "SBGGR8_1X8",
    "pads": [
        ("ov9732_mipi 2-0036", 0),
        ("15040000.seninf", 0),
        ("15040000.seninf", 4),
        ("15050000.camsv", 0),
        ("15050000.camsv", 1),
    ],
}
PAD_FORMAT = "[fmt:SBGGR8_1X8/1280x720 field:none]"
I350_PADS = [
    "media-ctl",
    "-d",
    "/dev/media0",
    "-V",
    f'"ov9732_mipi 2-0036":0 {PAD_FORMAT}, "15040000.seninf":0 {PAD_FORMAT}, '
    f'"15040000.seninf":4 {PAD_FORMAT}, "15050000.camsv":0 {PAD_FORMAT}, '
    f'"15050000.camsv":1 {PAD_FORMAT}',
]
I350_LOOKUP = [
    ["media-ctl", "-d", "/dev/media0", "-p"],
    ["v4l2-ctl", "-d", "/dev/v4l-subdev2", "-l"],
]


def _i350_sensor(fps: int, gain: int) -> list[str]:
    return ["v4l2-ctl", "-d", "/dev/v4l-subdev2", f"--set-ctrl=frame_frequency={fps},gain={gain}"]


def _i350_stream(skip: int, count: int, raw: Path) -> list[str]:
    return [
        "v4l2-ctl",
        "-d",
        "/dev/video0",
        "--set-fmt-video=width=1280,height=720,pixelformat=BA81",
        "--stream-mmap",
        f"--stream-skip={skip}",
        f"--stream-count={count}",
        f"--stream-to={raw}",
    ]


def _imx6_stream(fps: int, gain: int, skip: int, count: int, raw: Path) -> list[str]:
    return [
        "v4l2-ctl",
        "-d",
        "/dev/video0",
        "--set-input=1",
        "--set-fmt-video=width=1280,height=720,pixelformat=BA81",
        f"--set-ctrl=frame_rate={fps}",
        f"--set-ctrl=gain={gain}",
        "--stream-mmap",
        f"--stream-skip={skip}",
        f"--stream-count={count}",
        f"--stream-to={raw}",
    ]


IMX6_OFF = [
    "v4l2-ctl",
    "-d",
    "/dev/video0",
    "--set-input=0",
    "--set-fmt-video=width=1280,height=720,pixelformat=BA81",
    "--set-ctrl=frame_rate=30",
    "--set-ctrl=gain=32",
]


def _debayer(fps: int, raw: Path, *rest: str) -> list[str]:
    return [
        "gst-launch-1.0",
        "-q",
        "filesrc",
        f"location={raw}",
        f"blocksize={FRAME}",
        "!",
        f"video/x-bayer,format=bggr,width=1280,height=720,framerate={fps}/1",
        "!",
        "bayer2yuv",
        *rest,
    ]


def _clip_frames(fps: int) -> list[str]:
    """The half-size frames of a clip, stamped for the muxer (the same on both panels)."""
    return [
        "downsample=1",
        "!",
        "videoconvert",
        "!",
        "video/x-raw,format=NV12",
        "!",
        "queue",
        "!",
        "rawvideoparse",
        "use-sink-caps=false",
        "format=nv12",
        "width=640",
        "height=360",
        f"framerate={fps}/1",
        "!",
    ]


class _Finished:
    """A child process that has already exited."""

    returncode = 0

    def poll(self) -> int:
        return 0

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def communicate(self, timeout: float | None = None) -> tuple[None, bytes]:
        return None, b""

    def terminate(self) -> None:
        """Nothing left to stop."""

    def kill(self) -> None:
        """Nothing left to stop."""


class FakePanel:
    """Stands in for the panel's media devices, v4l2-ctl, media-ctl and gst-launch-1.0.

    ``media`` maps each media device to its ``media-ctl -p`` listing (none on an i.MX6).
    Streaming writes whole frames of ``level``; ``gst-launch-1.0`` writes its output file.
    """

    def __init__(self, media: dict[str, str] | None = None, level: int = 105) -> None:
        self.media = media or {}
        self.level = level
        self.controls = I350_PLAIN_CONTROLS
        self.frame = b""  # a raw frame that is not all of one level
        self.failing: set[str] = set()  # commands that exit 1
        self.failing_args: set[str] = set()  # and those with an argument that starts like this
        self.missing: set[str] = set()  # commands that are not installed
        self.streaming = True  # False: the stream does not start (exit 0 and an empty file)
        self.commands: list[list[str]] = []
        self.encoded: list[bytes] = []  # the raw frames each encoder was given

    def glob(self, pattern: str) -> list[str]:
        assert pattern == "/dev/media*"
        return list(self.media)

    def _execute(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        self.commands.append(list(argv))
        if argv[0] in self.missing:
            raise FileNotFoundError(argv[0])
        if argv[0] in self.failing or any(a.startswith(tuple(self.failing_args)) for a in argv):
            return subprocess.CompletedProcess(argv, 1, "", f"{argv[0]}: refused\n")
        out = ""
        if argv[:2] == ["media-ctl", "-d"] and argv[3] == "-p":
            out = self.media[argv[2]]
        elif argv[0] == "v4l2-ctl" and argv[-1] == "-l":
            out = self.controls
        elif argv[0] == "v4l2-ctl" and argv[-1].startswith("--stream-to="):
            count = next(int(a.split("=")[1]) for a in argv if a.startswith("--stream-count="))
            frames = count if self.streaming else 0
            Path(argv[-1].split("=", 1)[1]).write_bytes(
                (self.frame or bytes([self.level]) * FRAME) * frames
            )
        elif argv[0] == "gst-launch-1.0":
            raw = next(a.split("=", 1)[1] for a in argv if a.startswith("location="))
            self.encoded.append(Path(raw).read_bytes())
            Path(argv[-1].split("=", 1)[1]).write_bytes(b"encoded")
        return subprocess.CompletedProcess(argv, 0, out, "")

    def run(self, argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        return self._execute(argv)

    def popen(self, argv: list[str], **_: Any) -> _Finished:
        self._execute(argv)
        return _Finished()

    def streams(self) -> list[list[str]]:
        return [c for c in self.commands if c[-1].startswith("--stream-to=")]


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch) -> FakePanel:
    """An i.MX6 panel (no media device) until the test gives it some."""
    fake = FakePanel()
    monkeypatch.setattr(capture, "_camera_found", [])
    monkeypatch.setattr(capture, "_white_last", [])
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
    return fake


@pytest.fixture
def i350(panel: FakePanel) -> FakePanel:
    panel.media = {"/dev/media0": I350_CAMERA_MEDIA, "/dev/media1": I350_SCALER_MEDIA}
    return panel


@pytest.fixture
def recorder(tmp_path: Path) -> Any:
    clips = SimpleNamespace(tmp_path=lambda ext: str(tmp_path / f"clip.{ext}"))
    rec = capture.Recorder(clips, lambda *_: None)
    rec.max = 2.0
    return rec


# ---------- finding the camera ----------
def test_the_i350_camera_is_found_by_following_the_links_from_the_sensor() -> None:
    route = capture._media_route(capture._media_graph(I350_CAMERA_MEDIA))
    assert route == {k: v for k, v in I350_CAMERA.items() if k != "media"}


def test_a_media_device_without_a_sensor_is_not_a_camera() -> None:
    assert capture._media_route(capture._media_graph(I350_SCALER_MEDIA)) is None
    assert capture._media_route(capture._media_graph("")) is None


def test_a_newer_media_ctl_that_also_counts_routes_is_understood() -> None:
    """As the current v4l-utils prints it: sub-devices count their routes, a pad's format names
    its stream, and the pad directions are in capitals."""
    listing = (
        I350_CAMERA_MEDIA.replace(" links)", " links, 0 routes)")
        .replace(
            "(1 pad, 1 link)\n             type V4L2",
            "(1 pad, 1 link, 0 routes)\n             type V4L2",
        )
        .replace("[fmt:", "[stream:0 fmt:")
        .replace(": Sink", ": SINK")
        .replace(": Source", ": SOURCE")
    )
    assert listing.count("routes)") == 3  # the three sub-devices, not the capture node
    assert listing.count("[stream:0 fmt:") == 11
    route = capture._media_route(capture._media_graph(listing))
    assert route == {k: v for k, v in I350_CAMERA.items() if k != "media"}


def test_the_format_of_a_pad_is_the_one_of_its_first_stream() -> None:
    listing = I350_CAMERA_MEDIA.replace(
        "\t\t[fmt:SBGGR8_1X8/1280x720 field:none colorspace:srgb xfer:srgb",
        "\t\t[stream:0 fmt:SBGGR8_1X8/1280x720 field:none]\n"
        "\t\t[stream:1 fmt:METADATA_8/16x1 field:none colorspace:srgb xfer:srgb",
    )
    assert capture._media_route(capture._media_graph(listing))["code"] == "SBGGR8_1X8"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # the sensor's link is switched off
        ('-> "15040000.seninf":0 [ENABLED,IMMUTABLE]', '-> "15040000.seninf":0 []'),
        # the link leads to something the listing does not have
        ('-> "15040000.seninf":0 [ENABLED', '-> "elsewhere":0 [ENABLED'),
        # the chain ends in a bridge instead of a capture node
        ('-> "15050000.camsv video stream":0 [ENABLED,IMMUTABLE]', ""),
        # the chain runs in a circle
        ('-> "15050000.camsv video stream":0 [ENABLED', '-> "15040000.seninf":0 [ENABLED'),
        # the capture node has no device file
        ("             device node name /dev/video0\n", ""),
        # the sensor has no device file to set its controls on
        ("             device node name /dev/v4l-subdev2\n", ""),
    ],
)
def test_a_sensor_that_does_not_reach_a_capture_node_is_not_a_camera(old: str, new: str) -> None:
    assert old in I350_CAMERA_MEDIA
    assert capture._media_route(capture._media_graph(I350_CAMERA_MEDIA.replace(old, new))) is None


def test_the_sensor_controls_are_read_with_their_ranges(i350: FakePanel) -> None:
    controls = capture._sensor_controls("/dev/v4l-subdev2")
    assert controls["gain"] == {"min": 16, "max": 248, "default": 32}
    assert controls["frame_frequency"] == {"min": 5, "max": 30, "default": 30}
    assert controls["horizontal_flip"] == {"default": 0}
    assert i350.commands == [["v4l2-ctl", "-d", "/dev/v4l-subdev2", "-l"]]


def test_the_i350_camera_is_looked_up_once(i350: FakePanel) -> None:
    camera = capture._camera()
    assert {k: camera[k] for k in I350_CAMERA} == I350_CAMERA
    assert camera["ctrls"]["gain"]["max"] == 248
    assert capture._camera() is camera
    assert i350.commands == I350_LOOKUP  # the scaler's media device was never needed


def test_the_camera_is_found_whichever_media_device_it_is(panel: FakePanel) -> None:
    panel.media = {"/dev/media0": I350_SCALER_MEDIA, "/dev/media1": I350_CAMERA_MEDIA}
    assert capture._camera()["media"] == "/dev/media1"
    assert panel.commands[:2] == [
        ["media-ctl", "-d", "/dev/media0", "-p"],
        ["media-ctl", "-d", "/dev/media1", "-p"],
    ]


def test_an_imx6_panel_runs_nothing_to_find_its_camera(panel: FakePanel) -> None:
    assert capture._camera() is None
    assert capture._camera() is None
    assert panel.commands == []


def test_a_media_device_that_is_not_a_camera_leaves_the_imx6_stack(panel: FakePanel) -> None:
    panel.media = {"/dev/media0": I350_SCALER_MEDIA}
    assert capture._camera() is None
    assert capture._camera() is None
    assert panel.commands == [["media-ctl", "-d", "/dev/media0", "-p"]]  # asked once


@pytest.mark.parametrize("broken", ["missing", "failing"])  # not installed; exits 1
def test_a_media_device_that_cannot_be_read_is_asked_again(
    i350: FakePanel, recorder: Any, broken: str
) -> None:
    setattr(i350, broken, {"media-ctl"})
    assert capture._camera() is None
    setattr(i350, broken, set())
    assert capture._camera() is None  # not in the middle of a capture
    recorder._snapshot()  # the next capture asks again, and finds it
    assert capture._camera()["video"] == "/dev/video0"
    assert i350.streams()[0][:3] == ["v4l2-ctl", "-d", "/dev/video0"]
    assert "--set-input=1" not in i350.streams()[0]


@pytest.mark.parametrize("kind", ["_snapshot", "_video"])
@pytest.mark.parametrize(("failing", "lookups"), [("-l", 1), ("-p", 2)])
def test_a_lookup_that_fails_is_repeated_once_for_each_capture_not_at_every_step(
    i350: FakePanel, recorder: Any, failing: str, lookups: int, kind: str
) -> None:
    """The sensor's controls cannot be listed; or neither of the two media devices can be read."""
    i350.failing_args = {failing}
    for captures in (1, 2):
        if (failing, kind) == ("-l", "_video"):
            with pytest.raises(RuntimeError, match="the sensor's frame rate cannot be set"):
                recorder._video()
        else:
            getattr(recorder, kind)()
        asked = [c for c in i350.commands if c[0] == "media-ctl" and c[-1] == "-p"]
        assert len(asked) == captures * lookups


# ---------- i.MX6: the commands the service has always run ----------
def test_an_imx6_snapshot_runs_the_same_commands_as_before(
    panel: FakePanel, recorder: Any, tmp_path: Path
) -> None:
    jpg, raw = tmp_path / "clip.jpg", tmp_path / "clip.raw"
    assert recorder._snapshot() == (str(jpg), "jpg", 0)
    assert panel.commands == [
        _imx6_stream(30, 32, 2, 1, raw),  # metered: bright enough at the default gain
        _imx6_stream(30, 32, 3, 1, raw),
        IMX6_OFF,
        [*_debayer(30, raw), "!", "imxvpuenc_jpeg", "!", "filesink", f"location={jpg}"],
        IMX6_OFF,
    ]
    assert jpg.read_bytes() == b"encoded"
    assert not raw.exists()


def test_an_imx6_clip_runs_the_same_commands_as_before(
    panel: FakePanel, recorder: Any, tmp_path: Path
) -> None:
    mp4, raw = tmp_path / "clip.mp4", tmp_path / "clip.raw"
    assert recorder._video() == (str(mp4), "mp4", 2.0)
    encode = [
        *_debayer(5, raw),
        *_clip_frames(5),
        "videocrop",
        "bottom=8",
        "!",
        "videoconvert",
        "!",
        "video/x-raw,format=NV12,width=640,height=352",
        "!",
        "imxvpuenc_h264",
        "!",
        "h264parse",
        "!",
        "mp4mux",
        "!",
        "filesink",
        f"location={mp4}",
    ]
    assert panel.commands == [
        _imx6_stream(30, 32, 2, 1, raw),
        _imx6_stream(5, 32, 1, 10, raw),
        IMX6_OFF,
        encode,
        IMX6_OFF,
    ]


def test_an_imx6_dark_room_raises_the_gain_within_the_sensor_limits(
    panel: FakePanel, recorder: Any, tmp_path: Path
) -> None:
    panel.level = 4
    recorder._snapshot()
    raw = tmp_path / "clip.raw"
    assert panel.streams() == [
        _imx6_stream(30, 32, 2, 1, raw),
        _imx6_stream(30, 248, 2, 1, raw),  # 32 x 105 / 4, capped at 248
        _imx6_stream(30, 248, 3, 1, raw),
    ]


@pytest.mark.parametrize(
    ("level", "probes", "gain"),
    [
        (0, [32, 248], 248),  # black: straight to the highest gain
        (250, [32, 16], 16),  # too bright: down, but not below the lowest gain
        (93, [32], 32),  # within an eighth of the target (105 x 32 / 93 = 36): left alone
        (90, [32, 37, 43], 50),  # just outside it: followed
        (52, [32, 64, 129], 248),  # three probes at most; the third answer is used unmetered
    ],
)
def test_the_imx6_gain_search_is_the_one_it_always_was(
    panel: FakePanel, recorder: Any, tmp_path: Path, level: int, probes: list[int], gain: int
) -> None:
    """The fake room does not get brighter with the gain, so the search runs on."""
    panel.level = level
    recorder._snapshot()
    raw = tmp_path / "clip.raw"
    assert panel.streams() == [
        *[_imx6_stream(30, probe, 2, 1, raw) for probe in probes],
        _imx6_stream(30, gain, 3, 1, raw),
    ]


# ---------- i350: the recipe proven on the panel ----------
def test_an_i350_snapshot_sets_the_pads_and_the_sensor_before_each_stream(
    i350: FakePanel, recorder: Any, tmp_path: Path
) -> None:
    jpg, raw = tmp_path / "clip.jpg", tmp_path / "clip.raw"
    assert recorder._snapshot() == (str(jpg), "jpg", 0)
    assert i350.commands == [
        *I350_LOOKUP,
        I350_PADS,
        _i350_sensor(30, 32),
        _i350_stream(2, 1, raw),
        I350_PADS,
        _i350_sensor(30, 32),
        _i350_stream(3, 1, raw),
        _i350_sensor(30, 32),  # back to the sensor's defaults
        [*_debayer(30, raw), "!", "jpegenc", "!", "filesink", f"location={jpg}"],
        _i350_sensor(30, 32),
    ]
    assert jpg.read_bytes() == b"encoded"
    assert not raw.exists()


def test_an_i350_clip_uses_the_v4l2_encoder_on_whole_frames(
    i350: FakePanel, recorder: Any, tmp_path: Path
) -> None:
    mp4, raw = tmp_path / "clip.mp4", tmp_path / "clip.raw"
    assert recorder._video() == (str(mp4), "mp4", 2.0)
    encode = [
        *_debayer(5, raw),
        *_clip_frames(5),
        "videoconvert",
        "!",
        "video/x-raw,format=NV12",
        "!",
        "v4l2h264enc",
        "extra-controls=controls,video_bitrate=1000000,video_gop_size=10",
        "!",
        "video/x-h264,level=(string)3",
        "!",
        "h264parse",
        "!",
        "mp4mux",
        "!",
        "filesink",
        f"location={mp4}",
    ]
    assert i350.commands == [
        *I350_LOOKUP,
        I350_PADS,
        _i350_sensor(30, 32),
        _i350_stream(2, 1, raw),
        I350_PADS,
        _i350_sensor(5, 32),
        _i350_stream(2, 10, raw),  # two frames skipped: the first comes out black there
        _i350_sensor(30, 32),
        encode,
        _i350_sensor(30, 32),
    ]


def test_an_i350_dark_room_raises_the_gain_on_the_sensor(i350: FakePanel, recorder: Any) -> None:
    i350.level = 4
    i350.controls = I350_PLAIN_CONTROLS.replace("min=16 max=248", "min=16 max=200")
    recorder._snapshot()
    sensor = [c for c in i350.commands if c[-1].startswith("--set-ctrl=")]
    assert sensor == [
        _i350_sensor(30, 32),
        _i350_sensor(30, 200),  # this sensor's own limit, not the i.MX6 constant
        _i350_sensor(30, 200),
        _i350_sensor(30, 32),
        _i350_sensor(30, 32),
    ]


def test_the_sensors_own_defaults_and_lowest_gain_are_used(i350: FakePanel, recorder: Any) -> None:
    """Where the search starts and stops, and what is put back afterwards, are this sensor's
    values, not the i.MX6 constants (32, 16 and 30, which the i350's sensor happens to share)."""
    i350.level = 250
    i350.controls = I350_PLAIN_CONTROLS.replace(
        "min=16 max=248 step=1 default=32 value=32", "min=40 max=248 step=1 default=64 value=64"
    ).replace("min=5 max=30 step=1 default=30 value=30", "min=5 max=30 step=1 default=15 value=15")
    assert capture._gain_range() == (64, 40, 248)
    recorder._video()
    sensor = [c for c in i350.commands if c[-1].startswith("--set-ctrl=")]
    assert sensor == [
        _i350_sensor(30, 64),  # metered at the sensor's default gain
        _i350_sensor(30, 40),  # too bright: down to its lowest gain, not to 16
        _i350_sensor(5, 40),
        _i350_sensor(15, 64),  # its defaults put back
        _i350_sensor(15, 64),
    ]


def test_a_sensor_without_those_controls_is_left_alone(
    i350: FakePanel, recorder: Any, tmp_path: Path
) -> None:
    i350.controls = ""
    assert capture._gain_range() == (32, 16, 248)
    recorder._snapshot()
    raw = tmp_path / "clip.raw"
    assert i350.commands[2:6] == [
        I350_PADS,
        _i350_stream(2, 1, raw),
        I350_PADS,
        _i350_stream(3, 1, raw),
    ]
    assert not [c for c in i350.commands if c[-1].startswith("--set-ctrl=")]


def test_a_clip_is_refused_when_the_sensors_frame_rate_cannot_be_set(
    i350: FakePanel, recorder: Any, tmp_path: Path
) -> None:
    """Recorded at the sensor's 30 fps and stamped 5 fps it would play six times too slowly."""
    i350.controls = I350_SENSOR_CONTROLS.replace("frame_frequency", "something_else")
    with pytest.raises(RuntimeError, match="camera setup failed: the sensor's frame rate"):
        recorder._video()
    assert i350.streams() == []  # the camera was never switched on
    assert list(tmp_path.iterdir()) == []


def test_a_sensor_that_refuses_its_settings_stops_the_capture(
    i350: FakePanel, recorder: Any, tmp_path: Path
) -> None:
    capture._camera()
    i350.failing_args = {"--set-ctrl="}
    with pytest.raises(RuntimeError, match="camera setup failed: v4l2-ctl: refused"):
        recorder._video()
    assert i350.streams() == []
    assert list(tmp_path.iterdir()) == []


def test_controls_that_could_not_be_listed_are_asked_for_again(
    i350: FakePanel, recorder: Any
) -> None:
    """Kept, an empty list would make every later clip run at the wrong speed."""
    i350.failing_args = {"-l"}
    assert capture._camera()["ctrls"] == {}
    with pytest.raises(RuntimeError, match="camera setup failed: the sensor's frame rate"):
        recorder._video()
    i350.failing_args = set()
    assert capture._camera()["ctrls"] == {}  # not in the middle of a capture
    assert recorder._video()[1] == "mp4"  # the next capture asks again
    assert capture._camera()["ctrls"]["frame_frequency"]["default"] == 30
    lookups = len(i350.commands)
    recorder._snapshot()
    assert I350_LOOKUP[0] not in i350.commands[lookups:]  # and kept from now on


def test_a_sensor_that_names_its_frame_rate_like_the_imx6_is_set_too(i350: FakePanel) -> None:
    i350.controls = I350_SENSOR_CONTROLS.replace("frame_frequency", "frame_rate")
    capture._media_setup(1280, 720, 5, 40)
    assert i350.commands[-1] == [
        "v4l2-ctl",
        "-d",
        "/dev/v4l-subdev2",
        "--set-ctrl=frame_rate=5,gain=40",
    ]


def test_pads_that_refuse_the_format_stop_the_capture_with_the_reason(
    i350: FakePanel, recorder: Any, tmp_path: Path
) -> None:
    capture._camera()
    i350.failing = {"media-ctl"}
    with pytest.raises(RuntimeError, match="camera setup failed: media-ctl: refused"):
        recorder._snapshot()
    assert i350.streams() == []
    assert list(tmp_path.iterdir()) == []


def test_a_sensor_format_the_debayer_cannot_take_is_refused(i350: FakePanel, recorder: Any) -> None:
    i350.media["/dev/media0"] = I350_CAMERA_MEDIA.replace(
        "[fmt:SBGGR8_1X8/1280x720 field:none colorspace:srgb xfer:srgb",
        "[fmt:SGRBG10_1X10/1280x720 field:none colorspace:srgb xfer:srgb",
    )
    with pytest.raises(RuntimeError, match="unsupported camera format SGRBG10_1X10"):
        recorder._snapshot()
    assert i350.commands == [*I350_LOOKUP, _i350_sensor(30, 32)]  # no stream; defaults put back


@pytest.mark.parametrize("which", ["panel", "i350"])
def test_a_camera_that_returns_no_frame_is_an_error_on_both_panels(
    which: str, recorder: Any, request: pytest.FixtureRequest
) -> None:
    fake: FakePanel = request.getfixturevalue(which)
    fake.failing_args = {"--stream-to="}  # v4l2-ctl could not start the stream: no file
    with pytest.raises(RuntimeError, match="the camera returned no frame"):
        recorder._snapshot()
    assert len(fake.streams()) == 2  # the probe and the capture; the sensor took its settings
    assert not [c for c in fake.commands if c[0] == "gst-launch-1.0"]


@pytest.mark.parametrize(
    ("kind", "error"),
    [("_snapshot", "the camera returned no frame"), ("_video", "nothing was recorded")],
)
def test_an_i350_stream_that_does_not_start_is_an_error(
    i350: FakePanel, recorder: Any, tmp_path: Path, kind: str, error: str
) -> None:
    """As measured there: VIDIOC_STREAMON fails, v4l2-ctl still exits 0 and the file is empty."""
    i350.streaming = False
    with pytest.raises(RuntimeError, match=error):
        getattr(recorder, kind)()
    assert len(i350.streams()) == 2  # one probe, then the capture itself
    assert not [c for c in i350.commands if c[0] == "gst-launch-1.0"]
    assert i350.commands[-1] == _i350_sensor(30, 32)  # the sensor's defaults are put back
    assert list(tmp_path.iterdir()) == []


# ---------- the white balance ----------
OWN = (1023, 562, 994)  # the sensor's own balance


def raw_frame(red: float, green: float, blue: float) -> bytes:
    """A raw frame of one color, as the sensor lays it out: blue and green, green and red."""
    r, g, b = (min(255, round(v)) for v in (red, green, blue))
    return (bytes([b, g]) * 640 + bytes([g, r]) * 640) * 360


def seen_with(white: tuple[int, int, int], light: tuple[float, float, float]) -> bytes:
    """A gray wall in this light, with this balance of the sensor (4 is its black)."""
    return raw_frame(*(4 + 100 * w / own * v for w, own, v in zip(white, OWN, light, strict=True)))


LAMP = (1.5, 1.0, 0.75)  # as measured in a kitchen at 2700 K


def test_a_wall_in_lamp_light_becomes_neutral_and_then_stays_as_it_is() -> None:
    white = capture._white_next(OWN, seen_with(OWN, LAMP))
    assert max(white) == 1023  # nothing is cut off early
    b, g = seen_with(white, LAMP)[:2]
    r = seen_with(white, LAMP)[1281]
    assert max(r, g, b) - min(r, g, b) <= 2
    assert capture._white_next(white, seen_with(white, LAMP)) is None


@pytest.mark.parametrize(
    "frame",
    [
        raw_frame(8, 6, 5),  # noise in a dark room
        raw_frame(255, 200, 180),  # blown out
        raw_frame(106, 104, 102),  # close enough
        b"",
    ],
)
def test_a_picture_that_says_nothing_of_the_light_changes_no_balance(frame: bytes) -> None:
    assert capture._white_next(OWN, frame) is None


def test_a_room_painted_red_is_not_turned_gray() -> None:
    white = capture._white_next(OWN, raw_frame(220, 24, 24))
    assert white[0] / white[1] == pytest.approx(capture.WHITE_RED[0], rel=0.01)


def test_one_large_colored_thing_does_not_decide_for_the_room() -> None:
    wall, red = seen_with(OWN, LAMP), raw_frame(200, 40, 40)
    fifth = 1280 * 144
    white = capture._white_next(OWN, red[:fifth] + wall[fifth:])
    want = capture._white_next(OWN, wall)
    assert white == pytest.approx(want, rel=0.05)


@pytest.mark.parametrize("name", ["gamma", "green_balance"])  # the i350's driver, the i.MX6's
def test_the_green_gain_has_another_name_on_each_model(name: str) -> None:
    ctrls = {name: {"default": 562}, "red_balance": {"default": 1023}, "blue_balance": {}}
    cam = {"ctrls": ctrls}
    assert capture._white_text(cam) == f"red_balance=1023,{name}=562,blue_balance=994"
    assert capture._white_text(cam, (1, 2, 3)) == f"red_balance=1,{name}=2,blue_balance=3"
    del ctrls["red_balance"]  # a gamma of another sensor is left alone
    assert capture._white_text(cam) == ""


def test_a_snapshot_is_balanced_and_the_sensor_gets_its_own_back(
    i350: FakePanel, recorder: Any
) -> None:
    i350.controls, i350.frame = I350_SENSOR_CONTROLS, seen_with(OWN, LAMP)
    recorder._snapshot()
    white = capture._white_next(OWN, i350.frame)
    text = "red_balance={},gamma={},blue_balance={}".format
    last = max(i for i, c in enumerate(i350.commands) if c[-1].startswith("--stream-to="))
    before = [c[-1] for c in i350.commands[:last] if "red_balance" in c[-1]]
    assert before[:2] == [f"--set-ctrl={text(*OWN)}", f"--set-ctrl={text(*white)}"]
    assert i350.commands[-1][-1].endswith(f",{text(*OWN)}")
    assert capture._white_last  # where the next capture begins


# ---------- what the encoder is given ----------
@pytest.mark.parametrize("kind", ["_snapshot", "_video"])
@pytest.mark.parametrize("model", ["panel", "i350"])
@pytest.mark.parametrize(("level", "lifted"), [(30, True), (105, False)])
def test_a_dark_room_is_brightened_before_it_is_encoded(
    request: pytest.FixtureRequest, recorder: Any, kind: str, model: str, level: int, lifted: bool
) -> None:
    """Else a snapshot at night comes out nearly black, whatever the gain."""
    fake = request.getfixturevalue(model)
    fake.level = level
    getattr(recorder, kind)()
    (raw,) = fake.encoded
    want = capture._curve_table(capture._dark_curve(level))[level] if lifted else level
    assert (want > level) is lifted
    assert set(raw) == {want}


@pytest.mark.parametrize(("size", "frames"), [(25, 2), (20, 2), (9, 0), (0, 0), (None, 0)])
def test_the_part_of_a_frame_that_a_stop_leaves_is_cut_off(
    tmp_path: Path, size: int | None, frames: int
) -> None:
    raw = tmp_path / "clip.raw"
    if size is not None:
        raw.write_bytes(bytes(range(size)))
    assert capture._whole_frames(str(raw), 10) == frames
    if size is not None:
        assert raw.read_bytes() == bytes(range(10 * frames))
