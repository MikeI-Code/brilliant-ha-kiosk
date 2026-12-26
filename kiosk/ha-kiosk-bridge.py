#!/usr/bin/env python3
"""Local bridge between the kiosk UI and the Brilliant message bus (runs on the panel with
Brilliant's Python: /data/switch-embedded/env/bin/python).

Lets the screen control this panel's own wired load directly, without Home Assistant in the path.
That load is BRIDGE_LOAD (default gangbox_peripheral_0). The MQTT link (ha-kiosk-mqtt.py) also
switches the panel's other wired loads through LoadControl.apply, for their Home Assistant lights.
HTTP on 127.0.0.1 only (BRIDGE_PORT, default 8765):

  GET  /load                      -> {"on": true, "brightness": 70, "power": 189, "name": "Kitchen Table"}
       /load?n=<gangbox number>   the same, GET and POST, for any wired load of the panel
  POST /gesture {"name": "3_tap"}    (forwarded to Home Assistant as an MQTT event)
  POST /load {"on": false}        |  {"toggle": true}  |  {"brightness": 40}  |  {"step": -10}
       brightness/step are percent (1-100); brightness also turns the load on

The bus protocol is described in docs/hardware-and-services.md (section 6).
"""
import json
import os
import re
import signal
import sys
import threading
import time
import urllib.request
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
MESH_DEVICE = "ble_mesh"           # the bus device that holds the switches without a screen
SMART_PLUG = 83                    # Brilliant's type of its plug (BRILLIANT_PLUG); a wall switch is a LIGHT, 27
PORT = int(os.environ.get("BRIDGE_PORT", "8765"))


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

    def set(self, peripheral, values):
        """Check-and-set write to one of this panel's own peripherals (see Bus.set)."""
        return self._with_bus(lambda b: b.set(peripheral, values))

    def var(self, device_id, peripheral, name):
        dev = self.device(device_id)
        p = (dev.peripherals or {}).get(peripheral) if dev else None
        v = (p.variables or {}).get(name) if p else None
        return v.value if v else None

    def mesh(self):
        """Brilliant's switches without a screen, which belong to no panel (every panel reaches
        them over Bluetooth mesh): {id: {variable: value}} of those that can be switched, with
        "is_plug" added: whether it is a Smart Plug."""
        dev = self.device(MESH_DEVICE)
        found = {name: {**{k: x.value for k, x in (p.variables or {}).items()},
                        "is_plug": p.peripheral_type == SMART_PLUG}
                 for name, p in ((dev.peripherals if dev else None) or {}).items()}
        return {name: v for name, v in found.items() if "on" in v and "display_name" in v}

    def apply_mesh(self, req, switch):
        """Switch or dim one of them (its id), with the requests apply() takes."""
        v = self.mesh()[switch]
        top = int(v.get("max_intensity_value") or 1000)
        cur = {"on": v["on"] == "1", "brightness": round(100 * int(v.get("intensity") or 0) / top),
               "has_level": "intensity" in v}
        values = self._values(req, cur)
        if values:
            self.set_on(MESH_DEVICE, switch, values)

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

    def state(self, load=LOAD):
        """The state of one of this panel's wired loads: LOAD (BRIDGE_LOAD), the one the screen
        and GET /load are about, unless another gangbox peripheral is named. An on/off load has
        no `intensity` variable (#31): it reads as 0 or 100 %."""
        v = self._with_bus(lambda b: b.peripheral(load).variables)
        top = int(v["max_intensity_value"].value or 1000) if "max_intensity_value" in v else 1000
        on = v["on"].value == "1"
        has_level = "intensity" in v
        return {"on": on,
                "brightness": round(100 * int(v["intensity"].value) / top) if has_level else 100 * on,
                "dimmable": has_level and "dimmable" in v and v["dimmable"].value == "1",
                "has_level": has_level,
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
                    values["intensity"] = str(int(round(min(100.0, pct) * 10)))
                values["on"] = "1"
        return values

    def apply(self, req, load=LOAD):
        """Switch or dim a wired load: LOAD, or the gangbox peripheral named (the MQTT link's
        lights for a panel's other loads). Every load is written the same way, by Bus.set."""
        cur = self.state(load)
        values = self._values(req, cur)
        if values:
            self._with_bus(lambda b: b.set(load, values))
        return self.state(load)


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


control = LoadControl()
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

    def do_GET(self):
        if self.path == "/ring":              # doorbell presses and alarm mode (see RingWatch)
            return self._reply(200, ring.status())
        m = re.fullmatch(r"/strips\?after=(-?\d{1,12})", self.path)
        if m:                                 # strip overlay: held open until something happens
            try:
                return self._reply(200, strip_feed.wait(int(m.group(1))))
            except (BrokenPipeError, ConnectionResetError):   # the UI restarted meanwhile
                return None
        load = load_of(self.path)
        if not load:
            return self._reply(404, {"error": "not found"})
        try:
            self._reply(200, control.state(load))
        except Exception as e:
            self._reply(503, {"error": str(e)})

    def do_POST(self):
        if self.path in ("/lock", "/alarm"):   # door lock / Ring Alarm control from the panel UI
            try:
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
                return self._reply(200, lock_command(req) if self.path == "/lock" else alarm_command(req))
            except Exception as e:
                return self._reply(200, {"ok": False, "error": str(e)[:160]})
        if self.path == "/strips":           # the slider service: a physical strip is being used
            try:
                strip_feed.publish(json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0)))
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                return self._reply(400, {"error": str(e)[:160]})
            return self._reply(200, {"ok": True})
        if self.path == "/wake":             # the UI wakes the screen (doorbell pop-up)
            try:                             # same as a touch: one harmless sync event on the touchscreen
                wake_screen()
                return self._reply(200, {"ok": True})
            except OSError as e:
                return self._reply(503, {"error": str(e)})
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
        load = load_of(self.path)
        if not load:
            return self._reply(404, {"error": "not found"})
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
            self._reply(200, control.apply(req, load))
        except Exception as e:
            self._reply(503, {"error": str(e)})

    def log_message(self, fmt, *args):   # quiet; errors are in the replies
        pass


def load_of(path):
    """The wired load a /load request is about: LOAD for plain `/load`, the gangbox numbered
    in `/load?n=<0-99>` (every load of the panel is reached the same way), None for anything else."""
    if path == "/load":
        return LOAD
    m = re.fullmatch(r"/load\?n=([0-9]{1,2})", path)
    return f"gangbox_peripheral_{int(m.group(1))}" if m else None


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


wake_screen = common.wake_screen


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
                            wake_screen()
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
        self.checking = 0                             # codes sent that the alarm has not answered yet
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
        """Raises when no code may be sent now. A code counts from here on, before it is known
        whether it was right: until then it takes one of the MAX_FAILS tries."""
        with self.lock:
            if time.time() < self.lockout_until:
                raise ValueError(f"too many failed attempts; panel disarm paused for {int(self.lockout_until - time.time()) // 60 + 1} min")
            if not self.caps["disarm"]:
                raise ValueError("disarm from the panel is unavailable: " + self.reasons.get("disarm", "not supported") +
                                 ". Use the Ring app or keypad.")
            if self.checking >= max(1, MAX_FAILS - self.fails):
                raise ValueError("still checking the last code; try again in a few seconds")
            self.checking += 1

    def not_sent(self):
        """The code before_disarm let through never reached the alarm."""
        with self.lock:
            self.checking -= 1

    def watch_disarm(self):
        """After a disarm is sent: accepted if the alarm reports disarmed within VERIFY_SECS."""
        def go():
            t0 = time.time()
            while time.time() - t0 < VERIFY_SECS:
                time.sleep(1)
                a = ring.raw_alarm() or {}
                if a.get("state") in DISARMED:
                    with self.lock:
                        self.checking -= 1
                        self.fails, self.last_disarm, self.verified_fw = 0, "accepted", self.firmware
                    try:
                        json.dump({"disarm_verified_firmware": self.firmware}, open(SEC_STATE, "w"))
                    except OSError:
                        pass
                    print("security: disarm accepted", flush=True)
                    self.publish()
                    return
            with self.lock:
                self.checking -= 1
                self.fails += 1
                self.last_disarm = "not_accepted"
                if self.fails >= MAX_FAILS:
                    self.lockout_until = time.time() + LOCKOUT_SECS
            print(f"security: disarm not accepted ({self.fails} in a row)", flush=True)
            self.publish()
        threading.Thread(target=go, daemon=True).start()


health = SecurityHealth()


def lock_command(req):
    """{"id": <schlage peripheral id>, "locked": true|false} -> Brilliant's Schlage integration."""
    pid = str(req.get("id", ""))
    lk = ring.raw_lock(pid)
    access.check_control(lk is not None and access.device_ok(lk.get("name")))
    if not health.caps["lock"]:
        raise ValueError("lock control is unavailable: " + health.reasons.get("lock", "no lock") + ". Use the lock's own app.")
    if not pid or not isinstance(req.get("locked"), bool):
        raise ValueError("need id and locked")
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
            control.set_on(dev, pid, {"current_system_mode": "1", "encrypted_user_code": _encrypt_pin(pin, pub)})
        except Exception:
            health.not_sent()
            raise
        del pin
        print("alarm: disarm requested from the panel", flush=True)
        health.watch_disarm()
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
    mqtt_link.start()


MOTION_FILE = "/run/ha-kiosk-shadow/motion"
# The faceplate reports movement_detected only while one of its three detector switches is "1".
# Brilliant's own logic owns two of them: the screen one follows its "motion turns the display on"
# setting (motion_detection_config_peripheral.trigger_screen) and the light one its light motion
# rules, and it sets each back within seconds of a write. The third makes the faceplate record its
# live motion score and is the one the kiosk can hold on: nothing in Brilliant's logic drives it
# while the stock UI is stopped, and Brilliant clears it only 300 s after the last write.
MOTION_OWNED_BY_BRILLIANT = ("enable_screen_motion_detection", "enable_light_motion_detection")
MOTION_KEEPALIVE = "enable_pir_motion_score"
MOTION_RENEW_SECS = 120
MOTION_RETRY_SECS = 60
# Measured on an i350 only. Until the same has been checked on an i.MX6 panel, that generation is
# left exactly as it was: hardware_peripheral.soc is "1" there (SoC.IMX6 in Brilliant's
# thrift_types.hardware) and "2" on an i350. A panel that does not say what it is counts as one.
MOTION_KEEPALIVE_NOT_ON_SOC = ("", "0", "1")


def motion_keepalive_wanted(faceplate):
    """True on a faceplate with the three detector switches.

    ``faceplate`` is faceplate_peripheral's variables as {name: value}. With both of Brilliant's
    own switches at "0" movement_detected stays "0" whoever walks up, unless the kiosk holds the
    third one on. With one of them on, movement is reported but not how strong it is, and
    MOTION_SHOWS=screensaver_then_kiosk goes by the strength: so it is held on there as well.
    """
    return (all(faceplate.get(name) in ("0", "1") for name in MOTION_OWNED_BY_BRILLIANT)
            and faceplate.get(MOTION_KEEPALIVE) in ("0", "1"))


def motion_keepalive_supported(hardware):
    """True on a panel generation whose detector the kiosk may hold on (see above).

    ``hardware`` is hardware_peripheral's variables as {name: value}.
    """
    return (hardware.get("soc") or "") not in MOTION_KEEPALIVE_NOT_ON_SOC


class MotionDetection:
    """Holds the faceplate's motion score on: for how strong a movement is, and where Brilliant has
    motion detection off also for motion wake and the Motion sensor.

    Only on a faceplate that has it (motion_keepalive_wanted) and only on a panel generation it
    was checked on (motion_keepalive_supported): it writes the motion score switch
    and writes it again every MOTION_RENEW_SECS, well inside the 300 s after which Brilliant
    clears it. Nothing is stored on the panel, so there is nothing to undo: once the bridge stops
    renewing it, Brilliant clears the switch by itself.
    """

    def __init__(self, write, hardware, log=print):
        self.write = write               # write({variable: value}) to faceplate_peripheral
        self.hardware = hardware         # hardware() -> hardware_peripheral's variables
        self.supported = None            # not known until hardware_peripheral has been read
        self.log = log
        self.renew_at = 0.0              # when a switch that is on is due to be written again
        self.retry_at = 0.0              # no write before this, after a refused one
        self.failure = None
        self.wrote_at = None             # when the switch was last written
        self.holding = False             # said so in the log

    def check(self, faceplate, now):
        """Call with every reading of the faceplate. Returns True when it wrote the switch."""
        if not motion_keepalive_wanted(faceplate):
            self.renew_at, self.holding = 0.0, False
            return False
        was_on = faceplate[MOTION_KEEPALIVE] == "1"
        if self.supported is False or (was_on and now < self.renew_at) or now < self.retry_at:
            return False
        try:
            if self.supported is None:   # asked once
                self.supported = motion_keepalive_supported(self.hardware())
                if not self.supported:
                    return False
            self.write({MOTION_KEEPALIVE: "1"})
        except Exception as e:  # noqa: BLE001 - a refused write must not end the motion watcher
            self.retry_at = now + MOTION_RETRY_SECS
            if str(e) != self.failure:   # say it once, not every minute
                self.failure = str(e)
                self.log(f"bridge: could not switch the faceplate's motion detection on: {e}", flush=True)
            return False
        self.failure = None
        self.renew_at = now + MOTION_RENEW_SECS
        if not was_on and self.wrote_at is not None and now - self.wrote_at < MOTION_RETRY_SECS:
            # Written less than a minute ago and "0" again: it does not stay on (Brilliant undoes
            # a write to its own two switches like that). It was set once more just now; after
            # that wait as after a refused write, instead of writing it with every reading.
            self.retry_at = now + MOTION_RETRY_SECS
        self.wrote_at = now
        if not self.holding:             # not for every renewal
            self.holding = True
            self.log(f"bridge: holding the faceplate's motion score on ({MOTION_KEEPALIVE})", flush=True)
        return True


# Readings of the motion score kept in the presence signal: enough for ha-kiosk-display.sh at
# its most (MOTION_STRONG_SECS, 30 at most, and the readings since its last look: 3 of them).
PRESENCE_SCORES = 33


def write_signal(path, text, quiet=False):
    """Replace one of the small files ha-kiosk-display.sh watches, whole or not at all.

    Returns whether it was written. A failure is logged unless ``quiet``.
    """
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(path + ".tmp", path)
    except OSError as e:
        if not quiet:
            print(f"bridge: {os.path.basename(path)} signal: {e}", flush=True)
        return False
    return True


def live_motion_score(faceplate):
    """The faceplate's motion score (0 at rest, about 100 at most) if it is recording one, else None.

    pir_motion_score only follows the sensor while enable_pir_motion_score is "1" (MotionDetection
    holds it on where it may); anywhere else it keeps an old value, which says nothing.
    """
    score = faceplate.get("pir_motion_score") or ""
    if faceplate.get(MOTION_KEEPALIVE) == "1" and score.isascii() and score.isdigit():
        return score
    return None


def presence_line(stamp, held, scores):
    """The presence signal for one reading of a faceplate that reports movement.

    "<stamp> <held> <scores>": a stamp that differs with every reading, the whole seconds for
    which movement has been reported without a break, and the motion scores of that time, newest
    first, one per reading (at most PRESENCE_SCORES); "-" where the faceplate records no score,
    and ha-kiosk-display.sh then goes by the seconds alone.
    """
    if not any(s != "0" for s in scores):   # movement, and nothing but 0: it is not being recorded
        scores = []
    return " ".join([str(stamp), str(int(held)), *(scores or ["-"])])


# How much movement counts: the faceplate reports it from the first of these motion scores on and
# until it is below the second (0-12 is a room with nobody in it). MOTION_WAKE_SCORE sets the first.
# Brilliant calibrates them for each panel (25 and 14 on most, 45 and 18 and also 22 and 22 seen),
# so the panel's own two are kept in WAKE_SCORE_KEPT and given back. Tried on both generations:
# movement_detected followed a change, and nothing undid it.
WAKE_SCORE, END_SCORE = "pir_motion_detection_high_threshold", "pir_motion_detection_low_threshold"
WAKE_SCORE_LEAST, WAKE_SCORE_MOST = 15, 60
WAKE_SCORE_LOOK_SECS = 2
WAKE_SCORE_KEPT = "/var/lib/ha-kiosk/motion-level"


def wake_score(env):
    """MOTION_WAKE_SCORE in ``env`` as a whole number in its range, or None: the panel's own."""
    text = env.get("MOTION_WAKE_SCORE", "")
    if not (text.isascii() and text.isdigit() and len(text) <= 5):
        return None
    return min(WAKE_SCORE_MOST, max(WAKE_SCORE_LEAST, int(text)))


def own_scores():
    """The panel's own two thresholds as {variable: value}, while the kiosk has set others."""
    try:
        with open(WAKE_SCORE_KEPT, encoding="utf-8") as f:
            high, low = f.read().split()
        return {WAKE_SCORE: str(int(high)), END_SCORE: str(int(low))}
    except (OSError, ValueError):
        return None


def forget_own_scores():
    try:
        os.remove(WAKE_SCORE_KEPT)
    except OSError:
        pass


class WakeScore:
    """Keeps the faceplate's motion threshold at MOTION_WAKE_SCORE, while that is set.

    The settings are read again every WAKE_SCORE_LOOK_SECS, so that a change in Home Assistant
    can be tried at once, without a restart (which would light the screen first).
    """

    def __init__(self, write, settings, log=print):
        self.write = write               # write({variable: value}) to faceplate_peripheral
        self.settings = settings         # settings() -> {name: value}
        self.log = log
        self.look_at = 0.0
        self.wrote = None                # what was last written
        self.failure = None

    def check(self, faceplate, now):
        """Call with every reading of the faceplate. Returns True when it wrote the thresholds."""
        if now < self.look_at:
            return False
        self.look_at = now + WAKE_SCORE_LOOK_SECS
        if not all((faceplate.get(name) or "").isdigit() for name in (WAKE_SCORE, END_SCORE)):
            return False
        score, own = wake_score(self.settings()), own_scores()
        if score is None:
            if own is None:
                return False
            want = own                   # the setting is gone
        else:
            if own is None:
                own = {name: faceplate[name] for name in (WAKE_SCORE, END_SCORE)}
                if not write_signal(WAKE_SCORE_KEPT, f"{own[WAKE_SCORE]} {own[END_SCORE]}"):
                    self.look_at = now + MOTION_RETRY_SECS
                    return False         # nothing is changed that could not be given back
            # A movement may not end at a higher score than it begins with.
            want = {WAKE_SCORE: str(score), END_SCORE: str(min(score, int(own[END_SCORE])))}
        if all(faceplate[name] == value for name, value in want.items()):
            if score is None:
                forget_own_scores()
            return False
        if want == self.wrote:           # it did not stay: not again with every look
            self.look_at = now + MOTION_RETRY_SECS
        try:
            self.write(want)
        except Exception as e:  # noqa: BLE001 - a refused write must not end the motion watcher
            self.look_at = now + MOTION_RETRY_SECS
            if str(e) != self.failure:
                self.failure = str(e)
                self.log(f"bridge: could not set how much movement counts: {e}", flush=True)
            return False
        self.failure = None
        if want != self.wrote:
            self.log(f"bridge: movement counts from a score of {want[WAKE_SCORE]}", flush=True)
        self.wrote = want
        return True


def stop(*_):
    """SIGTERM: the kiosk is being restarted, turned off or removed. The panel's own thresholds go
    back, on a connection of its own (the other may be in use). The next start sets them again."""
    try:
        own = own_scores()
        if own is not None:
            bus = Bus(name="ha_kiosk_stop")
            bus.s.settimeout(2)
            bus.set("faceplate_peripheral", own)
            forget_own_scores()
    except Exception as e:  # noqa: BLE001 - the bus may be stopping too: then at the next start
        print(f"bridge: could not give the motion threshold back: {e}", flush=True)
    os._exit(0)


DISPLAY_DIR = "/run/ha-kiosk-display"
PROC = "/proc"
NUDGE_TRIES, NUDGE_RETRY_SECS = 15, 0.04
# How often the faceplate is read while nothing moves: seldom while the bus says itself when a
# movement begins (movement_notices), else as often as the faceplate service asks the sensor.
MOTION_LOOK_SECS = 0.5
MOTION_TOLD_LOOK_SECS = 2
MOTION_TOLD_RETRY_SECS = 30
MOVED = threading.Event()        # a movement has begun: read the faceplate now
told = threading.Event()         # the bus is telling


def movement_notices():
    """Sets MOVED the moment the bus says that a movement has begun. watch_motion does the rest,
    and goes on by itself, reading more often, whenever this has no connection."""
    said = None
    while True:
        bus = None
        try:
            bus = Bus(name="ha_kiosk_motion")
            changes = bus.changes("faceplate_peripheral")
            told.set()
            for change in changes:
                said = None
                if change.get("movement_detected") == "1":
                    MOVED.set()
        except Exception as e:  # noqa: BLE001 - whatever it is, watch_motion reads for itself meanwhile
            if str(e) != said:
                said = str(e)
                print(f"bridge: no word of movement from the bus, asking for it: {e}", flush=True)
        told.clear()
        try:
            bus and bus.close()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(MOTION_TOLD_RETRY_SECS)


def screen_idle():
    """True unless the kiosk UI is up."""
    try:
        with open(os.path.join(DISPLAY_DIR, "state"), encoding="utf-8") as f:
            return f.read().strip() != "awake"
    except OSError:
        return False


def nudge_display():
    """Let ha-kiosk-display.sh look at MOTION_FILE now, not when its wait of a second or two is over.

    It waits in `timeout <secs> dd` for a touch (touched_within) and leaves the number of that
    process in "waiting". SIGALRM is what timeout gets when the time is up, so to the script this
    is a wait that ran out. Only while the screen is idle: with the kiosk UI up those waits count
    how long it has gone unused. If this fails, the screen lights when the wait is over.
    """
    for _ in range(NUDGE_TRIES):
        if not screen_idle():
            return
        try:
            with open(os.path.join(DISPLAY_DIR, "waiting"), encoding="utf-8") as f:
                pid = int(f.read())
            with open(os.path.join(PROC, str(pid), "comm"), encoding="utf-8") as f:
                if f.read().strip() == "timeout":    # not whatever has that number by now
                    os.kill(pid, signal.SIGALRM)
                    return
        except (OSError, ValueError):
            pass
        # Between two waits: it may have looked at MOTION_FILE just before that was written.
        time.sleep(NUDGE_RETRY_SECS)


def watch_motion():
    """Wake the screen when the faceplate's motion detector fires (issue #28).

    ha-kiosk-display.sh wakes when MOTION_FILE changes. This runs in the bridge, which every panel
    runs, so motion wake works whatever KIOSK_MQTT is set to (off, kiosk mode alongside
    brilliant-mqtt, or full) and whether or not the panel has a switchable load. It bumps the file on
    the start of motion only; MOTION_WAKE decides in ha-kiosk-display.sh whether to act on it.
    Next to it, "presence" is rewritten with every reading that reports movement (presence_line),
    for IDLE_BRIGHTNESS and MOTION_SHOWS: they have to know that someone is still moving, and
    how strongly.
    It also holds the faceplate's motion score on (MotionDetection) and sets how much movement
    counts (WakeScore).
    """
    seen = False
    since = 0.0                          # when this unbroken run of movement began (monotonic)
    scores = []                          # its motion scores, newest first (presence_line)
    presence_failed = False              # said so in the log; not again with every reading
    detection = MotionDetection(lambda values: control.set("faceplate_peripheral", values),
                                lambda: control.variables("hardware_peripheral"))
    threshold = WakeScore(lambda values: control.set("faceplate_peripheral", values), common.read_settings)
    while True:
        try:
            faceplate = control.variables("faceplate_peripheral")
            moved = faceplate.get("movement_detected") == "1"
            # The monotonic clock: a wall clock set back (time sync) would put off the renewal,
            # or the retry after a refused write, by as much as it was set back.
            detection.check(faceplate, time.monotonic())
            threshold.check(faceplate, time.monotonic())
        except Exception as e:  # noqa: BLE001 - a bus hiccup must not end the watcher
            print(f"bridge: faceplate motion: {e}", flush=True)
            moved = False
            time.sleep(5)
        started = moved and not seen
        if started:
            since, scores = time.monotonic(), []
            write_signal(MOTION_FILE, str(int(time.time() * 1000)))
        if moved:
            try:
                now = time.monotonic()
                score = live_motion_score(faceplate)
                scores = [score, *scores][:PRESENCE_SCORES] if score is not None else []
                presence_failed = not write_signal(
                    os.path.join(os.path.dirname(MOTION_FILE), "presence"),
                    presence_line(int(now * 1000), now - since, scores), quiet=presence_failed)
            except Exception as e:  # noqa: BLE001 - an odd reading must not end motion wake
                scores = []
                print(f"bridge: presence signal: {e}", flush=True)
        if started:                      # both signals are there to be read
            nudge_display()
        seen = moved
        # Once a second while it moves (MOTION_STRONG_SECS counts those readings).
        if moved:
            time.sleep(1)
        elif MOVED.wait(MOTION_TOLD_LOOK_SECS if told.is_set() else MOTION_LOOK_SECS):
            MOVED.clear()


# ---------- night from a Home Assistant entity (NIGHT_SOURCE=entity) ----------
NIGHT_FILE = "/run/ha-kiosk-shadow/night"
# ha-kiosk-display.sh stops believing the file after 120 s (NIGHT_ENTITY_STALE): a few polls
# may fail before it goes back to the clock.
NIGHT_POLL_SECS = 15
TOKEN_FILE = "/etc/ha-kiosk/token"


def night_entity_wanted(env):
    """The entity whose state says that it is night, or "" when the clock does.

    ``env`` is the panel's settings. Only with NIGHT_SOURCE=entity and a NIGHT_ENTITY that is one
    entity id (common.NIGHT_ENTITY_ID); anything else leaves the display service on its clock.
    The value is taken as it stands, as ha-kiosk-display.sh compares it with the entity in
    NIGHT_FILE: a space inside the quotes makes it no entity id here either.
    """
    entity = env.get("NIGHT_ENTITY", "")
    if env.get("NIGHT_SOURCE", "clock") == "entity" and common.night_entity_id(entity):
        return entity
    return ""


def night_word(state):
    """A Home Assistant state as the display service takes it: "on" is night, "off" is day.

    Everything else is "unknown", on which the display service goes by its clock: unavailable,
    unknown, and any state of an entity that is not an on/off one (home, a number, a time).
    """
    return state if state in ("on", "off") else "unknown"


def night_line(stamp, word, entity):
    """The night signal: "<epoch seconds> <on|off|unknown> <entity id>"."""
    return f"{int(stamp)} {word} {entity}"


def ha_state(ha_url, token, entity):
    """The state of one entity, asked of Home Assistant's REST API. Raises when it cannot be had
    (no HA_URL, Home Assistant not reachable, the token refused, no such entity)."""
    base = re.match(r"(https?://[^/\s]+)", ha_url or "")
    if not base:
        raise ValueError("no HA_URL")
    req = urllib.request.Request(f"{base.group(1)}/api/states/{entity}",
                                 headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return str(json.load(r)["state"])


def watch_night():
    """Tell ha-kiosk-display.sh whether NIGHT_ENTITY says that it is night (NIGHT_SOURCE=entity).

    Every NIGHT_POLL_SECS the entity is asked of Home Assistant and NIGHT_FILE is rewritten
    (night_line). The settings and the token are read again each time, so a change made in Home
    Assistant needs no restart of the bridge. When Home Assistant cannot be asked nothing is
    written: the display service then finds the file too old and goes by its clock. Runs in the
    bridge, like watch_motion, so it does not depend on the UI process or on MQTT. The MQTT
    service reads the same file for its "Night decided by" sensor.
    """
    said = None
    failed = False                       # NIGHT_FILE could not be written; said once, not every poll
    while True:
        note = None
        try:
            env = read_kiosk_env()
            entity = night_entity_wanted(env)
            if entity:
                with open(TOKEN_FILE, encoding="utf-8") as f:
                    token = f.read().strip()
                word = night_word(ha_state(env.get("HA_URL", ""), token, entity))
                failed = not write_signal(NIGHT_FILE, night_line(time.time(), word, entity), quiet=failed)
                if not failed:           # else write_signal has said why, and the clock decides
                    note = f"bridge: night follows {entity}: {word}"
            else:
                failed = False
        except Exception as e:  # noqa: BLE001 - Home Assistant being away must not end the watcher
            note = f"bridge: night entity: {e} (the display goes by its clock)"
        if note and note != said:        # changes only, not every poll
            print(note, flush=True)
        said = note
        time.sleep(NIGHT_POLL_SECS)


def start_photo_sync():
    """Mirror screensaver photos from Home Assistant's media library (PHOTO_SYNC_MINS, default on)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("ha_kiosk_photos", "/etc/ha-kiosk/ha-kiosk-photos.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    env = common.read_settings()
    if env.get("PHOTO_SYNC_MINS", "30") in ("0", "off"):
        print("bridge: HA photo sync off", flush=True)
        return
    mod.PhotoSync(env, common.read_settings).start()


def main():
    global access
    access = SecurityAccess()
    print(f"bridge: security access {access.mode}"
          + (f" (devices: {', '.join(sorted(access.devices))})" if access.devices else ""), flush=True)
    for i in range(30):                  # the bus may still be starting at boot
        try:
            if not control.has_load():   # e.g. the load is set to always-on (smart bulb)
                print(f"bridge: no switchable {LOAD} on this panel: local load control off", flush=True)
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
    signal.signal(signal.SIGTERM, stop)
    threading.Thread(target=movement_notices, daemon=True).start()
    threading.Thread(target=watch_motion, daemon=True).start()
    threading.Thread(target=watch_night, daemon=True).start()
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
