"""kiosk/ha-kiosk-setup driven by its own commands: install, update, roll back, disable, remove.

Plain pytest: the tool's folders are in a temp folder, the bundles are made here, and each release's
install-local.sh is a stand-in that does what the test asks. systemctl is a stand-in that remembers which unit runs.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_overrides import _setup_tool

TOKEN = "abcdefghij.klmnopqrst_uvwxyz-0123456789"
SETTINGS = 'HA_URL="http://good"\nMQTT_PASSWORD="pass#word"\nALLOW_MIC="0"\n'
STOCK, UI = "switch_ui_app", "ha-kiosk.service"

# A release's installer. $MODE (a file next to the bundle) says how the version behaves.
INSTALLER = """#!/bin/sh
here="$(cd "$(dirname "$0")" && pwd)"; v="$(cat "$here/VERSION" 2>/dev/null || echo running)"
echo "$v $*" >> "{root}/ran"
case "$*" in
  *--uninstall*)
    [ -e "{root}/uninstall-fails" ] && exit 1
    case "$*" in *--purge*) rm -rf "{root}/etc" ;; esac
    systemctl enable --now switch_ui_app; exit 0 ;;
esac
mkdir -p "{root}/etc/native"
while [ $# -gt 0 ]; do case "$1" in
  --env) cp "$2" "{root}/etc/kiosk.env" ;;
  --token) cp "$2" "{root}/etc/token" ;;
  --layout) cp "$2" "{root}/etc/native/layout.json" ;;
esac; shift; done
cp "$0" "{root}/etc/install-local.sh"
systemctl disable --now switch_ui_app
[ "$(cat "{root}/mode-$v" 2>/dev/null)" = broken ] && {{ echo "no space left"; exit 1; }}
systemctl enable --now ha-kiosk.service
[ "$(cat "{root}/mode-$v" 2>/dev/null)" = silent ] && exit 0
if grep -q http://good "{root}/etc/kiosk.env"; then ha=connected; else ha=reconnecting; fi
echo "{{\\"time\\": 99999999999, \\"ha\\": \\"$ha\\"}}" > "{root}/heartbeat.json"
"""


def _without_comments(text: str) -> str:
    return "".join(line for line in text.splitlines(keepends=True) if line[0] != "#")


class Panel:
    """The tool, its folders in ``root``, and the units that run (``active``)."""

    def __init__(self, tool: Any, root: Path) -> None:
        self.tool, self.root, self.active = tool, root, {STOCK}
        self.stock_starts = True
        self.hangs: set[str] = set()
        self.said: list[str] = []

    def run_command(self, command: list[str], **options: Any) -> Any:
        """subprocess.run of the tool."""
        if command[0] == "systemctl":
            return types.SimpleNamespace(
                returncode=self.systemctl(command[1:]), stdout="", stderr=""
            )
        if command[0] == "/bin/sh":
            for version in self.hangs:
                if f"/{version}/" in command[1]:
                    self.active.discard(STOCK)  # it hangs after Brilliant's UI was switched off
                    raise subprocess.TimeoutExpired(command, options["timeout"])
            options["env"] = {**os.environ, "PATH": f"{self.root}/bin:{os.environ['PATH']}"}
        done = subprocess.run(command, check=False, **options)  # noqa: S603
        calls = self.root / "systemctl"
        if calls.exists():
            for line in calls.read_text().splitlines():
                self.systemctl(line.split())
            calls.unlink()
        return done

    def systemctl(self, arguments: list[str]) -> int:
        unit = arguments[-1]
        if arguments[0] == "is-active":
            return 0 if unit in self.active else 3
        if arguments[0] == "enable" and (unit != STOCK or self.stock_starts):
            self.active.add(unit)
        elif arguments[0] == "disable":
            self.active.discard(unit)
        return 0

    def bundle(self, version: str, **members: str | None) -> list[str]:
        """The options for a bundle of ``version``; ``members`` are added after its manifest."""
        top = self.root / "make" / version
        shutil.rmtree(top, ignore_errors=True)
        top.mkdir(parents=True)
        files = {
            "VERSION": f"{version}\n",
            "install-local.sh": INSTALLER.format(root=self.root),
            "ha-kiosk-setup": f"# the tool of {version}\n",
        }
        for name, text in files.items():
            (top / name).write_text(text)
        (top / "MANIFEST.sha256").write_text(
            "".join(f"{hashlib.sha256(t.encode()).hexdigest()}  {n}\n" for n, t in files.items())
        )
        path = self.root / f"{version}.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            archive.add(top, arcname=version)
            for name, text in members.items():
                info = tarfile.TarInfo(name)
                if text is None:
                    info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
                    archive.addfile(info)
                else:
                    info.size = len(text.encode())
                    archive.addfile(info, io.BytesIO(text.encode()))
        return self.pointed_at(path)

    def pointed_at(self, path: Path) -> list[str]:
        return ["--bundle", str(path), "--sha256", hashlib.sha256(path.read_bytes()).hexdigest()]

    def file(self, name: str, text: str) -> str:
        (self.root / name).write_text(text)
        return str(self.root / name)

    def install(self, version: str, *options: str) -> int:
        return int(self.tool.main(["install", *self.bundle(version), *options]))

    def installed(self, version: str = "v1") -> None:
        """``version`` with the usual settings and token."""
        options = "--env", self.file("a.env", SETTINGS), "--token", self.file("a.token", TOKEN)
        assert self.install(version, *options) == 0

    def config(self, name: str) -> str | None:
        """A file of the tool's settings, without the comment it starts kiosk.env with."""
        path = Path(self.tool.CFG, name)
        return _without_comments(path.read_text()) if path.exists() else None

    def var(self, name: str) -> str:
        return Path(self.tool.VAR, name).read_text()

    def files(self) -> dict[str, str]:
        """Everything the tool keeps on the panel, but its own log."""
        return {
            str(path.relative_to(self.root)): path.read_text()
            for folder in ("var", "etc", "keep")
            for path in sorted((self.root / folder).rglob("*"))
            if path.is_file() and path.name != "setup.log"
        }


@pytest.fixture
def panel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Panel:
    tool: Any = _setup_tool()
    made = Panel(tool, tmp_path)
    for name in ("var", "etc", "bin"):
        (tmp_path / name).mkdir()
    (tmp_path / "bin/systemctl").write_text(f'#!/bin/sh\necho "$*" >> "{tmp_path}/systemctl"\n')
    (tmp_path / "bin/systemctl").chmod(0o755)
    tool.VAR, tool.ETC, tool.KEEP = (str(tmp_path / name) for name in ("var", "etc", "keep"))
    tool.REL, tool.CFG, tool.LOG = (
        f"{tool.VAR}/releases",
        f"{tool.VAR}/config",
        f"{tool.VAR}/setup.log",
    )
    tool.HEARTBEAT, tool.RESULT = str(tmp_path / "heartbeat.json"), str(tmp_path / "result.json")
    tool.LOCK = str(tmp_path / "lock")
    tool.UNINSTALLER = str(tmp_path / "uninstall.sh")
    tool.DISCOVERY_TOPICS = f"{tool.VAR}/mqtt-discovery-topics"
    clock = [1000.0]
    fake_time = types.SimpleNamespace(
        time=lambda: clock[0],
        sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        strftime=lambda _form: "now ",
    )
    monkeypatch.setattr(tool, "time", fake_time)
    monkeypatch.setattr(
        tool,
        "subprocess",
        types.SimpleNamespace(
            run=made.run_command,
            TimeoutExpired=subprocess.TimeoutExpired,
            DEVNULL=subprocess.DEVNULL,
            PIPE=subprocess.PIPE,
        ),
    )
    monkeypatch.setattr(tool, "mqtt_state", made.said.append)
    monkeypatch.setattr(tool, "job_running", lambda: False)
    monkeypatch.setattr(tool.os, "getuid", lambda: 0)
    return made


# ---------- install ----------
def test_an_install_runs_the_release_with_its_settings(panel: Panel) -> None:
    panel.installed()
    assert panel.active == {UI}
    assert (panel.var("current"), panel.var("state")) == ("v1", "active")
    assert (panel.config("kiosk.env"), panel.config("token")) == (SETTINGS, f"{TOKEN}\n")
    assert _without_comments((panel.root / "etc/kiosk.env").read_text()) == SETTINGS
    assert panel.var("ha-kiosk-setup") == "# the tool of v1\n"  # the copy firmware updates leave


def test_the_settings_and_the_token_are_for_root_only(panel: Panel) -> None:
    """Also when a wider temp file was left behind by a run that was cut off."""
    config = Path(panel.tool.CFG)
    config.mkdir(mode=0o700)
    (config / "token.tmp").write_text("")
    (config / "token.tmp").chmod(0o666)
    panel.installed()
    assert {p.name: p.stat().st_mode & 0o777 for p in config.iterdir()} == {
        "kiosk.env": 0o600,
        "token": 0o600,
    }


def test_an_update_keeps_the_settings_and_one_earlier_version(panel: Panel) -> None:
    panel.installed()
    assert [panel.install(v) for v in ("v2", "v3")] == [0, 0]
    assert (panel.var("current"), panel.var("previous")) == ("v3", "v2")
    assert sorted(os.listdir(panel.tool.REL)) == ["v2", "v3"]
    assert (panel.config("kiosk.env"), panel.config("token")) == (SETTINGS, f"{TOKEN}\n")


def test_a_kiosk_installed_by_hand_is_taken_over_with_its_settings(panel: Panel) -> None:
    (panel.root / "etc/kiosk.env").write_text(SETTINGS)
    (panel.root / "etc/token").write_text(TOKEN)
    assert panel.install("v1") == 0
    assert (panel.config("kiosk.env"), panel.config("token")) == (SETTINGS, f"{TOKEN}\n")


# ---------- what is refused before anything changes ----------
def _wrong_hash(panel: Panel) -> list[str]:
    return [*panel.bundle("v2")[:-1], "0" * 64]


def _wrong_size(panel: Panel) -> list[str]:
    return [*panel.bundle("v2"), "--size", "1"]


def _changed_after_its_manifest(panel: Panel) -> list[str]:
    return panel.bundle("v2", **{"v2/VERSION": "v3\n"})


def _outside(panel: Panel) -> list[str]:
    return panel.bundle("v2", **{"v2/../../escaped": "x"})


def _absolute(panel: Panel) -> list[str]:
    return panel.bundle("v2", **{str(panel.root / "escaped"): "x"})


def _a_link(panel: Panel) -> list[str]:
    return panel.bundle("v2", **{"v2/link": None})


def _two_folders(panel: Panel) -> list[str]:
    return panel.bundle("v2", **{"other/file": "x"})


def _a_path_as_version(panel: Panel) -> list[str]:
    return panel.bundle("v2", **{"v2/VERSION": "../../etc\n"})


@pytest.mark.parametrize(
    "bundle",
    [
        _wrong_hash,
        _wrong_size,
        _changed_after_its_manifest,
        _outside,
        _absolute,
        _a_link,
        _two_folders,
        _a_path_as_version,
    ],
)
def test_a_bundle_that_is_not_what_it_should_be_changes_nothing(panel: Panel, bundle: Any) -> None:
    panel.installed()
    before = panel.files()
    options = bundle(panel)
    assert panel.tool.main(["install", *options]) == 3
    left = {n: t for n, t in panel.files().items() if "/.staging/" not in n}
    assert left == before
    assert not (panel.root / "escaped").exists()
    assert panel.active == {UI}


@pytest.mark.parametrize(
    ("line", "said"),
    [
        ("ALOW_CAMERA=0", "line 1: unknown setting ALOW_CAMERA"),
        ("junk", "line 1: not KEY=value"),
        ("HA_URL=ha.local", "HA_URL must start with http:// or https://"),
        ("MQTT_PORT=0", "MQTT_PORT must be a port number"),
        ("VOICE_PORT=65536", "VOICE_PORT must be a port number"),
        ("CAPTURE_PORT=x", "CAPTURE_PORT must be a port number"),
        ("KIOSK_MQTT=maybe", "KIOSK_MQTT must be 1, 0 or kiosk"),
    ],
)
def test_settings_with_a_slip_are_refused_and_change_nothing(
    panel: Panel, capsys: pytest.CaptureFixture[str], line: str, said: str
) -> None:
    panel.installed()
    before = panel.files()
    capsys.readouterr()
    path = panel.file("b.env", line + "\n")
    assert panel.tool.main(["check-env", path]) == 4
    assert json.loads(capsys.readouterr().out) == {"ok": False, "errors": [said]}
    assert panel.install("v2", "--env", path) == 4
    assert panel.files() == before


@pytest.mark.parametrize(
    "line",
    [
        "INTERCOM_PORT=65535",
        "ALLOW_MIC=Yes",
        "ALLOW_CAMERA=",
        "SECURITY_ACCESS=View",
        "KIOSK_MQTT=kiosk",
    ],
)
def test_settings_at_the_edge_of_what_is_allowed_are_taken(panel: Panel, line: str) -> None:
    assert panel.tool.parse_env(line)[1] == []


def test_something_that_is_not_a_token_is_refused(panel: Panel) -> None:
    assert panel.install("v1", "--token", panel.file("bad", "a token")) == 4
    assert panel.config("token") is None


# ---------- a version that does not come up ----------
def _broken(panel: Panel) -> list[str]:
    panel.file("mode-v2", "broken")
    return []


def _silent(panel: Panel) -> list[str]:
    panel.file("mode-v2", "silent")
    return []


def _hanging(panel: Panel) -> list[str]:
    panel.hangs.add("v2")
    return []


def _not_connected(panel: Panel) -> list[str]:
    return [
        "--env",
        panel.file("b.env", "HA_URL=http://wrong\n"),
        "--token",
        panel.file("b.token", "x" * 30),
        "--layout",
        panel.file("b.json", "{}"),
    ]


FAILURES = [_broken, _silent, _hanging, _not_connected]


@pytest.mark.parametrize("fault", FAILURES)
def test_a_failed_update_goes_back_to_the_version_and_the_settings_before(
    panel: Panel, fault: Any
) -> None:
    panel.installed()
    assert panel.install("v2", *fault(panel)) == 5
    assert panel.active == {UI}
    assert (panel.var("current"), panel.var("state")) == ("v1", "active")
    running = (panel.root / "etc/kiosk.env").read_text()
    assert panel.config("kiosk.env") == _without_comments(running) == SETTINGS
    assert panel.config("token") == (panel.root / "etc/token").read_text() == f"{TOKEN}\n"
    assert panel.config("layout.json") is None


@pytest.mark.parametrize("fault", FAILURES)
def test_a_failed_first_install_gives_the_screen_back(panel: Panel, fault: Any) -> None:
    assert panel.install("v2", *(fault(panel) or ["--env", panel.file("a.env", SETTINGS)])) == 6
    assert panel.active - {UI} == {STOCK}
    assert panel.var("state") == "failed"
    assert panel.said == ["failed"]
    assert panel.config("kiosk.env") is not None  # what was given: `enable` can be tried again


def test_when_the_version_before_fails_too_the_screen_goes_back_to_brilliant(panel: Panel) -> None:
    panel.installed()
    panel.hangs |= {"v1", "v2"}
    (panel.root / "etc/install-local.sh").unlink()  # so the hanging releases are all there is
    assert panel.install("v2") == 6
    assert STOCK in panel.active


def test_a_failed_install_does_not_say_brilliants_screen_is_back_when_it_is_not(
    panel: Panel, capsys: pytest.CaptureFixture[str]
) -> None:
    panel.stock_starts = False
    for _ in range(3):
        assert (
            panel.install("v2", *(_broken(panel) or ["--env", panel.file("a.env", SETTINGS)])) == 1
        )
        assert STOCK not in panel.active
        assert panel.var("state") == "failed"
        said = capsys.readouterr()
        assert "systemctl enable --now switch_ui_app" in said.out + said.err
        assert "UI restored" not in said.out + said.err


# ---------- the other commands ----------
def test_disable_gives_the_screen_back_and_enable_takes_it_again(panel: Panel) -> None:
    panel.installed()
    assert panel.tool.main(["disable"]) == 0
    assert STOCK in panel.active
    assert (panel.said, panel.var("state")) == (["disabled"], "disabled")
    ran = (panel.root / "ran").read_text()
    assert panel.tool.main(["reapply"]) == 0  # after a firmware update: it stays off
    assert (panel.root / "ran").read_text() == ran
    assert panel.tool.main(["enable"]) == 0
    assert (panel.active, panel.var("state")) == ({UI}, "active")


def test_rollback_changes_places_with_the_version_before(panel: Panel) -> None:
    panel.installed()
    assert panel.tool.main(["rollback"]) == 1  # there is none yet
    panel.install("v2")
    assert panel.tool.main(["rollback"]) == 0
    assert (panel.var("current"), panel.var("previous")) == ("v1", "v2")


@pytest.mark.parametrize("command", ["reapply", "enable", "disable", "rollback"])
def test_a_command_for_an_installed_kiosk_says_when_there_is_none(
    panel: Panel, command: str
) -> None:
    assert panel.tool.main([command]) == 7
    assert panel.active == {STOCK}


def test_a_second_command_at_the_same_time_is_turned_away(panel: Panel) -> None:
    import fcntl

    with open(panel.tool.LOCK, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert panel.install("v1") == 8
    assert panel.files() == {}


# ---------- removing it ----------
def _photos_and_choices(panel: Panel) -> None:
    (panel.root / "etc/photos").mkdir()
    (panel.root / "etc/photos/a.jpg").write_text("photo")
    Path(panel.tool.VAR, "overrides.env").write_text('SCREENSAVER="1"\n')


def test_uninstall_keeps_photos_and_choices_for_a_later_install(panel: Panel) -> None:
    panel.installed()
    _photos_and_choices(panel)
    assert panel.tool.main(["uninstall"]) == 0
    kept = {"photos/a.jpg": "photo", "overrides.env": 'SCREENSAVER="1"\n'}
    assert panel.files() == {f"keep/{name}": text for name, text in kept.items()}
    assert STOCK in panel.active
    assert panel.said == ["not_installed"]
    panel.installed("v2")
    assert panel.files()["etc/photos/a.jpg"] == "photo"
    assert panel.var("overrides.env") == 'SCREENSAVER="1"\n'
    assert not Path(panel.tool.KEEP).exists()


def test_purge_leaves_nothing(panel: Panel) -> None:
    panel.installed()
    _photos_and_choices(panel)
    assert panel.tool.main(["purge"]) == 0
    assert panel.files() == {}
    assert STOCK in panel.active


def test_an_uninstall_whose_script_fails_still_gives_the_screen_back(panel: Panel) -> None:
    panel.installed()
    panel.file("uninstall-fails", "")
    assert panel.tool.main(["uninstall"]) == 0
    assert STOCK in panel.active
    assert panel.files() == {}


def test_an_uninstall_that_leaves_no_screen_is_an_error_and_can_be_tried_again(
    panel: Panel,
) -> None:
    panel.installed()
    panel.file("uninstall-fails", "")
    panel.stock_starts = False
    assert panel.tool.main(["uninstall"]) == 1
    assert (
        "systemctl enable --now switch_ui_app"
        in json.loads((panel.root / "result.json").read_text())["message"]
    )
    assert panel.var("ha-kiosk-setup") == "# the tool of v1\n"
    panel.stock_starts = True
    assert panel.tool.main(["uninstall"]) == 0


# ---------- what it says about itself ----------
def test_status_and_diagnostics_hold_no_secret(
    panel: Panel, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    panel.installed()
    panel.tool.log(f"a line with pass#word and {TOKEN}")
    journal = types.SimpleNamespace(returncode=0, stdout=f"from pass#word: {TOKEN}\n", stderr="")
    run = panel.tool.subprocess.run
    monkeypatch.setattr(
        panel.tool.subprocess,
        "run",
        lambda c, **o: journal if c[0] == "journalctl" else run(c, **o),
    )
    capsys.readouterr()
    assert panel.tool.main(["status"]) == panel.tool.main(["diagnostics"]) == 0
    out = capsys.readouterr().out
    assert '"v1"' in out
    assert "a line with" in out
    assert "from **redacted**: **redacted**" in out
    assert "pass#word" not in out
    assert TOKEN not in out
