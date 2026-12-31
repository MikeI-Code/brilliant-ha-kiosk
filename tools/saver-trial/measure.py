"""Measures the new screensaver on a panel that has an older version. Runs ON the panel; run.sh sends and starts it.

  measure.py quick          each case of cases.json: processor use for 45 s, then pictures a second for 10 s
  measure.py long [secs]    the "long" cases, 900 s each: temperature, memory, and processor use
  measure.py wake [times]   the "long" cases, 8 wakes each: from the wake request to the lit controls
  measure.py look [secs]    the "look" cases, 120 s each, twice: for the eyes only, nothing is measured
  measure.py restore        only puts the panel back

Nothing is installed. The screen and display services get copies of their files from /run (memory) through a
drop-in in /run, so a restart of the panel ends it too. The changed display copy waits 30 s, not
IDLE_DIM_SECS, before the screensaver, and movement does not end the screensaver.
"""

import glob
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request

RUN = "/run/saver-trial"
NATIVE = "/etc/ha-kiosk/native"
DISPLAY = "/etc/ha-kiosk/ha-kiosk-display.sh"
STATE = "/run/ha-kiosk-display/state"
DROPINS = [f"/run/systemd/system/{unit}.service.d/zz-saver-trial.conf" for unit in ("ha-kiosk", "ha-kiosk-display")]
KEEP = ["/var/lib/ha-kiosk/overrides.env", "/etc/ha-kiosk/kiosk.env", "/var/lib/ha-kiosk/config/kiosk.env",
        "/etc/ha-kiosk/VERSION", "/var/lib/ha-kiosk/state", DISPLAY]
UNITS = ["ha-kiosk", "ha-kiosk-display", "ha-kiosk-bridge", "message_bus"]
IDLE = 30
# In every case, whatever is set on the panel. A case's own settings come on top.
SAME = {"SCREENSAVER_FOREGROUND": "panel", "SCREENSAVER_CLOCK": "1", "SCREENSAVER_WEATHER": "1",
        "SCREENSAVER_SHADE": "gradient", "PHOTO_SECS": "15"}
AT_NIGHT = os.environ.get("AT_NIGHT") == "1"     # only when the user asked for a run at night: the screen is lit then
HZ = os.sysconf("SC_CLK_TCK")


def say(*words):
    print(*words, flush=True)


def sh(command):
    return subprocess.run(command, shell=True, capture_output=True, text=True, errors="replace").stdout.strip()


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


# --- the changed copies -------------------------------------------------------------------------

def once(text, pattern, new):
    """Replace the one place that matches; a file that does not look as expected is not measured."""
    out, n = re.subn(pattern, new, text, flags=re.M)
    if n != 1:
        raise SystemExit(f"{n} places match, not 1: {pattern}")
    return out


def patch_screensaver(text):
    """The new screensaver: a case is shown as soon as its settings are there, without a look every 5 s."""
    return once(text, r"^    Timer \{ interval: 5000; .*ss\.read\(\) \}\n",
                "    SaverProbe { active: ss.showing; onChanged: ss.read() }\n")


def patch_main(text):
    text = once(text, r"^    Screensaver \{\n", "    Screensaver {\n        id: saver\n")
    text = once(text, r"^(        opacity: )Ha\.connected \? 1 : 0\.6", r"\1saver.covers ? 0 : Ha.connected ? 1 : 0.6")
    return once(text, r"^(        id: tabs)\n", r"\1; opacity: saver.covers ? 0 : 1" "\n")


def patch_ha(text):
    """Ha.settings() of the new screensaver, which reads the settings of the case before the panel's own."""
    found = re.search(r"^    function settings\(\) \{.*?^    \}\n", read(RUN + "/Ha-new.qml"), re.M | re.S)
    new = once(found.group(), r"/var/lib/ha-kiosk/overrides\.env", RUN + "/overrides.env")
    return once(text, r"^    function readFile\(path\)", lambda m: new + m.group())


def patch_display(text):
    night = "; NIGHT_MODE=0" if AT_NIGHT else ""
    return once(text, r"^SLEEP_START=.*\n", rf"\g<0>IDLE_DIM_SECS={IDLE}; MOTION_ENDS_SCREENSAVER=0{night}" "\n")


def change(path, patch):
    with open(path) as f:
        text = patch(f.read())
    with open(path, "w") as f:
        f.write(text)


# --- setting up and putting back ----------------------------------------------------------------

def sums():
    out = {}
    for path in KEEP:
        try:
            with open(path, "rb") as f:
                out[path] = hashlib.sha256(f.read()).hexdigest()[:16]
        except OSError as error:
            out[path] = error.strerror
    out["native"] = sh(f"cd {NATIVE} && find . -type f | sort | xargs sha256sum | sha256sum")[:16]
    out["active"] = sh("systemctl is-active " + " ".join(UNITS)).split()
    out["message_bus"] = sh("systemctl show -p MainPID --value message_bus")
    return out


def graft(native):
    """Puts the new screensaver into a copy of the installed screen files, and changes no page."""
    for path in glob.glob(RUN + "/files/*"):
        shutil.copy(path, native)
    change(native + "/Screensaver.qml", patch_screensaver)
    change(native + "/main.qml", patch_main)
    change(native + "/Ha.qml", patch_ha)


def start(cases):
    shutil.rmtree(RUN + "/native", ignore_errors=True)
    shutil.copytree(NATIVE, RUN + "/native")
    shutil.copy(DISPLAY, RUN + "/display.sh")
    graft(RUN + "/native")
    change(RUN + "/display.sh", patch_display)
    show(cases[0])
    for path, bind in zip(DROPINS, (f"{RUN}/native:{NATIVE}\nEnvironment=QSG_INFO=1", f"{RUN}/display.sh:{DISPLAY}")):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(f"[Service]\nBindReadOnlyPaths={bind}\n")
    begun = time.time()
    sh("systemctl daemon-reload; systemctl restart ha-kiosk ha-kiosk-display")
    time.sleep(20)
    if not wait_idle(180):
        raise SystemExit("the screensaver did not start")
    time.sleep(3)
    said = sh(f"journalctl -u ha-kiosk --since @{begun:.0f} -o cat --no-pager")
    if "saver-trial:" not in said:
        raise SystemExit("the changed screensaver did not load")
    say("bits a pixel in the screen memory:", read("/sys/class/graphics/fb0/bits_per_pixel") or "not known",
        "|", "; ".join(re.findall(r"R/G/B/A Buffers.*", said)) or "no line about Qt's buffers")


def restore():
    for path in DROPINS:
        if os.path.exists(path):
            os.remove(path)
        try:
            os.rmdir(os.path.dirname(path))
        except OSError:
            pass
    sh("systemctl daemon-reload; systemctl restart ha-kiosk ha-kiosk-display")
    time.sleep(20)
    for name in ("native", "files"):
        shutil.rmtree(f"{RUN}/{name}", ignore_errors=True)
    for name in ("display.sh", "case.json", "overrides.env", "Ha-new.qml"):
        if os.path.exists(f"{RUN}/{name}"):
            os.remove(f"{RUN}/{name}")


# --- measuring ----------------------------------------------------------------------------------

class Interrupted(Exception):
    pass


def show(case, count=False):
    """The settings first: the screen reads them when it sees the new case."""
    lines = {**SAME, **case["env"]}
    with open(RUN + "/overrides.tmp", "w") as f:
        f.writelines(f'{key}="{value}"\n' for key, value in lines.items())
    os.replace(RUN + "/overrides.tmp", RUN + "/overrides.env")
    with open(RUN + "/case.tmp", "w") as f:
        json.dump(dict(case, count=count), f)
    os.replace(RUN + "/case.tmp", RUN + "/case.json")


def wait_idle(limit):
    end = time.time() + limit
    while time.time() < end:
        if read(STATE) == "photos":
            return True
        if read(STATE) == "asleep" and not AT_NIGHT:
            raise SystemExit("it is night for this panel (SLEEP_START): stopping")
        time.sleep(0.5)
    return False


speed_seen = []         # (time, MHz), once a second: an i.MX6 keeps no statistics of its clock speeds


def rest(secs):
    """Sleeps, but not through the end of the screensaver: somebody may use the panel."""
    end = time.time() + secs
    while time.time() < end:
        if read(STATE) != "photos":
            raise Interrupted
        now = [int(read(p)) for p in glob.glob("/sys/devices/system/cpu/cpufreq/policy*/scaling_cur_freq")]
        if now:
            speed_seen.append((time.time(), sum(now) / len(now) / 1000))
        time.sleep(min(1, max(0, end - time.time())))


def ticks(path):
    fields = read(path).rsplit(")", 1)[-1].split()
    return int(fields[11]) + int(fields[12]) if len(fields) > 12 else 0


def snapshot():
    pid = sh("systemctl show -p MainPID --value ha-kiosk")
    speeds = {}
    for path in glob.glob("/sys/devices/system/cpu/cpufreq/policy*/stats/time_in_state"):
        for line in read(path).splitlines():
            khz, spent = line.split()
            speeds[path, int(khz)] = int(spent)
    threads = {}
    for path in glob.glob(f"/proc/{pid}/task/*/stat"):
        tid = path.split("/")[4]
        name = "main" if tid == pid else read(path[:-4] + "comm")
        threads[name] = threads.get(name, 0) + ticks(path)
    return {"at": time.time(), "pid": pid, "ui": ticks(f"/proc/{pid}/stat"), "threads": threads, "speeds": speeds,
            "all": [int(x) for x in read("/proc/stat").splitlines()[0].split()[1:9]]}


def use(a, b):
    """Processor use between two snapshots. Percent of ONE core for the screen program."""
    if a["pid"] != b["pid"]:
        raise SystemExit("the screen program restarted by itself: stopping")
    secs = b["at"] - a["at"]
    spent = [y - x for x, y in zip(a["all"], b["all"])]
    speeds = {key: value - a["speeds"].get(key, 0) for key, value in b["speeds"].items()}
    total = sum(speeds.values())
    seen = [mhz for at, mhz in speed_seen if a["at"] < at <= b["at"]]
    return {"ui": round(100 * (b["ui"] - a["ui"]) / HZ / secs, 1),
            "threads": {k: round(100 * (v - a["threads"].get(k, 0)) / HZ / secs, 1) for k, v in b["threads"].items()
                        if v - a["threads"].get(k, 0) > HZ * secs / 500},
            "panel": round(100 - 100 * (spent[3] + spent[4]) / sum(spent), 1),
            "mhz": round(sum(khz * v for (_, khz), v in speeds.items()) / total / 1000) if total
            else round(sum(seen) / len(seen)) if seen else None}


def temperatures():
    return {read(z + "/type") or os.path.basename(z): int(read(z + "/temp")) / 1000
            for z in sorted(glob.glob("/sys/class/thermal/thermal_zone*")) if re.fullmatch(r"-?\d+", read(z + "/temp"))}


def memory():
    pid = sh("systemctl show -p MainPID --value ha-kiosk")
    pss = re.search(r"^Pss:\s+(\d+)", read(f"/proc/{pid}/smaps_rollup"), re.M)
    free = re.search(r"^MemAvailable:\s+(\d+)", read("/proc/meminfo"), re.M)
    return {"screen program MB": round(int(pss.group(1)) / 1024, 1) if pss else None,
            "available MB": round(int(free.group(1)) / 1024)}


def frames(case, since):
    said = sh(f"journalctl -u ha-kiosk --since @{since:.3f} -o cat --no-pager")
    found = re.findall(rf"saver-trial: {re.escape(case['name'])} frames (\d+) ms (\d+)", said)
    return round(int(found[-1][0]) * 1000 / int(found[-1][1]), 1) if found and int(found[-1][1]) else None


def tries(case, measure):
    """Again from the start, up to five times, when somebody ends the screensaver."""
    for _ in range(5):
        if not wait_idle(900):
            break
        try:
            return measure(case)
        except Interrupted:
            say(f"   ({case['name']}: the screen was used, again)")
    say(f"## {case['name']}: NOT MEASURED, the screen was in use")
    return None


def quick(case):
    show(case)
    rest(7)
    a = snapshot()
    rest(45)                        # three whole turns of the photos, which change every 15 s
    out = use(a, snapshot())
    since = time.time()
    show(case, count=True)
    rest(12)
    show(case)                      # the screen logs its count when it reads the next case
    rest(4)
    out["pictures a second"] = frames(case, since)
    return out


def long(secs):
    def measure(case):
        show(case)
        rest(7)
        a, heat, end = snapshot(), [], time.time() + secs
        while time.time() < end:
            rest(min(15, max(0.1, end - time.time())))
            heat.append(temperatures())
        out = use(a, snapshot())
        few = max(1, len(heat) // 5)    # the last fifth: three of fifteen minutes
        out["degrees, first reading"] = heat[0]
        out["degrees, end"] = {k: round(sum(h[k] for h in heat[-few:]) / few, 1) for k in heat[-1]}
        out.update(memory())
        return out
    return measure


def wake(times):
    def measure(case):
        show(case)
        rows = []
        for _ in range(times):
            if not wait_idle(900):
                break
            time.sleep(8)
            if read(STATE) != "photos":
                continue
            asked = time.time()
            request = urllib.request.Request("http://127.0.0.1:8765/wake", data=b"{}", headers={"X-Kiosk": "1"})
            urllib.request.urlopen(request, timeout=10).read()
            while read(STATE) != "awake" and time.time() < asked + 8:
                time.sleep(0.005)
            awake = time.time() - asked
            time.sleep(3)
            said = sh(f"journalctl -u ha-kiosk --since @{asked:.3f} -o cat --no-pager")
            shown = [int(ms) / 1000 - asked for ms in re.findall(r"saver-trial: shown at (\d+)", said)]
            rows.append((awake, *shown[:2]))
        out = {"wakes": len(rows)}
        for i, name in enumerate(("state awake", "first picture after it", "second picture")):
            values = sorted(row[i] for row in rows if len(row) > i)
            if values:
                out[name] = f"median {values[len(values) // 2]:.2f} s ({values[0]:.2f} to {values[-1]:.2f})"
        return out
    return measure


def main():
    what = sys.argv[1]
    if what == "restore":
        restore()
        say("RESTORED", sums())
        return
    how_long = int(sys.argv[2]) if len(sys.argv) > 2 else {"quick": 0, "long": 900, "wake": 8, "look": 120}[what]
    with open(RUN + "/cases.json") as f:
        cases = json.load(f)[what if what in ("quick", "look") else "long"]
    if read(STATE) == "asleep" and not AT_NIGHT:
        raise SystemExit("it is night for this panel: nothing done")
    before = sums()
    say("before", before, "| utc", time.strftime("%H:%M:%S", time.gmtime()), "|", temperatures())

    def stop(*_):
        raise SystemExit("stopped")
    signal.signal(signal.SIGTERM, stop)
    measure = {"quick": quick, "long": long(how_long), "wake": wake(how_long), "look": None}[what]
    try:
        start(cases)
        if what == "look":          # for the eyes only: twice through, nothing measured, touches do not matter
            for case in cases * 2:
                say("shows", case["name"], "| utc", time.strftime("%H:%M:%S", time.gmtime()))
                show(case)
                time.sleep(how_long)
            return
        time.sleep(120)              # the screen program loads much in its first minutes: not a fair baseline
        for case in cases:
            result = tries(case, measure)
            if result:
                say(f"## {case['name']}: {json.dumps(result)}")
        errors = sh("journalctl -u ha-kiosk --since -2h -o cat --no-pager | grep -E "
                    "'(Saver[A-Z][a-z]+|Screensaver)\\.qml.*(Error|Cannot|Unable)|ShaderEffect:|shader compil' "
                    "| sort | uniq -c | head")
        say("QML and shader errors:", errors or "none")
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        restore()
        after = sums()
        say("after", after, "| utc", time.strftime("%H:%M:%S", time.gmtime()))
        say("RESTORED, the same as before:", after == before)


if __name__ == "__main__":
    main()
