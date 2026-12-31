"""The corrected copies of the i350's GStreamer plugins (ha-kiosk-gstreamer.py, ha-kiosk-ui.sh).

The plugins themselves come with the panel, so they are not in this repository: stand-ins take their
place, and the changes are checked by reading their machine code.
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
DECODER = "libgstvideo4linux2.so"
JITTER = "libgstrtpmanager.so"
UNREF = 0x8E20  # gst_object_unref in the decoder's table of outside functions
SIGNAL = 0xBEA0  # g_cond_signal in the jitter buffer's


@pytest.fixture
def gst() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ha_kiosk_gst", KIOSK / "ha-kiosk-gstreamer.py")
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def plugins(gst: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder with stand-ins for the panel's plugins that the script takes for the known ones."""
    folder = tmp_path / "panel"
    folder.mkdir()
    fixes = {}
    for name, fix in gst.FIXES.items():
        data = name.encode() + bytes(range(256)) * 1370
        fixed = bytearray(data)
        for place, text in fix.changes.items():
            code = bytes.fromhex(text)
            fixed[place : place + len(code)] = code
        fixes[name] = fix._replace(
            original=hashlib.sha256(data).hexdigest(), fixed=hashlib.sha256(fixed).hexdigest()
        )
        (folder / name).write_bytes(data)
    monkeypatch.setattr(gst, "FIXES", fixes)
    return folder


def _words(changes: dict[int, str]) -> dict[int, int]:
    """Each changed instruction by its place."""
    found = {}
    for place, text in changes.items():
        code = bytes.fromhex(text)
        for at in range(0, len(code), 4):
            found[place + at] = int.from_bytes(code[at : at + 4], "little")
    return found


def _jumps(changes: dict[int, str]) -> dict[int, tuple[str, int]]:
    """Where each changed branch (b, cbnz) or call (bl) goes."""
    found = {}
    for place, word in _words(changes).items():
        if word >> 24 == 0x35:
            kind, bits, offset = "cbnz", 19, word >> 5 & 0x7FFFF
        elif word >> 26 in (0b000101, 0b100101):
            kind, bits, offset = "bl" if word >> 31 else "b", 26, word & 0x3FFFFFF
        else:
            continue
        offset -= (offset >> (bits - 1)) << bits
        found[place] = (kind, place + 4 * offset)
    return found


def test_each_way_out_of_the_decoders_wait_gives_the_pool_back_once(gst: ModuleType) -> None:
    changes = gst.FIXES[DECODER].changes
    assert _jumps(changes) == {
        0x304A4: ("bl", UNREF),
        0x304A8: ("b", 0x30520),
        0x304DC: ("b", 0x304A0),
        0x308A4: ("bl", UNREF),
        0x308A8: ("b", 0x305B8),
    }
    words = _words(changes)
    assert words[0x304A0] == words[0x308A0] == 0xAA1703E0  # mov x0, x23


def test_flushing_ends_the_jitter_buffers_wait_for_its_timers(gst: ModuleType) -> None:
    changes = gst.FIXES[JITTER].changes
    assert _jumps(changes) == {
        0x16D90: ("bl", SIGNAL),
        0x16D98: ("bl", SIGNAL),
        0x16D9C: ("b", 0x16DDC),
        0x25E30: ("cbnz", 0x251E4),
        0x25E34: ("b", 0x25E60),
    }
    words = _words(changes)
    assert words[0x16D8C] == words[0x16D94] == 0x91012260  # add x0, x19, #0x48
    assert words[0x25E2C] == 0xB941E380  # ldr w0, [x28, #0x1e0]


def test_it_writes_copies_and_leaves_the_originals(
    gst: ModuleType, plugins: Path, tmp_path: Path
) -> None:
    before = {file.name: file.read_bytes() for file in plugins.iterdir()}
    folder = tmp_path / "state" / "plugins"
    assert gst.main(str(plugins), str(folder)) == 0
    assert {file.name: file.read_bytes() for file in plugins.iterdir()} == before
    assert {file.name for file in folder.iterdir()} == {DECODER, JITTER}
    for name, old in before.items():
        copy = (folder / name).read_bytes()
        assert len(copy) == len(old)
        changed = {i for i in range(len(copy)) if copy[i] != old[i]}
        allowed = {place + i for place in _words(gst.FIXES[name].changes) for i in range(4)}
        assert changed
        assert changed <= allowed


def test_a_whole_copy_stays_and_a_damaged_one_is_made_again(
    gst: ModuleType, plugins: Path, tmp_path: Path
) -> None:
    copy = tmp_path / "plugins" / DECODER
    assert gst.main(str(plugins), str(copy.parent)) == 0
    good, first = copy.read_bytes(), copy.stat().st_ino
    assert gst.main(str(plugins), str(copy.parent)) == 0
    assert copy.stat().st_ino == first
    copy.write_bytes(good[:1000])
    assert gst.main(str(plugins), str(copy.parent)) == 0
    assert copy.read_bytes() == good


def test_a_firmware_update_of_one_plugin_removes_only_its_copy(
    gst: ModuleType, plugins: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "plugins"
    assert gst.main(str(plugins), str(folder)) == 0
    (plugins / DECODER).write_bytes(b"new firmware")
    assert gst.main(str(plugins), str(folder)) == 0
    assert [file.name for file in folder.iterdir()] == [JITTER]
    assert f"{DECODER}: this firmware's file is not the one" in capsys.readouterr().out


def test_unknown_or_missing_plugins_are_left_alone(
    gst: ModuleType, plugins: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "plugins"
    (plugins / DECODER).write_bytes(b"other")
    (plugins / JITTER).unlink()
    assert gst.main(str(plugins), str(folder)) == 1
    assert not folder.exists()


def test_a_stale_copy_that_stays_means_only_the_panels_own(
    gst: ModuleType, plugins: Path, tmp_path: Path
) -> None:
    (plugins / DECODER).write_bytes(b"new firmware")
    (tmp_path / "plugins" / DECODER).mkdir(parents=True)  # unlink cannot remove this
    assert gst.main(str(plugins), str(tmp_path / "plugins")) == 1


def test_no_room_for_the_copies_means_the_panels_own(
    gst: ModuleType, plugins: Path, tmp_path: Path
) -> None:
    (tmp_path / "file").touch()
    assert gst.main(str(plugins), str(tmp_path / "file" / "plugins")) == 1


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


def test_the_i350_loads_the_copies_with_its_own_registry(tmp_path: Path) -> None:
    gst = tmp_path / "state" / "gstreamer"
    assert _start(tmp_path, 'echo "asked $*"', "eglfs_kms") == [
        f"GST_PLUGIN_PATH={gst}/plugins",
        f"GST_REGISTRY={gst}/registry.bin",
        f"asked -I {KIOSK}/ha-kiosk-gstreamer.py /usr/lib/gstreamer-1.0 {gst}/plugins",
    ]


@pytest.mark.parametrize("python", ["exit 1", "exit 127"])
def test_without_copies_the_screen_starts_with_the_panels_own(tmp_path: Path, python: str) -> None:
    assert _start(tmp_path, python, "eglfs_kms") == []


def test_the_imx6_never_asks_for_copies(tmp_path: Path) -> None:
    assert _start(tmp_path, 'echo "asked $*"', "eglfs_viv") == []


def test_the_script_runs_alone(tmp_path: Path) -> None:
    run = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(KIOSK / "ha-kiosk-gstreamer.py"), "/nowhere", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 1
    assert "Using the panel's own" in run.stdout
