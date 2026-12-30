"""MQTT side of ha-kiosk-bridge: publishes this panel to Home Assistant with MQTT discovery.

Enabled when MQTT_HOST is set in kiosk.env. One HA device per panel ("<room> Brilliant panel"):

  light   Wired load                on/off + brightness, controlled over the Brilliant bus; one per
                                    switchable gangbox_peripheral_N (none for an always-on load)
  sensor  Load power / temperature  per gangbox_peripheral_N (the dimmer)
  sensor  Dim levels, dimming edge, calibration   per load (diagnostic, disabled by default)
  sensor  Faceplate / CPU temp, firmware, uptime  diagnostics
  binary  HomeKit paired / enabled  diagnostics
  sensor  Shelly BLE sensors        count + decoded readings as attributes (Brilliant's own scan)
  binary  Motion                    the faceplate's motion detector (movement_detected), day and night
  sensor  Display state             awake / photos / dim / asleep, plus backlight and room light level
  switch  Screensaver, Night mode, Motion wake, Smart dimming   (runtime overrides)
  number  Day brightness            backlight level when awake (1-15)
  button  Wake screen
  event   Gesture                   every multi-finger gesture, for automations
  sensor  Privacy                   open / mic_locked / camera_locked / mic_and_camera_locked
                                    (ALLOW_MIC / ALLOW_CAMERA, plus PANEL_GROUP; diagnostic)

Runtime overrides are written to /var/lib/ha-kiosk/overrides.env (read after kiosk.env) and the
display service is restarted to apply them.

Apart from switching and dimming those loads, everything here only reads Brilliant's bus: no
calibration, HomeKit or BLE variable is ever written.
"""
import json
import os
import re
import subprocess
import threading
import time

import paho.mqtt.client as mqtt


def _load_common():
    """ha-kiosk-common.py (shared env parsing, discovery topic record), installed flat next to this file."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "ha_kiosk_common", os.path.join(os.path.dirname(os.path.abspath(__file__)), "ha-kiosk-common.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


STATE_DIR = "/run/ha-kiosk-display"
SHADOW = "/run/ha-kiosk-shadow"
OVERRIDES = "/var/lib/ha-kiosk/overrides.env"
# "Text size" select: TEXT_SCALE values offered in HA (the UI accepts any 0.8 to 1.6).
TEXT_SCALES = ["1.0", "1.15", "1.25", "1.5"]
# "Tab names" select: auto hides tab names (icons only) at TEXT_SCALE 1.25 and up.
TAB_LABELS = ["auto", "on", "off"]


def text_scale_option(raw):
    """The select option nearest a TEXT_SCALE value (1.0 when unset or not a number)."""
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return "1.0"
    return min(TEXT_SCALES, key=lambda o: abs(float(o) - v))
BL = "/sys/class/backlight/backlight_lcd"


def backlight_level(raw, maximum):
    """The Backlight sensor's value, on the settings' 0-15 scale. On an i.MX6 that is the raw value."""
    if maximum == common.LEVEL_MAX or not raw.isdigit():
        return raw
    return str(common.raw_to_level(raw, maximum))



GESTURES = ["2_tap", "3_tap"] + [f"{n}_swipe_{d}" for n in (2, 3) for d in ("left", "right", "up", "down")]


CALIBRATION = {"0": "idle", "1": "running", "2": "success"}   # MinDimlevelCalibrationStatus


def gb_suffix(n):
    """Entity key suffix and name label for gangbox_peripheral_<n> (0 keeps the original ids)."""
    return ("", "") if n == 0 else (f"_{n}", f" {n + 1}")


def deciwatts_to_w(value):
    """gangbox `power` is deciwatts (0.1 W); publish watts. Pass blanks/garbage through."""
    try:
        return str(round(int(value) / 10.0, 1))
    except (TypeError, ValueError):
        return value


def decode_shelly(value):
    """ble_peripheral.shelly_sensor_readings (base64 Thrift) -> {mac: {...}}, or None if undecodable."""
    if not value:
        return {}
    try:
        import lib.serialization as S              # Brilliant's libs (path set up by brilliant_bus)
        from thrift_types.shelly import ttypes as SH
        r = S.deserialize(SH.ShellySensorReadings, value)
        out = {}
        for mac, s in (r.readings_by_mac or {}).items():
            out[mac] = {"motion": s.movement_detected, "contact_open": s.contact_open,
                        "battery": s.battery, "encrypted": s.is_encrypted, "rssi": s.rssi,
                        "last_heard": (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(s.last_heard_ms / 1000))
                                       if s.last_heard_ms else None)}
        return out
    except Exception as e:
        print(f"mqtt: shelly decode: {e}", flush=True)
        return None


def read(path, default=""):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return default


def motion_window(moved, now, until, clear_secs):
    """New motion-clear deadline and whether the faceplate sees motion right now.

    ``moved`` is the faceplate ``movement_detected`` value ("1" when the PIR sees someone). While
    it is "1" the Motion sensor stays on until ``clear_secs`` after the last detection. Returns
    ``(until, detected)``. This is the real motion signal; inferring it from Brilliant's screen
    turning on (its pre-kiosk behaviour) almost never fires once the kiosk owns the backlight.
    """
    if str(moved) == "1":
        return now + clear_secs, True
    return until, False


# Settings are read by the rules of ha-kiosk-setup's parse_env, shared with every other reader.
common = _load_common()
BAD_VALUE, MAX_VALUE_LEN = common.BAD_VALUE, common.MAX_VALUE_LEN
parse_env, read_env = common.parse_env, common.read_env
# Retained discovery configs this panel published, so ha-kiosk-setup can withdraw them (see below).
topics = common.DiscoveryTopics()


def discovery_payload(state, host, device_id, room):
    """The retained ``<base>/discovery`` JSON the HA integration is discovered from.

    ``kiosk_state`` stays the bare word other integrations read; this one adds what the
    integration needs to prefill its form (the panel's address) and to recognise a panel it
    already has (the Brilliant device id). ``host`` is left out when it is not known.
    """
    data = {"state": state, "device_id": device_id, "room": room or None}
    if host:
        data["host"] = host
    return json.dumps(data, sort_keys=True)


def lan_ip(sock, mqtt_host):
    """The panel's LAN IPv4: the local address of the MQTT socket, else the route to the broker."""
    import socket
    try:
        ip = sock.getsockname()[0]
        if ip and ":" not in ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect((mqtt_host, 9))           # UDP: nothing is sent, it only picks a route
            ip = probe.getsockname()[0]
        return ip if ip and not ip.startswith("127.") else None
    except OSError:
        return None


class KioskMqtt:
    def __init__(self, env, control, bus_info):
        self.env, self.control = env, control
        self.dev_id = bus_info["device_id"]
        self.room_name = bus_info.get("room") or None   # None when Brilliant has no name for it
        self.room = self.room_name or "Brilliant"
        self.node = "brilliant_" + self.dev_id[:12]
        self.base = f"{env.get('MQTT_BASE', 'brilliant_kiosk')}/{self.node}"
        self.disc = env.get("MQTT_DISCOVERY_PREFIX", "homeassistant")
        self.last = {}
        self.motion_until = 0.0
        self.peripherals = set()
        self.gangboxes = [0]
        self.extra = {}                 # the other gangs' loads, see _sync_load
        self.next_diag = 0.0
        # KIOSK_MQTT=kiosk: another integration (e.g. brilliant-mqtt) publishes the panel itself
        # (wired load, power, motion, diagnostics); we publish only what the kiosk owns and join
        # that integration's HA device through MQTT_DEVICE_ID.
        self.kiosk_only = str(env.get("KIOSK_MQTT", "1")).strip().lower() == "kiosk"
        self.device_id = str(env.get("MQTT_DEVICE_ID", "")).strip()
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{self.node}_kiosk")
        if env.get("MQTT_USER"):
            c.username_pw_set(env["MQTT_USER"], env.get("MQTT_PASSWORD", ""))
        c.will_set(f"{self.base}/availability", "offline", retain=True)
        c.on_connect = self._on_connect
        c.on_message = self._on_message
        c.reconnect_delay_set(2, 60)
        self.c = c

    # ---------- discovery ----------
    def _device(self):
        if self.device_id:              # join the other integration's device; identifiers only
            return {"identifiers": [self.device_id]}
        return {"identifiers": [self.node], "name": f"{self.room} Brilliant panel",
                "manufacturer": "Brilliant", "model": "Brilliant Control (HA kiosk)"}

    def _cfg(self, component, key, extra):
        payload = {"unique_id": f"{self.node}_{key}", "object_id": f"{self.node}_{key}",
                   "availability_topic": f"{self.base}/availability", "device": self._device()}
        payload.update(extra)
        topic = f"{self.disc}/{component}/{self.node}/{key}/config"
        topics.add(topic)               # recorded first: ha-kiosk-setup withdraws it on uninstall
        self.c.publish(topic, json.dumps(payload), retain=True)

    # Entities another integration owns in KIOSK_MQTT=kiosk mode (component, key prefix).
    PANEL_OWNED = (("light", "load"), ("sensor", "load_power"), ("sensor", "load_temperature"),
                   ("sensor", "faceplate_temperature"), ("sensor", "cpu_temperature"),
                   ("sensor", "firmware_version"), ("sensor", "boot_time"), ("sensor", "min_dim_level"),
                   ("sensor", "max_dim_level"), ("sensor", "dimming_edge"), ("sensor", "dim_calibration"),
                   ("binary_sensor", "homekit_paired"), ("binary_sensor", "homekit_enabled"),
                   ("sensor", "shelly_ble"), ("binary_sensor", "motion"))

    def _withdraw_panel_owned(self):
        """Remove our retained discovery for panel entities (switching from full to kiosk mode)."""
        owned = self.PANEL_OWNED + tuple(("light", self._load_key(n)) for n in self._other_gangs())
        for comp, key in owned:
            for n in self.gangboxes or [0]:
                k = key + (gb_suffix(n)[0] if key in ("load_power", "load_temperature", "min_dim_level",
                                                      "max_dim_level", "dimming_edge", "dim_calibration") else "")
                topic = f"{self.disc}/{comp}/{self.node}/{k}/config"
                self.c.publish(topic, "", retain=True)
                topics.discard(topic)   # the other integration owns it now: never withdraw it again

    load_switchable = True   # False when the bridge's load peripheral has no `on` variable
    load_has_level = True    # False for an on/off load: no `intensity` variable (#31)
    load_read = False        # nothing is offered for the load before its variables were read once
    load_missed = frozenset()   # what the last look found gone (see _look_for_loads)

    @staticmethod
    def _main_gang():
        """The gang of the bridge's own load (BRIDGE_LOAD), or None if that isn't a gangbox."""
        m = re.fullmatch(r"gangbox_peripheral_(\d+)", os.environ.get("BRIDGE_LOAD", "gangbox_peripheral_0"))
        return int(m.group(1)) if m else None

    def _other_gangs(self):
        main = self._main_gang()
        return [n for n in self.gangboxes if n != main]

    @staticmethod
    def _load_key(n):
        """Entity key of another gang's load. The bridge's own load is plain "load"."""
        return f"load_{n}"

    def _light(self, key, name, has_level):
        level = {"brightness": True, "brightness_scale": 100} if has_level else {}
        self._cfg("light", key, {"name": name, "schema": "json", **level,
                                 "state_topic": f"{self.base}/{key}/state",
                                 "command_topic": f"{self.base}/{key}/set"})

    def _withdraw_light(self, key):
        topic = f"{self.disc}/light/{self.node}/{key}/config"
        self.c.publish(topic, "", retain=True)
        topics.discard(topic)

    def _sync_load(self, n, v):
        """Offer HA a light for gang n's load, or withdraw it when the load can't be switched
        (always-on: HA must never cut a smart bulb's power). self.extra remembers what was offered:
        True = dimmer, False = on/off, None = no light. Only a change publishes anything, so a load
        that is reconfigured in Brilliant's app, or was unreadable at first, is put right here."""
        if not v:                       # nothing at all: Brilliant is still starting it
            return
        kind = "intensity" in v if "on" in v else None
        if n in self.extra and self.extra[n] == kind:
            return
        key = self._load_key(n)
        if kind is None:
            self._withdraw_light(key)
        else:
            self._light(key, f"Wired light {n + 1}", kind)
        self.extra[n] = kind
        self.last.pop(f"{key}/state", None)

    def _sync_other_loads(self):
        self.extra = {}                 # publish them all again (HA may have restarted)
        for n in self._other_gangs():
            try:
                self._sync_load(n, self.control.variables(f"gangbox_peripheral_{n}"))
            except Exception as e:      # tried again by the next poll
                print(f"mqtt: gangbox_peripheral_{n}: {e}", flush=True)
        if not self.peripherals:
            return
        # Gangs that are gone: Brilliant can drop the peripheral of a load set to always-on.
        there = {self._load_key(n) for n in self._other_gangs()}
        mine = re.compile(re.escape(f"{self.disc}/light/{self.node}/") + r"(load_\d+)/config")
        for m in map(mine.fullmatch, common.read_topics(topics.path)):
            if m and m.group(1) not in there:
                self._withdraw_light(m.group(1))

    def has_load(self):
        """The bridge's load is a normal dimmer or switch. Brilliant runs an always-on (smart
        bulb) load either without the peripheral or as the same peripheral with no `on`."""
        load = os.environ.get("BRIDGE_LOAD", "gangbox_peripheral_0")
        return not self.peripherals or (load in self.peripherals and self.load_switchable)

    def _read_peripherals(self):
        try:
            self.peripherals = set(self.control.peripherals())
            load = os.environ.get("BRIDGE_LOAD", "gangbox_peripheral_0")
            if load in self.peripherals:
                v = self.control.variables(load)
                if v or not self.load_read:     # none at all: Brilliant is still starting it
                    self.load_switchable, self.load_has_level = "on" in v, "intensity" in v
                self.load_read = self.load_read or bool(v)
        except Exception as e:
            print(f"mqtt: peripheral list: {e}", flush=True)

    def publish_discovery(self, look=True):
        b = self.base
        if look:
            self._read_peripherals()
        if self.kiosk_only:
            self.gangboxes = sorted((int(p.rsplit("_", 1)[1]) for p in self.peripherals
                                     if re.fullmatch(r"gangbox_peripheral_\d+", p)), key=int) or [0]
            self._withdraw_panel_owned()
            self._publish_kiosk_entities()
            return
        if self.has_load():
            self._light("load", "Wired light", self.load_has_level)
        else:   # always-on (smart bulb) load: never offer HA a switch that cuts the bulb's power
            self._withdraw_light("load")
        self.gangboxes = sorted((int(p.rsplit("_", 1)[1]) for p in self.peripherals
                                 if re.fullmatch(r"gangbox_peripheral_\d+", p)), key=int) or [0]
        self._sync_other_loads()
        sensors = []
        for n in self.gangboxes:
            sfx, lbl = gb_suffix(n)
            # `power` is reported in deciwatts (0.1 W): a 24 W (6x4 W LED) load read 134 at ~60%
            # dim and 172 higher, i.e. 13.4 W / 17.2 W. We divide by 10 and publish watts.
            # Brilliant only pushes changes above a threshold, so this updates coarsely.
            sensors += [(f"load_power{sfx}", f"Load{lbl} power", "W", "power", None),
                        (f"load_temperature{sfx}", f"Gangbox{lbl} temperature", "°C", "temperature",
                         "diagnostic")]
        sensors += [("faceplate_temperature", "Faceplate temperature", "°C", "temperature", "diagnostic"),
                    ("cpu_temperature", "CPU temperature", "°C", "temperature", "diagnostic")]
        for key, name, unit, dc, cat in sensors:
            extra = {"name": name, "state_topic": f"{b}/{key}", "unit_of_measurement": unit,
                     "device_class": dc, "state_class": "measurement"}
            if cat:
                extra["entity_category"] = cat
            self._cfg("sensor", key, extra)
        # Read-only diagnostics (polled every DIAG_SECS)
        self._cfg("sensor", "firmware_version", {"name": "Brilliant firmware", "icon": "mdi:chip",
                                                 "state_topic": f"{b}/firmware_version",
                                                 "entity_category": "diagnostic"})
        self._cfg("sensor", "boot_time", {"name": "Last boot", "device_class": "timestamp",
                                          "state_topic": f"{b}/boot_time", "entity_category": "diagnostic"})
        for n in self.gangboxes:   # dimming calibration, read-only, hidden until enabled in HA
            sfx, lbl = gb_suffix(n)
            for key, name, icon in ((f"min_dim_level{sfx}", f"Load{lbl} minimum dim level", "mdi:brightness-4"),
                                    (f"max_dim_level{sfx}", f"Load{lbl} maximum dim level", "mdi:brightness-7"),
                                    (f"dimming_edge{sfx}", f"Load{lbl} dimming edge", "mdi:sine-wave"),
                                    (f"dim_calibration{sfx}", f"Load{lbl} dim calibration", "mdi:tune")):
                self._cfg("sensor", key, {"name": name, "icon": icon, "state_topic": f"{b}/{key}",
                                          "entity_category": "diagnostic", "enabled_by_default": False})
        if "homekit_peripheral" in self.peripherals:
            for key, name in (("homekit_paired", "HomeKit paired"), ("homekit_enabled", "HomeKit enabled")):
                self._cfg("binary_sensor", key, {"name": name, "icon": "mdi:apple",
                                                 "state_topic": f"{b}/{key}", "entity_category": "diagnostic"})
        if "ble_peripheral" in self.peripherals:
            self._cfg("sensor", "shelly_ble", {"name": "Shelly BLE sensors", "icon": "mdi:bluetooth",
                                               "state_topic": f"{b}/shelly_ble", "state_class": "measurement",
                                               "json_attributes_topic": f"{b}/shelly_ble/attributes",
                                               "entity_category": "diagnostic"})
        self._cfg("binary_sensor", "motion", {"name": "Motion", "device_class": "motion",
                                              "state_topic": f"{b}/motion"})
        self._publish_kiosk_entities()

    def _publish_kiosk_entities(self):
        """What the kiosk itself owns: display, gestures, screensaver/night settings, privacy."""
        b = self.base
        self._cfg("sensor", "display_state", {"name": "Display", "state_topic": f"{b}/display_state",
                                              "icon": "mdi:tablet-dashboard"})
        self._cfg("sensor", "backlight", {"name": "Backlight", "state_topic": f"{b}/backlight",
                                          "icon": "mdi:brightness-6", "entity_category": "diagnostic"})
        self._cfg("sensor", "room_light", {"name": "Room light level", "state_topic": f"{b}/room_light",
                                           "unit_of_measurement": "%", "icon": "mdi:theme-light-dark"})
        for key, name, icon in (("screensaver", "Screensaver", "mdi:image-multiple"),
                                ("night_mode", "Night mode", "mdi:weather-night"),
                                ("motion_wake", "Motion wake", "mdi:motion-sensor"),
                                ("motion_ends_screensaver", "Motion ends screensaver", "mdi:image-off-outline"),
                                ("smart_dim", "Smart dimming", "mdi:brightness-auto")):
            self._cfg("switch", key, {"name": name, "icon": icon, "state_topic": f"{b}/{key}",
                                      "command_topic": f"{b}/{key}/set", "entity_category": "config"})
        if common.backlight_max(BL) > common.LEVEL_MAX:     # an i350: only there it makes a difference
            self._cfg("switch", "camera_wifi_first", {
                "name": "Prioritize Wi-Fi during live video", "icon": "mdi:wifi-arrow-up",
                "state_topic": f"{b}/camera_wifi_first", "command_topic": f"{b}/camera_wifi_first/set",
                "entity_category": "config"})
        self._cfg("number", "day_level", {"name": "Day brightness", "icon": "mdi:brightness-7",
                                          "min": 1, "max": 15, "step": 1, "mode": "slider",
                                          "state_topic": f"{b}/day_level",
                                          "command_topic": f"{b}/day_level/set", "entity_category": "config"})
        self._cfg("select", "text_scale", {"name": "Text size", "icon": "mdi:format-size",
                                           "options": TEXT_SCALES,
                                           "state_topic": f"{b}/text_scale",
                                           "command_topic": f"{b}/text_scale/set", "entity_category": "config"})
        self._cfg("select", "tab_labels", {"name": "Tab names", "icon": "mdi:tab",
                                           "options": TAB_LABELS,
                                           "state_topic": f"{b}/tab_labels",
                                           "command_topic": f"{b}/tab_labels/set", "entity_category": "config"})
        self._cfg("button", "wake", {"name": "Wake screen", "icon": "mdi:gesture-tap",
                                     "command_topic": f"{b}/wake/press"})
        self._cfg("event", "gesture", {"name": "Gesture", "state_topic": f"{b}/gesture",
                                       "event_types": GESTURES, "icon": "mdi:gesture"})
        self._cfg("sensor", "privacy", {"name": "Privacy", "icon": "mdi:shield-lock",
                                        "entity_category": "diagnostic", "device_class": "enum",
                                        "options": ["open", "mic_locked", "camera_locked",
                                                    "mic_and_camera_locked"],
                                        "state_topic": f"{b}/privacy",
                                        "json_attributes_topic": f"{b}/privacy/attributes"})
        self.last = {}   # force a full state publish
        self.next_diag = 0.0
        self.publish_privacy()

    def publish_privacy(self):
        """Mic / camera locks (ALLOW_MIC / ALLOW_CAMERA = 0, deny wins at install) and the group."""
        mic, cam = (common.denied(self.env.get(k)) for k in ("ALLOW_MIC", "ALLOW_CAMERA"))
        state = ("mic_and_camera_locked" if mic and cam else "mic_locked" if mic
                 else "camera_locked" if cam else "open")
        self._pub("privacy", state)
        self._pub("privacy/attributes", json.dumps({
            "mic": "locked" if mic else "allowed", "camera": "locked" if cam else "allowed",
            "group": str(self.env.get("PANEL_GROUP", "")).strip()}, sort_keys=True))

    # ---------- connection ----------
    def start(self):
        self.c.connect_async(self.env["MQTT_HOST"], int(self.env.get("MQTT_PORT", "1883")), keepalive=30)
        self.c.loop_start()
        threading.Thread(target=self._poll_loop, daemon=True).start()

    def _on_connect(self, client, userdata, flags, reason, props=None):
        if reason.is_failure:
            print(f"mqtt: connect failed: {reason}", flush=True)
            return
        print(f"mqtt: connected to {self.env['MQTT_HOST']} as {self.node} ({self.room})", flush=True)
        client.subscribe(f"{self.base}/+/set")
        client.subscribe(f"{self.base}/wake/press")
        client.subscribe(f"{self.disc}/status")         # HA restarted -> resend discovery
        self.publish_discovery()
        client.publish(f"{self.base}/availability", "online", retain=True)
        client.publish(f"{self.base}/kiosk_state", "active", retain=True)   # for other integrations
        try:                                # richer form of it, for the HA integration's discovery
            host = lan_ip(client.socket(), self.env["MQTT_HOST"])
            client.publish(f"{self.base}/discovery",
                           discovery_payload("active", host, self.dev_id, self.room_name),
                           retain=True)
        except Exception as e:
            print(f"mqtt: discovery not published: {e}", flush=True)
        try:                                # so ha-kiosk-setup can report disable/uninstall here
            with open("/var/lib/ha-kiosk/mqtt_base", "w", encoding="utf-8") as f:
                f.write(self.base)
        except OSError:
            pass

    def _on_message(self, client, userdata, msg):
        topic, payload = msg.topic, msg.payload.decode(errors="replace").strip()
        if msg.retain and topic.startswith((f"{self.base}/load", f"{self.base}/wake/")):
            return      # a retained command is an old one, replayed at every reconnect
        try:
            if topic == f"{self.disc}/status":
                if payload == "online":
                    self.publish_discovery()
            elif topic == f"{self.base}/load/set" and self.has_load():
                self.control.apply(self._load_request(payload))
                self.last.pop("load/state", None)
            elif (m := re.fullmatch(re.escape(self.base) + r"/load_(\d+)/set", topic)):
                n = int(m.group(1))
                if self.extra.get(n) is not None:       # only a load HA was offered a light for
                    self.control.apply(self._load_request(payload), f"gangbox_peripheral_{n}")
                    self.last.pop(f"{self._load_key(n)}/state", None)
            elif topic == f"{self.base}/wake/press":
                common.wake_screen()
            elif topic == f"{self.base}/text_scale/set":
                if payload in TEXT_SCALES:
                    set_override("TEXT_SCALE", payload)
            elif topic == f"{self.base}/tab_labels/set":
                if payload in TAB_LABELS:
                    set_override("TAB_LABELS", payload)
            elif topic == f"{self.base}/day_level/set":
                set_override("DAY_LEVEL", str(max(1, min(15, int(float(payload))))))
            else:
                key = topic[len(self.base) + 1:-len("/set")]
                var = {"screensaver": "SCREENSAVER", "night_mode": "NIGHT_MODE",
                       "motion_wake": "MOTION_WAKE", "smart_dim": "SMART_DIM",
                       "motion_ends_screensaver": "MOTION_ENDS_SCREENSAVER",
                       "camera_wifi_first": "CAMERA_WIFI_FIRST"}.get(key)
                if var:
                    on = payload.upper() == "ON"
                    value = ("day" if on else "off") if var == "MOTION_WAKE" else ("1" if on else "0")
                    # The bridge reads CAMERA_WIFI_FIRST while live video is open: nothing to restart.
                    set_override(var, value, restart=var != "CAMERA_WIFI_FIRST")
        except Exception as e:
            print(f"mqtt: {topic}: {e}", flush=True)

    @staticmethod
    def _load_request(payload):
        """HA's JSON light command as a request for the bridge's LoadControl.apply."""
        cmd = json.loads(payload)
        if "brightness" in cmd:
            return {"brightness": cmd["brightness"]}
        if cmd.get("state") in ("ON", "OFF"):
            return {"on": cmd["state"] == "ON"}
        return {}

    def _look_for_loads(self):
        """Publish again when Brilliant added or dropped a load since the last look: it can drop
        the peripheral of a load set to always-on, and bring it back when that is changed.
        Whatever is gone must be gone twice in a row: while Brilliant's bus restarts it can be
        missing for a moment, and Home Assistant would lose the light."""
        def seen():     # the peripherals, and what the bridge's own load can do
            if os.environ.get("BRIDGE_LOAD", "gangbox_peripheral_0") not in self.peripherals:
                return set(self.peripherals)
            return (set(self.peripherals) | ({"on"} if self.load_switchable else set())
                    | ({"level"} if self.load_has_level else set()))
        before = seen()
        self._read_peripherals()
        gone = before - seen()
        keep, self.load_missed = gone - self.load_missed, gone
        self.peripherals = set(self.peripherals) | (keep - {"on", "level"})
        self.load_switchable = self.load_switchable or "on" in keep
        self.load_has_level = self.load_has_level or "level" in keep
        if seen() != before:
            self.publish_discovery(look=False)      # what was just found, not another look

    # ---------- state ----------
    def _pub(self, key, value):
        if self.last.get(key) != value:
            self.last[key] = value
            self.c.publish(f"{self.base}/{key}", value, retain=True)

    # Brilliant's Ring integration (read-only), published by the panel that hosts it.
    def ring_alarm(self, state):
        if not getattr(self, "_ring_alarm_disc", False):
            self._ring_alarm_disc = True
            self._cfg("sensor", "ring_alarm", {
                "name": "Ring alarm", "state_topic": f"{self.base}/ring_alarm", "icon": "mdi:shield-home",
                "device_class": "enum",
                "options": ["unknown", "disarmed", "armed_home", "armed_away", "armed_night", "disabled",
                            "disarming", "disarmed_not_ready", "fire_alarm", "carbon_monoxide_alarm",
                            "medical_alarm", "intrusion_alarm", "armed_away_bypass", "armed_home_bypass",
                            "police_alarm", "disarmed_bypass"]})
        self._pub("ring_alarm", state)

    def brilliant_lock(self, lk):
        key = "lock_" + "".join(c if c.isalnum() else "_" for c in lk["name"].lower())
        if key not in getattr(self, "_lock_disc", set()):
            self._lock_disc = getattr(self, "_lock_disc", set()) | {key}
            self._cfg("sensor", key, {"name": f"{lk['name'].title()} lock", "icon": "mdi:lock",
                                      "state_topic": f"{self.base}/{key}", "device_class": "enum",
                                      "options": ["locked", "unlocked", "jammed"]})
        self._pub(key, lk["state"])

    def security_controls(self, st):
        """'ok' or 'limited', with each ability and the reason in the attributes (per panel)."""
        if not getattr(self, "_sec_disc", False):
            self._sec_disc = True
            self._cfg("sensor", "security_controls", {
                "name": "Security controls", "icon": "mdi:shield-check", "entity_category": "diagnostic",
                "state_topic": f"{self.base}/security_controls", "device_class": "enum", "options": ["ok", "limited"],
                "json_attributes_topic": f"{self.base}/security_controls/attributes"})
        self._pub("security_controls", st["status"])
        attrs = {"arm": st["caps"]["arm"], "disarm": st["caps"]["disarm"], "lock": st["caps"]["lock"],
                 "reasons": st["reasons"], "firmware": st["firmware"],
                 "disarm_verified_on_this_firmware": not st["disarm_unverified"],
                 "last_disarm": st["last_disarm"], "paused_until": st["lockout_until"]}
        self._pub("security_controls/attributes", json.dumps(attrs, sort_keys=True))

    def ring_doorbell(self, name):
        if not getattr(self, "_ring_bell_disc", False):
            self._ring_bell_disc = True
            self._cfg("event", "ring_doorbell", {"name": "Ring doorbell", "device_class": "doorbell",
                                                 "state_topic": f"{self.base}/ring_doorbell",
                                                 "event_types": ["press"]})
        self.c.publish(f"{self.base}/ring_doorbell", json.dumps({"event_type": "press", "doorbell": name}))

    def gesture(self, name):
        if name in GESTURES:
            self.c.publish(f"{self.base}/gesture", json.dumps({"event_type": name}))

    def _poll_loop(self):
        while True:
            try:
                self._poll()
            except Exception as e:
                print(f"mqtt: poll: {e}", flush=True)
            time.sleep(1)

    def _pub_gangbox(self, n, v):
        sfx = gb_suffix(n)[0]
        self._pub(f"load_power{sfx}", deciwatts_to_w(v.get("power", "")))
        self._pub(f"load_temperature{sfx}", v.get("temperature", ""))
        self._pub(f"min_dim_level{sfx}", v.get("minimum_dim_level", ""))
        self._pub(f"max_dim_level{sfx}", v.get("maximum_dim_level", ""))
        # Raw flag: which of 0/1 is leading vs trailing edge is not documented.
        self._pub(f"dimming_edge{sfx}", v.get("dimming_edge", ""))
        cal = v.get("min_dim_level_calibration_status", "")
        self._pub(f"dim_calibration{sfx}", CALIBRATION.get(cal, cal))

    def _pub_load(self, key, v):
        state = {"state": "ON" if v["on"] == "1" else "OFF"}
        if "intensity" in v:
            state["brightness"] = round(100 * int(v["intensity"]) / common.level_max(v))
        self._pub(f"{key}/state", json.dumps(state))

    def _poll_diagnostics(self):
        for n in self.gangboxes:
            try:
                self._pub_gangbox(n, self.control.variables(f"gangbox_peripheral_{n}"))
            except Exception as e:
                print(f"mqtt: gangbox_peripheral_{n}: {e}", flush=True)
        hw = self.control.variables("hardware_peripheral")
        self._pub("cpu_temperature", hw.get("cpu_temperature", ""))
        self._pub("firmware_version", hw.get("current_release_tag", ""))
        fp = self.control.variables("faceplate_peripheral")
        self._pub("faceplate_temperature", fp.get("hottest_internal_temperature", ""))
        try:   # boot time, rounded to the minute so it doesn't jitter
            boot = int((time.time() - float(read("/proc/uptime", "0").split()[0])) // 60 * 60)
            self._pub("boot_time", time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(boot)))
        except (ValueError, IndexError):
            pass
        if "homekit_peripheral" in self.peripherals:
            hk = self.control.variables("homekit_peripheral")
            self._pub("homekit_paired", "ON" if hk.get("paired") == "1" else "OFF")
            self._pub("homekit_enabled", "ON" if hk.get("adk_enabled") == "1" else "OFF")
        if "ble_peripheral" in self.peripherals:
            readings = decode_shelly(self.control.variables("ble_peripheral").get("shelly_sensor_readings", ""))
            if readings is not None:
                self._pub("shelly_ble/attributes", json.dumps({"sensors": readings}, sort_keys=True))
                self._pub("shelly_ble", str(len(readings)))

    def _poll(self):
        if not self.c.is_connected():
            return
        if self.kiosk_only:
            self._poll_display()
            return
        # Loads are read every second, so a tap on the wall and its power show up in HA at once; the
        # diagnostics are polled every DIAG_SECS (Brilliant's bus only pushes power changes above
        # ~40 W / 10 %, temperature is effectively poll-only).
        if self.has_load():
            try:                        # it can become always-on, or go: _look_for_loads sees to that
                v = self.control.variables()
                if "on" in v:
                    self._pub_load("load", v)
                main = self._main_gang()
                if v and main is not None:
                    self._pub_gangbox(main, v)
            except Exception as e:
                print(f"mqtt: load: {e}", flush=True)
        for n in self._other_gangs():
            try:                        # one unreadable load must not stop the others
                v = self.control.variables(f"gangbox_peripheral_{n}")
                if not v:               # Brilliant is still starting it
                    continue
                self._sync_load(n, v)
                if "on" in v:
                    self._pub_load(self._load_key(n), v)
                self._pub_gangbox(n, v)
            except Exception as e:
                print(f"mqtt: gangbox_peripheral_{n}: {e}", flush=True)
        if time.time() >= self.next_diag:
            self.next_diag = time.time() + int(self.env.get("DIAG_SECS", "60"))
            self._look_for_loads()
            self._poll_diagnostics()

        # Motion: read the faceplate's PIR/motion detector directly (issue #16). Brilliant's own
        # screen-on logic is decoupled once the kiosk owns the backlight (it writes dummy shadow
        # files), so inferring motion from the screen turning on fires only rarely; movement_detected
        # is the real signal. 
        try:
            moved = self.control.variables("faceplate_peripheral").get("movement_detected")
        except Exception as e:  # noqa: BLE001 - a bus hiccup must not stop the poll loop
            moved = None
            print(f"mqtt: faceplate motion: {e}", flush=True)
        clear_secs = int(self.env.get("MOTION_CLEAR_SECS", "60"))
        self.motion_until, detected = motion_window(moved, time.time(), self.motion_until, clear_secs)
        # Waking the screen is the bridge's job (watch_motion), so it works without MQTT (#28).
        self._pub("motion", "ON" if time.time() < self.motion_until else "OFF")
        self._poll_display()

    def _poll_display(self):
        cfg = {**read_env("/etc/ha-kiosk/kiosk.env"), **read_env(OVERRIDES)}
        self._pub("display_state", read(f"{STATE_DIR}/state", "unknown"))
        self._pub("backlight", backlight_level(read(f"{BL}/brightness"), common.backlight_max(BL)))
        levels = read(f"{STATE_DIR}/levels").split()
        if levels:
            lo, hi = int(cfg.get("MIN_LEVEL", 5)), int(cfg.get("DAY_LEVEL", 15))
            self._pub("room_light", str(round(100 * (int(levels[0]) - lo) / max(1, hi - lo))))
        self._pub("screensaver", "ON" if cfg.get("SCREENSAVER", "1") == "1" else "OFF")
        self._pub("night_mode", "ON" if cfg.get("NIGHT_MODE", "1") == "1" else "OFF")
        self._pub("motion_wake", "OFF" if cfg.get("MOTION_WAKE", "day") in ("off", "0") else "ON")
        self._pub("smart_dim", "ON" if cfg.get("SMART_DIM", "1") == "1" else "OFF")
        self._pub("motion_ends_screensaver",
                  "ON" if cfg.get("MOTION_ENDS_SCREENSAVER", "0") == "1" else "OFF")
        if common.backlight_max(BL) > common.LEVEL_MAX:
            self._pub("camera_wifi_first", "ON" if cfg.get("CAMERA_WIFI_FIRST", "0") == "1" else "OFF")
        self._pub("day_level", cfg.get("DAY_LEVEL", "15"))
        tl = cfg.get("TAB_LABELS", "auto")
        self._pub("tab_labels", tl if tl in TAB_LABELS else "auto")
        self._pub("text_scale", text_scale_option(cfg.get("TEXT_SCALE", "1.0")))


# overrides.env is sourced by root shell scripts (ha-kiosk-display.sh), so it is written like
# ha-kiosk-setup renders kiosk.env: KEY="value", and only with values in which a double-quoted
# shell string is inert. The value rule is the one of BAD_VALUE in ha-kiosk-setup (which also rejects a single quote).
OVERRIDE_KEY = re.compile(r"[A-Z][A-Z0-9_]*")


def safe_override(var, value):
    """True if ``var="value"`` is inert when overrides.env is sourced by sh."""
    return bool(
        isinstance(var, str) and isinstance(value, str)
        and OVERRIDE_KEY.fullmatch(var)
        and not BAD_VALUE.search(value) and len(value) <= MAX_VALUE_LEN
    )


def set_override(var, value, restart=True):
    """Persist a runtime setting and restart the display service so it takes effect (unless not `restart`).

    An unsafe key or value is refused and logged; unsafe entries already in the file (written by
    hand or by an older version) are dropped on the rewrite instead of being copied over.
    """
    if not safe_override(var, value):
        print(f"mqtt: refusing to write unsafe override {var!r}", flush=True)
        return
    cur, rejected = parse_env(read(OVERRIDES))
    for k in rejected:
        print(f"mqtt: dropped unsafe override {k!r} from {OVERRIDES}", flush=True)
    if cur.get(var) == value and not rejected:
        return
    cur[var] = value
    os.makedirs(os.path.dirname(OVERRIDES), exist_ok=True)
    with open(OVERRIDES + ".tmp", "w", encoding="utf-8") as f:
        f.write("# Written by ha-kiosk-bridge (Home Assistant / MQTT). Overrides kiosk.env.\n")
        for k, v in sorted(cur.items()):
            f.write(f'{k}="{v}"\n')
    os.replace(OVERRIDES + ".tmp", OVERRIDES)
    print(f"mqtt: {var}={value}", flush=True)
    if restart:
        subprocess.run(["systemctl", "restart", "ha-kiosk-display"], check=False)
