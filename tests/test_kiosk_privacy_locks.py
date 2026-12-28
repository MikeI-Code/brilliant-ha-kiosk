"""ALLOW_MIC and ALLOW_CAMERA: a slip locks, it never opens. And a clip that was cancelled."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
LOCKED = ["0", "off", "False", " no ", "locked", "0 # lock the mic", "disabled"]
OPEN = ["", "1", "Yes", "true", "ON"]


def _load(monkeypatch: pytest.MonkeyPatch, name: str) -> Any:
    monkeypatch.setitem(sys.modules, "alsaaudio", types.ModuleType("alsaaudio"))
    monkeypatch.setattr(sys, "path", sys.path[:])
    loader = importlib.machinery.SourceFileLoader(
        f"{name.replace('-', '_')}_locks", str(ROOT / "kiosk" / f"{name}.py")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("value", "locked"), [*((v, True) for v in LOCKED), *((v, False) for v in OPEN)]
)
def test_the_services_and_both_installers_agree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str, locked: bool
) -> None:
    assert _load(monkeypatch, "ha-kiosk-common").denied(value) is locked

    monkeypatch.setenv("ALLOW_MIC", value)
    monkeypatch.setenv("ALLOW_CAMERA", value)
    capture = _load(monkeypatch, "ha-kiosk-capture")
    assert capture.MIC_DENIED is locked
    assert capture.CAM_DENIED is locked

    (tmp_path / "kiosk.env").write_text(f'ALLOW_MIC="{value}"\n')
    for script, name, call in (
        ("kiosk/install-local.sh", "envdeny", "envdeny ALLOW_MIC"),
        ("scripts/install.sh", "isdeny", f"isdeny '{value.strip()}'"),
    ):
        lines = (ROOT / script).read_text(encoding="utf-8").splitlines()
        (function,) = (line for line in lines if line.strip().startswith(f"{name}() {{"))
        done = subprocess.run(  # noqa: S603
            ["/bin/sh", "-c", f"DEST='{tmp_path}'\n{function}\n{call}"], check=False
        )
        assert (done.returncode == 0) is locked, script


def test_one_damaged_character_costs_its_line_not_the_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "kiosk.env"
    path.write_bytes(b"ALLOW_MIC=0\nVOICE_NAME=K\xfcche\nDAY_LEVEL=9\n")
    common = _load(monkeypatch, "ha-kiosk-common")
    assert common.read_env(str(path)) == {"ALLOW_MIC": "0", "DAY_LEVEL": "9"}


# ---------- capture ----------
def _recorder(monkeypatch: pytest.MonkeyPatch, called_off: bool) -> tuple[Any, list[str]]:
    capture = _load(monkeypatch, "ha-kiosk-capture")
    monkeypatch.setattr(capture, "log", lambda _line: None)
    monkeypatch.setattr(capture.time, "sleep", lambda _s: None)
    said: list[str] = []
    states: list[str] = []
    rec = types.SimpleNamespace(
        kind="video",
        source="ha",
        request_id="r",
        state="",
        cancel_ev=types.SimpleNamespace(is_set=lambda: called_off),
        _set=states.append,
        publish=lambda event, _data: said.append(event),
    )

    def target() -> None:
        raise RuntimeError("nothing was recorded")

    capture.Recorder._run(rec, target)
    return states, said


def test_a_cancelled_clip_is_not_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _recorder(monkeypatch, True) == (["idle"], [])
    assert _recorder(monkeypatch, False) == (["error"], ["capture_error"])


@pytest.mark.parametrize("name", ["ALLOW_MIC", "ALLOW_CAMERA", "SECURITY_ACCESS"])
@pytest.mark.parametrize("line", [b'"of\xfff"', b'"\xff1"', b'"o"ff"'])
def test_a_damaged_lock_locks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, line: bytes
) -> None:
    """It wins over a good line of the same setting, before or after it."""
    path = tmp_path / "kiosk.env"
    common = _load(monkeypatch, "ha-kiosk-common")
    monkeypatch.setattr(common, "KIOSK_ENV", str(path))
    key = name.encode()
    bad, good = key + b"=" + line + b"\n", key + b"=1\n"
    for text in (bad, bad + good, good + bad):
        path.write_bytes(text)
        value = common.read_settings([str(path)])[name]
        assert common.denied(value)
        assert common.locked(name, {})
        assert value not in ("control", "view", "off")  # SecurityAccess makes it view
    path.write_bytes(key + b"=1\n")
    assert not common.locked(name, {})
    assert common.locked(name, {name: "off"})
