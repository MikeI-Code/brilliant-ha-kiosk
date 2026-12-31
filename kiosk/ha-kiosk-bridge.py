#!/usr/bin/env python3
"""Local bridge between the kiosk UI and the Brilliant message bus (runs on the panel with
Brilliant's Python: /data/switch-embedded/env/bin/python).

Lets the screen control this panel's own wired load directly, without Home Assistant in the path.
HTTP on 127.0.0.1 only (BRIDGE_PORT, default 8765):

  GET  /load                      -> {"on": true, "brightness": 70, "power": 189, "name": "Kitchen Table"}
                                     {"load": false} on a panel without a load it can switch
  POST /gesture {"name": "3_tap"}    (forwarded to Home Assistant as an MQTT event)
  POST /load {"on": false}        |  {"toggle": true}  |  {"brightness": 40}  |  {"step": -10}
       brightness/step are percent (1-100); brightness also turns the load on
  POST /camera {"open": true}        a camera view is open: sent again every few seconds (see BluetoothScan)

The bus protocol is described in docs/hardware-and-services.md (section 6).
"""
import hmac
import json
import os
import re
import signal
import socket
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/etc/ha-kiosk")
from brilliant_bus import Bus  # noqa: E402


def _load_common():
    """ha-kiosk-common.py (shared env parsing), installed flat next to this file."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "ha_kiosk_common", os.path.join(os.path.dirname(os.path.abspath(__file__)), "ha-kiosk-common.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


common = _load_common()

LOAD = os.environ.get("BRIDGE_LOAD", "gangbox_peripheral_0")
PORT = int(os.environ.get("BRIDGE_PORT", "8765"))
MESH_DEVICE = "ble_mesh"           # the bus device that holds the Smart Dimmers and Smart Plugs
SMART_PLUG = 83                    # Brilliant's type for its Smart Plug; a Smart Dimmer is a light, 27


class LoadControl:
    """Thread-safe access to the load over one persistent bus connection (reconnects on error)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.bus = None

    def _with_bus(self, fn):
        with self.lock:
            for attempt in (1, 2):
                try:
                    if self.bus is None:
                        self.bus = Bus(name="ha_kiosk_bridge")
                    return fn(self.bus)
                except (RuntimeError, ValueError):
                    # The bus answered with an error (e.g. "Unknown device 'schlage'"): the
                    # connection is fine. Reconnecting here re-registers the same name before the
                    # bus has released it (NameInUseError) and can lose the bus altogether.
                    raise
                except Exception:
                    try:
                        self.bus and self.bus.close()
                    except Exception:
                        pass
                    self.bus = None
                    if attempt == 2:
                        raise

    def variables(self, peripheral=LOAD):
        """All variables of a peripheral as {name: value string}."""
        v = self._with_bus(lambda b: b.peripheral(peripheral).variables) or {}
        return {k: x.value for k, x in v.items()}

    def device(self, device_id):
        """Another bus device (e.g. ring_virtual_device), read-only; None if it doesn't exist."""
        return self._with_bus(lambda b: b.call("get_device", device_id=device_id))

    def my_id(self):
        return self._with_bus(lambda b: b.device_id)

    def set(self, peripheral, values):
        """Check-and-set write to one of this panel's own peripherals (see Bus.set)."""
        return self._with_bus(lambda b: b.set(peripheral, values))

    def mesh(self):
        """Brilliant's Smart Dimmers and Smart Plugs. They belong to no panel:
        every panel reaches them over Bluetooth mesh. {id: {variable: value}} of those that can be
        switched, with "is_plug" added. Read-only: nothing is sent to the devices."""
        dev = self.device(MESH_DEVICE)
        found = {name: {**{k: x.value for k, x in (p.variables or {}).items()},
                        "is_plug": p.peripheral_type == SMART_PLUG}
                 for name, p in ((dev.peripherals if dev else None) or {}).items() if p}
        return {name: v for name, v in found.items() if "on" in v and "display_name" in v}

    def apply_mesh(self, req, switch):
        """Switch or dim one of them (its id), with the requests apply() takes."""
        v = self.mesh()[switch]
        top = common.mesh_level_max(v)
        cur = {"on": v["on"] == "1", "brightness": round(100 * int(v.get("intensity") or 0) / top),
               "has_level": "intensity" in v, "max_level": top}
        values = self._values(req, cur)
        if values:
            self.set_on(MESH_DEVICE, switch, values)

    def set_on(self, device_id, peripheral, values):
        """Check-and-set write to a peripheral of another bus device (as Brilliant's own UI does).
        Every variable must exist and be externally settable; one request = one atomic write."""
        def go(b):
            dev = b.call("get_device", device_id=device_id)
            p = (dev.peripherals or {}).get(peripheral) if dev else None
            if not p:
                raise ValueError(f"no {device_id}/{peripheral}")
            cur = p.variables or {}
            bad = [k for k in values if k not in cur or not cur[k].externally_settable]
            if bad:
                raise ValueError("not settable: " + ", ".join(bad))
            return b.call("set_variables_request", device_id=device_id, peripheral_name=peripheral,
                          variables=values, last_set_timestamps={k: cur[k].timestamp for k in values})
        return self._with_bus(go)

    def var(self, device_id, peripheral, name):
        dev = self.device(device_id)
        p = (dev.peripherals or {}).get(peripheral) if dev else None
        v = (p.variables or {}).get(name) if p else None
        return v.value if v else None

    def peripherals(self):
        """Names of all peripherals on this panel (read-only)."""
        return sorted(self._with_bus(lambda b: b.device().peripherals) or {})

    def has_load(self):
        """LOAD is a load this bridge can switch. Brilliant runs an always-on (smart bulb) load
        either without the peripheral or, on some panels, as the same peripheral with power
        metering only (no `on` or `intensity` variable)."""
        return LOAD in self.peripherals() and "on" in self.variables(LOAD)

    def info(self):
        def get(b):
            room = (b.peripheral("art_config_peripheral").variables or {}).get("display_name")
            return {"device_id": b.device_id, "room": (room.value or "").strip() if room else ""}
        return self._with_bus(get)

    def state(self, peripheral=LOAD):
        """A load's state. An on/off load has no `intensity` variable (#31): it reads as 0 or 100 %."""
        v = self._with_bus(lambda b: b.peripheral(peripheral).variables)
        on = v["on"].value == "1"
        has_level = "intensity" in v
        top = common.level_max({k: v[k].value for k in ("intensity", "max_intensity_value") if k in v})
        return {"on": on,
                "brightness": round(100 * int(v["intensity"].value) / top) if has_level else 100 * on,
                "dimmable": has_level and "dimmable" in v and v["dimmable"].value == "1",
                "has_level": has_level, "max_level": top,
                "power": int(v["power"].value) if "power" in v else None,
                "name": (v["display_name"].value or "").strip() if "display_name" in v else ""}

    @staticmethod
    def _values(req, cur):
        """What a request ({"on"}, {"toggle"}, {"brightness": %} or {"step": %}) writes to a load
        whose state is ``cur``."""
        values = {}
        if "toggle" in req:
            values["on"] = "0" if cur["on"] else "1"
        if "on" in req:
            values["on"] = "1" if req["on"] else "0"
        pct = None
        if "brightness" in req:
            pct = float(req["brightness"])
        elif "step" in req:
            pct = (cur["brightness"] if cur["on"] else 0) + float(req["step"])
        if pct is not None:
            if pct < 1:
                values["on"] = "0"
            else:
                if cur["has_level"]:
                    values["intensity"] = str(int(round(min(100.0, pct) * cur["max_level"] / 100)))
                values["on"] = "1"
        return values

    def apply(self, req, peripheral=LOAD):
        values = self._values(req, self.state(peripheral))
        if values:
            self.set(peripheral, values)
        return self.state(peripheral)


class StripFeed:
    """Passes the slider service's strip events to the UI's overlay (StripOverlay.qml).

    The UI holds GET /strips?after=<seq> open until a newer event arrives (or HOLD_SECS pass), so an
    idle panel does no work. Only the newest event is kept."""
    HOLD_SECS = 25

    def __init__(self, load_state):
        self.load_state = load_state
        self.cv = threading.Condition()
        self.seq, self.event, self.levels = 0, None, {}

    def publish(self, req):
        event = {k: req.get(k) for k in ("strip", "kind", "level")}
        event["strips"] = list(req["strips"])
        if event["kind"] != "slide":     # a slide sends many events: what was read at its touch will do
            self.levels = self._read(event["strips"])
        event["levels"] = self.levels
        with self.cv:
            self.seq, self.event = self.seq + 1, event
            self.cv.notify_all()

    def _read(self, strips):
        """The wired loads' states by strip number (the UI knows the Home Assistant lights itself)."""
        out = {}
        for s in strips:
            if s.get("gang") is None:
                continue
            try:
                v = self.load_state(f"gangbox_peripheral_{int(s['gang'])}")
                out[str(s["strip"])] = {"on": v["on"], "level": v["brightness"] * 10, "dims": v["dimmable"]}
            except Exception as e:
                print(f"strips: gang {s['gang']}: {e}", flush=True)
        return out

    def wait(self, after):
        with self.cv:
            self.cv.wait_for(lambda: self.seq != after, self.HOLD_SECS)
            return {"seq": self.seq, "event": self.event}


class BluetoothScan:
    """Leaves the antenna to Wi-Fi while a camera view is open, with CAMERA_WIFI_FIRST=1.

    Brilliant's software keeps Bluetooth listening for its switches and sensors, 11.25 of every 22.5 ms.
    On the i350, Wi-Fi and Bluetooth share a chip and the 2.4 GHz antenna: measured there, that left Wi-Fi
    2-16 Mbit/s of 55-100, with silences of seconds, and live video stood still. Listening 10 of every
    100 ms gives Wi-Fi all its speed back, and still hears the devices, about a fifth as often.

    The kernel's own values (its management interface) are changed, so that they last when it starts the
    scan again, and the running scan is started anew with them. Only scans of Bluetooth 5 controllers are
    changed ("extended" scan commands); any other controller refuses the first command, and is left alone.
    """

    QUIET = (160, 16)                    # interval and window, in units of 0.625 ms
    LEASE = 15                           # seconds: a UI that is gone can't say that its view closed
    STATE = "/run/ha-kiosk/bluetooth-scan.json"      # the panel's own values, while they are changed
    INTERVAL, WINDOW = 0x000D, 0x000E    # of the background scan, in the kernel's configuration
    READ_CONFIG, SET_CONFIG = 0x004B, 0x004C
    SCAN_PARAMETERS, SCAN_ENABLE = 0x2041, 0x2042
    DISALLOWED = 0x0C                    # parameters can't be set during a scan: so one is running

    class Refused(OSError):
        """The controller does not know the command."""

    def __init__(self):
        self.lock = threading.Lock()
        self.timer = None
        self.failed = False

    def view(self, is_open):
        """The UI: a camera view is open (again every few seconds), or has closed. Never raises."""
        with self.lock:
            if self.timer:
                self.timer.cancel()
                self.timer = None
            if not is_open:
                return self._restore()
            if self.failed:              # said once; not on every call of every view
                return None
            self.timer = threading.Timer(self.LEASE, self.view, (False,))
            self.timer.daemon = True
            self.timer.start()
            try:
                if not os.path.exists(self.STATE):
                    self._quiet()
            except (OSError, ValueError, struct.error) as e:
                self.failed = True
                print(f"bridge: Bluetooth stays as it is during live video: {e}", flush=True)
                self._restore()

    def restore(self):
        """At the start (after a crash) and at the stop."""
        with self.lock:
            self._restore()

    def _quiet(self):
        config = self._config()
        own = config[self.INTERVAL], config[self.WINDOW]
        if own[1] * self.QUIET[0] <= own[0] * self.QUIET[1]:
            return                       # listens no more than that anyway
        os.makedirs(os.path.dirname(self.STATE), exist_ok=True)
        with open(self.STATE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(own, f)
        os.replace(self.STATE + ".tmp", self.STATE)
        try:
            self._use(*self.QUIET)
        except self.Refused:             # nothing was changed
            os.unlink(self.STATE)
            raise

    def _restore(self):
        try:
            with open(self.STATE, encoding="utf-8") as f:
                interval, window = json.load(f)
            self._use(int(interval), int(window))
            os.unlink(self.STATE)
        except FileNotFoundError:
            pass
        except (OSError, TypeError, ValueError, struct.error) as e:      # the file stays: tried again
            print(f"bridge: could not give Bluetooth its scan back: {e}", flush=True)

    def _use(self, interval, window):
        """The scan that runs now gets these values, and so does every later one."""
        parameters = struct.pack("<BBBBHH", 0, 0, 1, 0, interval, window)   # passive, from all devices
        with self._socket(0) as s:                                          # the controller's own commands
            s.setsockopt(0, 2, struct.pack("<LLLHxx", 1 << 4, 1 << 0x0E, 0, 0))    # only their answers
            status = self._command(s, self.SCAN_PARAMETERS, parameters)
            if status not in (0, self.DISALLOWED):
                raise self.Refused(f"the Bluetooth controller refused (0x{status:02x})")
            self._configure(interval, window)
            if status == self.DISALLOWED:
                self._command(s, self.SCAN_ENABLE, bytes(6))
                try:
                    status = self._command(s, self.SCAN_PARAMETERS, parameters)
                finally:
                    on = self._command(s, self.SCAN_ENABLE, b"\1" + bytes(5))
                if status or on:
                    raise OSError(f"the Bluetooth scan did not take its new values (0x{status:02x}, 0x{on:02x})")

    def _config(self):
        reply = self._manage(self.READ_CONFIG)
        out, i = {}, 0
        while i + 3 <= len(reply):
            kind, size = struct.unpack_from("<HB", reply, i)
            out[kind] = int.from_bytes(reply[i + 3:i + 3 + size], "little")
            i += 3 + size
        if not (out.get(self.INTERVAL) and out.get(self.WINDOW)):
            raise OSError("its scan can't be read")
        return out

    def _configure(self, interval, window):
        self._manage(self.SET_CONFIG, struct.pack("<HBHHBH", self.INTERVAL, 2, interval, self.WINDOW, 2, window))

    def _socket(self, channel):
        """A socket to the first controller (channel 0), or to the kernel's Bluetooth management (3)."""
        s = socket.socket(31, socket.SOCK_RAW, 1)     # AF_BLUETOOTH, BTPROTO_HCI
        try:
            s.settimeout(2)
            if channel == 0:
                s.bind((0,))
            else:                        # Python can't name a channel
                import ctypes
                libc = ctypes.CDLL(None, use_errno=True)
                if libc.bind(s.fileno(), struct.pack("<HHH", 31, 0xFFFF, channel), 6):
                    raise OSError(ctypes.get_errno(), "no Bluetooth management")
            return s
        except BaseException:
            s.close()
            raise

    @staticmethod
    def _command(s, opcode, body):
        """One command to the controller; its status."""
        s.send(struct.pack("<BHB", 1, opcode, len(body)) + body)
        for _ in range(50):
            answer = s.recv(260)         # 04 0e <length> <credits> <opcode> <status>
            if len(answer) >= 7 and answer[1] == 0x0E and struct.unpack_from("<H", answer, 4)[0] == opcode:
                return answer[6]
        raise OSError("no answer from the Bluetooth controller")

    def _manage(self, opcode, body=b""):
        with self._socket(3) as s:
            s.send(struct.pack("<HHH", opcode, 0, len(body)) + body)
            for _ in range(50):
                answer = s.recv(4096)    # <event> <controller> <length> <opcode> <status> ...
                if len(answer) >= 9 and struct.unpack_from("<H", answer)[0] in (1, 2) \
                        and struct.unpack_from("<H", answer, 6)[0] == opcode:
                    if answer[8]:
                        raise OSError(f"Bluetooth management refused (0x{answer[8]:02x})")
                    return answer[9:]
        raise OSError("no answer from Bluetooth management")


def wifi_first():
    """CAMERA_WIFI_FIRST: whether Bluetooth makes room for Wi-Fi during live video. Off unless set. Only on an i350
    (its backlight has more than the i.MX6's 15 levels): the other radio is a different one."""
    return (common.backlight_max() > common.LEVEL_MAX
            and common.read_settings().get("CAMERA_WIFI_FIRST", "0") == "1")


control = LoadControl()
firmware_updates = common.FirmwareUpdates(control)
bluetooth_scan = BluetoothScan()
strip_feed = StripFeed(control.state)
mqtt_link = None


class Handler(BaseHTTPRequestHandler):
    def _reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _refused(self, command):
        why = common.local_request_refused(self.headers, command)
        if why:
            self._reply(403, {"ok": False, "error": why})
        return bool(why)

    def do_GET(self):
        if self._refused(command=False):
            return None
        if self.path == "/ring":              # doorbell presses and alarm mode (see RingWatch)
            return self._reply(200, ring.status())
        m = re.fullmatch(r"/strips\?after=(-?\d{1,12})", self.path)
        if m:                                 # strip overlay: held open until something happens
            try:
                return self._reply(200, strip_feed.wait(int(m.group(1))))
            except (BrokenPipeError, ConnectionResetError):   # the UI restarted meanwhile
                return None
        if self.path != "/load":
            return self._reply(404, {"error": "not found"})
        try:
            self._reply(200, control.state())
        except Exception as e:
            try:
                none = not control.has_load()
            except Exception:                 # the bus is away: not known
                none = False
            if none:                          # a normal answer, so the UI stops asking every 3 s
                return self._reply(200, {"load": False})
            self._reply(503, {"error": str(e)})

    def do_POST(self):
        if self._refused(command=True):
            return None
        if self.path in ("/lock", "/alarm", "/pin"):   # locks, Ring Alarm and the unlock PIN, from the panel UI
            try:
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
                command = {"/lock": lock_command, "/alarm": alarm_command, "/pin": pin_command}[self.path]
                return self._reply(200, command(req))
            except Exception as e:
                return self._reply(200, {"ok": False, "error": str(e)[:160]})
        if self.path == "/strips":           # the slider service: a physical strip is being used
            try:
                strip_feed.publish(json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0)))
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                return self._reply(400, {"error": str(e)[:160]})
            return self._reply(200, {"ok": True})
        if self.path == "/wake":             # the UI wakes the screen (doorbell pop-up)
            try:
                common.wake_screen()
                return self._reply(200, {"ok": True})
            except OSError as e:
                return self._reply(503, {"error": str(e)})
        if self.path == "/camera":           # a camera view opened, is still open, or closed
            try:
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
                bluetooth_scan.view(req.get("open") is True and wifi_first())
            except (ValueError, AttributeError) as e:
                return self._reply(400, {"error": str(e)[:160]})
            return self._reply(200, {"ok": True})
        if self.path == "/heartbeat":        # the UI is up; ha-kiosk-setup checks this after an install
            try:
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
                os.makedirs("/run/ha-kiosk", exist_ok=True)
                with open("/run/ha-kiosk/heartbeat.json.tmp", "w", encoding="utf-8") as f:
                    json.dump({"time": time.time(), "ha": str(req.get("ha", ""))[:20]}, f)
                os.replace("/run/ha-kiosk/heartbeat.json.tmp", "/run/ha-kiosk/heartbeat.json")
            except Exception:
                pass
            return self._reply(200, {"ok": True})
        if self.path == "/gesture":          # the UI reports every multi-finger gesture
            name = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}").get("name", "")
            if mqtt_link:
                mqtt_link.gesture(name)
            return self._reply(200, {"ok": True})
        if self.path != "/load":
            return self._reply(404, {"error": "not found"})
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
            self._reply(200, control.apply(req))
        except Exception as e:
            self._reply(503, {"error": str(e)})

    def log_message(self, fmt, *args):   # quiet; errors are in the replies
        pass


# Ring Alarm modes (Brilliant's security_system.SystemMode) -> HA-style state names.
ALARM_MODES = {0: "unknown", 1: "disarmed", 2: "armed_home", 3: "armed_away", 4: "armed_night",
               5: "disabled", 6: "disarming", 7: "disarmed_not_ready", 8: "fire_alarm",
               9: "carbon_monoxide_alarm", 10: "medical_alarm", 11: "intrusion_alarm",
               12: "armed_away_bypass", 13: "armed_home_bypass", 14: "police_alarm",
               15: "disarmed_bypass"}
DISARMED = ("disarmed", "disarmed_bypass", "disarmed_not_ready")


def read_kiosk_env():
    """This panel's settings: kiosk.env, then overrides.env, then the process environment
    (each file read in order, so the last assignment wins, like systemd)."""
    env = common.read_settings()
    for k in ("SECURITY_ACCESS", "SECURITY_DEVICES"):
        if k not in env and k in os.environ:
            env[k] = os.environ[k]
    return env


class SecurityAccess:
    """SECURITY_ACCESS=control|view|off (default control) and SECURITY_DEVICES (comma list of
    names, case-insensitive; empty = all). Filters what GET /ring shows and what this panel may
    control. The owner panel's MQTT publishing to Home Assistant is not filtered."""

    def __init__(self, env=None):
        env = read_kiosk_env() if env is None else env
        mode = (env.get("SECURITY_ACCESS") or "").strip().lower() or "control"
        if mode not in ("control", "view", "off"):      # a slip must not open the locks
            print(f"bridge: SECURITY_ACCESS={mode} is not control, view or off: view only", flush=True)
            mode = "view"
        self.mode = mode
        self.devices = {d.strip().lower() for d in (env.get("SECURITY_DEVICES") or "").split(",") if d.strip()}

    def device_ok(self, name):
        if self.mode == "off":
            return False
        return not self.devices or str(name or "").strip().lower() in self.devices

    def alarm_ok(self, name):
        if self.mode == "off":
            return False
        return not self.devices or "alarm" in self.devices or str(name or "").strip().lower() in self.devices

    def check_control(self, allowed):
        if self.mode != "control":
            raise ValueError("view only on this panel")
        if not allowed:
            raise ValueError("not allowed on this panel")


access = SecurityAccess({})            # replaced with the real settings in main()


def pick_alarm(alarms):
    """The security system the kiosk shows and controls, of those Brilliant lists.

    Brilliant can list more than one for a Ring account (a second base station; a replaced one
    stays listed and reports no mode). One that reports a mode wins over one that does not, then
    the lowest id, so every reading and every panel settles on the same one.
    """
    return min(alarms, key=lambda a: (a["state"] == "unknown", a["id"]))


class RingWatch:
    """Read-only view of Brilliant's own Ring integration (linked in the Brilliant app).

    Polls the bus device "ring_virtual_device" once a second: a doorbell's last_ding changes on
    every press (we wake the screen; the UI opens the camera pop-up via GET /ring), and the alarm
    base station reports current_system_mode. Nothing is ever written to the Ring devices."""

    def __init__(self):
        self.lock = threading.Lock()
        self.seq, self.doorbell, self.alarm = 0, None, None
        self.locks = []                      # Brilliant's Schlage integration (read-only)
        self.devices = {}                    # Ring doorbells/cameras: id -> {name, kind, last_press}
        self.lock_owner = False
        self.dings = {}                      # peripheral id -> last_ding seen
        self.owner = False                   # this panel hosts the Ring integration (publishes to HA)

    def status(self):
        """What this panel may see (SECURITY_ACCESS / SECURITY_DEVICES)."""
        with self.lock:
            alarm = self.alarm if self.alarm and access.alarm_ok(self.alarm.get("name")) else None
            locks = [lk for lk in self.locks if access.device_ok(lk.get("name"))]
            devices = [d for d in self.devices.values() if access.device_ok(d.get("name"))]
            doorbell = self.doorbell if self.doorbell and access.device_ok(self.doorbell.get("name")) else None
            sec = dict(health.status(), access=access.mode)
            return {"seq": self.seq, "doorbell": doorbell, "alarm": alarm, "locks": locks, "security": sec,
                    "devices": sorted(devices, key=lambda d: (d["kind"] != "doorbell", d["name"]))}

    def raw_alarm(self):
        with self.lock:
            return self.alarm

    def raw_lock(self, pid):
        with self.lock:
            return next((lk for lk in self.locks if lk["id"] == pid), None)

    def _check_owner(self):
        try:
            cfg = control.device("configuration_virtual_device")
            me = control.my_id()

            def owns(name):
                p = (cfg.peripherals or {}).get(name) if cfg else None
                o = p and (p.variables or {}).get("owner")
                return bool(o) and o.value == me
            self.owner, self.lock_owner = owns("ring_configuration"), owns("schlage_configuration")
        except Exception:
            self.owner = self.lock_owner = False

    def run(self):
        next_owner = next_lock = 0
        while True:
            try:
                if time.time() > next_owner:
                    self._check_owner()
                    next_owner = time.time() + 600
                if time.time() > next_lock:
                    next_lock = time.time() + 5
                    self._scan_locks()
                dev = control.device("ring_virtual_device")
                if not dev or not dev.peripherals:
                    time.sleep(30)           # no Ring linked in the Brilliant app
                    continue
                self._scan(dev.peripherals)
                time.sleep(1)
            except Exception as e:
                print(f"ring: {e}", flush=True)
                time.sleep(15)

    def _scan_locks(self):
        try:
            dev = control.device("schlage")
        except Exception:
            dev = None
        locks = []
        for pid, p in ((dev.peripherals or {}).items() if dev else []):
            if p.peripheral_type != 1:                                 # LOCK
                continue
            v = {k: (x.value or "") for k, x in (p.variables or {}).items()}
            status = {"0": "unknown", "1": "normal", "2": "jammed", "3": "deauthorized"}.get(v.get("lock_status", "0"), "unknown")
            state = "jammed" if status == "jammed" else ("locked" if v.get("locked") == "1" else "unlocked")
            locks.append({"id": pid, "name": (v.get("thirdparty_display_name") or v.get("display_name") or "Lock").strip(),
                          "state": state, "status": status, "battery_low": v.get("battery_status") not in ("", "1")})
        changed = locks != self.locks
        with self.lock:
            self.locks = locks
        for lk in locks:
            if changed:
                print(f"lock: {lk['name']} {lk['state']}", flush=True)
            if mqtt_link and self.lock_owner:
                mqtt_link.brilliant_lock(lk)

    def _scan(self, peripherals):
        alarms = []
        for pid, p in peripherals.items():
            v = {k: (x.value or "") for k, x in (p.variables or {}).items()}
            name = (v.get("thirdparty_display_name") or v.get("display_name") or "Doorbell").strip()
            if p.peripheral_type in (2, 59):                          # DOORBELL / CAMERA: for the Security tab
                with self.lock:
                    d = self.devices.setdefault(pid, {"name": name, "kind": "doorbell" if p.peripheral_type == 2 else "camera",
                                                      "last_press": None})
                    d["name"] = name
            if p.peripheral_type == 2 and "last_ding" in v:            # DOORBELL
                prev = self.dings.get(pid)
                self.dings[pid] = v["last_ding"]
                if prev is not None and v["last_ding"] != prev:
                    print(f"ring: doorbell pressed: {name}", flush=True)
                    ts = int(time.time())
                    with self.lock:
                        if pid in self.devices:
                            self.devices[pid]["last_press"] = ts
                    if access.device_ok(name):         # only doorbells this panel may see wake it
                        try:
                            common.wake_screen()
                        except OSError:
                            pass
                        with self.lock:
                            self.seq += 1
                            self.doorbell = {"name": name, "ts": ts}
                    if mqtt_link and self.owner:
                        mqtt_link.ring_doorbell(name)
            elif p.peripheral_type == 89 and "current_system_mode" in v:  # SECURITY_SYSTEM
                try:
                    mode = int(v["current_system_mode"])
                except ValueError:
                    mode = 0
                alarms.append({"id": pid, "name": name or "Alarm", "mode": mode,
                               "state": ALARM_MODES.get(mode, "unknown")})
        if alarms:
            alarm = pick_alarm(alarms)
            changed = not self.alarm or self.alarm["state"] != alarm["state"]
            with self.lock:
                self.alarm = alarm
            if changed:
                print(f"ring: alarm {alarm['state']}", flush=True)
            if mqtt_link and self.owner:
                mqtt_link.ring_alarm(alarm["state"])


ring = RingWatch()


# ------------------------------------------------------------------ security controls health
# These controls use Brilliant's internal, undocumented interfaces, which a firmware update may
# change. Each ability (arm, disarm, lock) is checked on its own, without touching the devices,
# at start, every 10 minutes and whenever the firmware version changes. If a check fails, only that
# ability is switched off, the panel says why, and Home Assistant gets a "Security controls" sensor.
SEC_STATE = "/var/lib/ha-kiosk/security.json"     # firmware on which a panel disarm last worked
MAX_FAILS, LOCKOUT_SECS, VERIFY_SECS = 3, 300, 20


class SecurityHealth:
    def __init__(self):
        self.lock = threading.Lock()
        self.caps = {"arm": False, "disarm": False, "lock": False}
        self.reasons = {}
        self.firmware = ""
        self.fails, self.lockout_until, self.last_disarm = 0, 0.0, None
        self.pending = 0            # codes sent whose result isn't known yet
        try:
            self.verified_fw = json.load(open(SEC_STATE)).get("disarm_verified_firmware", "")
        except (OSError, ValueError):
            self.verified_fw = ""

    def status(self):
        with self.lock:
            limited = [k for k, v in self.caps.items() if not v and k in self.reasons]
            locked_out = time.time() < self.lockout_until
            return {"status": "limited" if limited or locked_out else "ok", "caps": dict(self.caps),
                    "reasons": dict(self.reasons), "firmware": self.firmware,
                    "disarm_verified_firmware": self.verified_fw,
                    "disarm_unverified": bool(self.caps["disarm"] and self.verified_fw != self.firmware),
                    "lockout_until": int(self.lockout_until) if locked_out else None,
                    "last_disarm": self.last_disarm}

    def check(self):
        """Read-only compatibility check. Nothing is sent to the alarm or the locks."""
        caps, why = {"arm": False, "disarm": False, "lock": False}, {}
        try:
            self.firmware = (control.variables("hardware_peripheral").get("current_release_tag") or "").strip()
        except Exception:
            pass
        try:
            dev = control.device("ring_virtual_device")
            alarm = [p for p in ((dev.peripherals or {}).values() if dev else []) if p.peripheral_type == 89]
            if alarm:
                v = alarm[0].variables or {}
                mode = v.get("current_system_mode")
                if mode is not None and mode.externally_settable:
                    caps["arm"] = True
                else:
                    why["arm"] = "the alarm's mode can no longer be set"
                code, key = v.get("encrypted_user_code"), v.get("ephemeral_public_key")
                if not (caps["arm"] and code is not None and code.externally_settable and key is not None):
                    why["disarm"] = "the alarm no longer offers coded disarm"
                else:
                    import lib.serialization as S
                    from thrift_types.crypto import ttypes as C
                    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey  # noqa: F401
                    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: F401
                    from cryptography.hazmat.primitives.kdf.hkdf import HKDF  # noqa: F401
                    pub = S.deserialize(C.PublicKey, key.value)
                    fields = {f[2] for f in C.EncryptedMessage.thrift_spec if f}
                    if pub.key_type != 1 or len(pub.public_bytes or b"") != 32:
                        why["disarm"] = "the alarm's key format changed"
                    elif not {"algorithm", "public_key", "peer_key_id", "ciphertext", "nonce"} <= fields:
                        why["disarm"] = "the encrypted code format changed"
                    else:
                        caps["disarm"] = True
        except Exception as e:
            why.setdefault("disarm", f"compatibility check failed ({type(e).__name__})")
        try:
            dev = control.device("schlage")
            locks = [p for p in ((dev.peripherals or {}).values() if dev else []) if p.peripheral_type == 1]
            if locks:
                if all((p.variables or {}).get("locked") is not None and p.variables["locked"].externally_settable for p in locks):
                    caps["lock"] = True
                else:
                    why["lock"] = "the locks can no longer be set"
        except Exception as e:
            why["lock"] = f"compatibility check failed ({type(e).__name__})"
        with self.lock:
            changed = caps != self.caps or why != self.reasons
            self.caps, self.reasons = caps, why
        if changed:
            print(f"security: controls {caps} {why or ''} (firmware {self.firmware or '?'})", flush=True)
        self.publish()

    def publish(self):
        if mqtt_link:
            mqtt_link.security_controls(self.status())

    def run(self):
        last_fw = None
        while True:
            try:
                self.check()
                if last_fw is not None and self.firmware != last_fw:
                    print(f"security: firmware changed {last_fw} -> {self.firmware}; disarm unverified until it works", flush=True)
                last_fw = self.firmware
            except Exception as e:
                print(f"security: check: {e}", flush=True)
            time.sleep(600)

    # --- disarm attempts
    def before_disarm(self):
        """Raises if no code may be sent now. Otherwise the code counts as pending until
        watch_disarm knows its result, or cancel_disarm says it was never sent."""
        with self.lock:
            if time.time() < self.lockout_until:
                raise ValueError(f"too many failed attempts; panel disarm paused for {int(self.lockout_until - time.time()) // 60 + 1} min")
            if not self.caps["disarm"]:
                raise ValueError("disarm from the panel is unavailable: " + self.reasons.get("disarm", "not supported") +
                                 ". Use the Ring app or keypad.")
            # Pending codes count as wrong ones, so sending them quickly gives no extra tries.
            # After a lockout one code at a time is allowed.
            if self.pending >= max(1, MAX_FAILS - self.fails):
                raise ValueError("still checking the last code; try again in a few seconds")
            self.pending += 1

    def cancel_disarm(self):
        with self.lock:
            self.pending -= 1

    def watch_disarm(self):
        """After a disarm is sent: accepted if the alarm reports disarmed within VERIFY_SECS."""
        def go():
            t0 = time.time()
            while time.time() - t0 < VERIFY_SECS:
                time.sleep(1)
                try:
                    a = ring.raw_alarm() or {}
                except Exception:           # unknown: keep watching, the code must be counted
                    a = {}
                if a.get("state") in DISARMED:
                    with self.lock:
                        self.fails, self.last_disarm, self.verified_fw = 0, "accepted", self.firmware
                        self.pending -= 1
                    try:
                        json.dump({"disarm_verified_firmware": self.firmware}, open(SEC_STATE, "w"))
                    except OSError:
                        pass
                    print("security: disarm accepted", flush=True)
                    self.publish()
                    return
            with self.lock:
                self.fails += 1
                self.pending -= 1
                self.last_disarm = "not_accepted"
                if self.fails >= MAX_FAILS:
                    self.lockout_until = time.time() + LOCKOUT_SECS
            print(f"security: disarm not accepted ({self.fails} in a row)", flush=True)
            self.publish()
        threading.Thread(target=go, daemon=True).start()


health = SecurityHealth()


class UnlockPin:
    """UNLOCK_SECRET_PIN, which every unlock on this panel asks for when it is set. Read from
    kiosk.env alone and at every check: nothing sent over MQTT can change it."""

    def __init__(self):
        self.lock = threading.Lock()
        self.fails, self.paused_until = 0, 0.0

    def check(self, pin):
        """Raises ValueError, with what the screen says, unless ``pin`` is right or none is set."""
        try:
            with open(common.KIOSK_ENV, encoding="utf-8", errors="replace") as f:
                env, rejected = common.parse_env(f.read())
        except OSError as e:                # not known whether one is set: it stays locked
            raise ValueError("This panel's settings can't be read") from e
        want = env.get("UNLOCK_SECRET_PIN", "").strip()
        if "UNLOCK_SECRET_PIN" in rejected or not re.fullmatch(r"([0-9]{4,8})?", want):
            raise ValueError("The PIN in this panel's settings can't be used: it must be 4 to 8 digits")
        if not want:
            return
        with self.lock:
            left = self.paused_until - time.monotonic()
            if left > 0:
                raise ValueError(f"Too many wrong PINs. Try again in {(int(left) + 59) // 60 or 1} min")
            if isinstance(pin, str) and hmac.compare_digest(pin.encode(), want.encode()):
                self.fails = 0
                return
            self.fails += 1                 # after a pause, one more wrong one starts the next
            print(f"security: wrong unlock PIN ({self.fails} in a row)", flush=True)
            if self.fails >= MAX_FAILS:
                self.paused_until = time.monotonic() + LOCKOUT_SECS
                raise ValueError(f"Too many wrong PINs. Try again in {LOCKOUT_SECS // 60} min")
            raise ValueError("Wrong PIN")


unlock_pin = UnlockPin()


def pin_command(req):
    """{"pin": "1234"}: whether that is the unlock PIN. For locks of Home Assistant, which the screen
    unlocks itself."""
    unlock_pin.check(req.get("pin"))
    return {"ok": True}


def lock_command(req):
    """{"id": <schlage peripheral id>, "locked": true|false, "pin": the unlock PIN if one is set} -> Brilliant's Schlage integration."""
    pid = str(req.get("id", ""))
    lk = ring.raw_lock(pid)
    access.check_control(lk is not None and access.device_ok(lk.get("name")))
    if not health.caps["lock"]:
        raise ValueError("lock control is unavailable: " + health.reasons.get("lock", "no lock") + ". Use the lock's own app.")
    if not pid or not isinstance(req.get("locked"), bool):
        raise ValueError("need id and locked")
    if not req["locked"]:
        unlock_pin.check(req.get("pin"))
    control.set_on("schlage", pid, {"locked": "1" if req["locked"] else "0"})
    print(f"lock: {'lock' if req['locked'] else 'unlock'} requested from the panel", flush=True)
    return {"ok": True}


def _encrypt_pin(pin, public_key_value):
    """Encrypt the alarm PIN for the alarm's current one-time key, in Brilliant's EncryptedMessage
    format: X25519 key agreement, HKDF-SHA256 (32 bytes, no salt/info), AES-GCM, 12-byte nonce.
    (Verified against Brilliant's own EphemeralAsymmetricKeyCipher.decrypt.)"""
    import lib.serialization as S
    from thrift_types.crypto import ttypes as C
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    peer = S.deserialize(C.PublicKey, public_key_value)
    eph = X25519PrivateKey.generate()
    shared = eph.exchange(X25519PublicKey.from_public_bytes(peer.public_bytes))
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"").derive(shared)
    nonce = os.urandom(12)
    mine = eph.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    msg = C.EncryptedMessage(algorithm=C.EncryptionAlgorithm.AES_GCM if hasattr(C, "EncryptionAlgorithm") else 1,
                             public_key=C.PublicKey(key_id=None, key_type=1, public_bytes=mine),
                             peer_key_id=peer.key_id, ciphertext=AESGCM(key).encrypt(nonce, pin.encode(), None),
                             nonce=nonce)
    return S.serialize(msg)


def alarm_command(req):
    """{"mode": "armed_home"|"armed_away"} or {"mode": "disarmed", "pin": "1234"} -> Ring Alarm via
    Brilliant. The PIN is used for this one request only (never logged or kept)."""
    a = ring.raw_alarm()
    access.check_control(bool(a) and access.alarm_ok(a.get("name")))
    if not a:
        raise ValueError("no Ring alarm on this panel")
    dev, pid = "ring_virtual_device", a.get("id")
    mode = req.get("mode")
    if mode in ("armed_home", "armed_away"):
        if not health.caps["arm"]:
            raise ValueError("arming from the panel is unavailable: " + health.reasons.get("arm", "not supported") + ". Use the Ring app.")
        if a["state"] not in ("disarmed", "disarmed_bypass"):
            raise ValueError("disarm first")
        control.set_on(dev, pid, {"current_system_mode": "2" if mode == "armed_home" else "3"})
        print(f"alarm: {mode} requested from the panel", flush=True)
        return {"ok": True}
    if mode == "disarmed":
        pin = str(req.get("pin", ""))
        if not pin.isdigit() or not 4 <= len(pin) <= 8:
            raise ValueError("enter the alarm code")
        if a["state"] in DISARMED:             # nothing would show whether the code was right
            raise ValueError("the alarm is already disarmed")
        health.before_disarm()
        try:
            pub = control.var(dev, pid, "ephemeral_public_key")
            if not pub:
                raise ValueError("alarm key not available yet")
            code = _encrypt_pin(pin, pub)
        except Exception:
            health.cancel_disarm()          # nothing was sent
            raise
        del pin
        try:
            control.set_on(dev, pid, {"current_system_mode": "1", "encrypted_user_code": code})
        finally:
            health.watch_disarm()           # also after an error: the code may have arrived
        print("alarm: disarm requested from the panel", flush=True)
        return {"ok": True}
    raise ValueError("unknown mode")


def start_mqtt():
    """Publish this panel to Home Assistant over MQTT if MQTT_HOST is configured."""
    global mqtt_link
    import importlib.util
    spec = importlib.util.spec_from_file_location("ha_kiosk_mqtt", "/etc/ha-kiosk/ha-kiosk-mqtt.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    env = {**common.read_env("/etc/ha-kiosk/kiosk.env"), **common.read_env(mod.OVERRIDES)}
    if env.get("KIOSK_MQTT", "1").strip().lower() in ("0", "off", "false", "no"):
        print("bridge: MQTT off (KIOSK_MQTT=0; another tool publishes this panel)", flush=True)
        return
    if env.get("KIOSK_MQTT", "1").strip().lower() == "kiosk":
        print("bridge: MQTT kiosk mode (kiosk entities only"
              + (f", joining device {env['MQTT_DEVICE_ID']}" if env.get("MQTT_DEVICE_ID") else "") + ")", flush=True)
    if not env.get("MQTT_HOST"):
        print("bridge: MQTT off (no MQTT_HOST)", flush=True)
        return
    mqtt_link = mod.KioskMqtt(env, control, control.info())
    mqtt_link.on_written = settings_written
    mqtt_link.updates = firmware_updates
    mqtt_link.start()


photo_sync = None


def settings_written(values):
    """Home Assistant changed these settings over MQTT. Most readers take a setting from the files
    when they next need it; the photo sync waits half an hour between its turns, so it is told."""
    if "HA_PHOTO_FOLDER" in values and photo_sync:
        photo_sync.look()


MOTION_FILE = "/run/ha-kiosk-shadow/motion"


def watch_motion():
    """Wake the screen when the faceplate's motion detector fires (issue #28).

    ha-kiosk-display.sh wakes when MOTION_FILE changes. This runs in the bridge, which every panel
    runs, so motion wake works whatever KIOSK_MQTT is set to (off, kiosk mode alongside
    brilliant-mqtt, or full) and whether or not the panel has a switchable load. It bumps the file on
    the start of motion only; MOTION_WAKE decides in ha-kiosk-display.sh whether to act on it.
    """
    seen = False
    while True:
        try:
            moved = control.variables("faceplate_peripheral").get("movement_detected") == "1"
        except Exception as e:  # noqa: BLE001 - a bus hiccup must not end the watcher
            print(f"bridge: faceplate motion: {e}", flush=True)
            moved = False
            time.sleep(5)
        if moved and not seen:
            try:
                os.makedirs(os.path.dirname(MOTION_FILE), exist_ok=True)
                with open(MOTION_FILE + ".tmp", "w", encoding="utf-8") as f:
                    f.write(str(int(time.time() * 1000)))
                os.replace(MOTION_FILE + ".tmp", MOTION_FILE)
            except OSError as e:
                print(f"bridge: motion signal: {e}", flush=True)
        seen = moved
        time.sleep(1)


UPDATES_LOOK_SECS = 60              # the updater waits 5 minutes after its start before it looks


def watch_updates():
    """Brilliant's firmware updates stay off after a restart, if a block was chosen. While none is,
    this waits for one and looks at nothing."""
    while True:
        firmware_updates.chosen.clear()
        try:
            if not firmware_updates.kept():
                firmware_updates.chosen.wait()
            if firmware_updates.keep_off():
                print("bridge: Brilliant's firmware updates turned off again", flush=True)
        except Exception as e:  # noqa: BLE001 - the bus may still be starting: at the next look
            print(f"bridge: firmware updates: {e}", flush=True)
        time.sleep(UPDATES_LOOK_SECS)


def start_photo_sync():
    """Mirror screensaver photos from Home Assistant's media library (PHOTO_SYNC_MINS, default on)."""
    global photo_sync
    import importlib.util
    spec = importlib.util.spec_from_file_location("ha_kiosk_photos", "/etc/ha-kiosk/ha-kiosk-photos.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    env = common.read_settings()
    if env.get("PHOTO_SYNC_MINS", "30") in ("0", "off"):
        print("bridge: HA photo sync off", flush=True)
        return
    photo_sync = mod.PhotoSync(env, common.read_settings)
    photo_sync.start()


def stop(*_):
    """SIGTERM: the kiosk is being restarted, turned off or removed. Bluetooth gets its scan back."""
    if bluetooth_scan.lock.acquire(timeout=3):        # held only for a moment, by a view that opens or closes
        bluetooth_scan._restore()
    os._exit(0)


def main():
    global access
    bluetooth_scan.restore()             # a bridge that crashed during a camera view could not
    signal.signal(signal.SIGTERM, stop)
    access = SecurityAccess()
    print(f"bridge: security access {access.mode}"
          + (f" (devices: {', '.join(sorted(access.devices))})" if access.devices else ""), flush=True)
    for i in range(30):                  # the bus may still be starting at boot
        try:
            if not control.has_load():   # e.g. the load is set to always-on (smart bulb)
                print(f"bridge: gang 1 ({LOAD}) has no switchable load (always-on or not wired), so there is "
                      "no local control for it; other gangs are not affected", flush=True)
                break
            print("bridge: load", json.dumps(control.state()), flush=True)
            break
        except (KeyError, TypeError, ValueError) as e:
            # The bus answered, but the load has a shape we don't know. Waiting won't change that,
            # and it would hold back the server below, so the UI's heartbeat would never arrive and
            # ha-kiosk-setup would restore Brilliant's UI (#31).
            print(f"bridge: can't read {LOAD} ({type(e).__name__}: {e}): carrying on without it", flush=True)
            break
        except Exception as e:
            print(f"bridge: waiting for message bus ({e})", flush=True)
            time.sleep(5)
    threading.Thread(target=watch_motion, daemon=True).start()
    threading.Thread(target=watch_updates, daemon=True).start()
    try:
        start_mqtt()
    except Exception as e:
        print(f"bridge: MQTT not started: {e}", flush=True)
    # After MQTT, which tells Home Assistant what they find, but not only when it started.
    threading.Thread(target=ring.run, daemon=True).start()
    threading.Thread(target=health.run, daemon=True).start()
    try:
        start_photo_sync()
    except Exception as e:
        print(f"bridge: photo sync not started: {e}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
