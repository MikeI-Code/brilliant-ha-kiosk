"""With CAMERA_WIFI_FIRST=1, the panel listens for Bluetooth devices less while a camera view is open.

Plain pytest: a small stand-in for the kernel and the Bluetooth controller answers the bridge's commands.
"""

from __future__ import annotations

import json
import struct
import threading
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_bridge_bus import bridge  # noqa: F401  (fixture)
from tests.test_kiosk_every_gang import _gangs, kiosk  # noqa: F401  (kiosk is a fixture)
from tests.test_kiosk_hardening import UI, _functions, _node, _serving
from tests.test_kiosk_live_video import DOORBELL
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)

STOCK = (36, 18)  # 22.5 ms and 11.25 ms: what an i350 panel uses
QUIET = (160, 16)


class Radio:
    """The kernel's configuration, and a controller with a scan that runs (or not)."""

    def __init__(self) -> None:
        self.config = STOCK
        self.scan: tuple[int, int] | None = STOCK
        self.next = STOCK
        self.extended = True
        self.refuse_config = False
        self.commands: list[int] = []

    def controller(self, opcode: int, body: bytes) -> int:
        self.commands.append(opcode)
        if not self.extended:
            return 0x01  # unknown command
        if opcode == 0x2041:
            if self.scan:
                return 0x0C  # not during a scan
            own, policy, phys, active, interval, window = struct.unpack("<BBBBHH", body)
            assert (own, policy, phys, active) == (0, 0, 1, 0)
            self.next = (interval, window)
        elif opcode == 0x2042:
            assert len(body) == 6
            self.scan = self.next if body[0] else None
        return 0

    def kernel(self, opcode: int, body: bytes) -> tuple[int, bytes]:
        if opcode == 0x4B:
            other = struct.pack("<HBH", 0x000C, 2, 7)
            return 0, other + struct.pack(
                "<HBHHBH", 0x0D, 2, self.config[0], 0x0E, 2, self.config[1]
            )
        assert opcode == 0x4C
        if self.refuse_config:
            return 0x0D, b""
        a, n, interval, b, m, window = struct.unpack("<HBHHBH", body)
        assert (a, n, b, m) == (0x0D, 2, 0x0E, 2)
        self.config = (interval, window)
        return 0, b""


class Socket:
    def __init__(self, radio: Radio, channel: int) -> None:
        self.radio, self.channel, self.answers = radio, channel, [b"\x04\x3e\x01\x02", b"\x07\0"]

    def __enter__(self) -> Socket:
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def setsockopt(self, level: int, option: int, value: bytes) -> None:
        assert (level, option, len(value)) == (0, 2, 16)

    def send(self, data: bytes) -> None:
        if self.channel == 0:
            kind, opcode, size = struct.unpack_from("<BHB", data)
            assert (kind, size) == (1, len(data) - 4)
            status = self.radio.controller(opcode, data[4:])
            self.answers.append(struct.pack("<BBBBHB", 4, 0x0E, 4, 1, opcode, status))
        else:
            opcode, index, size = struct.unpack_from("<HHH", data)
            assert (index, size) == (0, len(data) - 6)
            status, body = self.radio.kernel(opcode, data[6:])
            self.answers.append(struct.pack("<HHHHB", 1, 0, 3 + len(body), opcode, status) + body)

    def recv(self, _: int) -> bytes:
        return self.answers.pop(0)


@pytest.fixture
def radio() -> Radio:
    return Radio()


@pytest.fixture
def scan(bridge: types.ModuleType, radio: Radio, tmp_path: Path, monkeypatch: Any) -> Any:  # noqa: F811
    control = bridge.BluetoothScan()
    control.STATE = str(tmp_path / "run" / "bluetooth-scan.json")
    control._socket = lambda channel: Socket(radio, channel)
    monkeypatch.setattr(bridge, "bluetooth_scan", control)
    monkeypatch.setattr(bridge.common, "backlight_max", lambda *_: 1023)  # an i350
    yield control
    for thread in threading.enumerate():  # a cancelled timer needs a moment to end
        if isinstance(thread, threading.Timer):
            thread.cancel()
            thread.join(10)


def test_an_open_camera_view_lowers_the_scan_and_closing_it_puts_it_back(
    scan: Any, radio: Radio
) -> None:
    scan.view(True)
    assert (radio.scan, radio.config) == (QUIET, QUIET)  # the scan of now, and the later ones
    assert json.loads(Path(scan.STATE).read_text()) == list(STOCK)
    scan.view(False)
    assert (radio.scan, radio.config) == (STOCK, STOCK)
    assert not Path(scan.STATE).exists() and scan.timer is None


def test_it_goes_back_by_itself_when_the_screen_stops_calling(scan: Any, radio: Radio) -> None:
    scan.LEASE = 0.05
    scan.view(True)
    scan.timer.join(5)
    assert (radio.scan, radio.config) == (STOCK, STOCK)


def test_the_calls_of_a_view_that_stays_open_change_nothing_more(scan: Any, radio: Radio) -> None:
    scan.view(True)
    first, sent = scan.timer, len(radio.commands)
    scan.view(True)
    assert len(radio.commands) == sent
    assert first.finished.is_set() and scan.timer is not first  # but the time starts anew


def test_a_bridge_that_starts_after_a_crash_puts_the_scan_back(
    bridge: types.ModuleType,  # noqa: F811
    scan: Any,
    radio: Radio,
) -> None:
    scan.view(True)
    scan.timer.cancel()
    after = bridge.BluetoothScan()
    after.STATE, after._socket = scan.STATE, scan._socket
    after.restore()
    assert (radio.scan, radio.config) == (STOCK, STOCK)
    after.restore()  # nothing left to do
    source = Path(bridge.__file__).read_text(encoding="utf-8")
    assert "    bluetooth_scan.restore()" in source[source.index("def main():") :]


def test_stopping_the_bridge_puts_the_scan_back(
    bridge: types.ModuleType,  # noqa: F811
    scan: Any,
    radio: Radio,
    monkeypatch: Any,
) -> None:
    ended: list[int] = []
    monkeypatch.setattr(bridge.os, "_exit", ended.append)
    scan.view(True)
    bridge.stop()
    assert (radio.scan, radio.config, ended) == (STOCK, STOCK, [0])


def test_a_scan_that_is_off_is_not_turned_on(scan: Any, radio: Radio) -> None:
    radio.scan = None
    scan.view(True)
    assert (radio.scan, radio.config) == (None, QUIET)
    scan.view(False)
    assert (radio.scan, radio.config) == (None, STOCK)


def test_a_panel_that_listens_less_already_is_left_alone(scan: Any, radio: Radio) -> None:
    radio.config = radio.scan = (1000, 50)
    scan.view(True)
    scan.view(False)
    assert radio.commands == [] and radio.config == (1000, 50)


def test_another_controller_is_left_alone_and_that_is_said_once(
    scan: Any, radio: Radio, capsys: Any
) -> None:
    radio.extended = False
    for _ in range(3):
        scan.view(True)
    scan.view(False)
    assert (radio.scan, radio.config, len(radio.commands)) == (STOCK, STOCK, 1)
    assert not Path(scan.STATE).exists() and scan.timer is None
    assert capsys.readouterr().out.count("\n") == 1


def test_a_scan_that_could_not_be_put_back_is_tried_again(
    scan: Any, radio: Radio, capsys: Any
) -> None:
    scan.view(True)
    radio.refuse_config = True
    scan.view(False)
    assert Path(scan.STATE).exists() and "could not give Bluetooth" in capsys.readouterr().out
    radio.refuse_config = False
    scan.restore()
    assert (radio.scan, radio.config) == (STOCK, STOCK)


@pytest.fixture
def ask(bridge: types.ModuleType, scan: Any, socket_enabled: None) -> Iterator[Any]:  # noqa: F811
    httpd = bridge.ThreadingHTTPServer(("127.0.0.1", 0), bridge.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    with _serving(httpd) as asked:
        yield asked


def _settings(bridge: types.ModuleType, monkeypatch: Any, **cfg: str) -> dict[str, str]:  # noqa: F811
    monkeypatch.setattr(bridge.common, "read_settings", lambda: cfg)
    return cfg


def test_bluetooth_is_left_alone_unless_it_is_asked_for(
    bridge: types.ModuleType,  # noqa: F811
    ask: Any,
    scan: Any,
    radio: Radio,
    monkeypatch: Any,
) -> None:
    cfg = _settings(bridge, monkeypatch)
    for value in (None, "0", ""):
        if value is not None:
            cfg["CAMERA_WIFI_FIRST"] = value
        assert ask("POST", "/camera", UI, {"open": True}) == (200, {"ok": True})
        assert (radio.commands, radio.config, scan.timer) == ([], STOCK, None)


def test_the_screen_tells_the_bridge(
    bridge: types.ModuleType,  # noqa: F811
    ask: Any,
    radio: Radio,
    monkeypatch: Any,
) -> None:
    _settings(bridge, monkeypatch, CAMERA_WIFI_FIRST="1")
    assert ask("POST", "/camera", {}, {"open": True})[0] == 403  # a web page can't
    assert radio.scan == STOCK
    assert ask("POST", "/camera", UI, {"open": True}) == (200, {"ok": True})
    assert radio.scan == QUIET
    assert ask("POST", "/camera", UI, {"open": False}) == (200, {"ok": True})
    assert radio.scan == STOCK
    assert ask("POST", "/camera", UI, [])[0] == 400


def test_the_setting_counts_even_during_a_view(
    bridge: types.ModuleType,  # noqa: F811
    ask: Any,
    scan: Any,
    radio: Radio,
    monkeypatch: Any,
) -> None:
    cfg = _settings(bridge, monkeypatch, CAMERA_WIFI_FIRST="1")
    ask("POST", "/camera", UI, {"open": True})
    assert radio.scan == QUIET
    cfg["CAMERA_WIFI_FIRST"] = "0"
    ask("POST", "/camera", UI, {"open": True})
    assert (radio.scan, radio.config, scan.timer) == (STOCK, STOCK, None)


def test_an_imx6_panel_is_left_alone_whatever_is_set(
    bridge: types.ModuleType,  # noqa: F811
    ask: Any,
    radio: Radio,
    monkeypatch: Any,
) -> None:
    _settings(bridge, monkeypatch, CAMERA_WIFI_FIRST="1")
    monkeypatch.setattr(bridge.common, "backlight_max", lambda *_: 15)
    assert ask("POST", "/camera", UI, {"open": True}) == (200, {"ok": True})
    assert (radio.commands, radio.config) == ([], STOCK)


def test_the_camera_view_calls_while_live_video_is_open() -> None:
    assert 'readonly property bool streaming: active && live !== ""\n' in DOORBELL
    # Closing on a tick of the timer: the call that says so must not overtake the timer's.
    assert "onStreamingChanged: if (!streaming) streamEnd.restart()\n" in DOORBELL
    assert "Timer { id: streamEnd; interval: 1000; onTriggered: db.tellBridge() }\n" in DOORBELL
    assert (
        "Timer { interval: 5000; repeat: true; running: db.streaming; triggeredOnStart: true; "
        "onTriggered: db.tellBridge() }" in DOORBELL
    )
    out = _node(f"""
      var sent = [], Ha = {{ answered() {{}} }}, streaming = true;
      function XMLHttpRequest() {{ this.open = function (m, u) {{ this.to = m + " " + u; }};
        this.setRequestHeader = function () {{}};
        this.send = function (b) {{ sent.push([this.to, JSON.parse(b)]); }}; }}
      {_functions("Doorbell.qml", "tellBridge")}
      tellBridge(); streaming = false; tellBridge();
      process.stdout.write(JSON.stringify(sent));""")
    where = "POST http://127.0.0.1:8765/camera"
    assert out == [[where, {"open": True}], [where, {"open": False}]]


# ---------- the switch in Home Assistant ----------
def _published(k: Any, topic: str) -> list[str]:
    return [payload for t, payload, _ in k.c.published if t == topic]


@pytest.mark.parametrize(("maximum", "offered"), [(1023, True), (15, False)])
def test_only_an_i350_offers_the_switch_and_it_is_off(
    mqtt_mod: types.ModuleType,  # noqa: F811
    kiosk: Any,  # noqa: F811
    monkeypatch: Any,
    maximum: int,
    offered: bool,
) -> None:
    monkeypatch.setattr(mqtt_mod.common, "backlight_max", lambda *_: maximum)
    k = kiosk(_gangs())
    k.publish_discovery()
    configs = _published(k, f"homeassistant/switch/{k.node}/camera_wifi_first/config")
    assert bool(configs) is offered
    type(k)._poll_display(k)
    state = f"{k.base}/camera_wifi_first"
    assert _published(k, state) == (["OFF"] if offered else [])
    if not offered:
        return
    message = types.SimpleNamespace(topic=f"{state}/set", payload=b"ON", retain=False)
    k._on_message(None, None, message)
    assert mqtt_mod.parse_env(Path(mqtt_mod.OVERRIDES).read_text())[0] == {"CAMERA_WIFI_FIRST": "1"}
    assert mqtt_mod.restarts == []  # the bridge reads it by itself
    type(k)._poll_display(k)
    assert _published(k, state) == ["OFF", "ON"]
