"""The SSH guard, installed and run with ``sh`` on a stand-in panel: a folder with its files."""

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from pybrilliantkiosk import Panel
from pybrilliantkiosk.sshguard import GUARD_SH, SERVICE_UNIT, TIMER_UNIT
from test_panel import Net, add_program, on_panel, out

REPO_COPY = Path(__file__).resolve().parents[3] / "ssh-guard"
KEY = "ssh-ed25519 AAAAkey you@host"
SECOND = "ssh-ed25519 AAAAsecond"
ADMIN = "ssh-rsa AAAAold"  # an administrator's own key; without a comment nothing may follow it


def code_of(text: str) -> list[str]:
    """The lines that do something: no comments, blank lines or link to the documentation."""
    lines = [line.strip() for line in text.splitlines()]
    return [line for line in lines if line and not line.startswith(("#", "Documentation="))]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """The files of a panel that has just had a firmware update: SSH is off again."""
    for folder in (
        "etc/ssh",
        "etc/systemd/system",
        "home/root",
        "usr/lib/systemd/system",
        "usr/sbin",
        "var/lib/ha-ssh-guard",
    ):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "etc/passwd").write_text(
        f"x:x:1:1::/x:/bin/sh\nroot:x:0:0::{tmp_path}/home/root:\n"
    )
    (tmp_path / "etc/ssh/sshd_config").write_text("#PermitRootLogin yes\n")
    (tmp_path / "usr/lib/systemd/system/sshd.socket").write_text("")
    (tmp_path / "usr/sbin/sshd").write_text("")
    (tmp_path / "usr/sbin/sshd").chmod(0o755)
    add_program(tmp_path, "systemctl", f'echo "$*" >> {tmp_path}/systemctl.log')
    add_program(tmp_path, "logger", "")
    add_program(tmp_path, "pgrep", "exit 1")
    return tmp_path


def sh(root: Path, command: str, stdin: str | bytes = b"") -> Any:
    """Run a command on the stand-in panel."""
    return subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", on_panel(root, command)],
        input=stdin.encode() if isinstance(stdin, str) else stdin,
        capture_output=True,
        cwd=root,
        env={"PATH": f"{root}/bin:{os.environ['PATH']}"},
        check=False,
        timeout=20,
    )


def root_keys(root: Path) -> str:
    return (root / "home/root/.ssh/authorized_keys").read_text()


@pytest.mark.parametrize(
    ("before", "given", "after"),
    [
        (None, f"{KEY}\n", [KEY]),
        (None, KEY, [KEY]),  # the last line need not be ended
        (None, f"# mine\n\n{KEY}\n{SECOND}", [KEY, SECOND]),
        (f"{ADMIN}\n", KEY, [ADMIN, KEY]),
        (ADMIN, KEY, [ADMIN, KEY]),  # nor the last line of the file it is added to
        (f"{KEY}\n{ADMIN}", KEY, [KEY, ADMIN]),
    ],
)
def test_the_guard_adds_the_missing_keys_once_and_keeps_the_others(
    root: Path, before: str | None, given: str, after: list[str]
):
    if before is not None:
        (root / "home/root/.ssh").mkdir()
        (root / "home/root/.ssh/authorized_keys").write_text(before)
    (root / "var/lib/ha-ssh-guard/authorized_keys").write_text(given)
    assert sh(root, GUARD_SH).returncode == 0
    first = root_keys(root)
    assert first.splitlines() == after
    assert (root / "home/root/.ssh/authorized_keys").stat().st_mode & 0o777 == 0o600
    sh(root, GUARD_SH)
    assert root_keys(root) == first  # it runs every 30 minutes


def test_the_guard_turns_ssh_on_again_after_an_update_reset_it(root: Path):
    config = root / "etc/ssh/sshd_config"
    for _ in range(2):
        assert sh(root, GUARD_SH).returncode == 0
        lines = [line for line in config.read_text().splitlines() if "PermitRootLogin" in line]
        assert lines == ["#PermitRootLogin yes", "PermitRootLogin prohibit-password"]
    enabled = root / "etc/systemd/system/sockets.target.wants/sshd.socket"
    assert enabled.readlink() == root / "usr/lib/systemd/system/sshd.socket"
    assert "start sshd.socket" in (root / "systemctl.log").read_text()
    config.write_text("PermitRootLogin no\n")
    sh(root, GUARD_SH)
    assert config.read_text() == "PermitRootLogin no\n"  # an administrator's choice stays


def panel_in(root: Path, net: Net) -> Panel:
    def handler(command: str, stdin: bytes | None) -> Any:
        done = sh(root, command, on_panel(root, (stdin or b"").decode()))
        return out(done.stdout, done.returncode, done.stderr)

    net.conn.handler = handler
    return Panel("h")


async def test_install_ssh_guard_puts_every_file_in_its_place_and_runs_the_guard(
    root: Path, net: Net
):
    await panel_in(root, net).install_ssh_guard(KEY)  # as pasted: no newline at the end
    guard = root / "var/lib/ha-ssh-guard"
    units = root / "etc/systemd/system"
    assert root_keys(root) == f"{KEY}\n"
    assert (guard / "authorized_keys").read_text() == f"{KEY}\n"
    assert (guard / "ha-ssh-guard.sh").read_text() == on_panel(root, GUARD_SH)
    assert (units / "ha-ssh-guard.service").read_text() == on_panel(root, SERVICE_UNIT)
    assert (units / "ha-ssh-guard.timer").read_text() == TIMER_UNIT
    modes = [p.stat().st_mode & 0o777 for p in (guard, *sorted(guard.iterdir()))]
    assert modes == [0o700, 0o600, 0o700]
    assert (root / "systemctl.log").read_text().splitlines()[:2] == [
        "daemon-reload",
        "enable --now ha-ssh-guard.service ha-ssh-guard.timer",
    ]


async def test_install_ssh_guard_without_a_key_leaves_the_keys_alone(root: Path, net: Net):
    await panel_in(root, net).install_ssh_guard()
    assert not (root / "var/lib/ha-ssh-guard/authorized_keys").exists()
    assert not (root / "home/root/.ssh").exists()


async def test_the_fallback_server_starts_only_when_openssh_is_gone(root: Path, net: Net):
    dropbear = f'#!/bin/sh\necho "$*" >> {root}/dropbear.log\n'
    await panel_in(root, net).install_ssh_guard(dropbear=dropbear.encode())
    assert not (root / "dropbear.log").exists()
    (root / "usr/sbin/sshd").unlink()
    sh(root, "/var/lib/ha-ssh-guard/ha-ssh-guard.sh")
    assert (root / "dropbear.log").read_text().startswith("-p 2222 ")


async def test_remove_ssh_guard_deletes_the_guard_but_not_the_access(root: Path, net: Net):
    panel = panel_in(root, net)
    await panel.install_ssh_guard(KEY)
    await panel.remove_ssh_guard()
    assert not (root / "var/lib/ha-ssh-guard").exists()
    assert not (root / "etc/systemd/system/ha-ssh-guard.service").exists()
    assert not (root / "etc/systemd/system/ha-ssh-guard.timer").exists()
    assert root_keys(root) == f"{KEY}\n"
    log = (root / "systemctl.log").read_text()
    assert log.endswith("disable --now ha-ssh-guard.timer ha-ssh-guard.service\ndaemon-reload\n")


@pytest.mark.skipif(not REPO_COPY.is_dir(), reason="ssh-guard/ is not in this checkout")
@pytest.mark.parametrize(
    ("name", "ours"),
    [
        ("ha-ssh-guard.sh", GUARD_SH),
        ("ha-ssh-guard.service", SERVICE_UNIT),
        ("ha-ssh-guard.timer", TIMER_UNIT),
    ],
    ids=["script", "service", "timer"],
)
def test_both_copies_of_the_guard_do_the_same(name: str, ours: str):
    """``scripts/install-ssh-guard.sh`` installs the files of ``ssh-guard/``, not the library's."""
    assert code_of(ours) == code_of((REPO_COPY / name).read_text(encoding="utf-8"))
