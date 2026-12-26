"""kiosk/install-local.sh run whole, in a folder that stands in for the panel.

Plain pytest: the script's fixed paths are pointed at a temp folder, and systemctl, id and sleep are
stand-ins. systemctl keeps a list of the units that run, so a test can say what the panel is left
with. The other installer tests run single functions of the script; what depends on ``set -eu`` and
on how the script calls them shows only here.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from tests.test_kiosk_hardware import KIOSK, ROOT

SHELLS = [shell for shell in ("/bin/sh", shutil.which("dash")) if shell]
STOCK, UI = "switch_ui_app", "ha-kiosk.service"

SYSTEMCTL = r"""#!/bin/sh
# Keeps $ACTIVE and $ENABLED (one unit a line). A call that $FAILS matches (a shell pattern) fails.
echo "$*" >> "$CALLS"
case "$*" in $FAILS) exit 1 ;; esac
verb=$1; shift; now=0; units=
for a; do case "$a" in --now) now=1 ;; -*) ;; *) units="$units ${a%.service}" ;; esac; done
add() { grep -qx "$2" "$1" || echo "$2" >> "$1"; }
del() { grep -vx "$2" "$1" > "$1.n"; mv "$1.n" "$1"; }
for u in $units; do case "$verb" in
    enable) add "$ENABLED" "$u"; [ $now = 0 ] || add "$ACTIVE" "$u" ;;
    disable) del "$ENABLED" "$u"; [ $now = 0 ] || del "$ACTIVE" "$u" ;;
    restart|start) case " $DEAD " in *" $u "*) ;; *) add "$ACTIVE" "$u" ;; esac ;;
    is-active) grep -qx "$u" "$ACTIVE" || exit 3 ;;
esac; done
exit 0
"""


@dataclass
class Panel:
    """A temp folder laid out like a panel with Brilliant's own UI running, and one release."""

    root: Path
    shell: str = "/bin/sh"
    env: dict[str, str] = field(default_factory=dict)

    @property
    def etc(self) -> Path:
        return self.root / "etc/ha-kiosk"

    @property
    def script(self) -> Path:
        return self.root / "bundle/install-local.sh"

    def build(self) -> None:
        kiosk = self.root / "bundle/ha-kiosk"
        shutil.copytree(ROOT / "native", kiosk / "native")
        for name in ("ha-kiosk-hw.sh", "ha-kiosk-common.py"):
            shutil.copy(KIOSK / name, kiosk / name)
        shutil.copytree(ROOT / "systemd", self.root / "bundle/systemd")
        shutil.copy(ROOT / "config/kiosk.env.example", self.root / "bundle/kiosk.env.example")
        (self.root / "bundle/VERSION").write_text("v9\n")
        text = (KIOSK / "install-local.sh").read_text(encoding="utf-8")
        for path in ("/etc/ha-kiosk", "/etc/systemd", "/etc/tmpfiles.d", "/var/lib", "/run/ha-"):
            text = text.replace(path, f"{self.root}{path}")
        self.script.write_text(text)
        for folder in ("etc/tmpfiles.d", "etc/systemd/system", "var/lib", "bin"):
            (self.root / folder).mkdir(parents=True)
        stubs = {
            "systemctl": SYSTEMCTL,
            "id": "#!/bin/sh\necho 0\n",
            "sleep": "#!/bin/sh\n",
            "systemd-tmpfiles": "#!/bin/sh\n",
        }
        for name, body in stubs.items():
            self.stub(name, body)
        for name in ("active", "enabled"):
            (self.root / name).write_text(f"{STOCK}\n")
        (self.root / "calls").write_text("")

    def stub(self, name: str, body: str) -> None:
        path = self.root / "bin" / name
        path.write_text(body)
        path.chmod(0o755)

    def run(self, *args: str, fails: str = "-", dead: str = "") -> subprocess.CompletedProcess[str]:
        """``fails``: a pattern of systemctl calls that fail. ``dead``: units that start and die."""
        return subprocess.run(  # noqa: S603
            [self.shell, str(self.script), *args],
            capture_output=True,
            text=True,
            check=False,
            env={
                "PATH": f"{self.root}/bin:{os.environ['PATH']}",
                "CALLS": str(self.root / "calls"),
                "ACTIVE": str(self.root / "active"),
                "ENABLED": str(self.root / "enabled"),
                "FAILS": fails,
                "DEAD": dead,
                **self.env,
            },
        )

    def units(self, name: str) -> set[str]:
        """The units of the ``active`` or ``enabled`` list; the message bus always runs."""
        return set((self.root / name).read_text().split()) - {"message_bus"}

    def settings(self, text: str) -> str:
        path = self.root / "new.env"
        path.write_text(text)
        return str(path)


@pytest.fixture(params=SHELLS)
def panel(tmp_path: Path, request: pytest.FixtureRequest) -> Panel:
    made = Panel(tmp_path, request.param)
    made.build()
    return made


KIOSK_UNITS = {"ha-kiosk-swap", "ha-kiosk-display", "ha-kiosk-bridge", "ha-kiosk"}


def test_an_install_starts_the_kiosk_in_place_of_brilliants_ui(panel: Panel) -> None:
    done = panel.run("--env", panel.settings("HA_URL=http://ha\n"))
    assert (done.returncode, done.stdout.splitlines()[-1]) == (0, "ha-kiosk: kiosk running")
    assert panel.units("active") == panel.units("enabled") == KIOSK_UNITS
    assert (panel.etc / "kiosk.env").read_text() == "HA_URL=http://ha\n"
    assert (panel.etc / "kiosk.env").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("fails", ["enable ha-kiosk-swap*", "restart ha-kiosk-bridge*"])
def test_a_kiosk_that_cannot_be_started_is_an_error_and_gives_the_screen_back(
    panel: Panel, fails: str
) -> None:
    done = panel.run("--env", panel.settings(""), fails=fails)
    assert done.returncode == 1
    assert "kiosk running" not in done.stdout
    assert "Brilliant's UI is back" in done.stderr
    for units in (panel.units("active"), panel.units("enabled")):
        assert units - {"ha-kiosk-swap"} == {STOCK}


def test_a_ui_that_starts_and_dies_gives_the_screen_back(panel: Panel) -> None:
    done = panel.run("--env", panel.settings(""), dead="ha-kiosk")
    assert done.returncode == 1
    assert STOCK in panel.units("active") & panel.units("enabled")
    assert not list((panel.root / "etc/systemd/system/message_bus.service.d").iterdir())


@pytest.mark.parametrize(
    ("fails", "settings", "said"),
    [
        ("restart ha-kiosk-swap*", "", "swap file not in use"),
        ("restart ha-kiosk-voice*", "KIOSK_VOICE=1\n", "ha-kiosk-voice.service did not start"),
        ("enable ha-kiosk-capture*", "KIOSK_CAPTURE=1\n", "ha-kiosk-capture.service did not start"),
    ],
)
def test_the_kiosk_runs_without_a_helper_that_does_not_start(
    panel: Panel, fails: str, settings: str, said: str
) -> None:
    done = panel.run("--env", panel.settings(settings), fails=fails)
    assert done.returncode == 0
    assert said in done.stdout
    assert " enabled (" not in done.stdout  # never both "did not start" and "enabled"
    assert "ha-kiosk" in panel.units("active")


def test_no_restart_installs_the_files_and_starts_nothing(panel: Panel) -> None:
    done = panel.run("--env", panel.settings(""), "--no-restart")
    assert (done.returncode, done.stdout.splitlines()[-1]) == (
        0,
        "ha-kiosk: not restarted (--no-restart)",
    )
    assert panel.units("active") == {STOCK}
    assert (panel.etc / "native/main.qml").is_file()


def test_a_copy_that_fails_keeps_the_old_settings(panel: Panel) -> None:
    """The privacy locks are the last lines of kiosk.env: a cut-off copy would lose them first."""
    panel.etc.mkdir()
    old = "KIOSK_VOICE=1\nALLOW_MIC=0\n"
    (panel.etc / "kiosk.env").write_text(old)
    real = shutil.which("cp")
    panel.stub(
        "cp",
        f'#!/bin/sh\ncase "$*" in *kiosk.env.new) echo KIOSK_VOICE=1 > "$2"; exit 1 ;; esac\n'
        f'exec {real} "$@"\n',
    )
    done = panel.run("--env", panel.settings(old + "TZ=UTC\n"))
    assert done.returncode == 1
    assert "could not write" in done.stderr
    assert (panel.etc / "kiosk.env").read_text() == old
    assert not (panel.etc / "kiosk.env.new").exists()
    assert panel.units("active") == {STOCK}


@pytest.mark.parametrize("value", ["", "1", "on", "TRUE", '"yes"'])
def test_the_microphone_is_open_for_a_plain_yes(panel: Panel, value: str) -> None:
    panel.run("--env", panel.settings(f"KIOSK_VOICE=1\nALLOW_MIC={value}\n"))
    assert "ha-kiosk-voice" in panel.units("active")


@pytest.mark.parametrize("value", ["0", "off", "FALSE", "'no'", "locked", "0 # lock the mic", "-1"])
def test_the_microphone_is_locked_by_anything_else(panel: Panel, value: str) -> None:
    done = panel.run("--env", panel.settings(f"KIOSK_VOICE=1\nALLOW_MIC={value}\n"))
    assert done.returncode == 0
    assert "microphone locked" in done.stdout
    assert "ha-kiosk-voice" not in panel.units("active") | panel.units("enabled")


def test_uninstall_gives_the_screen_back_and_keeps_the_files(panel: Panel) -> None:
    panel.run("--env", panel.settings("KIOSK_VOICE=1\n"))
    done = panel.run("--uninstall")
    assert done.returncode == 0
    assert panel.units("active") == {STOCK, "ha-kiosk-swap"}
    assert (panel.etc / "kiosk.env").is_file()


def test_purge_removes_every_file_of_the_kiosk(panel: Panel) -> None:
    token = panel.root / "token"
    token.write_text("secret\n")
    panel.run("--env", panel.settings(""), "--token", str(token))
    done = panel.run("--uninstall", "--purge")
    assert done.returncode == 0
    assert panel.units("enabled") == {STOCK}
    left = [
        str(path.relative_to(panel.root))
        for folder in ("etc", "var", "run")
        for path in (panel.root / folder).rglob("*")
        if path.is_file() or "ha-kiosk" in path.name
    ]
    assert left == []


def test_an_uninstall_that_cannot_start_brilliants_ui_says_so(panel: Panel) -> None:
    panel.run("--env", panel.settings(""))
    assert panel.run("--uninstall", fails=f"enable --now {STOCK}").returncode != 0


@pytest.mark.parametrize(
    ("shared", "own", "locked"),
    [
        ("", "", "0 0"),
        ("ALLOW_MIC=1\nALLOW_CAMERA=Yes\n", "ALLOW_MIC=\n", "0 0"),
        ("ALLOW_MIC=locked\n", "", "1 0"),  # not a plain yes: someone wants it locked
        (
            "ALLOW_CAMERA='No'\n",
            "ALLOW_CAMERA=1\n",
            "0 1",
        ),  # one panel cannot open the house's lock
        ("", "ALLOW_MIC=0\nALLOW_MIC=1\n", "1 0"),
    ],
)
def test_the_script_for_a_computer_keeps_every_lock_it_finds(
    tmp_path: Path, shared: str, own: str, locked: str
) -> None:
    script = (ROOT / "scripts" / "install.sh").read_text(encoding="utf-8")
    clean = next(line for line in script.splitlines() if line.startswith("clean()"))
    locks = script[script.index("isdeny() {") : script.index("\n{\n", script.index("isdeny() {"))]
    (tmp_path / "kiosk.env").write_text(shared)
    (tmp_path / "hall.kiosk.env").write_text(own)
    done = subprocess.run(  # noqa: S603
        ["/bin/bash", "-euc", f'{clean}\n{locks}\necho "$MIC_DENY $CAM_DENY"'],
        capture_output=True,
        text=True,
        check=True,
        env={
            "PATH": "/usr/bin:/bin",
            "PRIVATE": str(tmp_path),
            "GROUPENV": "",
            "PANELENV": "hall.kiosk.env",
        },
        cwd=tmp_path,
    )
    assert done.stdout.strip() == locked
