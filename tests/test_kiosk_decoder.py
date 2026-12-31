"""The corrected copy of the i350's video decoder plugin (ha-kiosk-decoder.py, ha-kiosk-ui.sh).

The plugin itself is Brilliant's, so it is not in this repository: a stand-in of the same size takes
its place, and the changes are checked by reading their machine code.
"""

from __future__ import annotations

import hashlib
import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

KIOSK = Path(__file__).resolve().parent.parent / "kiosk"
NAME = "libgstvideo4linux2.so"
UNREF = 0x8E20  # gst_object_unref in the plugin's table of outside functions


@pytest.fixture
def decoder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ha_kiosk_decoder", KIOSK / "ha-kiosk-decoder.py")
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def plugin(decoder: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A stand-in for the panel's plugin that the script takes for the known one."""
    data = bytes(range(256)) * 1370
    fixed = bytearray(data)
    for place, text in decoder.CHANGES.items():
        code = bytes.fromhex(text)
        fixed[place : place + len(code)] = code
    monkeypatch.setattr(decoder, "ORIGINAL", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(decoder, "FIXED", hashlib.sha256(fixed).hexdigest())
    path = tmp_path / NAME
    path.write_bytes(data)
    return path


def _jumps(decoder: ModuleType) -> dict[int, tuple[str, int]]:
    """Where each changed branch (b) or call (bl) goes."""
    found = {}
    for place, text in decoder.CHANGES.items():
        code = bytes.fromhex(text)
        for at in range(0, len(code), 4):
            word = int.from_bytes(code[at : at + 4], "little")
            kind = {0b000101: "b", 0b100101: "bl"}.get(word >> 26)
            if kind:
                offset = word & 0x3FFFFFF
                offset -= (offset >> 25) << 26
                found[place + at] = (kind, place + at + 4 * offset)
    return found


def test_each_way_out_of_the_wait_gives_the_pool_back_once(decoder: ModuleType) -> None:
    assert _jumps(decoder) == {
        0x304A4: ("bl", UNREF),
        0x304A8: ("b", 0x30520),
        0x304DC: ("b", 0x304A0),
        0x308A4: ("bl", UNREF),
        0x308A8: ("b", 0x305B8),
    }
    for place in (0x304A0, 0x308A0):  # mov x0, x23
        assert int.from_bytes(bytes.fromhex(decoder.CHANGES[place])[:4], "little") == 0xAA1703E0


def test_it_writes_a_copy_and_leaves_the_original(
    decoder: ModuleType, plugin: Path, tmp_path: Path
) -> None:
    before = plugin.read_bytes()
    folder = tmp_path / "state" / "plugins"
    assert decoder.main(str(plugin), str(folder)) == 0
    assert plugin.read_bytes() == before
    assert [file.name for file in folder.iterdir()] == [NAME]
    copy = (folder / NAME).read_bytes()
    assert len(copy) == len(before)
    changed = {i for i in range(len(copy)) if copy[i] != before[i]}
    allowed = {
        place + i
        for place, text in decoder.CHANGES.items()
        for i in range(len(bytes.fromhex(text)))
    }
    assert changed
    assert changed <= allowed


def test_a_whole_copy_stays_and_a_damaged_one_is_made_again(
    decoder: ModuleType, plugin: Path, tmp_path: Path
) -> None:
    copy = tmp_path / "plugins" / NAME
    assert decoder.main(str(plugin), str(copy.parent)) == 0
    good, first = copy.read_bytes(), copy.stat().st_ino
    assert decoder.main(str(plugin), str(copy.parent)) == 0
    assert copy.stat().st_ino == first
    copy.write_bytes(good[:1000])
    assert decoder.main(str(plugin), str(copy.parent)) == 0
    assert copy.read_bytes() == good


def test_an_unknown_or_missing_plugin_is_left_alone(
    decoder: ModuleType, plugin: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "plugins"
    plugin.write_bytes(plugin.read_bytes() + b"x")
    assert decoder.main(str(plugin), str(folder)) == 1
    assert "not the one the fix is for" in capsys.readouterr().out
    plugin.unlink()
    assert decoder.main(str(plugin), str(folder)) == 1
    assert not folder.exists()


def test_no_room_for_the_copy_means_the_panels_own(
    decoder: ModuleType, plugin: Path, tmp_path: Path
) -> None:
    (tmp_path / "file").touch()
    assert decoder.main(str(plugin), str(tmp_path / "file" / "plugins")) == 1


def _start(tmp_path: Path, python: str, backend: str) -> list[str]:
    """Run ha-kiosk-ui.sh with ``env`` standing in for qmlscene; its GST_ settings."""
    for name, body in {"python": python, "qmlscene": "env"}.items():
        (tmp_path / name).write_text(f"#!/bin/sh\n{body}\n")
        (tmp_path / name).chmod(0o755)
    (tmp_path / "run").mkdir()
    out = subprocess.run(  # noqa: S603
        ["/bin/sh", str(KIOSK / "ha-kiosk-ui.sh")],
        env={
            "PATH": "/usr/bin:/bin",
            "QT_QPA_EGLFS_INTEGRATION": backend,
            "DRM_CLASS_DIR": str(tmp_path),
            "XDG_RUNTIME_DIR": str(tmp_path / "run"),
            "STATE_DIRECTORY": str(tmp_path / "state"),
            "QMLSCENE": str(tmp_path / "qmlscene"),
            "KIOSK_PYTHON": str(tmp_path / "python"),
        },
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    return sorted(line for line in out if line.startswith(("GST_", "asked ")))


def test_the_i350_loads_the_copy_with_its_own_registry(tmp_path: Path) -> None:
    gst = tmp_path / "state" / "gstreamer"
    assert _start(tmp_path, 'echo "asked $*"', "eglfs_kms") == [
        f"GST_PLUGIN_PATH={gst}/plugins",
        f"GST_REGISTRY={gst}/registry.bin",
        f"asked -I {KIOSK}/ha-kiosk-decoder.py /usr/lib/gstreamer-1.0/{NAME} {gst}/plugins",
    ]


@pytest.mark.parametrize("python", ["exit 1", "exit 127"])
def test_without_a_copy_the_screen_starts_with_the_panels_own(tmp_path: Path, python: str) -> None:
    assert _start(tmp_path, python, "eglfs_kms") == []


def test_the_imx6_never_asks_for_a_copy(tmp_path: Path) -> None:
    assert _start(tmp_path, 'echo "asked $*"', "eglfs_viv") == []


def test_the_script_runs_alone(tmp_path: Path) -> None:
    run = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(KIOSK / "ha-kiosk-decoder.py"), "/nowhere", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 1
    assert "Using the panel's own" in run.stdout
