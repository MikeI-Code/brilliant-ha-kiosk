"""Smart Dimming's calculation (ha-kiosk-ambient.py) and the swap file (ha-kiosk-swap.sh).

Plain pytest: the real scripts, with a stand-in for Home Assistant and for dd, df and swapon.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from email.message import Message
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_display_service import _function

KIOSK = Path(__file__).resolve().parent.parent / "kiosk"

LEVELS = "DAY_LEVEL=15\nPHOTO_LEVEL=11\nMIN_LEVEL=5\n"


def _sun(elevation: float) -> dict[str, Any]:
    return {"state": "above_horizon", "attributes": {"elevation": elevation}}


def _light(state: str, **attributes: Any) -> dict[str, Any]:
    return {"state": state, "attributes": attributes}


def _ambient(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    states: dict[str, dict[str, Any] | Exception],
    settings: str = "",
    overrides: str = "",
) -> Any:
    """The script, with its files in ``tmp_path`` and ``states`` as Home Assistant's answers."""
    spec = importlib.util.spec_from_file_location(
        "ambient_under_test", KIOSK / "ha-kiosk-ambient.py"
    )
    assert spec
    assert spec.loader
    ambient: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ambient)
    files = {
        "/etc/ha-kiosk/kiosk.env": f"HA_URL=http://ha.local:8123/lovelace\n{LEVELS}{settings}",
        "/var/lib/ha-kiosk/overrides.env": overrides,
        "/etc/ha-kiosk/token": "secret\n",
    }
    for path, text in files.items():
        (tmp_path / Path(path).name).write_text(text)
    read = ambient.env
    monkeypatch.setattr(
        ambient,
        "env",
        lambda path="/etc/ha-kiosk/kiosk.env": read(str(tmp_path / Path(path).name)),
    )
    real = open
    monkeypatch.setattr(
        ambient, "open", lambda path, **k: real(tmp_path / Path(path).name, **k), raising=False
    )

    def urlopen(request: urllib.request.Request, timeout: float) -> BytesIO:
        assert request.headers == {"Authorization": "Bearer secret"}
        entity = request.full_url.removeprefix("http://ha.local:8123/api/states/")
        answer = states.get(
            entity, urllib.error.HTTPError(request.full_url, 404, "Not Found", Message(), None)
        )
        if isinstance(answer, Exception):
            raise answer
        return BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return ambient


def _dimmed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    states: dict[str, dict[str, Any] | Exception],
    settings: str = "",
    overrides: str = "",
) -> list[str]:
    """What the script prints: the level of a lit screen, that of the photos, and how bright it is."""
    _ambient(monkeypatch, tmp_path, states, settings, overrides).main()
    return capsys.readouterr().out.split()


@pytest.mark.parametrize(
    ("elevation", "expected"),
    [
        (40, ["15", "11", "1.00"]),
        (10, ["15", "11", "1.00"]),
        (3, ["10", "8", "0.50"]),
        (-4, ["5", "5", "0.00"]),
        (-50, ["5", "5", "0.00"]),
    ],
)
def test_the_sun_moves_the_screen_between_its_darkest_and_its_day_level(
    monkeypatch: Any, capsys: Any, tmp_path: Path, elevation: float, expected: list[str]
) -> None:
    said = _dimmed(monkeypatch, capsys, tmp_path, {"sun.sun": _sun(elevation)})
    assert said[:3] == expected


@pytest.mark.parametrize(
    ("lights", "expected"),
    [
        ({"light.a": _light("on", brightness=255)}, "15"),
        ({"light.a": _light("on", brightness=51)}, "7"),
        ({"light.a": _light("on")}, "15"),  # one that is only on or off
        ({"switch.a": _light("on")}, "15"),
        ({"light.a": _light("off")}, "5"),
        ({"light.a": _light("unavailable")}, "5"),
        ({"light.a": _light("on", brightness=51), "light.b": _light("on", brightness=128)}, "10"),
        ({"light.gone": TimeoutError(), "light.b": _light("on", brightness=255)}, "15"),
    ],
)
def test_a_light_in_the_room_brightens_the_screen_at_night(
    monkeypatch: Any, capsys: Any, tmp_path: Path, lights: dict[str, Any], expected: str
) -> None:
    states = {"sun.sun": _sun(-30), **lights}
    said = _dimmed(monkeypatch, capsys, tmp_path, states, f"ROOM_LIGHTS={', '.join(lights)}\n")
    assert said[0] == expected


@pytest.mark.parametrize(
    ("lux", "expected"),
    [("300", "15"), ("9000", "15"), ("5", "5"), ("0", "5"), ("39", "10"), ("unavailable", "15")],
)
def test_a_light_sensor_decides_instead_of_the_sun_while_it_reports(
    monkeypatch: Any, capsys: Any, tmp_path: Path, lux: str, expected: str
) -> None:
    states = {"sun.sun": _sun(40), "sensor.lux": _light(lux)}
    said = _dimmed(monkeypatch, capsys, tmp_path, states, "LIGHT_SENSOR=sensor.lux\n")
    assert said[0] == expected


def test_a_setting_of_home_assistant_wins(monkeypatch: Any, capsys: Any, tmp_path: Path) -> None:
    states: dict[str, Any] = {"sun.sun": _sun(40)}
    assert _dimmed(monkeypatch, capsys, tmp_path, states, "", 'DAY_LEVEL="9"\n')[0] == "9"


def test_a_home_assistant_without_a_sun_goes_by_the_lights_or_the_sensor(
    monkeypatch: Any, capsys: Any, tmp_path: Path
) -> None:
    states: dict[str, Any] = {"light.a": _light("on"), "sensor.lux": _light("300")}
    for settings in ("ROOM_LIGHTS=light.a\n", "LIGHT_SENSOR=sensor.lux\n"):
        assert _dimmed(monkeypatch, capsys, tmp_path, states, settings)[0] == "15"
    states = {"light.a": _light("off"), "light.b": _light("unavailable")}
    dark = _dimmed(monkeypatch, capsys, tmp_path, states, "ROOM_LIGHTS=light.a,light.b\n")
    assert dark[0] == "5"


@pytest.mark.parametrize(
    ("states", "settings"),
    [
        ({"sun.sun": TimeoutError()}, "ROOM_LIGHTS=light.a\n"),  # Home Assistant is away
        ({}, ""),
        ({"sensor.lux": _light("unknown")}, "LIGHT_SENSOR=sensor.lux\n"),
        ({}, "ROOM_LIGHTS=light.gone\n"),
        ({"light.a": _light("unavailable")}, "ROOM_LIGHTS=light.a\n"),
    ],
)
def test_with_nothing_to_go_by_the_fixed_levels_stay(
    monkeypatch: Any, capsys: Any, tmp_path: Path, states: dict[str, Any], settings: str
) -> None:
    """The script fails, and ha-kiosk-display.sh keeps the levels of the settings."""
    with pytest.raises((OSError, ValueError)):
        _dimmed(monkeypatch, capsys, tmp_path, states, settings)
    assert capsys.readouterr().out == ""


# ---------- one program that stays (--every) ----------
class _Enough(Exception):
    """Ends a loop that would never end."""


def test_one_program_gives_a_reading_every_time_and_takes_changed_settings(
    monkeypatch: Any, capsys: Any, tmp_path: Path
) -> None:
    states: dict[str, Any] = {"sun.sun": _sun(40)}
    ambient = _ambient(monkeypatch, tmp_path, states)
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 1:
            states["sun.sun"] = _sun(3)
        elif len(waits) == 2:  # set in Home Assistant meanwhile
            (tmp_path / "overrides.env").write_text('DAY_LEVEL="9"\n')
        else:
            raise _Enough

    with pytest.raises(_Enough):
        ambient.every(60, sleep)
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[:2] for line in lines] == [["15", "11"], ["10", "8"], ["7", "8"]]
    assert waits == [60, 60, 60]


def test_a_reading_that_fails_gives_no_line_and_the_next_one_comes(
    monkeypatch: Any, capsys: Any, tmp_path: Path
) -> None:
    states: dict[str, Any] = {"sun.sun": TimeoutError("timed out")}
    ambient = _ambient(monkeypatch, tmp_path, states)
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        states["sun.sun"] = _sun(40)
        if len(waits) == 2:
            raise _Enough

    with pytest.raises(_Enough):
        ambient.every(5, sleep)
    said = capsys.readouterr()
    assert [line.split()[0] for line in said.out.splitlines()] == ["15"]
    assert said.err == "ambient: timed out\n"


def test_it_ends_quietly_when_nobody_reads_any_more(monkeypatch: Any, tmp_path: Path) -> None:
    """The display service was stopped: the pipe is closed, and the next line cannot be written."""
    ambient = _ambient(monkeypatch, tmp_path, {"sun.sun": _sun(40)})

    class Closed:
        def __init__(self) -> None:
            self.file = (tmp_path / "pipe").open("w")

        def write(self, text: str) -> int:
            return len(text)

        def flush(self) -> None:
            raise BrokenPipeError

        def fileno(self) -> int:
            return self.file.fileno()

    closed = Closed()
    monkeypatch.setattr(sys, "stdout", closed)
    ambient.every(60, lambda seconds: pytest.fail("it went on"))
    assert os.fstat(closed.fileno()).st_rdev == os.stat(os.devnull).st_rdev
    closed.file.close()


def test_the_command_line(monkeypatch: Any, capsys: Any, tmp_path: Path) -> None:
    states: dict[str, Any] = {"sun.sun": _sun(40)}
    ambient = _ambient(monkeypatch, tmp_path, states)
    assert ambient.run([]) == 0
    assert capsys.readouterr().out.split()[:2] == ["15", "11"]
    asked: list[float] = []
    monkeypatch.setattr(ambient, "every", asked.append)
    assert [ambient.run(["--every", seconds]) for seconds in ("60", "2.5", "0", "-3")] == [0] * 4
    assert asked == [60, 2.5, 1, 1]  # never without a pause
    assert capsys.readouterr().out == ""
    for wrong in (["--every"], ["--every", "soon"]):
        assert ambient.run(wrong) == 2
        assert "needs a number of seconds" in capsys.readouterr().err
    assert asked == [60, 2.5, 1, 1]
    states["sun.sun"] = TimeoutError("timed out")
    assert ambient.run([]) == 1  # and ha-kiosk-display.sh keeps the levels of the settings
    said = capsys.readouterr()
    assert (said.out, said.err) == ("", "ambient: timed out\n")


def test_the_display_service_starts_one_program_and_takes_each_of_its_lines(tmp_path: Path) -> None:
    """Before, it started a new Python for every reading: about 3 % of a core on an i.MX6 panel."""
    (tmp_path / "state").write_text("photos\n")
    (tmp_path / "brightness").write_text("15\n")
    script = f"""
BL='{tmp_path}'; STATE_DIR='{tmp_path}'; AMBIENT_SECS=45
raw_level() {{ echo "$1"; }}
python3() {{
    echo "$*" >> '{tmp_path}/started'
    echo '15 11 1.00 sun=40.0 room=0.00'; echo '15 11 1.00 sun=39.0 room=0.00'
    echo '9 7 0.40 sensor.lux=30lx (and more)'
}}
sleep() {{ echo "sleep $1" >> '{tmp_path}/started'; [ "$(wc -l < '{tmp_path}/started')" -lt 4 ] || exit 0; }}
{_function("ambient_loop")}
ambient_loop
"""
    done = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", script], capture_output=True, text=True, check=False, timeout=30
    )
    assert done.stderr == ""
    assert (tmp_path / "started").read_text().splitlines() == [
        "/etc/ha-kiosk/ha-kiosk-ambient.py --every 45",
        "sleep 45",  # it ended, which it should not: started again after a while
        "/etc/ha-kiosk/ha-kiosk-ambient.py --every 45",
        "sleep 45",
    ]
    once = [
        "display: smart dim -> awake 15, screensaver 11 (1.00 sun=40.0 room=0.00)",
        "display: smart dim -> awake 9, screensaver 7 (0.40 sensor.lux=30lx (and more))",
    ]
    assert done.stdout.splitlines() == once + once
    assert (tmp_path / "levels").read_text() == "9 7\n"
    assert (tmp_path / "brightness").read_text() == "7\n"  # the photos' level, as they are showing


# ---------- the swap file ----------
STAND_INS = """
stat() { wc -c < "$3" 2>/dev/null; }
df() { printf 'Filesystem blocks Used Available\\n/dev/x 1 1 %s /\\n' $((FREE_MB * 1024)); }
dd() {
    for a; do case "$a" in of=*) F_=${a#of=} ;; count=*) N_=${a#count=} ;; esac; done
    head -c $((${DD_WRITES:-$N_} * 1048576)) /dev/zero > "$F_"
    [ -z "$DD_WRITES" ]
}
mkswap() { echo "mkswap" >> "$LOG"; }
swapon() { echo "swapon" >> "$LOG"; echo "$1 file $((SWAP_MB * 1024)) 0 -2" >> "$PROC/swaps"; }
swapoff() { echo "swapoff" >> "$LOG"; }
"""


def _swap(root: Path, **settings: str) -> tuple[int, str, list[str], int | None]:
    """(exit code, what it said, the commands it ran, the size of the swap file in MB)."""
    proc, log, file = root / "proc", root / "log", root / "swap" / "swapfile"
    proc.mkdir(exist_ok=True)
    (proc / "swaps").write_text("Filename Type Size Used Priority\n")
    log.write_text("")
    script = (KIOSK / "ha-kiosk-swap.sh").read_text(encoding="utf-8")
    script = script.replace("/var/lib/ha-kiosk-swap", str(root / "swap"))
    script = script.replace("/proc/sys/vm/swappiness", f"{proc}/swappiness")
    script = script.replace("/proc/swaps", f"{proc}/swaps").replace("/etc/ha-kiosk", str(root))
    assert "/proc/s" not in script.replace(str(proc), "")
    ran = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", STAND_INS + script],
        env={
            "PATH": "/usr/bin:/bin",
            "PROC": str(proc),
            "LOG": str(log),
            "FREE_MB": "1000",
            "SWAP_MB": "2",
            **settings,
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    size = file.stat().st_size // 1048576 if file.exists() else None
    return ran.returncode, ran.stdout + ran.stderr, log.read_text().split(), size


def test_the_swap_file_is_made_once_and_used_at_every_start(tmp_path: Path) -> None:
    code, _, ran, size = _swap(tmp_path)
    assert (code, ran, size) == (0, ["swapoff", "mkswap", "swapon"], 2)
    assert (tmp_path / "swap" / "swapfile").stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "proc" / "swappiness").read_text() == "10\n"
    assert _swap(tmp_path)[2] == ["swapon"]
    assert _swap(tmp_path, SWAP_MB="3")[2:] == (["swapoff", "mkswap", "swapon"], 3)


def test_no_swap_file_that_would_fill_the_storage(tmp_path: Path) -> None:
    code, said, ran, size = _swap(tmp_path, FREE_MB="201")
    assert (code, size) == (1, None)
    assert "no room" in said
    assert "swapon" not in ran
    assert _swap(tmp_path, FREE_MB="202")[0] == 0


def test_the_swap_file_there_is_stays_when_a_new_one_has_no_room(tmp_path: Path) -> None:
    assert _swap(tmp_path)[3] == 2
    code, said, ran, size = _swap(tmp_path, SWAP_MB="5", FREE_MB="202")
    assert (code, ran, size) == (0, ["swapon"], 2)
    assert "keeping the 2 MB file" in said
    # its own room counts as free: 203 + 2 MB is enough for 5 MB
    assert _swap(tmp_path, SWAP_MB="5", FREE_MB="203")[3] == 5


def test_a_swap_file_that_could_not_be_written_does_not_stay(tmp_path: Path) -> None:
    code, _, ran, size = _swap(tmp_path, DD_WRITES="1")
    assert (code, size) == (1, None)
    assert "swapon" not in ran


def test_no_swap_when_it_is_switched_off(tmp_path: Path) -> None:
    assert _swap(tmp_path, SWAP_MB="0") == (0, "swap: disabled\n", ["swapoff"], None)
