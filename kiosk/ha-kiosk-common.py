"""Shared by the kiosk's Python services (installed flat next to them in /etc/ha-kiosk/).

What every reader and publisher needs to agree on:

* ``parse_env``: how kiosk.env / overrides.env are read. The rules of parse_env in ha-kiosk-setup,
  which writes kiosk.env as ``KEY="value"`` (the setup tool also checks key names and a few value
  formats; this does not).
* ``night_time`` and ``night_entity_id``: what a night time and the night entity may look like,
  for the MQTT service (which takes them from Home Assistant) and the bridge (which asks Home
  Assistant for the entity). ``night_decided_by``: whether the clock or that entity decides the
  night right now, read from the bridge's night file as ha-kiosk-display.sh reads it, for the
  MQTT service's "Night decided by" sensor.
* ``service_env``: how the opt-in services (voice, intercom, capture) see the settings Home
  Assistant may change, and ``light_entity_id`` / ``load_label`` / ``load_name``: what the MQTT
  service accepts for the touch sliders and the load names.
* ``touch_device`` and the backlight scale: the hardware differs between the panel generations
  (i.MX6: touchscreen on event0, backlight 0-15; i350: touchscreen on event1 behind the power
  key, backlight 0-1023), so the services look it up instead of assuming the i.MX6 layout.
* ``MicSettle``: holds back the thump a microphone makes while it switches on (the i350's does),
  for the services that open the microphone: voice, intercom and capture.
* ``explain``: the sentence that says what a setting does, added to its entity in Home Assistant as
  the attribute ``explanation`` (the integration's brilliant-kiosk-tooltips.js shows it on hover).
* ``DiscoveryTopics``: the record of the retained Home Assistant MQTT discovery configs this panel
  published (``/var/lib/ha-kiosk/mqtt-discovery-topics``, one topic per line), so ``ha-kiosk-setup``
  can withdraw every one of them on disable, uninstall and purge.

Python 3.10 compatible (the panel's Python). Load it by path, like the other kiosk modules:
``importlib.util.spec_from_file_location("ha_kiosk_common", <dir of this script>/ha-kiosk-common.py)``.
"""
import json
import os
import re
import struct
import tempfile
import threading
import time

try:
    import fcntl
except ImportError:                       # not on the panel; only a dev machine without flock
    fcntl = None

# The value rule is the one of BAD_VALUE in ha-kiosk-setup (which also rejects a single quote).
# \x80-\x9f, U+2028 and U+2029: control characters too, three of which (U+0085, U+2028, U+2029)
# Python's str.splitlines() and a JavaScript regular expression take for the end of a line,
# while the shell that sources these files does not. U+FFFD is what bytes that are not UTF-8 are
# read as (read_env): the line they are in is damaged and does not count, the others do.
BAD_VALUE = re.compile(r"[\"'`$\\\x00-\x1f\x7f-\x9f\u2028\u2029\ufffd]")
MAX_VALUE_LEN = 1024


def parse_env(text):
    """kiosk.env / overrides.env text -> ({KEY: value}, [keys of rejected lines]).

    A line is ``KEY=value`` (no spaces around the ``=``), one pair of matching quotes around the
    value is removed, and ``#`` is an ordinary character inside a value (it only starts a comment
    at the beginning of a line, as in the shell that sources these files). A value the setup tool
    would reject (quotes, backtick, ``$``, backslash, control characters, over 1024 characters)
    rejects its line; the last good assignment of a key wins. Lines that are not ``KEY=value``
    (including ``export KEY=value``) are skipped. Unlike the tool this does not check key names.

    A line ends at a newline and nowhere else, as for the shell: str.splitlines() would also end
    one at U+0085, U+2028, U+2029 and a few control characters, and so read a setting out of the
    middle of a value.
    """
    out, rejected = {}, []
    for raw in text.split("\n"):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.fullmatch(r"([A-Z][A-Z0-9_]*)=(.*)", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        if BAD_VALUE.search(val) or len(val) > MAX_VALUE_LEN:
            rejected.append(key)
            continue
        out[key] = val
    return out, rejected


def read_env(path):
    """The settings in one file ({} when it is missing or unreadable)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return parse_env(f.read())[0]
    except OSError:
        return {}


KIOSK_ENV = "/etc/ha-kiosk/kiosk.env"
OVERRIDES_ENV = "/var/lib/ha-kiosk/overrides.env"


def read_settings(paths=None):
    """kiosk.env, then overrides.env on top (the last assignment wins)."""
    out = {}
    for path in paths or (KIOSK_ENV, OVERRIDES_ENV):
        out.update(read_env(path))
    return out


# ---------- night settings ----------
# SLEEP_START / SLEEP_END as Home Assistant may set them: 24-hour HH:MM, two digits each.
NIGHT_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
# NIGHT_ENTITY: one Home Assistant entity id (domain.object_id).
NIGHT_ENTITY_ID = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
NIGHT_ENTITY_MAX = 255
# How old the bridge's word about NIGHT_ENTITY may be (NIGHT_ENTITY_STALE in ha-kiosk-display.sh).
NIGHT_ENTITY_STALE = 120


def night_time(value):
    """True for a time of day written HH:MM (00:00 to 23:59)."""
    return isinstance(value, str) and bool(NIGHT_TIME.fullmatch(value))


def night_entity_id(value):
    """True for one entity id, such as switch.adaptive_lighting_sleep_mode_house."""
    return (isinstance(value, str) and len(value) <= NIGHT_ENTITY_MAX
            and bool(NIGHT_ENTITY_ID.fullmatch(value)))


def night_entity_word(text, entity, now):
    """What the bridge's night file says of ``entity`` at ``now`` (epoch seconds): "on", "off"
    or "unknown", and "" when it says nothing that counts.

    ``text`` is the file: "<epoch seconds> <on|off|unknown> <entity>" (watch_night in
    ha-kiosk-bridge.py). The rules are those of night_entity in ha-kiosk-display.sh, which
    believes "on" and "off" only: three fields, about this entity, a plain stamp that is at most
    NIGHT_ENTITY_STALE seconds old and not from the future.
    """
    fields = text.split()
    if len(fields) != 3 or fields[2] != entity:
        return ""
    stamp, word = fields[0], fields[1]
    if not (stamp.isascii() and stamp.isdigit()) or stamp[0] == "0" or len(stamp) > 10:
        return ""
    if not 0 <= int(now) - int(stamp) <= NIGHT_ENTITY_STALE:
        return ""
    return word if word in ("on", "off", "unknown") else ""


def night_decided_by(cfg, text, now):
    """What decides the night on this panel right now, as ha-kiosk-display.sh's is_night goes:
    (source, entity, the entity's word, why not the entity).

    The source is "none" (NIGHT_MODE is off: never night), "clock" (SLEEP_START..SLEEP_END),
    "entity" (NIGHT_ENTITY said on or off within NIGHT_ENTITY_STALE seconds) or "clock_fallback":
    NIGHT_SOURCE=entity, but the clock decides, because no entity is set ("no_entity"), Home
    Assistant has not answered about it ("no_answer") or its state is not on or off
    ("not_on_or_off"). ``cfg`` is the panel's settings, ``text`` the bridge's night file.
    """
    if (cfg.get("NIGHT_MODE") or "1") != "1":
        return "none", "", "", ""
    if cfg.get("NIGHT_SOURCE") != "entity":
        return "clock", "", "", ""
    entity = cfg.get("NIGHT_ENTITY", "")
    if not night_entity_id(entity):
        return "clock_fallback", "", "", "no_entity"
    word = night_entity_word(text, entity, now)
    if word in ("on", "off"):
        return "entity", entity, word, ""
    return "clock_fallback", entity, word, "no_answer" if not word else "not_on_or_off"


# ---------- settings Home Assistant may change ----------
# What ha-kiosk-mqtt.py takes from Home Assistant for the touch sliders and the load names, and
# how the opt-in services (voice, intercom, capture) come to see what it wrote.
LIGHT_ENTITY_ID = re.compile(r"light\.[a-z0-9_]+")
LOAD_LABEL_MAX = 64                       # a wired load's name as Brilliant shows it
LOAD_NAME_MAX = 40                        # one entry of LOAD_NAMES
ALLOW_WORDS = ("", "1", "on", "true", "yes")      # what leaves ALLOW_MIC / ALLOW_CAMERA open


def light_entity_id(value):
    """True for one Home Assistant light entity id, such as light.living_room."""
    return (isinstance(value, str) and len(value) <= NIGHT_ENTITY_MAX
            and bool(LIGHT_ENTITY_ID.fullmatch(value)))


def load_label(value):
    """True for a wired load's name that a settings file can hold: 1 to LOAD_LABEL_MAX
    characters, none that parse_env rejects, no blank at either end."""
    return (isinstance(value, str) and 0 < len(value) <= LOAD_LABEL_MAX
            and value == value.strip() and not BAD_VALUE.search(value))


def load_name(value):
    """True for one entry of LOAD_NAMES: empty (the default name), or a name of at most
    LOAD_NAME_MAX characters without a comma (the list's separator)."""
    return value == "" or (load_label(value) and len(value) <= LOAD_NAME_MAX and "," not in value)


def denied(value):
    """True when a privacy lock (ALLOW_MIC, ALLOW_CAMERA) is set, to 0/off/false/no or to anything
    else that is not a plain yes: someone who wrote "locked" there wants it locked."""
    return str(value or "").strip().lower() not in ALLOW_WORDS


def env_int(raw, default, low, high):
    """A whole-number setting, clamped to ``low``..``high``; ``default`` when unset, empty or
    not a number. Returned as text. ha-kiosk-capture.py reads its own settings with it."""
    try:
        return str(min(high, max(low, int(str(raw if raw is not None else "").strip() or default))))
    except ValueError:
        return str(default)


def zero_or(raw, default, low, high):
    """Like env_int, as a number, where a plain 0 is a value of its own ("off" or "no limit"), also
    as the default; any other number below ``low`` is ``low``."""
    raw = str(raw or "").strip()
    try:
        number = int(raw)
    except ValueError:                         # unset, empty or not a number
        return default
    return 0 if raw == "0" else min(high, max(low, number))


def service_env(environ, keys, path=None):
    """The environment of an opt-in service with the settings Home Assistant may change.

    The unit's environment is kiosk.env. ``keys`` are the settings of that service which
    ha-kiosk-mqtt.py writes to overrides.env; for those, and for no other key, a value there
    wins. The privacy locks (ALLOW_MIC, ALLOW_CAMERA) and every connection setting are never
    among them, so nothing in overrides.env can lift a lock. Where overrides.env has none of
    ``keys``, ``environ`` itself is returned: nothing changes for a panel that was never sent
    such a command.
    """
    over = read_env(path or OVERRIDES_ENV)
    found = {k: over[k] for k in keys if k in over}
    if not found:
        return environ
    env = dict(environ)
    env.update(found)
    return env


# ---------- panel hardware ----------
SYS_INPUT = "/sys/class/input"
SLIDER_INPUT_NAME = "brilliant_captouch"      # the physical touch sliders, never the screen
BACKLIGHT_DIR = "/sys/class/backlight/backlight_lcd"
LEVEL_MAX = 15                                # every *_LEVEL setting is on the i.MX6 scale, 0-15


def _event_number(name):
    """N of an ``eventN`` entry, else -1. /sys/class/input also lists ``inputN``, ``mouseN`` and
    ``mice``; ``mouseN`` (mousedev) carries the touchscreen's own capabilities and must not be
    taken for an event device."""
    digits = name[len("event"):]
    if name.startswith("event") and digits.isascii() and digits.isdigit():
        return int(digits)
    return -1


# The shell scripts' lookup: touchscreen_device in ha-kiosk-hw.sh (ha-kiosk-display.sh, ha-kiosk-ui.sh).
def touch_device(settings=None, sys_input=SYS_INPUT):
    """The touchscreen's /dev/input/eventN.

    ``TOUCH_DEVICE`` (of ``settings``, else of kiosk.env and overrides.env) wins when set. Otherwise the lowest-numbered event device that reports
    absolute axes and is not the touch sliders: event0 on the i.MX6 panels, event1 on the i350
    (its event0 is the power key). Falls back to event0, the i.MX6 layout.
    """
    if settings is None:
        settings = read_settings()
    configured = settings.get("TOUCH_DEVICE", "").strip()
    if configured:
        return configured
    try:
        names = sorted((n for n in os.listdir(sys_input) if _event_number(n) >= 0), key=_event_number)
    except OSError:
        names = []
    for name in names:
        try:
            with open(os.path.join(sys_input, name, "device", "capabilities", "abs")) as f:
                axes = f.read().split()
            with open(os.path.join(sys_input, name, "device", "name")) as f:
                label = f.read().strip()
            has_axes = any(int(word, 16) for word in axes)
        except (OSError, ValueError):
            continue
        if label != SLIDER_INPUT_NAME and has_axes:
            return "/dev/input/" + name
    return "/dev/input/event0"


def slider_strips_present(sys_input=None):
    """True when the panel has physical touch sliders (an input device named brilliant_captouch)."""
    sys_input = sys_input or SYS_INPUT
    try:
        names = [n for n in os.listdir(sys_input) if _event_number(n) >= 0]
    except OSError:
        return False
    for name in names:
        try:
            with open(os.path.join(sys_input, name, "device", "name")) as f:
                if f.read().strip() == SLIDER_INPUT_NAME:
                    return True
        except OSError:
            continue
    return False


WAKE_FILE = "/run/ha-kiosk-display/wake"


def request_wake(path=WAKE_FILE):
    """Ask ha-kiosk-display to wake the screen: it wakes when this file's content changes.

    The services also write an empty sync event to the touchscreen, as they did before this file
    existed. On the i350 (kernel 5.15.42) no reader ever sees that event, so this file is what
    wakes that panel (within the display service's 2 s poll). Linux passes a sync event on only
    together with other events, so the same may hold on an i.MX6 (kernel 5.15.71); not checked
    there. The file is replaced whole, so the display service never reads a half-written one.
    Never raises.
    """
    try:
        with open(path + ".tmp", "w") as f:
            f.write(f"{time.time_ns()}\n")
        os.replace(path + ".tmp", path)
        return True
    except OSError:
        return False


def wake_screen():
    """Wake the display the way a touch does: ask the display service, and write one harmless
    sync event to the touchscreen. Raises OSError only when neither reached it."""
    asked = request_wake()
    try:
        with open(touch_device(), "r+b", buffering=0) as f:      # never creates a file
            f.write(struct.pack("llHHi", 0, 0, 0, 0, 0))
    except OSError:
        if not asked:
            raise


def backlight_max(directory=BACKLIGHT_DIR):
    """The panel's highest raw backlight value (15 on the i.MX6, 1023 on the i350)."""
    try:
        with open(os.path.join(directory, "max_brightness")) as f:
            return max(1, int(f.read().strip()))
    except (OSError, ValueError):
        return LEVEL_MAX


def level_to_raw(level, maximum):
    """A 0-15 level as this panel's raw backlight value. Any level above 0 stays lit."""
    level = max(0, min(LEVEL_MAX, int(level)))
    return 0 if level == 0 else max(1, round(level * maximum / LEVEL_MAX))


def raw_to_level(raw, maximum):
    """A raw backlight value on the 0-15 scale the settings use. A lit screen is at least 1."""
    raw = max(0, int(raw))
    return 0 if raw == 0 else max(1, min(LEVEL_MAX, round(raw * LEVEL_MAX / max(1, maximum))))


# ---------- microphone ----------
MIC_SETTLE_OFFSET = 8192      # a quarter of full scale: speech never sits that far off centre
MIC_SETTLE_SECS = 1.5         # the most audio that is ever held back after the microphone opens
MIC_SETTLE_CALM = 0.04        # after a thump, this much calm audio in a row is held back as well


def pcm_offset(buf):
    """The mean of a block of signed 16-bit little-endian samples: how far it sits off centre."""
    count = len(buf) // 2
    if not count:
        return 0.0
    return sum(struct.unpack(f"<{count}h", buf[:count * 2])) / count


class MicSettle:
    """Holds back the thump a microphone makes while it switches on.

    The i350 powers its microphones and ADC only while a capture stream is open. Through
    Brilliant's capture chain (ALSA ``default``: DC removal and a 30 dB amplifier) the first 0.3 s
    after opening are clipped at full scale, first at the top and then at the bottom, and the
    level is still more than a quarter of full scale off centre until about 0.5 s. Sent on, that
    is a thump at the start of every intercom call, voice request and recorded clip.

    A block whose mean is more than ``offset`` away from the centre is still that thump:
    ``ready`` is False for such leading blocks, for at most ``limit`` seconds of audio. A
    microphone that opens settled passes every block, the first included, so nothing changes on a
    panel without the thump.

    The thump swings from one rail to the other, and a block read in the middle of that swing
    averages out near the centre. So once a thump has been seen, one calm block does not end it:
    ``calm`` seconds of calm audio in a row are held back as well, and the block after them is
    the first one passed.
    """

    def __init__(self, rate, limit=MIC_SETTLE_SECS, offset=MIC_SETTLE_OFFSET,
                 calm=MIC_SETTLE_CALM):
        self.budget = int(rate * limit)       # samples that may still be held back
        self.offset = offset
        self.confirm = int(rate * calm)       # calm samples in a row that end a thump
        self.calm = 0                         # calm samples held back in a row so far
        self.settled = False
        self.held = 0                         # samples held back so far

    def ready(self, buf):
        """Whether this block (mono, signed 16-bit little-endian) should be passed on."""
        if self.settled:
            return True
        count = len(buf) // 2
        if 0 < count <= self.budget:
            thump = abs(pcm_offset(buf)) > self.offset
            if thump or (self.held and self.calm < self.confirm):
                self.calm = 0 if thump else self.calm + count
                self.budget -= count
                self.held += count
                return False
        self.settled = True
        return True


# ---------- retained discovery configs ----------
DISCOVERY_TOPICS = "/var/lib/ha-kiosk/mqtt-discovery-topics"
_TOPIC = re.compile(r"[^\s#+\x00-\x1f\x7f]+/config")


def valid_topic(topic):
    """A discovery config topic: <prefix>/<component>/<node>/<key>/config, no wildcards or blanks."""
    return bool(_TOPIC.fullmatch(topic)) and topic.count("/") >= 4 and "//" not in topic


def read_topics(path=None):
    """The recorded topics (a set; invalid lines are ignored)."""
    try:
        with open(path or DISCOVERY_TOPICS, encoding="utf-8") as f:
            return {t for t in (ln.strip() for ln in f) if valid_topic(t)}
    except (OSError, UnicodeDecodeError):
        return set()

# ---------- what each setting does, for Home Assistant ----------
# By the key of the entity (its unique id without the panel). Plain words, what it does first, then
# what it needs or does not change. A digit in a key is written as #: one text for every slider.
EXPLANATIONS = {
    "live_view_allowed": ("Everyday on/off for watching this panel's camera. It turns itself off when the time limit is"
                           " reached or someone presses Stop on the panel. Turn it on to watch again (after a Stop, only"
                           " 30 minutes later)."),
    "slider_target_#": ("What this touch slider controls: a Home Assistant light such as light.living_room, or the "
                         "name of a light wired to this panel. Empty = the slider does nothing."),
    "slider_gang_#": ("Which of this panel's wired switches the slider works, counted from 1. Used only when the "
                       "slider controls a wired light."),
    "slider_feed_#": ("The wired light that powers the smart bulbs this slider controls. It is switched on when they"
                       " need power. A tap also cuts it when Home Assistant or the bulbs can't be reached; "
                       "the next restores it. Empty = the slider never touches their power."),
    "load_name_#": ("The name of this wired light in Home Assistant. Empty = the standard name."),
    "speaker_volume": ("How loud the panel's own speaker is."),
    "firmware_updates_disabled": ("On: Brilliant cannot update this panel, so an update cannot remove the kiosk; it gets no "
                                   "security fixes either. Off: updates install as usual. The panel keeps this "
                                   "choice when the kiosk or its Home Assistant integration is removed; removing "
                                   "the kiosk asks whether to turn updates on again."),
}


def explain(key, config):
    """Add what the setting ``key`` does to its discovery config, as the attribute ``explanation``.

    MQTT discovery has no field for a description. The attribute comes with every message on the
    state topic, from a template that ignores the message, so nothing more has to be published."""
    text = EXPLANATIONS.get(re.sub(r"_[0-9]+$", "_#", key))
    if text and "state_topic" in config and "json_attributes_topic" not in config:
        config.update(explained(config["state_topic"], text))
    return config


def explained(state_topic, text):
    """The two discovery fields that give an entity the attribute ``explanation``."""
    return {"json_attributes_topic": state_topic, "json_attributes_template": json.dumps({"explanation": text})}


class DiscoveryTopics:
    """Records the discovery config topics one process publishes into the shared state file.

    Several services (bridge/mqtt, voice, intercom, capture) record into the same file, so every
    change is a read-merge-write under a lock, and the file is replaced atomically. ``add`` is
    cheap after the first time a topic is seen (it only touches the file for a new topic).
    """

    def __init__(self, path=None):
        self.path = path or DISCOVERY_TOPICS
        self.seen = set()
        self._lock = threading.Lock()

    def _update(self, add=(), drop=()):
        d = os.path.dirname(self.path)
        os.makedirs(d, exist_ok=True)
        lock_fd = os.open(self.path + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if fcntl:
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
            topics = (read_topics(self.path) | set(add)) - set(drop)
            fd, tmp = tempfile.mkstemp(dir=d, prefix=".mqtt-discovery-topics.")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write("".join(t + "\n" for t in sorted(topics)))
                    f.flush()
                    os.fsync(f.fileno())
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        finally:
            os.close(lock_fd)             # also releases the flock

    def add(self, topic):
        """Record ``topic`` (call it before publishing, so a crash cannot lose it). Never raises."""
        if topic in self.seen or not valid_topic(topic):
            return
        with self._lock:
            try:
                self._update(add=[topic])
                self.seen.add(topic)
            except OSError as e:
                print(f"discovery topics: cannot record {topic}: {e}", flush=True)

    def discard(self, topic):
        """Forget ``topic`` (it is withdrawn here, or owned by another integration now)."""
        with self._lock:
            self.seen.discard(topic)
            if topic in read_topics(self.path):
                try:
                    self._update(drop=[topic])
                except OSError as e:
                    print(f"discovery topics: cannot forget {topic}: {e}", flush=True)
