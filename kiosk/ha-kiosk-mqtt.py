"""MQTT side of ha-kiosk-bridge: publishes this panel to Home Assistant with MQTT discovery.

Enabled when MQTT_HOST is set in kiosk.env. One HA device per panel ("<room> Brilliant panel"):

  light   Wired light               on/off + brightness, controlled over the Brilliant bus: the
                                    bridge's load (BRIDGE_LOAD), and "Wired light 2", ... for every
                                    other gangbox_peripheral_N that can be switched (LOAD_NAMES
                                    names them)
  sensor  Load power / temperature  per gangbox_peripheral_N (the dimmer)
  sensor  Dim levels, dimming edge, calibration   per load (diagnostic, disabled by default)
  sensor  Faceplate / CPU temp, firmware, uptime  diagnostics
  binary  HomeKit paired / enabled  diagnostics
  sensor  Shelly BLE sensors        count + decoded readings as attributes (Brilliant's own scan)
  binary  Motion                    the faceplate's motion detector (movement_detected), day and night
  sensor  Display state             awake / photos / dim / asleep, plus backlight and room light level
  switch  Screensaver, Night mode, Motion wake, Smart dimming, ...
  number  Day brightness, Idle brightness, Kiosk motion strength, ...
  select  Motion shows, Night source, Text size, Tab names, ...
  text    Night start, Night end, Night entity
                                    the display, night, camera, voice and intercom settings
                                    (SETTINGS below: one line per entity)
  sensor  Night decided by          none / clock / entity / clock_fallback: what decides the night
                                    right now, and why not the entity (diagnostic)
  text / select  Slider <n> controls / gang / feed   what each physical touch slider does (SLIDER_*_<n>)
  text    Name for load #<n>           the name of a wired light, one entry of LOAD_NAMES
  sensor  Last settings change      applied / unchanged / refused, and why (diagnostic)
  button  Wake screen
  event   Gesture                   every multi-finger gesture, for automations
  sensor  Privacy                   open / mic_locked / camera_locked / mic_and_camera_locked
                                    (ALLOW_MIC / ALLOW_CAMERA, plus PANEL_GROUP; diagnostic)

Runtime overrides are written to /var/lib/ha-kiosk/overrides.env (read after kiosk.env). The
entities of SETTINGS, the touch sliders and the load names say for themselves what they restart
(`restart` in the table; unit_commands): most the display service, some nothing, because their
reader takes the value from the file while it runs. A retained command is ignored for every
entity but the wired lights: the broker would deliver it again at every reconnect, and it would
restart a service each time and put back a value changed since.

Everything read from Brilliant's bus here is read-only, apart from the wired loads: their lights
are switched and dimmed by the bridge's LoadControl.apply (`on` and `intensity`, nothing else).
No other gangbox variable and no dimming calibration, HomeKit or BLE variable is ever written.
"""
import functools
import json
import os
import re
import subprocess
import threading
import time
from collections import namedtuple

import paho.mqtt.client as mqtt


def _load_common():
    """ha-kiosk-common.py (shared env parsing, discovery topic record), installed flat next to this file."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "ha_kiosk_common", os.path.join(os.path.dirname(os.path.abspath(__file__)), "ha-kiosk-common.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


KIOSK_ENV = "/etc/ha-kiosk/kiosk.env"
STATE_DIR = "/run/ha-kiosk-display"
SHADOW = "/run/ha-kiosk-shadow"
OVERRIDES = "/var/lib/ha-kiosk/overrides.env"
BASE_RECORD = "/var/lib/ha-kiosk/mqtt_base"     # this panel's topic base, for ha-kiosk-setup
# "Night decided by" sensor: what decides the night right now (common.night_decided_by).
NIGHT_DECIDERS = ["none", "clock", "entity", "clock_fallback"]


def whole(raw, default, low, high):
    """A whole-number setting as ha-kiosk-display.sh reads it (its ``whole``): plain digits, five
    at most, kept within ``low``..``high``; ``default`` when unset or not such a number."""
    if not (isinstance(raw, str) and raw.isascii() and raw.isdigit() and len(raw) <= 5):
        return str(default)
    return str(max(low, min(high, int(raw))))


BL = "/sys/class/backlight/backlight_lcd"

GESTURES = ["2_tap", "3_tap"] + [f"{n}_swipe_{d}" for n in (2, 3) for d in ("left", "right", "up", "down")]


CALIBRATION = {"0": "idle", "1": "running", "2": "success"}   # MinDimlevelCalibrationStatus


def gb_suffix(n):
    """Entity key suffix and name label for gangbox_peripheral_<n> (0 keeps the original ids)."""
    return ("", "") if n == 0 else (f"_{n}", f" {n + 1}")


GANGBOX = re.compile(r"gangbox_peripheral_(\d+)")
# The entity key of a wired light, as its command topic <base>/<key>/set carries it.
LIGHT_KEY = re.compile(r"load(_(0|[1-9][0-9]{0,2}))?")
MESH_KEY = re.compile(r"mesh_([0-9a-f]{8,64})")     # the light a panel once published for one, by its id
FACEPLATES = ("white", "ivory", "light_almond", "silver", "gray", "black")     # the colours Brilliant makes
MESH_ID = re.compile(r"[0-9a-f]{8,64}")             # a Brilliant switch without a screen
MESH_SETTLE = 15        # s after connecting before a panel serves them: the others' words are still arriving
MESH_FAILS = 3          # looks in a row that could not read them before a panel steps back for another
MESH_REFRESH = 600      # s after which the serving panel says again what there is
MESH_BEAT = 5           # s between a panel's words that it still offers to serve them
MESH_STALE = 20         # s without that word after which its offer does not count any more
MESH_GONE = 30          # good looks in a row a switch is missing from before its light is taken away


def mesh_server(online, offers):
    """The panel that serves Brilliant's switches without a screen: of those that offer to and are
    connected, the first by name. Every panel works it out alone and arrives at the same one. None
    when there is none."""
    up = sorted(node for node in offers if online.get(node))
    return up[0] if up else None


def json_light(name, has_level):
    """The discovery of a light that takes JSON: with a brightness where the load has a level."""
    return {"name": name, "schema": "json", **({"brightness": True, "brightness_scale": 100} if has_level else {})}


def mesh_switches(now):
    """{id: (name, kind, state)} of the switches a look found, without those that cannot be read
    just now (a value missing or not a number). The kind: "plug", "dimmer" or "light" (on and off)."""
    found = {}
    for i, v in sorted(now.items()):
        try:
            if MESH_ID.fullmatch(i):
                kind = "plug" if v.get("is_plug") else "dimmer" if "intensity" in v else "light"
                found[i] = ((v.get("display_name") or "").strip() or "Brilliant switch", kind,
                            json.dumps(load_state(v)))
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return found
RECORDED_LIGHT = re.compile(r"load(_[0-9]+)?")      # ... and as the record of published configs


def primary_load():
    """The bridge's own load (BRIDGE_LOAD): the one the screen, GET /load and "Wired light" are about."""
    return os.environ.get("BRIDGE_LOAD", "gangbox_peripheral_0")


def load_number(peripheral):
    """The number a wired load goes by: <n> of gangbox_peripheral_<n>, and None for a BRIDGE_LOAD
    that is some other peripheral."""
    m = GANGBOX.fullmatch(peripheral)
    return int(m.group(1)) if m else None


def load_peripheral(n):
    """The peripheral of load ``n`` (load_number)."""
    return primary_load() if n is None else f"gangbox_peripheral_{n}"


def light_key(n):
    """Entity key of the light for load ``n``: `load` for the bridge's own load (as it always
    was), `load_<n>` for any other. With the default BRIDGE_LOAD that is gb_suffix."""
    return "load" if load_peripheral(n) == primary_load() else f"load_{n}"


def light_name(n, names=""):
    """Name of the light for load ``n``: its entry in LOAD_NAMES (a comma-separated list in
    gangbox order, an empty entry keeps the default), else "Wired light" for the bridge's own
    load and "Wired light <n + 1>" for any other."""
    given = [x.strip() for x in str(names or "").split(",")]
    if n is not None and n < len(given) and given[n]:
        return given[n]
    return "Wired light" if light_key(n) == "load" else f"Wired light {n + 1}"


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


# ---------- the settings Home Assistant may change ----------
# The units a change is applied by. The display service is named as it always was restarted.
DISPLAY_UNIT, UI_UNIT = "ha-kiosk-display", "ha-kiosk"
CAPTURE_UNIT, VOICE_UNIT = "ha-kiosk-capture.service", "ha-kiosk-voice.service"
INTERCOM_UNIT, SLIDERS_UNIT = "ha-kiosk-intercom.service", "ha-kiosk-sliders.service"

# One entity per line: registration, validation, state and what is restarted all go by this.
#   kind     number | select | switch | text
#   restart  the units that read the setting (unit_commands); () = its reader takes it from the file
#   low, high  the range of a number; of a text, the least and the most characters
#   pattern  what a text has to match in full (Home Assistant's form checks the same)
#   refusal  the reason a text that does not match is refused with
#   lock     the privacy lock in kiosk.env that refuses switching it on
#   reader   "capture": shown as ha-kiosk-capture.py reads it; "zero_or": also, where 0 is a value of
#            its own and nothing between it and least_over_zero() is; "unless_off": on unless a deny word;
#            "word": a switch for a setting that says "off" and otherwise what it was;
#            "raw": shown as it is written; "nearest": the option nearest the number that is set
Setting = namedtuple(
    "Setting", "key var kind name icon restart default low high unit options lock reader pattern refusal says",
    defaults=("", 0, 0, "", (), "", "", "", "", ""))
ZERO_OR_LOW = 30          # s: the shortest live view, and the shortest time between two camera stills
LIT_SECS_LOW = 10         # s: the shortest a lit screensaver stays (ha-kiosk-display.sh: LIT_SECS)
# ``says``: what the setting does, in a sentence or two. Home Assistant shows it as the entity's
# attribute "explanation" (setting_config), and the pages there under the setting.


def least_over_zero(s):
    """The least a "zero_or" setting may be besides 0."""
    return LIT_SECS_LOW if s.var in ("SCREENSAVER_SECS", "NIGHT_SCREENSAVER_SECS") else ZERO_OR_LOW


def _number(key, var, name, icon, low, high, default, unit, restart, reader="", says=""):
    return Setting(key, var, "number", name, icon, restart, str(default), low, high, unit, reader=reader, says=says)


def _select(key, var, name, icon, options, default, restart, reader="", says=""):
    return Setting(key, var, "select", name, icon, restart, default, options=options, reader=reader, says=says)


def _switch(key, var, name, icon, restart, default="0", lock="", reader="", says=""):
    return Setting(key, var, "switch", name, icon, restart, default, lock=lock, reader=reader, says=says)


def _text(key, var, name, icon, pattern, low, high, default, refusal, restart, says=""):
    return Setting(key, var, "text", name, icon, restart, default, low, high,
                   pattern=pattern, refusal=refusal, says=says)


# The themes of native/Style.mjs, and its form of a custom one: settings with "; " between them.
THEMES = ("default", "black", "monochrome", "midnight", "forest", "dusk", "light", "almond", "custom")
_HEX = "#[0-9A-Fa-f]{6}"
_STYLE_ITEM = (rf"(bg {_HEX}(( {_HEX}){{1,3}} [0-9]{{1,3}})?|(card|border|accent|text|dim|green|red|blue|orange) {_HEX}"
               r"|(radius|gap|line) [0-9]{1,2}(\.[0-9])?|sky off)")
STYLE_PATTERN = f"({_STYLE_ITEM}(; {_STYLE_ITEM})*)?"

MOTION_BRINGS = ("nothing", "kiosk", "screensaver", "screensaver_then_kiosk")
MOTION_SAYS = ("nothing: only a touch counts. kiosk: the controls. screensaver: the photos, until you touch the screen. "
               "screensaver_then_kiosk: the photos, then the controls if the movement is strong for long enough.")
SLIDER_ONLY = ("slider_slide_off", "slider_overlay")     # only offered on a panel that has touch sliders
SETTINGS = (
    # The display service (ha-kiosk-display.sh). A restart of it wakes the screen.
    _switch("screensaver", "SCREENSAVER", "Screensaver", "mdi:image-multiple", (DISPLAY_UNIT,),
            default="1",
            says=("On: a clock and other information atop a photo slideshow or solid color background. Off: "
                  "the screen only dims, to Dimmed brightness.")),
    _switch("night_mode", "NIGHT_MODE", "Night mode", "mdi:weather-night", (DISPLAY_UNIT,),
            default="1",
            says=("During the night hours the settings for the night count: out of the box the screen is off "
                  "and a touch wakes it. Off: the panel behaves as by day around the clock.")),
    _switch("motion_wake", "MOTION_WAKE", "Motion wake", "mdi:motion-sensor", (DISPLAY_UNIT,),
            default="day", reader="word",
            says=("Lets movement in front of the panel wake the screen. Off: only a touch does, by day and at "
                  "night. What movement brings up is set by Motion shows and Night motion shows.")),
    _switch("motion_ends_screensaver", "MOTION_ENDS_SCREENSAVER", "Motion ends screensaver",
            "mdi:image-off-outline", (DISPLAY_UNIT,),
            says=("On: movement replaces a lit photo screensaver with the controls. Off: the photos stay until "
                  "you touch the screen. Matters only when Motion shows is kiosk.")),
    _switch("smart_dim", "SMART_DIM", "Smart dimming", "mdi:brightness-auto", (DISPLAY_UNIT,),
            default="1",
            says=("Lowers the brightness as the room gets darker, between Darkest brightness and Day "
                  "brightness. It goes by a light sensor if one is set, otherwise by an estimate from the time "
                  "of day and the room's lights.")),
    _number("day_level", "DAY_LEVEL", "Day brightness", "mdi:brightness-7",
            1, 15, 15, "", (DISPLAY_UNIT,), reader="raw",
            says=("How bright the screen is while you use it, 1 to 15. With Smart dimming on, this is the "
                  "brightness in a bright room and it goes lower as the room gets darker.")),
    # Unset, it is DAY_LEVEL (setting_state).
    _number("night_level", "NIGHT_LEVEL", "Night brightness", "mdi:brightness-2",
            1, 15, 15, "", (DISPLAY_UNIT,),
            says=("At night: how bright the screen is while you use it, 1 to 15. The same as Day brightness until "
                  "you set it. Smart dimming sets the brightness by the room at night too: with it on, this "
                  "does nothing.")),
    _number("idle_brightness", "IDLE_BRIGHTNESS", "Idle brightness", "mdi:brightness-4",
            0, 100, 100, "%", (DISPLAY_UNIT,),
            says=("By day: how bright the screen is while nobody is nearby, in percent of its full backlight, until "
                  "someone moves or touches it. Never brighter than the screensaver. 0 % = the screen is off "
                  "until then. 100 % = the screensaver stays on as it is.")),
    _number("night_idle_brightness", "NIGHT_IDLE_BRIGHTNESS", "Night idle brightness", "mdi:brightness-3",
            0, 100, 0, "%", (DISPLAY_UNIT,),
            says=("At night: how bright the screen is while nobody is nearby, in percent of its full backlight, "
                  "until someone moves or touches it. Never brighter than the screensaver. 0 % = the screen is "
                  "off until then. 100 % = the screensaver stays on as it is.")),
    _select("motion_shows", "MOTION_SHOWS", "Motion shows", "mdi:walk", MOTION_BRINGS, "kiosk", (DISPLAY_UNIT,),
            says=("What movement brings up by day. " + MOTION_SAYS)),
    # Unset, it follows MOTION_WAKE (night_motion_shows).
    _select("night_motion_shows", "NIGHT_MOTION_SHOWS", "Night motion shows", "mdi:walk", MOTION_BRINGS, "nothing",
            (DISPLAY_UNIT,),
            says=("What movement brings up at night. " + MOTION_SAYS)),
    _switch("motion_keeps_open", "MOTION_KEEPS_OPEN", "Motion keeps controls open",
            "mdi:timer-lock-open-outline", (DISPLAY_UNIT,),
            says=("On: the controls stay open while someone is moving, however they were opened. Off: they "
                  "close a set time after the last touch, even if someone is moving. The times are "
                  "Close controls after and Night wake time.")),
    # No restart: that shows the kiosk UI for IDLE_DIM_SECS first, so a new value could not be
    # tried by walking up for minutes. The display service reads it whenever it judges a movement.
    _number("motion_stay_score", "MOTION_STAY_SCORE", "Kiosk motion strength", "mdi:motion-sensor",
            15, 100, 60, "", (),
            says=("How strong a movement must be to open the controls, 15 to 100. Lower opens them on smaller "
                  "movements. Used only when Motion shows is screensaver_then_kiosk.")),
    # MQTT discovery has no time entity: the night hours are texts that take HH:MM only (the
    # display service compares the two as numbers).
    _text("sleep_start", "SLEEP_START", "Night start", "mdi:weather-night",
          common.NIGHT_TIME.pattern, 5, 5, "21:00", "not_a_time", (DISPLAY_UNIT,),
            says=("When the night begins on this panel, as HH:MM on a 24-hour clock, such as 21:00.")),
    _text("sleep_end", "SLEEP_END", "Night end", "mdi:weather-sunset-up",
          common.NIGHT_TIME.pattern, 5, 5, "06:30", "not_a_time", (DISPLAY_UNIT,),
            says=("When the night ends on this panel, as HH:MM on a 24-hour clock, such as 06:30.")),
    _select("night_source", "NIGHT_SOURCE", "Night source", "mdi:calendar-clock",
            ("clock", "entity"), "clock", (DISPLAY_UNIT,),
            says=("What decides that it is night. clock: Night start and Night end. entity: the Home Assistant "
                  "entity named in Night entity.")),
    # One Home Assistant entity id, or nothing: no entity.
    _text("night_entity", "NIGHT_ENTITY", "Night entity", "mdi:toggle-switch-outline",
          f"({common.NIGHT_ENTITY_ID.pattern})?", 0, common.NIGHT_ENTITY_MAX, "", "not_an_entity",
          (DISPLAY_UNIT,),
            says=("Only for Night source = entity: a Home Assistant switch that says it is night, so several "
                  "panels can follow one switch. It is night while that is on. Example: input_boolean.night or "
                  "Adaptive Lighting's sleep mode switch.")),
    # The folder of Home Assistant's media library this panel's photos come from, or nothing: all of
    # it. ha-kiosk-photos.py looks at the files every few seconds and fetches again when it changes.
    _text("ha_photo_folder", "HA_PHOTO_FOLDER", "Photo folder", "mdi:folder-image",
          r"(?!(.*/)?\.\.(/|$))[A-Za-z0-9 _()&+,.-]+(/[A-Za-z0-9 _()&+,.-]+)*|", 0, 255, "", "not_a_folder", (),
            says=("The folder of Home Assistant's media library (Media, My media) this panel's screensaver "
                  "photos come from, such as Kitchen. Empty = all photos. The panel fetches them within a "
                  "minute of a change.")),
    # Smart dimming's light sensor, or nothing: none. ha-kiosk-ambient.py reads both files at every look.
    _text("light_sensor", "LIGHT_SENSOR", "Light sensor", "mdi:brightness-auto",
          r"(sensor\.[a-z0-9_]+)?", 0, common.NIGHT_ENTITY_MAX, "", "not_a_sensor", (),
            says=("A light sensor of Home Assistant (lux) in the panel's room, such as "
                  "sensor.kitchen_illuminance. Smart dimming then goes by its reading instead of estimating "
                  "from the time of day and the room's lights. Empty = no sensor.")),
    _switch("night_tint", "NIGHT_TINT", "Night red tint", "mdi:lightbulb-night", (DISPLAY_UNIT,),
            says=("Turns the panel's colors red at night, which is easier on eyes used to the dark.")),
    # No restart: only the native UI uses it, and it reads the files every 5 s.
    _number("night_tint_strength", "NIGHT_TINT_STRENGTH", "Night red tint strength", "mdi:palette",
            10, 100, 100, "%", (),
            says=("How red the screen gets with Night red tint on. 100 % = red only, lower keeps some of the "
                  "other colors.")),
    # The UI accepts any TEXT_SCALE from 0.8 to 1.6; these are the ones offered here.
    _select("text_scale", "TEXT_SCALE", "Text size", "mdi:format-size",
            ("1.0", "1.15", "1.25", "1.5"), "1.0", (DISPLAY_UNIT,), reader="nearest",
            says=("Enlarges the text on the panel. 1.0 is the normal size.")),
    # auto hides the tab names (icons only) at TEXT_SCALE 1.25 and up.
    _select("tab_labels", "TAB_LABELS", "Tab names", "mdi:tab",
            ("auto", "on", "off"), "auto", (DISPLAY_UNIT,),
            says=("Shows the names under the tab icons. auto: hidden when Text size is 1.25 or more.")),
    # No restart: the UI reads the two every 5 s. Style.mjs has the themes, and what a text here may say.
    _select("theme", "UI_THEME", "Theme", "mdi:palette-swatch", THEMES, "default", (),
            says=("The colors and shapes of the panel's screens. custom: those of Custom theme.")),
    _text("custom_theme", "UI_STYLE", "Custom theme", "mdi:palette-advanced", STYLE_PATTERN, 0, 255, "",
          "not_a_style", (),
          says=("What the custom theme changes from the default one, such as "
                "bg #0b1526 #1a2f4f 180; card #16243a; accent #ffc46b; radius 12. The Appearance page of "
                "Brilliant Panels writes it.")),
    # Only takes the tab away: SECURITY_TAB=0 and SECURITY_ACCESS, in kiosk.env alone, still count.
    _switch("security_hide_tab", "SECURITY_HIDE_TAB", "Disable Security tab", "mdi:tab-remove", (UI_UNIT,),
            says=("Takes the Security tab off the panel's screen: the panel then cannot arm, disarm or unlock. The "
                  "status on Home and the doorbell pop-up stay.")),
    _number("idle_dim_secs", "IDLE_DIM_SECS", "Close controls after", "mdi:timer-outline",
            10, 3600, 300, "s", (DISPLAY_UNIT,),
            says=("How long after the last touch the controls close. Movement counts like a touch if Motion "
                  "keeps controls open is on. Night wake time is used instead at night.")),
    _number("screensaver_secs", "SCREENSAVER_SECS", "Keep screensaver on for", "mdi:timer-pause-outline",
            0, 3600, 60, "s", (DISPLAY_UNIT,), reader="zero_or",
            says=("How long the screensaver stays on after the controls close, before the screen goes to its "
                  "Idle brightness. Movement that lights the screensaver starts the time over. 0: the "
                  "screensaver is skipped after the controls close.")),
    _number("night_screensaver_secs", "NIGHT_SCREENSAVER_SECS", "Night screensaver time", "mdi:timer-pause-outline",
            0, 3600, 0, "s", (DISPLAY_UNIT,), reader="zero_or",
            says=("At night: how long the screensaver stays on after the controls close, before the screen goes to "
                  "its Night idle brightness. 0: it is skipped, and stays a minute if movement lights it.")),
    _number("night_wake_secs", "NIGHT_WAKE_SECS", "Night wake time", "mdi:timer-sand",
            5, 3600, 180, "s", (DISPLAY_UNIT,),
            says=("How long after the last touch the controls close at night. Movement counts like a touch if "
                  "Motion keeps controls open is on.")),
    _number("dim_level", "DIM_LEVEL", "Dimmed brightness", "mdi:brightness-5",
            1, 15, 4, "", (DISPLAY_UNIT,),
            says=("How bright the screen is when it dims instead of showing photos, 1 to 15. Used by day only "
                  "while Screensaver is off.")),
    _number("photo_level", "PHOTO_LEVEL", "Screensaver brightness", "mdi:brightness-6",
            1, 15, 12, "", (DISPLAY_UNIT,),
            says=("How bright the photo screensaver is, 1 to 15. With Smart dimming on, this is the brightness "
                  "in a bright room.")),
    # Unset, it is DIM_LEVEL (setting_state).
    _number("night_photo_level", "NIGHT_PHOTO_LEVEL", "Night screensaver brightness", "mdi:brightness-6",
            1, 15, 4, "", (DISPLAY_UNIT,),
            says=("At night: how bright the photo screensaver is, 1 to 15. With Smart dimming on, it goes lower as "
                  "the room gets darker.")),
    # ha-kiosk-ambient.py reads it from the files every AMBIENT_SECS.
    _number("min_level", "MIN_LEVEL", "Darkest brightness", "mdi:brightness-3", 1, 15, 5, "", (),
            says=("The lowest brightness Smart dimming goes down to in a dark room, 1 to 15. Does nothing with "
                  "Smart dimming off.")),
    # Screensaver.qml reads these two each time the screensaver starts.
    _number("photo_secs", "PHOTO_SECS", "Seconds per photo", "mdi:image-multiple-outline",
            5, 3600, 15, "s", (),
            says=("How long each photo stays on the screensaver.")),
    _switch("screensaver_weather", "SCREENSAVER_WEATHER", "Screensaver weather",
            "mdi:weather-partly-cloudy", (), default="1", reader="unless_off",
            says=("Shows the current weather on the photo screensaver.")),
    # How long this service's Motion sensor stays on: it takes the new value at once.
    _number("motion_clear_secs", "MOTION_CLEAR_SECS", "Motion clear time", "mdi:motion-sensor-off",
            10, 600, 60, "s", (),
            says=("How long after the last movement the Motion sensor turns off, 10 to 600 seconds.")),
    _number("motion_strong_secs", "MOTION_STRONG_SECS", "Kiosk motion time", "mdi:timer-check-outline",
            1, 10, 1, "s", (DISPLAY_UNIT,),
            says=("How long a movement must stay strong before the controls open. Higher ignores people who "
                  "only pass by. Used only when Motion shows is screensaver_then_kiosk.")),
    # Nothing to restart: the bridge reads it every 2 s and tells the motion sensor.
    _number("motion_wake_score", "MOTION_WAKE_SCORE", "Motion wake strength", "mdi:motion-sensor",
            15, 60, 25, "", (),
            says=("How strong a movement must be to count at all, 15 to 60. Lower wakes the screen on smaller "
                  "movements and from farther away; too low, and it may wake with nobody there. Also used by "
                  "the Motion sensor.")),
    # Of the wall, for the page that draws the panels: nothing on the panel reads it.
    _select("faceplate_color", "FACEPLATE_COLOR", "Faceplate color", "mdi:palette-swatch",
            FACEPLATES, "white", (),
            says=("The color of the panel's faceplate on the wall, for the page that draws the panels in Home "
                  "Assistant. Changes nothing on the panel.")),
    _select("stock_art", "STOCK_ART", "Stock art", "mdi:image-frame",
            ("fallback", "mix", "only", "color"), "fallback", (DISPLAY_UNIT,),
            says=("What the screensaver shows. fallback: your photos, or the built-in pictures if you have none. "
                  "mix: both. only: the built-in pictures. color: no photos, but the "
                  "Screensaver color.")),
    # One color, or two to four and the direction they run in, in degrees as in CSS (180: top to
    # bottom). Screensaver.qml reads it when the screensaver starts, and every few seconds in it.
    _text("screensaver_color", "SCREENSAVER_COLOR", "Screensaver color", "mdi:palette",
          r"#[0-9A-Fa-f]{6}(( #[0-9A-Fa-f]{6}){1,3} ([0-9]|[1-9][0-9]|[12][0-9]{2}|3[0-5][0-9]))?", 7, 35,
          "#000000", "not_a_color", (),
            says=("What the screensaver shows instead of photos when Stock art is color: a color such as "
                  "#1b2a41, or a gradient of two to four colors and its direction in degrees, such as "
                  "#1b2a41 #5b7fa6 180 (180: top to bottom, 90: left to right).")),
    # Capture and the camera (ha-kiosk-capture.py). The UI looks for the capture service and
    # for CAPTURE_LIVE_VIEW and CAPTURE_HIDE_TAB only when it starts, so those restart it as well.
    _switch("kiosk_capture", "KIOSK_CAPTURE", "Capture", "mdi:record-rec", (CAPTURE_UNIT, UI_UNIT),
            says=("Allows basic recording functionality on the panel. Adds the Capture tab to the panel "
                  "interface. Capture camera and Camera live view need it.")),
    _switch("capture_video", "CAPTURE_VIDEO", "Capture camera", "mdi:camera", (CAPTURE_UNIT,),
            lock="ALLOW_CAMERA",
            says=("Lets Capture use the camera too, for photos and short video clips. Off: Capture records "
                  "sound only. Camera live view needs it.")),
    _switch("capture_hide_tab", "CAPTURE_HIDE_TAB", "Disable Capture tab", "mdi:tab-remove",
            (CAPTURE_UNIT, UI_UNIT),
            says=("Removes the Capture tab from the panel's screen, which frees some memory. Camera live view "
                  "keeps working and can still be recorded. The panel's own recorder (voice clips, snapshots, short "
                  "videos) is off, also for Home Assistant.")),
    _switch("capture_live_view", "CAPTURE_LIVE_VIEW", "Camera live view", "mdi:cctv",
            (CAPTURE_UNIT, UI_UNIT), lock="ALLOW_CAMERA",
            says=("Installs the live camera feature, so Home Assistant can show this panel's camera. Set it "
                  "once; Live view allowed is the switch for everyday use. Needs Capture and Capture camera.")),
    _number("capture_live_max_secs", "CAPTURE_LIVE_MAX_SECS", "Live view time limit", "mdi:timer-lock-outline",
            0, 7200, 600, "s", (CAPTURE_UNIT,), reader="zero_or",
            says=("Stops the camera if someone forgets to close the picture: after this long, Live view allowed"
                  " turns itself off until it is turned on again. 0 = no limit.")),      # 0: no limit
    _select("capture_live_size", "CAPTURE_LIVE_SIZE", "Live view resolution", "mdi:monitor-screenshot",
            ("640x360", "1280x720"), "640x360", (CAPTURE_UNIT,),
            says=("Camera resolution of the live view. 1280x720 is sharper but needs more of the network.")),
    _select("capture_live_fps", "CAPTURE_LIVE_FPS", "Live view frame rate", "mdi:filmstrip",
            ("5", "10", "15", "30"), "10", (CAPTURE_UNIT,), reader="capture",
            says=("Frames per second in the live view. Higher is smoother but works the panel and the network "
                  "harder.")),
    _number("capture_live_quality", "CAPTURE_LIVE_QUALITY", "Live view JPEG quality", "mdi:quality-high",
            30, 85, 50, "", (CAPTURE_UNIT,), reader="capture",
            says=("Sharpness of the picture-by-picture live view and of the dashboard pictures, 30 to 85. Does "
                  "not change Compressed live view.")),
    _switch("capture_live_notice", "CAPTURE_LIVE_NOTICE", "Live view notice", "mdi:message-badge",
            (CAPTURE_UNIT,), default="1",
            says=("Shows a red Camera live bar with a Stop button on the panel while someone watches. The red "
                  "recording LED lights up whether this is on or off.")),
    _number("capture_live_still_secs", "CAPTURE_LIVE_STILL_SECS", "Camera still every", "mdi:camera-timer",
            0, 3600, 0, "s", (CAPTURE_UNIT,), reader="zero_or",
            says=("How old the camera picture on a dashboard may get before a new one is taken. 0 = no camera "
                  "pictures, only a line of text. The red camera light flashes for each picture.")),        # 0: no camera stills
    _switch("capture_live_still_motion", "CAPTURE_LIVE_STILL_MOTION", "Camera still on motion",
            "mdi:motion-sensor", (CAPTURE_UNIT,),
            says=("Also takes a new dashboard picture when someone starts to move in front of the panel. Needs "
                  "Camera still every above 0.")),
    _switch("capture_live_still_always", "CAPTURE_LIVE_STILL_ALWAYS", "Camera still always ready",
            "mdi:image-check", (CAPTURE_UNIT,),
            says=("Takes dashboard pictures all the time, day and night, so one is always ready. Off: only "
                  "while a dashboard is open. Needs Camera still every above 0.")),
    _switch("capture_live_h264", "CAPTURE_LIVE_H264", "Compressed live view", "mdi:video-high-definition",
            (CAPTURE_UNIT,),
            says=("Offers the live view as normal video too, which needs less of the network and can have "
                  "sound. Home Assistant must be given the address of that video.")),
    _switch("capture_live_audio", "CAPTURE_LIVE_AUDIO", "Compressed live view sound", "mdi:microphone",
            (CAPTURE_UNIT,), lock="ALLOW_MIC",
            says=("Adds the panel's microphone to Compressed live view, so whoever watches also hears the room.")),
    # Voice and intercom (ha-kiosk-voice.py, ha-kiosk-intercom.py).
    _switch("kiosk_voice", "KIOSK_VOICE", "Voice satellite", "mdi:account-voice", (VOICE_UNIT,),
            lock="ALLOW_MIC",
            says=("Makes the panel a voice assistant and announcement speaker for Home Assistant.")),
    _switch("kiosk_intercom", "KIOSK_INTERCOM", "Intercom", "mdi:phone-in-talk", (INTERCOM_UNIT,),
            says="Allow panel to receive spoken announcements from other panels."),
    _switch("intercom_mic", "INTERCOM_MIC", "Intercom microphone", "mdi:microphone-message",
            (INTERCOM_UNIT,), lock="ALLOW_MIC",
            says="Allow this panel to send spoken announcements to other panels."),
    # The lights the two-finger gestures of the native UI are about (Panel.qml reads it when it
    # starts): up to eight light entities, wired loads of this panel or any other. Empty: its loads.
    _text("gesture_lights", "GESTURE_LIGHTS", "Lights gestures", "mdi:gesture-swipe-vertical",
          r"(light\.[a-z0-9_]+(,light\.[a-z0-9_]+){0,7})?", 0, 255, "", "not_a_list_of_lights",
          (UI_UNIT,),
            says=("The lights that a two-finger tap switches and a two-finger slide dims, up to eight, "
                  "separated by commas. Empty = the lights wired to this panel.")),
    _switch("slider_slide_off", "SLIDER_SLIDE_OFF", "Slide down to turn off", "mdi:gesture-swipe-down", (SLIDERS_UNIT,),
            default="1",
            says=("Sliding a touch slider all the way down turns its light off. Off: the light stays on at its "
                  "lowest brightness, and only a tap turns it off.")),
    _switch("slider_overlay", "SLIDER_OVERLAY", "Slider pop-up", "mdi:tune-vertical-variant", (SLIDERS_UNIT,),
            default="1",
            says=("While a touch slider is used, the screen briefly shows the name and level of every slider's "
                  "light. Turned on, it can take half a minute until the first one shows.")),
)
SETTING_BY_KEY = {s.key: s for s in SETTINGS}
# The first generation's motion sensor does not say how strong a movement is, and reports each for
# up to 12 seconds: "photos, then the controls" would take a quarter minute of movement there. So
# those panels do not offer it, nor its two numbers (ha-kiosk-display.sh takes it for "kiosk").
STRENGTH_ONLY = ("motion_stay_score", "motion_strong_secs")
FIRST_GEN_SETTINGS = {
    s.key: s._replace(options=MOTION_BRINGS[:3], says=s.says[:s.says.index(" screensaver_then_kiosk")])
    if s.key in ("motion_shows", "night_motion_shows") else s
    for s in SETTINGS if s.key not in STRENGTH_ONLY}
BATCH_KEY = "settings"      # <base>/settings/set takes several of SETTINGS at once
SLIDER_KEY = re.compile(r"slider_(target|gang|feed)_([1-9])")     # SLIDER_TARGET_<n>, ... (1-9)
PHOTO_LIST = f"{STATE_DIR}/photos.txt"      # what ha-kiosk-display.sh found to show
LOAD_NAME_KEY = re.compile(r"load_name_(0|[1-9][0-9]?)")           # entry <N> of LOAD_NAMES
LOAD_NAME_LOADS = 16                                               # loads that can be named from here
MAX_STRIPS = 9
# "Last settings change" sensor.
CHANGE_STATES = ["none", "applied", "unchanged", "refused"]
# A change that restarts the UI restarts the bridge with it (PartOf), and so this service: its
# result is left in this file, next to overrides.env, for the service that starts after it.
CHANGE_FILE = "settings-change"
CHANGE_FRESH = 300                      # seconds such a result is still taken over
# MIN_LEVEL..DAY_LEVEL is the range the ambient script scales the backlight in, and the dimmed
# level is meant to be below the day level: neither is written above the day level.
CAPPED_BY_DAY = ("MIN_LEVEL", "DIM_LEVEL")
# What Home Assistant's forms take for the texts (the panel checks again, more narrowly).
SAFE_TEXT = "[^\"'`$\\\\]"


def setting_config(s, base):
    """The discovery config of one line of SETTINGS."""
    cfg = {"name": s.name, "icon": s.icon, "state_topic": f"{base}/{s.key}",
           "command_topic": f"{base}/{s.key}/set", "entity_category": "config"}
    if s.kind == "number":
        cfg.update({"min": s.low, "max": s.high, "step": 1,
                    "mode": "slider" if s.high - s.low <= 100 else "box"})
        if s.unit:
            cfg["unit_of_measurement"] = s.unit
    elif s.kind == "select":
        cfg["options"] = list(s.options)
    elif s.kind == "text":
        cfg.update({"mode": "text", "min": s.low, "max": s.high, "pattern": s.pattern})
    if s.kind == "switch":          # besides its state: what is stored, and what keeps it off (switch_said)
        cfg["json_attributes_topic"] = f"{base}/{s.key}/attributes"
    else:                           # MQTT discovery has no field for a description: an attribute that
        cfg.update(common.explained(cfg["state_topic"], s.says))    # comes with every state
    return cfg


def switch_said(s, cfg, base):
    """What a switch of SETTINGS says besides on or off. Its state is off while a lock or another
    switch keeps it from doing its job; ``stored`` is the choice that is kept for when it can
    again, and ``blocked_by`` the reason of switch_blocked ("" when nothing keeps it off)."""
    stored = setting_state(s, cfg)
    return {"explanation": s.says, "stored": stored,
            "blocked_by": switch_blocked(s, base, cfg) if stored == "ON" else ""}


def panel_model(generation, gangs):
    """What Brilliant calls the panel: "2nd Gen 3-Switch Panel". One without a wired switch is
    the Plug-In of the first generation and the PoE 2-Switch Panel of the second."""
    gen = {"i.MX6": "1st Gen", "i350": "2nd Gen"}[generation]
    if not gangs:
        return f"{gen} {'Plug-In' if generation == 'i.MX6' else 'PoE 2-Switch Panel'}"
    return f"{gen} {gangs}-Switch Panel"


def text_fits(s, value):
    """Whether ``value`` is one a text line of SETTINGS takes."""
    return (isinstance(value, str) and s.low <= len(value) <= s.high
            and bool(re.fullmatch(s.pattern, value)))


def night_motion(cfg, options):
    """What movement brings up at night where NIGHT_MOTION_SHOWS does not say, as ha-kiosk-display.sh
    has it: with MOTION_WAKE=always what it does by day, else nothing. ``options``: what this panel has."""
    if cfg.get("MOTION_WAKE") != "always":
        return "nothing"
    return cfg["MOTION_SHOWS"] if cfg.get("MOTION_SHOWS") in options else "kiosk"


def setting_state(s, cfg, base=None):
    """What one line of SETTINGS shows for the panel's settings ``cfg``: the value as its
    reader takes it, and the default where it is unset or not a value. With ``base`` (kiosk.env
    alone, where the privacy locks count from) a switch is on only where the feature is: not
    while a lock or another switch keeps it off (switch_blocked). None for a text that holds
    something its entity could not show (nothing is published then), unless it may be empty."""
    raw = cfg.get(s.var)
    if s.var in ("NIGHT_LEVEL", "NIGHT_PHOTO_LEVEL") and whole(raw, "", 0, s.high) == "":   # as ha-kiosk-display.sh
        raw = cfg.get("DAY_LEVEL") if s.var == "NIGHT_LEVEL" else \
            min(whole(cfg.get("DIM_LEVEL"), 4, 0, 15), whole(cfg.get("PHOTO_LEVEL"), 12, 0, 15), key=int)
    if s.kind == "number":
        if s.reader == "raw":
            return s.default if raw is None else raw
        if s.reader == "capture":
            return common.env_int(raw, s.default, s.low, s.high)
        if s.reader == "zero_or":
            return str(common.zero_or(raw, int(s.default), least_over_zero(s), s.high))
        return whole(raw, s.default, s.low, s.high)
    if s.kind == "select":
        if s.reader == "nearest":
            try:
                number = float(raw)
            except (TypeError, ValueError):
                return s.default
            return min(s.options, key=lambda option: abs(float(option) - number))
        if s.reader == "capture":       # clamped first, as _live_config does
            raw = common.env_int(raw, s.default, int(s.options[0]), int(s.options[-1]))
        if s.var == "NIGHT_MOTION_SHOWS" and raw not in MOTION_BRINGS:
            return night_motion(cfg, s.options)
        if s.var == "NIGHT_MOTION_SHOWS" and raw not in s.options:
            return "kiosk"              # what a first-generation panel takes the last one for
        if s.var == "STOCK_ART" and raw == "off":
            raw = "color"               # nothing to show yet, on black: see _leave_stock_art_off
        return raw if raw in s.options else s.default
    if s.kind == "text":
        value = s.default if raw is None else raw
        return value if text_fits(s, value) else "" if text_fits(s, "") else None
    if s.reader == "word":              # ha-kiosk-display.sh: off|0
        return "OFF" if raw in ("off", "0") else "ON"
    if s.reader == "unless_off":        # Screensaver.qml: off for a deny word, else on
        return "OFF" if re.match(r"(0|off|false|no)\b", str(raw or ""), re.I) else "ON"
    if (s.default if raw is None else raw) != "1":
        return "OFF"
    return "OFF" if base is not None and switch_blocked(s, base, cfg) else "ON"


def setting_value(s, payload, cfg):
    """The value to write for a command to one line of SETTINGS, or None when it is not one.
    A number is kept within its range; raises ValueError / OverflowError for anything else.
    ``cfg`` is the panel's settings now (what a "word" switch leaves as it is)."""
    if s.kind == "number":
        number = max(s.low, min(s.high, int(float(payload))))
        return str(common.zero_or(number, 0, least_over_zero(s), s.high) if s.reader == "zero_or" else number)
    if s.kind == "select":
        return payload if payload in s.options else None
    if s.kind == "text":
        return payload if text_fits(s, payload) else None
    payload = payload.upper()           # a switch has always taken `on` and `off` as well
    if s.reader == "word" and payload in ("ON", "OFF"):
        return "off" if payload == "OFF" else s.default if setting_state(s, cfg) == "OFF" else cfg.get(s.var, s.default)
    return {"ON": "1", "OFF": "0"}.get(payload)


def _flag(cfg, var):
    return str(cfg.get(var, "")).strip() == "1"


def unit_wanted(unit, base, cfg):
    """Whether an opt-in unit is to run, by the rules of install-local.sh's start(): ``cfg`` is
    kiosk.env with overrides.env on top, ``base`` kiosk.env alone (the privacy locks count
    from there only). None for a unit that always runs (the UI, the display service)."""
    flag = functools.partial(_flag, cfg)
    mic, camera = not common.denied(base.get("ALLOW_MIC")), not common.denied(base.get("ALLOW_CAMERA"))
    if unit == VOICE_UNIT:
        return flag("KIOSK_VOICE") and mic
    if unit == INTERCOM_UNIT:
        return flag("KIOSK_INTERCOM")
    if unit == CAPTURE_UNIT:
        return flag("KIOSK_CAPTURE") and (mic or (flag("CAPTURE_VIDEO") and camera))
    if unit == SLIDERS_UNIT:
        return any(str(cfg.get(f"SLIDER_TARGET_{n}", "")).strip() for n in range(1, MAX_STRIPS + 1))
    return None


def switch_blocked(s, base, cfg):
    """Why a switch of SETTINGS would do nothing while it is on ("" when it would do its job):
    its privacy lock, or what its service needs besides. ``cfg`` is kiosk.env with overrides.env
    on top, ``base`` kiosk.env alone. Switching it on is refused for that reason, and it is
    shown as off for as long as the reason holds."""
    flag = functools.partial(_flag, cfg)
    if s.lock and common.denied(base.get(s.lock)):
        return f"locked_by_{s.lock.lower()}"
    if s.var == "KIOSK_CAPTURE" and not unit_wanted(CAPTURE_UNIT, base, {**cfg, s.var: "1"}):
        return "microphone_locked_and_camera_off"   # install-local.sh would not start the unit
    if (s.var in ("CAPTURE_LIVE_STILL_MOTION", "CAPTURE_LIVE_STILL_ALWAYS")
            and str(cfg.get("CAPTURE_LIVE_STILL_SECS") or "0").strip() == "0"):
        return "camera_still_every_is_0"
    if s.var == "CAPTURE_LIVE_VIEW":                # _live_config in ha-kiosk-capture.py
        if not flag("KIOSK_CAPTURE"):
            return "capture_is_off"
        if not flag("CAPTURE_VIDEO"):
            return "capture_camera_is_off"
    return ""


# Brilliant's own firmware updater (OTA). Experimental: switched off, a firmware update can no
# longer replace the system files the kiosk lives in, and the panel gets no Brilliant fixes.
UPDATE_UNIT = "update_manager.service"
UPDATE_UNIT_FILE = f"/etc/systemd/system/{UPDATE_UNIT}"
UPDATE_WANTED = f"/etc/systemd/system/multi-user.target.wants/{UPDATE_UNIT}"


def firmware_updates_disabled():
    """"ON" while Brilliant's firmware updater is disabled in systemd, else "OFF", read from its
    unit files (no command is run for it); None on a panel without that unit."""
    if not os.path.exists(UPDATE_UNIT_FILE):
        return None
    return "OFF" if os.path.lexists(UPDATE_WANTED) else "ON"


def unit_commands(unit, base, cfg):
    """The systemctl calls that apply a changed setting to ``unit``. Every word is fixed here:
    nothing that came over MQTT is ever part of a command. An opt-in unit gets what
    install-local.sh's start() does for it (enable and restart, or disable and stop).

    The slider unit gives up after five starts in two minutes (StartLimitBurst), and systemd
    counts these restarts too: setting up three strips takes more. ``reset-failed`` clears that
    count first, so the restart is not refused; a worker that keeps failing still stops at five."""
    wanted = unit_wanted(unit, base, cfg)
    if unit == UI_UNIT:
        # The bridge, and so this service, is part of the UI's unit (PartOf) and is restarted
        # with it: the call must not wait for a job that stops its own caller. Always last.
        return [["systemctl", "--no-block", "restart", unit]]
    if wanted is None:
        return [["systemctl", "restart", unit]]
    if wanted:
        clear = [["systemctl", "reset-failed", unit]] if unit == SLIDERS_UNIT else []
        return [["systemctl", "enable", unit], *clear, ["systemctl", "restart", unit]]
    return [["systemctl", "disable", "--now", unit]]


def change_taken_over(path, now):
    """The result a service left in ``path`` before it restarted the UI, and with it itself:
    ("applied", entity key, "") when the file is one this service writes and at most
    CHANGE_FRESH seconds old, else ("none", "", ""). The file is removed either way."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        os.unlink(path)
        if (data["entity"] in SETTING_BY_KEY or data["entity"] == BATCH_KEY) and 0 <= now - float(data["at"]) <= CHANGE_FRESH:
            return "applied", data["entity"], ""
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return "none", "", ""


def with_load_name(names, n, name):
    """LOAD_NAMES with entry ``n`` (gangbox order) set to ``name``; the other entries stay."""
    given = [x.strip() for x in str(names or "").split(",")]
    given += [""] * (n + 1 - len(given))
    given[n] = name
    while given and not given[-1]:
        given.pop()
    return ",".join(given)


def load_name_at(names, n):
    """Entry ``n`` of LOAD_NAMES as the "Name for load #<n>" text shows it ("" = the default name)."""
    given = [x.strip() for x in str(names or "").split(",")]
    name = given[n] if n < len(given) else ""
    return name if common.load_name(name) else ""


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
        self.own_wake_score = None      # the panel's own motion threshold (_poll_motion)
        self.motion_until = 0.0
        self.peripherals = set()
        self.gangboxes = [0]
        self.next_diag = 0.0
        self.stock_art_settled = False
        # KIOSK_MQTT=kiosk: another integration (e.g. brilliant-mqtt) publishes the panel itself
        # (wired load, power, motion, diagnostics); we publish only what the kiosk owns and join
        # that integration's HA device through MQTT_DEVICE_ID.
        self.kiosk_only = str(env.get("KIOSK_MQTT", "1")).strip().lower() == "kiosk"
        self.device_id = str(env.get("MQTT_DEVICE_ID", "")).strip()
        self.batch = None                   # the units several settings in one command restart
        self.change = change_taken_over(self._change_file(), time.time())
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
        self.c.publish(topic, json.dumps(common.explain(key, payload)), retain=True)

    # Entities another integration owns in KIOSK_MQTT=kiosk mode (component, key prefix), besides
    # the wired lights.
    PANEL_OWNED = (("sensor", "load_power"), ("sensor", "load_temperature"),
                   ("sensor", "faceplate_temperature"), ("sensor", "cpu_temperature"),
                   ("sensor", "firmware_version"), ("sensor", "boot_time"), ("sensor", "min_dim_level"),
                   ("sensor", "max_dim_level"), ("sensor", "dimming_edge"), ("sensor", "dim_calibration"),
                   ("binary_sensor", "homekit_paired"), ("binary_sensor", "homekit_enabled"),
                   ("sensor", "shelly_ble"), ("binary_sensor", "motion"))

    def _withdraw_panel_owned(self):
        """Remove our retained discovery for panel entities (switching from full to kiosk mode)."""
        self._withdraw_lights(())
        for comp, key in self.PANEL_OWNED:
            for n in self.gangboxes or [0]:
                k = key + (gb_suffix(n)[0] if key in ("load_power", "load_temperature", "min_dim_level",
                                                      "max_dim_level", "dimming_edge", "dim_calibration") else "")
                topic = f"{self.disc}/{comp}/{self.node}/{k}/config"
                self.c.publish(topic, "", retain=True)
                topics.discard(topic)   # the other integration owns it now: never withdraw it again

    def _withdraw_lights(self, keep):
        """Remove our retained discovery for the wired lights, except those of the loads in
        ``keep``: the light of the bridge's own load, of the gangboxes the panel has now, and
        any this panel recorded publishing earlier (a load that is gone, or one that Brilliant
        now runs always-on: HA is never left a switch that cuts a smart bulb's power)."""
        prefix = f"{self.disc}/light/{self.node}/"
        recorded = {t[len(prefix):-len("/config")] for t in common.read_topics(topics.path)
                    if t.startswith(prefix) and t.endswith("/config")}
        keys = {"load"} | {light_key(n) for n in self.gangboxes} | set(filter(RECORDED_LIGHT.fullmatch, recorded))
        for key in sorted(keys - {light_key(n) for n in keep}):
            topic = f"{prefix}{key}/config"
            self.c.publish(topic, "", retain=True)
            topics.discard(topic)

    lights = {}              # the loads that can be switched: {load number: has a level}
    lights_unread = set()    # loads whose variables could not be read at the last discovery
    lights_known = None      # the last discovery read the panel's peripherals (None: none yet)
    lights_failing = set()   # lights whose state could not be published at the last poll
    next_lights = 0.0        # when the poll loop may next read the loads again (_retry_lights)
    strips = 0               # physical touch sliders offered to Home Assistant (_slider_strips)
    gangs = 0                # the panel's gangs: the highest gangbox number + 1
    named = ()               # gangbox numbers of the loads with a "Name for load #<n>" text
    change = ("none", "", "")   # "Last settings change": state, entity key, reason
    retained_said = ()       # entity keys whose retained command was already logged
    command_key = ""         # the entity whose command is being handled (_setting_command)

    def _read_peripherals(self):
        """Read the panel's peripherals and, of its wired loads, which can be switched
        (self.lights): a load with `on`. Brilliant runs an always-on (smart bulb) load without
        that variable, or without the peripheral.

        A read that fails keeps what was known: all of it when the panel's peripherals cannot
        be listed, and the one load whose variables cannot be read (lights_unread; _retry_lights
        asks again). Before the first read, what is known is the bridge's own load, as a dimmer:
        no failed read takes away the light of a panel, and none is withdrawn on its strength."""
        load = primary_load()
        known = self.lights if self.lights_known is not None else {load_number(load): True}
        try:
            peripherals = set(self.control.peripherals())
            if not peripherals:
                raise RuntimeError("the panel lists no peripherals")
        except Exception as e:
            print(f"mqtt: peripheral list: {e}", flush=True)
            self.lights, self.lights_known = known, False
            return
        self.peripherals = peripherals
        numbers = {load_number(p) for p in peripherals if GANGBOX.fullmatch(p) or p == load}
        lights, unread = {}, set()
        for n in sorted(numbers, key=lambda n: -1 if n is None else n):
            try:
                variables = self.control.variables(load_peripheral(n))
            except Exception as e:
                print(f"mqtt: {load_peripheral(n)}: {e}", flush=True)
                unread.add(n)
                if n in known:
                    lights[n] = known[n]
                continue
            if "on" in variables:
                lights[n] = "intensity" in variables
        self.lights, self.lights_unread, self.lights_known = lights, unread, True

    def _retry_lights(self):
        """Read the panel's loads again from the poll loop while the last discovery could not
        read them all, or a light's state can no longer be published, and send the discovery
        again when that changes anything. Discovery otherwise runs only when MQTT connects or
        Home Assistant starts: without this, one failed bus read at start left the loads'
        lights shown in Home Assistant (their retained configs) but dead until then. At most
        once per DIAG_SECS, so a load that stays unreadable costs little."""
        if self.lights_known is None:       # no discovery yet: that reads them first
            return
        if self.lights_known and not self.lights_unread and not self.lights_failing & set(self.lights):
            return
        if time.time() < self.next_lights:
            return
        self.next_lights = time.time() + self._diag_secs()

        def seen():
            return self.lights_known, dict(self.lights), set(self.lights_unread), set(self.peripherals)
        before = seen()
        self._read_peripherals()
        if seen() != before:
            self.publish_discovery()

    mesh = {}                # the switches without a screen this panel serves now: {id: (name, has a level)}
    mesh_offered = False     # whether it offers to serve them
    mesh_fails = 0           # looks in a row at which they could not be read
    mesh_connected = 0.0     # when the broker last took this panel (time.monotonic())
    mesh_again = 0.0         # when what there is gets said again
    mesh_beat = 0.0          # when it last said that it offers
    mesh_missed = None       # {id: good looks in a row it was missing from}
    mesh_wait = 0.0          # a panel that cannot read them looks again at this time, not every second
    peers_online = None      # {panel: connected?}, as the panels' availability says
    peers_offer = None       # {panel: when its offer was last heard}

    @property
    def root(self):
        return self.base.rsplit("/", 1)[0]      # MQTT_BASE

    @property
    def mroot(self):
        return f"{self.root}/mesh"

    def _mesh_peers(self):
        if self.peers_online is None:
            self.peers_online, self.peers_offer = {}, {}
        return self.peers_online, self.peers_offer

    # Brilliant's switches without a screen belong to the home, and every panel reaches them over
    # Bluetooth mesh. Home Assistant gets one light for each (a switch for a Smart Plug, which may
    # feed anything), whichever panel serves it. Every panel that can says every MESH_BEAT seconds
    # that it offers to (<MQTT_BASE>/mesh/offers/<node>), and the first by name of those that are
    # connected and were heard of late does it (mesh_server).
    # A panel that leaves is known by its availability (the broker's last will), one that hangs by
    # its silence, and the next takes over. The light is available while the serving panel is
    # connected and <MQTT_BASE>/mesh/availability says someone serves.
    # MESH_LIGHTS=off in a panel's settings file keeps that panel out of it.
    def _mesh_offer(self, yes, now):
        if self.mesh_offered != yes or (yes and now - self.mesh_beat >= MESH_BEAT):
            self.mesh_offered, self.mesh_beat = yes, now
            self.c.publish(f"{self.mroot}/offers/{self.node}", "1" if yes else "", retain=True)

    def _mesh_turn(self, now):
        """(whether this panel serves them now, whether another connected panel offers to)."""
        peers_online, peers_offer = self._mesh_peers()
        online = {**peers_online, self.node: True}
        offers = {n for n, heard in list(peers_offer.items()) if n != self.node and now - heard < MESH_STALE}
        others = any(online.get(n) for n in offers)
        if self.mesh_offered:
            offers.add(self.node)
        return mesh_server(online, offers) == self.node, others

    def _mesh_topic(self, i, kind):
        return f"{self.disc}/{'switch' if kind == 'plug' else 'light'}/brilliant_mesh/{i}/config"

    def _mesh_config(self, i, name, kind):
        # A plug has the topics of a light: the same words go both ways.
        plug = {"name": name, "device_class": "outlet", "value_template": "{{ value_json.state }}",
                "state_on": "ON", "state_off": "OFF", "payload_on": '{"state": "ON"}', "payload_off": '{"state": "OFF"}'}
        return {"unique_id": f"brilliant_mesh_{i}", **(plug if kind == "plug" else json_light(name, kind == "dimmer")),
                "state_topic": f"{self.mroot}/{i}/state", "command_topic": f"{self.mroot}/{i}/set",
                # Available while the panel that serves it is connected, and one does serve.
                "availability": [{"topic": f"{self.base}/availability"}, {"topic": f"{self.mroot}/availability"}],
                "availability_mode": "all",
                "device": {"identifiers": ["brilliant_screenless_switches"], "name": "Brilliant switches",
                           "manufacturer": "Brilliant"}}

    def _mesh_retire(self):
        """What a panel published for them before they were shared: its own lights, and its switch."""
        self._withdraw_recorded("light", MESH_KEY, set())
        self._withdraw_recorded("switch", re.compile("mesh_lights"), set())
        self.mesh_again = 0.0       # and what there is now is said again (Home Assistant may have restarted)

    def _mesh_leave(self, others):
        """Stop serving them. With no other panel to take over, their lights say so: unavailable."""
        if self.mesh and not others:
            self.c.publish(f"{self.mroot}/availability", "offline", retain=True)
        self.mesh, self.mesh_missed = {}, None

    def _poll_mesh(self, cfg=None):
        now = time.monotonic()
        if now - self.mesh_connected < MESH_SETTLE:
            return                      # the others' words are still arriving
        cfg = self._settings() if cfg is None else cfg
        wanted = not self.kiosk_only and str(cfg.get("MESH_LIGHTS", "")).strip().lower() != "off"
        serving, others = self._mesh_turn(now)
        if not wanted:
            self._mesh_offer(False, now)
            self._mesh_leave(others)
            return
        if self.mesh_offered and not serving:
            self._mesh_offer(True, now)     # still there, should the serving panel go
            self._mesh_leave(True)          # another panel's turn
            return
        if not self.mesh_offered and now < self.mesh_wait:
            return
        try:
            found = mesh_switches(self.control.mesh())
            if not found:
                raise LookupError("none found")     # the bus has none to show just now: not "all were removed"
        except Exception as e:  # noqa: BLE001 - said once; after MESH_FAILS another panel gets the turn
            if not self.mesh_fails:
                print(f"mqtt: switches without a screen: {e}", flush=True)
            self.mesh_fails += 1
            if self.mesh_fails >= MESH_FAILS:
                self._mesh_offer(False, now)
                self._mesh_leave(others)
                self.mesh_wait = now + MESH_STALE
            return
        self.mesh_fails = 0
        offered = self.mesh_offered
        self._mesh_offer(True, now)
        if not offered:                 # it reads them: in line, and it serves from the next look on if it is its turn
            return
        # One that a look does not show stays for MESH_GONE looks: only then was it taken out of the home.
        missed = self.mesh_missed if self.mesh_missed is not None else {}
        for i in set(self.mesh) - set(found):
            missed[i] = missed.get(i, 0) + 1
        gone = {i for i, n in missed.items() if n >= MESH_GONE}
        self.mesh_missed = {i: n for i, n in missed.items() if i not in found and i not in gone}
        kept = {i: self.mesh[i] for i in self.mesh_missed if i in self.mesh}
        switches = {**kept, **{i: (name, kind) for i, (name, kind, _state) in found.items()}}
        if switches != self.mesh or now >= self.mesh_again:
            for i, (name, kind) in switches.items():
                self.c.publish(self._mesh_topic(i, kind), json.dumps(self._mesh_config(i, name, kind)), retain=True)
                self.last.pop(f"//mesh/{i}", None)
            self.c.publish(f"{self.mroot}/availability", "online", retain=True)
            self.mesh_again = now + MESH_REFRESH
        for i in gone:
            self.c.publish(self._mesh_topic(i, self.mesh[i][1]), "", retain=True)
        self.mesh = switches
        for i, (_name, _kind, state) in found.items():
            if self.last.get(f"//mesh/{i}") != state:
                self.last[f"//mesh/{i}"] = state
                self.c.publish(f"{self.mroot}/{i}/state", state, retain=True)

    def _cfg_light(self, key, name, has_level):
        """A wired load as a JSON light. An on/off switch (relay gang, no `intensity`) is offered
        without a brightness slider."""
        self._cfg("light", key, {**json_light(name, has_level),
                                 "state_topic": f"{self.base}/{key}/state",
                                 "command_topic": f"{self.base}/{key}/set"})

    def publish_discovery(self):
        b = self.base
        self._read_peripherals()
        self.gangboxes = sorted(int(m.group(1)) for m in map(GANGBOX.fullmatch, self.peripherals) if m)
        if not self.gangboxes and not self.lights_known:
            self.gangboxes = [0]        # not read yet: a panel has a load until it is known to have none
        if self.kiosk_only:
            self._withdraw_panel_owned()
            self._mesh_retire()
            self._publish_kiosk_entities()
            return
        # A light for each wired load that can be switched, each with its own topics.
        for n, has_level in self.lights.items():
            self._cfg_light(light_key(n), light_name(n, self.env.get("LOAD_NAMES")), has_level)
        if self.lights_known:
            self._withdraw_lights(set(self.lights) | self.lights_unread)
        self._mesh_retire()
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
        # With "Night source" entity the clock still decides while Home Assistant does not answer
        # about the entity: this says which of the two it is, so that it can be seen from there.
        self._cfg("sensor", "night_decided_by", {"name": "Night decided by", "icon": "mdi:weather-night",
                                                 "entity_category": "diagnostic", "device_class": "enum",
                                                 "options": NIGHT_DECIDERS,
                                                 "state_topic": f"{b}/night_decided_by",
                                                 "json_attributes_topic": f"{b}/night_decided_by/attributes"})
        for s in self.offered.values():
            self._cfg(s.kind, s.key, setting_config(s, b))
        self._publish_sliders()
        self._publish_load_names()
        self._cfg("sensor", "settings_change", {"name": "Last settings change", "icon": "mdi:cog-sync",
                                                "entity_category": "diagnostic", "device_class": "enum",
                                                "options": CHANGE_STATES,
                                                "state_topic": f"{b}/settings_change",
                                                "json_attributes_topic": f"{b}/settings_change/attributes"})
        # On and off meant the opposite under its first key: that entity goes, its meaning is not reused.
        old = f"{self.disc}/switch/{self.node}/firmware_updates/config"
        if old in common.read_topics(topics.path):
            self.c.publish(old, "", retain=True)
            topics.discard(old)
        if firmware_updates_disabled() is not None:
            self._cfg("switch", "firmware_updates_disabled", {
                "name": "Disable firmware updates (experimental)", "icon": "mdi:cloud-off-outline",
                "state_topic": f"{b}/firmware_updates_disabled",
                "command_topic": f"{b}/firmware_updates_disabled/set", "entity_category": "config"})
        self._cfg("sensor", "panel_generation", {"name": "Panel generation", "icon": "mdi:tablet",
                                                 "entity_category": "diagnostic", "device_class": "enum",
                                                 "options": ["i350", "i.MX6"],
                                                 "state_topic": f"{b}/panel_generation",
                                                 "json_attributes_topic": f"{b}/panel_generation/attributes"})
        self.last.pop("panel_generation/attributes", None)
        self.wired = sorted(set(self._wired_names(switchable=True).values()))
        self._publish_panel()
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

    # ---------- touch sliders and load names ----------
    def _withdraw_recorded(self, component, pattern, keep):
        """Remove our retained discovery for the entities of ``component`` whose key matches
        ``pattern`` and is not in ``keep``: only those this panel recorded publishing."""
        prefix = f"{self.disc}/{component}/{self.node}/"
        for topic in sorted(common.read_topics(topics.path)):
            key = topic[len(prefix):-len("/config")] if topic.startswith(prefix) else ""
            if pattern.fullmatch(key) and key not in keep:
                self.c.publish(topic, "", retain=True)
                topics.discard(topic)

    strips_said = 0         # num_cap_touch_sliders of hardware_peripheral, once it was read

    def _slider_strips(self):
        """(strips, gangs): how many physical touch sliders Home Assistant is offered, and how many
        gangs the panel has. As many strips as the panel says it has (a plug-in panel has two and
        no gang at all), else one per gang; on a panel that has the strips' input device, and no
        more than the slider service can read: one per entry of SLIDER_SLOTS (four by default)."""
        numbers = [int(m.group(1)) for m in map(GANGBOX.fullmatch, self.peripherals) if m]
        gangs = max(numbers) + 1 if numbers else 0
        try:
            slots = len([int(x) for x in str(self.env.get("SLIDER_SLOTS") or "1,2,3,4").split(",")])
        except ValueError:
            slots = 0
        if not common.slider_strips_present():
            return 0, gangs
        try:
            self.strips_said = int(self.control.variables("hardware_peripheral")["num_cap_touch_sliders"])
        except Exception:       # not said, or not readable just now: what was said before, if anything
            pass
        return min(self.strips_said or gangs, slots, MAX_STRIPS), gangs

    wired = ()
    motion_strength = None      # not read yet

    @property
    def generation(self):
        """The panel's hardware: the second generation has the finer backlight."""
        return "i350" if common.backlight_max(BL) > common.LEVEL_MAX else "i.MX6"

    @property
    def offered(self):
        """The lines of SETTINGS this panel has, by key."""
        offered = FIRST_GEN_SETTINGS if self.generation == "i.MX6" else SETTING_BY_KEY
        if common.slider_strips_present():
            return offered
        return {key: s for key, s in offered.items() if key not in SLIDER_ONLY}

    def _publish_panel(self):
        """For the pages in Home Assistant, what the panel knows of itself: what a strip can be set
        to besides a Home Assistant light (Brilliant's own names), whether it says how strong a
        movement is, how many wired switches it has (one gang box each, whether or not Brilliant
        lets it be switched; none on a panel that only plugs in), what Brilliant calls it, the
        dashboard its screens are made from, and what else its screens go by."""
        more = {} if self.motion_strength is None else {"motion_strength": self.motion_strength}
        if self.peripherals:            # read from the panel: before that nothing is known
            more["gangs"] = sum(1 for name in self.peripherals if GANGBOX.fullmatch(name))
            more["model"] = panel_model(self.generation, more["gangs"])
        dashboard = re.match(r"[A-Za-z0-9_-]+", str(self.env.get("LAYOUT_DASHBOARD") or ""))
        # KIOSK_MODE=web shows Home Assistant's own pages: no screen of it is made from a dashboard.
        if dashboard and str(self.env.get("KIOSK_MODE") or "native").strip().lower() != "web":
            more["dashboard"] = dashboard.group(0)
        more.update(self._screen_facts())
        self._pub("panel_generation/attributes", json.dumps({"wired_loads": list(self.wired), **more}))

    def _screen_facts(self):
        """What only kiosk.env knows of the screens, for the preview of them in Home Assistant: the
        entities shown as this panel's own switches, that there is no weather sky or Security tab,
        and which of the alarm and the locks the panel may show. Read as the UI and the bridge do."""
        env = {k: str(self.env.get(k) or "").strip() for k in (
            "LOAD_ENTITY", "LOAD_ENTITIES", "WEATHER_FX", "SECURITY_TAB", "SECURITY_ACCESS", "SECURITY_DEVICES")}
        loads = [e.strip() for e in f"{env['LOAD_ENTITY']},{env['LOAD_ENTITIES']}".split(",")]
        facts = {"load_entities": sorted({e for e in loads if re.fullmatch(r"[a-z_]+\.[A-Za-z0-9_]+", e)})}
        if env["WEATHER_FX"].lower().startswith("off"):
            facts["weather_sky"] = "off"
        no_access = env["SECURITY_ACCESS"].lower() == "off"
        if no_access:
            facts["security"] = "off"
        if no_access or re.match(r"(0|off|false|no)\b", env["SECURITY_TAB"], re.I):
            facts["security_tab"] = "off"
        devices = [d.strip().lower() for d in env["SECURITY_DEVICES"].split(",") if d.strip()]
        if devices:
            facts["security_devices"] = devices
        return facts

    def _publish_sliders(self):
        b = self.base
        self.strips, self.gangs = self._slider_strips()
        keep = {"text": set(), "select": set()}
        for n in range(1, self.strips + 1):
            for kind, name, icon, most, pattern in (
                    ("target", f"Slider {n} controls", "mdi:gesture-swipe-vertical", 255,
                     f"{SAFE_TEXT}*"),
                    ("feed", f"Slider {n} feed", "mdi:power-plug-outline", common.LOAD_LABEL_MAX,
                     f"{SAFE_TEXT}*")):
                if kind == "feed" and not self.gangs:
                    continue                    # no wired load that could power a bulb
                key = f"slider_{kind}_{n}"
                keep["text"].add(key)
                self._cfg("text", key, {"name": name, "icon": icon, "mode": "text", "min": 0,
                                        "max": most, "pattern": pattern,
                                        "state_topic": f"{b}/{key}", "command_topic": f"{b}/{key}/set",
                                        "entity_category": "config"})
            if not self.gangs:
                continue
            key = f"slider_gang_{n}"
            keep["select"].add(key)
            self._cfg("select", key, {"name": f"Slider {n} gang", "icon": "mdi:numeric",
                                      "options": [str(g) for g in range(1, self.gangs + 1)],
                                      "state_topic": f"{b}/{key}", "command_topic": f"{b}/{key}/set",
                                      "entity_category": "config"})
        # Never withdrawn on the strength of a failed bus read.
        if self.lights_known and (self.gangs or self.strips_said or not common.slider_strips_present()):
            for component, keys in keep.items():
                self._withdraw_recorded(component, SLIDER_KEY, keys)

    def _publish_load_names(self):
        """A "Name for load #<n>" text for every load that has a light of this panel."""
        loads = () if self.kiosk_only else (n for n in self.lights if n is not None)
        self.named = tuple(sorted(n for n in loads if n < LOAD_NAME_LOADS))
        for n in self.named:
            key = f"load_name_{n}"
            self._cfg("text", key, {"name": f"Name for load #{n + 1}", "icon": "mdi:rename", "mode": "text",
                                    "min": 0, "max": common.LOAD_NAME_MAX, "pattern": f"{SAFE_TEXT[:-1]},]*",
                                    "state_topic": f"{self.base}/{key}",
                                    "command_topic": f"{self.base}/{key}/set",
                                    "entity_category": "config"})
        if self.kiosk_only:         # the other integration owns the lights, and their names
            self._withdraw_recorded("text", LOAD_NAME_KEY, ())
        elif self.lights_known:     # as for the lights: not on the strength of a failed read
            keep = {f"load_name_{n}" for n in set(self.named) | set(self.lights_unread)}
            self._withdraw_recorded("text", LOAD_NAME_KEY, keep)

    def _settings(self):
        """The panel's settings right now: kiosk.env with overrides.env on top."""
        return {**read_env(KIOSK_ENV), **read_env(OVERRIDES)}

    def _wired_names(self, switchable=False):
        """{gang (1 = the first): the name Brilliant shows for its load}, read from the bus now.
        With ``switchable`` only the loads that can be switched: an always-on (smart bulb) load
        has no `on`, and the slider service stops every strip when one is set to drive it."""
        names = {}
        for p in sorted(self.peripherals):
            m = GANGBOX.fullmatch(p)
            if not m:
                continue
            try:
                variables = self.control.variables(p)
            except Exception as e:  # noqa: BLE001 - a load that cannot be read is not a choice
                print(f"mqtt: {p}: {e}", flush=True)
                continue
            label = str(variables.get("display_name", "")).strip()
            if label and ("on" in variables or not switchable):
                names[int(m.group(1)) + 1] = label
        return names

    # ---------- commands for SETTINGS, the strips and the load names ----------
    def _write(self, values, restart):
        """Write settings that passed their checks, unless that is what the panel has already."""
        cfg = self._settings()
        if all(cfg.get(var, "") == value for var, value in values.items()):
            return "unchanged", ""
        failed = []
        if self.batch is not None:      # one of several: they restart what they need once, at the end
            self.batch.update(restart)
            restart = ()
        try:
            done = set_overrides(values, restart, failed, self._hand_over)
        except OSError as e:        # /var full or read-only: nothing changed, nothing was restarted
            print(f"mqtt: {OVERRIDES}: {e}", flush=True)
            if any(read_env(OVERRIDES).get(var) != value for var, value in values.items()):
                return "refused", "not_written"
            done = failed.append(["systemctl"]) or True     # written, but systemctl did not start
        if done is None:
            return "refused", "unsafe_value"
        self.env.update(values)     # what this service itself reads (LOAD_NAMES, MOTION_CLEAR_SECS)
        if failed:                  # written, but systemctl refused: the service has the old value
            print(f"mqtt: {' '.join(failed[0])}: failed", flush=True)
            return "applied", "restart_failed"
        return "applied", ""

    def _change_file(self):
        return os.path.join(os.path.dirname(OVERRIDES), CHANGE_FILE)

    def _hand_over(self):
        """Called once the settings are written and before the UI is restarted, which ends this
        service too: say "applied" now, and leave it for the service that starts next, which
        would otherwise show "none" (change_taken_over)."""
        self.change = ("applied", self.command_key, "")
        self._publish_change()
        try:
            with open(self._change_file() + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"at": time.time(), "entity": self.command_key}, f)
            os.replace(self._change_file() + ".tmp", self._change_file())
        except OSError as e:
            print(f"mqtt: settings change not handed over: {e}", flush=True)

    def _set_setting(self, s, payload):
        cfg = self._settings()
        value = setting_value(s, payload, cfg)
        if value is None:
            return "refused", s.refusal or "not_an_option"
        base, restart = read_env(KIOSK_ENV), s.restart
        if s.kind == "switch":
            after = {**cfg, s.var: value}
            why = switch_blocked(s, base, after)
            if value == "1" and why:
                return "refused", why
            if UI_UNIT in restart and setting_state(s, cfg, base) == setting_state(s, after, base):
                # The feature is as much on or off as it was: the UI has nothing new to see.
                restart = tuple(unit for unit in restart if unit != UI_UNIT)
        if s.var in CAPPED_BY_DAY:
            value = str(min(int(value), int(whole(cfg.get("DAY_LEVEL"), 15, 1, 15))))
        values = {s.var: value}
        if "NIGHT_MOTION_SHOWS" not in cfg:
            has = self.offered["night_motion_shows"].options
            night = night_motion(cfg, has)
            if night != night_motion({**cfg, **values}, has):
                values["NIGHT_MOTION_SHOWS"] = night    # a choice for the day leaves the night alone
        return self._write(values, restart)

    def _set_slider(self, kind, n, payload):
        if n > self.strips:
            return "refused", "no_such_strip"
        cfg = self._settings()

        def now(part):
            return str(cfg.get(f"SLIDER_{part}_{n}", "")).strip()
        var = f"SLIDER_{kind.upper()}_{n}"
        if kind == "gang":
            if payload not in [str(g) for g in range(1, self.gangs + 1)]:
                return "refused", "not_an_option"
            # With a wired load named for the strip, only a gang that carries that name: on any
            # other the slider service stops ("Circuit assignment has changed").
            label = now("FEED") or ("" if common.light_entity_id(now("TARGET")) else now("TARGET"))
            if label and self._wired_names(switchable=True).get(int(payload)) != label:
                return "refused", "not_the_gang_of_that_load"
            return self._write({var: payload}, (SLIDERS_UNIT,))
        if payload == "" or (kind == "target" and common.light_entity_id(payload)):
            return self._write({var: payload}, (SLIDERS_UNIT,))
        if kind == "feed" and not common.light_entity_id(now("TARGET")):
            return "refused", "target_is_not_a_light"   # the slider service stops on such a pair
        # A wired load: the name Brilliant shows for one of this panel's loads, and its gang.
        if payload not in self._wired_names().values() or not common.load_label(payload):
            return "refused", "not_a_load_of_this_panel"
        on_gangs = [str(g) for g, label in sorted(self._wired_names(switchable=True).items())
                    if label == payload]
        if not on_gangs:            # always-on: the slider service would stop every strip
            return "refused", "not_a_switchable_load"
        gang = now("GANG") or str(n)
        values = {var: payload, f"SLIDER_GANG_{n}": gang if gang in on_gangs else on_gangs[0]}
        if kind == "target" and now("FEED"):
            values[f"SLIDER_FEED_{n}"] = ""             # a feed only goes with a light
        return self._write(values, (SLIDERS_UNIT,))

    def _set_load_name(self, n, payload):
        if n not in self.named:
            return "refused", "no_such_load"
        if not common.load_name(payload):
            return "refused", "not_a_name"
        outcome = self._write({"LOAD_NAMES": with_load_name(self._settings().get("LOAD_NAMES"), n, payload)}, ())
        if outcome[0] == "applied":
            self.publish_discovery()    # the light's name is part of its discovery config
        return outcome

    def _setting_command(self, key, topic, payload):
        """Handle a command for the entity ``key`` when that is one of SETTINGS, a touch slider
        or a load name."""
        slider, named = SLIDER_KEY.fullmatch(key), LOAD_NAME_KEY.fullmatch(key)
        if not (key in self.offered or slider or named):
            return
        self.command_key = key
        outcome, why = self._change_setting(key, slider, named, payload)
        if outcome == "refused":
            print(f"mqtt: {topic}: refused ({why}), the old value stays", flush=True)
        self.change = (outcome, key, why)
        self.last.pop(key, None)            # say the value again, also after a refusal

    def _change_setting(self, key, slider, named, payload):
        try:
            if slider:
                outcome, why = self._set_slider(slider.group(1), int(slider.group(2)), payload)
            elif named:
                outcome, why = self._set_load_name(int(named.group(1)), payload)
            else:
                outcome, why = self._set_setting(self.offered[key], payload)
        except (ValueError, OverflowError):
            outcome, why = "refused", "not_a_number"
        return outcome, why

    def _settings_command(self, topic, payload):
        """Several of SETTINGS in one command, a JSON object {entity: value as its own command
        takes it}. Each is checked as if it came alone, but what they restart is restarted once,
        after the last: copied one by one, thirty settings restart the screen some twenty times."""
        self.command_key = BATCH_KEY
        try:
            wanted = json.loads(payload)
        except ValueError:
            wanted = None
        if not isinstance(wanted, dict) or not wanted or not all(isinstance(v, str) for v in wanted.values()):
            print(f"mqtt: {topic}: refused, not an object of settings", flush=True)
            self.change = ("refused", BATCH_KEY, "not_an_option")
            return
        said, failed, self.batch = {}, [], set()
        try:
            for _ in range(2):              # some are only taken once another one is set
                for key, value in wanted.items():
                    if said.get(key, ("refused",))[0] == "refused":
                        said[key] = (self._change_setting(key, None, None, value) if key in self.offered
                                     else ("refused", "no_such_setting"))
                        self.last.pop(key, None)
        finally:
            units, self.batch = self.batch, None
        refused = [f"{key} ({why})" for key, (outcome, why) in said.items() if outcome == "refused"]
        if refused:
            print(f"mqtt: {topic}: refused {', '.join(refused)}: the old values stay", flush=True)
        outcomes = [outcome for outcome, _ in said.values()]
        self.change = (next(o for o in ("applied", "refused", "unchanged") if o in outcomes), BATCH_KEY,
                       next((why for outcome, why in said.values() if outcome == "refused"), ""))
        self._poll_settings()               # say the new values before anything is restarted
        try:
            restart_units(units, failed, self._hand_over)
        except OSError as e:
            failed.append([str(e)])
        if failed:
            print(f"mqtt: {' '.join(failed[0])}: failed", flush=True)
            self.change = ("applied", BATCH_KEY, "restart_failed")

    def _retained(self, key, topic):
        """A retained command is ignored. Said once per entity, in the log and in "Last settings
        change": the broker delivers it again at every reconnect for as long as it is kept
        there, and that must not hide the result of every real command since."""
        if key not in self.retained_said:
            self.retained_said = (*self.retained_said, key)
            print(f"mqtt: {topic}: a retained command was ignored", flush=True)
            self.change = ("refused", key, "retained_command")

    def _set_firmware_updates_disabled(self, topic, payload):
        """Disable and stop, or enable and start, Brilliant's firmware updater. Fixed commands."""
        key = "firmware_updates_disabled"
        state = firmware_updates_disabled()
        why = "not_on_or_off" if payload not in ("ON", "OFF") else "" if state else "no_updater"
        if why:
            print(f"mqtt: {topic}: refused, the old value stays", flush=True)
            self.change = ("refused", key, why)
        elif state == payload:
            self.change = ("unchanged", key, "")
        else:
            verb = "disable" if payload == "ON" else "enable"
            done = subprocess.run(["systemctl", verb, "--now", UPDATE_UNIT], check=False)
            print(f"mqtt: firmware updates: {verb}", flush=True)
            taken = firmware_updates_disabled() == payload      # its state is what systemd has, not a setting
            why = "restart_failed" if done.returncode else ""
            self.change = ("applied", key, why) if taken else ("refused", key, "systemctl_failed")
        self.last.pop(key, None)

    def _publish_change(self):
        state, entity, why = self.change
        self._pub("settings_change", state)
        self._pub("settings_change/attributes",
                  json.dumps({"entity": entity or None, "reason": why or None,
                              "settings_topic": f"{self.base}/{BATCH_KEY}/set"}, sort_keys=True))

    def _poll_settings(self, cfg=None, base=None):
        """The states of SETTINGS, the strips and the load names, from the panel's settings
        (``cfg``, and ``base``: kiosk.env alone, where the privacy locks count from; both as _poll
        has just read them, so the files are read once a look)."""
        cfg = self._settings() if cfg is None else cfg
        base = read_env(KIOSK_ENV) if base is None else base
        if not cfg.get("MOTION_WAKE_SCORE") and self.own_wake_score:
            cfg = {**cfg, "MOTION_WAKE_SCORE": self.own_wake_score}     # Brilliant calibrates each panel
        for s in self.offered.values():
            state = setting_state(s, cfg, base)
            if state is not None:
                self._pub(s.key, state)
            if s.kind == "switch":
                self._pub(f"{s.key}/attributes", json.dumps(switch_said(s, cfg, base)))
        for n in range(1, self.strips + 1):
            for part in ("target", "feed") if self.gangs else ("target",):
                value = str(cfg.get(f"SLIDER_{part.upper()}_{n}", "")).strip()
                self._pub(f"slider_{part}_{n}", value if len(value) <= 255 else "")
            if not self.gangs:
                continue
            gang = str(cfg.get(f"SLIDER_GANG_{n}", "")).strip()
            self._pub(f"slider_gang_{n}", gang if gang.isdigit() and 1 <= int(gang) <= self.gangs else str(n))
        for n in self.named:
            self._pub(f"load_name_{n}", load_name_at(cfg.get("LOAD_NAMES"), n))
        self._publish_change()

    def publish_privacy(self):
        """Mic / camera locks (ALLOW_MIC / ALLOW_CAMERA = 0, deny wins at install) and the group."""
        mic, cam = common.denied(self.env.get("ALLOW_MIC")), common.denied(self.env.get("ALLOW_CAMERA"))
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
        # The time a panel gives the other panels' words (MESH_SETTLE) starts when this is done:
        # none of them is delivered before.
        self.mesh_connected = float("inf")
        try:
            self._connected(client, reason)
        finally:
            self.mesh_connected = time.monotonic()

    def _connected(self, client, reason):
        if reason.is_failure:
            print(f"mqtt: connect failed: {reason}", flush=True)
            return
        print(f"mqtt: connected to {self.env['MQTT_HOST']} as {self.node} ({self.room})", flush=True)
        client.subscribe(f"{self.base}/+/set")
        client.subscribe(f"{self.base}/wake/press")
        client.subscribe(f"{self.disc}/status")         # HA restarted -> resend discovery
        # The switches without a screen: who is connected, who offers to serve them, and commands.
        # This panel does not offer yet: an offer of before it restarted is taken back.
        self.peers_online, self.peers_offer = {}, {}
        self.mesh_offered = False
        client.publish(f"{self.mroot}/offers/{self.node}", "", retain=True)
        client.subscribe(f"{self.root}/+/availability")
        client.subscribe(f"{self.mroot}/offers/+")
        client.subscribe(f"{self.mroot}/+/set")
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
            with open(BASE_RECORD, "w", encoding="utf-8") as f:
                f.write(self.base)
        except OSError:
            pass

    def _command_key(self, topic):
        """The entity a command topic is for: <key> of <base>/<key>/set, and "wake" of
        <base>/wake/press. None for any other topic."""
        if topic == f"{self.base}/wake/press":
            return "wake"
        if topic.startswith(self.base + "/") and topic.endswith("/set"):
            return topic[len(self.base) + 1:-len("/set")] or None
        return None

    def _mesh_message(self, topic, payload, retained=False):
        """True when the message was about the switches without a screen: another panel coming or
        going, one offering to serve them, or a command, which only the serving panel carries out."""
        parts = topic.split("/")
        online, offers = self._mesh_peers()
        if topic.startswith(self.mroot + "/"):
            name = topic[len(self.mroot) + 1:]
            if name.startswith("offers/"):
                if payload:
                    offers[name[len("offers/"):]] = time.monotonic()
                else:
                    offers.pop(name[len("offers/"):], None)
            elif name.endswith("/set") and MESH_ID.fullmatch(name[:-len("/set")]):
                switch = name[:-len("/set")]
                # A retained command comes again at every reconnect: it is of some other time.
                if switch in self.mesh and not retained:
                    self.control.apply_mesh(load_request(json.loads(payload)), switch)
                    self.last.pop(f"//mesh/{switch}", None)     # the next look sends its state again
            return True
        if topic.startswith(self.root + "/") and parts[-1] == "availability" and len(parts) == self.root.count("/") + 3:
            online[parts[-2]] = payload == "online"
            return True
        return False

    def _on_message(self, client, userdata, msg):
        topic, payload = msg.topic, msg.payload.decode(errors="replace").strip()
        try:
            retained = getattr(msg, "retain", False)
            if self._mesh_message(topic, payload, retained):
                return
            key = self._command_key(topic)
            light = bool(key and LIGHT_KEY.fullmatch(key))
            # A retained command is delivered again at every reconnect: applied, it would restart
            # a service each time and put back a value changed since. Only a light takes one.
            if key and not light and retained:
                self._retained(key, topic)
            elif topic == f"{self.disc}/status":
                if payload == "online":
                    self.publish_discovery()
            elif light:
                # Every wired load the same way (the bridge's LoadControl.apply), each to its
                # own peripheral and no other.
                peripheral = self._light_of(topic)
                if peripheral:
                    self.control.apply(load_request(json.loads(payload)), peripheral)
                    self.last.pop(f"{key}/state", None)     # the next poll sends its state again
            elif topic == f"{self.base}/wake/press":
                wake_screen()
            elif key == BATCH_KEY:
                self._settings_command(topic, payload)
            elif key == "firmware_updates_disabled":
                self._set_firmware_updates_disabled(topic, payload)
            elif key:
                self._setting_command(key, topic, payload)
        except Exception as e:
            print(f"mqtt: {topic}: {e}", flush=True)

    def _light_of(self, topic):
        """The peripheral of the wired load whose light has the command topic ``topic`` (one
        that carries a LIGHT_KEY). A command for a load that has no light is logged and dropped."""
        key = self._command_key(topic)
        n = load_number(primary_load()) if key == "load" else int(key[len("load_"):])
        # KIOSK_MQTT=kiosk: the other gangs are the other integration's to switch.
        if n in self.lights and light_key(n) == key and (key == "load" or not self.kiosk_only):
            return load_peripheral(n)
        print(f"mqtt: {topic}: no light for {load_peripheral(n)}, command dropped", flush=True)
        return None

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

    def _leave_stock_art_off(self):
        """STOCK_ART=off, a choice of older versions: only your own photos, and nothing if there are
        none. Once the display service has listed photos it becomes `fallback`, which goes on
        showing them. Until then it stays: photos from Home Assistant may still be on their way, and
        `color` would hide them for good."""
        if self.stock_art_settled:
            return
        if self._settings().get("STOCK_ART") == "off":
            try:
                with open(PHOTO_LIST, encoding="utf-8") as f:
                    photos = f.read().strip()
            except OSError:
                return              # not listed yet: at the next look
            if not photos:
                return
            self._write({"STOCK_ART": "fallback"}, (DISPLAY_UNIT,))
        self.stock_art_settled = True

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

    def _poll_lights(self):
        """The wired lights, read every second, so a load switched at the wall or in Brilliant's
        app shows in Home Assistant at once, and its power with it. (The loads without a light
        and the diagnostics are polled every DIAG_SECS: Brilliant's bus only pushes power
        changes above ~40 W / 10 %, temperature is effectively poll-only.)"""
        failing = set()
        for n in self.lights:
            try:
                v = self.control.variables(load_peripheral(n))
                self._pub(f"{light_key(n)}/state", json.dumps(load_state(v)))
                if n is not None:
                    self._pub_gangbox(n, v)
            except Exception as e:  # noqa: BLE001 - one load must not stop the others or the poll
                failing.add(n)
                if n not in self.lights_failing:    # said once, not every second, until it reads again
                    print(f"mqtt: {load_peripheral(n)}: {e!r}", flush=True)
        self.lights_failing = failing               # _retry_lights reads these loads again

    def _poll_motion(self):
        """Motion: read the faceplate's PIR/motion detector directly (issue #16). Brilliant's own
        screen-on logic is decoupled once the kiosk owns the backlight (it writes dummy shadow
        files), so inferring motion from the screen turning on fires only rarely;
        movement_detected is the real signal."""
        try:
            faceplate = self.control.variables("faceplate_peripheral")
            moved = faceplate.get("movement_detected")
            self.motion_strength = faceplate.get("enable_pir_motion_score") == "1"
            self.own_wake_score = faceplate.get("pir_motion_detection_high_threshold")
            self._publish_panel()
        except Exception as e:  # noqa: BLE001 - a bus hiccup must not stop the poll loop
            moved = None
            print(f"mqtt: faceplate motion: {e}", flush=True)
        clear_secs = int(whole(self.env.get("MOTION_CLEAR_SECS"), 60, 1, 99999))
        self.motion_until, detected = motion_window(moved, time.time(), self.motion_until, clear_secs)
        # Waking the screen is the bridge's job (watch_motion), so it works without MQTT (#28).
        self._pub("motion", "ON" if time.time() < self.motion_until else "OFF")

    def _diag_secs(self):
        return int(whole(self.env.get("DIAG_SECS"), 60, 1, 99999))

    def _poll(self):
        if not self.c.is_connected():
            return
        self._retry_lights()
        self._leave_stock_art_off()
        # The two settings files are read once a look, for all that goes by them.
        base = read_env(KIOSK_ENV)
        cfg = {**base, **read_env(OVERRIDES)}
        try:
            self._poll_mesh(cfg)        # beside another integration: only to say it serves none
        except Exception as e:  # noqa: BLE001 - the panel's own lights and sensors go on
            print(f"mqtt: switches without a screen: {e}", flush=True)
        if not self.kiosk_only:
            self._poll_lights()
            if time.time() >= self.next_diag:
                self.next_diag = time.time() + self._diag_secs()
                self._poll_diagnostics()
            self._poll_motion()
        self._poll_settings(self._poll_display(cfg), base)

    def _poll_display(self, cfg=None):
        cfg = self._settings() if cfg is None else cfg
        self._pub("display_state", read(f"{STATE_DIR}/state", "unknown"))
        self._pub("backlight", backlight_level(read(f"{BL}/brightness"), common.backlight_max(BL)))
        levels = read(f"{STATE_DIR}/levels").split()
        if levels:
            lo, hi = int(whole(cfg.get("MIN_LEVEL"), 5, 0, 15)), int(whole(cfg.get("DAY_LEVEL"), 15, 0, 15))
            self._pub("room_light", str(round(100 * (int(levels[0]) - lo) / max(1, hi - lo))))
        disabled = firmware_updates_disabled()
        if disabled is not None:
            self._pub("firmware_updates_disabled", disabled)
        # The i.MX6 backlight has the 15 levels of the settings, the i350's 1023.
        self._pub("panel_generation", self.generation)
        # The bridge's word about NIGHT_ENTITY, judged as ha-kiosk-display.sh's is_night judges it.
        decides, entity, word, why = common.night_decided_by(cfg, read(f"{SHADOW}/night"), time.time())
        self._pub("night_decided_by", decides)
        self._pub("night_decided_by/attributes", json.dumps(
            {"entity": entity or None, "entity_state": word or None, "reason": why or None}, sort_keys=True))
        return cfg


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


def set_overrides(values, restart=(), failed=None, before_ui=None):
    """Persist runtime settings in one rewrite of overrides.env, then apply them.

    ``restart`` names the units that read the settings (unit_commands); none for settings
    their reader takes from the file while it runs. Returns True when the file was written,
    False when it already said so, None when a key or value was refused (nothing is written
    then). An unsafe key or value is refused and logged; unsafe entries already in the file
    (written by hand or by an older version) are dropped on the rewrite instead of being copied
    over, and the display service is then restarted whatever ``restart`` says: those it has to
    stop using. A systemctl call that fails is added to the list ``failed`` (not
    ``reset-failed``, which may fail for a unit that never ran). ``before_ui`` is called just
    before the UI is restarted: that restart ends the caller.
    """
    for var, value in values.items():
        if not safe_override(var, value):
            print(f"mqtt: refusing to write unsafe override {var!r}", flush=True)
            return None
    cur, rejected = parse_env(read(OVERRIDES))
    for k in rejected:
        print(f"mqtt: dropped unsafe override {k!r} from {OVERRIDES}", flush=True)
    if all(cur.get(var) == value for var, value in values.items()) and not rejected:
        return False
    cur.update(values)
    os.makedirs(os.path.dirname(OVERRIDES), exist_ok=True)
    with open(OVERRIDES + ".tmp", "w", encoding="utf-8") as f:
        f.write("# Written by ha-kiosk-bridge (Home Assistant / MQTT). Overrides kiosk.env.\n")
        for k, v in sorted(cur.items()):
            f.write(f'{k}="{v}"\n')
    os.replace(OVERRIDES + ".tmp", OVERRIDES)
    for var, value in values.items():
        print(f"mqtt: {var}={value}", flush=True)
    units = tuple(restart)
    if rejected and DISPLAY_UNIT not in units and UI_UNIT not in units:
        units += (DISPLAY_UNIT,)        # a restart of the UI restarts the display service too
    restart_units(units, failed, before_ui)
    return True


def restart_units(units, failed=None, before_ui=None):
    """Have ``units`` take the settings as they are written now (see set_overrides)."""
    base = read_env(KIOSK_ENV)
    cfg = {**base, **read_env(OVERRIDES)}
    for unit in sorted(units, key=lambda u: u == UI_UNIT):      # the UI last (unit_commands)
        if unit == UI_UNIT and before_ui:
            before_ui()
        for command in unit_commands(unit, base, cfg):
            done = subprocess.run(command, check=False)
            if getattr(done, "returncode", 0) and failed is not None and "reset-failed" not in command:
                failed.append(command)


def load_request(cmd):
    """A light's JSON command as the bridge's LoadControl.apply takes it: a brightness (which
    also switches the load on), else on or off; anything else asks for nothing."""
    req = {}
    if "brightness" in cmd:
        req["brightness"] = cmd["brightness"]
    elif cmd.get("state") in ("ON", "OFF"):
        req["on"] = cmd["state"] == "ON"
    return req


def load_state(v):
    """The Wired light's state payload from the load's bus variables. A plain on/off switch has no
    `intensity`, so it reports no brightness."""
    state = {"state": "ON" if v["on"] == "1" else "OFF"}
    if "intensity" in v:
        state["brightness"] = round(100 * int(v["intensity"]) / int(v.get("max_intensity_value") or 1000))
    return state


def backlight_level(raw, maximum):
    """The raw backlight value as the 0-15 level the Backlight sensor reports ("" when unreadable)."""
    try:
        return str(common.raw_to_level(raw, maximum))
    except ValueError:
        return ""


wake_screen = common.wake_screen
