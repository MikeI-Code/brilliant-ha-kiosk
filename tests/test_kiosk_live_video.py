"""Live camera video is built for the panel's own hardware H.264 decoder.

The i.MX6 panels decode with the VPU (``imxvpudec_h264``). The i350 panels have no ``imx*``
elements: their V4L2 decoder (``v4l2h264dec``) hands out frames in a tiled format that only
``v4l2convert`` reads. The UI cannot ask GStreamer what exists, so ``ha-kiosk-ui.sh`` does before
it starts the UI and leaves the answer in the UI's runtime directory, where ``native/Doorbell.qml``
reads it. An i.MX6 panel must keep the exact pipeline it had.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = ROOT / "kiosk" / "ha-kiosk-ui.sh"
DOORBELL = (ROOT / "native" / "Doorbell.qml").read_text(encoding="utf-8")

IMX6 = ["imxvpudec_h264", "imxipuvideotransform"]
I350 = ["v4l2h264dec", "v4l2h265dec", "v4l2convert", "v4l2h264enc"]

RTSP = "rtsp://user:pw@10.0.0.5:8554/front_door"
HEAD = (
    f"gst-pipeline: rtspsrc location={RTSP} protocols=tcp latency=200 name=s "
    "s. ! application/x-rtp,media=video,encoding-name=H264 ! rtph264depay ! h264parse ! "
)
SINK = "qtvideosink sync=false"


# ---------- ha-kiosk-ui.sh: which decoder is here ----------
def _gst_inspect(tmp_path: Path, elements: list[str]) -> Path:
    """A stand-in for gst-inspect-1.0: `--exists NAME` succeeds for the listed elements."""
    stub = tmp_path / "gst-inspect-1.0"
    names = "|".join(elements) or "-"
    stub.write_text(
        f'#!/bin/sh\n[ "$1" = --exists ] || exit 2\ncase "$2" in {names}) exit 0;; esac\nexit 1\n'
    )
    stub.chmod(0o755)
    return stub


def _launch(tmp_path: Path, gst_inspect: str, *, vivante: bool) -> str:
    """Run the launcher up to (not including) qmlscene; what it left for Doorbell.qml."""
    integrations = tmp_path / "plugins" / "egldeviceintegrations"
    integrations.mkdir(parents=True)
    if vivante:
        (integrations / "libqeglfs-viv-integration.so").touch()
    runtime = tmp_path / "run"
    runtime.mkdir()
    subprocess.run(  # noqa: S603
        ["/bin/sh", str(LAUNCHER)],
        capture_output=True,
        text=True,
        check=True,
        env={
            "PATH": "/usr/bin:/bin",
            "QT_PLUGIN_DIR": str(tmp_path / "plugins"),
            "DRM_CLASS_DIR": str(tmp_path / "drm"),
            "INPUT_CLASS_DIR": str(tmp_path / "input"),
            "XDG_RUNTIME_DIR": str(runtime),
            "GST_INSPECT": gst_inspect,
            "HA_KIOSK_UI_DRY_RUN": "1",
        },
    )
    return (runtime / "video-decoder").read_text()


def test_an_imx6_panel_is_told_to_use_its_vpu(tmp_path: Path) -> None:
    assert _launch(tmp_path, str(_gst_inspect(tmp_path, IMX6)), vivante=True) == "imx\n"


def test_an_i350_panel_is_told_to_use_its_v4l2_decoder(tmp_path: Path) -> None:
    assert _launch(tmp_path, str(_gst_inspect(tmp_path, I350)), vivante=False) == "v4l2\n"


@pytest.mark.parametrize(
    "elements",
    [
        [*IMX6, *I350],  # the VPU wins wherever it exists
        ["v4l2h264dec"],  # no converter: its frames could not be drawn
        ["v4l2convert"],
        [],
    ],
)
def test_anything_else_keeps_the_imx6_pipeline(tmp_path: Path, elements: list[str]) -> None:
    assert _launch(tmp_path, str(_gst_inspect(tmp_path, elements)), vivante=False) == "imx\n"


def test_a_panel_without_gst_inspect_keeps_the_imx6_pipeline(tmp_path: Path) -> None:
    assert _launch(tmp_path, str(tmp_path / "missing"), vivante=True) == "imx\n"


def test_the_decoder_does_not_depend_on_the_display_backend(tmp_path: Path) -> None:
    assert _launch(tmp_path, str(_gst_inspect(tmp_path, I350)), vivante=True) == "v4l2\n"


def test_only_the_answer_reaches_the_file_whatever_gst_inspect_prints(tmp_path: Path) -> None:
    """The answer is the function's output, so the tool's own output must not get into it:
    anything but a bare "v4l2" would put an i350 on the i.MX6 pipeline."""
    stub = _gst_inspect(tmp_path, I350)
    stub.write_text(
        stub.read_text().replace("#!/bin/sh\n", "#!/bin/sh\necho checking; echo oops >&2\n")
    )
    assert _launch(tmp_path, str(stub), vivante=False) == "v4l2\n"


def test_gstreamer_is_asked_with_its_own_tool() -> None:
    src = LAUNCHER.read_text(encoding="utf-8")
    assert re.search(r"^GST_INSPECT=\$\{GST_INSPECT:-gst-inspect-1\.0\}$", src, re.M)


# ---------- Doorbell.qml: the pipeline for that decoder ----------
def _decoder_file() -> str:
    match = re.search(
        r'^    readonly property string decoder: Ha\.readFile\("([^"]+)"\)\.trim\(\) === "v4l2"'
        r' \? "v4l2" : "imx"$',
        DOORBELL,
        re.M,
    )
    assert match, "decoder property not found: only an explicit v4l2 may leave the i.MX6 pipeline"
    return match.group(1)


def _as_javascript_reads_it(code: str) -> str:
    """Python joins two string literals in a row; JavaScript does not. Between two lines it ends
    the statement after the first (so a dropped ``+`` would make pipeline() return half a
    pipeline), and on one line it is a syntax error. Evaluated as Python, both would look right."""
    shape = re.sub(r'"(?:[^"\\]|\\.)*"', '""', code)
    assert not re.search(r'""\s*""', shape), "two string literals in a row in Doorbell.qml"
    return code


def _decoders() -> dict[str, list[str]]:
    match = re.search(r"readonly property var decoders: \((\{.*?\})\)", DOORBELL, re.S)
    assert match, "decoders table not found"
    table: dict[str, list[str]] = ast.literal_eval(_as_javascript_reads_it(match.group(1)))
    return table


def _pipeline(decoder: str, *, scale: bool) -> str:
    """Doorbell.qml's pipeline(url, scale), evaluated: its body is one string expression."""
    match = re.search(r"function pipeline\(url, scale\) \{\s*return (.*?);\s*\}", DOORBELL, re.S)
    assert match, "pipeline() not found"
    expression = _as_javascript_reads_it(match.group(1))
    expression = expression.replace("[scale ? 1 : 0]", "[1 if scale else 0]")
    scope = {"url": RTSP, "scale": scale, "decoder": decoder, "decoders": _decoders()}
    result: str = eval(f"({expression})", {"__builtins__": {}}, scope)  # noqa: S307
    return result


def test_the_ui_reads_the_file_the_launcher_writes() -> None:
    unit = (ROOT / "systemd" / "ha-kiosk.service").read_text(encoding="utf-8")
    runtime = re.search(r"^Environment=XDG_RUNTIME_DIR=(\S+)$", unit, re.M)
    assert runtime
    assert _decoder_file() == f"{runtime.group(1)}/video-decoder"
    launcher = LAUNCHER.read_text(encoding="utf-8")
    assert f'video_decoder > "${{XDG_RUNTIME_DIR:-{runtime.group(1)}}}/video-decoder"' in launcher


def test_the_imx6_pipeline_is_what_it_always_was() -> None:
    assert _pipeline("imx", scale=False) == HEAD + "imxvpudec_h264 ! " + SINK
    assert _pipeline("imx", scale=True) == (
        HEAD
        + "imxvpudec_h264 ! imxipuvideotransform ! video/x-raw,width=720,height=720,format=BGRx ! "
        + SINK
    )


def test_the_i350_passes_frames_from_decoder_to_converter_as_dmabufs() -> None:
    """v4l2h264dec only offers NV12_16L32S, which Qt's video sink does not take: without the
    converter the pipeline does not link ("could not link v4l2h264dec0 to qgstvideorenderersink")."""
    decode = "v4l2h264dec capture-io-mode=dmabuf ! v4l2convert output-io-mode=dmabuf-import ! "
    assert _pipeline("v4l2", scale=False) == HEAD + decode + "video/x-raw,format=NV12 ! " + SINK
    assert _pipeline("v4l2", scale=True) == (
        HEAD + decode + "video/x-raw,format=NV12,width=720,height=720 ! " + SINK
    )


def test_every_decoder_the_launcher_can_name_has_a_pipeline() -> None:
    function = re.search(
        r"^video_decoder\(\) \{.*?^\}$", LAUNCHER.read_text(encoding="utf-8"), re.M | re.S
    )
    assert function, "video_decoder() not found in ha-kiosk-ui.sh"
    named = set(re.findall(r"^\s+echo (\w+)", function.group(0), re.M))
    assert named == {"imx", "v4l2"} == set(_decoders())
    for chains in _decoders().values():
        assert len(chains) == 2
        assert all(chain.endswith(" ! ") for chain in chains)


def test_string_literals_in_a_row_are_not_taken_for_one_string() -> None:
    assert _as_javascript_reads_it('"a " + url + " b"\n + "c"') == '"a " + url + " b"\n + "c"'
    assert _as_javascript_reads_it(r'"a \" b" + "c"') == r'"a \" b" + "c"'
    for joined in ('"a " + url + " b"\n  "c"', '["a", "b" "c"]', r'"a \" b" "c"'):
        with pytest.raises(AssertionError, match="two string literals in a row"):
            _as_javascript_reads_it(joined)


def test_no_other_qml_file_names_a_decoder() -> None:
    for qml in (ROOT / "native").glob("*.qml"):
        if qml.name != "Doorbell.qml":
            code = re.sub(r"//.*", "", qml.read_text(encoding="utf-8"))
            assert not re.search(r"imxvpudec|v4l2h26\ddec|gst-pipeline", code), qml.name
