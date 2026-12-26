"""Every Python reader of kiosk.env / overrides.env reads it like ha-kiosk-setup's parse_env."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import re
import sys
import types
from pathlib import Path

import pytest

from tests.test_kiosk_overrides import ENV_TEXTS, mqtt_mod  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent
KIOSK = ROOT / "kiosk"

EXTRA_TEXTS = [
    "export DAY_LEVEL=5\nDIM_LEVEL=4\n",  # setup does not accept `export`; nor may a reader
    'DAY_LEVEL=5\r\nDIM_LEVEL="4"\r\n# c\r\nMIN_LEVEL=3\r',
    "\ufeffDAY_LEVEL=5\nDIM_LEVEL=4\n",
    'MQTT_PASSWORD="a b # c"\nMQTT_PASSWORD=second#\nTZ="x y"  \n',
    'HA_URL="http://h:8123/a#b"\nPHOTO_SYNC_MINS="0"\n',
    "SECURITY_DEVICES=Front Door,Unit 2B Door\nSECURITY_ACCESS=view\n",
    'SECURITY_ACCESS="view" # trailing\nSECURITY_DEVICES=\n',
    'ROOM_LIGHTS=light.a, light.b\nSCREENSAVER="\'"\n',
    # what Python's splitlines() takes for the end of a line, and the shell does not
    *(
        f'DAY_LEVEL=5\nLOAD_NAMES="a{sep}HA_URL=x{sep}b"\nDIM_LEVEL=4\n'
        for sep in "\x1e\x85\u2028\u2029"
    ),
]
ALL_TEXTS = [*ENV_TEXTS, *EXTRA_TEXTS]


def _load(name: str, filename: str) -> types.ModuleType:
    loader = importlib.machinery.SourceFileLoader(name, str(KIOSK / filename))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def setup_tool() -> types.ModuleType:
    return _load("ha_kiosk_setup_parity", "ha-kiosk-setup")


@pytest.fixture
def bridge(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    bus = types.ModuleType("brilliant_bus")
    bus.Bus = object  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "brilliant_bus", bus)
    return _load("ha_kiosk_bridge_parity", "ha-kiosk-bridge.py")


def _known(setup_tool: types.ModuleType, env: dict[str, str]) -> dict[str, str]:
    """Readers keep any KEY; the setup tool also drops settings it does not know."""
    return {
        k: v
        for k, v in env.items()
        if k in setup_tool.KEYS or any(p.fullmatch(k) for p in setup_tool.KEY_PATTERNS)
    }


def _write(path: Path, text: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return str(path)


@pytest.mark.parametrize("text", ALL_TEXTS)
def test_the_shared_parser_matches_setup(setup_tool: types.ModuleType, text: str) -> None:
    common = _load("ha_kiosk_common_parity", "ha-kiosk-common.py")
    expected, _ = setup_tool.parse_env(text)
    assert _known(setup_tool, common.parse_env(text)[0]) == expected


# One file with something of each kind for the services, which all read it with that parser.
MIXED = """# comment
HA_URL="http://h:8123/a#b"
MQTT_PASSWORD=pass#word
DAY_LEVEL=5
DAY_LEVEL=$(touch pwned)
  DIM_LEVEL="4"
MIN_LEVEL = 3
export SMART_DIM=0
SECURITY_DEVICES='Front Door,Unit 2B Door'
"""
READ_AS = {
    "HA_URL": "http://h:8123/a#b",
    "MQTT_PASSWORD": "pass#word",
    "DAY_LEVEL": "5",
    "DIM_LEVEL": "4",
    "SECURITY_DEVICES": "Front Door,Unit 2B Door",
}


def test_the_mqtt_service_and_the_ambient_script_read_the_file_with_it(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    path = _write(tmp_path / "kiosk.env", MIXED)
    assert mqtt_mod.read_env(path) == READ_AS
    assert _load("ha_kiosk_ambient_parity", "ha-kiosk-ambient.py").env(path) == READ_AS


def test_the_bridge_reads_it_too_and_overrides_win(
    bridge: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(bridge.common, "KIOSK_ENV", _write(tmp_path / "kiosk.env", MIXED))
    monkeypatch.setattr(bridge.common, "OVERRIDES_ENV", str(tmp_path / "missing.env"))
    for k in ("SECURITY_ACCESS", "SECURITY_DEVICES"):
        monkeypatch.delenv(k, raising=False)
    assert bridge.read_kiosk_env() == READ_AS
    over = _write(tmp_path / "var" / "o.env", 'DAY_LEVEL="9"\nTZ="Zone#1"\n')
    monkeypatch.setattr(bridge.common, "OVERRIDES_ENV", over)
    assert bridge.read_kiosk_env() == {**READ_AS, "DAY_LEVEL": "9", "TZ": "Zone#1"}


def test_the_photo_sync_follows_what_home_assistant_set(
    bridge: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started: list[dict[str, str]] = []

    class PhotoSync:
        def __init__(self, env: dict[str, str], again: object) -> None:
            assert again == bridge.common.read_settings
            self.env = env

        def start(self) -> None:
            started.append(self.env)

    photos = types.SimpleNamespace(PhotoSync=PhotoSync)
    loader = types.SimpleNamespace(exec_module=lambda _module: None)
    monkeypatch.setattr(
        importlib.util,
        "spec_from_file_location",
        lambda *_a: types.SimpleNamespace(loader=loader),
    )
    monkeypatch.setattr(importlib.util, "module_from_spec", lambda _spec: photos)
    env = _write(tmp_path / "kiosk.env", "PHOTO_SYNC_MINS=30\nHA_PHOTO_FOLDER=a\n")
    monkeypatch.setattr(bridge.common, "KIOSK_ENV", env)
    over = tmp_path / "overrides.env"
    monkeypatch.setattr(bridge.common, "OVERRIDES_ENV", str(over))
    over.write_text('PHOTO_SYNC_MINS="0"\n')
    bridge.start_photo_sync()
    assert started == []
    over.write_text('HA_PHOTO_FOLDER="b"\n')
    bridge.start_photo_sync()
    assert started == [{"PHOTO_SYNC_MINS": "30", "HA_PHOTO_FOLDER": "b"}]


def test_no_service_has_its_own_kiosk_env_parser() -> None:
    """A naive parser (split on '=', strip quotes, cut at '#') must not come back."""
    naive = (r"""\.split\(\s*["']=["']""", r"""\.strip\(\s*['"]"['"]\s*\)""", r"""\[\^"\\n#\]""")
    for path in sorted(KIOSK.glob("ha-kiosk-*.py")):
        if path.name == "ha-kiosk-common.py":
            continue
        src = path.read_text(encoding="utf-8")
        for pattern in naive:
            assert not re.search(pattern, src), f"{path.name}: naive env parsing ({pattern})"
        for line in src.splitlines():
            assert not ("kiosk.env" in line and "open(" in line), f"{path.name}: {line.strip()}"
