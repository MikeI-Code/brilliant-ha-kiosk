"""Shared by the kiosk's Python services (installed flat next to them in /etc/ha-kiosk/).

Small things every reader and publisher needs to agree on:

* ``parse_env``: how kiosk.env / overrides.env are read. The rules of parse_env in ha-kiosk-setup,
  which writes kiosk.env as ``KEY="value"`` (the setup tool also checks key names and a few value
  formats; this does not).
* ``denied``: whether a privacy lock (ALLOW_MIC, ALLOW_CAMERA) is set.
* ``may_set``: what Home Assistant may only set where the panel's own kiosk.env allows it.
* ``service_env``: how the opt-in services (voice, intercom, capture) see the settings Home
  Assistant may change, and ``night_time`` / ``light_entity_id`` / ``load_label``: what the MQTT
  service accepts for the night hours and the touch sliders.
* ``night_entity``: the Home Assistant entity that says when it is night, if one is chosen.
* ``explained``: the sentence that says what a setting does, added to its entity in Home Assistant
  as the attribute ``explanation``.
* ``FirmwareUpdates``: Brilliant's firmware updates: allowed, or blocked in one of two ways.
* ``DiscoveryTopics``: the record of the retained Home Assistant MQTT discovery configs this panel
  published (``/var/lib/ha-kiosk/mqtt-discovery-topics``, one topic per line), so ``ha-kiosk-setup``
  can withdraw every one of them on disable, uninstall and purge.
* ``wake_screen``: wakes the display, as a touch would. ``nudge_display``: lets the display service
  look now at what has just been written or asked for, not when its wait is over.
* The backlight's scale: 0-15 on the i.MX6, 0-1023 on the i350. Every *_LEVEL setting is 0-15.

Python 3.10 compatible (the panel's Python). Load it by path, like the other kiosk modules:
``importlib.util.spec_from_file_location("ha_kiosk_common", <dir of this script>/ha-kiosk-common.py)``.
"""
import contextlib
import json
import os
import re
import signal
import subprocess
import tempfile
import threading
import time

try:
    import fcntl
except ImportError:                       # not on the panel; only a dev machine without flock
    fcntl = None

# The value rule is the one of BAD_VALUE in ha-kiosk-setup (which also rejects a single quote).
BAD_VALUE = re.compile(r"[\"'`$\\\x00-\x1f\x7f\ufffd]")
MAX_VALUE_LEN = 1024


def parse_env(text):
    """kiosk.env / overrides.env text -> ({KEY: value}, [keys of rejected lines]).

    A line is ``KEY=value`` (no spaces around the ``=``), one pair of matching quotes around the
    value is removed, and ``#`` is an ordinary character inside a value (it only starts a comment
    at the beginning of a line, as in the shell that sources these files). A value the setup tool
    would reject (quotes, backtick, ``$``, backslash, control characters, over 1024 characters)
    rejects its line; the last good assignment of a key wins. Lines that are not ``KEY=value``
    (including ``export KEY=value``) are skipped. Unlike the tool this does not check key names.
    """
    out, rejected = {}, []
    for raw in text.splitlines():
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


# Settings that lock something. A damaged line of one must not leave it open.
LOCKS = ("ALLOW_MIC", "ALLOW_CAMERA", "SECURITY_ACCESS")
DAMAGED = "damaged"         # no word any of them knows: denied() locks, SECURITY_ACCESS means view


def read_env(path):
    """The settings in one file ({} when it is missing or unreadable)."""
    try:
        # A damaged byte becomes U+FFFD, which BAD_VALUE rejects: it costs its line, not the file.
        with open(path, encoding="utf-8", errors="replace") as f:
            settings, rejected = parse_env(f.read())
        return {**settings, **{key: DAMAGED for key in rejected if key in LOCKS}}
    except OSError:
        return {}


KIOSK_ENV = "/etc/ha-kiosk/kiosk.env"
OVERRIDES_ENV = "/var/lib/ha-kiosk/overrides.env"


# ---------- privacy locks ----------
ALLOW_WORDS = ("", "1", "on", "true", "yes")


def denied(value):
    """True when a privacy lock (ALLOW_MIC, ALLOW_CAMERA) is set, to 0/off/false/no or to anything
    else that is not a plain yes: someone who wrote "locked" there wants it locked."""
    return str(value or "").strip().lower() not in ALLOW_WORDS


def camera_volume(env):
    """How loud a camera's sound is, 0 to 100 (CAMERA_VOLUME). 50 is as the camera sends it."""
    try:
        return max(0, min(100, int(float(env.get("CAMERA_VOLUME") or 50))))
    except (ValueError, OverflowError):
        return 50


def may_talk_to_cameras(env):
    """Whether this panel may open its microphone to talk back through a camera (CAMERA_TALK)."""
    return (env.get("CAMERA_TALK", "0") == "1" and not denied(env.get("ALLOW_MIC"))
            and (env.get("SECURITY_ACCESS") or "").strip().lower() in ("", "control"))


def talks_anyway(env, camera):
    """Whether CAMERA_TALK_CAMERAS names this camera: one that can play sound although Home Assistant
    does not know it."""
    return camera in [c.strip() for c in env.get("CAMERA_TALK_CAMERAS", "").split(",")]


# ---------- what Home Assistant may only set with the panel's permission ----------
# Everyone who can write to the MQTT broker can write overrides.env. Some things take more than that:
# a plain yes to one of these in the panel's own kiosk.env, which nothing sent over MQTT changes. What
# kiosk.env itself sets needs no permission, and neither does the way back (the camera off).
PERMISSIONS = {
    "CAPTURE_VIDEO": "ALLOW_CAMERA",                    # turning the camera on
    "KIOSK_VOICE": "ALLOW_MIC",                         # turning the microphone on: the voice satellite,
    "INTERCOM_MIC": "ALLOW_MIC",                        # the intercom's microphone,
    "CAMERA_TALK": "ALLOW_MIC",                         # talking back through a camera,
    "KIOSK_CAPTURE": "ALLOW_MIC",                       # and Capture, which records sound (see permission)
    "HA_PHOTO_FOLDER": "ALLOW_ANY_PHOTO_FOLDER",        # photos from outside kiosk.env's folder
}
# A permission counts against what comes of a change, not against the one setting: with the first
# of these on, the second turns the microphone or the camera on as well, where kiosk.env has it on
# and left the first off. Turning the first on then takes the second's permission too.
TURNS_ON_WITH = {
    "KIOSK_INTERCOM": "INTERCOM_MIC",                   # an intercom that was given a microphone
    "KIOSK_CAPTURE": "CAPTURE_VIDEO",                   # Capture that was given the camera
}
GUARDED = frozenset(PERMISSIONS) | frozenset(TURNS_ON_WITH)
FIRMWARE_PERMISSION = "ALLOW_FIRMWARE_BLOCK"            # blocking Brilliant's updates (FirmwareUpdates)


def permitted(base, permission):
    """Whether ``base`` (kiosk.env) says a plain yes to ``permission``. Unset is a no."""
    value = str(base.get(permission) or "").strip().lower()
    return bool(value) and not denied(value)


def permissions(base, var, over=None):
    """The permissions ``var`` takes on a panel with the kiosk.env ``base``, the one that is its own
    first (none: ()). With the microphone locked, Capture has only the camera to record with, so
    turning it on takes the camera's permission there: ALLOW_MIC cannot say yes and lock at once.
    What kiosk.env has on already for when ``var`` goes on (TURNS_ON_WITH) takes its permission too,
    unless that is locked (a locked microphone or camera stays off whatever is turned on) or
    ``over`` (overrides.env) has turned it off."""
    own = PERMISSIONS.get(var, "")
    if var == "KIOSK_CAPTURE" and denied(base.get("ALLOW_MIC")):
        own = "ALLOW_CAMERA"
    names = [own] if own else []
    other = TURNS_ON_WITH.get(var, "")
    more = PERMISSIONS.get(other, "")
    still_on = other not in (over or {}) or str(over[other]).strip() == "1"
    if (more and more not in names and str(base.get(other) or "").strip() == "1" and still_on
            and not denied(base.get(more))):
        names.append(more)
    return tuple(names)


def permission(base, var, over=None):
    """The first permission ``var`` still lacks on this panel, else the one that is its own ("" when
    it takes none)."""
    names = permissions(base, var, over)
    return next((name for name in names if not permitted(base, name)), names[0] if names else "")


def may_set(base, var, value, over=None):
    """Whether Home Assistant may set ``var`` to ``value`` on a panel with the kiosk.env ``base`` and
    the overrides.env ``over`` (or the settings in force)."""
    names = permissions(base, var, over)
    if all(permitted(base, name) for name in names):
        return True
    value, own = str(value).strip(), str(base.get(var) or "").strip()
    if var == "HA_PHOTO_FOLDER":
        value, own = value.strip("/"), own.strip("/")
        return own in ("", value) or value.startswith(own + "/")
    return value == own or value != "1"


def with_overrides(base, over):
    """The settings in force: ``over`` (overrides.env) on top of ``base`` (kiosk.env), without what
    needs a permission that ``base`` does not give."""
    return {**base, **{var: value for var, value in over.items() if may_set(base, var, value, over)}}


def read_settings(paths=None):
    """kiosk.env, then overrides.env on top (the last assignment wins, see with_overrides)."""
    first, *rest = paths or (KIOSK_ENV, OVERRIDES_ENV)
    out = read_env(first)
    for path in rest:
        out = with_overrides(out, read_env(path))
    return out


# ---------- settings Home Assistant may change ----------
# What ha-kiosk-mqtt.py takes from Home Assistant for the night hours and the touch sliders, and
# how the opt-in services (voice, intercom, capture) come to see what it wrote.
# SLEEP_START / SLEEP_END as Home Assistant may set them: 24-hour HH:MM, two digits each.
NIGHT_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
ENTITY_ID_MAX = 255
ENTITY_ID = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
LIGHT_ENTITY_ID = re.compile(r"light\.[a-z0-9_]+")
LOAD_LABEL_MAX = 64                       # a wired load's name as Brilliant shows it


def night_time(value):
    """True for a time of day written HH:MM (00:00 to 23:59)."""
    return isinstance(value, str) and bool(NIGHT_TIME.fullmatch(value))


def entity_id(value, pattern=ENTITY_ID):
    """True for one Home Assistant entity id (that matches ``pattern``)."""
    return isinstance(value, str) and len(value) <= ENTITY_ID_MAX and bool(pattern.fullmatch(value))


def night_entity(env):
    """NIGHT_ENTITY, when it decides the night (NIGHT_SOURCE=entity) and is one entity id, else ""."""
    entity = env.get("NIGHT_ENTITY")
    return entity if env.get("NIGHT_SOURCE") == "entity" and entity_id(entity) else ""


def light_entity_id(value):
    """True for one Home Assistant light entity id, such as light.living_room."""
    return entity_id(value, LIGHT_ENTITY_ID)


def load_label(value):
    """True for a wired load's name that a settings file can hold: 1 to LOAD_LABEL_MAX
    characters, none that parse_env rejects or ends a line at (str.splitlines also does at U+0085,
    U+2028 and U+2029), no blank at either end."""
    return (isinstance(value, str) and 0 < len(value) <= LOAD_LABEL_MAX
            and value == value.strip() and not BAD_VALUE.search(value) and len(value.splitlines()) == 1)


def service_env(environ, keys, path=None):
    """The environment of an opt-in service with the settings Home Assistant may change.

    The unit's environment is kiosk.env. ``keys`` are the settings of that service which
    ha-kiosk-mqtt.py writes to overrides.env; for those, and for no other key, a value there
    wins. The privacy locks (ALLOW_MIC, ALLOW_CAMERA) and every connection setting are never
    among them, so nothing in overrides.env can lift a lock, and what needs a permission counts
    only with it (may_set). Where overrides.env has none of ``keys``, ``environ`` itself is
    returned: nothing changes for a panel that was never sent such a command.
    """
    over = read_env(path or OVERRIDES_ENV)
    found = {k: over[k] for k in keys if k in over and may_set(environ, k, over[k], over)}
    if not found:
        return environ
    env = dict(environ)
    env.update(found)
    return env


def explained(state_topic, text):
    """The two discovery fields that give an entity the attribute ``explanation``.

    MQTT discovery has no field for a description. The attribute comes with every message on the
    state topic, from a template that ignores the message, so nothing more has to be published."""
    return {"json_attributes_topic": state_topic, "json_attributes_template": json.dumps({"explanation": text})}


# ---------- Brilliant's firmware updates ----------
UPDATER = "update_manager.service"
UPDATER_WANTED = f"/etc/systemd/system/multi-user.target.wants/{UPDATER}"
UPDATES_OFF = "/var/lib/ha-kiosk/firmware-updates-off"      # the block that is to stay
UPDATE_SWITCH = "software_update_enabled"                   # of hardware_peripheral


class FirmwareUpdates:
    """Brilliant's firmware updates, and two ways to block them ("" is no block).

    ``lighter`` is Brilliant's own switch for them. Its software starts and stops the updater when
    the switch *changes*, and that is all: the updater starts again with the panel, and what the
    switch says is read once at that time, maybe before the updater runs. So the choice is kept in a
    file and ``keep_off`` applies it again. The updater waits 5 minutes before its first look, and
    never restarts the panel by itself. ``stronger`` also disables the updater's service, so nothing
    starts it with the panel, whether the kiosk runs or not.
    """

    def __init__(self, control):
        self.control = control              # variables(peripheral), set(peripheral, values)
        self.lock = threading.RLock()       # a command and the look after a restart, one at a time
        self.chosen = threading.Event()     # a block was chosen: there is something to keep off now
        self.changed = False                # keep_off had to act: whoever shows the state reads it again

    def switch(self):
        """What Brilliant's switch says ("0" or "1"), None on a panel without it."""
        return self.control.variables("hardware_peripheral").get(UPDATE_SWITCH)

    @staticmethod
    def _look():
        """Whether the updater runs, also while it is being started again, and whether it has run
        since the panel started. One call for both: it may start at any moment."""
        done = subprocess.run(["systemctl", "show", UPDATER, "-p", "ActiveState",
                               "-p", "ActiveEnterTimestampMonotonic"],
                              capture_output=True, text=True, timeout=20, check=False)
        said = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
        return (said.get("ActiveState") in ("active", "activating", "reloading"),
                said.get("ActiveEnterTimestampMonotonic", "0") != "0")

    def running(self):
        return self._look()[0]

    @staticmethod
    def kept():
        """The block that is to stay, "" for none."""
        try:
            with open(UPDATES_OFF, encoding="utf-8") as f:
                return "stronger" if f.read().strip() == "stronger" else "lighter"
        except FileNotFoundError:
            return ""

    @staticmethod
    def _service(on):
        """Whether systemd starts the updater with the panel. Disabled also stops it now."""
        if os.path.lexists(UPDATER_WANTED) is not on:
            subprocess.run(["systemctl", "enable", UPDATER] if on else ["systemctl", "disable", "--now", UPDATER],
                           timeout=60, check=False)
        return os.path.lexists(UPDATER_WANTED) is on

    def state(self):
        """The block in force now, "" for none, and "starting" while nothing keeps the updater off but
        the panel has not come to it yet; None on a panel without Brilliant's switch. An updater that
        stopped by itself is not blocked: Brilliant's switch is still on, and nothing was chosen."""
        switch = self.switch()
        if switch is None:
            return None
        runs, ran = self._look()
        if runs:
            return ""
        if not os.path.lexists(UPDATER_WANTED):
            return "stronger"
        if self.kept() or (ran and switch == "0"):
            return "lighter"
        return "" if ran else "starting"

    def _switch_to(self, on):
        """Set Brilliant's switch; whether the updater then does as it says."""
        want, other = ("1", "0") if on else ("0", "1")
        if self.switch() == want:
            if self.running() is on:
                return True
            self.control.set("hardware_peripheral", {UPDATE_SWITCH: other})     # it only acts on a change
            time.sleep(1)
        self.control.set("hardware_peripheral", {UPDATE_SWITCH: want})
        end = time.monotonic() + 5
        while self.running() is not on:
            if time.monotonic() > end:
                return False
            time.sleep(0.25)
        return True

    def _put(self, on):
        """Start or stop the updater with Brilliant's switch. Its software is not ready for that until
        up to two minutes after a restart ("No client available", "Check-and-set timestamp stale"):
        then without it, however long it takes. When it starts, it takes over what it finds."""
        try:
            if self._switch_to(on):
                return True
            why = "the updater did not follow"
        except Exception as e:  # noqa: BLE001 - whatever it is, the updater can do without
            why = e
        verb = "start" if on else "stop"
        print(f"firmware updates: {verb} the updater directly, not with Brilliant's setting: {why}", flush=True)
        subprocess.run(["systemctl", verb, UPDATER], timeout=60, check=False)
        return self.running() is on

    def block(self, block):
        """Put the block ``block`` in force, and keep it. Where that does not work, everything goes
        back to what it was: the block that was kept, or updates that were allowed.

        The choice is written before anything changes, so a full disk stops it there, and takes the
        place of the old one only once the block works: what was refused cannot come after a restart."""
        with self.lock:
            before, ran, done = self.kept(), self.running(), False
            new = UPDATES_OFF + ".tmp"
            try:
                if block != before:
                    with open(new, "w", encoding="utf-8") as f:
                        f.write(f"{block}\n")
                        f.flush()
                        os.fsync(f.fileno())
                if self._put(False) and self._service(block == "lighter"):
                    if block != before:
                        os.replace(new, UPDATES_OFF)
                    done = True
            finally:
                if done:
                    self.chosen.set()
                else:
                    with contextlib.suppress(OSError):
                        os.remove(new)
                    if ran and not before:
                        with contextlib.suppress(Exception):    # the first failure is the one to tell
                            self._on()
        return done

    def _on(self):
        return self._service(True) and self._put(True)

    def allow(self):
        """Updates as Brilliant delivers them, also where the updater was disabled by hand."""
        with self.lock:
            with contextlib.suppress(FileNotFoundError):
                os.remove(UPDATES_OFF)
            return self._on()

    def keep_off(self):
        """Apply the block again after a restart; True when it had to."""
        with self.lock:
            block = self.kept()
            if not block or not (self.running() or (block == "stronger" and os.path.lexists(UPDATER_WANTED))):
                return False
            try:
                return self.block(block)
            finally:                # also where it failed, and updates run although a block is kept
                self.changed = True


def locked(name, env):
    """denied() for a service whose settings come from systemd, which drops what it can't read."""
    return denied(env.get(name)) or denied(read_env(KIOSK_ENV).get(name))


# ---------- touchscreen and touch sliders ----------
SYS_INPUT = "/sys/class/input"
DEV_INPUT = "/dev/input"
SLIDER_INPUT_NAME = "brilliant_captouch"      # the physical touch sliders, never the screen


def slider_strips_present(sys_input=None):
    """True when the panel has physical touch sliders (an input device named brilliant_captouch)."""
    sys_input = sys_input or SYS_INPUT
    try:
        events = [e for e in os.listdir(sys_input) if e.startswith("event")]
    except OSError:
        return False
    for event in events:
        try:
            with open(os.path.join(sys_input, event, "device", "name"), encoding="utf-8") as f:
                if f.read().strip() == SLIDER_INPUT_NAME:
                    return True
        except (OSError, UnicodeDecodeError):
            continue
    return False


def touchscreen():
    """The touchscreen's input device: TOUCH_DEVICE if set, else found by its name.

    ``synaptics_dsx`` on i.MX6 panels, ``Goodix Capacitive TouchScreen`` on the i350, where event0
    is the power key. The slider strips (``brilliant_captouch``) are another device. event0 when
    nothing matches. find_touchscreen in ha-kiosk-display.sh follows the same rules.
    """
    configured = read_settings().get("TOUCH_DEVICE", "")
    if configured:
        return configured
    try:
        events = sorted(e for e in os.listdir(SYS_INPUT) if e.startswith("event"))
    except OSError:
        events = []
    for event in events:
        try:
            with open(os.path.join(SYS_INPUT, event, "device", "name"), encoding="utf-8") as f:
                name = f.read().lower()
        except (OSError, UnicodeDecodeError):
            continue
        if "synaptics" in name or "touchscreen" in name:
            return DEV_INPUT + "/" + event
    return DEV_INPUT + "/event0"


def wake_screen():
    """Same as a touch: signals ha-kiosk-display.sh, and ends its wait so that it wakes at once.
    OSError if it can't.

    Not an empty sync event on the touchscreen: the kernel drops those, so no reader ever sees one.
    Only the service's main process gets the signal: it would end the others.
    """
    try:
        subprocess.run(["systemctl", "kill", "--kill-who=main", "--signal=USR1", "ha-kiosk-display.service"],
                       check=True, capture_output=True, timeout=5)
    except subprocess.SubprocessError as e:
        raise OSError(f"the display service could not be signalled: {e}") from e
    nudge_display()


DISPLAY_STATE = "/run/ha-kiosk-display/state"
PROC = "/proc"
IDLE_WAIT = b"KIOSK_WAIT=idle"
NUDGE_TRIES, NUDGE_RETRY_SECS = 15, 0.04


def idle_wait():
    """The process in which ha-kiosk-display.sh waits for a touch on an idle screen, or None.

    The script marks that wait: KIOSK_WAIT=idle in the environment of its `timeout` (touched_within).
    So nothing has to be written for each wait, and a process number that was passed on can't be
    somebody else's by now. Only a `timeout` of GNU coreutils counts: BusyBox's is a watcher beside the
    wait, and ending it would leave the wait without a time limit.
    """
    for pid in os.listdir(PROC):
        if not pid.isdigit():
            continue
        try:
            with open(os.path.join(PROC, pid, "comm"), encoding="utf-8") as f:
                if f.read().strip() != "timeout":
                    continue
            with open(os.path.join(PROC, pid, "environ"), "rb") as f:
                if IDLE_WAIT not in f.read().split(b"\0"):
                    continue
            program = os.path.basename(os.readlink(os.path.join(PROC, pid, "exe")))
            if program.startswith(("timeout", "coreutils")):     # "timeout.coreutils" on the panels
                return int(pid)
        except (OSError, ValueError):       # it ended meanwhile
            continue
    return None


def nudge_display():
    """Interrupts ha-kiosk-display.sh's idle wait, so that it checks the motion file, the
    night's answer, or the wake request immediately and not when its two-second wait times out.

    Its idle wait gets SIGALRM, which is what `timeout` gets when the time is up: to the script this
    is a wait that ran out. Only while the screen is idle: with the kiosk UI up the waits count how
    long it has gone unused, and those are not marked. Between two waits there is none to end, and
    the script may have looked just before the news came, so this tries for a moment. If it fails
    (another `timeout` than GNU's, no /proc), the screen lights when the wait is over, as before.
    Never raises.
    """
    for _ in range(NUDGE_TRIES):
        try:
            with open(DISPLAY_STATE, encoding="utf-8") as f:
                if f.read().strip() in ("awake", ""):
                    return
            pid = idle_wait()
            if pid:
                os.kill(pid, signal.SIGALRM)
                return
        except OSError:
            return
        time.sleep(NUDGE_RETRY_SECS)


# ---------- the services on 127.0.0.1 ----------
_LOCAL_HOST = re.compile(r"(127\.0\.0\.1|localhost)(:\d{1,5})?", re.IGNORECASE)


def local_request_refused(headers, command=True):
    """Why a request to one of the panel's own 127.0.0.1 services is refused, or None if it is fine.

    Every request must be addressed to 127.0.0.1 or localhost, and one that does something must carry
    ``X-Kiosk: 1``: a web page can send neither to another site's address without being allowed to.
    """
    if not _LOCAL_HOST.fullmatch(headers.get("Host") or ""):
        return "not addressed to this panel"
    if command and headers.get("X-Kiosk") != "1":
        return "the X-Kiosk header is missing"
    return None


# ---------- backlight ----------
BACKLIGHT_DIR = "/sys/class/backlight/backlight_lcd"
LEVEL_MAX = 15


def is_imx6(directory=BACKLIGHT_DIR):
    """A first-generation (i.MX6) panel: its backlight has 15 levels, the i350's has 1023. A panel
    whose backlight cannot be read counts as one, as backlight_max has it."""
    return backlight_max(directory) <= LEVEL_MAX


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


# ---------- retained discovery configs ----------
DISCOVERY_TOPICS = "/var/lib/ha-kiosk/mqtt-discovery-topics"
_TOPIC = re.compile(r"[^\s#+\x00-\x1f\x7f]+/config")


def level_max(variables):
    """The top of a wired load's `intensity` scale, from its {variable: value}. Loads that report
    `max_intensity_value` use that (1000). Older ones without it use 0-100; a level above 100 there
    can only be the 0-1000 scale."""
    top = int(variables.get("max_intensity_value") or 0)
    if top > 0:
        return top
    return 1000 if int(variables.get("intensity") or 0) > 100 else 100


def mesh_level_max(variables):
    """The top of a Smart Dimmer's `intensity` scale. A Smart Dimmer reports no
    `max_intensity_value` and uses 0-1000 (read on one: levels of 750 and 800, dim range 167-1000),
    so a low level there is not taken for the 0-100 scale, as level_max would."""
    return int(variables.get("max_intensity_value") or 0) or 1000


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
