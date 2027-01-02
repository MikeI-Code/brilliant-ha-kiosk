"""ha-kiosk-setup diagnostics: complete enough for a bug report, and fit to be public."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "eyJhbGciOiJI.eyJpc3MiOiIx.c2lnbmF0dXJl"

BUS_STUB = """
import json, os, types
DATA = json.loads(os.environ["BUS_DATA"])
class Bus:
    def __init__(self, name=""):
        if not DATA:
            raise ConnectionRefusedError("bus down")
    def device(self):
        return types.SimpleNamespace(peripherals=DATA)
    def peripheral(self, name):
        p = DATA[name]
        v = {k: types.SimpleNamespace(value=x) for k, x in p["variables"].items()}
        return types.SimpleNamespace(peripheral_type=p["type"], status=1, variables=v)
"""
BUS = {
    "gangbox_peripheral_0": {
        "type": 45,
        "variables": {
            "on": "1",
            "display_name": "Grandma Sconces",
            "room_assignment": "AAEC room blob",
            "ulid": "01HZZZ",
            "installer_id": "4711",
        },
    },
    "gangbox_peripheral_1": {
        "type": 1,
        "variables": {"on": "0", "intensity": "640", "dimmable": "1"},
    },
    "hardware_peripheral": {
        "type": 2,
        "variables": {"num_cap_touch_sliders": "4", "serial_number": "123456"},
    },
    "art_config_peripheral": {"type": 3, "variables": {"display_name": "Nursery"}},
    "wifi_peripheral": {"type": 4, "variables": {"ssid": "HomeNet"}},
}
JOURNAL = {
    "ha-kiosk": "loaded light.toms_bedroom in the nursery\ncalled light.turn_on\n"
    "ha: base=http://10.1.2.3:8123 token=yes\n"
    "Error transferring http://10.1.2.3/api/media_player_proxy/media_player.den?token=27165070a777&cache=1",
    "ha-kiosk-bridge": f"mqtt broker.lan as mqttlogin / hunter2, token {TOKEN}\n10.1.2.3 fe80::1:2 at 12:30:45\n"
    "lock: garage unlocked\nring: alarm armed_away\nring: doorbell pressed: Side Gate\n"
    "alarm: disarm requested from the panel\nring: no answer",
    "ha-kiosk-display": "awake",
    "ha-kiosk-sliders": "strip 4: Grandma Sconces -> 40",
}
PRIVATE = (
    "toms_bedroom",
    "nursery",
    "broker.lan",
    "mqttlogin",
    "hunter2",
    TOKEN,
    "10.1.2.3",
    "fe80",
    "grandma",
    "sconces",
    "room blob",
    "01hzzz",
    "4711",
    "123456",
    "homenet",
    "myhome.example",
    "27165070a777",
    "garage",
    "armed_away",
    "side gate",
    "disarm requested",
)


@pytest.fixture
def tool(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> types.ModuleType:
    """The setup tool on a pretend panel under tmp_path."""
    loader = importlib.machinery.SourceFileLoader(
        "ha_kiosk_setup_report_test", str(ROOT / "kiosk" / "ha-kiosk-setup")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    var, etc = tmp_path / "var", tmp_path / "etc"
    for name, path in {
        "VAR": var,
        "CFG": var / "config",
        "REL": var / "releases",
        "ETC": etc,
        "REPORT": var / "diagnostics",
        "FAILURE": var / "diagnostics" / "last-failure.json",
        "LOG": var / "setup.log",
        "RESULT": tmp_path / "result.json",
        "HEARTBEAT": tmp_path / "heartbeat.json",
    }.items():
        monkeypatch.setattr(module, name, str(path))
    release = var / "releases" / "v9" / "ha-kiosk"
    for folder in (var / "config", release, etc):
        folder.mkdir(parents=True)
    (release.parent / "install-local.sh").write_text("")
    (release / "brilliant_bus.py").write_text(BUS_STUB)
    (var / "config" / "token").write_text(TOKEN + "\n")
    (var / "config" / "kiosk.env").write_text(
        "HA_URL=http://myhome.example:8123\nMQTT_HOST=broker.lan\nMQTT_USER=mqttlogin\nMQTT_PASSWORD=hunter2\n"
    )
    (var / "setup.log").write_text("could not reach http://myhome.example:8123/api\n")
    monkeypatch.setenv("BUS_DATA", json.dumps(BUS))
    real_run = subprocess.run

    def run(args: list[str], **kwargs: Any) -> Any:
        if args[0] == sys.executable:
            return real_run(args, **kwargs)
        out = JOURNAL.get(args[-1], "") if args[0] == "journalctl" else ""
        return subprocess.CompletedProcess(args, 0 if args[0] == "journalctl" else 3, out, "")

    monkeypatch.setattr(module.subprocess, "run", run)
    return module


def _assert_public(report: Any) -> None:
    text = json.dumps(report).lower()
    assert [p for p in PRIVATE if p.lower() in text] == []


def test_the_report_has_loads_and_every_log_and_nothing_private(tool: types.ModuleType) -> None:
    report = tool.diagnostics()
    _assert_public(report)
    on_off, dimmer = (report["loads"][f"gangbox_peripheral_{n}"] for n in (0, 1))
    assert on_off["type"] == 45
    assert on_off["variables"]["on"] == "1"
    assert "intensity" not in on_off["variables"]
    assert on_off["variables"]["room_assignment"] == "(14 characters)"
    assert dimmer["variables"] == {"dimmable": "1", "intensity": "640", "on": "0"}
    assert report["hardware"] == {"num_cap_touch_sliders": "4"}
    assert "bus_error" not in report
    logs = "\n".join(report["logs"])
    for heading in (*tool.LOG_UNITS, "setup.log"):
        assert f"== {heading} ==" in logs
    assert "called light.turn_on" in logs  # an action, not a name
    assert "at 12:30:45" in logs  # a time, not an address
    assert "-> 40" in logs
    assert "token=yes" in logs  # says a token is set, not which
    assert "ring: no answer" in logs
    assert "ha-kiosk-sliders" in report["services"]
    assert report["last_failure"] is None


def test_a_dead_bus_or_missing_client_only_leaves_a_note(
    tool: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BUS_DATA", "{}")
    report = tool.diagnostics()
    assert report["loads"] == {}
    assert "bus down" in report["bus_error"]
    assert "awake" in report["logs"]
    monkeypatch.setattr(tool, "releases", list)
    assert "not on the panel" in tool.diagnostics()["bus_error"]


def test_a_failed_first_install_is_kept_before_the_stock_screen_returns(
    tool: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved_first: list[bool] = []
    monkeypatch.setattr(tool, "activate", lambda *_a: (False, "UI never reported in"))
    monkeypatch.setattr(
        tool, "restore_stock", lambda: saved_first.append(os.path.exists(tool.FAILURE)) or True
    )
    monkeypatch.setattr(tool, "mqtt_state", lambda _s: None)
    with pytest.raises(tool.Fail) as failed:
        tool.switch_to("v9", False)
    assert failed.value.code == 6
    assert saved_first == [True]
    tool.prune()  # what cmd_install does next: the release is gone
    assert tool.releases() == []
    # Still not "installed", but the saved copies can produce a complete report.
    assert not Path(tool.VAR, "ha-kiosk-setup").exists()
    assert Path(tool.REPORT, "ha-kiosk-setup").is_file()
    report = tool.diagnostics()
    _assert_public(report)
    assert report["loads"]
    failure = report["last_failure"]
    assert (failure["version"], failure["reason"]) == ("v9", "UI never reported in")
    assert failure["loads"]["gangbox_peripheral_1"]["variables"]["intensity"] == "640"
    assert any("strip 4" in line for line in failure["logs"])
    if os.name == "posix":
        assert os.stat(tool.FAILURE).st_mode & 0o777 == 0o600


def test_a_report_that_cannot_be_saved_does_not_stop_the_rollback(
    tool: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(tool, "panel_report", broken)
    monkeypatch.setattr(tool, "activate", lambda v, _o: (v == "v8", "why"))
    Path(tool.REL, "v8").mkdir()
    Path(tool.VAR, "current").write_text("v8")
    with pytest.raises(tool.Fail) as failed:
        tool.switch_to("v9", False)
    assert failed.value.code == 5  # rolled back, as without a report
    assert "disk full" in Path(tool.LOG).read_text()


PAGE_LINES = {
    # what the kiosk logs -> what a bug report shows
    "mqtt: EMMAS_ROOM_PAGE=0": "mqtt: **redacted**_PAGE=0",
    "mqtt: brilliant_kiosk/den/emmas_room_page/set: refused (not_an_option)": (
        "mqtt: brilliant_kiosk/den/**redacted**_page/set: refused (not_an_option)"
    ),
    "mqtt: EMMAS_ROOM_PAGE, K_UFC_CHE_PAGE: not allowed": (
        "mqtt: **redacted**_PAGE, **redacted**_PAGE: not allowed"
    ),
    "mqtt: NAV_ORDER=emmas-room,home": "mqtt: NAV_ORDER=**redacted**",
    "mqtt: NAV_START='emmas-room'": "mqtt: NAV_START=**redacted**",
    "gesture: page:emmas-room": "gesture: page:**redacted**",
    "gesture: page:Emma's room": "gesture: page:**redacted**",
    "gesture: page:2nd-floor": "gesture: page:**redacted**",
    # Nothing to hide.
    "gesture: page:2": "gesture: page:2",
    "GESTURE_3_TAP='page:2', now": "GESTURE_3_TAP='page:2', now",
    "NAV_ORDER=\nhome and music": "NAV_ORDER=\nhome and music",
    "native: layout from HA, 5 pages": "native: layout from HA, 5 pages",
    "MusicPage.qml:150: the home page: loaded": "MusicPage.qml:150: the home page: loaded",
}


def test_the_report_does_not_name_the_dashboards_pages(
    tool: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    redact = tool.redactor()
    assert {line: redact(line) for line in PAGE_LINES} == PAGE_LINES
    assert [redact(redact(line)) for line in PAGE_LINES] == list(PAGE_LINES.values())
    monkeypatch.setitem(JOURNAL, "ha-kiosk-bridge", "\n".join(PAGE_LINES))
    text = json.dumps(tool.diagnostics()).lower()
    assert "emma" not in text
    assert "k_ufc_che" not in text
