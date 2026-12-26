"""An unsupported panel (the i350, #33) is refused before anything on it changes."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = (ROOT / "kiosk" / "install-local.sh").read_text(encoding="utf-8")
DROPIN = (ROOT / "systemd" / "message_bus-ha-kiosk.conf").read_text(encoding="utf-8")
TARGETS = re.findall(r"^BindPaths=-?[^:]+:(\S+)$", DROPIN, re.M)
IMX6 = "Brilliant Control Development Board"
I350 = "Brilliant Control MT8365"


def _function(name: str) -> str:
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", SCRIPT, re.M | re.S)
    assert match, name
    return match.group()


def _panel(tmp_path: Path, model: str | None, files: list[str]) -> Path:
    root = tmp_path / "panel"
    for name in files:
        path = root / name.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    if model is not None:
        path = root / "sys/firmware/devicetree/base/model"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(model.encode() + b"\0")
    return root


CASES = [
    pytest.param(IMX6, TARGETS, None, id="i.MX6"),
    pytest.param(None, TARGETS, None, id="model unreadable"),
    pytest.param(I350, TARGETS, "i350", id="i350 by model"),
    pytest.param(IMX6, TARGETS[:-1], "fb0/blank", id="display file missing"),
]


@pytest.mark.parametrize(("model", "files", "refused"), CASES)
def test_install_script(
    tmp_path: Path, model: str | None, files: list[str], refused: str | None
) -> None:
    root = _panel(tmp_path, model, files)
    script = (
        'set -eu\ndie() { echo "$1" >&2; exit 1; }\n'
        f"BUNDLE='{ROOT}'; SYSROOT='{root}'\n{_function('check_panel')}check_panel\necho passed\n"
    )
    r = subprocess.run(  # noqa: S603
        ["sh", "-c", script],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    if refused is None:
        assert (r.returncode, r.stdout) == (0, "passed\n"), r.stderr
    else:
        assert r.returncode == 1
        assert refused in r.stderr and "nothing was changed" in r.stderr


def test_the_check_comes_before_any_change() -> None:
    assert len(TARGETS) == 3
    assert _function("install_files").splitlines()[1].strip() == "check_panel"


@pytest.fixture
def tool() -> Any:
    path = str(ROOT / "kiosk" / "ha-kiosk-setup")
    loader = importlib.machinery.SourceFileLoader("setup_unsupported", path)
    spec = importlib.util.spec_from_loader("setup_unsupported", loader)
    assert spec
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_both_checks_use_the_same_files(tool: Any) -> None:
    assert list(tool.SCREEN_FILES) == TARGETS


@pytest.mark.parametrize(("model", "files", "refused"), CASES)
def test_setup_tool(
    tool: Any, tmp_path: Path, model: str | None, files: list[str], refused: str | None
) -> None:
    root = _panel(tmp_path, model, files)
    tool.MODEL = f"{root}{tool.MODEL}"
    tool.SCREEN_FILES = [f"{root}{f}" for f in tool.SCREEN_FILES]
    # A supported panel gets past the check, to the (missing) bundle.
    options = {"bundle": str(tmp_path / "none.tar.gz"), "sha256": "0" * 64}
    with pytest.raises((tool.Fail, FileNotFoundError)) as err:
        tool.cmd_install(options)
    if refused is None:
        assert err.type is FileNotFoundError
    else:
        assert err.type is tool.Fail and refused in str(err.value)


@pytest.mark.parametrize("starts", [True, False])
def test_message_bus_that_does_not_start(tmp_path: Path, starts: bool) -> None:
    """The drop-in goes again and Brilliant's own UI is never switched off."""
    dropin = tmp_path / "dropin.conf"
    dropin.touch()
    calls = tmp_path / "calls"
    script = (
        'set -eu\ndie() { echo "$1" >&2; exit 1; }\nlog() { :; }\nsleep() { :; }\n'
        f"systemctl() {{ echo \"$*\" >> '{calls}'; "
        f'[ "$*" != "restart message_bus" ] || {str(starts).lower()}; }}\n'
        f"DROPIN='{dropin}'; DROPIN_CHANGED=1; DEST='{tmp_path}'\n: > '{tmp_path}/kiosk.env'\n"
        f"{_function('start')}[ 1 = 1 ] && start || echo not restarted\n"
    )
    r = subprocess.run(  # noqa: S603
        ["sh", "-c", script],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    disabled = "disable --now switch_ui_app" in calls.read_text()
    assert (r.returncode == 0, disabled, dropin.exists()) == (starts, starts, starts), r.stderr
