#!/usr/bin/env python3
"""Opt-in voice / video capture with a published API (KIOSK_CAPTURE=1 in kiosk.env).

Runs on the panel with Brilliant's Python (/data/switch-embedded/env/bin/python). No extra packages.

Nothing listens or watches all the time. The mic (and, with CAPTURE_VIDEO=1, the camera) is opened
only for an explicit recording, started on the panel's Capture screen or by a Home Assistant
command, and closed right after. Each clip is published so anyone can build their own automation on
it; this project ships no Home Assistant logic. With CAPTURE_LIVE_VIEW=1 (panels with the
native UI, off by default) the camera is also on while someone is watching its live view in Home
Assistant, for CAPTURE_LIVE_MAX_SECS at most (0: no limit), with a red bar and a Stop button on the
screen the whole time unless CAPTURE_LIVE_NOTICE=0. CAPTURE_LIVE_STILL_SECS adds single pictures for
dashboards, CAPTURE_LIVE_AUDIO the microphone. None of it is written to a file on the panel.

  Clips        /run/ha-kiosk-capture (tmpfs), deleted after CAPTURE_TTL seconds, 16 MB in total.
  Clip server  http://<panel-lan-ip>:CAPTURE_PORT/clips/<token>.<ext>, GET only, and only for the
               hosts in CAPTURE_ALLOW (default: the host in HA_URL). A runtime nftables rule opens the
               port for those hosts; it is removed when the service stops.
  MQTT         event   Capture        <base>/capture/event   audio_clip | snapshot | video_clip | capture_error
               sensor  Capture state  <base>/capture/state   idle | recording | processing | error
               command <base>/capture/command  {"action":"record","kind":"audio|snapshot|video","secs":N,
                                                "request_id":"..."} | {"action":"stop"} | {"action":"cancel"}
               reply   <base>/capture/reply    {"text":"...","clear_after":30}  (shown on the screen)
  Local UI     127.0.0.1:CAPTURE_PORT+1  GET /status /start?kind=audio|video /stop /snapshot /cancel
  Live view    http://<panel-lan-ip>:CAPTURE_PORT/live.mjpg?auth=<secret>   MJPEG, the camera
               http://<panel-lan-ip>:CAPTURE_PORT/live.mkv?auth=<secret>     H.264, CAPTURE_LIVE_H264=1
               http://<panel-lan-ip>:CAPTURE_PORT/live.jpg?auth=<still key> a status picture, or the
               room with CAPTURE_LIVE_STILL_SECS. Same hosts as the clips. `--live-url` prints them,
               `--live-rotate` makes a new secret. The stream starts the camera only for a viewer who
               stays a second, after the panel's UI has confirmed that its "Camera live" bar is up on
               a lit screen (not with CAPTURE_LIVE_NOTICE=0).
               sensor  Live view          <base>/capture/live/state    idle | starting | live | off |
                                                                       blocked | unsupported
               switch  Live view allowed  <base>/capture/live/allowed  (set: .../allowed/set ON | OFF)
               local   POST /live/seen /live/block /live/allow  (header X-Kiosk-Live: 1)

The camera is found at run time. The i.MX6 panels have the sensor on /dev/video0 (mxc_v4l2) and
the VPU encoders (imxvpuenc_*). The i350 panels have it behind a media-controller pipeline
(sensor -> seninf -> camsv -> capture node) and V4L2 / software encoders (v4l2h264enc, jpegenc).
"""
import base64
import contextlib
import datetime
import fcntl
import functools
import glob
import hmac
import io
import json
import math
import os
import re
import secrets
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

sys.path.insert(0, "/etc/ha-kiosk")

ENV = os.environ
_COMMON = None
_TOPICS = None


def _common():
    """ha-kiosk-common.py, next to this file: what the kiosk services share."""
    global _COMMON
    if _COMMON is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "ha_kiosk_common", os.path.join(os.path.dirname(os.path.abspath(__file__)), "ha-kiosk-common.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _COMMON = mod
    return _COMMON


def _topics():
    """The shared record of published discovery configs (ha-kiosk-common.py, next to this file)."""
    global _TOPICS
    if _TOPICS is None:
        _TOPICS = _common().DiscoveryTopics()
    return _TOPICS


# The settings of this service that Home Assistant may change (ha-kiosk-mqtt.py writes them to
# overrides.env): for these, and no other key, a value there wins over the unit's environment
# (kiosk.env). The privacy locks and the connection settings are the unit's alone. With none of
# them there ENV is os.environ itself, as it always was.
HA_KEYS = ("KIOSK_CAPTURE", "CAPTURE_VIDEO", "CAPTURE_HIDE_TAB", "CAPTURE_LIVE_VIEW", "CAPTURE_LIVE_MAX_SECS",
           "CAPTURE_LIVE_FPS", "CAPTURE_LIVE_QUALITY", "CAPTURE_LIVE_SIZE", "CAPTURE_LIVE_NOTICE",
           "CAPTURE_LIVE_STILL_SECS", "CAPTURE_LIVE_STILL_MOTION", "CAPTURE_LIVE_STILL_ALWAYS",
           "CAPTURE_LIVE_H264", "CAPTURE_LIVE_AUDIO")
ENV = _common().service_env(os.environ, HA_KEYS)
RATE, CHUNK = 16000, 1024                      # 16 kHz mono S16_LE, 64 ms chunks
PORT = int(ENV.get("CAPTURE_PORT", "10720"))
MIC_DENIED = _common().denied(ENV.get("ALLOW_MIC"))                  # privacy lock (deny wins)
CAM_DENIED = _common().denied(ENV.get("ALLOW_CAMERA"))
AUDIO = not MIC_DENIED
VIDEO = ENV.get("CAPTURE_VIDEO", "0") == "1" and not CAM_DENIED
MAX_SECS = max(1.0, float(ENV.get("CAPTURE_MAX_SECS", "30")))
VIDEO_MAX = 10.0
TTL = max(10, int(ENV.get("CAPTURE_TTL", "300")))
MIC = ENV.get("CAPTURE_MIC") or "default"
CLIP_DIR = "/run/ha-kiosk-capture"
CAP_BYTES = 16 * 1024 * 1024
HA_INTERVAL = 10.0                             # at most one HA-started recording per 10 s
CAM = "/dev/video0"
MIME = {"wav": "audio/wav", "jpg": "image/jpeg", "mp4": "video/mp4"}
EVENT = {"audio": "audio_clip", "snapshot": "snapshot", "video": "video_clip"}
FW_TAG = "ha-kiosk-capture"


def _env_int(env, name, default, low, high):
    """A whole-number setting, clamped; anything else is the default."""
    return int(_common().env_int(env.get(name), default, low, high))


def _zero_or(env, name, default, low, high):
    """Like _env_int, where a plain 0 is a value of its own ("off" or "no limit")."""
    return _common().zero_or(env.get(name), default, low, high)


def _live_config(env):
    """The live view settings of one set of values: the service's own environment, or kiosk.env as
    `--live-url` reads it (a root shell has no unit environment). "why" says what switches it off."""
    why = ""
    if env.get("CAPTURE_LIVE_VIEW", "0") != "1":
        why = "CAPTURE_LIVE_VIEW is not 1"
    elif env.get("KIOSK_CAPTURE", "0") != "1":
        why = "KIOSK_CAPTURE is not 1"
    elif env.get("CAPTURE_VIDEO", "0") != "1":
        why = "CAPTURE_VIDEO is not 1"
    elif _common().denied(env.get("ALLOW_CAMERA")):
        why = "the camera is locked (ALLOW_CAMERA=0)"
    fps = _env_int(env, "CAPTURE_LIVE_FPS", 10, 5, 30)
    size = env.get("CAPTURE_LIVE_SIZE", "").strip().lower()
    return {"on": not why, "why": why,
            "web": env.get("KIOSK_MODE", "native").strip().lower() == "web",
            "port": _env_int(env, "CAPTURE_PORT", 10720, 1, 65535),
            "fps": fps if fps in (5, 10, 15, 30) else 10,   # the rates the sensor was run at
            "quality": _env_int(env, "CAPTURE_LIVE_QUALITY", 50, 30, 85),
            "size": size if size in ("640x360", "1280x720") else "640x360",
            "h264": env.get("CAPTURE_LIVE_H264", "0").strip() == "1",
            "audio": (env.get("CAPTURE_LIVE_AUDIO", "0").strip() == "1"
                      and not _common().denied(env.get("ALLOW_MIC"))),
            "notice": env.get("CAPTURE_LIVE_NOTICE", "1").strip() != "0",
            "still": _zero_or(env, "CAPTURE_LIVE_STILL_SECS", 0, 30, 3600),    # 0: no camera stills
            "motion": env.get("CAPTURE_LIVE_STILL_MOTION", "0").strip() == "1",
            "always": env.get("CAPTURE_LIVE_STILL_ALWAYS", "0").strip() == "1",
            "max": _zero_or(env, "CAPTURE_LIVE_MAX_SECS", 600, 30, 7200)}      # 0: no limit


_LIVE_CFG = _live_config(ENV)
LIVE = _LIVE_CFG["on"] and VIDEO               # VIDEO folds in CAPTURE_VIDEO and ALLOW_CAMERA
LIVE_WEB = _LIVE_CFG["web"]
LIVE_MAX, LIVE_FPS, LIVE_QUALITY = _LIVE_CFG["max"], _LIVE_CFG["fps"], _LIVE_CFG["quality"]
LIVE_SIZE, LIVE_NOTICE_ON, LIVE_STILL = _LIVE_CFG["size"], _LIVE_CFG["notice"], _LIVE_CFG["still"]
LIVE_H264, LIVE_AUDIO = _LIVE_CFG["h264"], _LIVE_CFG["h264"] and _LIVE_CFG["audio"]
LIVE_CLOCK_WAIT = 5.0                          # the compressed pipeline takes 0.2 s to get its clock
LIVE_BACKLOG = 4 << 20                         # bytes a compressed viewer may be behind before it is let go
LIVE_LONGEST = 7 * 86400.0                     # one camera run with no time limit; a viewer then reconnects
LIVE_STILL_MOTION, LIVE_STILL_ALWAYS = _LIVE_CFG["motion"], _LIVE_CFG["always"]
LIVE_STILL_GAP = 10.0                          # at least this long between a still and one for movement
MOTION_FILE = "/run/ha-kiosk-shadow/motion"    # ha-kiosk-bridge.py: a new number when movement starts
LIVE_STILL_RUN = 4.0                           # a still: the camera runs this long at most, until the exposure fits
LIVE_STILL_WAIT = 8.0                          # a dashboard with no picture yet waits this long; Home Assistant allows 10
LIVE_STILL_RETRY = 60.0                        # a still that failed is tried again after this, or sooner when due
LIVE_W, LIVE_H = 1280, 720
LIVE_FRAME = LIVE_W * LIVE_H                   # 921600 bytes of 8-bit BGGR
LIVE_PIPE = 1 << 20                            # one frame fits (pipe-max-size is 1048576 on the i350)
LIVE_CURVE_MIN = 0.45                          # the strongest lift of a dark room: about what every camera applies
LIVE_BLACK, LIVE_STRIDE, LIVE_SETTLE = 4.0, 1009, 3    # dark level; meter every 1009th byte; frames to wait after a change
LIVE_CONNECT_DELAY = 1.0                       # a connection must last this long before it counts as a viewer
LIVE_VIDEO_DELAY = 0.2                         # the same for the compressed address, which has no such visitors
LIVE_ANNOUNCE = 0.5                            # the UI has confirmed its notice for this long before the camera starts
LIVE_START_WAIT = 12.0                         # lit screen, UI confirmation and a free camera must come within this
LIVE_GRACE = 3.0                               # camera stays on this long after the last viewer left
LIVE_QUIET = 600.0                             # this long without a request ends a viewing (fresh budget)
LIVE_BLOCK = 1800.0                            # Stop at the panel blocks this long
LIVE_CLIENTS = 4
LIVE_STALL = 5.0                               # no frame from the camera / nothing sendable to a viewer
LIVE_KEEPALIVE = 4.0                           # repeat the last picture (Home Assistant gives up after 10 s of silence)
LIVE_UI_TIMEOUT = 3.0                          # no confirmation from the UI (it sends one a second) for this long: stop
LIVE_WAKE_EVERY = 5.0                          # the display service looks at wake requests only when a hold ends
LIVE_MIN_LEVEL = 5                             # backlight (0-15 scale) below which the notice does not count as shown
LIVE_MIN_RUN = 5.0                             # less budget than this left: the limit trips without a start
LIVE_PROBE_EVERY = 60.0                        # how often an undecided camera lookup is repeated
LIVE_SECRET = "/var/lib/ha-kiosk/capture-live-secret"
LIVE_STATE = "/var/lib/ha-kiosk/capture-live-state"
LIVE_NOTICE = CLIP_DIR + "/live"               # read by the UI (native/main.qml)
DISPLAY_STATE = "/run/ha-kiosk-display/state"
# The hardware encoder writes about 22 log lines a frame, which empties the panel's log of
# everything else within minutes. While it runs these two are turned down (_encoder_log).
ENCODER_DEBUG = "/sys/module/mtk_vcodec_enc_mt8365/parameters/mtk_vcodec_dbg_v1"
VPUD_LOG_LEVEL = "/run/systemd/units/log-level-max:vpud.service"


def log(msg):
    try:
        print(f"capture: {msg}", flush=True)
    except (OSError, ValueError):              # a broken journal must not end a thread
        pass


# Optional push into Home Assistant's media library (Media > My media), using the panel's HA token.
# HA's upload endpoint is admin-only and only accepts image/, video/ and audio/ files; the target
# folder must already exist under /media (default: the top level).
UPLOAD = ENV.get("CAPTURE_UPLOAD", "0") == "1"
TAB_HIDDEN = ENV.get("CAPTURE_HIDE_TAB", "0") == "1"      # nothing on the screen shows a recording then
UPLOAD_DIR = ENV.get("CAPTURE_UPLOAD_DIR", "").strip("/")


def upload_to_ha(path, kind, ext, clip_id):
    """Upload one clip; returns its media-source id, or None (logged) on failure."""
    import urllib.parse
    import urllib.request
    u = urllib.parse.urlsplit(ENV.get("HA_URL", ""))      # HA_URL may be a full dashboard URL
    base = f"{u.scheme}://{u.netloc}" if u.scheme and u.netloc else ""
    try:
        token = open("/etc/ha-kiosk/token").read().strip()
    except OSError:
        token = ""
    if not base or not token:
        log("upload skipped: HA_URL or token missing")
        return None
    target = "media-source://media_source/local/" + (UPLOAD_DIR or ".")
    fname = f"{NODE_NAME}-{time.strftime('%Y%m%d-%H%M%S')}-{kind}-{clip_id[:6]}.{ext}"
    boundary = "----hakiosk" + clip_id.replace("-", "")
    with open(path, "rb") as f:
        data = f.read()
    body = b"".join([
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"media_content_id\"\r\n\r\n{target}\r\n".encode(),
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{fname}\"\r\n"
        f"Content-Type: {MIME[ext]}\r\n\r\n".encode(), data, f"\r\n--{boundary}--\r\n".encode()])
    req = urllib.request.Request(base + "/api/media_source/local_source/upload", data=body, method="POST",
                                 headers={"Authorization": "Bearer " + token,
                                          "Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            media_id = json.load(r).get("media_content_id")
        log(f"uploaded to HA media: {fname}")
        return media_id
    except Exception as e:  # HTTPError carries HA's reason in its body
        detail = e.read().decode(errors="replace")[:200] if hasattr(e, "read") else str(e)
        log(f"upload failed: {detail}")
        return None


NODE_NAME = "panel"   # set in main() to a filename-safe room name


_bus_seq = [0]


def bus_name():
    _bus_seq[0] += 1
    return f"ha_kiosk_capture_{os.getpid()}_{_bus_seq[0]}"


def lan_address(peer_host):
    """The panel address used to reach Home Assistant (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((peer_host, 9))
        return s.getsockname()[0]
    finally:
        s.close()


# ---------------------------------------------------------------- clip store
class Clips:
    """Short-lived files under CLIP_DIR, addressed by an unguessable token."""

    def __init__(self):
        shutil.rmtree(CLIP_DIR, ignore_errors=True)
        os.makedirs(CLIP_DIR, mode=0o700, exist_ok=True)
        self.lock = threading.Lock()
        self.items = {}                        # name -> {"path", "expires", "bytes", "mime"}
        threading.Thread(target=self._sweep_loop, daemon=True).start()

    def tmp_path(self, ext):
        return os.path.join(CLIP_DIR, f".tmp-{uuid.uuid4().hex}.{ext}")

    def add(self, tmp, ext):
        name = f"{secrets.token_urlsafe(24)}.{ext}"
        path = os.path.join(CLIP_DIR, name)
        os.rename(tmp, path)
        size = os.path.getsize(path)
        expires = int(time.time()) + TTL
        with self.lock:
            self.items[name] = {"path": path, "expires": expires, "bytes": size, "mime": MIME[ext]}
            self._enforce_cap()
        return name, size, expires

    def get(self, name):
        with self.lock:
            it = self.items.get(name)
            if it and it["expires"] > time.time() and os.path.exists(it["path"]):
                return it
        return None

    def _remove(self, name):
        it = self.items.pop(name, None)
        if it:
            try:
                os.unlink(it["path"])
            except OSError:
                pass

    def _enforce_cap(self):
        while self.items and sum(i["bytes"] for i in self.items.values()) > CAP_BYTES:
            self._remove(min(self.items, key=lambda n: self.items[n]["expires"]))   # oldest first

    def _sweep_loop(self):
        while True:
            time.sleep(5)
            self.sweep()

    def sweep(self):
        """Delete the clips whose time is up, and temp files left by a crash."""
        now = time.time()
        with self.lock:
            for n in [n for n, i in self.items.items() if i["expires"] <= now]:
                self._remove(n)
        for f in os.listdir(CLIP_DIR):         # stray temp files (crash mid-recording)
            p = os.path.join(CLIP_DIR, f)
            try:
                if f.startswith(".tmp-") and now - os.path.getmtime(p) > 120:
                    os.unlink(p)
            except OSError:
                pass


# ---------------------------------------------------------------- camera
GAIN_DEFAULT, GAIN_MIN, GAIN_MAX = 32, 16, 248
TARGET_LUMA = 105                              # mean raw level to aim for (0-255)
MEDIA_GLOB = "/dev/media*"
SENSOR_CODE, SENSOR_FOURCC = "SBGGR8_1X8", "BA81"     # 8-bit BGGR: the one layout bayer2yuv takes
RATE_CTRLS = ("frame_frequency", "frame_rate")        # the sensor's frame-rate control, by driver
# The sensor's gains for red, green and blue. The i350's driver calls the green one gamma: it has the
# number of that control, and moves only green.
WHITE_CTRLS = (("red_balance",), ("green_balance", "gamma"), ("blue_balance",))
WHITE_DEFAULT, WHITE_TOP = (1023, 562, 994), 1023
WHITE_RED, WHITE_BLUE = (0.85, 2.6), (0.9, 3.4)       # red and blue to green, from candle light to a blue sky
WHITE_STEP, WHITE_DRIFT = 0.06, 0.15           # a smaller difference is left as it is; once it has settled
H264_BITRATE = 1000000                         # v4l2h264enc; the encoder's own default is 20 Mbit/s

_ENTITY = re.compile(r"^- entity \d+: (.+) \(\d+ pads?, .*\)$")
_PAD = re.compile(r"^\s+pad(\d+): ")
_FMT = re.compile(r"^\[(?:stream:\d+ )?fmt:([^/\s\]]+)")     # a media-ctl that counts routes names the stream
_LINK = re.compile(r'^\s+-> "(.+)":(\d+) \[(.*)\]')
_CTRL = re.compile(r"^\s*(\w+) 0x[0-9a-f]+ \(\w+\)\s*:(.*)$")
_live_imx6 = []                                # the i.MX6 camera as _live_camera describes it, once looked up
_white_last = []                               # the white balance the last capture ended with
_camera_found = []                             # [] until looked up, then [the camera or None, sure?]


def _media_graph(text):
    """The entities of one `media-ctl -p` listing: name -> sensor?, capture node?, device node and
    pads (number -> media-bus code and the pad an enabled link leads to)."""
    graph, ent, pad = {}, None, None
    for line in text.splitlines():
        m = _ENTITY.match(line)
        if m:
            ent = graph[m.group(1)] = {"sensor": False, "video": False, "node": None, "pads": {}}
            pad = None
            continue
        if ent is None:
            continue
        word = line.strip()
        m = _PAD.match(line)
        if m:
            pad = ent["pads"][int(m.group(1))] = {"code": None, "to": None}
        elif word.startswith("type "):
            ent["sensor"] = " subtype Sensor " in word
            ent["video"] = word.startswith("type Node subtype V4L ")
        elif word.startswith("device node name "):
            ent["node"] = word.split()[-1]
        elif pad is not None and _FMT.match(word):
            pad["code"] = pad["code"] or _FMT.match(word).group(1)
        elif pad is not None and pad["to"] is None:
            m = _LINK.match(line)
            if m and "ENABLED" in m.group(3):
                pad["to"] = (m.group(1), int(m.group(2)))
    return graph


def _media_route(graph):
    """The camera of a media graph: the pads from a sensor along enabled links to a capture node.
    None when the graph has no such path (a codec or scaler has its own media device)."""
    for name, ent in graph.items():
        if not ent["sensor"] or not ent["node"]:
            continue
        pads, here = [], name
        for _ in range(8):                     # sensor, bridges, capture node: never a long chain
            out = next((n for n, p in sorted(graph[here]["pads"].items()) if p["to"]), None)
            if out is None:
                break
            pads.append((here, out))
            here, sink = graph[here]["pads"][out]["to"]
            if here not in graph:
                break
            if graph[here]["video"]:
                if not graph[here]["node"]:
                    break
                return {"video": graph[here]["node"], "sensor": ent["node"], "pads": pads,
                        "code": graph[name]["pads"][pads[0][1]]["code"]}
            pads.append((here, sink))
    return None


def _sensor_controls(subdev):
    """The sensor's controls from `v4l2-ctl -l`: name -> {"min", "max", "default"}.
    None when they could not be listed, which is not the same as a sensor without controls."""
    try:
        r = subprocess.run(["v4l2-ctl", "-d", subdev, "-l"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode:
        return None
    ctrls = {}
    for line in r.stdout.splitlines():
        m = _CTRL.match(line)
        if m:
            ctrls[m.group(1)] = {k: int(v) for k, v in
                                 re.findall(r"\b(min|max|default)=(-?\d+)", m.group(2))}
    return ctrls


def _camera(again=False):
    """The media-controller camera of this panel, or None for the i.MX6 camera stack.

    On the i350 the sensor is a sub-device behind a CSI receiver (seninf) and a capture unit
    (camsv). It is looked up once, by following the links of each media device from a sensor to
    a capture node, so no device name or address is assumed. A panel where no media device has
    such a path keeps the i.MX6 stack: /dev/video0 (mxc_v4l2) is the sensor there, with its
    controls. Without any media device nothing is run to find that out.

    A lookup that came out unsure (a media device that could not be read, or sensor controls that
    could not be listed: a clip made without them runs at the wrong speed) is done again when
    the next capture starts (again), not at every step of the one that is running, so that
    one capture never runs half on one camera stack and half on the other."""
    if _camera_found and (_camera_found[1] or not again):
        return _camera_found[0]
    cam, sure = None, True
    for dev in sorted(glob.glob(MEDIA_GLOB)):
        try:
            r = subprocess.run(["media-ctl", "-d", dev, "-p"],
                               capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            sure = False
            continue
        if r.returncode:                       # it ran, and could not read the device either
            sure = False
            continue
        cam = _media_route(_media_graph(r.stdout))
        if cam:
            cam["media"] = dev
            ctrls = _sensor_controls(cam["sensor"])
            cam["ctrls"] = ctrls or {}
            sure = ctrls is not None
            if sure:
                log(f"camera: {cam['video']} behind {len(cam['pads'])} pads of {dev} "
                    f"(sensor {cam['sensor']}, {cam['code']})")
            break
    _camera_found[:] = [cam, sure]
    return cam


def _live_camera(again=False):
    """_camera(), and on the i.MX6 its camera in the same shape: there one node, /dev/video0, is
    the capture node and takes the sensor's controls. None when there is no camera, or not yet an
    answer."""
    cam = _camera(again)
    if cam or not os.path.exists(CAM) or glob.glob(MEDIA_GLOB):
        return cam
    if not _live_imx6 or (again and not _live_imx6[0]["ctrls"]):
        _live_imx6[:] = [{"video": CAM, "sensor": CAM, "code": SENSOR_CODE, "pads": [], "imx6": True,
                          "ctrls": _sensor_controls(CAM) or {}}]
    return _live_imx6[0]


def _gain_range():
    """(default, lowest, highest) sensor gain."""
    cam = _camera()
    gain = cam["ctrls"].get("gain", {}) if cam else {}
    return gain.get("default", GAIN_DEFAULT), gain.get("min", GAIN_MIN), gain.get("max", GAIN_MAX)


def _sensor_settings(cam, fps=None, gain=None):
    """--set-ctrl text for the sensor sub-device: this frame rate and gain, or its defaults."""
    have, want = cam["ctrls"], []
    rate = next((n for n in RATE_CTRLS if n in have), None)
    if rate:
        want.append(f"{rate}={fps if fps is not None else have[rate].get('default', 30)}")
    if "gain" in have:
        want.append(f"gain={gain if gain is not None else have['gain'].get('default', GAIN_DEFAULT)}")
    return ",".join(want)


def _white_text(cam, white=None):
    """--set-ctrl text for this white balance (red, green, blue), or the sensor's own; "" when it
    does not have all three controls."""
    have = cam["ctrls"] if cam else {}
    names = [next((n for n in names if n in have), None) for names in WHITE_CTRLS]
    if None in names:
        return ""
    values = white or [have[n].get("default", d) for n, d in zip(names, WHITE_DEFAULT)]
    return ",".join(f"{n}={v}" for n, v in zip(names, values))


def _white_now(cam):
    """The balance to begin a capture with: the last one's, as the light is mostly still the same."""
    return _white_last[0] if _white_last and _white_text(cam) else WHITE_DEFAULT


def _white_next(white, frame, w=1280, step=WHITE_STEP):
    """The balance that makes this raw frame, taken with the balance `white`, neutral: most things in
    a room are nearly gray, so the middle half of its points should be. None when it is close enough
    or too little can be seen. The sensor has no automatic one and shows lamps as yellow."""
    red, blue, seen = [], [], 0
    for at in range(0, len(frame) - 2 * w + 1, 48 * w):
        for b, g, r in zip(frame[at:at + w:32], frame[at + 1:at + w:32], frame[at + w + 1:at + 2 * w:32]):
            seen += 1
            if g >= LIVE_BLACK + 8 and max(b, g, r) < 240:     # neither noise nor blown out
                red.append((r - LIVE_BLACK) / (g - LIVE_BLACK))
                blue.append((b - LIVE_BLACK) / (g - LIVE_BLACK))
    if len(red) < max(1, seen // 10):
        return None
    new = []
    for now, points, (low, high) in ((white[0], red, WHITE_RED), (white[2], blue, WHITE_BLUE)):
        points.sort()                          # a mean: in the dark a point has only a few steps
        half = points[len(points) // 4:len(points) - len(points) // 4]
        middle = max(0.05, sum(half) / len(half))
        new.append(min(high, max(low, now / white[1] / middle)))
    if all(abs(n * white[1] / now - 1) < step for n, now in zip(new, (white[0], white[2]))):
        return None
    top = max(*new, 1.0)                       # the largest gain at its most: no color is cut off early
    return tuple(round(WHITE_TOP * v / top) for v in (new[0], 1.0, new[1]))


def _media_setup(w, h, fps, gain):
    """Before streaming from a media-controller camera: give every pad between the sensor and the
    capture node the sensor's format (the driver refuses to start the stream until they agree;
    libcamera does the same for Brilliant's own UI and also leaves them set), then set the
    sensor's frame rate and gain, which are controls of the sensor sub-device there. Nothing to
    do on the i.MX6, where the capture node takes all of it in the streaming command."""
    cam = _camera()
    if not cam:
        return
    if cam["code"] != SENSOR_CODE:
        raise RuntimeError(f"unsupported camera format {cam['code']}")
    fmt = f"[fmt:{cam['code']}/{w}x{h} field:none]"
    r = subprocess.run(["media-ctl", "-d", cam["media"], "-V",
                        ", ".join(f'"{entity}":{pad} {fmt}' for entity, pad in cam["pads"])],
                       capture_output=True, text=True, timeout=15)
    if r.returncode:
        raise RuntimeError(f"camera setup failed: {(r.stderr or r.stdout).strip()[-150:] or r.returncode}")
    ctrls = _sensor_settings(cam, fps, gain)
    if ctrls:
        r = subprocess.run(["v4l2-ctl", "-d", cam["sensor"], f"--set-ctrl={ctrls}"],
                           capture_output=True, text=True, timeout=15)
        if r.returncode:                       # a clip at the sensor's own rate would play too slowly
            raise RuntimeError(f"camera setup failed: {(r.stderr or r.stdout).strip()[-150:] or r.returncode}")


def _clip_rate_check():
    """A clip is stamped with the frame rate it asked for, so a media-controller camera whose
    sensor rate cannot be set (no such control, or its controls could not be listed) is refused:
    recorded at the sensor's own rate it would play several times too slowly and still look fine
    to the service. The i.MX6 capture node takes the rate in the streaming command."""
    cam = _camera(again=True)
    if cam and not any(name in cam["ctrls"] for name in RATE_CTRLS):
        raise RuntimeError("camera setup failed: the sensor's frame rate cannot be set")


def _stream_cmd(w, h, fps, count, skip, raw, gain):
    """The v4l2-ctl command that writes raw BGGR frames to a file. i.MX6: input 1 is the sensor,
    and frame rate and gain are controls of the capture node."""
    cam = _camera()
    if cam:
        return ["v4l2-ctl", "-d", cam["video"],
                f"--set-fmt-video=width={w},height={h},pixelformat={SENSOR_FOURCC}",
                "--stream-mmap", f"--stream-skip={skip}", f"--stream-count={count}", f"--stream-to={raw}"]
    return ["v4l2-ctl", "-d", CAM, "--set-input=1",
            f"--set-fmt-video=width={w},height={h},pixelformat=BA81", f"--set-ctrl=frame_rate={fps}",
            f"--set-ctrl=gain={gain}",
            "--stream-mmap", f"--stream-skip={skip}", f"--stream-count={count}", f"--stream-to={raw}"]


def _v4l2_restore():
    cam = _camera()
    white = _white_text(cam or (_live_imx6[0] if _live_imx6 else None))
    if cam:                                    # the stream ending released it; back to the defaults
        ctrls = ",".join(filter(None, (_sensor_settings(cam), white)))
        if ctrls:
            subprocess.run(["v4l2-ctl", "-d", cam["sensor"], f"--set-ctrl={ctrls}"],
                           capture_output=True, timeout=15)
        return
    subprocess.run(["v4l2-ctl", "-d", CAM, "--set-input=0",
                    "--set-fmt-video=width=1280,height=720,pixelformat=BA81",
                    "--set-ctrl=frame_rate=30", f"--set-ctrl=gain={GAIN_DEFAULT}",
                    *([f"--set-ctrl={white}"] if white else [])],
                   capture_output=True, timeout=15)


def _auto_gain(w, h, probe):
    """Simple auto-exposure. Brilliant's own UI adjusts the sensor live; recording to a file skips
    that, so frames come out very dark at the default gain. Meter a frame, scale the sensor gain
    toward TARGET_LUMA, repeat up to 3 times. Returns the gain to record with. The white balance is
    found on the way and stays set."""
    gain, low, high = _gain_range()
    cam = _live_camera()
    white = _white_now(cam)
    has_white = bool(_white_text(cam)) and _sensor_set(cam, _white_text(cam, white))
    for _ in range(3):
        _media_setup(w, h, 30, gain)
        subprocess.run(_stream_cmd(w, h, 30, 1, 2, probe, gain), capture_output=True, timeout=15)
        try:
            with open(probe, "rb") as f:
                d = f.read(w * h)
        except OSError:
            break
        if len(d) < w * h:
            break
        mean = max(1.0, sum(d[::101]) / len(d[::101]))
        new = int(min(high, max(low, gain * TARGET_LUMA / mean)))
        balance = _white_next(white, d, w) if has_white else None
        if balance and _sensor_set(cam, _white_text(cam, balance)):
            white, _white_last[:] = balance, [balance]
        elif abs(new - gain) <= max(2, gain // 8):
            break
        gain = new
    try:
        os.remove(probe)
    except OSError:
        pass
    return gain


def _capture_raw(w, h, fps, count, skip, raw, gain=GAIN_DEFAULT):
    """Raw BGGR frames from the sensor into a file in tmpfs. (The mxc capture driver rejects
    v4l2src's TRY_FMT, so v4l2-ctl is the source. Frames go to a file rather than a pipe: reads
    from a pipe arrive in 64 KB pieces, and the encoder would treat each piece as a frame.)"""
    _media_setup(w, h, fps, gain)
    return subprocess.Popen(_stream_cmd(w, h, fps, count, skip, raw, gain),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _jpeg_encoder():
    """The JPEG encoder element: the VPU's on the i.MX6, the software one on the i350."""
    return ["jpegenc"] if _camera() else ["imxvpuenc_jpeg"]


def _h264_encoder(fps):
    """From 640x360 NV12 frames to H.264: the VPU on the i.MX6, the V4L2 codec on the i350."""
    if _camera():
        # A key frame every 2 s and a bit rate (the codec's own default would fill the clip store
        # in seconds). Without the level in the caps the stream is marked level 1, which 640x360
        # is not. The codec takes all 360 lines.
        return ["videoconvert", "!", "video/x-raw,format=NV12", "!", "v4l2h264enc",
                f"extra-controls=controls,video_bitrate={H264_BITRATE},video_gop_size={fps * 2}", "!",
                "video/x-h264,level=(string)3"]
    # the VPU encoder works in 16-line blocks: 360 lines gave a green bar, so crop to 352
    return ["videocrop", "bottom=8", "!", "videoconvert", "!",
            "video/x-raw,format=NV12,width=640,height=352", "!", "imxvpuenc_h264"]


def _whole_frames(raw, frame):
    """Drop a partial last frame (left when a recording is stopped early). Returns the frame count."""
    size = os.path.getsize(raw) if os.path.exists(raw) else 0
    n = size // frame
    if size != n * frame:
        with open(raw, "r+b") as f:
            f.truncate(n * frame)
    return n


def _encode(w, h, fps, raw, encoder, out, downsample=False):
    """Debayer (Brilliant's bayer2yuv) and encode whole frames read from the raw file."""
    return subprocess.Popen(
        ["gst-launch-1.0", "-q", "filesrc", f"location={raw}", f"blocksize={w * h}", "!",
         f"video/x-bayer,format=bggr,width={w},height={h},framerate={fps}/1", "!",
         "bayer2yuv", *(["downsample=1"] if downsample else []), "!", *encoder, "!", "filesink", f"location={out}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


# ---------------------------------------------------------------- recorder
class Recorder:
    def __init__(self, clips, publish):
        self.clips, self.publish = clips, publish
        self.lock = threading.Lock()
        self.state, self.kind, self.source, self.request_id = "idle", None, None, None
        self.t0, self.max, self.level = 0.0, 0.0, 0.0
        self.error, self.last, self.reply = None, None, None
        self.stop_ev, self.cancel_ev = threading.Event(), threading.Event()
        self.procs = []
        self.previewing = False
        self.last_ha = 0.0
        self.state_cb = lambda s: None
        self.live = None                       # the live view (Live), with CAPTURE_LIVE_VIEW=1

    def camera_busy(self):
        """A snapshot, clip or preview frame has the camera. Call with self.lock held."""
        return self.previewing or (self.state in ("recording", "processing")
                                   and self.kind in ("video", "snapshot"))

    def _set(self, state):
        self.state = state
        self.state_cb(state)

    def status(self):
        r = self.reply
        if r and r["until"] and time.time() > r["until"]:
            self.reply = r = None
        busy = self.state in ("recording", "processing")
        return {"enabled": True, "audio": AUDIO, "video": VIDEO, "state": self.state,
                "kind": self.kind if busy else None, "source": self.source if busy else None,
                "elapsed": round(time.monotonic() - self.t0, 1) if self.state == "recording" else 0,
                "max": self.max if busy else MAX_SECS,
                "level": round(self.level, 3) if self.state == "recording" else 0,
                "last": self.last, "reply": {"text": r["text"], "ts": r["ts"], "clear_after": r["clear_after"]} if r else None,
                "error": self.error, "live": self.live.status() if self.live else None}

    def set_reply(self, text, clear_after):
        text = str(text or "").strip()[:500]
        if not text:
            self.reply = None
            return
        try:
            ca = float(clear_after)
        except (TypeError, ValueError):
            ca = 30.0
        self.reply = {"text": text, "ts": int(time.time()), "clear_after": ca,
                      "until": time.time() + ca if ca > 0 else 0}

    def start(self, kind, source="panel", secs=None, request_id=None):
        """Returns (ok, reason)."""
        if kind not in EVENT:
            return False, "unknown kind"
        if kind == "audio" and not AUDIO:
            return False, "microphone locked"
        if kind in ("video", "snapshot") and not VIDEO:
            return False, "camera locked" if CAM_DENIED else "video capture is off (CAPTURE_VIDEO=0)"
        if source == "ha" and TAB_HIDDEN:
            return False, "the Capture tab is off (CAPTURE_HIDE_TAB=1)"
        with self.lock:
            if kind in ("video", "snapshot") and self.live:
                self.live.make_way()
                if self.live.camera_taken():
                    return False, "busy"       # one owner: a live viewing is refused to, not shared with
            if self.previewing or self.state in ("recording", "processing"):
                return False, "busy"
            if source == "ha":
                if time.monotonic() - self.last_ha < HA_INTERVAL:
                    return False, "rate limited"
                self.last_ha = time.monotonic()
            cap = VIDEO_MAX if kind == "video" else (0 if kind == "snapshot" else MAX_SECS)
            try:
                want = float(secs) if secs is not None else cap
            except (TypeError, ValueError):
                want = cap
            self.kind, self.source, self.request_id = kind, source, request_id
            self.max = max(1.0, min(want, cap)) if cap else 0
            self.error, self.level = None, 0.0
            self.stop_ev.clear()
            self.cancel_ev.clear()
            self.t0 = time.monotonic()
            self._set("processing" if kind == "snapshot" else "recording")
        target = {"audio": self._audio, "video": self._video, "snapshot": self._snapshot}[kind]
        threading.Thread(target=self._run, args=(target,), daemon=True).start()
        log(f"{kind} started ({source}{', request ' + str(request_id) if request_id else ''})")
        return True, ""

    def stop(self):
        if self.state != "recording":
            return False
        self.stop_ev.set()
        self._end_procs()
        return True

    def cancel(self):
        if self.state not in ("recording", "processing"):
            return False
        self.cancel_ev.set()
        self.stop_ev.set()
        self._end_procs(kill=True)
        return True

    def _end_procs(self, kill=False):
        """Stopping the camera source makes gst see EOS, so mp4mux still writes a valid file."""
        for p in list(self.procs[:1] if not kill else self.procs):
            try:
                p.kill() if kill else p.terminate()
            except OSError:
                pass

    def _run(self, target):  # noqa: C901 (record -> store -> optional HA upload -> event)
        kind, source, rid = self.kind, self.source, self.request_id
        tmp = None
        try:
            tmp, ext, duration = target()
            if self.cancel_ev.is_set():
                log(f"{kind} cancelled")
                self._set("idle")
                return
            if not tmp or not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
                raise RuntimeError("nothing was recorded")
            name, size, expires = self.clips.add(tmp, ext)
            tmp = None
            clip_id = str(uuid.uuid4())
            media_id = upload_to_ha(os.path.join(CLIP_DIR, name), kind, ext, clip_id) if UPLOAD else None
            self.last = {"clip_id": clip_id, "kind": kind, "duration": duration, "bytes": size,
                         "expires": expires}
            self._set("idle")
            log(f"{kind} published: {size} B, {duration} s")
            self.publish(EVENT[kind], {"clip_id": clip_id, "name": name, "mime": MIME[ext],
                                       "duration": duration, "bytes": size, "expires": expires,
                                       "source": source, "request_id": rid, "error": None,
                                       "media_id": media_id})
        except Exception as e:
            if self.cancel_ev.is_set():        # it stopped because it was called off: not an error
                log(f"{kind} cancelled")
                self._set("idle")
                return
            self.error = str(e)[:200]
            log(f"{kind} failed: {self.error}")
            self._set("error")
            self.publish("capture_error", {"clip_id": str(uuid.uuid4()), "name": None, "mime": None,
                                           "duration": 0, "bytes": 0, "expires": None,
                                           "source": source, "request_id": rid, "error": self.error})
            time.sleep(3)
            if self.state == "error":
                self._set("idle")
        finally:
            self.level = 0.0
            self.procs = []
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    # --- audio
    def _audio(self):
        import alsaaudio
        tmp = self.clips.tmp_path("wav")
        pcm = alsaaudio.PCM(alsaaudio.PCM_CAPTURE, device=MIC, rate=RATE, channels=1,
                            format=alsaaudio.PCM_FORMAT_S16_LE, periodsize=CHUNK)
        frames = 0
        settle = _common().MicSettle(RATE)
        try:
            with wave.open(tmp, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(RATE)
                limit = int(self.max * RATE)
                while not self.stop_ev.is_set() and frames < limit:
                    n, buf = pcm.read()
                    if n <= 0 or not settle.ready(buf):    # not the mic's switch-on thump
                        continue
                    buf = buf[:min(n, limit - frames) * 2]
                    w.writeframes(buf)
                    frames += len(buf) // 2
                    cnt = len(buf) // 2
                    if cnt:
                        s = struct.unpack(f"<{cnt}h", buf)
                        rms = math.sqrt(sum(x * x for x in s[::4]) / len(s[::4]))
                        self.level = min(1.0, rms / 6000.0)
        finally:
            pcm.close()                        # the mic is closed as soon as the clip ends
        self.level = 0.0
        if not frames and settle.held and not self.cancel_ev.is_set():
            # Stopped while the microphone was still settling: every block was held back, and an
            # empty clip must not be published.
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise RuntimeError("nothing was recorded")
        self._set("processing")
        return tmp, "wav", round(frames / RATE, 1)

    # --- camera
    def _wait_gst(self, gst, timeout):
        try:
            _, err = gst.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            gst.kill()
            _, err = gst.communicate()
            raise RuntimeError("encoder timed out")
        if gst.returncode and not self.cancel_ev.is_set():
            raise RuntimeError((err or b"").decode(errors="replace").strip()[-200:] or "encoder failed")

    def preview_frame(self):
        """One local display frame; do not register, publish or upload a clip."""
        if not VIDEO:
            return 403, {}
        with self.lock:
            if self.live:
                self.live.make_way()
                if self.live.camera_taken():
                    return 409, {}
            if self.previewing or self.state in ("recording", "processing"):
                return 409, {}
            self.previewing = True
        try:
            path, _, _ = self._snapshot()
            try:
                with open(path, "rb") as frame:
                    return 200, {"jpeg": base64.b64encode(frame.read()).decode("ascii")}
            finally:
                os.remove(path)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            log("panel camera preview frame unavailable")
            return 503, {}
        finally:
            with self.lock:
                self.previewing = False

    def _snapshot(self):
        tmp, raw = self.clips.tmp_path("jpg"), self.clips.tmp_path("raw")
        w, h = 1280, 720
        try:
            _camera(again=True)                         # a clip starts at _clip_rate_check instead
            gain = _auto_gain(w, h, raw)
            v4l2 = _capture_raw(w, h, 30, 1, 3, raw, gain)
            self.procs = [v4l2]
            try:
                v4l2.wait(timeout=15)
            except subprocess.TimeoutExpired:
                v4l2.kill()
            _v4l2_restore()                             # camera released (LED off) before encoding
            if _whole_frames(raw, w * h) < 1:
                raise RuntimeError("the camera returned no frame")
            _brighten_file(raw, w * h, gain)
            gst = _encode(w, h, 30, raw, _jpeg_encoder(), tmp)
            self.procs = [gst]
            self._wait_gst(gst, 30)
        except Exception:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        finally:
            self.procs = []
            _v4l2_restore()
            try:
                os.remove(raw)
            except OSError:
                pass
        return tmp, "jpg", 0

    def _video(self):
        tmp, raw = self.clips.tmp_path("mp4"), self.clips.tmp_path("raw")
        # Capture at the sensor's native 1280x720: at 640x360 the driver still hands out full-size
        # buffers and ignores the frame-rate control. bayer2yuv downsample=1 halves it to 640x360.
        w, h, fps, ow, oh = 1280, 720, 5, 640, 360
        try:
            _clip_rate_check()
            gain = _auto_gain(w, h, raw)
            # The i350's sensor takes two frames to settle after a gain or frame-rate change (the
            # first comes out black), so one more is skipped there.
            v4l2 = _capture_raw(w, h, fps, int(self.max * fps), 2 if _camera() else 1, raw, gain)
            self.procs = [v4l2]
            while v4l2.poll() is None and not self.stop_ev.is_set():
                if time.monotonic() - self.t0 > self.max + 5:
                    break
                time.sleep(0.1)
            if v4l2.poll() is None:
                v4l2.terminate()
            try:
                v4l2.wait(timeout=5)
            except subprocess.TimeoutExpired:
                v4l2.kill()
            _v4l2_restore()                             # camera released (LED off) before encoding
            self._set("processing")
            frames = _whole_frames(raw, w * h)
            if frames < 1 or self.cancel_ev.is_set():
                raise RuntimeError("nothing was recorded")
            _brighten_file(raw, w * h, gain)
            secs = round(frames / fps, 1)
            # bayer2yuv drops timestamps and mp4mux needs them: copy to system memory (videoconvert)
            # and let rawvideoparse stamp each frame from the frame rate.
            gst = _encode(w, h, fps, raw,
                          ["videoconvert", "!", "video/x-raw,format=NV12", "!", "queue", "!",   # queue: keep rawvideoparse in push mode
                           "rawvideoparse", "use-sink-caps=false", "format=nv12", f"width={ow}", f"height={oh}",
                           f"framerate={fps}/1", "!",
                           *_h264_encoder(fps), "!", "h264parse", "!", "mp4mux"], tmp,
                          downsample=True)
            self.procs = [gst]
            self._wait_gst(gst, 60)
        except Exception:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        finally:
            self.procs = []
            _v4l2_restore()
            try:
                os.remove(raw)
            except OSError:
                pass
        return tmp, "mp4", secs


# ---------------------------------------------------------------- live view
# Home Assistant's MJPEG IP Camera integration pulls /live.mjpg from the clip server. LivePipe is
# the processes and the frames of one camera run, Live decides who may watch and when the camera
# runs. A camera picture exists only in pipes and in this process's (locked) memory: no code path
# here writes one to a file.
_PART = re.compile(rb"Content-Length: (\d+)\r\n\r\n")
_HANGUP = select.POLLERR | select.POLLHUP | getattr(select, "POLLRDHUP", 0)
_SECRET = re.compile(r"[A-Za-z0-9_-]{32,}")
_BLANK_JPEG = base64.b64decode(                # a small grey picture, until the status pictures are made
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABsSFBcUERsXFhceHBsgKEIrKCUlKFE6PTBCYFVlZF9VXVtqeJmBanGQc1tdhbWG"
    "kJ6jq62rZ4C8ybqmx5moq6T/wAALCAAkAEABAREA/8QAFQABAQAAAAAAAAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAAAAAA"
    "AAAA/9oACAEBAAA/AIoAAAAAAAAAAAAD/9k=")
LIVE_TEXT = {                                  # the status pictures: what a viewer is shown instead of the camera
    "idle": "Live view ready",
    "starting": "Starting camera...",
    "live": "Live view is on",
    "stuck": "Camera did not stop",
    "off": "Live view is switched off",
    "limit": "Time limit reached - switch Live view allowed on again",
    "blocked": "Stopped at the panel",
    "busy": "Camera busy - try again",
    "wait": "Camera not ready - try again",
    "screen": "Not started: the panel screen is off",
    "dim": "Not started: the panel screen is too dim",
    "unconfirmed": "Not started: the panel could not show the camera notice",
    "notice": "Stopped: the panel could not show the camera notice",
    "ended": "Live view ended",
}
_driver_was_quiet = []                         # [True]: its debug output was off before a viewing
_stdbuf_found = []                             # [] until looked up, then [usable?]
_live_said = set()                             # log lines that are written once


class _LiveCancelled(Exception):
    """The viewing was called off while the camera was being set up."""


def _live_secret():
    """The stream secret, "" when its file is missing, unreadable or malformed. Read for every
    request, so a new secret needs no restart."""
    try:
        with open(LIVE_SECRET, encoding="ascii") as f:
            text = f.read(256).strip()
    except (OSError, ValueError):
        return ""
    return text if _SECRET.fullmatch(text) else ""


def _new_secret():
    """Write a new stream secret (256 random bits, 0600, replaced whole) and return it."""
    secret = secrets.token_urlsafe(32)
    os.makedirs(os.path.dirname(LIVE_SECRET), mode=0o700, exist_ok=True)
    tmp = LIVE_SECRET + ".tmp"
    try:                                       # a leftover temp file may carry a wider mode; never reuse it
        os.unlink(tmp)
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        os.fchmod(f.fileno(), 0o600)           # independent of the caller's umask
        f.write(secret + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, LIVE_SECRET)
    return secret


def _still_key(secret):
    """The key of the still address, derived from the stream secret. Every open dashboard fetches
    the still every 10 s, in clear text; this way the secret that opens the camera crosses the
    network only when someone watches. The still key opens status pictures, and with
    CAPTURE_LIVE_STILL_SECS single pictures of the room: then whoever reads it off the network can
    fetch those, though only from an allowed host."""
    digest = hmac.new(secret.encode(), b"still", "sha256").digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _lock_memory():
    """Keep this process's memory out of the swap file, which is on the panel's flash: camera
    pictures pass through it. MCL_ONFAULT locks the pages that are used, not every thread's whole
    stack. "" when locked, else why not."""
    try:
        import ctypes                          # only the live view needs it
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.mlockall(1 | 2 | 4):           # MCL_CURRENT | MCL_FUTURE | MCL_ONFAULT
            return os.strerror(ctypes.get_errno())
    except (ImportError, OSError, AttributeError) as e:
        return str(e)
    return ""


def _keep_off_disk():
    """No core file of this service or its children. And, as far as that goes (the camera source
    and the encoder are other processes and cannot be locked from here), no swapping in the
    service's own control group."""
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ImportError, OSError, ValueError):
        pass
    try:
        with open("/proc/self/cgroup") as f:
            group = next((line.strip().split(":", 2)[2] for line in f if ":memory:" in line), "")
        if group.endswith(".service"):
            with open(f"/sys/fs/cgroup/memory{group}/memory.swappiness", "w") as f:
                f.write("0\n")
    except (OSError, IndexError):
        pass


def _live_support(web=False):
    """Can this panel do it? ("yes" | "no" | "unknown", why not, final?). It needs the native UI
    (the web UI has no camera notice) and a camera whose frame rate can be set. Without any camera
    device nothing is run and nothing is remembered, so it is asked again later."""
    if web:
        return "no", "the web UI has no camera notice", True
    if not glob.glob(MEDIA_GLOB) and not os.path.exists(CAM):
        return "no", "no media device", False
    cam = _live_camera(again=True)
    if not _camera_found[1] or (cam and not cam["ctrls"]):
        return "unknown", "the camera could not be read", False
    if not cam or cam["code"] != SENSOR_CODE or not any(n in cam["ctrls"] for n in RATE_CTRLS):
        return "no", "no media-controller camera", True
    return "yes", "", True


def _pipe_size(fd):
    try:
        fcntl.fcntl(fd, getattr(fcntl, "F_SETPIPE_SZ", 1031), LIVE_PIPE)
    except OSError:                            # a system without it (tests use small frames)
        pass


def _read_frame(fd, view):
    """Fill view from fd. False at end of stream; a partial last frame is thrown away."""
    got = 0
    while got < len(view):                     # with stdbuf a frame arrives in one read
        n = os.readv(fd, [view[got:]])
        if n <= 0:
            return False
        got += n
    return True


def _pipe_empty(fd):
    """True when the reader has taken everything that was written (FIONREAD == 0)."""
    import termios
    return struct.unpack("i", fcntl.ioctl(fd, termios.FIONREAD, b"\0\0\0\0"))[0] == 0


def _write_all(fd, view):
    sent = os.write(fd, view)                  # an empty 1 MiB pipe takes a frame in one write
    while sent < len(view):
        sent += os.write(fd, view[sent:])


def _shut(f):
    try:
        if f is not None:
            f.close()                          # closing twice is harmless
    except OSError:
        pass


def _jpeg_parts(read):
    """Whole JPEGs out of multipartmux's byte stream; read(n) returns b"" at the end."""
    buf = b""
    while True:
        m = _PART.search(buf)
        if m and len(buf) - m.end() >= int(m.group(1)):
            end = m.end() + int(m.group(1))
            yield buf[m.end():end]
            buf = buf[end:]
            continue
        data = read(65536)
        if not data or len(buf) > 4 * LIVE_FRAME:      # end of stream, or not multipart at all
            return
        buf += data


def _stream_state(cam):
    """"stream on" / "stream off" as the kernel reports it, "" when it cannot be read."""
    try:
        with open(f"/sys/class/video4linux/{os.path.basename(cam['video'])}/stream") as f:
            return f.read().strip()
    except OSError:
        if "stream" not in _live_said:
            _live_said.add("stream")
            log("live view: the kernel's stream state cannot be read, so a stop is not checked against it")
        return ""


def _motion():
    """When movement last started, as ha-kiosk-bridge.py writes it; "" when there is none yet."""
    try:
        with open(MOTION_FILE, encoding="ascii", errors="replace") as f:
            return f.read(32).strip()
    except OSError:
        return ""


def _screen_dark():
    """"" when the panel's notice can be seen: the display service reports "awake" and the
    backlight itself is on at LIVE_MIN_LEVEL or more (Home Assistant can set the day brightness
    down to 1). Else the status picture that says why: "screen" or "dim". Anything that cannot be
    read counts as dark, so without a display service the camera does not start."""
    try:
        with open(DISPLAY_STATE) as f:         # written 1 s after the screen was lit, and before it goes dark
            if f.read().strip() != "awake":
                return "screen"
        common = _common()
        with open(os.path.join(common.BACKLIGHT_DIR, "bl_power")) as f:
            power = int(f.read().strip())
        with open(os.path.join(common.BACKLIGHT_DIR, "brightness")) as f:
            raw = int(f.read().strip())
    except (OSError, ValueError):
        return "screen"
    if power != 0 or raw <= 0:
        return "screen"
    return "dim" if common.raw_to_level(raw, common.backlight_max()) < LIVE_MIN_LEVEL else ""


def _live_exposure(gain, exposure, level, lim):
    """The next (gain, exposure) for this mean level, or None when it is close enough or nothing is
    left to change. lim: g_min, g_max, e_min, e_max (e_max is the sensor's default exposure: the
    loop never goes longer). Gain moves first; exposure only shortens once gain is at its minimum.
    The sensor's own auto_exposure does nothing without Brilliant's camera stack."""
    ratio = (TARGET_LUMA - LIVE_BLACK) / max(0.5, level - LIVE_BLACK)
    if 0.8 <= ratio <= 1.25:                   # level about 85 to 130 of 255
        return None
    ratio = min(2.0, max(0.5, ratio))          # one stop per change: a clipped frame hides the real ratio
    total = gain * exposure * ratio
    new_gain = max(1, int(min(lim["g_max"], max(lim["g_min"], total / lim["e_max"]))))
    new_exp = int(min(lim["e_max"], max(lim["e_min"], total / new_gain)))
    return None if (new_gain, new_exp) == (gain, exposure) else (new_gain, new_exp)


def _dark_curve(level):
    """The exponent of the tone curve for a frame this dark, 1.0 for none, in steps of 0.05.

    The sensor's values are proportional to the light and nothing after it corrects that, so a dim
    room comes out nearly black where any other camera shows it. In a room that the highest gain
    cannot bring to the aimed-for level, the middle tones are lifted towards it instead."""
    aim = 0.8 * (TARGET_LUMA - LIVE_BLACK)     # where the exposure loop is content: no jump there
    have = max(1.0, level - LIVE_BLACK)
    if have >= aim:
        return 1.0
    span = 255 - LIVE_BLACK
    curve = math.log(aim / span) / math.log(have / span)
    return round(max(LIVE_CURVE_MIN, curve) * 20) / 20


@functools.lru_cache(maxsize=16)
def _curve_table(curve):
    """For bytes.translate(): the curve above the dark level, black below it."""
    black, span = LIVE_BLACK - 1, 256 - LIVE_BLACK
    return bytes(min(255, round(255 * (max(0.0, v - black) / span) ** curve)) for v in range(256))


def _brighten_file(raw, frame, gain):
    """The same for a recorded file of whole frames, in place."""
    if gain < _gain_range()[2] or not os.path.exists(raw):
        return
    with open(raw, "r+b") as f:
        while True:
            at, data = f.tell(), f.read(frame)
            if not data:
                return
            if not at:                         # one curve for the whole clip: it does not flicker
                sample = data[::LIVE_STRIDE]
                curve = _dark_curve(sum(sample) / len(sample))
                if curve == 1.0:
                    return
            f.seek(at)
            f.write(data.translate(_curve_table(curve)))


def _sensor_set(cam, text, timeout=15):
    """Set controls of the sensor sub-device (it takes them while streaming). True when it did."""
    try:
        return not subprocess.run(["v4l2-ctl", "-d", cam["sensor"], f"--set-ctrl={text}"],
                                  capture_output=True, timeout=timeout).returncode
    except (OSError, subprocess.SubprocessError):
        return False


def _stdbuf():
    """True when `stdbuf -o0` works here (the binary and its library): with it v4l2-ctl hands over
    each frame in one write, without it the relay costs several times the CPU."""
    if not _stdbuf_found:
        ok = False
        if shutil.which("stdbuf"):
            try:
                ok = not subprocess.run(["stdbuf", "-o0", "true"], capture_output=True, timeout=5).returncode
            except (OSError, subprocess.SubprocessError):
                ok = False
        _stdbuf_found[:] = [ok]
    return _stdbuf_found[0]


def _live_input(cam):
    """Select the sensor of an i.MX6 panel (input 1; it stays selected). A command of its own: v4l2-ctl
    says so on its standard output, and in front of the frames those 43 bytes moved every pixel of the
    stream, so that the colors were taken from the wrong ones and the picture was purple."""
    if cam.get("imx6"):
        subprocess.run(["v4l2-ctl", "-d", cam["video"], "--set-input=1"], capture_output=True, timeout=15, check=True)


def _live_source_cmd(cam, count, fps=None, gain=None, exposure=None):
    """The v4l2-ctl command that writes raw BGGR frames to its standard output. The frame count is
    the time limit once more, kept by v4l2-ctl itself: it ends the stream when the manager thread
    and the timer both fail while the relay still reads. It does not cover a frozen service: the
    pipe then fills after one frame and v4l2-ctl waits in its write, with the camera on. On the
    i.MX6 frame rate, gain and exposure go in the same command, but not the input (_live_input)."""
    own = []
    if cam.get("imx6"):
        ctrls = _sensor_settings(cam, fps, gain) + (f",exposure={exposure}" if "exposure" in cam["ctrls"] else "")
        own = [f"--set-ctrl={ctrls}"]
    return ([*(["stdbuf", "-o0"] if _stdbuf() else []), "v4l2-ctl", "-d", cam["video"], *own,
             f"--set-fmt-video=width={LIVE_W},height={LIVE_H},pixelformat={SENSOR_FOURCC}",
             "--stream-mmap", f"--stream-count={count}", "--stream-to=-"])


def _live_encode_cmd(fps, quality, fd, size=None):
    """Whole raw frames on standard input to JPEGs of LIVE_SIZE, as multipart, on file descriptor
    fd. Software elements only, so this pipeline may be terminated."""
    half = ["downsample=1"] if (size or LIVE_SIZE) == "640x360" else []
    return ["gst-launch-1.0", "-q", "fdsrc", "fd=0", f"blocksize={LIVE_FRAME}", "!",
            f"video/x-bayer,format=bggr,width={LIVE_W},height={LIVE_H},framerate={fps}/1", "!",
            "bayer2yuv", *half, "!", "jpegenc", f"quality={quality}", "!",
            "multipartmux", "boundary=frame", "!", "fdsink", f"fd={fd}", "sync=false"]


def _live_h264_cmd(fps, fd, size=None, sound=None, imx6=False):
    """Whole raw frames on standard input to H.264 in a Matroska stream on file descriptor fd, with
    a key frame every second; sound: a file descriptor with the microphone's raw audio. Matroska
    says up front what is in it: Home Assistant's ffmpeg shows it after half a second, and listens
    to an MPEG transport stream for five. version=2 for SimpleBlocks, which _MkvStart reads."""
    small = (size or LIVE_SIZE) == "640x360"
    kbit = (1000 if fps > 10 else 400) if small else 2000 if fps <= 15 else 3000
    if imx6:                                   # the VPU works in 16-line blocks: 360 lines become 352
        encoder = [*(["videocrop", "bottom=8", "!", "videoconvert", "!",
                      "video/x-raw,format=NV12,width=640,height=352", "!"] if small else []),
                   # closed groups: else only the first key frame is one a browser can begin at
                   "imxvpuenc_h264", f"bitrate={kbit}", f"gop-size={fps}", "closed-gop-interval=1"]
    else:
        encoder = ["v4l2h264enc", f"extra-controls=controls,video_bitrate={kbit * 1000},video_gop_size={fps}", "!",
                   f"video/x-h264,profile=(string)baseline,level=(string){'3' if small else '3.1'}"]
    cmd = ["gst-launch-1.0", "matroskamux", "name=mux", "streamable=true", "version=2", "!",
           "fdsink", f"fd={fd}", "sync=false", "async=false",
           "fdsrc", "fd=0", f"blocksize={LIVE_FRAME}", "do-timestamp=true", "!",
           f"video/x-bayer,format=bggr,width={LIVE_W},height={LIVE_H},framerate={fps}/1", "!",
           "bayer2yuv", *(["downsample=1"] if small else []), "!",
           "videorate", "skip-to-first=true", "!", f"video/x-raw,framerate={fps}/1", "!",
           *encoder, "!", "h264parse", "config-interval=-1", "!", "queue", "!", "mux."]
    if sound is not None:
        cmd += ["fdsrc", f"fd={sound}", f"blocksize={CHUNK * 2}", "do-timestamp=true", "!",
                f"audio/x-raw,format=S16LE,rate={RATE},channels=1,layout=interleaved", "!",
                "queue", "!", "audiorate", "tolerance=100000000", "!", "audioconvert", "!",
                "audioresample", "!", "audio/x-raw,rate=48000", "!",
                "lamemp3enc", "target=bitrate", "bitrate=64", "cbr=true", "mono=true", "!",
                "mpegaudioparse", "!", "queue", "!", "mux."]
    return cmd


def _encoder_log(quiet):
    """Turn the hardware encoder's debug output down while it runs, and back up after. Two
    writers: the kernel driver (its switch), and the vpud daemon, whose highest level journald
    reads from a link systemd keeps in /run. journald remembers the last level it read, so the
    link is set back to 7 (everything) and left, not removed. A link that says something else is
    not ours. Both are gone at a reboot; a failure only costs log lines."""
    try:
        level = os.readlink(VPUD_LOG_LEVEL)
    except OSError:
        level = ""
    if level not in ("", "5", "7") or (not quiet and level != "5"):
        return
    try:                                       # the link first: it is what says that both are ours
        with contextlib.suppress(OSError):
            os.unlink(VPUD_LOG_LEVEL + ".kiosk")
        os.symlink("5" if quiet else "7", VPUD_LOG_LEVEL + ".kiosk")
        os.replace(VPUD_LOG_LEVEL + ".kiosk", VPUD_LOG_LEVEL)
    except OSError as e:
        log(f"live view: the encoder's log level could not be set: {e}")
        return
    with contextlib.suppress(OSError):         # another driver: its lines stay
        with open(ENCODER_DEBUG, encoding="ascii") as f:
            now = f.read(1)
        if quiet and level != "5":
            _driver_was_quiet[:] = [now == "N"]            # then it is not ours to switch back on
        if now != "N" if quiet else _driver_was_quiet != [True]:
            with open(ENCODER_DEBUG, "w", encoding="ascii") as f:
                f.write("N" if quiet else "Y")


def _notice_jpeg(text):
    """A 640x360 status picture with one line of text, or None when it could not be made."""
    try:
        r = subprocess.run(
            ["gst-launch-1.0", "-q", "videotestsrc", "num-buffers=1", "pattern=black", "!",
             "video/x-raw,width=640,height=360", "!", "textoverlay", f"text={text}",
             "valignment=center", "halignment=center", "font-desc=Sans 22", "!",
             "jpegenc", "quality=60", "!", "fdsink", "fd=1"], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    out = r.stdout or b""
    return out if not r.returncode and out[:2] == b"\xff\xd8" and out[-2:] == b"\xff\xd9" else None


class LivePipe:
    """One camera run: v4l2-ctl -> relay thread -> gst-launch-1.0 -> reader thread -> on_jpeg.

    The relay forwards whole frames only, drops a frame while the encoder still holds the previous
    one, and meters each frame for the exposure loop. Each pipe end has one owner: only the relay
    closes the two it uses and only the reader closes its own, so a number can never be closed (and
    given to another connection) while a thread still writes camera data to it."""

    DRAIN = 3.0                                # seconds the encoder gets to end by itself
    RELAY = 3.0                                # and the relay, before the encoder is ended under it
    sound = False

    def __init__(self, cam, fps, quality, gain, exposure, limit, on_jpeg, go=None, frame=None):
        self.cam, self.fps, self.quality, self.limit = cam, fps, quality, limit
        self.on_jpeg, self.go, self.frame = on_jpeg, go, frame or LIVE_FRAME
        g, e = cam["ctrls"].get("gain"), cam["ctrls"].get("exposure")
        self.has_gain, self.has_exposure = bool(g), bool(e)
        g, e = g or {}, e or {}
        default = g.get("default", GAIN_DEFAULT)
        self.lim = {"g_min": max(1, g.get("min", GAIN_MIN)), "g_max": max(1, g.get("max", GAIN_MAX)),
                    "e_min": max(1, e.get("min", 1)), "e_max": max(1, e.get("default", e.get("max", 1)))}
        if not self.has_gain:                  # nothing to move
            self.lim["g_min"] = self.lim["g_max"] = max(1, default)
        if not self.has_exposure:              # the same loop, gain only
            self.lim["e_min"] = self.lim["e_max"] = 1
        self.gain = min(self.lim["g_max"], max(self.lim["g_min"], default if gain is None else gain))
        self.exposure = min(self.lim["e_max"], max(self.lim["e_min"], exposure or self.lim["e_max"]))
        self.n = {"read": 0, "sent": 0, "dropped": 0, "changes": 0, "jpegs": 0}
        self.level, self.steady = 0.0, False   # steady: the exposure loop has nothing left to change
        self.white = _white_now(cam)
        self.curve = 1.0                       # the tone curve of a room too dark for the sensor
        self.src = self.gst = self.out_r = None
        self.relay_thread = self.reader_thread = self.backstop = None
        self.stop_asked = threading.Event()
        self.signalled = False
        self.stopped = None                    # what stop() answered, once it ran

    def start(self):
        """Set up the sensor, start the encoder, ask once more whether the viewing still stands,
        and only then start the camera. A start that fails closes what it opened, restores the
        sensor and raises."""
        try:
            _media_setup(LIVE_W, LIVE_H, self.fps, self.gain)
            _live_input(self.cam)
            first = [f"exposure={self.exposure}"] if self.has_exposure and not self.cam.get("imx6") else []
            if _white_text(self.cam):
                first.append(_white_text(self.cam, self.white))
            if first:
                _sensor_set(self.cam, ",".join(first))
            self.out_r, out_w = os.pipe()
            try:
                _pipe_size(out_w)
                self._encoder(out_w)
            finally:
                os.close(out_w)                # the encoder has its own copy: the reader sees its end
            _pipe_size(self.gst.stdin.fileno())
            if self.stop_asked.is_set() or (self.go and not self.go()):
                raise _LiveCancelled("called off before the camera started")
            count = int((self.limit + 5) * self.fps) + 2
            self.src = subprocess.Popen(_live_source_cmd(self.cam, count, self.fps, self.gain, self.exposure), stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            _pipe_size(self.src.stdout.fileno())
            self.backstop = threading.Timer(self.limit + 5, self.request_stop)
            self.backstop.daemon = True
            self.backstop.start()
            reader = threading.Thread(target=self._reader, daemon=True)
            reader.start()
            self.reader_thread = reader        # only a thread that runs: stop() joins it, or closes its pipe end
            relay = threading.Thread(target=self._relay, daemon=True)
            relay.start()
            self.relay_thread = relay
            if self.stop_asked.is_set():       # asked while the source was being started
                self.signalled = False
                self.request_stop()
        except BaseException:
            self.stop()
            raise

    def _encoder(self, out_w):
        self.gst = subprocess.Popen(_live_encode_cmd(self.fps, self.quality, out_w),
                                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, pass_fds=(out_w,))

    def _inputs_over(self):
        """stop(), after the camera's frames have ended and before the encoder is waited for."""

    def alive(self):
        """Source and encoder both still running."""
        return bool(self.src and self.gst) and self.src.poll() is None and self.gst.poll() is None

    def request_stop(self):
        """Signal the camera source, once. Takes no lock and never raises: also called by the
        backstop timer and by the threads that take a Stop."""
        self.stop_asked.set()
        src = self.src
        if src is not None and not self.signalled:
            self.signalled = True
            try:
                src.terminate()                # v4l2-ctl handles no signal: the kernel ends the stream
            except OSError:
                pass

    def kill_source(self):
        """For a camera that still streams after stop(): the source must not exist."""
        try:
            if self.src is not None and self.src.poll() is None:
                self.src.kill()
        except OSError:
            pass

    def stop(self):
        """Source first; the encoder drains and ends by itself; the sensor is restored whatever
        happened. Idempotent, never raises. True when the kernel reports the stream off."""
        if self.stopped is not None:
            return self.stopped
        self.request_stop()
        try:
            if self.backstop:
                self.backstop.cancel()
                if self.backstop.ident is not None:        # it may have failed to start
                    self.backstop.join(1)
            if self.src:
                try:
                    self.src.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.src.kill()            # the source may be killed: the kernel closes the device
                    self.src.wait()
            if self.relay_thread:
                self.relay_thread.join(timeout=self.RELAY)     # it read end-of-file and closed the encoder's input
                if self.relay_thread.is_alive() and self.gst:
                    self.gst.terminate()       # stuck in a write: this fails it. Or in a sensor call (5 s)
                    self.relay_thread.join(timeout=6)
            else:                              # the relay never ran, so its two pipe ends are closed here
                _shut(self.gst and self.gst.stdin)
                _shut(self.src and self.src.stdout)
            self._inputs_over()
            if self.gst:
                try:
                    self.gst.wait(timeout=self.DRAIN)      # exits by itself at end of stream
                except subprocess.TimeoutExpired:
                    self.gst.terminate()       # a hardware encoder leaves buffers behind: the last resort
                    try:
                        self.gst.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        self.gst.kill()
                        self.gst.wait()
            if self.reader_thread:
                self.reader_thread.join(timeout=3)
            elif self.out_r is not None:
                os.close(self.out_r)
                self.out_r = None
        except Exception as e:
            log(f"live view: stop: {e}")
        finally:
            try:                               # exposure first (_v4l2_restore does not touch it)
                if self.has_exposure and self.exposure != self.lim["e_max"]:
                    _sensor_set(self.cam, f"exposure={self.lim['e_max']}")
                _v4l2_restore()
            except Exception as e:
                log(f"live view: restore failed: {e}")
        self.stopped = False
        for _ in range(20):                    # ask the kernel, up to 1 s
            if _stream_state(self.cam) != "stream on":
                self.stopped = True
                break
            time.sleep(0.05)
        return self.stopped

    def _expose(self, frame=b""):
        """One step of the exposure and white balance loop. True when the sensor was asked to change (the relay then
        waits LIVE_SETTLE frames before it meters again); a call that fails keeps the old values."""
        new = _live_exposure(self.gain, self.exposure, self.level, self.lim)
        white = None                           # once it fits it is looked at once in ten frames
        if _white_text(self.cam) and (not self.steady or not self.n["read"] % 10):
            white = _white_next(self.white, frame, LIVE_W, WHITE_DRIFT if self.steady else WHITE_STEP)
        self.steady = new is None and white is None
        if self.steady:
            return False
        gain, exposure = new or (self.gain, self.exposure)
        want = ([f"gain={gain}"] if gain != self.gain else []) \
            + ([f"exposure={exposure}"] if exposure != self.exposure else []) \
            + ([_white_text(self.cam, white)] if white else [])
        if _sensor_set(self.cam, ",".join(want), timeout=5):
            self.gain, self.exposure = gain, exposure
            if white:
                self.white, _white_last[:] = white, [white]
            self.n["changes"] += 1
        return True

    def _tone(self, view):
        """The frame as the encoder gets it. Two steps of difference before the curve changes, or
        the picture would flicker between two of them."""
        limit = self.gain >= self.lim["g_max"] and self.exposure >= self.lim["e_max"]
        curve = _dark_curve(self.level) if limit else 1.0
        if abs(curve - self.curve) > 0.07 or not limit:
            self.curve = curve
        return view if self.curve == 1.0 else memoryview(view.obj.translate(_curve_table(self.curve)))

    def _relay(self):
        fd_in, fd_out = self.src.stdout.fileno(), self.gst.stdin.fileno()
        buf = bytearray(self.frame)
        view = memoryview(buf)
        hold = LIVE_SETTLE
        try:
            while _read_frame(fd_in, view):
                self.n["read"] += 1
                if self.n["read"] <= 2:        # the first two frames after stream-on are all zero
                    continue
                sample = buf[::LIVE_STRIDE]
                self.level = sum(sample) / len(sample)
                if not self.stop_asked.is_set():
                    hold -= 1
                    if hold <= 0:
                        hold = LIVE_SETTLE if self._expose(buf) else 1
                if self.stop_asked.is_set():   # also asked again after the sensor call: no frame after a stop
                    break
                if not _pipe_empty(fd_out):    # the encoder has not taken the previous frame: drop this one
                    self.n["dropped"] += 1
                    continue
                _write_all(fd_out, self._tone(view))
                self.n["sent"] += 1
        except OSError:                        # the encoder went away: end the source too
            self.request_stop()
        finally:
            _shut(self.gst.stdin)             # end of stream: the encoder drains and exits by itself
            _shut(self.src.stdout)            # a source still writing dies of SIGPIPE at its next frame

    def _reader(self):
        fd = self.out_r
        try:
            for jpeg in _jpeg_parts(lambda n: os.read(fd, n)):
                self.n["jpegs"] += 1
                self.on_jpeg(self, jpeg)
        except OSError:
            pass
        finally:
            os.close(fd)


class _Mic:
    """The microphone of one compressed viewing, as raw audio on a pipe (`fd`, the reading end)."""

    def __init__(self):
        import alsaaudio
        self.pcm = alsaaudio.PCM(alsaaudio.PCM_CAPTURE, device=MIC, rate=RATE, channels=1,
                                 format=alsaaudio.PCM_FORMAT_S16_LE, periodsize=CHUNK)
        self.over, self.done = threading.Event(), False
        try:
            self.fd, self._out = os.pipe()
        except OSError:
            self.pcm.close()
            raise
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        settle = _common().MicSettle(RATE)
        try:
            while not self.over.is_set():
                n, buf = self.pcm.read()
                if n > 0:                      # the switch-on thump goes out as silence, to keep the time
                    _write_all(self._out, memoryview(buf if settle.ready(buf) else bytes(len(buf))))
        except Exception as e:                 # no more sound: the picture goes on
            if not self.over.is_set():
                log(f"live view: sound ended: {str(e)[:150]}")
        finally:
            self.pcm.close()
            os.close(self._out)

    def stop(self):
        """Idempotent. A microphone that does not close is said; no viewing gets sound until it has."""
        self.over.set()
        if self.done:
            return
        self.done = True
        if self.thread.ident is None:          # never started
            self.pcm.close()
            os.close(self._out)
            return
        self.thread.join(timeout=2)
        if self.thread.is_alive():
            log("live view: the microphone did not close")


class LiveVideoPipe(LivePipe):
    """A camera run as H.264 in a Matroska stream: on_jpeg gets whole Matroska elements. Same
    source, relay and exposure; the panel's hardware encoder instead of JPEGs, and sound."""
    DRAIN = 8.0
    RELAY = 7.0                                # longer than a sensor call takes to give up (5 s)
    mic = last_mic = chatter = None

    def _encoder(self, out_w):
        if self.stop_asked.is_set() or (self.go and not self.go()):
            raise _LiveCancelled("called off before the microphone was opened")
        last = LiveVideoPipe.last_mic
        if LIVE_AUDIO and last and last.thread.is_alive():
            log("live view: no sound, the microphone of an earlier viewing is still open")
        elif LIVE_AUDIO:
            try:
                self.mic = LiveVideoPipe.last_mic = _Mic()
            except Exception as e:
                log(f"live view: no sound, the microphone is not available: {str(e)[:120]}")
        sound = self.mic.fd if self.mic else None
        _encoder_log(quiet=True)
        try:
            self.gst = subprocess.Popen(
                _live_h264_cmd(self.fps, out_w, sound=sound, imx6=bool(self.cam.get("imx6"))), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                pass_fds=(out_w,) if sound is None else (out_w, sound))
        finally:
            if sound is not None:
                os.close(sound)                # the encoder has its own copy
        self._clock()
        if self.mic:
            self.mic.thread.start()
            self.sound = True

    def _clock(self):
        """Wait until the pipeline has its clock. What arrives before that gets a time stamp hours
        too late, and the multiplexer then keeps that stream back behind the other one."""
        fd, said, until = self.gst.stdout.fileno(), b"", time.monotonic() + LIVE_CLOCK_WAIT
        while b"New clock" not in said:
            if self.stop_asked.is_set():
                raise _LiveCancelled("called off while the encoder was starting")
            data = None
            if select.select([fd], [], [], 0.1)[0]:
                data = os.read(fd, 4096)
                said += data
            if data == b"" or time.monotonic() > until:
                raise RuntimeError("the encoder did not start")
        self.chatter = threading.Thread(target=self._discard, daemon=True)
        self.chatter.start()

    def _discard(self):
        """Whatever gst-launch still prints: a full pipe would stop it."""
        with contextlib.suppress(OSError, ValueError):
            while os.read(self.gst.stdout.fileno(), 4096):
                pass

    def request_stop(self):
        if self.mic:                           # Stop is for the microphone as much as for the camera
            self.mic.over.set()
        super().request_stop()

    def _inputs_over(self):
        if self.mic:                           # the stream ends when both inputs have
            self.mic.stop()

    def stop(self):
        if self.stopped is None:
            try:
                super().stop()
            finally:
                if self.mic:                   # whatever happened above
                    self.mic.stop()
                if self.chatter:
                    self.chatter.join(1)
                _shut(self.gst and self.gst.stdout)
                _encoder_log(quiet=False)
        return self.stopped

    def _reader(self):
        fd = self.out_r
        try:
            for part in _mkv_parts(lambda n: os.read(fd, n)):
                self.n["jpegs"] = self.n["sent"]           # frames, for the log line at the end
                self.on_jpeg(self, part)
        except OSError:
            pass
        finally:
            os.close(fd)


_EBML, _SEGMENT, _CLUSTER, _BLOCK = b"\x1a\x45\xdf\xa3", b"\x18\x53\x80\x67", b"\x1f\x43\xb6\x75", b"\xa3"
_TRACKS, _TRACK, _TRACK_NO, _TRACK_TYPE = b"\x16\x54\xae\x6b", b"\xae", b"\xd7", b"\x83"


def _mkv_head(buf, at=0):
    """The element at buf[at]: (its ID, where its content starts, the content's length), None when
    more bytes are needed. A length of None: "unknown", as a live Segment and Cluster have it."""
    if len(buf) <= at:
        return None
    n = 9 - buf[at].bit_length()               # the leading zero bits say how long the ID is
    if n > 4:
        raise ValueError("not a Matroska element")
    if len(buf) <= at + n:
        return None
    m = 9 - buf[at + n].bit_length()
    if m > 8:
        raise ValueError("not a Matroska length")
    if len(buf) < at + n + m:
        return None
    size = int.from_bytes(buf[at + n:at + n + m], "big") & (1 << 7 * m) - 1
    return bytes(buf[at:at + n]), at + n + m, None if size == (1 << 7 * m) - 1 else size


def _mkv_parts(read):
    """Matroska in pieces that can be handed on: first everything before the first cluster, then
    the start of each cluster and every element in it, whole. read(n) returns b"" at the end."""
    buf, start, begun = b"", b"", False
    while True:
        try:
            head = _mkv_head(buf)
        except ValueError as e:
            log(f"live view: {e}")
            return
        if head:
            name, body, size = head
            end = body if name in (_SEGMENT, _CLUSTER) else body + (size or 0)
            if size is not None and size > 4 * LIVE_FRAME and end > body:
                return                         # no picture is that large
            if len(buf) >= end:
                part, buf = buf[:end], buf[end:]
                if name == _CLUSTER and not begun:
                    begun = True
                    yield start
                if begun:
                    yield part
                else:
                    start += part
                continue
        data = read(65536)
        if not data:
            return
        buf += data


class _MkvStart:
    """What a compressed viewer who arrives mid-stream is sent first: the start of the file and
    everything since the last key frame, so the picture is there at once instead of after the next
    one. The multiplexer starts a cluster at each key frame."""

    def __init__(self):
        self.head, self.video = b"", None
        self.parts, self.size = [], 0
        self.cluster = None                    # the parts of a cluster in which no picture came yet

    def feed(self, part):
        """part: one piece from _mkv_parts."""
        if part.startswith(_EBML):
            self.head, self.video = part, self._video(part)
            return
        if part.startswith(_CLUSTER):
            self.cluster = []
        if self.cluster is not None:
            self.cluster.append(part)
        if self.cluster is not None and part.startswith(_BLOCK):
            at = _mkv_head(part)[1]
            if len(part) > at + 3 and part[at] & 0x7F == self.video:
                if part[at + 3] & 0x80:        # a key frame opens this cluster: start here from now on
                    self.parts, self.size = self.cluster[:-1], sum(map(len, self.cluster[:-1]))
                self.cluster = None
        if not self.parts:                     # nothing before the first key frame
            return
        self.parts.append(part)
        self.size += len(part)
        if self.size > LIVE_BACKLOG:           # no key frame for that long: nothing worth sending
            self.parts, self.size = [], 0

    @staticmethod
    def _video(start):
        """The number of the video track, from the start of the file."""
        def walk(at, end):
            while at < end:
                head = _mkv_head(start, at)
                if not head:
                    return
                name, body, size = head
                yield name, body, body + (size or 0)
                at = body if name == _SEGMENT else body + (size or 0)
        with contextlib.suppress(ValueError):
            for name, at, end in walk(0, len(start)):
                for track, first, last in walk(at, end) if name == _TRACKS else ():
                    if track == _TRACK:
                        has = {n: start[a:b] for n, a, b in walk(first, last)}
                        if has.get(_TRACK_TYPE) == b"\x01" and has.get(_TRACK_NO):
                            return has[_TRACK_NO][-1]
        return None

    def data(self):
        return b"".join([self.head, *self.parts]) if self.parts else b""


class Live:
    """Who may watch, and when the camera runs.

    One manager thread (run) starts and stops the LivePipe; requests and commands from other
    threads only change what its next tick decides, and may signal the camera source at once. It
    shares the recorder's lock, so who has the camera is decided in one place; nothing that can
    block is done while the lock is held. The clocks can be replaced (tests drive tick(now)).

    A viewing is every stream request less than LIVE_QUIET after the one before or after the last
    end. Its camera time adds up in `used`, across reconnects and service restarts; at max the
    panel switches live view off until someone switches it on again (a max of 0: no limit).

    With the notice switched off (CAPTURE_LIVE_NOTICE=0) the screen is neither lit nor asked
    about, and the camera starts without waiting for the UI. With CAPTURE_LIVE_STILL_SECS the
    still address shows the room: when it is asked for a picture and the last one is that old,
    the camera runs for a moment, without a notice and outside the time limit. With
    CAPTURE_LIVE_STILL_MOTION it also does when somebody starts to move, asked or not, and with
    CAPTURE_LIVE_STILL_ALWAYS every time the last one is that old, so that one is always ready."""

    def __init__(self, rec, max_secs=None, clock=time.monotonic, wall=time.time, no="",
                 notice=None, still=None, motion=None, always=None):
        self.rec, self.clock, self.wall = rec, clock, wall
        self.max = float(LIVE_MAX if max_secs is None else max_secs) or math.inf
        self.notice = LIVE_NOTICE_ON if notice is None else notice
        self.still_secs = LIVE_STILL if still is None else still
        self.still_jpeg, self.still_at, self.still_tried = None, -math.inf, -math.inf
        self.still_want, self.snapping = False, False
        self.yielding = 0                      # recorder requests waiting for a still to end
        self.still_motion = bool(self.still_secs and (LIVE_STILL_MOTION if motion is None else motion))
        self.still_always = bool(self.still_secs and (LIVE_STILL_ALWAYS if always is None else always))
        self.moved, self.motion_due = _motion() if self.still_motion else None, False
        self.fmt = "mjpeg"                     # of the viewing: "mjpeg" | "h264", set by who opens it
        self.sounding = False                  # the microphone is on, until the pipeline's stop has returned
        self.begin, self.queues = _MkvStart(), {}  # compressed: how to begin, and what each viewer
        # still gets (None: no key frame yet)
        self.lock = rec.lock
        self.cond = threading.Condition(rec.lock)
        self.saving = threading.Lock()         # one writer of the state file at a time
        self.kick, self.done = threading.Event(), threading.Event()
        self.mqtt, self.thread, self.painter = None, None, None
        self.exit = os._exit
        # can this panel do it: "yes" | "no" | "unknown"; looked up by the manager thread only
        self.support, self.support_why, self.final = ("no", no, True) if no else ("unknown", "", False)
        self.probed, self.probing, self.recheck = -math.inf, False, False
        self.allowed, self.blocked_until, self.reason = True, 0.0, None    # reason: time_limit | ha | panel
        self.used, self.last_active = 0.0, -math.inf
        self.ended, self.running_since = None, None                        # wall clock, for the state file
        self.clients, self.next_id, self.gone_at = {}, 0, 0.0
        self.session, self.opened, self.confirmed_at = False, 0.0, None
        self.early = []                        # compressed: what a pending pipe has made so far
        self.arming, self.pending = False, None                            # a start is under way; its pipe
        self.camera, self.started, self.ends, self.pipe = False, 0.0, 0.0, None
        self.stopping, self.stuck = False, None                            # stuck: the pipe whose camera did not stop
        self.ui_seen, self.last_wake = -math.inf, -math.inf
        self.seq, self.jpeg, self.last_frame = 0, None, 0.0                # the one-frame slot
        self.gen, self.end_reason = 0, None
        self.want, self.closing = None, False
        self.key = None                        # the secret in force when the viewing opened
        self.gain_hint = self.exp_hint = None
        self.dirty = False
        self.pictures, self.said, self.sent = {}, {}, {}
        self._load()

    # --- state that outlives a restart
    def _load(self):
        """A missing file is a first start: allowed. A file that is there and cannot be read must
        not lift a block or a time-limit switch-off: not allowed, until someone allows it."""
        try:
            with open(LIVE_STATE, encoding="utf-8") as f:
                text = f.read(4096)
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            text = ""
        try:
            d = json.loads(text)
            allowed, blocked = d["allowed"], float(d.get("blocked_until") or 0)
            used, ended, running = float(d.get("used") or 0), d.get("ended"), d.get("running_since")
            if not isinstance(allowed, bool) or isinstance(ended, bool):
                raise ValueError
            reason = d.get("reason")
        except (TypeError, ValueError, KeyError, AttributeError):
            log("live view: the state file cannot be read; live view stays off until it is allowed again")
            self.allowed, self.dirty = False, True
            return
        self.allowed, self.blocked_until = allowed, blocked
        self.reason = reason if reason in ("time_limit", "ha", "panel") else None
        now, wall = self.clock(), self.wall()
        if running is not None:                # the service died mid-viewing: that budget counts as spent
            self.used = 0.0 if self.max == math.inf else self.max
            self.last_active, self.dirty = now, True
            self.ended = wall                  # saved with it: a second restart hands no budget back
        elif isinstance(ended, (int, float)) and wall - ended < LIVE_QUIET:
            self.used, self.last_active = max(0.0, used), now - max(0.0, wall - ended)
            self.ended = ended

    def _save(self):
        """Write the state file now (0600, replaced whole). A failure is said once a minute and
        tried again at the next tick."""
        with self.saving:
            with self.lock:
                data, self.dirty = {"allowed": self.allowed, "blocked_until": self.blocked_until,
                                    "reason": self.reason, "used": round(self.used, 1),
                                    "ended": self.ended, "running_since": self.running_since}, False
            try:
                fd = os.open(LIVE_STATE + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    os.fchmod(f.fileno(), 0o600)
                    json.dump(data, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(LIVE_STATE + ".tmp", LIVE_STATE)
                return True
            except OSError as e:
                with self.lock:
                    self.dirty = True
                self._say("save", f"live view: state not saved: {e}")
                return False

    def _say(self, key, msg, every=60.0):
        now = self.clock()
        if now - self.said.get(key, -math.inf) >= every:
            self.said[key] = now
            log(msg)

    # --- what is reported
    def _state(self):                          # lock held
        if self.support != "yes":
            return "unsupported"
        if self.stuck is not None:
            return "live"
        if self.wall() < self.blocked_until:
            return "blocked"
        if not self.allowed:
            return "off"
        if self.camera or self.stopping:
            return "live"
        return "starting" if self.session else "idle"

    def _bar(self):                            # lock held: what the panel's notice has to show
        if self.stuck is not None:
            return "stuck"
        if self.camera or self.stopping:       # "live" until the pipeline's stop has returned
            return "live"
        return "starting" if self.session else self._state()

    def _snap(self):                           # lock held
        blocked = self.blocked_until if self.wall() < self.blocked_until else 0.0
        return {"state": self._state(), "bar": self._bar(), "viewers": len(self.clients),
                "allowed": self.support == "yes" and self.allowed and not blocked,
                "ends": self.ends if self.camera else 0.0, "blocked_until": blocked,
                "reason": self.end_reason if self.allowed else self.reason}

    def snapshot(self):
        """What MQTT publishes: no address, no secret."""
        with self.lock:
            s = self._snap()
        return {k: s[k] for k in ("state", "allowed", "viewers", "ends", "blocked_until", "reason")}

    def status(self):
        """For GET /status on the loopback server (seconds; no address, no secret)."""
        now = self.clock()
        with self.lock:
            s = self._snap()
            left = self.max - self.used - (now - self.started if self.camera else 0.0)
        limit = self.max < math.inf
        return {"state": s["state"], "allowed": s["allowed"], "viewers": s["viewers"],
                "left": max(0, round(left)) if limit else None, "max": round(self.max) if limit else 0,
                "reason": s["reason"],
                "blocked_for": max(0, round(s["blocked_until"] - self.wall())) if s["blocked_until"] else 0}

    def still_key(self):
        """The status picture for the still address (no camera frame: that is still())."""
        with self.lock:
            if self.support != "yes":
                return "wait"
            bar = self._bar()
            if bar == "off":
                return "limit" if self.reason == "time_limit" else "off"
            return bar

    def picture(self, key):
        return self.pictures.get(key) or _BLANK_JPEG

    def make_pictures(self):
        for key, text in LIVE_TEXT.items():
            if self.done.is_set():
                return
            jpeg = _notice_jpeg(text)
            if jpeg:
                self.pictures[key] = jpeg

    def camera_taken(self):                    # lock held (the recorder asks)
        return (self.session or self.stopping or self.probing or self.snapping
                or self.stuck is not None)

    # --- camera stills (CAPTURE_LIVE_STILL_SECS)
    def _may_still(self):                      # lock held
        return bool(self.still_secs and self.support == "yes" and self.allowed and not self.closing
                    and self.wall() >= self.blocked_until and self.stuck is None)

    def still(self):
        """The room for the still address, or None (the status picture then). During a viewing the
        newest frame. Asking is what makes the manager take a new one, so with no dashboard open
        the camera stays off (unless CAPTURE_LIVE_STILL_ALWAYS says otherwise); a picture that got too old is not shown as if it were now."""
        now = self.clock()
        with self.lock:
            if not self._may_still():
                return None
            if self.camera and self.jpeg:
                return self.jpeg
            if not self.session and now - self.still_tried >= self.still_secs:
                self.still_want = True
            want = self.still_want
            jpeg = self.still_jpeg if now - self.still_at <= 2 * self.still_secs + 60 else None
        if want:
            self.kick.set()
        return jpeg

    def still_soon(self):
        """still(), or the one being taken for this caller: a dashboard that was just opened then
        shows the room, not a text it keeps until it asks again."""
        jpeg, until = self.still(), time.monotonic() + LIVE_STILL_WAIT
        if jpeg:
            return jpeg
        with self.cond:
            while ((self.still_want or self.snapping) and self._may_still() and not self.session
                    and not self.rec.camera_busy() and time.monotonic() < until):
                self.cond.wait(0.25)
        return self.still()

    def _watch_clock(self, now):
        """The manager thread, every tick: with CAPTURE_LIVE_STILL_ALWAYS the next still is due."""
        with self.lock:
            if self.still_always and not self.session and now - self.still_tried >= self.still_secs:
                self.still_want = True

    def _watch_motion(self, now):
        """The manager thread, every tick: want a still when movement started since the last look.
        One that comes too soon after the last still waits; a viewing has pictures of its own."""
        if not self.still_motion:
            return
        moved = _motion()
        with self.lock:
            if moved and moved != self.moved:
                self.moved, self.motion_due = moved, True
            if self.session:
                self.motion_due = False
            elif self.motion_due and now - self.still_tried >= LIVE_STILL_GAP:
                self.motion_due, self.still_want = False, True

    def _still_on(self):
        with self.lock:
            return self._may_still() and not self.session and not self.yielding

    def make_way(self):                        # lock held (the recorder wants the camera)
        """End a still that is being taken, and wait for the camera: a snapshot that was asked for
        must not fail because of a picture nobody asked for. A viewing is not ended."""
        self.yielding += 1
        self.cond.wait_for(lambda: not self.snapping, LIVE_STILL_WAIT)
        self.yielding -= 1

    def _take_still(self, now):
        """The manager thread, no viewing: run the camera until the exposure fits, keep one picture
        in memory. A viewer who arrives meanwhile ends it."""
        with self.lock:
            if not self.still_want:
                return
            if self.session or not self._may_still():
                self.still_want = False
                return
            if self.stopping or self.rec.camera_busy():
                return                         # asked again at the next tick
            self.still_want, self.snapping, self.still_tried = False, True, now
        got, done, pipe, off = [], threading.Event(), None, True

        def keep(which, data):
            got[:] = [data]
            if which.steady:
                done.set()
        try:
            cam = _live_camera()
            if cam:
                pipe = LivePipe(cam, LIVE_FPS, LIVE_QUALITY, self.gain_hint, self.exp_hint,
                                LIVE_STILL_RUN, keep, self._still_on)
                with self.lock:
                    self.pending = pipe        # a switch-off can signal it
                pipe.start()
                until = time.monotonic() + LIVE_STILL_RUN
                while pipe.alive() and self._still_on() and time.monotonic() < until:
                    if done.wait(0.05):
                        break
        except _LiveCancelled:
            pass
        except Exception as e:
            self._say("still", f"live view: no still: {str(e)[:150]}", 3600.0)
        finally:
            if pipe:
                off = pipe.stop()
            with self.cond:
                self.pending, self.snapping = None, False
                if pipe:
                    self.gain_hint, self.exp_hint = pipe.gain, pipe.exposure
                    if not off:
                        self.stuck = pipe
                if got and self._may_still():
                    self.still_jpeg, self.still_at = got[0], self.clock()
                elif not got:                  # failed or cut short: again soon, not a whole interval later
                    self.still_tried = now - max(0.0, self.still_secs - LIVE_STILL_RETRY)
                self.cond.notify_all()

    def running(self):
        return self.camera

    # --- requests (any thread)
    def _refusal(self, now, full=True):        # lock held. None, or the picture that says why not
        if not self.session and self.used and now - self.last_active >= LIVE_QUIET:
            self.used, self.dirty = 0.0, True  # a new viewing: a fresh budget
        self.last_active = now                 # refused requests count too
        if self.closing:
            return "ended"
        if self.support != "yes":
            self.recheck = True
            return "wait"
        if self.stuck is not None:
            return "busy"
        if self.wall() < self.blocked_until:
            return "blocked"
        if not self.allowed:
            return "limit" if self.reason == "time_limit" else "off"
        if full and len(self.clients) >= LIVE_CLIENTS:
            return "full"
        return None

    def check(self):
        """Before the connection delay: None, or the picture that says why not."""
        with self.lock:
            key = self._refusal(self.clock(), full=False)
        if key:
            self._say("refused " + key, f"live view: a viewer was refused ({key})")
            self.kick.set()
        return key

    def join(self, secret=None, fmt="mjpeg"):
        """After it: (id, generation, None), or (None, None, why not; "full" may free up). secret:
        the one the request was checked against (None: the manager reads it at its next tick)."""
        now = self.clock()
        with self.lock:
            key = self._refusal(now)
            if not key and self.session and self.fmt != fmt:
                key = "busy"                   # one camera run makes one kind of stream
                if not self.clients and not self.want:
                    self.want = "ended"        # nobody watches the other kind any more: the next try gets in
            if key:
                return None, None, key
            self.next_id += 1
            self.clients[self.next_id] = now
            if not self.session:               # the first viewer opens a viewing
                self.session, self.opened, self.want = True, now, None
                self.confirmed_at, self.last_wake, self.key = None, -math.inf, secret
                self.fmt, self.begin = fmt, _MkvStart()
            cid, gen, n = self.next_id, self.gen, len(self.clients)
            if fmt == "h264":
                begin = self.begin.data() if self.camera else b""
                self.queues[cid] = [begin] if begin else None
        self.kick.set()
        log(f"live view: a viewer joined ({n} connected)")
        return cid, gen, None

    def leave(self, cid):
        with self.lock:
            self.queues.pop(cid, None)
            left = self.clients.pop(cid, None) is not None
            n = len(self.clients)
            if left and not n:
                self.gone_at = self.clock()
        self.kick.set()
        if left:
            log(f"live view: a viewer left ({n} connected)")

    def put_jpeg(self, pipe, data):            # LivePipe's reader thread
        with self.cond:
            if pipe is self.pipe and self.camera:      # a pipeline that is being stopped fills nothing
                self.seq += 1
                self.jpeg, self.last_frame = data, self.clock()
                self.cond.notify_all()

    def wait_frame(self, gen, seen, timeout):  # a viewer's thread
        with self.cond:
            self.cond.wait_for(
                lambda: self.gen != gen or (self.jpeg is not None and self.seq != seen), timeout)
            return self.gen != gen, self.end_reason, self.seq, self.jpeg

    def put_video(self, pipe, data):              # LiveVideoPipe's reader thread
        with self.cond:
            if pipe is self.pending:           # _start has not made it the viewing's yet: the head comes once
                self.early.append(data)
            elif pipe is self.pipe and self.camera:
                self._hand_on(data)

    def _hand_on(self, data):                  # lock held
        self.last_frame = self.clock()
        self.begin.feed(data)
        for cid, queue in self.queues.items():
            if queue is not None:
                queue.append(data)
            elif self.begin.parts:             # from the head and a key frame on
                self.queues[cid] = [self.begin.data()]
        self.cond.notify_all()

    def wait_video(self, cid, gen, timeout):
        """A compressed viewer's thread: (over, why, data). over with a reason of "slow": this
        viewer fell too far behind; a gap would only show as broken pictures."""
        with self.cond:
            self.cond.wait_for(lambda: self.gen != gen or self.queues.get(cid), timeout)
            if self.gen != gen:
                return True, self.end_reason, b""
            if not self.queues[cid]:
                return False, None, b""
            data, self.queues[cid] = b"".join(self.queues[cid]), []
            if len(data) > LIVE_BACKLOG:
                return True, "slow", b""
            return False, None, data

    def seen(self):
        """POST /live/seen: the UI is drawing the notice on a screen it knows as awake."""
        now = self.clock()
        with self.lock:
            self.ui_seen = now
            if self.session and self.confirmed_at is None:
                self.confirmed_at = now
        self.kick.set()

    # --- commands (any thread)
    def _ask_end(self, why):                   # lock held. The pipe to signal, if any
        if self.session:
            self.want = why
        return self.pipe or self.pending

    def _act(self, pipe, msg):
        if pipe:
            pipe.request_stop()                # the camera is released now, not at the manager's next tick
        self._save()                           # before the slow part of the stop: a restart must not undo this
        self.kick.set()
        log(msg)

    def allow(self, source):
        """Live view allowed again. From Home Assistant ("ha") it is refused during a block set at
        the panel; "panel" lifts the block. A fresh budget only on a real off-to-on change."""
        with self.lock:
            if self.support != "yes" or self.closing:
                return False
            if source != "panel" and self.wall() < self.blocked_until:
                return False
            changed = not self.allowed or bool(self.blocked_until)
            self.blocked_until = 0.0           # for "ha" it had run out already
            if not self.allowed:
                self.allowed, self.used, self.reason = True, 0.0, None
            if changed:
                self.still_tried = -math.inf   # the last picture is gone: a new one is due at once
        if changed:                            # a repeated ON changes nothing and writes nothing
            self._act(None, f"live view: allowed ({source})")
        return True

    def deny(self):
        """Switched off from Home Assistant. An OFF for what is already off changes nothing and
        writes nothing: the reason it is off (time limit, Stop at the panel) stays."""
        with self.lock:
            again = not self.allowed and not self.session
            if not again:
                self.allowed, self.reason = False, "ha"
            self.still_jpeg = None
            pipe = self._ask_end("off")
        if again:
            return self._again(pipe)
        self._act(pipe, "live view: switched off (ha)")

    def block(self):
        """Stop at the panel. The UI repeats it until the camera is off: a repeat during the block
        it set, with no viewing, moves no end time and writes nothing."""
        with self.lock:
            again = self.wall() < self.blocked_until and not self.session
            if not again:
                self.allowed, self.reason = False, "panel"
                self.blocked_until = self.wall() + LIVE_BLOCK
            self.still_jpeg = None
            pipe = self._ask_end("blocked")
        if again:
            return self._again(pipe)
        self._act(pipe, f"live view: stopped at the panel, blocked for {LIVE_BLOCK / 60:.0f} min")

    def _again(self, pipe):
        if pipe:                               # a camera that is still being stopped
            pipe.request_stop()
        self.kick.set()

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def shutdown(self):
        """The service is stopping: no new viewers, the camera off, the sensor restored."""
        with self.lock:
            self.closing = True
            pipe = self._ask_end("ended")
        if pipe:
            pipe.request_stop()
        self.kick.set()
        if self.thread is not None and self.thread.is_alive():
            with self.cond:
                self.cond.wait_for(lambda: not (self.session or self.stopping or self.snapping), 10)
            self.done.set()
            self.kick.set()
            self.thread.join(2)
        else:
            self.done.set()
            try:
                self.tick()
            except Exception as e:
                log(f"live view: {e}")
        with self.lock:
            left = [p for p in (self.pipe, self.pending) if p]
            self.pipe = self.pending = None
        for p in left:                         # last resort: the manager did not get to it
            p.stop()
        if self.painter is not None:
            self.painter.join(2)

    # --- the manager thread: the one place a viewing starts or ends
    def run(self):
        try:
            while not self.done.is_set():
                try:
                    self.tick()
                except Exception as e:         # a bug here must not leave the camera on
                    self._say("tick", f"live view: {e}")
                    self._bail()
                self.kick.wait(self._nap())
                self.kick.clear()
        finally:
            if not self.done.is_set():         # nothing else ends a viewing: systemd then stops every child
                try:
                    log("live view: the manager thread ended; leaving so that the camera is stopped")
                finally:
                    self.exit(70)

    def _nap(self):
        """Until the next tick: a second when idle, a quarter while a viewing exists, and never
        past the moment the time limit is due."""
        if not (self.session or self.stopping or self.stuck is not None):
            return 1.0
        left = self.max - self.used - (self.clock() - self.started) if self.camera else 0.25
        return min(0.25, max(0.01, left))

    def _bail(self):
        now = self.clock()
        with self.cond:
            over = self._close(now, "ended") if self.session or self.pipe else None
            pending, self.pending = self.pending, None
        for pipe in (over and over[0], pending):
            if pipe:
                pipe.request_stop()            # both cameras are signalled before anything slow
        if pending:
            pending.stop()
        if over:
            self._finish(*over)

    def tick(self, now=None):
        now = self.clock() if now is None else now
        self._probe(now)
        self._unstick()
        dark = self._dark() if self.session else ""
        secret = _live_secret() if self.session else None
        with self.cond:
            if self.session and secret is not None:
                if self.key is None:
                    self.key = secret
                elif secret != self.key and not self.want:
                    self.want = "ended"        # --live-rotate: a viewing on the old secret ends too
            wake = self.session and self.notice and now - self.last_wake >= LIVE_WAKE_EVERY
            if wake:
                self.last_wake = now
            do, over = self._decide(now, dark)
        if do == "end":
            self._finish(*over)
        else:
            if wake:                           # light the screen and keep it lit, as the doorbell pop-up does
                _common().request_wake()
            if do == "start":
                self._start(now)
            else:
                self._watch_motion(now)
                self._watch_clock(now)
                self._take_still(now)
        self._publish()

    def _dark(self):
        """Why the notice cannot be seen (_screen_dark); "" with the notice switched off."""
        return _screen_dark() if self.notice else ""

    def _unseen(self):                         # lock held: the UI does not confirm its notice
        return self.notice and self.clock() - self.ui_seen > LIVE_UI_TIMEOUT

    def _probe(self, now):
        """Look up whether this panel can do it, while nothing uses the camera (a lookup redone in
        the middle of a snapshot could change the camera stack under it). The recorder is refused
        for as long as the lookup takes."""
        with self.lock:
            if (self.final or self.closing or self.session or self.stopping or self.rec.camera_busy()
                    or (now - self.probed < LIVE_PROBE_EVERY and not self.recheck)):
                return
            self.probing, self.recheck, self.probed = True, False, now
        try:
            support, why, final = _live_support()
        finally:
            with self.lock:
                self.probing = False
        if support == "yes":
            why = _lock_memory()               # before the first camera picture exists
            if why:
                support, why = "no", f"memory cannot be locked: {why}"
        changed = (support, why) != (self.support, self.support_why)
        with self.lock:
            self.support, self.support_why, self.final = support, why, final
        if not changed:
            return
        if support == "yes":
            self._ready()
        else:
            log(f"live view: not supported on this panel ({why})" if support == "no"
                else f"live view: not ready ({why})")
        if self.mqtt:
            try:
                self.mqtt.announce_live()
            except Exception as e:
                self._say("mqtt", f"live view: mqtt: {e}")

    def _ready(self):
        """Once, when the panel turns out to support it: the secret, the sensor's exposure back at
        its default (an earlier run may have died mid-viewing), the status pictures."""
        cam = _live_camera()
        try:
            if not _live_secret():
                _new_secret()
        except OSError as e:
            log(f"live view: the secret could not be written: {e}")
        default = cam["ctrls"].get("exposure", {}).get("default")
        if default is not None:
            _sensor_set(cam, f"exposure={default}")
        _encoder_log(quiet=False)              # an earlier run may have died during a compressed viewing
        if _stream_state(cam) == "stream on":
            log("live view: the camera is streaming at start; something else has it")
        self.painter = threading.Thread(target=self.make_pictures, daemon=True)
        self.painter.start()
        limit = f"{self.max:.0f} s per viewing" if self.max < math.inf else "no time limit"
        log(f"live view: ready ({limit}, {LIVE_FPS} fps, {LIVE_SIZE}"
            f"{', compressed stream on' if LIVE_H264 else ''}{' with sound' if LIVE_AUDIO else ''}"
            f"{'' if self.notice else ', no notice on the panel'}"
            f"{f', stills every {self.still_secs} s' if self.still_secs else ''}"
            f"{', asked or not' if self.still_always else ''}"
            f"{' and on movement' if self.still_motion else ''})")

    def _unstick(self):
        """A camera that still streamed after its stop: the notice stays, nothing else gets the
        camera, and the source is killed again until the kernel reports the stream off."""
        pipe = self.stuck
        if pipe is None:
            return
        if _stream_state(pipe.cam) == "stream on":
            pipe.kill_source()
            self._say("stuck", "live view: the camera is still streaming after the stop")
            return
        with self.lock:
            self.stuck = None
        log("live view: the camera has stopped")

    def _may_run(self):                        # lock held: does the viewing a start was decided for still stand
        return bool(self.session and self.arming and not self.want and not self.closing
                    and self.allowed and self.wall() >= self.blocked_until and self.clients)

    def _still(self, dark):
        """lock held: _may_run, and the notice is still shown (a lit screen, a confirmation within
        LIVE_UI_TIMEOUT). The sensor set-up before the camera starts can take seconds. A viewing
        that lost its notice meanwhile is called off with "notice"."""
        if self._may_run() and (dark or self._unseen()):
            self.want = "notice"
        return self._may_run()

    def may_run(self):
        dark = self._dark()
        with self.lock:
            return self._still(dark)

    def _close(self, now, why):
        """lock held: the viewing is over from here on (a viewer that joins now opens a new one).
        Returns what _finish needs for the slow part."""
        pipe, self.pipe = self.pipe, None
        ran = now - self.started if self.camera else 0.0
        if self.max < math.inf:                # with no limit there is no budget to use up
            self.used += ran
        self.session = self.camera = self.arming = False
        self.stopping = pipe is not None       # the recorder still sees the camera as taken
        self.queues.clear()
        self.clients.clear()                   # they all leave; one stuck in a send must not count for the next viewing
        self.gone_at = self.last_active = now
        if not self.allowed or self.wall() < self.blocked_until or self.closing:
            self.still_jpeg = None             # Stop, a switch-off or the limit: nothing to be shown later
        elif self.still_secs and self.jpeg:    # the last frame is as good as a still
            self.still_jpeg, self.still_at, self.still_tried = self.jpeg, now, now
        self.jpeg, self.confirmed_at, self.want = None, None, None
        self.ended, self.running_since = self.wall(), None
        self.gen += 1
        self.end_reason = why or "ended"
        self.dirty = True
        self.cond.notify_all()                 # every viewer sends the picture for the reason and leaves
        return pipe, ran, why

    def _trip(self, now):                      # lock held: THE TIME LIMIT
        self.allowed, self.reason = False, "time_limit"
        return self._close(now, "limit")

    def _decide(self, now, dark):
        """lock held, nothing here blocks. -> (None | "start" | "end", what _finish needs). An end
        is carried out here as far as the state goes, so no request can slip in before it."""
        if self.blocked_until and self.wall() >= self.blocked_until:
            self.blocked_until, self.dirty = 0.0, True     # the block ran out: "off" until someone allows it
        if not self.session:
            return None, None
        if self.want:                          # Stop at the panel, switch off, service stop
            return "end", self._close(now, self.want)
        if not self.camera:                    # ---- starting
            if not self.clients:
                return "end", self._close(now, None)       # nobody stayed: nothing ran, nothing to say
            if self.max - self.used < LIVE_MIN_RUN:        # before the screen is lit for nothing
                return "end", self._trip(now)
            busy = (self.rec.camera_busy() or self.stopping or self.snapping
                    or self.stuck is not None)
            if now - self.opened >= LIVE_START_WAIT:
                return "end", self._close(now, "busy" if busy else dark or "unconfirmed")
            if self.notice:
                if dark or now - self.ui_seen > LIVE_UI_TIMEOUT:
                    self.confirmed_at = None   # LIVE_ANNOUNCE counts on a lit, confirming screen only
                    return None, None
                if self.confirmed_at is None or now - self.confirmed_at < LIVE_ANNOUNCE:
                    return None, None
            if busy:
                return None, None
            self.arming = True
            return "start", None
        if self.used + (now - self.started) >= self.max:   # ---- live
            return "end", self._trip(now)
        if self.notice and (dark or now - self.ui_seen > LIVE_UI_TIMEOUT):
            return "end", self._close(now, "notice")       # the screen went dark, or the UI stopped confirming
        if not self.pipe.alive() or now - self.last_frame > LIVE_STALL:
            return "end", self._close(now, "ended")        # the source ended, or no picture for 5 s
        if not self.clients and now - self.gone_at >= LIVE_GRACE:
            return "end", self._close(now, None)
        return None, None

    def _start(self, now):
        cam = _live_camera()
        if not cam:
            return self._abandon(now, "ended")
        kind, put = (LiveVideoPipe, self.put_video) if self.fmt == "h264" else (LivePipe, self.put_jpeg)
        pipe = kind(cam, LIVE_FPS, LIVE_QUALITY, self.gain_hint, self.exp_hint,
                    min(LIVE_LONGEST, self.max - self.used), put, self.may_run)
        with self.lock:
            self.pending, self.early = pipe, []        # a Stop can already signal it
        try:
            pipe.start()                       # asks may_run() once more, right before the camera starts
        except _LiveCancelled:
            return self._abandon(now, None, pipe)
        except Exception as e:                 # start() has already stopped what it began
            log(f"live view: camera start failed: {str(e)[:150]}")
            return self._abandon(now, "ended", pipe)
        dark = self._dark()
        with self.lock:
            ok = self._still(dark)
            if ok:                             # only now can a frame be handed out
                self.pending, self.pipe, self.camera, self.arming = None, pipe, True, False
                self.sounding = pipe.sound
                self.started = self.last_frame = self.clock()
                self.running_since = self.wall()
                self.ends = self.running_since + self.max - self.used if self.max < math.inf else 0.0
                n = len(self.clients)
                for data in self.early:        # what came while it was still pending
                    self._hand_on(data)
                self.early = []
        if not ok:
            return self._abandon(now, None, pipe)
        self._save()
        left = f"{self.max - self.used:.0f} s left" if self.max < math.inf else "no time limit"
        log(f"live view: camera on ({n} viewer(s), {left})")

    def _abandon(self, now, why, pipe=None):
        """A start that did not happen, or was overtaken by a Stop: end the viewing."""
        off = pipe.stop() if pipe else True
        with self.cond:
            self.pending = None
            if not off:
                self.stuck = pipe
            if self.session:
                self._close(now, self.want or why)
        self._save()

    def _finish(self, pipe, ran, why):
        """The slow part of an end, outside the lock: returns when the camera is released."""
        if pipe:
            pipe.request_stop()                # the camera first: the save waits for the flash
        try:
            self._save()                       # before the slow part of the stop
        finally:
            off = pipe.stop() if pipe else True
            with self.cond:
                self.stopping = self.sounding = False
                if pipe:
                    self.gain_hint, self.exp_hint = pipe.gain, pipe.exposure
                    if not off:
                        self.stuck = pipe
                self.cond.notify_all()
        if pipe:
            log(f"live view: stopped after {ran:.0f} s ({why or 'last viewer left'}; "
                f"frames {pipe.n['jpegs']}, dropped {pipe.n['dropped']}, gain {pipe.gain}, "
                f"exposure {pipe.exposure})")

    def _publish(self):
        """The notice file for the UI, MQTT, the state file: only what changed. One that fails
        does not stop the others; without the notice file there is no viewing."""
        with self.lock:
            s, session, dirty = self._snap(), self.session, self.dirty
            sound = " sound" if self.sounding and s["bar"] == "live" else ""
        # With the notice switched off the UI gets a word it shows no bar for; a camera that did not
        # stop is a fault and is shown all the same.
        bar = s["bar"] if self.notice or s["bar"] not in ("starting", "live") else "quiet"
        line = f"{bar} {int(s['ends'])} {int(s['blocked_until'])} {s['viewers']}{sound}\n"
        if line != self.sent.get("notice"):
            try:
                with open(LIVE_NOTICE + ".new", "w", encoding="utf-8") as f:
                    f.write(line)
                os.replace(LIVE_NOTICE + ".new", LIVE_NOTICE)
                self.sent["notice"] = line
            except OSError as e:
                self._say("notice", f"live view: the notice file cannot be written: {e}")
                if session and self.notice:    # the bar cannot be trusted
                    with self.lock:
                        pipe = self._ask_end("notice")
                    if pipe:
                        pipe.request_stop()
                    self.kick.set()
        payload = {k: s[k] for k in ("state", "allowed", "viewers", "ends", "blocked_until", "reason")}
        if self.mqtt and payload != self.sent.get("mqtt"):
            try:
                self.mqtt.publish_live(payload)
                self.sent["mqtt"] = payload
            except Exception as e:
                self._say("mqtt", f"live view: mqtt: {e}")
        if dirty:
            self._save()


# ---------------------------------------------------------------- MQTT
class CaptureMqtt:
    def __init__(self, rec, node, room, url_base):
        import paho.mqtt.client as mqtt
        self.rec, self.node, self.room, self.url_base = rec, node, room, url_base
        self.base = f"{ENV.get('MQTT_BASE', 'brilliant_kiosk')}/{node}"
        self.disc = ENV.get("MQTT_DISCOVERY_PREFIX", "homeassistant")
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{node}_capture")
        if ENV.get("MQTT_USER"):
            c.username_pw_set(ENV["MQTT_USER"], ENV.get("MQTT_PASSWORD", ""))
        c.will_set(f"{self.base}/capture/availability", "offline", retain=True)
        c.on_connect = self._on_connect
        c.on_message = self._on_message
        c.reconnect_delay_set(2, 60)
        self.c = c

    def start(self):
        self.c.connect_async(ENV["MQTT_HOST"], int(ENV.get("MQTT_PORT", "1883")), keepalive=30)
        self.c.loop_start()

    def stop(self):
        self.c.publish(f"{self.base}/capture/availability", "offline", retain=True).wait_for_publish(3)
        self.c.disconnect()

    def _cfg(self, component, key, extra):
        payload = {"unique_id": f"{self.node}_{key}", "object_id": f"{self.node}_{key}",
                   "availability_topic": f"{self.base}/capture/availability",
                   "device": {"identifiers": [self.node], "name": f"{self.room} Brilliant panel",
                              "manufacturer": "Brilliant", "model": "Brilliant Control (HA kiosk)"}}
        payload.update(extra or {})
        topic = f"{self.disc}/{component}/{self.node}/{key}/config"
        if extra is None:               # an empty payload withdraws the entity
            _topics().discard(topic)
            self.c.publish(topic, "", retain=True)
            return
        _topics().add(topic)            # recorded first: ha-kiosk-setup withdraws it on uninstall
        self.c.publish(topic, json.dumps(_common().explain(key, payload)), retain=True)

    def _on_connect(self, client, userdata, flags, reason, props=None):
        if reason.is_failure:
            log(f"mqtt connect failed: {reason}")
            return
        b = f"{self.base}/capture"
        self._cfg("event", "capture_event", {"name": "Capture", "icon": "mdi:record-rec",
                                             "state_topic": f"{b}/event",
                                             "event_types": list(EVENT.values()) + ["capture_error"]})
        self._cfg("sensor", "capture_state", {"name": "Capture state", "icon": "mdi:record-circle",
                                              "state_topic": f"{b}/state"})
        client.subscribe([(f"{b}/command", 0), (f"{b}/reply", 0), (f"{self.disc}/status", 0)])
        client.publish(f"{b}/availability", "online", retain=True)
        client.publish(f"{b}/state", self.rec.state, retain=True)
        self.announce_live()
        log(f"mqtt connected as {self.node}")

    def announce_live(self):
        """The live view entities, for what this panel can do right now: the sensor always, the
        switch only where live view is supported. With CAPTURE_LIVE_VIEW off both are withdrawn, so
        they go when the setting does. Neither the addresses nor the secret are ever published:
        every client of the broker could read them."""
        live, b = self.rec.live, f"{self.base}/capture/live"
        if live is None:
            self._cfg("sensor", "live_view", None)
            self._cfg("switch", "live_view_allowed", None)
            return
        self._cfg("sensor", "live_view", {
            "name": "Live view", "icon": "mdi:cctv", "device_class": "enum",
            "options": ["idle", "starting", "live", "off", "blocked", "unsupported"],
            "state_topic": f"{b}/state", "json_attributes_topic": f"{b}/attributes"})
        if live.support == "yes":
            # A config entity: "turn on everything in this room" must not switch live view back on.
            self._cfg("switch", "live_view_allowed", {
                "name": "Live view allowed", "icon": "mdi:cctv", "entity_category": "config",
                "state_topic": f"{b}/allowed", "command_topic": f"{b}/allowed/set"})
            self.c.subscribe(f"{b}/allowed/set")
        elif live.support == "no":
            self._cfg("switch", "live_view_allowed", None)
        self.publish_live(live.snapshot())

    def publish_live(self, s):
        def iso(t):
            return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat(timespec="seconds") if t else None
        b = f"{self.base}/capture/live"
        self.c.publish(f"{b}/state", s["state"], retain=True)
        self.c.publish(f"{b}/attributes", json.dumps({
            "viewers": s["viewers"], "ends": iso(s["ends"]), "blocked_until": iso(s["blocked_until"]),
            "reason": s["reason"]}), retain=True)
        if self.rec.live.support != "unknown":     # just started: "off" would be a guess, seen for a moment
            self.c.publish(f"{b}/allowed", "ON" if s["allowed"] else "OFF", retain=True)

    def _live_command(self, msg, text):
        live, word = self.rec.live, text.strip().upper()
        if live is None:
            return
        if getattr(msg, "retain", False):      # delivered again at every reconnect: it would undo the time limit
            live._say("retained", "live view: a retained command was ignored")
            return
        if word == "ON":
            if not live.allow("ha"):           # blocked at the panel: the switch falls back to off
                log("live view: allow refused (ha)")
                self.publish_live(live.snapshot())
        elif word == "OFF":
            live.deny()

    def publish_state(self, s):
        self.c.publish(f"{self.base}/capture/state", s, retain=True)

    def publish_event(self, event_type, info):
        name = info.pop("name")
        payload = {"event_type": event_type, **info,
                   "url": f"{self.url_base}/clips/{name}" if name else None,
                   "panel": self.node, "room": self.room}
        self.c.publish(f"{self.base}/capture/event", json.dumps(payload), qos=1, retain=False)

    def _on_message(self, client, userdata, msg):
        t, p = msg.topic, msg.payload.decode(errors="replace")
        b = f"{self.base}/capture"
        try:
            if t == f"{b}/command" and getattr(msg, "retain", False):
                # Delivered again at every reconnect: it would open the microphone or the camera each time.
                log("capture/command: a retained command was ignored (send it without retain)")
            elif t == f"{b}/command":
                cmd = json.loads(p) if p.strip().startswith("{") else {"action": p.strip()}
                action = str(cmd.get("action", "")).lower()
                if action == "record":
                    rid = cmd.get("request_id")
                    rid = str(rid)[:100] if rid is not None else None
                    ok, why = self.rec.start(str(cmd.get("kind", "audio")), "ha", cmd.get("secs"), rid)
                    if not ok:
                        log(f"HA record refused: {why}")
                        self.publish_event("capture_error", {
                            "clip_id": str(uuid.uuid4()), "name": None, "mime": None, "duration": 0,
                            "bytes": 0, "expires": None, "source": "ha", "request_id": rid, "error": why})
                elif action == "stop":
                    self.rec.stop()
                elif action == "cancel":
                    self.rec.cancel()
            elif t == f"{b}/reply":
                r = json.loads(p) if p.strip().startswith("{") else {"text": p}
                self.rec.set_reply(r.get("text"), r.get("clear_after", 30))
            elif t == f"{b}/live/allowed/set":
                self._live_command(msg, p)
            elif t == f"{self.disc}/status" and p == "online":
                self._on_connect(client, None, None, type("R", (), {"is_failure": False})())
        except Exception as e:
            log(f"{t}: {e}")


# ---------------------------------------------------------------- HTTP
class _Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True


def _json(h, obj, code=200):
    body = json.dumps(obj).encode()
    h.send_response(code)
    h.send_header("Content-Type", "application/json")
    h.send_header("Cache-Control", "no-store")
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


def _text(h, code, text):
    body = text.encode()
    h.send_response(code)
    h.send_header("Content-Type", "text/plain")
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


def _jpeg(h, data):
    h.send_response(200)
    h.send_header("Content-Type", "image/jpeg")
    h.send_header("Content-Length", str(len(data)))
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    h.wfile.write(data)


def _part(jpeg):
    """One picture of the stream, ending with the next boundary line: a browser paints a part when
    the next one begins."""
    return b"Content-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpeg) + jpeg + b"\r\n--frame\r\n"


def _unsent(sock):
    """Bytes the kernel still holds unsent for this socket (SIOCOUTQNSD); 0 when it cannot say."""
    try:
        return struct.unpack("i", fcntl.ioctl(sock.fileno(), 0x894B, b"\0\0\0\0"))[0]
    except OSError:
        return 0


def _left(gone, sock, secs):
    """True when the viewer hung up within secs (0: right now). Asked of the socket itself: a viewer
    whose frames are being skipped is not written to, so no error would show. Anything a viewer
    still sends is thrown away and does not shorten the wait."""
    end = time.monotonic() + secs
    while True:
        events = gone.poll(max(0, int((end - time.monotonic()) * 1000)))
        if not events:
            return False
        if any(event & ~select.POLLIN for _, event in events):
            return True
        try:
            if not sock.recv(4096, socket.MSG_DONTWAIT):
                return True                    # end of file: the viewer closed
        except BlockingIOError:
            pass
        except OSError:
            return True
        if time.monotonic() >= end:
            return False


def _live_get(h, live, u):
    """GET /live.mjpg, /live.mkv and /live.jpg, after the allow-list check. The stream takes the secret, the
    still its own key; a wrong, missing or repeated one answers exactly like live view switched
    off (404, never 401: that makes Home Assistant's form try digest authentication)."""
    given = urllib.parse.parse_qs(u.query, keep_blank_values=True).get("auth", [])
    secret = _live_secret() if live else ""
    want = (_still_key(secret) if u.path == "/live.jpg" else secret) if secret else ""
    if not want or len(given) != 1 or not hmac.compare_digest(given[0].encode(), want.encode()):
        return h._deny(404)
    try:
        if live.support == "no":
            return _text(h, 501, "live view is not supported on this panel\n")
        if u.path == "/live.jpg":
            return _jpeg(h, live.still_soon() or live.picture(live.still_key()))
        return (_live_mkv if u.path == "/live.mkv" else _live_stream)(h, live, secret)
    except OSError:                            # the caller went away
        h.close_connection = True
        return None


def _live_stream(h, live, secret):
    """One viewer. The first picture is always a status picture, and a connection counts as a
    viewer only after LIVE_CONNECT_DELAY: Home Assistant's set-up check, and its still fetch from
    the stream address (an entry without a still address), get a status picture and start, wake and
    join nothing. Then the newest frame only: a slow viewer skips frames and delays nobody."""
    sock, cid = h.connection, None
    key = live.check()                         # None, or the picture that says why not
    h.send_response(200)
    for name, value in (("Content-Type", "multipart/x-mixed-replace; boundary=frame"),
                        ("Cache-Control", "no-store"), ("Pragma", "no-cache"), ("Connection", "close")):
        h.send_header(name, value)
    h.end_headers()
    h.close_connection = True
    try:
        for option in ((socket.IPPROTO_TCP, socket.TCP_NODELAY, 1), (socket.SOL_SOCKET, socket.SO_SNDBUF, 32768)):
            try:
                sock.setsockopt(*option)
            except OSError:                    # not a TCP socket
                pass
        sock.settimeout(LIVE_STALL)            # the limit for one whole sendall
        sock.sendall(b"--frame\r\n")
        if key:
            return sock.sendall(_part(live.picture(key)) * 2)
        gone = select.poll()
        gone.register(sock, _HANGUP | select.POLLIN)
        last = _part(live.picture("live" if live.running() else "starting"))
        sock.sendall(last)
        if _left(gone, sock, LIVE_CONNECT_DELAY):
            return None                        # left within the first second: never a viewer
        cid, gen, key = live.join(secret)
        full_until = time.monotonic() + LIVE_CONNECT_DELAY
        while key == "full" and time.monotonic() < full_until:
            if _left(gone, sock, 0.1):         # a reconnecting viewer's old connection frees a place
                return None
            cid, gen, key = live.join(secret)
        if key:
            return sock.sendall(_part(live.picture("busy" if key == "full" else key)) * 2)
        seen, sent = 0, live.clock()
        while True:
            over, why, seq, jpeg = live.wait_frame(gen, seen, 1.0)
            if over:                           # the viewing ended: say why, never leave a frozen room
                return sock.sendall(_part(live.picture(why)) * 2)
            if _left(gone, sock, 0):
                return None
            now = live.clock()
            fresh = jpeg is not None and seq != seen
            if fresh:
                seen = seq                     # handled, sent or not: the next wait is for a newer one
            elif now - sent < LIVE_KEEPALIVE:
                continue
            if _unsent(sock):                  # the kernel still holds bytes for this viewer: skip
                if now - sent > LIVE_STALL:
                    return None                # nothing got through for 5 s: evict
                continue
            if fresh:
                last = _part(jpeg)
            sock.sendall(last)                 # a new frame, or the last picture again (keep-alive)
            sent = live.clock()
    except OSError:                            # reset, broken pipe, send time-out
        return None
    finally:
        if cid is not None:
            live.leave(cid)


def _live_mkv(h, live, secret):
    """One viewer of the compressed stream. There is no status picture in it, so nothing is
    answered until the first pictures are there, and every refusal is a 503 with the reason."""
    sock, cid = h.connection, None

    def refuse(key):
        return _text(h, 503, LIVE_TEXT.get(key, LIVE_TEXT["ended"]) + "\n")
    key = live.check()
    if key:
        return refuse(key)
    gone = select.poll()
    gone.register(sock, _HANGUP | select.POLLIN)
    if _left(gone, sock, LIVE_VIDEO_DELAY):
        h.close_connection = True
        return None                            # left at once: never a viewer
    cid, gen, key = live.join(secret, "h264")
    until = time.monotonic() + LIVE_CONNECT_DELAY
    while key == "full" and time.monotonic() < until:
        if _left(gone, sock, 0.1):             # a reconnecting viewer's old connection frees a place
            h.close_connection = True
            return None
        cid, gen, key = live.join(secret, "h264")
    if key:
        return refuse("busy" if key == "full" else key)
    h.close_connection = True
    try:
        begun, quiet = False, live.clock()
        while True:
            over, why, data = live.wait_video(cid, gen, 1.0)
            if over:
                return None if begun else refuse(why)
            if _left(gone, sock, 0):
                return None
            if not data:
                if live.clock() - quiet > LIVE_START_WAIT + LIVE_STALL:
                    return None if begun else refuse("ended")
                continue
            quiet = live.clock()
            if not begun:
                begun = True
                for option in ((socket.IPPROTO_TCP, socket.TCP_NODELAY, 1),):
                    with contextlib.suppress(OSError):
                        sock.setsockopt(*option)
                sock.settimeout(LIVE_STALL)
                h.send_response(200)
                for name, value in (("Content-Type", "video/x-matroska"), ("Cache-Control", "no-store"),
                                    ("Connection", "close")):
                    h.send_header(name, value)
                h.end_headers()
            sock.sendall(data)
    except OSError:                            # reset, broken pipe, send time-out
        return None
    finally:
        live.leave(cid)


def _control_handler(rec):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            # QML is local; an ordinary browser form must not be able to trigger capture. The same
            # rule for the live view routes: a web page cannot send the header without a preflight
            # that is never answered. None of them can start a viewing.
            live = rec.live
            if self.path == "/preview" and self.headers.get("X-Kiosk-Preview") == "1":
                code, body = rec.preview_frame()
                _json(self, body, code)
            elif (live and live.support != "no" and self.headers.get("X-Kiosk-Live") == "1"
                    and self.path in ("/live/seen", "/live/block", "/live/allow")):
                if self.path == "/live/seen":
                    live.seen()
                    return _json(self, {})
                if self.path == "/live/block":
                    live.block()
                else:
                    live.allow("panel")
                _json(self, rec.status())
            else:
                self.send_error(404)

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            q = dict(urllib.parse.parse_qsl(u.query))
            ok, why = True, ""
            if u.path == "/start":
                ok, why = rec.start(q.get("kind", "audio") if q.get("kind") in ("audio", "video") else "",
                                    "panel")
            elif u.path == "/snapshot":
                ok, why = rec.start("snapshot", "panel")
            elif u.path == "/stop":
                ok = rec.stop()
            elif u.path == "/cancel":
                ok = rec.cancel()
            elif u.path != "/status":
                self.send_error(404)
                return
            st = rec.status()
            if u.path != "/status":
                st.update({"ok": bool(ok), "reason": why or None})
            _json(self, st)

    return H


def control_server(rec):
    """127.0.0.1 only: the panel UI."""
    srv = _Server(("127.0.0.1", PORT + 1), _control_handler(rec))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _clip_handler(clips, allow, live=None):
    name_re = re.compile(r"^/clips/([A-Za-z0-9_-]{32}\.(?:wav|jpg|mp4))$")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _deny(self, code):
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            if self.client_address[0] not in allow:
                return self._deny(403)
            u = urllib.parse.urlsplit(self.path)
            if u.path in ("/live.mjpg", "/live.jpg") or (LIVE_H264 and u.path == "/live.mkv"):
                return _live_get(self, live, u)
            m = name_re.match(u.path)
            it = clips.get(m.group(1)) if m else None
            if not it:
                return self._deny(404)
            try:
                with open(it["path"], "rb") as f:
                    data = f.read()
            except OSError:
                return self._deny(404)
            self.send_response(200)
            self.send_header("Content-Type", it["mime"])
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _other(self):
            self._deny(403 if self.client_address[0] not in allow else 405)

        do_POST = do_PUT = do_DELETE = do_HEAD = _other

    return H


def clip_server(clips, bind, allow, live=None):
    """LAN address only; GET /clips/<token>.<ext> for the allowed hosts and, with live view on,
    the two live view addresses for the same hosts; nothing else."""
    srv = _Server((bind, PORT), _clip_handler(clips, allow, live))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"clip server on {bind}:{PORT}, allowing {', '.join(sorted(allow))}")
    return srv


# ---------------------------------------------------------------- firewall
def firewall_close():
    """Remove our rule(s) from Brilliant's nftables input chain (runtime only, never persisted)."""
    try:
        out = subprocess.run(["nft", "-a", "list", "chain", "inet", "firewall", "filter-input"],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return
    for h in re.findall(rf'comment "{FW_TAG}" # handle (\d+)', out):
        subprocess.run(["nft", "delete", "rule", "inet", "firewall", "filter-input", "handle", h],
                       check=False, timeout=10)


def firewall_open(port, allow):
    firewall_close()
    r = subprocess.run(["nft", "insert", "rule", "inet", "firewall", "filter-input",
                        "ip", "saddr", "{ " + ", ".join(sorted(allow)) + " }",
                        "tcp", "dport", str(port), "accept", "comment", f'"{FW_TAG}"'],
                       capture_output=True, text=True, timeout=10)
    if r.returncode:
        log(f"firewall: {r.stderr.strip() or r.returncode} (port {port} may be unreachable)")


# ---------------------------------------------------------------- main
def _addresses(env):
    """(the hosts that may connect, the panel's LAN address, "") or (.., "", what is missing)."""
    ha_host = urllib.parse.urlsplit(env.get("HA_URL", "")).hostname or ""
    allow = {a.strip() for a in env.get("CAPTURE_ALLOW", "").split(",") if a.strip()}
    if not allow and ha_host:
        allow = {socket.gethostbyname(ha_host)}
    if not allow:
        return allow, "", "no host may download clips: set HA_URL or CAPTURE_ALLOW"
    bind = env.get("CAPTURE_BIND") or (lan_address(ha_host or sorted(allow)[0]))
    if not bind or bind.startswith("127."):
        return allow, "", "could not work out the LAN address; set CAPTURE_BIND"
    return allow, bind, ""


def _live_cli(rotate):
    """--live-url / --live-rotate, run by root on the panel: print the two addresses for Home
    Assistant's MJPEG IP Camera form. The only place the secret is shown. Everything comes from
    kiosk.env (a shell has no unit environment), with what Home Assistant set of HA_KEYS on top,
    as the service reads it; nothing is started. Where live view is off or not supported it says
    why and makes no secret."""
    env = _common().service_env(_common().read_env(_common().KIOSK_ENV), HA_KEYS)
    cfg = _live_config(env)
    if not cfg["on"]:
        print(f"live view is off: {cfg['why']}")
        return 1
    with contextlib.redirect_stdout(io.StringIO()):        # the lookup's log line is not for this output
        support, why, _ = _live_support(cfg["web"])
    if support != "yes":
        print(f"live view is not supported on this panel ({why})" if support == "no"
              else f"live view cannot be checked right now ({why}); try again")
        return 1
    try:
        _, bind, missing = _addresses(env)
    except OSError as e:
        missing = f"the Home Assistant host cannot be looked up: {e}"
    if missing:
        print(missing)
        return 1
    try:
        secret = (not rotate and _live_secret()) or _new_secret()
    except OSError as e:
        print(f"the secret could not be written: {e}")
        return 1
    print(f"MJPEG URL:        http://{bind}:{cfg['port']}/live.mjpg?auth={secret}")
    print(f"Still image URL:  http://{bind}:{cfg['port']}/live.jpg?auth={_still_key(secret)}")
    if cfg["h264"]:
        print(f"Compressed URL:   http://{bind}:{cfg['port']}/live.mkv?auth={secret}")
    return 0


def _live_setup(rec):
    """The live view of this recorder's camera when CAPTURE_LIVE_VIEW is on (not yet started),
    else None: nothing of it exists then."""
    if not LIVE:
        return None
    _keep_off_disk()
    rec.live = Live(rec, no="the web UI has no camera notice" if LIVE_WEB else "")
    if LIVE_WEB:
        log("live view: not supported on this panel (the web UI has no camera notice)")
    return rec.live


def _shutdown(live, rec, mq):
    """SIGTERM: the live view first (its camera off, its sensor restored), then the recorder."""
    if live:
        live.shutdown()
    was_camera = rec.kind in ("video", "snapshot") and rec.state in ("recording", "processing")
    rec.cancel()
    for _ in range(50):                        # let the worker close the mic / camera
        if rec.state not in ("recording", "processing"):
            break
        time.sleep(0.1)
    if was_camera:
        _v4l2_restore()                        # camera back to input 0 even if the worker didn't finish
    firewall_close()
    if mq:
        try:
            mq.stop()
        except Exception:
            pass
    shutil.rmtree(CLIP_DIR, ignore_errors=True)


def main():
    if "--close-firewall" in sys.argv:
        firewall_close()
        return 0
    if "--live-url" in sys.argv or "--live-rotate" in sys.argv:
        return _live_cli("--live-rotate" in sys.argv)
    if ENV.get("KIOSK_CAPTURE", "0") != "1":
        log("KIOSK_CAPTURE is not 1; nothing to do")
        return 0
    if not AUDIO and not VIDEO:
        log("microphone locked by ALLOW_MIC=0 and no camera capture"
            + (" (camera locked by ALLOW_CAMERA=0)" if CAM_DENIED else "") + "; nothing to do")
        return 0
    if MIC_DENIED:
        log("microphone locked by ALLOW_MIC=0: audio capture refused")
    if CAM_DENIED and ENV.get("CAPTURE_VIDEO", "0") == "1":
        log("camera locked by ALLOW_CAMERA=0: video and snapshots refused")
    allow, bind, missing = _addresses(ENV)
    if missing:
        log(missing)
        return 1

    node, room = None, ""
    try:
        from brilliant_bus import Bus
        b = Bus(name=bus_name())
        try:
            node = "brilliant_" + b.device_id[:12]
            v = (b.peripheral("art_config_peripheral").variables or {}).get("display_name")
            room = (v.value or "").strip() if v else ""
        finally:
            b.close()
    except Exception as e:
        log(f"device id: {e}")
    node = node or "brilliant_" + socket.gethostname()[:12]
    room = room or "Brilliant"
    global NODE_NAME
    NODE_NAME = re.sub(r"[^a-z0-9]+", "-", room.lower()).strip("-") or "panel"

    clips = Clips()
    mq = [None]

    def publish(event_type, info):
        if mq[0]:
            mq[0].publish_event(event_type, info)

    rec = Recorder(clips, publish)
    rec.state_cb = lambda s: mq[0] and mq[0].publish_state(s)
    live = _live_setup(rec)                    # before MQTT connects: its entities depend on it
    if ENV.get("MQTT_HOST") and ENV.get("KIOSK_MQTT", "1") != "0":
        try:
            mq[0] = CaptureMqtt(rec, node, room, f"http://{bind}:{PORT}")
            mq[0].start()
        except Exception as e:
            log(f"mqtt disabled: {e}")
            mq[0] = None
    else:
        log("MQTT is not set up: clips are recorded but not announced")

    firewall_open(PORT, allow)
    clip_server(clips, bind, allow, live)
    control_server(rec)
    if live:
        live.mqtt = mq[0]
        live.start()
    log(f"ready ({', '.join(k for k, on in (('audio', AUDIO), ('video', VIDEO)) if on)}; max {MAX_SECS:g} s, clips kept {TTL} s)")

    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *a: stop.set())
    signal.signal(signal.SIGINT, lambda *a: stop.set())
    while not stop.wait(1):
        pass
    _shutdown(live, rec, mq[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
