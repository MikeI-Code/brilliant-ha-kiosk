"""Shared by the kiosk's Python services (installed flat next to them in /etc/ha-kiosk/).

Small things every reader and publisher needs to agree on:

* ``parse_env``: how kiosk.env / overrides.env are read. The rules of parse_env in ha-kiosk-setup,
  which writes kiosk.env as ``KEY="value"`` (the setup tool also checks key names and a few value
  formats; this does not).
* ``denied``: whether a privacy lock (ALLOW_MIC, ALLOW_CAMERA) is set.
* ``DiscoveryTopics``: the record of the retained Home Assistant MQTT discovery configs this panel
  published (``/var/lib/ha-kiosk/mqtt-discovery-topics``, one topic per line), so ``ha-kiosk-setup``
  can withdraw every one of them on disable, uninstall and purge.
* ``wake_screen``: wakes the display, as a touch would.
* The backlight's scale: 0-15 on the i.MX6, 0-1023 on the i350. Every *_LEVEL setting is 0-15.

Python 3.10 compatible (the panel's Python). Load it by path, like the other kiosk modules:
``importlib.util.spec_from_file_location("ha_kiosk_common", <dir of this script>/ha-kiosk-common.py)``.
"""
import os
import re
import subprocess
import tempfile
import threading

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


def read_settings(paths=None):
    """kiosk.env, then overrides.env on top (the last assignment wins)."""
    out = {}
    for path in paths or (KIOSK_ENV, OVERRIDES_ENV):
        out.update(read_env(path))
    return out


# ---------- privacy locks ----------
ALLOW_WORDS = ("", "1", "on", "true", "yes")


def denied(value):
    """True when a privacy lock (ALLOW_MIC, ALLOW_CAMERA) is set, to 0/off/false/no or to anything
    else that is not a plain yes: someone who wrote "locked" there wants it locked."""
    return str(value or "").strip().lower() not in ALLOW_WORDS


def locked(name, env):
    """denied() for a service whose settings come from systemd, which drops what it can't read."""
    return denied(env.get(name)) or denied(read_env(KIOSK_ENV).get(name))


# ---------- touchscreen ----------
SYS_INPUT = "/sys/class/input"
DEV_INPUT = "/dev/input"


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
    """Same as a touch: signals ha-kiosk-display.sh, which wakes within 2 s. OSError if it can't.

    Not an empty sync event on the touchscreen: the kernel drops those, so no reader ever sees one.
    Only the service's main process gets the signal: it would end the others.
    """
    try:
        subprocess.run(["systemctl", "kill", "--kill-who=main", "--signal=USR1", "ha-kiosk-display.service"],
                       check=True, capture_output=True, timeout=5)
    except subprocess.SubprocessError as e:
        raise OSError(f"the display service could not be signalled: {e}") from e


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
