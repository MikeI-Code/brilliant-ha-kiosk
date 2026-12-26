import contextlib
import gzip
import hashlib
import io
import json
import os
import subprocess
import tarfile
import zlib
from pathlib import Path
from typing import Any

import asyncssh
import pytest

from pybrilliantkiosk import (
    ActivationRolledBack,
    CannotConnect,
    ChecksumMismatch,
    InvalidArgument,
    NotInstalled,
    Panel,
    PanelError,
    ReleaseError,
    SettingsRejected,
    SetupBusy,
    SetupError,
    StockUIRestored,
    UnsupportedPanel,
    VerificationFailed,
    kiosk_env_from_bundle,
)
from pybrilliantkiosk.panel import INSTALL_PREFIX, diagnostics_script
from pybrilliantkiosk.setup import error_for_exit, parse_json_object, parse_status
from test_panel import SETUP_TOOL, FakeSFTP, Net, load_setup_tool, out, run_sh_c

BUNDLE = b"tarball"
SHA = hashlib.sha256(BUNDLE).hexdigest()
WORKDIR = f"{INSTALL_PREFIX}.AbC123xYz"

STATUS = {
    "state": "active",
    "version": "v1.4.0",
    "previous": "v1.3.0",
    "services": {"ha-kiosk": {"active": True}, "ha-kiosk-voice": {"active": False}, "x": 1},
    "mqtt": {"mode": "kiosk", "base": "brilliant_kiosk"},
    "ui": {"heartbeat_age_s": 3.5, "home_assistant": True},
    "firmware": "1.2",
    "secrets_present": ["/etc/ha-kiosk/token"],
    "last_result": {"command": "install", "exit": 0},
}


def test_secret_paths_equal_the_setup_tools_list():
    """SECRET_PATHS is the library's copy of ``secrets_present()`` in this repository's tool."""
    import ast

    from pybrilliantkiosk.setup import SECRET_PATHS

    tool = Path(__file__).resolve().parents[3] / "kiosk" / "ha-kiosk-setup"
    if not tool.is_file():
        pytest.skip("kiosk/ha-kiosk-setup is not next to the library (running from an sdist)")
    tree = ast.parse(tool.read_text(encoding="utf-8"))
    function = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "secrets_present"
    )
    paths = next(n.value for n in ast.walk(function) if isinstance(n, ast.Assign))
    assert isinstance(paths, ast.List)
    names = {"ETC": "/etc/ha-kiosk", "VAR": "/var/lib/ha-kiosk", "CFG": "/var/lib/ha-kiosk/config"}
    listed = tuple(ast.unparse(path)[2:-1].format(**names) for path in paths.elts)  # f'{ETC}/token'
    assert listed == SECRET_PATHS
    assert "/var/lib/ha-kiosk/capture-live-secret" in SECRET_PATHS


def test_parse_status_full_and_minimal():
    status = parse_status(STATUS)
    assert status.state == "active"
    assert status.installed
    assert status.services == {"ha-kiosk": True, "ha-kiosk-voice": False}
    assert status.mqtt_mode == "kiosk"
    assert status.heartbeat_age_s == 3.5
    assert status.ha_connected is True
    assert status.secrets_present == ("/etc/ha-kiosk/token",)
    assert status.last_result == {"command": "install", "exit": 0}
    bare = parse_status({})
    assert bare.state == "not_installed"
    assert not bare.installed
    assert bare.services == {}
    assert bare.heartbeat_age_s is None
    assert bare.ha_connected is None
    assert bare.secrets_present == ()
    odd = parse_status({"state": "failed", "services": "x", "mqtt": 1, "ui": 2, "last_result": 3})
    assert odd.state == "failed"
    assert odd.mqtt_mode is None


def test_parse_json_object_skips_log_lines():
    text = 'ha-kiosk: doing things {not json\n{"a": 1}\n[1]\n{"b": {"c": 2}}\n'
    assert parse_json_object(text) == {"b": {"c": 2}}
    assert parse_json_object("no json here") == {}
    assert parse_json_object("[1, 2]") == {}


@pytest.mark.parametrize(
    ("code", "cls"),
    [
        (3, VerificationFailed),
        (4, SettingsRejected),
        (5, ActivationRolledBack),
        (6, StockUIRestored),
        (7, NotInstalled),
        (8, SetupBusy),
        (1, SetupError),
        (2, SetupError),
    ],
)
def test_error_for_exit(code: int, cls: type[SetupError]):
    err = error_for_exit(code, json.dumps({"error": "bad thing", "exit": code}))
    assert type(err) is cls
    assert err.code == code
    assert "bad thing" in str(err)


def test_error_for_exit_messages():
    from_last = error_for_exit(5, json.dumps({"last_result": {"message": "rolled back"}}))
    assert "rolled back" in str(from_last)
    assert "status 9" in str(error_for_exit(9, ""))
    assert SetupError("x").code == 1


async def test_setup_status_runs_tool_or_reports_not_installed(net: Net):
    net.conn.handler = lambda c, i: out(json.dumps(STATUS))
    status = await Panel("h").setup_status()
    assert status.version == "v1.4.0"
    cmd = net.conn.calls[0][0]
    assert "/data/switch-embedded/env/bin/python /var/lib/ha-kiosk/ha-kiosk-setup status" in cmd
    assert "not_installed" in cmd


async def test_setup_status_error(net: Net):
    net.conn.handler = lambda c, i: out('{"error": "no", "exit": 7}', 7)
    with pytest.raises(NotInstalled):
        await Panel("h").setup_status()
    net.conn.handler = lambda c, i: out("", None)
    with pytest.raises(SetupError):
        await Panel("h").setup_status()


async def test_setup_diagnostics(net: Net):
    net.conn.handler = lambda c, i: out(json.dumps({"state": "active", "logs": ["a"]}))
    assert (await Panel("h").setup_diagnostics())["logs"] == ["a"]
    command = net.conn.calls[0][0]
    assert "/var/lib/ha-kiosk/ha-kiosk-setup;" in command
    assert "/var/lib/ha-kiosk/diagnostics/ha-kiosk-setup;" in command
    net.conn.handler = lambda c, i: out("{}", 1)
    with pytest.raises(SetupError):
        await Panel("h").setup_diagnostics()


def test_setup_diagnostics_picks_the_newer_tool(tmp_path, monkeypatch):
    """The real shell line, against files: installed, failed update, failed first install, bare."""
    installed, saved = tmp_path / "installed", tmp_path / "saved"
    monkeypatch.setattr("pybrilliantkiosk.panel.SETUP_PATH", str(installed))
    monkeypatch.setattr("pybrilliantkiosk.panel.SAVED_SETUP_PATH", str(saved))
    monkeypatch.setattr("pybrilliantkiosk.panel.SETUP_PYTHON", "cat")
    script = diagnostics_script().replace('" diagnostics;', '";')

    def run() -> str:
        return subprocess.run(  # noqa: S603
            ["/bin/sh", "-c", script], capture_output=True, text=True, check=True
        ).stdout

    assert json.loads(run()) == {"state": "not_installed"}
    saved.write_text("saved")
    assert run() == "saved"
    installed.write_text("installed")
    os.utime(saved, (1000, 1000))
    assert run() == "installed"
    os.utime(installed, (500, 500))
    assert run() == "saved"


async def test_check_env(net: Net):
    net.conn.handler = lambda c, i: out('{"ok": false, "errors": ["line 1: bad"]}', 4)
    assert await Panel("h").check_env("X=1\n") == ("line 1: bad",)
    assert net.conn.calls[0][1] == b"X=1\n"  # text goes out as UTF-8 bytes
    net.conn.handler = lambda c, i: out('{"ok": true, "errors": []}')
    assert await Panel("h").check_env("A=1\n") == ()
    net.conn.handler = lambda c, i: out('{"ok": true}')
    assert await Panel("h").check_env("A=1\n") == ()
    net.conn.handler = lambda c, i: out("", 2)
    with pytest.raises(SetupError):
        await Panel("h").check_env("A=1\n")


async def test_setup_command_detaches_and_waits(net: Net):
    cmds: list[str] = []
    waits = iter([9, 9, 0])

    def handler(cmd: str, stdin: Any) -> Any:
        cmds.append(cmd)
        if "wait" in cmd:
            code = next(waits)
            return out(json.dumps(STATUS), code)
        if "--detach" in cmd:
            return out('{"state": "in_progress"}')
        return out('{"state": "active"}')  # the idle probe

    net.conn.handler = handler
    status = await Panel("h").setup_command("rollback")
    assert status.state == "active"
    assert cmds[0].endswith("ha-kiosk-setup status") or " status;" in cmds[0]  # idle check first
    assert cmds[1].endswith("ha-kiosk-setup rollback --detach")
    assert [c.endswith("wait --timeout 100") for c in cmds[2:]] == [True] * 3


async def test_setup_command_errors(net: Net):
    with pytest.raises(InvalidArgument):
        await Panel("h").setup_command("rm -rf")
    net.conn.handler = lambda c, i: out('{"error": "busy", "exit": 8}', 8)
    with pytest.raises(SetupBusy):  # the idle probe itself reports busy
        await Panel("h").setup_command("reapply")

    def busy_on_start(cmd: str, stdin: Any) -> Any:
        return out('{"error": "busy", "exit": 8}', 8) if "--detach" in cmd else out()

    net.conn.handler = busy_on_start  # a job began between the idle probe and the start
    with pytest.raises(SetupBusy, match="busy"):
        await Panel("h").setup_command("reapply")

    def failing_wait(cmd: str, stdin: Any) -> Any:
        if "wait" in cmd:
            return out(json.dumps({"last_result": {"message": "rolled back"}}), 5)
        return out()

    net.conn.handler = failing_wait
    with pytest.raises(ActivationRolledBack, match="rolled back"):
        await Panel("h").setup_command("enable")


async def test_setup_command_never_finishes(net: Net, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("pybrilliantkiosk.panel.WAIT_ROUNDS", 2)
    net.conn.handler = lambda c, i: out("{}", 9 if "wait" in c else 0)
    with pytest.raises(SetupError, match="still running") as err:
        await Panel("h").setup_command("enable")
    assert err.value.code == 9


def install_handler(
    remote_sha: str = SHA, start: int = 0, wait: int = 0, calls: list[str] | None = None
) -> Any:
    def handler(cmd: str, stdin: Any) -> Any:
        if calls is not None:
            calls.append(cmd)
        if cmd.startswith("d=$(mktemp -d"):
            return out(f"{WORKDIR}\n")
        if cmd.startswith("sha256sum"):
            return out(f"{remote_sha}  {WORKDIR}/bundle.tar.gz\n")
        if "ha-kiosk-setup install" in cmd:
            return out('{"state": "in_progress"}' if start == 0 else '{"error": "x"}', start)
        if "ha-kiosk-setup wait" in cmd:
            return out(json.dumps(STATUS), wait)
        return out()

    return handler


async def test_install_via_setup_tool(net: Net):
    cmds: list[str] = []
    net.conn.handler = install_handler(calls=cmds)
    status = await Panel("h").install(BUNDLE, SHA.upper())
    assert status.version == "v1.4.0"
    assert net.conn.sftp.sink == [BUNDLE]
    assert net.conn.sftp.paths == [f"{WORKDIR}/bundle.tar.gz"]
    mktemp = next(c for c in cmds if "mktemp" in c)
    assert mktemp == f'd=$(mktemp -d {INSTALL_PREFIX}.XXXXXXXX) && chmod 700 "$d" && echo "$d"'
    start = next(c for c in cmds if "ha-kiosk-setup install" in c)
    assert f"--bundle {WORKDIR}/bundle.tar.gz --sha256 {SHA} --size {len(BUNDLE)} --detach" in start
    assert "--env" not in start
    assert "--token" not in start
    assert f"{WORKDIR}/ha-kiosk-setup install" in start
    assert cmds[-1] == f"rm -rf {WORKDIR}"


async def test_install_asks_the_panel_whether_the_bundle_runs_on_it(net: Net):
    cmds: list[str] = []
    net.conn.handler = install_handler(calls=cmds)
    await Panel("h").install(BUNDLE, SHA)
    probe = next(c for c in cmds if "uname -m" in c)
    # An i.MX6 (armv7l) takes any bundle; another panel needs one with the hardware launcher.
    assert probe == (
        f'cd {WORKDIR} && case "$(uname -m)" in armv7*) ;; *) tar -tzf bundle.tar.gz'
        " | grep -qE '^[^/]+/ha-kiosk/ha-kiosk-ui\\.sh$' || echo unsupported ;; esac"
    )
    assert cmds.index(probe) < next(n for n, c in enumerate(cmds) if "ha-kiosk-setup install" in c)


async def test_the_tool_is_taken_from_the_top_folder_of_the_bundle(net: Net, tmp_path: Any):
    """The unpack command as a shell runs it: the job is started with the file it leaves."""
    cmds: list[str] = []
    net.conn.handler = install_handler(calls=cmds)
    await Panel("h").install(BUNDLE, SHA)
    members = {
        "rel/ha-kiosk/ha-kiosk-setup": b"nested",
        "rel/ha-kiosk-setup.bak": b"other",
        "rel/ha-kiosk-setup": b"the tool",
    }
    (tmp_path / "bundle.tar.gz").write_bytes(make_bundle(members))
    unpack = next(c for c in cmds if "tar -xzOf" in c)
    run_sh_c(unpack.replace(WORKDIR, str(tmp_path)), tmp_path)
    start = next(c for c in cmds if "ha-kiosk-setup install" in c)
    tool = start.split()[1].removeprefix(f"{WORKDIR}/")
    assert (tmp_path / tool).read_bytes() == b"the tool"


async def test_a_wait_and_an_upload_get_more_time_than_an_ordinary_command(net: Net):
    from pybrilliantkiosk.panel import WAIT_TIMEOUT

    net.conn.sftp = FakeSFTP([], asyncssh.SFTPFailure("no sftp"))  # uploads through ``cat``
    net.conn.handler = install_handler()
    panel = Panel("h", timeout=30)
    await panel.install(BUNDLE, SHA)
    await panel.setup_command("reapply")
    limits = [(c, t) for (c, _), t in zip(net.conn.calls, net.conn.limits, strict=True)]
    waits = [t for c, t in limits if f"wait --timeout {WAIT_TIMEOUT}" in c]
    assert len(waits) == 2
    assert all(t > WAIT_TIMEOUT for t in waits)  # the tool answers after WAIT_TIMEOUT at the latest
    assert [t for c, t in limits if c.startswith("cat > ")] == [300]
    assert next(t for c, t in limits if "ha-kiosk-setup install" in c) == 30


def _probe_answer(probe: str, folder: Path, machine: str, files: list[str]) -> str:
    """What the probe prints when a shell runs it in ``folder`` on a ``machine`` panel, against a
    bundle with these files."""
    with tarfile.open(folder / "bundle.tar.gz", "w:gz") as tar:
        for name in files:
            tar.addfile(tarfile.TarInfo(f"brilliant-ha-kiosk-v9.9.9/{name}"), io.BytesIO())
    uname = folder / "bin" / "uname"
    uname.parent.mkdir()
    uname.write_text(f"#!/bin/sh\necho {machine}\n")
    uname.chmod(0o755)
    done = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", probe.replace(WORKDIR, str(folder))],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": f"{uname.parent}:/usr/bin:/bin"},
    )
    return done.stdout.strip()


OLD_BUNDLE = ["install-local.sh", "ha-kiosk-setup", "ha-kiosk/ha-kiosk-display.sh"]


@pytest.mark.parametrize(
    ("machine", "files", "answer"),
    [
        ("aarch64", [*OLD_BUNDLE, "ha-kiosk/ha-kiosk-ui.sh"], ""),  # an i350 and its launcher
        ("aarch64", OLD_BUNDLE, "unsupported"),  # v1.7.3 on an i350
        ("aarch64", [*OLD_BUNDLE, "ha-kiosk-ui.sh", "ha-kiosk/ha-kiosk-uixsh"], "unsupported"),
        ("armv7l", OLD_BUNDLE, ""),  # an i.MX6 takes any bundle
        ("armv7l", [*OLD_BUNDLE, "ha-kiosk/ha-kiosk-ui.sh"], ""),
    ],
)
async def test_the_probe_refuses_only_an_old_bundle_off_the_imx6(
    net: Net, tmp_path: Path, machine: str, files: list[str], answer: str
):
    """The probe as a shell runs it: the text of the command alone does not show what it does."""
    cmds: list[str] = []
    net.conn.handler = install_handler(calls=cmds)
    await Panel("h").install(BUNDLE, SHA)
    probe = next(c for c in cmds if "uname -m" in c)
    assert _probe_answer(probe, tmp_path, machine, files) == answer


async def test_install_refuses_an_imx6_only_bundle_on_another_panel(net: Net):
    """v1.7.3 on an i350: its drop-in stopped message_bus (226/NAMESPACE) until the rollback."""
    cmds: list[str] = []
    base = install_handler(calls=cmds)
    net.conn.handler = lambda c, i: out("unsupported\n") if "uname -m" in c else base(c, i)
    with pytest.raises(UnsupportedPanel, match="needs a newer one"):
        await Panel("h").install(BUNDLE, SHA)
    assert not any("ha-kiosk-setup install" in c for c in cmds)  # nothing was started
    assert cmds[-1] == f"rm -rf {WORKDIR}"


async def test_install_passes_env_and_token_by_file(net: Net):
    cmds: list[str] = []
    stdins: list[Any] = []
    base = install_handler(calls=cmds)

    def handler(cmd: str, stdin: Any) -> Any:
        if stdin is not None and cmd.startswith("umask 077"):
            stdins.append((cmd, stdin))
        return base(cmd, stdin)

    net.conn.handler = handler
    await Panel("h").install(BUNDLE, SHA, env="HA_URL=http://x\n", token="s3cr3t-value")
    start = next(c for c in cmds if "ha-kiosk-setup install" in c)
    assert f"--env {WORKDIR}/env --token {WORKDIR}/token" in start
    assert stdins == [
        (f"umask 077; cat > {WORKDIR}/env", b"HA_URL=http://x\n"),
        (f"umask 077; cat > {WORKDIR}/token", b"s3cr3t-value"),
    ]
    assert "s3cr3t-value" not in start


@pytest.mark.parametrize(
    "error",
    [asyncssh.SFTPFailure("no sftp"), asyncssh.ChannelOpenError(1, "no subsystem")],
)
async def test_install_falls_back_to_cat(net: Net, error: BaseException):
    net.conn.sftp = FakeSFTP([], error)
    cat_inputs: list[Any] = []
    base = install_handler()

    def handler(cmd: str, stdin: Any) -> Any:
        if cmd.startswith("cat > "):
            cat_inputs.append((cmd, stdin))
            return out()
        return base(cmd, stdin)

    net.conn.handler = handler
    await Panel("h").install(BUNDLE, SHA)
    assert cat_inputs == [(f"cat > {WORKDIR}/bundle.tar.gz", BUNDLE)]


async def test_install_upload_connection_error(net: Net):
    net.conn.sftp = FakeSFTP([], OSError("reset"))
    net.conn.handler = install_handler()
    with pytest.raises(CannotConnect, match="upload"):
        await Panel("h").install(BUNDLE, SHA)


async def test_install_rejects_bad_checksums(net: Net):
    panel = Panel("h")
    with pytest.raises(InvalidArgument):
        await panel.install(BUNDLE, "xyz")
    with pytest.raises(ChecksumMismatch):
        await panel.install(BUNDLE, "0" * 64)
    assert net.connects == 0

    cmds: list[str] = []
    net.conn.handler = install_handler(remote_sha="f" * 64, calls=cmds)
    with pytest.raises(ChecksumMismatch, match="panel"):
        await panel.install(BUNDLE, SHA)
    assert cmds[-1] == f"rm -rf {WORKDIR}"
    assert not any("ha-kiosk-setup install" in c for c in cmds)

    def no_sha(cmd: str, stdin: Any) -> Any:
        if cmd.startswith("d=$(mktemp"):
            return out(f"{WORKDIR}\n")
        return out("") if cmd.startswith("sha256sum") else out()

    net.conn.handler = no_sha
    with pytest.raises(ChecksumMismatch):
        await panel.install(BUNDLE, SHA)


async def test_install_maps_tool_exit_codes(net: Net):
    net.conn.handler = install_handler(start=3)
    with pytest.raises(VerificationFailed):
        await Panel("h").install(BUNDLE, SHA)
    net.conn.handler = install_handler(wait=6)
    with pytest.raises(StockUIRestored):
        await Panel("h").install(BUNDLE, SHA)


async def test_install_cleanup_failure_is_swallowed(net: Net):
    base = install_handler(remote_sha="e" * 64)

    def handler(cmd: str, stdin: Any) -> Any:
        if cmd == f"rm -rf {WORKDIR}":
            return out("", 1, "nope")
        return base(cmd, stdin)

    net.conn.handler = handler
    with pytest.raises(ChecksumMismatch):
        await Panel("h").install(BUNDLE, SHA)


# -- bundle.py ---------------------------------------------------------------------------


def make_bundle(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


EXAMPLE = b"""# comment
KIOSK_MODE=native
HA_URL=http://192.168.1.10:8123/x
DAY_LEVEL=15
GESTURE_2_TAP=load.toggle
WEATHER_FX=sky
KIOSK_MQTT=1
"""
#: What the ha-kiosk-setup of a bundle looks like to the parser: a ``KEYS`` set of words.
SETUP = b"""#!/data/switch-embedded/env/bin/python
KEYS = set(\"\"\"
KIOSK_MODE HA_URL DAY_LEVEL KIOSK_MQTT MQTT_HOST WEATHER_FX NEW_SETTING
\"\"\".split())
"""


def test_kiosk_env_from_bundle():
    bundle = make_bundle(
        {"rel/kiosk.env.example": EXAMPLE, "rel/ha-kiosk-setup": SETUP, "rel/other": b"x"}
    )
    text = kiosk_env_from_bundle(bundle, {"HA_URL": "http://ha:8123", "MQTT_HOST": "broker"})
    lines = text.splitlines()
    # Rendered like ha-kiosk-setup's render_env: the panel sources this file as root.
    assert 'HA_URL="http://ha:8123"' in lines
    assert 'MQTT_HOST="broker"' in lines
    assert 'KIOSK_MODE="native"' in lines
    assert 'GESTURE_2_TAP="load.toggle"' in lines
    assert 'KIOSK_MQTT="1"' in lines
    assert not any("=" in line and not line.split("=", 1)[1].startswith('"') for line in lines)
    assert text.endswith("\n")


def test_a_setting_only_the_bundles_tool_knows_is_kept():
    """WEATHER_FX was missing from the library's list and silently dropped: the first install
    from Home Assistant then ran with the heavy default. The bundle's own tool decides."""
    from pybrilliantkiosk.env import KNOWN_KEYS

    assert "NEW_SETTING" not in KNOWN_KEYS
    example = b"WEATHER_FX=sky\nNEW_SETTING=on\n"
    bundle = make_bundle({"rel/kiosk.env.example": example, "rel/ha-kiosk-setup": SETUP})
    lines = kiosk_env_from_bundle(bundle, {"NEW_SETTING": "off"}).splitlines()
    assert lines == ['WEATHER_FX="sky"', 'NEW_SETTING="off"']


def test_a_setting_the_bundles_tool_does_not_know_is_refused_by_name():
    tool = b'KEYS = set("KIOSK_MODE".split())\n'
    bundle = make_bundle(
        {"rel/kiosk.env.example": b"KIOSK_MODE=native\nBAD_KEY=1\n", "rel/ha-kiosk-setup": tool}
    )
    with pytest.raises(InvalidArgument, match="BAD_KEY"):
        kiosk_env_from_bundle(bundle, {})
    ok = make_bundle({"rel/kiosk.env.example": b"KIOSK_MODE=native\n", "rel/ha-kiosk-setup": tool})
    with pytest.raises(InvalidArgument, match="WEATHER_FX"):
        kiosk_env_from_bundle(ok, {"WEATHER_FX": "sky"})  # an override is checked the same way


@pytest.mark.parametrize("value", ["$(rm)", "x" * 1025])
def test_a_value_the_bundles_tool_would_refuse_is_refused_by_name(value: str):
    example = f"KIOSK_MODE={value}\n".encode()
    bundle = make_bundle({"rel/kiosk.env.example": example, "rel/ha-kiosk-setup": SETUP})
    with pytest.raises(InvalidArgument, match="KIOSK_MODE"):
        kiosk_env_from_bundle(bundle, {})


def test_the_top_level_tool_is_the_one_whose_keys_count():
    nested = b'KEYS = set("ONLY_NESTED".split())\n'
    bundle = make_bundle(
        {
            "rel/ha-kiosk/ha-kiosk-setup": nested,
            "rel/ha-kiosk-setup": SETUP,
            "rel/kiosk.env.example": b"WEATHER_FX=sky\n",
        }
    )
    assert kiosk_env_from_bundle(bundle, {}) == 'WEATHER_FX="sky"\n'


def test_kiosk_env_from_bundle_errors():
    with pytest.raises(ReleaseError, match=r"no kiosk.env.example"):
        kiosk_env_from_bundle(make_bundle({"rel/x": b"1"}), {})
    with pytest.raises(ReleaseError, match="unreadable"):
        kiosk_env_from_bundle(b"not a tarball", {})
    no_tool = make_bundle({"rel/kiosk.env.example": EXAMPLE})
    with pytest.raises(ReleaseError, match=r"no ha-kiosk-setup"):
        kiosk_env_from_bundle(no_tool, {})
    no_keys = make_bundle({"rel/kiosk.env.example": EXAMPLE, "rel/ha-kiosk-setup": b"X = 1\n"})
    with pytest.raises(ReleaseError, match="list of settings"):
        kiosk_env_from_bundle(no_keys, {})
    bundle = make_bundle({"rel/kiosk.env.example": EXAMPLE, "rel/ha-kiosk-setup": SETUP})
    with pytest.raises(InvalidArgument):
        kiosk_env_from_bundle(bundle, {"UNKNOWN": "1"})
    with pytest.raises(InvalidArgument):
        kiosk_env_from_bundle(bundle, {"HA_URL": "a'b"})


def test_a_cut_short_or_damaged_bundle_raises_an_error_of_the_library():
    whole = make_bundle({"rel/kiosk.env.example": EXAMPLE, "rel/ha-kiosk-setup": SETUP})
    for end in (5, len(whole) // 4, len(whole) // 2):
        with pytest.raises(ReleaseError):
            kiosk_env_from_bundle(whole[:end], {})
    for at in range(len(whole)):  # one wrong byte: where it is decides what gzip or tar notices
        damaged = whole[:at] + bytes([whole[at] ^ 0xFF]) + whole[at + 1 :]
        with contextlib.suppress(ReleaseError, InvalidArgument):
            kiosk_env_from_bundle(damaged, {})
    # A fault within a big file is met while tarfile skips that file, and comes as zlib.error.
    tar = gzip.decompress(make_bundle({"rel/photo": bytes(1_000_000)}))
    packer = zlib.compressobj(wbits=31)
    start = packer.compress(tar[:900_000]) + packer.flush(zlib.Z_FULL_FLUSH)
    with pytest.raises(ReleaseError):
        kiosk_env_from_bundle(start + b"\xff", {})  # no block of compressed data starts like this


def test_kiosk_env_from_bundle_member_without_data(monkeypatch: pytest.MonkeyPatch):
    bundle = make_bundle({"rel/kiosk.env.example": EXAMPLE, "rel/ha-kiosk-setup": SETUP})
    monkeypatch.setattr(tarfile.TarFile, "extractfile", lambda self, member: None)
    with pytest.raises(ReleaseError, match=r"no kiosk.env.example"):
        kiosk_env_from_bundle(bundle, {})


def test_the_real_example_and_tool_of_the_repository_install_unchanged():
    """The files the build puts into a bundle: every setting of the example survives, in order."""
    from pathlib import Path

    from pybrilliantkiosk import EnvFile

    root = Path(__file__).resolve().parents[3]
    tool, example = root / "kiosk" / "ha-kiosk-setup", root / "config" / "kiosk.env.example"
    if not (tool.is_file() and example.is_file()):
        pytest.skip("the repository's kiosk files are not next to the library (an sdist)")
    members = {
        "rel/ha-kiosk-setup": tool.read_bytes(),
        "rel/kiosk.env.example": example.read_bytes(),
    }
    text = kiosk_env_from_bundle(make_bundle(members), {"MQTT_HOST": "broker"})
    wanted = EnvFile.parse(example.read_text(encoding="utf-8")).values()
    got = EnvFile.parse(text).values()
    assert {k: v for k, v in got.items() if k != "MQTT_HOST"} == {
        k: v for k, v in wanted.items() if k != "MQTT_HOST"
    }
    assert got["MQTT_HOST"] == "broker"


def test_kiosk_env_from_bundle_values_with_shell_metacharacters_stay_inert(tmp_path: Any):
    import subprocess

    bundle = make_bundle(
        {"rel/kiosk.env.example": b"KIOSK_MODE=native\n", "rel/ha-kiosk-setup": SETUP}
    )
    text = kiosk_env_from_bundle(bundle, {"HA_URL": "http://h/;touch pwned|id&x>y (z)"})
    env_file = tmp_path / "kiosk.env"
    env_file.write_text(text)
    done = subprocess.run(  # noqa: S603
        ["sh", "-c", '. "$1"; printf %s "$HA_URL"', "sh", str(env_file)],  # noqa: S607
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout == "http://h/;touch pwned|id&x>y (z)"
    assert not (tmp_path / "pwned").exists()


# -- install / setup_command concurrency -----------------------------------------------------


async def test_install_rejects_unexpected_mktemp_output(net: Net):
    cmds: list[str] = []
    base = install_handler(calls=cmds)

    def handler(cmd: str, stdin: Any) -> Any:
        if cmd.startswith("d=$(mktemp"):
            return out("/etc\n")  # must never be used (or deleted)
        return base(cmd, stdin)

    net.conn.handler = handler
    with pytest.raises(PanelError, match="unexpected output"):
        await Panel("h").install(BUNDLE, SHA)
    assert not any(c.startswith("rm -rf") for c in cmds)
    assert not any("ha-kiosk-setup install" in c for c in cmds)


@pytest.mark.parametrize("operation", ["install", "reapply"])
async def test_install_and_setup_command_refuse_while_a_job_runs(net: Net, operation: str):
    cmds: list[str] = []

    def handler(cmd: str, stdin: Any) -> Any:
        cmds.append(cmd)
        if cmd.endswith("ha-kiosk-setup status") or " status;" in cmd:
            return out(json.dumps({"state": "in_progress"}))
        return out()

    net.conn.handler = handler
    panel = Panel("h")
    with pytest.raises(SetupBusy, match="running a job"):
        if operation == "install":
            await panel.install(BUNDLE, SHA)
        else:
            await panel.setup_command("reapply")
    assert len(cmds) == 1  # only the status probe ran: nothing was uploaded or started


async def test_upload_without_connection_is_an_error():
    with pytest.raises(CannotConnect, match="lost"):
        await Panel("h")._upload(b"x", WORKDIR + "/bundle.tar.gz")


async def test_install_hashes_off_the_event_loop(net: Net, monkeypatch: pytest.MonkeyPatch):
    import threading

    from pybrilliantkiosk import panel as panel_module

    threads: list[str] = []
    real = panel_module.sha256_hex

    def spy(data: bytes) -> str:
        threads.append(threading.current_thread().name)
        return real(data)

    monkeypatch.setattr(panel_module, "sha256_hex", spy)
    net.conn.handler = install_handler()
    await Panel("h").install(BUNDLE, SHA)
    assert threads
    assert threading.main_thread().name not in threads


async def test_concurrent_operations_on_one_panel_are_serialised(net: Net):
    import asyncio

    running = 0
    peak = 0
    base = install_handler()

    async def slow_run(command: str, **kw: Any) -> Any:
        nonlocal running, peak
        if "ha-kiosk-setup reapply --detach" in command:
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            running -= 1
        result = base(command, kw.get("input"))
        return result

    net.conn.run = slow_run  # type: ignore[method-assign]
    panel = Panel("h")
    await asyncio.gather(panel.setup_command("reapply"), panel.setup_command("reapply"))
    assert peak == 1


# -- the wait for a detached job, and the directory it works from ----------------------------


def test_the_wait_covers_the_worst_case_of_a_failed_install_and_its_rollback():
    from pybrilliantkiosk import panel as panel_module

    budget = panel_module.WAIT_ROUNDS * panel_module.WAIT_TIMEOUT
    assert budget >= 6.5 * 60  # the contract's figure (docs/INTEGRATION.md section 3)
    # new release up (<= 400 s + 60 s), rollback to the previous one (the same), stock UI restore
    assert budget >= 2 * (400 + 60) + 400 + panel_module.SETUP_JOB_MARGIN_SECS
    assert budget - panel_module.WAIT_TIMEOUT < panel_module.SETUP_JOB_WORST_CASE_SECS + 180


@pytest.mark.skipif(not SETUP_TOOL.is_file(), reason="kiosk/ha-kiosk-setup not in this checkout")
def test_the_worst_case_is_derived_from_the_timeouts_in_the_setup_tool():
    from pybrilliantkiosk.panel import SETUP_JOB_WORST_CASE_SECS

    tool = load_setup_tool(SETUP_TOOL.read_text(encoding="utf-8"))
    script, check = tool["SCRIPT_SECS"], tool["CHECK_SECS"]
    assert 2 * (script + check) + script == SETUP_JOB_WORST_CASE_SECS


async def test_install_keeps_its_directory_when_the_wait_runs_out(
    net: Net, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """The job may still be running (and reading the bundle, the tool, the settings from there)."""
    monkeypatch.setattr("pybrilliantkiosk.panel.WAIT_ROUNDS", 2)
    cmds: list[str] = []
    net.conn.handler = install_handler(wait=9, calls=cmds)
    with caplog.at_level("WARNING"), pytest.raises(SetupError, match="still running"):
        await Panel("h").install(BUNDLE, SHA)
    assert not any(c.startswith("rm -rf") for c in cmds)
    assert WORKDIR in caplog.text


async def test_install_keeps_its_directory_when_the_connection_drops_during_the_wait(net: Net):
    cmds: list[str] = []
    base = install_handler(calls=cmds)

    def handler(cmd: str, stdin: Any) -> Any:
        if "ha-kiosk-setup wait" in cmd:
            return asyncssh.ConnectionLost(1, "gone")
        return base(cmd, stdin)

    net.conn.handler = handler
    with pytest.raises(CannotConnect):
        await Panel("h").install(BUNDLE, SHA)
    assert not any(c.startswith("rm -rf") for c in cmds)


async def test_install_keeps_its_directory_when_it_is_cancelled_during_the_wait(
    net: Net, monkeypatch: pytest.MonkeyPatch
):
    import asyncio

    cmds: list[str] = []
    net.conn.handler = install_handler(calls=cmds)

    async def cancelled(self: Panel, tool: str, job: Any = None) -> Any:
        raise asyncio.CancelledError

    monkeypatch.setattr(Panel, "_setup_wait", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await Panel("h").install(BUNDLE, SHA)
    assert not any(c.startswith("rm -rf") for c in cmds)


async def test_install_removes_its_directory_when_the_job_never_started(net: Net):
    cmds: list[str] = []
    net.conn.handler = install_handler(start=3, calls=cmds)
    with pytest.raises(SetupError):
        await Panel("h").install(BUNDLE, SHA)
    assert cmds[-1] == f"rm -rf {WORKDIR}"


async def test_install_removes_its_directory_once_the_job_reported_a_final_state(net: Net):
    cmds: list[str] = []
    net.conn.handler = install_handler(wait=5, calls=cmds)
    with pytest.raises(SetupError):
        await Panel("h").install(BUNDLE, SHA)
    assert cmds[-1] == f"rm -rf {WORKDIR}"


async def test_install_waits_through_the_rounds_a_rollback_needs(net: Net):
    """A failing install runs for many minutes before the tool reports: the wait must outlast it."""
    from pybrilliantkiosk.panel import WAIT_ROUNDS

    rounds = WAIT_ROUNDS - 1
    waits = iter([9] * rounds + [5])
    cmds: list[str] = []
    base = install_handler(calls=cmds)

    def handler(cmd: str, stdin: Any) -> Any:
        if "ha-kiosk-setup wait" in cmd:
            cmds.append(cmd)
            return out(json.dumps({"last_result": {"message": "rolled back"}}), next(waits))
        return base(cmd, stdin)

    net.conn.handler = handler
    with pytest.raises(ActivationRolledBack):
        await Panel("h").install(BUNDLE, SHA)
    assert cmds[-1] == f"rm -rf {WORKDIR}"
