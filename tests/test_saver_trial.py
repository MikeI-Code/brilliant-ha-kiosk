"""tools/saver-trial/measure.py on a made-up panel: what it changes, and that it always puts the panel back."""

import functools
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("saver_trial", ROOT / "tools/saver-trial/measure.py")


@functools.lru_cache
def old(path):
    """The file as the panels have it: the trial does not fit this branch's own screensaver."""
    return subprocess.run(  # noqa: S603
        ["git", "show", f"73dfc69:{path}"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


@pytest.fixture
def panel(tmp_path, monkeypatch):
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.RUN, m.NATIVE, m.DISPLAY = (str(tmp_path / x) for x in ("run", "native", "display.sh"))
    m.STATE = str(tmp_path / "state")
    m.DROPINS = [str(tmp_path / f"{unit}.d/zz.conf") for unit in ("ui", "display")]
    m.KEEP = [m.DISPLAY]
    (tmp_path / "native").mkdir()
    for name in ("Screensaver.qml", "main.qml", "Ha.qml"):
        (tmp_path / "native" / name).write_text(old(f"native/{name}"))
    (tmp_path / "display.sh").write_text(old("kiosk/ha-kiosk-display.sh"))
    (tmp_path / "run/files").mkdir(parents=True)
    shutil.copy(ROOT / "native/Screensaver.qml", tmp_path / "run/files")
    shutil.copy(ROOT / "native/Ha.qml", tmp_path / "run/Ha-new.qml")
    (tmp_path / "run/cases.json").write_text((ROOT / "tools/saver-trial/cases.json").read_text())
    (tmp_path / "state").write_text("photos")
    m.clock, m.restarts, m.during = [1000.0], [], []

    class Time:
        time = staticmethod(lambda: m.clock[0])
        gmtime = staticmethod(lambda: None)
        strftime = staticmethod(lambda *_: "now")

        @staticmethod
        def sleep(secs):
            m.clock[0] += secs
            for act in list(m.during):
                act()

    m.time = Time

    def sh(command):
        if "restart" in command:
            m.restarts.append([Path(p).exists() for p in m.DROPINS])
        return (
            "saver-trial: shows"
            if command.startswith("journalctl") and "grep" not in command
            else "7"
        )

    m.sh = sh
    counter = [0]

    def snapshot():
        counter[0] += 1
        n = counter[0]
        return {
            "at": m.clock[0],
            "pid": "7",
            "ui": n * 10,
            "threads": {"main": n * 10},
            "speeds": {("p", 792000): n},
            "all": [n * 10, 0, 0, n * 90, 0, 0, 0, 0],
        }

    m.snapshot = snapshot
    m.signal = type(
        "Signal", (), {"signal": staticmethod(lambda *_: None), "SIGTERM": 0, "SIG_IGN": 0}
    )
    return m


def run(m, *args):
    m.sys = type("Sys", (), {"argv": ["measure.py", *args]})
    m.main()


def clean(m):
    """No drop-in is left, and the last restart was one without them."""
    return (
        not any(Path(p).exists() for p in m.DROPINS)
        and m.restarts[-1] == [False, False]
        and not (Path(m.RUN) / "native").exists()
    )


def test_it_measures_every_case_and_puts_the_panel_back(panel, capsys):
    run(panel, "quick")
    said = capsys.readouterr().out
    cases = json.loads((ROOT / "tools/saver-trial/cases.json").read_text())["quick"]
    names = [c["name"] for c in cases]
    assert all(f"## {name}: {{" in said for name in names)
    assert "RESTORED, the same as before: True" in said
    assert panel.restarts == [[True, True], [False, False]] and clean(panel)


def test_a_case_starts_again_when_somebody_uses_the_screen(panel, capsys):
    touched = []

    def touch():
        if panel.clock[0] > 1180 and not touched:
            touched.append(1)
            Path(panel.STATE).write_text("awake")
        elif touched:
            Path(panel.STATE).write_text("photos")

    panel.during.append(touch)
    run(panel, "quick")
    said = capsys.readouterr().out
    assert (
        said.count("the screen was used, again") == 1
        and "NOT MEASURED" not in said
        and clean(panel)
    )


@pytest.mark.parametrize("what", ["stop", "night"])
def test_it_puts_the_panel_back_when_it_ends_early(panel, capsys, what):
    def act():
        if panel.clock[0] > 1200:
            panel.during.clear()
            if what == "stop":
                raise SystemExit("stopped")
            Path(panel.STATE).write_text("asleep")

    panel.during.append(act)
    with pytest.raises(SystemExit):
        run(panel, "quick")
    assert "the same as before: True" in capsys.readouterr().out and clean(panel)


def test_a_screen_it_does_not_know_is_never_shown(panel):
    (Path(panel.NATIVE) / "main.qml").write_text("Window {}")
    with pytest.raises(SystemExit, match="not 1"):
        run(panel, "quick")
    assert [True, True] not in panel.restarts and clean(panel)


def test_at_night_nothing_is_touched(panel):
    Path(panel.STATE).write_text("asleep")
    with pytest.raises(SystemExit, match="night"):
        run(panel, "quick")
    assert panel.restarts == []


def test_the_display_copy_only_waits_less_and_ignores_movement(panel):
    before = Path(panel.DISPLAY).read_text()
    after = panel.patch_display(before)
    assert [line for line in after.split("\n") if line not in before.split("\n")] == [
        "IDLE_DIM_SECS=30; MOTION_ENDS_SCREENSAVER=0"
    ]


def test_the_new_screensaver_reads_the_cases_settings_and_not_the_panels(panel):
    native = Path(panel.RUN) / "copy"
    shutil.copytree(panel.NATIVE, native)
    panel.graft(str(native))
    ha = (native / "Ha.qml").read_text()
    assert ha.count("function settings()") == 1 and f"{panel.RUN}/overrides.env" in ha
    saver = (native / "Screensaver.qml").read_text()
    assert "SaverProbe { active: ss.showing; onChanged: ss.read() }" in saver
    assert "interval: 5000" not in saver
    assert (native / "main.qml").read_text().count("saver.covers ? 0") == 2
    panel.show({"name": "x", "env": {"SCREENSAVER_SHADE": "shadow"}})
    lines = (Path(panel.RUN) / "overrides.env").read_text().split("\n")
    assert 'SCREENSAVER_SHADE="shadow"' in lines and 'SCREENSAVER_CLOCK="1"' in lines
