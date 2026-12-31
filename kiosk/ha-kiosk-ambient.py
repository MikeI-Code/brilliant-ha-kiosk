#!/usr/bin/env python3
"""Smart dimming: estimate how bright the panel's room is, from Home Assistant, and print the
backlight levels to use:  "<awake level> <screensaver level> <ambient 0..1>".

The panels have no usable light sensor (the faceplate lux sensor reads 0; the camera lights its
red privacy LED), so the room light level is estimated from:
  * daylight: the sun's elevation (sun.sun), 0 at SUN_DARK_ELEV, 1 at SUN_BRIGHT_ELEV degrees
  * room lights: ROOM_LIGHTS (comma-separated entity ids); a light counts by its brightness,
    a switch/other entity counts as fully on
The brighter of the two wins.

If the room has a real light sensor in HA (any illuminance sensor: Zigbee/Z-Wave motion sensors,
Hue, ESPHome BH1750...), set LIGHT_SENSOR to it: its lux reading replaces the estimate, mapped on a
log scale from LUX_DARK (darkest level) to LUX_BRIGHT (full brightness). If it is unavailable the
estimate is used. Settings come from /etc/ha-kiosk/kiosk.env.

With "--every <seconds>" it stays and prints such a line again and again, for ha-kiosk-display.sh
to read (ambient_loop there). A reading that fails prints nothing: the levels stay as they are.
"""
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request


def _common():
    """ha-kiosk-common.py (shared env parsing), installed flat next to this file."""
    import importlib.util
    import os
    spec = importlib.util.spec_from_file_location(
        "ha_kiosk_common", os.path.join(os.path.dirname(os.path.abspath(__file__)), "ha-kiosk-common.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def env(path="/etc/ha-kiosk/kiosk.env"):
    return _common().read_env(path)


def main():
    e = {**env(), **env("/var/lib/ha-kiosk/overrides.env")}   # HA/MQTT overrides win
    base = re.match(r"(https?://[^/\s]+)", e.get("HA_URL", ""))
    token = open("/etc/ha-kiosk/token", encoding="utf-8").read().strip()
    day = int(e.get("DAY_LEVEL", 15))
    photo = int(e.get("PHOTO_LEVEL", 12))
    low = int(e.get("MIN_LEVEL", 5))
    dark, bright = float(e.get("SUN_DARK_ELEV", -4)), float(e.get("SUN_BRIGHT_ELEV", 10))
    lights = [x.strip() for x in e.get("ROOM_LIGHTS", "").split(",") if x.strip()]

    def state(entity):
        req = urllib.request.Request(f"{base.group(1)}/api/states/{entity}",
                                     headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.load(r)

    try:
        elev = float(state("sun.sun")["attributes"].get("elevation", 0))
        by = True
    except urllib.error.HTTPError as err:
        if err.code != 404:
            raise
        elev, by = dark, False          # no sun in this Home Assistant: the lights or the sensor say it
    daylight = min(1.0, max(0.0, (elev - dark) / (bright - dark)))

    room = 0.0
    for ent in lights:
        try:
            s = state(ent)
        except Exception:
            continue
        if s["state"] in ("unavailable", "unknown"):
            continue
        by = True
        if s["state"] != "on":
            continue
        b = s["attributes"].get("brightness")
        room = max(room, (b / 255.0) if (ent.startswith("light.") and b is not None) else 1.0)

    ambient = max(daylight, room)
    detail = f"sun={elev:.1f} room={room:.2f}"

    sensor = e.get("LIGHT_SENSOR", "").strip()
    if sensor:
        lux_dark, lux_bright = float(e.get("LUX_DARK", 5)), float(e.get("LUX_BRIGHT", 300))
        try:
            lux = float(state(sensor)["state"])
            ambient = min(1.0, max(0.0, math.log10(max(lux, 0.1) / lux_dark) / math.log10(lux_bright / lux_dark)))
            detail = f"{sensor}={lux:g}lx"
            by = True
        except Exception:
            detail += f" ({sensor} unavailable)"
    if not by:
        raise ValueError("no sun, no light and no light sensor to go by")
    awake = round(low + (day - low) * ambient)
    saver = round(low + (photo - low) * ambient)
    print(awake, saver, f"{ambient:.2f}", detail)


def reading():
    """One reading, printed. False if there is none (HA unreachable etc.): no line, and the caller
    keeps its levels."""
    try:
        main()
    except Exception as ex:
        print(f"ambient: {ex}", file=sys.stderr)
        return False
    return True


def every(seconds, sleep=time.sleep):
    """A reading every `seconds`, until nobody reads them any more. The settings and the token are
    read anew for each one, so a change made in Home Assistant counts from the next reading on."""
    while True:
        reading()
        try:
            sys.stdout.flush()       # a pipe gets nothing before that
        except BrokenPipeError:      # the display service has ended
            # Nothing is left to flush when Python exits: that would only be one more error.
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            return
        sleep(seconds)


def run(argv):
    """The exit code. One reading, or with "--every <seconds>" one after the other."""
    if argv[:1] == ["--every"]:
        try:
            seconds = max(1.0, float(argv[1]))
        except (IndexError, ValueError):
            print("ambient: --every needs a number of seconds", file=sys.stderr)
            return 2
        every(seconds)
        return 0
    return 0 if reading() else 1


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
