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
  switch  Screensaver, Night mode, Motion wake, Smart dimming, Capture, Voice satellite, ...
  number  Day brightness, Dimmed brightness, Close controls after, ...
  select  Text size, Tab names, Night source
  text    Night start, Night end, Night entity, Photo folder, Light sensor
                                    the display, screensaver, capture, voice and intercom settings
                                    (SETTINGS below: one line per entity)
  select  Firmware updates          Brilliant's own: allowed, or blocked in one of two ways
  text / select  Slider <n> controls / gang / feed   what each physical touch slider does (SLIDER_*_<n>)
  sensor  Night decided by          clock, or a Home Assistant entity (NIGHT_SOURCE; diagnostic)
  sensor  Last settings change      applied / unchanged / refused, and why (diagnostic)
  button  Wake screen
  event   Gesture                   every multi-finger gesture, for automations
  sensor  Privacy                   open / mic_locked / camera_locked / mic_and_camera_locked
                                    (ALLOW_MIC / ALLOW_CAMERA, plus PANEL_GROUP; diagnostic)

And one HA device for the whole home, "Brilliant Smart Switches", for Brilliant's Smart Dimmers and
Smart Plugs, which every panel reaches over Bluetooth mesh:

  switch  Add <name>                one for each device found, off at first: on adds the device below
  light   <name>                    a Smart Dimmer that was added
  switch  <name>                    a Smart Plug that was added (outlet)

Runtime overrides are written to /var/lib/ha-kiosk/overrides.env (read after kiosk.env). The
entities of SETTINGS and the touch sliders say for themselves what they restart (`restart` in the
table; unit_commands): most the display service, some nothing, because their reader takes the
value from the file while it runs. Turning the camera or the microphone on, or choosing a photo
folder outside the one in kiosk.env, also takes a permission in the panel's own kiosk.env
(common.PERMISSIONS).

Apart from switching and dimming those loads and the Smart Dimmers and Smart Plugs that were added,
and Brilliant's own switch for its firmware updates (common.FirmwareUpdates), everything here only
reads Brilliant's bus: no calibration, HomeKit or BLE variable is ever written.
"""
import functools
import hashlib
import json
import math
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
BL = "/sys/class/backlight/backlight_lcd"


def whole(raw, default, low, high):
    """A whole-number setting: plain digits, five at most, kept within ``low``..``high``;
    ``default`` when unset or not such a number. Returned as text."""
    if not (isinstance(raw, str) and raw.isascii() and raw.isdigit() and len(raw) <= 5):
        return str(default)
    return str(max(low, min(high, int(raw))))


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


GANGBOX = re.compile(r"gangbox_peripheral_(\d+)")
MESH_ID = re.compile(r"[0-9a-f]{8,64}")     # a Smart Dimmer or Smart Plug, as the bus names it
MESH_SETTLE = 15        # s after connecting before a panel serves them: the others' words are still arriving
MESH_FAILS = 3          # looks in a row that could not read them before a panel steps back for another
MESH_REFRESH = 600      # s after which the serving panel says again what there is
MESH_BEAT = 5           # s between a panel's words that it still offers to serve them
MESH_STALE = 20         # s without that word after which its offer does not count any more
MESH_GONE = 30          # good looks in a row a device is missing from before it is taken away
MESH_NONE = 600         # s the bus must list none at all before those that were served are taken away
MESH_OFF = {"off", "0", "false", "no"}      # what MESH_LIGHTS says to keep a panel out of it
MESH_ADDED = "/var/lib/ha-kiosk/mesh-added"     # the ids of the devices that were added, one a line
MESH_MOST = 256         # at most this many are remembered as added


def mesh_server(online, offers):
    """The panel that serves Brilliant's Smart Dimmers and Smart Plugs: of those that offer to and
    are connected, the first by name. Every panel works it out alone and arrives at the same one.
    None when there is none."""
    up = sorted(node for node in offers if online.get(node))
    return up[0] if up else None


def mesh_switches(now):
    """{id: (name, kind, state)} of the devices a look found, without those that cannot be read
    just now (a value missing or not a number). The kind: "plug", "dimmer" or "light" (on and off)."""
    found = {}
    for i, v in sorted(now.items()):
        try:
            if MESH_ID.fullmatch(i):
                kind = "plug" if v.get("is_plug") else "dimmer" if "intensity" in v else "light"
                state = {"state": "ON" if v["on"] == "1" else "OFF"}
                if "intensity" in v:
                    state["brightness"] = round(100 * int(v["intensity"]) / common.mesh_level_max(v))
                found[i] = ((v.get("display_name") or "").strip() or "Brilliant switch", kind,
                            json.dumps(state))
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return found


def read_added(path):
    """The ids of the devices that were added, as this panel last knew them."""
    return {line for line in read(path).split() if MESH_ID.fullmatch(line)}


def write_added(path, added):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write("".join(i + "\n" for i in sorted(added)))
    os.replace(path + ".tmp", path)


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
#   reader   "unless_off": on unless a deny word; "word": a switch for a setting that says "off"
#            and otherwise what it was; "raw": shown as it is written; "nearest": the option
#            nearest the number that is set; "stock_art": where it is not set, what the setting's
#            old name STOCK_ART says (OLD_STOCK_ART); "page": the switch for one dashboard page, whose name is
#            in options; "tab": a select with tab names as options
#   names    what Home Assistant calls the options of a select, one for each, where the words of the
#            settings files do not say enough. The topics keep the words (setting_config)
#   says     what the setting does, in a sentence or two. Home Assistant shows it as the entity's
#            attribute "explanation" (setting_config)
Setting = namedtuple(
    "Setting", "key var kind name icon restart default low high unit options lock reader pattern refusal says names",
    defaults=("", 0, 0, "", (), "", "", "", "", "", ()))


def _number(key, var, name, icon, low, high, default, unit, restart, reader="", says=""):
    return Setting(key, var, "number", name, icon, restart, str(default), low, high, unit, reader=reader, says=says)


def _select(key, var, name, icon, options, default, restart, reader="", says="", names=()):
    return Setting(key, var, "select", name, icon, restart, default, options=options, reader=reader, says=says,
                   names=names)


def _switch(key, var, name, icon, restart, default="0", lock="", reader="", says=""):
    return Setting(key, var, "switch", name, icon, restart, default, lock=lock, reader=reader, says=says)


def _text(key, var, name, icon, pattern, low, high, default, refusal, restart, says=""):
    return Setting(key, var, "text", name, icon, restart, default, low, high,
                   pattern=pattern, refusal=refusal, says=says)


# STOCK_ART, the old name of SCREENSAVER_PHOTOS, and what its values are called now (ha-kiosk-display.sh).
OLD_STOCK_ART = {"fallback": "fallback", "mix": "mix", "off": "only_mine"}
SLIDER_ONLY = ("slider_overlay",)       # only offered on a panel that has touch sliders
# The places of the screensaver's widgets: three rows at each edge of the screen (outer: at the edge), and three
# places in each. SaverForeground.qml reads them.
SAVER_PLACES = tuple(f"{edge}_{row}_{side}" for edge in ("top", "bottom")
                     for row in ("outer", "middle", "inner") for side in ("left", "center", "right"))
# Name and title of the tabs that are not dashboard pages (OWN_TABS in LovelaceLayout.js).
OWN_TABS = {"security": "Security", "capture": "Capture"}
FIRST_TAB = "first_tab"                 # the "Start tab" option for an empty START_TAB. tab_name never returns it: it has a _
PAGES = common.LAYOUT_CACHE
PAGE_KEY = re.compile(r"page_.+")       # the entity keys made by page_key


def tab_name(text):
    """The name of a tab in TAB_ORDER, START_TAB, and HIDDEN_PAGES. Same as tabName in LovelaceLayout.js."""
    return re.sub(r"[\s\x00-\x2f\x3a-\x40\x5b-\x60\x7b-\x7f]+", "-", str(text or "").lower()).strip("-")


def page_key(name):
    """The entity key of a page's switch. MQTT discovery topics must be ASCII, so other names are hashed."""
    return "page_" + (name if name.isascii() else hashlib.sha256(name.encode()).hexdigest()[:12])


def _page(name, title):
    """The switch for one dashboard page. It is off when the page's name is in HIDDEN_PAGES."""
    return Setting(page_key(name), "HIDDEN_PAGES", "switch", f"{title} tab", "mdi:tab", (), reader="page",
                   options=(name,), says=f"Shows the dashboard page {title} on the panel.")


def _saver_place(widget, name, icon, default):
    return _select(f"screensaver_{widget}_position", f"SCREENSAVER_{widget.upper()}_POSITION",
                   f"Screensaver {name} position", icon, SAVER_PLACES, default, (),
                   says=(f"Where the {name} stands on the screensaver: at the top or the bottom, in the outer (at the "
                         "edge), middle, or inner row, and left, center, or right. Two widgets can share a place."))


def _field(kind, things, color, icon, wind=False):
    """The settings that the starfield, the rain, and the snow each have (SaverField.qml)."""
    key, var, name = f"screensaver_{kind}", f"SCREENSAVER_{kind.upper()}", f"Screensaver {kind}"
    used = f"Used when Screensaver background is {'starfield' if kind == 'stars' else kind}. "
    winds = _select(f"{key}_wind", f"{var}_WIND", f"{name} wind", "mdi:weather-windy",
                    ("calm", "light_left", "light_right", "strong_left", "strong_right"), "calm", (),
                    says=f"{used}How strong the wind is, and where it blows the {things}.")
    return (
        _select(f"{key}_speed", f"{var}_SPEED", f"{name} speed", "mdi:speedometer", ("slow", "normal", "fast"), "normal", (),
                says=f"{used}How fast the {things} move. It costs the panel nothing."),
        *((winds,) if wind else ()),
        _select(f"{key}_count", f"{var}_COUNT", f"{name} number", icon, ("few", "normal", "many"), "normal", (),
                says=f"{used}How many {things} there are. few: 60. normal: 120. many: 300."),
        _text(f"{key}_color", f"{var}_COLOR", f"{name} color", "mdi:palette", r"#[0-9A-Fa-f]{6}", 7, 7, color, "not_a_color", (),
              says=f"{used}The color of the {things}, such as #6fb7ff. The space behind them stays black."),
        _select(f"{key}_rate", f"{var}_RATE", f"{name} frame rate", "mdi:filmstrip", ("10", "15", "20", "30"), "15", (),
                says=(f"{used}How many pictures are drawn a second. More looks smoother, and makes the panel work "
                      "harder and get warmer. The default is 15 on a 1st generation panel, and 30 on a 2nd generation one.")),
    )


SETTINGS = (
    # The display service (ha-kiosk-display.sh). A restart of it wakes the screen.
    _switch("screensaver", "SCREENSAVER", "Screensaver", "mdi:image-multiple", (DISPLAY_UNIT,),
            default="1",
            says=("On: a clock and other widgets atop a photo slideshow or a color. Off: the screen "
                  "only dims, to Dimmed brightness.")),
    _switch("night_mode", "NIGHT_MODE", "Night mode", "mdi:weather-night", (DISPLAY_UNIT,),
            default="1",
            says=("During the night hours the screen is off and a touch wakes it. Off: the panel behaves as "
                  "by day around the clock.")),
    _switch("motion_wake", "MOTION_WAKE", "Motion wake", "mdi:motion-sensor", (DISPLAY_UNIT,),
            default="day", reader="word",
            says=("Lets movement in front of the panel wake the screen. Off: only a touch does, by day and at "
                  "night.")),
    _switch("motion_ends_screensaver", "MOTION_ENDS_SCREENSAVER", "Motion ends screensaver",
            "mdi:image-off-outline", (DISPLAY_UNIT,),
            says=("On: movement replaces a lit photo screensaver with the controls. Off: the photos stay until "
                  "you touch the screen.")),
    _switch("smart_dim", "SMART_DIM", "Smart dimming", "mdi:brightness-auto", (DISPLAY_UNIT,),
            default="1",
            says=("Lowers the brightness as the room gets darker, between Darkest brightness and Day "
                  "brightness. It goes by a light sensor if one is set, otherwise by an estimate from the time "
                  "of day and the room's lights.")),
    _number("day_level", "DAY_LEVEL", "Day brightness", "mdi:brightness-7",
            1, 15, 15, "", (DISPLAY_UNIT,), reader="raw",
            says=("How bright the screen is while you use it, 1 to 15. With Smart dimming on, this is the "
                  "brightness in a bright room and it goes lower as the room gets darker.")),
    # MQTT discovery has no time entity: the night hours are texts that take HH:MM only (the
    # display service compares the two as numbers).
    _text("sleep_start", "SLEEP_START", "Night start", "mdi:weather-night",
          common.NIGHT_TIME.pattern, 5, 5, "21:00", "not_a_time", (DISPLAY_UNIT,),
          says=("When the night begins on this panel, as HH:MM on a 24-hour clock, such as 21:00.")),
    _text("sleep_end", "SLEEP_END", "Night end", "mdi:weather-sunset-up",
          common.NIGHT_TIME.pattern, 5, 5, "06:30", "not_a_time", (DISPLAY_UNIT,),
          says=("When the night ends on this panel, as HH:MM on a 24-hour clock, such as 06:30.")),
    # What decides the night. Nothing is restarted: the bridge takes it at once (Night there).
    _select("night_source", "NIGHT_SOURCE", "Night source", "mdi:calendar-clock",
            ("clock", "entity"), "clock", (),
            says=("What decides when it is night. clock: Night start and Night end. entity: the Home Assistant "
                  "entity in Night entity.")),
    _text("night_entity", "NIGHT_ENTITY", "Night entity", "mdi:toggle-switch-outline",
          f"({common.ENTITY_ID.pattern})?", 0, common.ENTITY_ID_MAX, "", "not_an_entity", (),
          says=("A Home Assistant entity that is on at night and off by day, such as "
                "input_boolean.night. Used while Night source is entity. If it gives no answer for 10 minutes, "
                "the panel goes by Night start and Night end.")),
    # The folder of Home Assistant's media library this panel's photos come from, or nothing: all of
    # it. Nothing is restarted: the bridge tells the photo sync, which fetches from it at once.
    # ( ) and - are escaped inside the brackets for the browser, which checks the form's pattern
    # too, and does not take them bare there.
    _text("ha_photo_folder", "HA_PHOTO_FOLDER", "Photo folder", "mdi:folder-image",
          r"(?!(.*/)?\.\.(/|$))[A-Za-z0-9 _\(\)&+,.\-]+(/[A-Za-z0-9 _\(\)&+,.\-]+)*|", 0, 255, "",
          "not_a_folder", (),
          says=("The folder of Home Assistant's media library (Media, My media) this panel's screensaver "
                "photos come from, such as Kitchen. Empty = all photos. The panel fetches them right "
                "after a change.")),
    # Smart dimming's light sensor, or nothing: none. ha-kiosk-ambient.py reads both files at every look.
    _text("light_sensor", "LIGHT_SENSOR", "Light sensor", "mdi:brightness-auto",
          r"(sensor\.[a-z0-9_]+)?", 0, common.ENTITY_ID_MAX, "", "not_a_sensor", (),
          says=("A light sensor of Home Assistant (lux) in the panel's room, such as "
                "sensor.kitchen_illuminance. Smart dimming then goes by its reading instead of estimating "
                "from the time of day and the room's lights. Empty = no sensor.")),
    # The UI accepts any TEXT_SCALE from 0.8 to 1.6; these are the ones offered here.
    _select("text_scale", "TEXT_SCALE", "Text size", "mdi:format-size",
            ("1.0", "1.15", "1.25", "1.5"), "1.0", (DISPLAY_UNIT,), reader="nearest",
            says=("Enlarges the text on the panel. 1.0 is the normal size.")),
    # auto hides the tab names (icons only) at TEXT_SCALE 1.25 and up.
    _select("tab_labels", "TAB_LABELS", "Tab names", "mdi:tab",
            ("auto", "on", "off"), "auto", (DISPLAY_UNIT,),
            says=("Shows the names under the tab icons. auto: hidden when Text size is 1.25 or more, or when a name does not fit.")),
    # Show or hide a tab. No service restart is needed: the UI reads these again when a settings file
    # changes (readTabs in main.qml).
    _switch("music_tab", "MUSIC_TAB", "Music tab", "mdi:tab", (), default="1", reader="unless_off",
            says=("Shows the Music tab on the panel. When off, media tiles on other tabs still work.")),
    _switch("camera_tab", "CAMERA_TAB", "Cameras tab", "mdi:tab", (), default="1", reader="unless_off",
            says=("Shows the Cameras tab on the panel. This is the dashboard view with the URL cameras. "
                  "When off, doorbell and camera pop-ups still work.")),
    # This only shows or hides the tab. SECURITY_ACCESS controls what the panel is allowed to do, and can
    # only be set in kiosk.env.
    _switch("security_tab", "SECURITY_TAB", "Security tab", "mdi:tab", (), default="1", reader="unless_off",
            says=("Shows the Security tab on the panel, if an alarm, locks, or doorbells are connected to Brilliant. "
                  "When off, the security status on Home and the doorbell pop-up still work.")),
    # The capture service also reads this, and refuses all recordings when the tab is hidden.
    _switch("capture_tab", "CAPTURE_TAB", "Capture tab", "mdi:tab", (CAPTURE_UNIT,), default="1", reader="unless_off",
            says=("Shows the Capture tab on the panel when Capture is on. When off, the panel refuses all recordings, "
                  "including those started by Home Assistant, because the screen could not show that it is recording.")),
    # KioskMqtt.offered adds the dashboard pages to these options, and adds a switch for each page.
    # TAB_ORDER can only be set in kiosk.env: Home Assistant has no control for sorting a list.
    _select("start_tab", "START_TAB", "Start tab", "mdi:tab-search",
            (FIRST_TAB, *OWN_TABS), FIRST_TAB, (), reader="tab", names=("First tab", *OWN_TABS.values()),
            says=("The tab that opens when the panel wakes, and after two minutes without a touch. If that tab "
                  "is hidden or deleted, the first tab opens.")),
    _number("idle_dim_secs", "IDLE_DIM_SECS", "Close controls after", "mdi:timer-outline",
            10, 3600, 300, "s", (DISPLAY_UNIT,),
            says=("How long after the last touch the controls close. Night wake time is used instead at "
                  "night.")),
    _number("night_wake_secs", "NIGHT_WAKE_SECS", "Night wake time", "mdi:timer-sand",
            5, 3600, 180, "s", (DISPLAY_UNIT,),
            says=("How long after the last touch the controls close at night.")),
    _number("dim_level", "DIM_LEVEL", "Dimmed brightness", "mdi:brightness-5",
            1, 15, 4, "", (DISPLAY_UNIT,),
            says=("How bright the screen is when it dims instead of showing photos, 1 to 15. Used by day only "
                  "while Screensaver is off.")),
    _number("photo_level", "PHOTO_LEVEL", "Screensaver brightness", "mdi:brightness-6",
            1, 15, 12, "", (DISPLAY_UNIT,),
            says=("How bright the photo screensaver is, 1 to 15. With Smart dimming on, this is the brightness "
                  "in a bright room.")),
    # ha-kiosk-ambient.py reads it from the files every AMBIENT_SECS.
    _number("min_level", "MIN_LEVEL", "Darkest brightness", "mdi:brightness-3", 1, 15, 5, "", (),
            says=("The lowest brightness Smart dimming goes down to in a dark room, 1 to 15. Does nothing with "
                  "Smart dimming off.")),
    _number("photo_secs", "PHOTO_SECS", "Seconds per photo", "mdi:image-multiple-outline",
            5, 3600, 15, "s", (),
            says=("How long each photo stays on the screensaver.")),
    _switch("screensaver_weather", "SCREENSAVER_WEATHER", "Screensaver weather",
            "mdi:weather-partly-cloudy", (), default="1", reader="unless_off",
            says=("Shows the weather on the screensaver.")),
    # Screensaver.qml reads these, the two above, and the ones up to the frame rates below when the screensaver starts, and in it when a
    # settings file is written.
    _saver_place("weather", "weather", "mdi:weather-partly-cloudy", "bottom_outer_right"),
    _select("screensaver_weather_form", "SCREENSAVER_WEATHER_FORM", "Screensaver weather form",
            "mdi:weather-partly-cloudy", ("large", "small", "text", "hours", "days"), "large", (),
            says=("How the weather looks. Large: icon, temperature, condition, high, and low. Small: icon and "
                  "temperature. Text Only: as Large, in small text. Next Hours and Next Days: five in a row, if the "
                  "weather entity has such a forecast."),
            names=("Large", "Small", "Text Only", "Next Hours", "Next Days")),
    _switch("screensaver_clock", "SCREENSAVER_CLOCK", "Screensaver clock",
            "mdi:clock-outline", (), default="1", reader="unless_off",
            says=("Shows the time on the screensaver.")),
    _saver_place("clock", "clock", "mdi:clock-outline", "bottom_outer_left"),
    _select("screensaver_clock_form", "SCREENSAVER_CLOCK_FORM", "Screensaver clock form", "mdi:clock-outline",
            ("large", "small", "giant", "stacked", "analog", "tiny"), "large", (),
            says=("How the clock looks. Large, Small, or Giant: as wide as the screen allows. Stacked: the hour above "
                  "the minutes. Analog: a face with two hands. Tiny: very small, and in the corner if its place is one."),
            names=("Large", "Small", "Giant", "Stacked", "Analog", "Tiny")),
    _switch("screensaver_date", "SCREENSAVER_DATE", "Screensaver date",
            "mdi:calendar-blank-outline", (), default="1", reader="unless_off",
            says=("Shows the date on the screensaver.")),
    _saver_place("date", "date", "mdi:calendar-blank-outline", "bottom_outer_left"),
    _select("screensaver_date_form", "SCREENSAVER_DATE_FORM", "Screensaver date form", "mdi:calendar-blank-outline",
            ("long", "short", "weekday", "tiny_mdy", "tiny_dmy"), "long", (),
            says=("How the date looks. Long: Wednesday, December 30. Short: Wed, Dec 30. Large Weekday: the weekday in "
                  "large letters. Tiny: 12/30/26 or 30/12/26, very small, and in the corner if its place is one."),
            names=("Long", "Short", "Large Weekday", "Tiny MM/DD/YY", "Tiny DD/MM/YY")),
    _select("screensaver_foreground", "SCREENSAVER_FOREGROUND", "Screensaver foreground", "mdi:layers-outline",
            ("panel", "off"), "panel", (),
            says=("The widgets in front of the background. panel: those switched on for this panel, such as the clock, "
                  "the date, and the weather. off: none.")),
    # Not "none": Home Assistant takes that for a select without a value.
    _select("screensaver_shade", "SCREENSAVER_SHADE", "Screensaver behind the text", "mdi:gradient-vertical",
            ("gradient", "shadow", "nothing"), "gradient", (),
            says=("What helps to read the widgets on the background. gradient: it is darker behind "
                  "them. shadow: the texts have a large, soft shadow. nothing: only the texts, which can be hard to "
                  "read on a light background.")),
    _number("screensaver_shade_gradient_level", "SCREENSAVER_SHADE_GRADIENT_LEVEL", "Screensaver text gradient level",
            "mdi:gradient-vertical", 0, 100, 60, "%", (),
            says=("Used when Screensaver behind the text is gradient. How dark it is at the edge of the screen: 0 cannot "
                  "be seen, and 100 is black.")),
    _number("screensaver_shade_shadow_level", "SCREENSAVER_SHADE_SHADOW_LEVEL", "Screensaver text shadow level",
            "mdi:box-shadow", 0, 100, 85, "%", (),
            says=("Used when Screensaver behind the text is shadow. How dark the shadow of the texts is at most: 0 cannot "
                  "be seen, and 100 is the darkest.")),
    _number("screensaver_tint", "SCREENSAVER_TINT", "Screensaver tint", "mdi:circle-opacity", 0, 100, 0, "%", (),
            says=("Covers the whole background with the Screensaver tint color, behind the widgets. 0: no tint. 100: only "
                  "the color can be seen. It adds to what Screensaver behind the text does.")),
    _text("screensaver_tint_color", "SCREENSAVER_TINT_COLOR", "Screensaver tint color", "mdi:palette",
          r"#[0-9A-Fa-f]{6}", 7, 7, "#000000", "not_a_color", (),
          says="The color of the Screensaver tint, such as #3a2410. Black makes the background darker."),
    # What fills the screen behind them.
    _select("screensaver_background", "SCREENSAVER_BACKGROUND", "Screensaver background", "mdi:image-frame",
            ("photos", "color", "moving_gradient", "starfield", "rain", "snow"), "photos", (),
            says=("Fills the screen behind the widgets. Still Photos: see Screensaver photos. Still Color/Gradient: "
                  "the Screensaver color. Moving Color/Gradient: colors that flow. Starfield: stars that fly toward "
                  "you. Rain: with splashes and lightning. Snow: it settles."),
            names=("Still Photos", "Still Color/Gradient", "Moving Color/Gradient", "Starfield", "Rain", "Snow")),
    # Which photos. ha-kiosk-display.sh lists them when it starts.
    _select("screensaver_photos", "SCREENSAVER_PHOTOS", "Screensaver photos", "mdi:image-album",
            ("fallback", "only_mine", "mix", "only_stock"), "fallback", (DISPLAY_UNIT,), reader="stock_art",
            says=("Used when Screensaver background is Still Photos. fallback: your photos, or the built-in pictures if "
                  "you have none. only_mine: only your photos. mix: both. only_stock: only the built-in pictures.")),
    # One color, or two to four and the direction they run in, in degrees as in CSS (180: top to
    # bottom), or "theme": the background of the kiosk's screens. Screensaver.qml reads it
    # when the screensaver starts, and in it when a settings file is written.
    _text("screensaver_color", "SCREENSAVER_COLOR", "Screensaver color", "mdi:palette",
          r"[Tt]heme|#[0-9A-Fa-f]{6}(( #[0-9A-Fa-f]{6}){1,3} [0-9]{1,3})?", 5, 35, "#000000", "not_a_color", (),
          says=("For the background Still Color/Gradient: a color such as #1b2a41, a gradient of two to four colors and its "
                "direction in degrees, such as #1b2a41 #5b7fa6 180 (180: top to bottom, 90: left to right), "
                "or theme: the background of the panel's screens.")),
    # The moving gradient (SaverDrift.qml), read as the color above.
    _select("screensaver_gradient_look", "SCREENSAVER_GRADIENT_LOOK", "Screensaver gradient look", "mdi:waves",
            ("bands", "waves", "areas"), "waves", (),
            says=("For the background Moving Color/Gradient. bands: straight bands that slowly turn. waves: "
                  "bent bands, like cloth in the wind. areas: large, soft areas that wander.")),
    _text("screensaver_gradient_color", "SCREENSAVER_GRADIENT_COLOR", "Screensaver gradient colors", "mdi:palette",
          r"[Tt]heme|#[0-9A-Fa-f]{6}( #[0-9A-Fa-f]{6}){1,3} [0-9]{1,3}", 5, 35, "#0b1d3a #1f5f8b #6a3d7c 180",
          "not_a_color", (),
          says=("For the background Moving Color/Gradient: two to four colors and the direction in degrees "
                "they start from, such as #0b1d3a #1f5f8b #6a3d7c 180 (blue and purple), or theme: the background of "
                "the panel's screens. The look areas has no direction.")),
    _number("screensaver_gradient_speed", "SCREENSAVER_GRADIENT_SPEED", "Screensaver gradient speed", "mdi:speedometer",
            1, 6, 3, "", (),
            says=("How fast the colors move, 1 (slow) to 6 (fast). It costs the panel nothing.")),
    _select("screensaver_gradient_rate", "SCREENSAVER_GRADIENT_RATE", "Screensaver gradient frame rate", "mdi:filmstrip",
            ("10", "15", "30"), "15", (),
            says=("How many pictures a second the moving gradient draws. More looks smoother, and makes the panel work "
                  "harder and get warmer. The default is 15 on a 1st generation panel, and 30 on a 2nd generation one.")),
    # The starfield (SaverStars.qml), read as the color above.
    _select("screensaver_stars_trails", "SCREENSAVER_STARS_TRAILS", "Screensaver stars trails", "mdi:star-shooting",
            ("off", "short", "medium", "long"), "off", (),
            says=("How long a trail each star of the starfield leaves behind.")),
    *_field("stars", "stars", "#ffffff", "mdi:star-outline"),
    # The rain and the snow (SaverRain.qml and SaverSnow.qml), which are read as the starfield.
    *_field("rain", "raindrops", "#a9c8f0", "mdi:weather-pouring", wind=True),
    *_field("snow", "snowflakes", "#ffffff", "mdi:weather-snowy", wind=True),
    # How long this service's Motion sensor stays on: it takes the new value at once.
    _number("motion_clear_secs", "MOTION_CLEAR_SECS", "Motion clear time", "mdi:motion-sensor-off",
            10, 600, 60, "s", (),
            says=("How long after the last movement the Motion sensor turns off, 10 to 600 seconds.")),
    # Capture and the camera (ha-kiosk-capture.py). The UI looks for the capture service only when
    # it starts, so Capture restarts it as well, and so does the camera where the service comes
    # or goes with it (_set_setting).
    _switch("kiosk_capture", "KIOSK_CAPTURE", "Capture", "mdi:record-rec", (CAPTURE_UNIT, UI_UNIT),
            says=("Allows basic recording functionality on the panel. Adds the Capture tab to the panel "
                  "interface. Capture camera needs it.")),
    _switch("capture_video", "CAPTURE_VIDEO", "Capture camera", "mdi:camera", (CAPTURE_UNIT,),
            lock="ALLOW_CAMERA",
            says=("Lets Capture use the camera too, for photos and short video clips. Off: Capture records "
                  "sound only.")),
    # Voice and intercom (ha-kiosk-voice.py, ha-kiosk-intercom.py).
    _switch("kiosk_voice", "KIOSK_VOICE", "Voice satellite", "mdi:account-voice", (VOICE_UNIT,),
            lock="ALLOW_MIC",
            says=("Makes the panel a voice assistant and announcement speaker for Home Assistant.")),
    _switch("kiosk_intercom", "KIOSK_INTERCOM", "Intercom", "mdi:phone-in-talk", (INTERCOM_UNIT,),
            says="Allow panel to receive spoken announcements from other panels."),
    _switch("intercom_mic", "INTERCOM_MIC", "Intercom microphone", "mdi:microphone-message",
            (INTERCOM_UNIT,), lock="ALLOW_MIC",
            says="Allow this panel to send spoken announcements to other panels."),
    _switch("slider_overlay", "SLIDER_OVERLAY", "Slider pop-up", "mdi:tune-vertical-variant", (SLIDERS_UNIT,),
            default="1",
            says=("While a touch slider is used, the screen briefly shows the name and level of every slider's "
                  "light. Turned on, it can take half a minute until the first one shows.")),
    # Nothing to restart: the bridge reads it while live video is open (BluetoothScan there).
    _switch("camera_wifi_first", "CAMERA_WIFI_FIRST", "Prioritize Wi-Fi during live video", "mdi:wifi-arrow-up", (),
            says=("On: the panel listens for Bluetooth devices less while live camera video is open, so that the "
                  "video gets more of the Wi-Fi. Turn it off if Bluetooth switches or sensors react too slowly "
                  "meanwhile.")),
    # Nothing to restart for the next three: the bridge and this service read them when the settings
    # file is written (FileWatch in the bridge).
    _switch("bluetooth_scan_less", "BLUETOOTH_SCAN_LESS", "Reduce Bluetooth scanning", "mdi:bluetooth-settings", (),
            says=("On: the panel scans for Bluetooth devices a tenth of the time instead of half, which frees "
                  "about a tenth of one of its two processor cores. A Brilliant dimmer's light is not affected, "
                  "and its on and off presses reach this panel just as fast. While one is dimmed, this panel "
                  "receives fewer of its level updates. Turn it off if Bluetooth switches or sensors react too "
                  "slowly.")),
    _switch("brilliant_locks", "BRILLIANT_LOCKS", "Brilliant locks", "mdi:lock-check", (),
            default="1",
            says=("On: the panel shows the Schlage locks of the Brilliant app on its Security tab, and checks once "
                  "a minute whether there are any. Off: it never asks for them. Locks from Home Assistant are not "
                  "affected.")),
    _number("load_poll_secs", "LOAD_POLL_SECS", "Load poll interval", "mdi:timer-sync-outline",
            1, 60, 10, "s", (),
            says=("How often a wired light is read while nothing is switched or dimmed. A switched or dimmed light "
                  "is always reported at once. Lower it if you use the power sensor for monitoring.")),
)
SETTING_BY_KEY = {s.key: s for s in SETTINGS}
# Wi-Fi and Bluetooth get in each other's way on the i350's radio only: an i.MX6 does not offer it.
I350_ONLY = ("camera_wifi_first",)
# Handling every Bluetooth report is only felt on the i.MX6's two processor cores: an i350 does not offer it.
IMX6_ONLY = ("bluetooth_scan_less",)
# The capture service has camera code for the i.MX6 only (CAM_SUPPORTED there): an i350 does not
# offer the camera's switch, and Capture does not count on the camera there.
CAMERA_HERE = os.uname().machine != "aarch64"
NEEDS_CAMERA = ("capture_video",)
# A command the broker kept (retained) comes again at every reconnect, and would turn back on what
# was turned off since. For what turns the microphone or the camera on, only a fresh one counts.
FRESH_ONLY = ("kiosk_voice", "kiosk_intercom", "intercom_mic", "kiosk_capture", "capture_video")
# After a restart from here a unit is left alone for this many seconds: the changes that come
# sooner are collected, and it restarts once for all of them (Service._hold).
RESTART_GAP = 3.0
# The frame rates of the moving screensaver backgrounds: SETTINGS has the default of an i.MX6, and an i350 draws
# more unless one is chosen (Ha.usualRate in native/Ha.qml).
I350_RATE = "30"
RATES = tuple(s.key for s in SETTINGS if s.key.startswith("screensaver_") and s.key.endswith("_rate"))
NOT_ALLOWED = "not_allowed_on_this_panel"      # why something that needs a permission is refused
# Brilliant's firmware updates (common.FirmwareUpdates). Not a line of SETTINGS: no setting is written.
FIRMWARE_KEY = "firmware_update_block"
# What Home Assistant shows and sends: the block of FirmwareUpdates it stands for.
UPDATE_OPTIONS = {"allowed": "", "lighter block": "lighter", "stronger block": "stronger"}
FIRMWARE_SAYS = ("Lighter block: turns Brilliant's updates off with its own setting, again after each restart. "
                 "Stronger block: also keeps the update service off, even without the kiosk. With either one the panel "
                 "gets no security fixes from Brilliant until you choose allowed again, which puts everything back. "
                 "Removing the kiosk asks whether to turn updates on again.")
SLIDER_KEY = re.compile(r"slider_(target|gang|feed)_([1-9])")     # SLIDER_TARGET_<n>, ... (1-9)
MAX_STRIPS = 9
# What each touch slider entity does, for its attribute "explanation".
SLIDER_SAYS = {
    "target": ("What this touch slider controls: a Home Assistant light such as light.living_room, or the "
               "name of a light wired to this panel. Empty = the slider does nothing."),
    "gang": ("Which of this panel's wired switches the slider works, counted from 1. Used only when the "
             "slider controls a wired light."),
    "feed": ("The wired light that powers the smart bulbs this slider controls. It is switched on when they"
             " need power. A tap also cuts it when Home Assistant or the bulbs can't be reached; "
             "the next restores it. Empty = the slider never touches their power."),
}
# "Night decided by" sensor (Night.decided_by in ha-kiosk-bridge.py): none = Night mode is off.
NIGHT_DECIDERS = ["none", "clock", "entity", "clock_fallback"]
# "Last settings change" sensor.
CHANGE_STATES = ["none", "applied", "unchanged", "refused"]
# A change that restarts the UI restarts the bridge with it (PartOf), and so this service: its
# result is left in this file, next to overrides.env, for the service that starts after it.
CHANGE_FILE = "settings-change"
CHANGE_FRESH = 300                      # seconds such a result is still taken over
# MIN_LEVEL..DAY_LEVEL is the range the ambient script scales the backlight in, and the dimmed
# level is meant to be below the day level: neither is written above the day level.
CAPPED_BY_DAY = ("MIN_LEVEL", "DIM_LEVEL")
# An empty state (a text that is not set) cannot be kept on the broker: an empty retained message
# removes the one that is there. Home Assistant may not listen yet when it is published right after
# a discovery, so such states are said once more this many seconds later. The state of Start tab is
# also sent again, because Home Assistant may have matched the first one against the old options.
RESEND_SECS = 15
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
        cfg["options"] = list(s.names or s.options)
        if s.names:
            pairs = list(zip(s.options, s.names))
            # ensure_ascii=False: Home Assistant's templates do not decode the \u escapes of an emoji correctly.
            words = functools.partial(json.dumps, ensure_ascii=False)
            cfg["value_template"] = "{{ %s.get(value, value) }}" % words(dict(pairs))
            cfg["command_template"] = "{{ %s.get(value, value) }}" % words({n: o for o, n in pairs})
    elif s.kind == "text":
        cfg.update({"mode": "text", "min": s.low, "max": s.high, "pattern": s.pattern})
    if s.kind == "switch":          # besides its state: what is stored, and what keeps it off (switch_said)
        cfg["json_attributes_topic"] = f"{base}/{s.key}/attributes"
    elif s.var in common.PERMISSIONS:       # what it says changes with the panel's kiosk.env
        cfg["json_attributes_topic"] = f"{base}/{s.key}/attributes"
    else:                           # MQTT discovery has no field for a description: an attribute that
        cfg.update(common.explained(cfg["state_topic"], s.says))    # comes with every state
    return cfg


def missing_permission(s, base, cfg=None):
    """The permission in kiosk.env that ``s`` still needs for some of its values, else "". Not asked
    for where a lock refuses it anyway. ``cfg``: the settings in force, for what is on already
    (common.permissions)."""
    return next((name for name in common.permissions(base, s.var, cfg)
                 if not common.permitted(base, name) and not common.denied(base.get(name))), "")


def permission_said(s, base, cfg=None):
    """The permission that is missing, and what may be set without. {} for a setting that never
    needs one."""
    if s.var not in common.GUARDED:
        return {}
    said = {"needs_permission": missing_permission(s, base, cfg)}
    if s.var == "HA_PHOTO_FOLDER":
        said["within"] = str(base.get(s.var) or "").strip().strip("/")
    return said


def switch_said(s, cfg, base):
    """What a switch of SETTINGS says besides on or off. Its state is off while a lock or another
    switch keeps it from doing its job; ``stored`` is the choice that is kept for when it can
    again, and ``blocked_by`` the reason of switch_blocked ("" when nothing keeps it off)."""
    stored = setting_state(s, cfg)
    return {"explanation": s.says, "stored": stored,
            "blocked_by": switch_blocked(s, base, cfg) if stored == "ON" else "", **permission_said(s, base, cfg)}


def text_fits(s, value):
    """Whether ``value`` is one a text line of SETTINGS takes."""
    return (isinstance(value, str) and s.low <= len(value) <= s.high
            and bool(re.fullmatch(s.pattern, value)))


def setting_state(s, cfg, base=None):
    """What one line of SETTINGS shows for the panel's settings ``cfg``: the value as its
    reader takes it, and the default where it is unset or not a value. With ``base`` (kiosk.env
    alone, where the privacy locks count from) a switch is on only where the feature is: not
    while a lock or another switch keeps it off (switch_blocked). None for a text that holds
    something its entity could not show (nothing is published then), unless it may be empty."""
    raw = cfg.get(s.var)
    if s.kind == "number":
        if s.reader == "raw":
            return s.default if raw is None else raw
        return whole(raw, s.default, s.low, s.high)
    if s.kind == "select":
        if s.reader == "nearest":
            try:
                number = float(raw)
            except (TypeError, ValueError):
                return s.default
            return min(s.options, key=lambda option: abs(float(option) - number))
        if s.reader == "stock_art" and not raw:
            raw = OLD_STOCK_ART.get(cfg.get("STOCK_ART"))
        if s.reader == "tab":           # as readTabs in main.qml. If no tab has this name, the first tab opens
            raw = tab_name(raw)
        return raw if raw in s.options else s.default
    if s.kind == "text":
        value = s.default if raw is None else raw
        return value if text_fits(s, value) else "" if text_fits(s, "") else None
    if s.reader == "word":              # ha-kiosk-display.sh: off|0
        return "OFF" if raw in ("off", "0") else "ON"
    if s.reader == "unless_off":        # Screensaver.qml: off for a deny word, else on
        return "OFF" if common.switched_off(raw) else "ON"
    if s.reader == "page":
        return "OFF" if s.options[0] in map(tab_name, (raw or "").split(",")) else "ON"
    if (s.default if raw is None else raw) != "1":
        return "OFF"
    return "OFF" if base is not None and switch_blocked(s, base, cfg) else "ON"


def setting_value(s, payload, cfg):
    """The value to write for a command to one line of SETTINGS, or None when it is not one.
    A number is kept within its range; raises ValueError / OverflowError for anything else.
    ``cfg`` is the panel's settings now (what a "word" switch leaves as it is)."""
    if s.kind == "number":
        return str(max(s.low, min(s.high, int(float(payload)))))
    if s.kind == "select":
        if s.reader == "tab" and payload == FIRST_TAB:
            return ""
        return payload if payload in s.options else None
    if s.kind == "text":
        return payload if text_fits(s, payload) else None
    payload = payload.upper()           # a switch has always taken `on` and `off` as well
    if s.reader == "word" and payload in ("ON", "OFF"):
        return "off" if payload == "OFF" else s.default if setting_state(s, cfg) == "OFF" else cfg.get(s.var, s.default)
    if s.reader == "page" and payload in ("ON", "OFF"):     # keep the other names, even of deleted pages
        hidden, (name,) = cfg.get(s.var, ""), s.options
        if setting_state(s, cfg) == payload:
            return hidden
        others = [other.strip() for other in hidden.split(",") if tab_name(other) not in ("", name)]
        return ",".join(others + [name] * (payload == "OFF"))
    return {"ON": "1", "OFF": "0"}.get(payload)


def _flag(cfg, var):
    return str(cfg.get(var, "")).strip() == "1"


def unit_wanted(unit, base, cfg):
    """Whether an opt-in unit is to run, by the rules of install-local.sh's start(): ``cfg`` is
    kiosk.env with overrides.env on top, ``base`` kiosk.env alone (the privacy locks count
    from there only). None for a unit that always runs (the UI, the display service)."""
    flag = functools.partial(_flag, cfg)
    mic = not common.denied(base.get("ALLOW_MIC"))
    camera = CAMERA_HERE and not common.denied(base.get("ALLOW_CAMERA"))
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
    if s.lock and common.denied(base.get(s.lock)):
        return f"locked_by_{s.lock.lower()}"
    if s.var == "KIOSK_CAPTURE" and not unit_wanted(CAPTURE_UNIT, base, {**cfg, s.var: "1"}):
        return "microphone_locked_and_camera_off"   # install-local.sh would not start the unit
    return ""


def unit_commands(unit, base, cfg):
    """The systemctl calls that apply a changed setting to ``unit``. Every word is fixed here:
    nothing that came over MQTT is ever part of a command. An opt-in unit gets what
    install-local.sh's start() does for it (enable and restart, or disable and stop).

    A unit gives up after some starts in a short time (StartLimitBurst: five in ten seconds, the
    slider unit five in two minutes), systemd counts these restarts too, and Restart=always does
    not bring back a unit whose start was refused. ``reset-failed`` clears that count first, so the
    restart is not refused; a service that keeps failing by itself still stops at its limit."""
    wanted = unit_wanted(unit, base, cfg)
    clear = ["systemctl", "reset-failed", unit]
    if unit == UI_UNIT:
        # The bridge, and so this service, is part of the UI's unit (PartOf) and is restarted
        # with it: the call must not wait for a job that stops its own caller. Always last.
        return [clear, ["systemctl", "--no-block", "restart", unit]]
    if wanted is None:
        return [clear, ["systemctl", "restart", unit]]
    if wanted:
        return [["systemctl", "enable", unit], clear, ["systemctl", "restart", unit]]
    return [["systemctl", "disable", "--now", unit]]


def change_taken_over(path, now):
    """The result a service left in ``path`` before it restarted the UI, and with it itself:
    ("applied", entity key, "") when the file is one this service writes and at most
    CHANGE_FRESH seconds old, else ("none", "", ""). The file is removed either way."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        os.unlink(path)
        if data["entity"] in SETTING_BY_KEY and 0 <= now - float(data["at"]) <= CHANGE_FRESH:
            return "applied", data["entity"], ""
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return "none", "", ""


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
    # Poll intervals for the panel's state. QUIET_SECS: the default of LOAD_POLL_SECS, the fallback
    # poll while the bridge sends change notifications (its Changes: a wired load, a movement, the
    # display's state, a settings file, the night's entity).
    # BLIND_SECS: without notifications, as before. A notification triggers a read immediately (a tap
    # on the wall). Notifications that follow within GATHER_SECS are debounced (dimming sends 5 to 6 a
    # second). SETTLE_SECS after a notification there is one more read, for values that lag behind: the
    # power after dimming, the backlight after a new display state.
    QUIET_SECS, BLIND_SECS, GATHER_SECS, SETTLE_SECS = 10, 1, 0.3, 2
    KINDS = ("load", "motion", "display", "settings", "night")
    reader = None                       # no notifications without the bridge's Changes: poll every second
    look_again = last_word = 0.0
    load_poll = ""                      # LOAD_POLL_SECS as the settings files have it (_poll_display)

    def __init__(self, env, control, bus_info, changes=None):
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
        if changes:
            self.reader = changes.reader(("display", "settings", "night") if self.kiosk_only else self.KINDS)
        self.device_id = str(env.get("MQTT_DEVICE_ID", "")).strip()
        try:
            drop_not_allowed()
        except OSError as e:                # it does not count either way (common.may_set)
            print(f"mqtt: {OVERRIDES}: {e}", flush=True)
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
        with self.paging:
            self._look_for_pages(read_env(KIOSK_ENV))
            offered = self.offered
            for s in offered.values():
                self._cfg(s.kind, s.key, setting_config(s, b))
            if self.pages is not None:      # remove switches of pages deleted while this service was stopped
                self._withdraw_recorded("switch", PAGE_KEY, offered)
        if not CAMERA_HERE:             # an i350 that was offered the camera's switch by an earlier build
            self._withdraw_recorded("switch", re.compile("|".join(NEEDS_CAMERA)), ())
        self._publish_sliders()
        self._cfg("sensor", "night_decided_by", {"name": "Night decided by", "icon": "mdi:weather-night",
                                                 "entity_category": "diagnostic", "device_class": "enum",
                                                 "options": NIGHT_DECIDERS,
                                                 "state_topic": f"{b}/night_decided_by",
                                                 "json_attributes_topic": f"{b}/night_decided_by/attributes"})
        self._cfg("sensor", "settings_change", {"name": "Last settings change", "icon": "mdi:cog-sync",
                                                "entity_category": "diagnostic", "device_class": "enum",
                                                "options": CHANGE_STATES,
                                                "state_topic": f"{b}/settings_change",
                                                "json_attributes_topic": f"{b}/settings_change/attributes"})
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
        self.said = None
        self.next_diag = self.next_updates = 0.0
        self.updates_offered = False
        self.resend_at = time.time() + RESEND_SECS
        self.publish_privacy()

    # ---------- the settings and the touch sliders ----------
    strips = gangs = strips_said = 0    # touch sliders offered, gangs, and what the panel said it has
    resend_at = 0.0                     # when the empty states are said once more (RESEND_SECS)
    on_written = None                   # the bridge's: called with the settings a command wrote
    night_decided_by = None             # the bridge's: the "Night decided by" sensor's state and attributes
    pages = None                        # {name: (title, kind)} of the dashboard's pages; None: not read yet
    paging = threading.Lock()           # held while the pages are read and published: two threads do this
    pages_seen = None                   # modification time and size of the file they were read from (_look_for_pages)
    said = None                         # the settings the states were last worked out from (_poll_settings)
    change = ("none", "", "")           # the last command for a setting: outcome, entity, reason
    command_key = ""
    restarts = threading.Lock()         # for the two below (_hold)

    @property
    def restarted(self):
        """unit: when it was last restarted from here (monotonic)."""
        return vars(self).setdefault("_restarted", {})

    @property
    def waiting(self):
        """The units whose restart waits (_hold)."""
        return vars(self).setdefault("_waiting", set())

    @property
    def offered(self):
        """The lines of SETTINGS this panel has, by key, with this panel's defaults. Also a switch for
        each dashboard page, and those pages as options of Start tab."""
        without = () if common.slider_strips_present() else SLIDER_ONLY
        imx6 = common.is_imx6(BL)
        without += I350_ONLY if imx6 else IMX6_ONLY
        if not CAMERA_HERE:
            without += NEEDS_CAMERA
        faster = () if imx6 else RATES
        offered = {key: s._replace(default=I350_RATE) if key in faster else s
                   for key, s in SETTING_BY_KEY.items() if key not in without}
        pages = self.pages or {}
        tabs = {FIRST_TAB: offered["start_tab"].names[0]}
        for name, title in {**{name: title for name, (title, _kind) in pages.items()}, **OWN_TABS}.items():
            tabs[name] = title if title not in tabs.values() else f"{title} ({name})"   # for example, a page with the title Security
        offered["start_tab"] = offered["start_tab"]._replace(options=tuple(tabs), names=tuple(tabs.values()))
        # Pages with a kind are the Music and Cameras tabs, which already have a switch.
        offered.update({page_key(name): _page(name, title) for name, (title, kind) in pages.items() if not kind})
        return offered

    def _look_for_pages(self, base):
        """Read the dashboard's pages if the file has changed. Returns True if the pages are different.
        If the file cannot be read, the known pages are kept, so that no switch is removed by mistake."""
        if not base:                    # kiosk.env could not be read
            return False
        was = self.pages
        if not base.get("LAYOUT_DASHBOARD"):    # this panel has no dashboard: ignore the file
            self.pages, self.pages_seen = {}, None
        else:
            try:
                about = os.stat(PAGES)
                seen = (about.st_mtime_ns, about.st_size)
                if seen == self.pages_seen:
                    return False
                with open(PAGES, encoding="utf-8") as f:
                    pages = {page["tab"]: (" ".join(page["title"].split()), page["kind"])
                             for page in json.load(f)["pages"]}
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                return False            # missing, incomplete, or written by an older version
            self.pages, self.pages_seen = pages, seen
        return list(self.pages.items()) != list((was or {}).items())

    def _publish_pages(self):
        """Publish a switch for each page and the options of Start tab. Remove the switches of deleted pages."""
        offered = self.offered
        for s in offered.values():
            if s.reader in ("page", "tab"):
                self._cfg(s.kind, s.key, setting_config(s, self.base))
                self.last.pop(s.key, None)      # send the state again: the title of the selected tab may have changed
        self._withdraw_recorded("switch", PAGE_KEY, offered)
        self.said = None
        self.resend_at = time.time() + RESEND_SECS

    def _withdraw_recorded(self, component, pattern, keep):
        """Remove our retained discovery for the entities of ``component`` whose key matches
        ``pattern`` and is not in ``keep``: only those this panel recorded publishing."""
        prefix = f"{self.disc}/{component}/{self.node}/"
        for topic in sorted(common.read_topics(topics.path)):
            key = topic[len(prefix):-len("/config")] if topic.startswith(prefix) else ""
            if pattern.fullmatch(key) and key not in keep:
                self.c.publish(topic, "", retain=True)
                topics.discard(topic)

    def _slider_strips(self):
        """(strips, gangs): how many physical touch sliders Home Assistant is offered, and how many
        gangs the panel has. As many touch sliders as the panel says it has (a plug-in panel has two
        and no gang at all), else one per gang; on a panel that has their input device, and no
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

    def _publish_sliders(self):
        b = self.base
        self.strips, self.gangs = self._slider_strips()
        keep = {"text": set(), "select": set()}
        for n in range(1, self.strips + 1):
            for kind, name, icon, most in (
                    ("target", f"Slider {n} controls", "mdi:gesture-swipe-vertical", 255),
                    ("feed", f"Slider {n} feed", "mdi:power-plug-outline", common.LOAD_LABEL_MAX)):
                if kind == "feed" and not self.gangs:
                    continue                    # no wired load that could power a bulb
                key = f"slider_{kind}_{n}"
                keep["text"].add(key)
                self._cfg("text", key, {"name": name, "icon": icon, "mode": "text", "min": 0,
                                        "max": most, "pattern": f"{SAFE_TEXT}*",
                                        "state_topic": f"{b}/{key}", "command_topic": f"{b}/{key}/set",
                                        "entity_category": "config",
                                        **common.explained(f"{b}/{key}", SLIDER_SAYS[kind])})
            if not self.gangs:
                continue
            key = f"slider_gang_{n}"
            keep["select"].add(key)
            self._cfg("select", key, {"name": f"Slider {n} gang", "icon": "mdi:numeric",
                                      "options": [str(g) for g in range(1, self.gangs + 1)],
                                      "state_topic": f"{b}/{key}", "command_topic": f"{b}/{key}/set",
                                      "entity_category": "config",
                                      **common.explained(f"{b}/{key}", SLIDER_SAYS["gang"])})
        # Never withdrawn on the strength of a failed bus read.
        if self.peripherals and (self.gangs or self.strips_said or not common.slider_strips_present()):
            for component, keys in keep.items():
                self._withdraw_recorded(component, SLIDER_KEY, keys)

    def _settings(self):
        """The panel's settings right now: kiosk.env with overrides.env on top."""
        return common.with_overrides(read_env(KIOSK_ENV), read_env(OVERRIDES))

    def _wired_names(self, switchable=False):
        """{gang (1 = the first): the name Brilliant shows for its load}, read from the bus now.
        With ``switchable`` only the loads that can be switched: an always-on (smart bulb) load
        has no `on`, and the slider service stops every touch slider when one is set to drive it."""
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

    def _write(self, values, restart):
        """Write settings that passed their checks, unless that is what the panel has already."""
        cfg = self._settings()
        if all(cfg.get(var, "") == value for var, value in values.items()):
            return "unchanged", ""
        failed = []
        try:
            done = set_overrides(values, restart, failed, self._before_ui, self._hold)
        except OSError as e:        # /var full or read-only: nothing changed, nothing was restarted
            print(f"mqtt: {OVERRIDES}: {e}", flush=True)
            if any(read_env(OVERRIDES).get(var) != value for var, value in values.items()):
                return "refused", "not_written"
            done = failed.append(["systemctl"]) or True     # written, but systemctl did not start
        if done is None:
            return "refused", "unsafe_value"
        self.env.update(values)     # what this service itself reads (MOTION_CLEAR_SECS)
        try:
            if self.on_written:
                self.on_written(values)
        except Exception as e:  # noqa: BLE001 - the setting is written: its reader finds it later
            print(f"mqtt: {e}", flush=True)
        if failed:                  # written, but systemctl refused: the service has the old value
            print(f"mqtt: {' '.join(failed[0])}: failed", flush=True)
            return "applied", "restart_failed"
        return "applied", ""

    @staticmethod
    def _change_file():
        return os.path.join(os.path.dirname(OVERRIDES), CHANGE_FILE)

    def _hold(self, unit):
        """Whether a restart of ``unit`` waits: it was restarted from here less than RESTART_GAP
        seconds ago. It is then restarted once, for all the changes that came meanwhile
        (_restart_waiting, by a timer). Six restarts in ten seconds are more than systemd starts."""
        now = time.monotonic()
        with self.restarts:
            since = now - self.restarted.get(unit, -RESTART_GAP)
            if since < RESTART_GAP:
                self.waiting.add(unit)
                # A timer of its own, set once per wait: nothing looks for this every second, and
                # it does not depend on how often the poll loop comes round.
                self._set_timer(RESTART_GAP - since)
                return True
            self.restarted[unit] = now
            self.waiting.discard(unit)
            return False

    def _set_timer(self, seconds):
        timer = threading.Timer(seconds, self._timer_due)
        timer.daemon = True
        timer.start()

    def _timer_due(self):
        """What _hold's timer runs, on a thread of its own: nothing else catches what goes wrong
        here, and nothing else comes back for a unit that still waits (a timer may be a moment
        early, and another unit's gap may end later)."""
        try:
            self._restart_waiting()
        except Exception as e:  # noqa: BLE001 - logged; the settings are written already
            print(f"mqtt: restart after a wait: {e}", flush=True)
        now = time.monotonic()
        with self.restarts:
            left = [RESTART_GAP - (now - self.restarted.get(unit, now)) for unit in self.waiting]
        if left:
            self._set_timer(max(0.1, min(left)))

    def _restart_waiting(self, every=False):
        """Restart the units that waited long enough (_timer_due calls it); ``every``: all that
        wait, now."""
        now = time.monotonic()
        with self.restarts:
            due = {unit for unit in self.waiting
                   if every or now - self.restarted.get(unit, -RESTART_GAP) >= RESTART_GAP}
            self.waiting.difference_update(due)
            self.restarted.update(dict.fromkeys(due, now))
        if not due:
            return
        failed = []
        restart_units(tuple(due), failed, self._before_ui)
        if failed:
            print(f"mqtt: {' '.join(failed[0])}: failed", flush=True)
            self.change = ("applied", self.command_key, "restart_failed")
            self._publish_change()      # now: the poll loop may not come round for a while

    def _before_ui(self):
        """Just before the UI is restarted, which ends this service: what still waits for its
        restart gets it now, or it would be forgotten."""
        with self.restarts:
            self.waiting.discard(UI_UNIT)
            self.waiting.discard(DISPLAY_UNIT)      # the UI's restart restarts it too
        self._restart_waiting(every=True)
        self._hand_over()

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
        # The permission counts against what comes of the change: with this value, nothing that
        # is on may lack its permission (the intercom, once its microphone is turned back on).
        after = {**cfg, s.var: value}
        if not all(common.may_set(base, var, after[var], after) for var in common.GUARDED if var in after):
            return "refused", NOT_ALLOWED
        if (CAPTURE_UNIT in restart and UI_UNIT not in s.restart
                and unit_wanted(CAPTURE_UNIT, base, cfg) != unit_wanted(CAPTURE_UNIT, base, {**cfg, s.var: value})):
            restart += (UI_UNIT,)       # the capture service comes or goes with this one too
        if s.var in CAPPED_BY_DAY:
            value = str(min(int(value), int(whole(cfg.get("DAY_LEVEL"), 15, 1, 15))))
        return self._write({s.var: value}, restart)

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
            # With a wired load named for the touch slider, only a gang that carries that name: on
            # any other the slider service stops.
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
        if not on_gangs:            # always-on: the slider service would stop every touch slider
            return "refused", "not_a_switchable_load"
        gang = now("GANG") or str(n)
        values = {var: payload, f"SLIDER_GANG_{n}": gang if gang in on_gangs else on_gangs[0]}
        if kind == "target" and now("FEED"):
            values[f"SLIDER_FEED_{n}"] = ""             # a feed only goes with a light
        return self._write(values, (SLIDERS_UNIT,))

    def _setting_command(self, key, topic, payload):
        """Handle a command for the entity ``key`` when that is one of SETTINGS or a touch slider."""
        slider = SLIDER_KEY.fullmatch(key)
        if not (key in self.offered or slider or (key == FIRMWARE_KEY and self.updates)):
            return
        self.command_key = key
        try:
            if key == FIRMWARE_KEY:
                outcome, why = self._set_updates(payload)
            elif slider:
                outcome, why = self._set_slider(slider.group(1), int(slider.group(2)), payload)
            else:
                outcome, why = self._set_setting(self.offered[key], payload)
        except (ValueError, OverflowError):
            outcome, why = "refused", "not_a_number"
        if outcome == "refused":
            print(f"mqtt: {topic}: refused ({why}), the old value stays", flush=True)
        self.change = (outcome, key, why)
        self.last.pop(key, None)            # say the value again, also after a refusal
        self.said = None
        if key == FIRMWARE_KEY:
            self.next_updates = 0.0
        try:                                # now, not at the poll loop's next look
            self._poll_settings()
        except Exception as e:  # noqa: BLE001 - the next look says it
            print(f"mqtt: {topic}: {e}", flush=True)

    # ---------- Brilliant's firmware updates ----------
    updates = None                      # the bridge's common.FirmwareUpdates
    next_updates = 0.0                  # the next look at them; math.inf: when something changes them
    updates_offered = False             # whether the entity was announced since the last discovery

    def _set_updates(self, payload):
        wanted = UPDATE_OPTIONS.get(payload)
        if wanted is None:
            return "refused", "not_an_option"
        if wanted and not common.permitted(read_env(KIOSK_ENV), common.FIRMWARE_PERMISSION):
            return "refused", NOT_ALLOWED
        try:
            state = self.updates.state()
            if state is None:
                return "refused", "no_updater"
            if state == wanted == self.updates.kept() and (wanted or self.updates.running()):
                return "unchanged", ""
            done = self.updates.block(wanted) if wanted else self.updates.allow()
        except Exception as e:  # noqa: BLE001 - the bus, systemctl, or the disk: said like any refusal
            print(f"mqtt: firmware updates: {e}", flush=True)
            done = False
        return ("applied", "") if done else ("refused", "updater_did_not_follow")

    def _poll_updates(self):
        """What is in force, read when the kiosk may have changed it: after a discovery, a command, or
        a block that was applied again. Not all the time, for something that hardly ever changes.
        Offered only where Brilliant has its switch; the attributes come with the settings
        (_publish_settings)."""
        if self.updates and (self.updates.changed or time.time() >= self.next_updates):
            self.updates.changed, self.next_updates = False, math.inf   # first: a change during the look counts
            try:
                state = self.updates.state()
            except Exception as e:  # noqa: BLE001 - must not stop the poll: at the next look
                print(f"mqtt: firmware updates: {e}", flush=True)
                state = None
            if state in (None, "starting"):         # no answer yet
                self.next_updates = time.time() + int(whole(self.env.get("DIAG_SECS"), 60, 1, 86400))
            if state is not None:
                if not self.updates_offered:
                    self.updates_offered, self.said = True, None
                    b = f"{self.base}/{FIRMWARE_KEY}"
                    self._cfg("select", FIRMWARE_KEY, {
                        "name": "Firmware updates (experimental)", "icon": "mdi:cloud-off-outline",
                        "options": list(UPDATE_OPTIONS), "entity_category": "config", "state_topic": b,
                        "json_attributes_topic": f"{b}/attributes", "command_topic": f"{b}/set"})
                if state != "starting":             # else what was said before stays, until it is known
                    self._pub(FIRMWARE_KEY, next(o for o, block in UPDATE_OPTIONS.items() if block == state))

    def _publish_change(self):
        state, entity, why = self.change
        self._pub("settings_change", state)
        self._pub("settings_change/attributes",
                  json.dumps({"entity": entity or None, "reason": why or None}, sort_keys=True))

    def _poll_settings(self, cfg=None, base=None):
        """The states of SETTINGS and the touch sliders, from the panel's settings (``cfg``, and
        ``base``: kiosk.env alone, where the privacy locks count from; both as _poll_display has
        just read them, so the files are read once a look)."""
        cfg = self._settings() if cfg is None else cfg
        base = read_env(KIOSK_ENV) if base is None else base
        if self.resend_at and time.time() >= self.resend_at:
            self.resend_at = 0.0
            for key in [key for key, value in self.last.items() if value == "" or key == "start_tab"]:
                del self.last[key]
            self.said = None
        if not self.paging.acquire(blocking=False):     # the other thread is publishing: try again later
            self.look_again = time.time() + self.BLIND_SECS
        else:
            try:
                if self._look_for_pages(base):
                    self._publish_pages()
            finally:
                self.paging.release()
        # This runs once a second. The states come from the two files alone: with the same settings
        # as at the last look, and nothing to say again, there is nothing to work out.
        seen = (cfg, base, self.strips, self.gangs)
        if seen != self.said:
            self.said = seen
            self._publish_settings(cfg, base)
        self._publish_change()

    def _publish_settings(self, cfg, base):
        for s in self.offered.values():
            state = setting_state(s, cfg, base)
            if state is not None:
                self._pub(s.key, state)
            if s.kind == "switch":
                self._pub(f"{s.key}/attributes", json.dumps(switch_said(s, cfg, base)))
            elif s.var in common.PERMISSIONS:
                self._pub(f"{s.key}/attributes", json.dumps({"explanation": s.says, **permission_said(s, base, cfg)}))
        if self.updates_offered:
            given = common.permitted(base, common.FIRMWARE_PERMISSION)
            self._pub(f"{FIRMWARE_KEY}/attributes", json.dumps({
                "explanation": FIRMWARE_SAYS,
                "needs_permission": "" if given else common.FIRMWARE_PERMISSION}))
        for n in range(1, self.strips + 1):
            for part in ("target", "feed") if self.gangs else ("target",):
                value = str(cfg.get(f"SLIDER_{part.upper()}_{n}", "")).strip()
                self._pub(f"slider_{part}_{n}", value if len(value) <= 255 else "")
            if not self.gangs:
                continue
            gang = str(cfg.get(f"SLIDER_GANG_{n}", "")).strip()
            self._pub(f"slider_gang_{n}", gang if gang.isdigit() and 1 <= int(gang) <= self.gangs else str(n))

    def publish_privacy(self):
        """Mic / camera locks (ALLOW_MIC / ALLOW_CAMERA = 0, deny wins at install) and the group."""
        mic, cam = (common.denied(self.env.get(k)) for k in ("ALLOW_MIC", "ALLOW_CAMERA"))
        state = ("mic_and_camera_locked" if mic and cam else "mic_locked" if mic
                 else "camera_locked" if cam else "open")
        self._pub("privacy", state)
        self._pub("privacy/attributes", json.dumps({
            "mic": "locked" if mic else "allowed", "camera": "locked" if cam else "allowed",
            "group": str(self.env.get("PANEL_GROUP", "")).strip()}, sort_keys=True))

    # ---------- Brilliant's Smart Dimmers and Smart Plugs ----------
    # Smart Dimmers and Smart Plugs belong to the home, and every panel reaches them over Bluetooth
    # mesh. Home Assistant gets a switch "Add <name>" for each one found, off at first. Turned on,
    # it adds a light for a dimmer and a switch (outlet) for a plug, which may feed anything.
    # One panel serves them all. Every panel that can read them says so every MESH_BEAT seconds
    # (<MQTT_BASE>/mesh/offers/<node>), and the first by name of those that are connected and were
    # heard of late does it (mesh_server). A panel that leaves is known by its availability (the
    # broker's last will), one that hangs by its silence, and the next takes over. The entities
    # are available while the serving panel is connected and its <base>/mesh_serving says that
    # it serves: each panel takes that word back when it connects, so none is left from before.
    # What was added is the retained <MQTT_BASE>/mesh/<id>/added (ON or OFF), which only the serving
    # panel writes. Each panel also keeps it in MESH_ADDED, for a broker that lost what it kept.
    # MESH_LIGHTS=off in a panel's settings file keeps that panel out of it.
    mesh = {}                # what this panel serves now: {id: (name, kind, added)}
    mesh_offered = False     # whether it offers to serve them
    mesh_online = False      # what its mesh_serving says; stays so when another panel takes over
    mesh_fails = 0           # looks in a row at which they could not be read
    mesh_connected = 0.0     # when the broker last took this panel (time.monotonic())
    mesh_again = 0.0         # when what there is gets said again
    mesh_beat = 0.0          # when it last said that it offers
    mesh_missed = None       # {id: good looks in a row it was missing from}
    mesh_wait = 0.0          # a panel that cannot read them looks again at this time, not every second
    mesh_said = None         # {id or id/added: what was last published}; not in self.last, which is _poll_loop's
    mesh_added = None        # the ids of those that were added (read from MESH_ADDED at first use)
    mesh_left = {}           # what it served when it stepped back with none to see: {id: (name, kind, added)}
    mesh_left_since = 0.0    # since when the bus lists none and no other panel offers to serve them
    peers_online = None      # {panel: connected?}, as the panels' availability says
    peers_offer = None       # {panel: when its offer was last heard}

    @property
    def root(self):
        return self.base.rsplit("/", 1)[0]      # MQTT_BASE

    @property
    def mroot(self):
        return f"{self.root}/mesh"

    def _mesh_serving(self, yes):
        self.mesh_online = yes
        self.c.publish(f"{self.base}/mesh_serving", "online" if yes else "offline", retain=True)

    def _mesh_wanted(self):
        """This panel takes part. Not beside another integration, which publishes the panel itself
        (brilliant-mqtt has these devices too)."""
        return not self.kiosk_only and str(self.env.get("MESH_LIGHTS", "")).strip().lower() not in MESH_OFF

    def _mesh_peers(self):
        if self.peers_online is None:
            self.peers_online, self.peers_offer = {}, {}
        return self.peers_online, self.peers_offer

    def _mesh_told(self):
        if self.mesh_said is None:
            self.mesh_said = {}
        return self.mesh_said

    def _mesh_picks(self):
        if self.mesh_added is None:
            self.mesh_added = read_added(MESH_ADDED)
        return self.mesh_added

    def _mesh_pick(self, i, on):
        """Remember that a device was added, or taken out again."""
        added = self._mesh_picks()
        if (i in added) == on or (on and len(added) >= MESH_MOST):
            return
        (added.add if on else added.discard)(i)
        try:
            write_added(MESH_ADDED, added)
        except OSError as e:
            print(f"mqtt: {MESH_ADDED}: {e}", flush=True)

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
        """The discovery topic of a device that was added, or of its "Add" switch (kind "add")."""
        if kind == "add":
            return f"{self.disc}/switch/brilliant_mesh/{i}_added/config"
        return f"{self.disc}/{'switch' if kind == 'plug' else 'light'}/brilliant_mesh/{i}/config"

    def _mesh_config(self, i, name, kind):
        m = f"{self.mroot}/{i}"
        if kind == "add":
            entity = {"unique_id": f"brilliant_mesh_{i}_added", "name": f"Add {name}",
                      "icon": "mdi:plus-circle-outline", "entity_category": "config",
                      "state_topic": f"{m}/added", "command_topic": f"{m}/added/set"}
        else:
            # A plug has the topics of a light: the same words go both ways.
            level = {"brightness": True, "brightness_scale": 100} if kind == "dimmer" else {}
            plug = {"device_class": "outlet", "value_template": "{{ value_json.state }}",
                    "state_on": "ON", "state_off": "OFF",
                    "payload_on": '{"state": "ON"}', "payload_off": '{"state": "OFF"}'}
            entity = {"unique_id": f"brilliant_mesh_{i}", "name": name,
                      **(plug if kind == "plug" else {"schema": "json", **level}),
                      "state_topic": f"{m}/state", "command_topic": f"{m}/set"}
        return {**entity,
                # Available while the panel that serves it is connected, and says that it serves.
                "availability": [{"topic": f"{self.base}/availability"}, {"topic": f"{self.base}/mesh_serving"}],
                "availability_mode": "all",
                "device": {"identifiers": ["brilliant_smart_switches"],
                           "name": "Brilliant Smart Switches", "manufacturer": "Brilliant"}}

    def _mesh_leave(self, others):
        """Stop serving them. With no other panel to take over, their entities say so: unavailable.
        Also later, when the one that was to take over could not serve them either."""
        if self.mesh_online and not others:
            self._mesh_serving(False)
        self.mesh, self.mesh_missed = {}, None

    def _mesh_loop(self):
        """A look every second, apart from the panel's own polling (_poll_loop) and whatever that
        waits for. The limits above count on it: some are numbers of looks, an offer has to be said
        again before the others take it for stale (MESH_STALE), and a new state should be in Home
        Assistant a second after a command. Only the serving panel reads the bus each time."""
        while True:
            self._mesh_look()
            time.sleep(1)

    def _mesh_look(self):
        if self.kiosk_only or not self.c.is_connected():
            return
        try:
            self._poll_mesh()
        except Exception as e:  # noqa: BLE001 - the next look may go well
            print(f"mqtt: Smart Dimmers and Smart Plugs: {e}", flush=True)

    def _mesh_none(self, now, others, empty):
        """A look that showed no device. `empty`: the bus was read and its mesh device lists none,
        as after the last one was removed in Brilliant's app, or only for a moment. The panel steps
        back as for any failed look, and takes what it served out of Home Assistant when the bus has
        listed none for MESH_NONE s on end with no other panel offering (one that offers can read them)."""
        if self.mesh_fails >= MESH_FAILS:
            if self.mesh:
                self.mesh_left, self.mesh_left_since = self.mesh, now
            self._mesh_offer(False, now)
            self._mesh_leave(others)
            self.mesh_wait = now + MESH_STALE
        if others or not empty:
            self.mesh_left_since = now
        if self.mesh_left and now - self.mesh_left_since >= MESH_NONE:
            for i, (_name, kind, picked) in self.mesh_left.items():
                self.c.publish(self._mesh_topic(i, "add"), "", retain=True)
                if picked:
                    self.c.publish(self._mesh_topic(i, kind), "", retain=True)
            print(f"mqtt: Smart Dimmers and Smart Plugs: none left, {len(self.mesh_left)} taken out"
                  " of Home Assistant", flush=True)
            self.mesh_left = {}

    def _poll_mesh(self):
        now = time.monotonic()
        if now - self.mesh_connected < MESH_SETTLE:
            return                      # the others' words are still arriving
        serving, others = self._mesh_turn(now)
        if not self._mesh_wanted():
            self._mesh_offer(False, now)
            self._mesh_leave(others)
            self.mesh_left = {}
            return
        if self.mesh_offered and not serving:
            self._mesh_offer(True, now)     # still there, should the serving panel go
            self._mesh_leave(True)          # another panel's turn
            return
        if not self.mesh_offered and now < self.mesh_wait:
            self._mesh_leave(others)        # the others may have stepped back too
            return
        seen = error = None
        try:
            seen = self.control.mesh()      # None: the bus has no mesh device to read
        except Exception as e:  # noqa: BLE001 - after MESH_FAILS another panel gets the turn
            error = e
        found = mesh_switches(seen or {})
        if not found:
            # Said once. A home without any stays quiet.
            if not self.mesh_fails and (self.mesh_offered or error):
                print(f"mqtt: Smart Dimmers and Smart Plugs: {error or 'none found'}", flush=True)
            self.mesh_fails += 1
            self._mesh_none(now, others, seen == {})    # listed, but not readable, is not "none"
            return
        self.mesh_fails = 0
        offered = self.mesh_offered
        self._mesh_offer(True, now)
        if not offered:                 # it reads them: in line, and it serves from the next look on if it is its turn
            return
        if self.mesh_left:
            # It serves again after a time with none to see. Those it served before and does not
            # find now are counted as missing from here on, and go after MESH_GONE looks.
            self.mesh = self.mesh_left
            self.mesh_left, self.mesh_again = {}, 0.0       # and all of it is said again
        # One that a look does not show stays for MESH_GONE looks: only then was it taken out of the home.
        missed = self.mesh_missed if self.mesh_missed is not None else {}
        for i in set(self.mesh) - set(found):
            missed[i] = missed.get(i, 0) + 1
        gone = {i for i, n in missed.items() if n >= MESH_GONE}
        self.mesh_missed = {i: n for i, n in missed.items() if i not in found and i not in gone}
        added, said = self._mesh_picks(), self._mesh_told()
        shown = {i: (*self.mesh[i][:2], i in added) for i in self.mesh_missed if i in self.mesh}
        shown.update({i: (name, kind, i in added) for i, (name, kind, _state) in found.items()})
        if shown != self.mesh or now >= self.mesh_again:
            for i, (name, kind, picked) in shown.items():
                for what in ("add", kind) if picked else ("add",):
                    self.c.publish(self._mesh_topic(i, what), json.dumps(self._mesh_config(i, name, what)),
                                   retain=True)
                said.pop(i, None)
                said.pop(f"{i}/added", None)
            self._mesh_serving(True)
            self.mesh_again = now + MESH_REFRESH
        for i, (_name, kind, picked) in self.mesh.items():
            # Out of Home Assistant: one that left the home, with its "Add" switch, and one whose
            # "Add" switch was turned off. Only here, where a command was seen: never because the
            # broker or the file has nothing to say about it.
            if i in gone:
                self.c.publish(self._mesh_topic(i, "add"), "", retain=True)
            if picked and (i in gone or not shown[i][2]):
                self.c.publish(self._mesh_topic(i, kind), "", retain=True)
        self.mesh = shown
        for i, (_name, _kind, picked) in shown.items():
            word = "ON" if picked else "OFF"
            if said.get(f"{i}/added") != word:
                said[f"{i}/added"] = word
                self.c.publish(f"{self.mroot}/{i}/added", word, retain=True)
        for i, (_name, _kind, state) in found.items():
            if shown[i][2] and said.get(i) != state:
                said[i] = state
                self.c.publish(f"{self.mroot}/{i}/state", state, retain=True)

    def _mesh_message(self, topic, payload, retained):
        """True when the message was about the Smart Dimmers and Smart Plugs: another panel coming
        or going, one offering to serve them, what was added, or a command, which only the serving
        panel carries out. A retained command comes again at every reconnect: it is of some other
        time."""
        parts = topic.split("/")
        online, offers = self._mesh_peers()
        mesh = self.mesh                # what it serves at this moment: the poll replaces it
        if topic.startswith(self.mroot + "/"):
            name = topic[len(self.mroot) + 1:]
            i, _, what = name.partition("/")
            if i == "offers":
                if payload:
                    offers[what] = time.monotonic()
                else:
                    offers.pop(what, None)
            elif not MESH_ID.fullmatch(i):
                pass
            elif what == "added":
                # The broker's kept word, or the serving panel's. A serving panel hears its own.
                if retained or not mesh:
                    self._mesh_pick(i, payload == "ON")
            elif what == "added/set":
                if i in mesh and not retained and payload in ("ON", "OFF"):
                    self._mesh_pick(i, payload == "ON")     # the next look adds it, or takes it out
            elif what == "set":
                if i in mesh and mesh[i][2] and not retained:
                    self.control.apply_mesh(self._load_request(payload), i)
                    self._mesh_told().pop(i, None)         # the next look sends its state again
            return True
        if topic.startswith(self.root + "/") and parts[-1] == "availability" and len(parts) == self.root.count("/") + 3:
            online[parts[-2]] = payload == "online"
            return True
        return False

    # ---------- connection ----------
    def start(self):
        self.c.connect_async(self.env["MQTT_HOST"], int(self.env.get("MQTT_PORT", "1883")), keepalive=30)
        self.c.loop_start()
        threading.Thread(target=self._poll_loop, daemon=True).start()
        threading.Thread(target=self._mesh_loop, daemon=True).start()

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
        # The Smart Dimmers and Smart Plugs. This panel does not serve or offer yet: its words of
        # before it restarted are taken back. Then: who is connected, who offers to serve them,
        # what was added, commands.
        self.peers_online, self.peers_offer = {}, {}
        self.mesh, self.mesh_missed, self.mesh_offered = {}, None, False
        self.mesh_left_since = time.monotonic()         # nothing was heard of the others meanwhile
        client.publish(f"{self.mroot}/offers/{self.node}", "", retain=True)
        self._mesh_serving(False)
        if self._mesh_wanted():
            client.subscribe(f"{self.root}/+/availability")
            client.subscribe(f"{self.mroot}/offers/+")
            for what in ("set", "added", "added/set"):
                client.subscribe(f"{self.mroot}/+/{what}")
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
        if msg.retain and topic.startswith((f"{self.base}/load", f"{self.base}/wake/",
                                            f"{self.base}/{FIRMWARE_KEY}/")):
            return      # a retained command is an old one, replayed at every reconnect
        if msg.retain and topic in {f"{self.base}/{key}/set" for key in FRESH_ONLY}:
            print(f"mqtt: {topic}: a retained command is ignored", flush=True)
            return
        try:
            if self._mesh_message(topic, payload, msg.retain):
                return
            if topic == f"{self.disc}/status":
                if payload == "online":
                    self.publish_discovery()
                    self.mesh_again = 0.0       # and the Smart Dimmers and Smart Plugs too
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
            elif topic.startswith(self.base + "/") and topic.endswith("/set"):
                self._setting_command(topic[len(self.base) + 1:-len("/set")], topic, payload)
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

    # Changes a read can find that were not announced: the kind, and the prefix of its keys in self.last.
    FOUND = (("load", "load"), ("display", "display_state"))

    def _poll_loop(self):
        while True:
            before = dict(self.last)
            try:
                self._poll()
            except Exception as e:
                print(f"mqtt: poll: {e}", flush=True)
            if self.reader:
                # A copy: the MQTT thread adds and removes keys meanwhile.
                for kind in self._found(before, dict(self.last)):
                    self.reader.found(kind)
            if self._wait():
                self.look_again = time.time() + self.SETTLE_SECS
                if time.time() - self.last_word < self.GATHER_SECS:
                    time.sleep(self.GATHER_SECS)
                self.last_word = time.time()

    @classmethod
    def _found(cls, before, after):
        """The kinds of which a state that was known has changed between two looks."""
        return [kind for kind, key in cls.FOUND
                if any(k.startswith(key) and k.endswith("state") and before.get(k) not in (None, v)
                       for k, v in after.items())]

    def _quiet_secs(self):
        """LOAD_POLL_SECS: the fallback poll interval while the bridge sends change notifications,
        1 to 60 seconds (default QUIET_SECS). It is also how often a load's power is read while
        nothing is switched or dimmed."""
        try:
            secs = float(self.load_poll or getattr(self, "env", {}).get("LOAD_POLL_SECS", self.QUIET_SECS))
        except (TypeError, ValueError):
            return float(self.QUIET_SECS)
        return max(1.0, min(60.0, secs)) if secs == secs else float(self.QUIET_SECS)

    def _wait(self):
        """Blocks until the bridge notifies of a change, or the fallback poll is due. True if notified."""
        if not self.reader:
            time.sleep(self.BLIND_SECS)
            return False
        quiet = self._quiet_secs()
        for moment in (self.motion_until, self.look_again):   # the movement is said to be over at the first
            if moment > time.time():
                quiet = max(0.2, min(quiet, moment - time.time()))
        return self.reader.wait(quiet, self.BLIND_SECS)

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
        # Loads are read when the bus notifies of a change (see _wait), so a tap on the wall and its power
        # show up in HA at once; the diagnostics are polled every DIAG_SECS (Brilliant's bus only pushes
        # power changes above ~40 W / 10 %, temperature is effectively poll-only).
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
            self.next_diag = time.time() + int(whole(self.env.get("DIAG_SECS"), 60, 1, 86400))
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
        clear_secs = int(whole(self.env.get("MOTION_CLEAR_SECS"), 60, 0, 86400))
        self.motion_until, detected = motion_window(moved, time.time(), self.motion_until, clear_secs)
        # Waking the screen is the bridge's job (watch_motion), so it works without MQTT (#28).
        self._pub("motion", "ON" if time.time() < self.motion_until else "OFF")
        self._poll_display()

    def _poll_display(self):
        # The two settings files are read once a look, for all that goes by them.
        base = read_env(KIOSK_ENV)
        cfg = common.with_overrides(base, read_env(OVERRIDES))
        self.load_poll = cfg.get("LOAD_POLL_SECS", "")      # _quiet_secs: followed without a restart
        self._pub("display_state", read(f"{STATE_DIR}/state", "unknown"))
        self._pub("backlight", backlight_level(read(f"{BL}/brightness"), common.backlight_max(BL)))
        levels = read(f"{STATE_DIR}/levels").split()
        if levels:
            lo, hi = int(whole(cfg.get("MIN_LEVEL"), 5, 0, 15)), int(whole(cfg.get("DAY_LEVEL"), 15, 0, 15))
            self._pub("room_light", str(round(100 * (int(levels[0]) - lo) / max(1, hi - lo))))
        if self.night_decided_by:
            source, about = self.night_decided_by(cfg)
            self._pub("night_decided_by", source)
            self._pub("night_decided_by/attributes", json.dumps(about))
        self._poll_updates()
        self._poll_settings(cfg, base)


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


def drop_not_allowed():
    """Take out of overrides.env what this panel's kiosk.env does not allow: something sent before it
    needed a permission, or before that was taken away. Left there, it would come into force by
    itself with the permission."""
    base, over = read_env(KIOSK_ENV), read_env(OVERRIDES)
    if not base:                    # no kiosk.env to read: not the moment to throw something away
        return
    dropped = [var for var, value in over.items() if not common.may_set(base, var, value, over)]
    if dropped:
        _write_overrides({var: value for var, value in over.items() if var not in dropped})
        print(f"mqtt: {', '.join(dropped)}: set from Home Assistant, but this panel's kiosk.env does not allow it "
              f"({', '.join(sorted({common.permission(base, var, over) for var in dropped}))}): dropped", flush=True)


def _write_overrides(settings):
    os.makedirs(os.path.dirname(OVERRIDES), exist_ok=True)
    with open(OVERRIDES + ".tmp", "w", encoding="utf-8") as f:
        f.write("# Written by ha-kiosk-bridge (Home Assistant / MQTT). Overrides kiosk.env.\n")
        for k, v in sorted(settings.items()):
            f.write(f'{k}="{v}"\n')
    os.replace(OVERRIDES + ".tmp", OVERRIDES)


def set_overrides(values, restart=(DISPLAY_UNIT,), failed=None, before_ui=None, hold=None):
    """Persist runtime settings in one rewrite of overrides.env, then apply them.

    ``restart`` names the units that read the settings (unit_commands); none for settings
    their reader takes from the file while it runs. Returns True when the file was written,
    False when it already said so, None when a key or value was refused (nothing is written
    then). An unsafe key or value is refused and logged; unsafe entries already in the file
    (written by hand or by an older version) are dropped on the rewrite instead of being copied
    over, and the display service is then restarted whatever ``restart`` says: those it has to
    stop using. A systemctl call that fails is added to the list ``failed`` (not
    ``reset-failed``, which may fail for a unit that never ran). ``before_ui`` is called just
    before the UI is restarted: that restart ends the caller. ``hold``: see restart_units.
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
    _write_overrides(cur)
    for var, value in values.items():
        print(f"mqtt: {var}={value}", flush=True)
    units = tuple(restart)
    if rejected and DISPLAY_UNIT not in units and UI_UNIT not in units:
        units += (DISPLAY_UNIT,)        # a restart of the UI restarts the display service too
    restart_units(units, failed, before_ui, hold)
    return True


def restart_units(units, failed=None, before_ui=None, hold=None):
    """Have ``units`` take the settings as they are written now (see set_overrides). ``hold`` is
    asked for each unit that is to be restarted, and a unit it says yes for is left to the caller
    to restart later. A unit that is to stop is stopped at once: turning something off never waits."""
    base = read_env(KIOSK_ENV)
    cfg = common.with_overrides(base, read_env(OVERRIDES))
    for unit in sorted(units, key=lambda u: u == UI_UNIT):      # the UI last (unit_commands)
        if hold and unit_wanted(unit, base, cfg) is not False and hold(unit):
            continue
        if unit == UI_UNIT and before_ui:
            before_ui()
        for command in unit_commands(unit, base, cfg):
            done = subprocess.run(command, check=False)
            if getattr(done, "returncode", 0) and failed is not None and "reset-failed" not in command:
                failed.append(command)
