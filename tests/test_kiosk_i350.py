"""What the i350 panels need, and that the i.MX6 panels keep what they had.

The i350 (MediaTek, aarch64) has no Vivante Qt backend, two DRM devices, a backlight that goes to
1023 instead of 15, a 24-byte input_event, a V4L2 video decoder, and no ``fb@0`` platform device
(binding onto its path stopped message_bus with 226/NAMESPACE). Its trees below are as read from a
real panel. How the touchscreen is found is in test_kiosk_touchscreen.py.
"""

from __future__ import annotations

import ast
import ctypes
import importlib
import importlib.util
import re
import subprocess
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
KIOSK = ROOT / "kiosk"
DISPLAY = (KIOSK / "ha-kiosk-display.sh").read_text(encoding="utf-8")
DOORBELL = (ROOT / "native" / "Doorbell.qml").read_text(encoding="utf-8")


def _common() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ha_kiosk_common", KIOSK / "ha-kiosk-common.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


common = _common()


def _shell_function(script: str, name: str) -> str:
    """The text of one shell function of a kiosk script (they are single top-level blocks)."""
    src = (KIOSK / script).read_text(encoding="utf-8")
    match = re.search(rf"^{name}\(\) \{{.*?^\}}$", src, re.M | re.S)
    assert match, f"{name}() not found in {script}"
    return match.group(0)


def _sh(script: str, env: dict[str, str] | None = None, *, file: Path | None = None) -> str:
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", str(file)] if file else ["/bin/sh", "-c", script],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin", **(env or {})},
    )
    return result.stdout


# ---------- backlight ----------
def test_levels_are_the_raw_values_on_the_imx6() -> None:
    for level in range(16):
        assert common.level_to_raw(level, 15) == level
        assert common.raw_to_level(level, 15) == level


def test_levels_scale_to_the_i350_backlight() -> None:
    assert common.level_to_raw(15, 1023) == 1023
    assert common.level_to_raw(0, 1023) == 0
    assert common.level_to_raw(4, 1023) == 273
    assert common.level_to_raw(99, 1023) == 1023
    assert common.level_to_raw(-3, 1023) == 0
    for level in range(16):
        assert common.raw_to_level(common.level_to_raw(level, 1023), 1023) == level


def test_a_lit_screen_never_rounds_to_off() -> None:
    assert common.level_to_raw(1, 7) == 1
    assert common.raw_to_level(3, 1023) == 1
    assert common.raw_to_level(0, 1023) == 0
    assert common.raw_to_level(5000, 1023) == 15
    assert common.raw_to_level(-1, 1023) == 0


def test_backlight_max_is_read_from_the_panel(tmp_path: Path) -> None:
    assert common.backlight_max(str(tmp_path)) == 15  # unreadable: the i.MX6 range
    (tmp_path / "max_brightness").write_text("1023\n")
    assert common.backlight_max(str(tmp_path)) == 1023
    (tmp_path / "max_brightness").write_text("junk\n")
    assert common.backlight_max(str(tmp_path)) == 15
    (tmp_path / "max_brightness").write_text("0\n")
    assert common.backlight_max(str(tmp_path)) == 1


@pytest.mark.parametrize("maximum", [7, 15, 255, 1023])  # 7: level 1 would round to off
def test_the_display_manager_scales_levels_like_the_python_services(maximum: int) -> None:
    function = _shell_function("ha-kiosk-display.sh", "raw_level")
    script = f"BL_MAX={maximum}\n{function}\nfor l in 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do raw_level $l; done"
    assert [int(v) for v in _sh(script).split()] == [
        common.level_to_raw(n, maximum) for n in range(16)
    ]


@pytest.mark.parametrize(
    ("maximum", "level", "written"),
    [
        # The i.MX6 scale: whatever the setting holds is written as it is, as before the i350.
        ("15", "08", "08"),
        # Scaled: a leading zero is not octal, and what is not a number is left to the kernel.
        ("1023", "08", "546"),
        ("1023", "00", "0"),
        ("1023", "max", "max"),
        ("1023", "7.5", "7.5"),
        ("1023", "", ""),
    ],
)
def test_a_level_that_is_not_a_plain_number_never_stops_the_display_manager(
    maximum: str, level: str, written: str
) -> None:
    """`$(( ))` on such a value ends a POSIX shell (and with it wake on touch); on bash a word
    like "max" counts as 0, which switched the backlight off while "awake"."""
    function = _shell_function("ha-kiosk-display.sh", "raw_level")
    script = f'BL_MAX="$1"\n{function}\nraw_level "$2"\necho survived'
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script, "sh", maximum, level],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert result.stdout == f"{written}\nsurvived\n"


def _set_states(tmp_path: Path, maximum: str | None) -> list[str]:
    """ "<state> <brightness> <bl_power>" as set_state leaves the backlight for each state."""
    for name in ("backlight", "fb0", "state"):
        (tmp_path / name).mkdir()
    if maximum is not None:
        (tmp_path / "backlight" / "max_brightness").write_text(maximum + "\n")
    scale = DISPLAY[DISPLAY.index("BL_MAX=") : DISPLAY.index("raw_level() {")]
    functions = "\n".join(
        _shell_function("ha-kiosk-display.sh", name)
        for name in ("raw_level", "levels", "set_state")
    )
    script = (
        f"BL={tmp_path}/backlight STATE_DIR={tmp_path}/state\n"
        "DAY_LEVEL=15 PHOTO_LEVEL=12 DIM_LEVEL=4 SMART_DIM=0\nsleep() { :; }\nset_gov() { :; }\n"
        f"{scale}\n{functions.replace('/sys/class/graphics', str(tmp_path))}\n"
        "for state in awake photos dim asleep; do\n"
        '    set_state "$state" > /dev/null\n'
        '    echo "$state $(cat "$BL/brightness") $(cat "$BL/bl_power")"\n'
        "done"
    )
    return _sh(script).splitlines()


def test_the_display_manager_writes_scaled_levels_to_an_i350_backlight(tmp_path: Path) -> None:
    assert _set_states(tmp_path, "1023") == [
        "awake 1023 0",
        "photos 818 0",
        "dim 273 0",
        "asleep 0 4",
    ]


@pytest.mark.parametrize("maximum", ["15", None, "junk"])
def test_the_display_manager_writes_the_levels_themselves_on_an_imx6(
    tmp_path: Path, maximum: str | None
) -> None:
    assert _set_states(tmp_path, maximum) == ["awake 15 0", "photos 12 0", "dim 4 0", "asleep 0 4"]


def test_smart_dimming_writes_scaled_levels_too(tmp_path: Path) -> None:
    (tmp_path / "state").write_text("awake\n")
    (tmp_path / "brightness").write_text("1023\n")
    functions = "\n".join(
        _shell_function("ha-kiosk-display.sh", name) for name in ("raw_level", "ambient_loop")
    )
    _sh(
        f"BL={tmp_path} STATE_DIR={tmp_path} BL_MAX=1023 AMBIENT_SECS=60\n"
        f"python3() {{ echo '9 7 dusk 2 lights'; }}\nsleep() {{ exit 0; }}\n{functions}\nambient_loop"
    )
    assert (tmp_path / "brightness").read_text() == "614\n"


def test_the_backlight_sensor_reports_the_0_to_15_level() -> None:
    src = (KIOSK / "ha-kiosk-mqtt.py").read_text(encoding="utf-8")
    keep = [
        n
        for n in ast.parse(src).body
        if isinstance(n, ast.FunctionDef) and n.name == "backlight_level"
    ]
    scope: dict[str, Any] = {"common": common}
    exec(compile(ast.Module(keep, []), "ha-kiosk-mqtt.py", "exec"), scope)  # noqa: S102
    backlight_level = scope["backlight_level"]
    assert backlight_level("12", 15) == "12"
    assert backlight_level("1023", 1023) == "15"
    assert backlight_level("0", 1023) == "0"
    assert backlight_level("", 1023) == ""


# ---------- waking the screen ----------
def test_a_wake_on_an_i350_rewrites_the_wake_file_and_leaves_the_touchscreen_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wake = tmp_path / "wake"
    monkeypatch.setattr(common, "WAKE_FILE", str(wake))
    monkeypatch.setattr(common.os, "uname", lambda: SimpleNamespace(machine="aarch64"))
    monkeypatch.setattr(common, "touchscreen", lambda: pytest.fail("no event is sent"))
    common.wake_screen()
    first = wake.read_text()
    common.wake_screen()
    assert wake.read_text() != first
    assert list(tmp_path.iterdir()) == [wake]


def test_the_services_and_the_display_manager_agree_on_the_wake_file() -> None:
    state_dir = re.search(r"^STATE_DIR=(\S+)$", DISPLAY, re.M)
    assert state_dir
    assert f"{state_dir.group(1)}/wake" == common.WAKE_FILE
    assert '"$STATE_DIR/wake"' in DISPLAY


MAIN_LOOP_STUBS = """
NIGHT_WAKE_SECS=180; IDLE_DIM_SECS=300
request() { N=$((N + 1)); echo "$N" > "$STATE_DIR/wake"; }
set_state() {
    echo "state $1"
    if [ "$1" != awake ] && [ -n "$GOING_IDLE" ]; then GOING_IDLE=; request; fi
}
touched_within() {
    read -r what <&3 || exit 0
    echo "wait $1: $what"
    case "$what" in touch) return 0 ;; request) request ;; esac
    return 1
}
is_night() { return 1; }
idle_state() { echo dim; }
brilliant_screen_on() { return 1; }
motion_signal() { echo 0; }
motion_wake_allowed() { return 1; }
"""


def _main_loop(tmp_path: Path, *waits: str, going_idle: str = "") -> list[str]:
    """The display manager's main loop with scripted waits for a touch: "touch" (one came), "none"
    (the time ran out) or "request" (it ran out, and an i350's wake was asked for meanwhile).
    ``going_idle`` asks for one while the screen goes idle. Ends when the waits run out."""
    wake = DISPLAY[DISPLAY.index("WAKE_SEEN=") : DISPLAY.index("idle_state() {")]
    loop = DISPLAY[DISPLAY.index("while true; do\n    set_state awake") :]
    plan = tmp_path / "waits"
    plan.write_text("".join(f"{wait}\n" for wait in waits))
    script = f"STATE_DIR={tmp_path} N=0 GOING_IDLE={going_idle}\nexec 3< {plan}\n"
    return _sh(script + MAIN_LOOP_STUBS + wake + loop).splitlines()


def test_a_touch_keeps_the_screen_awake_and_no_touch_lets_it_idle(tmp_path: Path) -> None:
    lines = ["state awake", "wait 300: touch", "wait 300: none", "state dim", "wait 2: none"]
    assert _main_loop(tmp_path, "touch", "none", "none") == lines


def test_a_wake_request_keeps_an_awake_screen_awake(tmp_path: Path) -> None:
    """A doorbell pop-up on a screen that is about to idle must not be dimmed seconds later."""
    lines = ["state awake", "wait 300: request", "wait 300: none", "state dim", "wait 2: none"]
    assert _main_loop(tmp_path, "request", "none", "none") == lines


def test_a_wake_request_wakes_an_idle_screen_for_one_hold(tmp_path: Path) -> None:
    idle = ["state awake", "wait 300: none", "state dim"]
    assert _main_loop(tmp_path, "none", "request", "none") == [*idle, "wait 2: request", *idle]


def test_a_wake_request_made_while_the_screen_goes_idle_is_not_lost(tmp_path: Path) -> None:
    idle = ["state awake", "wait 300: none", "state dim"]
    assert _main_loop(tmp_path, "none", "none", "none", going_idle="1") == [
        *idle,
        "wait 2: none",
        *idle,
    ]


# ---------- touch sliders ----------
class _KernelInputEvent(ctypes.Structure):
    """struct input_event as the C compiler of this machine lays it out (a timeval first)."""

    _fields_ = (
        ("sec", ctypes.c_long),
        ("usec", ctypes.c_long),
        ("type", ctypes.c_ushort),
        ("code", ctypes.c_ushort),
        ("value", ctypes.c_int),
    )


def test_the_slider_reader_decodes_events_as_the_kernel_lays_them_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A tap on strip 1 as bytes from the kernel (24 per event on a 64-bit machine, 16 on a
    32-bit one): the old fixed 16-byte layout read these as garbage on the i350."""
    monkeypatch.syspath_prepend(str(KIOSK))
    slider_worker = importlib.import_module("slider_worker")
    assert ctypes.sizeof(_KernelInputEvent) == slider_worker.INPUT_EVENT.size

    def frame(sec: int, usec: int, *pairs: tuple[int, int]) -> bytes:
        events = [_KernelInputEvent(sec, usec, 3, code, value) for code, value in pairs]
        return b"".join(bytes(event) for event in [*events, _KernelInputEvent(sec, usec, 0, 0, 0)])

    loads = slider_worker.MockLoads([500] * 3)
    worker = slider_worker.Worker(loads)
    slider_worker.feed_bytes(worker, frame(100, 0, (47, 1), (57, 10), (54, 400)))
    slider_worker.feed_bytes(worker, frame(100, 100_000, (57, -1)))  # lifted 0.1 s later: a tap
    assert loads.history == [(1, "toggle", 0)]


# ---------- Qt display backend and video decoder ----------
def _ui(
    tmp_path: Path, *, vivante: bool = False, connected: str = "card1-DSI-1", **extra: str
) -> tuple[dict[str, str], str]:
    """Run ha-kiosk-ui.sh with ``env`` standing in for qmlscene: its Qt settings and the decoder."""
    plugins = tmp_path / "plugins" / "egldeviceintegrations"
    plugins.mkdir(parents=True)
    (plugins / "libqeglfs-kms-integration.so").touch()
    if vivante:
        (plugins / "libqeglfs-viv-integration.so").touch()
    for connector in ("card0-HDMI-A-1", "card1-DSI-1"):
        (tmp_path / "drm" / connector).mkdir(parents=True)
        (tmp_path / "drm" / connector / "status").write_text(
            "connected\n" if connector == connected else "disconnected\n"
        )
    (tmp_path / "run").mkdir()
    qmlscene = tmp_path / "qmlscene"
    qmlscene.write_text('#!/bin/sh\necho "started=$1"\nenv\n')
    qmlscene.chmod(0o755)
    env = {
        "GALCORE_DEV": str(tmp_path / "galcore"),
        "QT_PLUGIN_DIR": str(tmp_path / "plugins"),
        "DRM_CLASS_DIR": str(tmp_path / "drm"),
        "XDG_RUNTIME_DIR": str(tmp_path / "run"),
        "QMLSCENE": str(qmlscene),
        **extra,
    }
    out = _sh("", env, file=KIOSK / "ha-kiosk-ui.sh").splitlines()
    seen = dict(line.split("=", 1) for line in out if line.startswith(("QT_QPA_", "started=")))
    return seen, (tmp_path / "run" / "video-decoder").read_text().strip()


IMX6_UI = {
    "started": "/etc/ha-kiosk/native/main.qml",
    "QT_QPA_EGLFS_INTEGRATION": "eglfs_viv",
}


def test_the_imx6_keeps_the_vivante_backend_and_its_decoder(tmp_path: Path) -> None:
    assert _ui(tmp_path, vivante=True) == (IMX6_UI, "imx")
    assert not (tmp_path / "run" / "eglfs-kms.json").exists()


def test_the_i350_draws_through_kms_on_the_card_with_the_screen(tmp_path: Path) -> None:
    config = tmp_path / "run" / "eglfs-kms.json"
    assert _ui(tmp_path) == (
        {
            "started": "/etc/ha-kiosk/native/main.qml",
            "QT_QPA_EGLFS_INTEGRATION": "eglfs_kms",
            "QT_QPA_EGLFS_KMS_CONFIG": str(config),
        },
        "v4l2",
    )
    assert config.read_text() == '{ "device": "/dev/dri/card1", "hwcursor": false }\n'


def test_without_a_connected_display_qt_chooses_the_device(tmp_path: Path) -> None:
    seen, _ = _ui(tmp_path, connected="none")
    assert seen["QT_QPA_EGLFS_INTEGRATION"] == "eglfs_kms"
    assert "QT_QPA_EGLFS_KMS_CONFIG" not in seen


def test_a_panel_that_is_not_clearly_kms_only_keeps_the_vivante_backend(tmp_path: Path) -> None:
    # Qt's plugins are not where the launcher looks, or only the Vivante GPU driver is found.
    assert _ui(tmp_path / "moved", QT_PLUGIN_DIR="/nowhere") == (IMX6_UI, "imx")
    assert _ui(tmp_path / "driver", GALCORE_DEV="/dev/null") == (IMX6_UI, "imx")


def test_a_backend_set_for_the_unit_wins_over_the_detection(tmp_path: Path) -> None:
    assert _ui(tmp_path, QT_QPA_EGLFS_INTEGRATION="eglfs_viv") == (IMX6_UI, "imx")


def test_web_mode_starts_the_web_view(tmp_path: Path) -> None:
    assert _ui(tmp_path, vivante=True, KIOSK_MODE="web")[0]["started"] == "/etc/ha-kiosk/kiosk.qml"


def test_the_ui_unit_leaves_the_backend_to_the_launcher() -> None:
    unit = (ROOT / "systemd" / "ha-kiosk.service").read_text(encoding="utf-8")
    assert "QT_QPA_EGLFS_INTEGRATION" not in unit
    assert "ExecStart=/bin/sh /etc/ha-kiosk/ha-kiosk-ui.sh" in unit
    assert "Environment=XDG_RUNTIME_DIR=/run/ha-kiosk\n" in unit
    assert 'Ha.readFile("/run/ha-kiosk/video-decoder")' in DOORBELL


RTSP = "rtsp://user:pw@10.0.0.5:8554/front_door"
HEAD = (
    f"gst-pipeline: rtspsrc location={RTSP} protocols=tcp latency=200 name=s "
    "s. ! application/x-rtp,media=video,encoding-name=H264 ! rtph264depay ! h264parse ! "
)
SINK = "qtvideosink sync=false"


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


# ---------- message_bus display drop-in ----------
def _dropin(tmp_path: Path, *, blank: bool) -> list[str]:
    backlight = tmp_path / "devices" / "platform" / "backlight_lcd" / "backlight" / "backlight_lcd"
    backlight.mkdir(parents=True)
    (backlight / "brightness").touch()
    (backlight / "bl_power").touch()
    fb = tmp_path / "devices" / "platform" / "soc" / "mediatek-drm" / "graphics" / "fb0"
    fb.mkdir(parents=True)
    if blank:
        (fb / "blank").touch()
    (tmp_path / "class").mkdir()
    (tmp_path / "class" / "backlight_lcd").symlink_to(backlight)
    (tmp_path / "class" / "fb0").symlink_to(fb)
    function = "\n".join(
        _shell_function("install-local.sh", name) for name in ("real_dir", "render_dropin")
    )
    env = {
        "BUNDLE": str(ROOT),
        "SYS_BACKLIGHT": str(tmp_path / "class" / "backlight_lcd"),
        "SYS_FB": str(tmp_path / "class" / "fb0"),
    }
    lines = _sh(f"{function}\nrender_dropin", env).splitlines()
    assert lines[: lines.index("[Service]") + 1] == (
        (ROOT / "systemd" / "message_bus-ha-kiosk.conf").read_text(encoding="utf-8").splitlines()
    )
    real = str(tmp_path.resolve())
    return [line.replace(real, "") for line in lines[lines.index("[Service]") + 1 :]]


def test_the_dropin_binds_the_display_files_at_their_real_paths(tmp_path: Path) -> None:
    shadow = "BindPaths=-/run/ha-kiosk-shadow"
    backlight = "/devices/platform/backlight_lcd/backlight/backlight_lcd"
    assert _dropin(tmp_path, blank=True) == [
        f"{shadow}/brightness:{backlight}/brightness",
        f"{shadow}/bl_power:{backlight}/bl_power",
        f"{shadow}/blank:/devices/platform/soc/mediatek-drm/graphics/fb0/blank",
    ]


def test_the_dropin_never_binds_onto_a_file_the_panel_lacks(tmp_path: Path) -> None:
    binds = _dropin(tmp_path, blank=False)
    assert len(binds) == 2
    assert not any("blank" in line for line in binds)


def test_the_bundled_dropin_has_no_fixed_paths() -> None:
    template = (ROOT / "systemd" / "message_bus-ha-kiosk.conf").read_text(encoding="utf-8")
    assert "BindPaths=" not in template
    assert template.rstrip().endswith("[Service]")


# The BindPaths lines of the drop-in up to v1.7.3: a static file with the i.MX6 panel's paths.
V1_7_3_BINDS = """\
BindPaths=-/run/ha-kiosk-shadow/brightness:/sys/devices/platform/backlight_lcd/backlight/backlight_lcd/brightness
BindPaths=-/run/ha-kiosk-shadow/bl_power:/sys/devices/platform/backlight_lcd/backlight/backlight_lcd/bl_power
BindPaths=-/run/ha-kiosk-shadow/blank:/sys/devices/platform/fb@0/graphics/fb0/blank
"""


def _install_dropin(tmp_path: Path, fb_device: str, installed: str | None) -> tuple[str, str]:
    """Runs install_dropin on a fake sysfs whose fb0 sits under ``fb_device``; ``installed`` is
    the drop-in already on the panel, written with /sys for the fake root. Returns what the
    installer decided ("changed=0" or "changed=1") and the drop-in afterwards, /sys restored."""
    sys_root = tmp_path.resolve() / "sys"
    backlight = sys_root / "devices" / "platform" / "backlight_lcd" / "backlight" / "backlight_lcd"
    fb = sys_root / "devices" / "platform" / fb_device / "graphics" / "fb0"
    for directory in (
        backlight,
        fb,
        sys_root / "class" / "backlight",
        sys_root / "class" / "graphics",
    ):
        directory.mkdir(parents=True)
    for file in (backlight / "brightness", backlight / "bl_power", fb / "blank"):
        file.touch()
    (sys_root / "class" / "backlight" / "backlight_lcd").symlink_to(backlight)
    (sys_root / "class" / "graphics" / "fb0").symlink_to(fb)
    dropin = tmp_path / "ha-kiosk-display.conf"
    if installed is not None:
        dropin.write_text(installed.replace("/sys/", f"{sys_root}/"))
    functions = "\n".join(
        _shell_function("install-local.sh", name)
        for name in ("real_dir", "render_dropin", "dropin_settings", "install_dropin")
    )
    env = {
        "BUNDLE": str(ROOT),
        "SYS_BACKLIGHT": str(sys_root / "class" / "backlight" / "backlight_lcd"),
        "SYS_FB": str(sys_root / "class" / "graphics" / "fb0"),
        "DROPIN": str(dropin),
    }
    script = f'set -eu\nlog() {{ :; }}\n{functions}\ninstall_dropin\necho "changed=$DROPIN_CHANGED"'
    decided = _sh(script, env).strip()
    assert not dropin.with_name(dropin.name + ".new").exists()
    return decided, dropin.read_text().replace(f"{sys_root}/", "/sys/")


def test_an_upgrade_on_an_imx6_leaves_its_dropin_and_message_bus_alone(tmp_path: Path) -> None:
    """Restarting message_bus takes Brilliant's services (lights, HomeKit) down for a minute or
    more. On an i.MX6 panel the rendered binds are the ones v1.7.3 shipped, so an upgrade must
    not restart it, and must leave the file as it is so that a rollback does not either."""
    installed = "# the header as v1.7.3 worded it\n[Service]\n" + V1_7_3_BINDS
    assert _install_dropin(tmp_path, "fb@0", installed) == ("changed=0", installed)


def test_a_first_install_or_other_binds_restart_message_bus(tmp_path: Path) -> None:
    template = (ROOT / "systemd" / "message_bus-ha-kiosk.conf").read_text(encoding="utf-8")
    assert _install_dropin(tmp_path / "new", "fb@0", None) == ("changed=1", template + V1_7_3_BINDS)
    decided, dropin = _install_dropin(
        tmp_path / "i350", "soc/mediatek-drm", "[Service]\n" + V1_7_3_BINDS
    )
    assert decided == "changed=1"
    assert dropin.endswith("blank:/sys/devices/platform/soc/mediatek-drm/graphics/fb0/blank\n")
    assert "fb@0" not in dropin


def _start(tmp_path: Path, bus: str, *, dropin_changed: bool = True) -> tuple[int, list[str], bool]:
    """install-local.sh's start() against a fake systemctl. ``bus`` is what message_bus does with the
    drop-in in place: "runs", "refuses" (the restart fails), "dies" (it restarts and is gone) or
    "loops" (systemd keeps starting it again, and it is active whenever it is looked at). Returns the
    exit status, the systemctl calls that change something, and whether the drop-in is still there."""
    dropin = tmp_path / "ha-kiosk-display.conf"
    dropin.write_text("[Service]\n")
    (tmp_path / "kiosk.env").write_text("")
    (tmp_path / "bin").mkdir()
    systemctl = tmp_path / "bin" / "systemctl"
    systemctl.write_text(
        """#!/bin/sh
bus=$BUS; [ -e "$DROPIN" ] || bus=runs
case "$*" in
    "is-active --quiet message_bus") [ "$bus" != dies ]; exit ;;
    is-active*) exit 0 ;;
    "show -p MainPID --value message_bus")
        case "$bus" in dies) echo 0 ;; loops) echo x >> "$CALLS.pid"; wc -l < "$CALLS.pid" ;; *) echo 7 ;; esac
        exit ;;
esac
echo "$*" >> "$CALLS"
[ "$*" != "restart message_bus" ] || [ "$bus" != refuses ]
"""
    )
    (tmp_path / "bin" / "sleep").write_text("#!/bin/sh\n")
    for stub in (tmp_path / "bin").iterdir():
        stub.chmod(0o755)
    functions = "\n".join(
        _shell_function("install-local.sh", name) for name in ("restart_message_bus", "start")
    )
    result = subprocess.run(  # noqa: S603
        [
            "/bin/sh",
            "-c",
            f"set -eu\nlog() {{ :; }}\ndie() {{ exit 1; }}\n{functions}\n"
            f"DROPIN_CHANGED={int(dropin_changed)}\nstart",
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin",
            "DROPIN": str(dropin),
            "DEST": str(tmp_path),
            "CALLS": str(tmp_path / "calls"),
            "BUS": bus,
        },
    )
    return result.returncode, (tmp_path / "calls").read_text().splitlines(), dropin.exists()


@pytest.mark.parametrize("bus", ["refuses", "dies", "loops"])
def test_a_message_bus_that_does_not_stay_up_keeps_brilliants_ui(tmp_path: Path, bus: str) -> None:
    """message_bus is Type=simple: a restart succeeds even when it fails right after."""
    status, calls, dropin_left = _start(tmp_path, bus)
    assert status == 1
    assert not dropin_left
    assert calls == [
        "restart message_bus",
        "daemon-reload",
        "reset-failed message_bus",
        "restart message_bus",
    ]  # and Brilliant's UI was never switched off


def test_the_install_carries_on_when_message_bus_stays_up(tmp_path: Path) -> None:
    status, calls, dropin_left = _start(tmp_path, "runs")
    assert (status, dropin_left) == (0, True)
    assert calls[:2] == ["restart message_bus", "disable --now switch_ui_app"]


def test_an_unchanged_dropin_never_restarts_message_bus(tmp_path: Path) -> None:
    status, calls, dropin_left = _start(tmp_path, "refuses", dropin_changed=False)
    assert (status, dropin_left) == (0, True)
    assert calls[0] == "disable --now switch_ui_app"
    assert not [call for call in calls if "message_bus" in call]


# ---------- camera ----------
def test_capture_refuses_the_camera_on_an_i350_only() -> None:
    src = (KIOSK / "ha-kiosk-capture.py").read_text(encoding="utf-8")
    supported = re.search(r"^CAM_SUPPORTED = (.*)$", src, re.M)
    assert supported
    for machine, expected in (("armv7l", True), ("aarch64", False)):
        fake = SimpleNamespace(uname=lambda m=machine: SimpleNamespace(machine=m))
        assert eval(supported.group(1), {"os": fake}) is expected  # noqa: S307
    assert re.search(r"^VIDEO = .* and CAM_SUPPORTED$", src, re.M)
