"""The alarm, the door locks and the doorbell: what a panel shows, what it may control, and the codes.

Plain pytest: the real bridge on a stand-in for Brilliant's bus that records every write. No Ring or
Schlage device was used; the values (mode numbers, lock states) are those of Brilliant's own
``thrift_types`` as the bridge's comments give them.
"""

from __future__ import annotations

import http.client
import json
import sys
import threading
import types
from collections.abc import Callable, Iterator
from http.server import ThreadingHTTPServer
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import DIMMER, load_bridge  # noqa: F401  (fixture)

RING, SCHLAGE = "ring_virtual_device", "schlage"
DOORBELL, CAMERA, SECURITY_SYSTEM, LOCK = 2, 59, 89, 1
HOME, AWAY, DISARM = {"mode": "armed_home"}, {"mode": "armed_away"}, {"mode": "disarmed"}
PIN = "481516"


def _peripheral(kind: int, settable: bool = True, **values: str) -> Any:
    return types.SimpleNamespace(
        peripheral_type=kind,
        variables={
            name: types.SimpleNamespace(value=value, externally_settable=settable)
            for name, value in values.items()
        },
    )


class Home:
    """What Brilliant's bus says of a home, and what was written to it."""

    def __init__(self) -> None:
        self.ring: dict[str, Any] = {
            "bell": _peripheral(DOORBELL, display_name="Front Door", last_ding="1"),
            "yard": _peripheral(CAMERA, display_name="Yard"),
            "alarm": _peripheral(
                SECURITY_SYSTEM,
                display_name="Home Alarm",
                current_system_mode="3",
                ephemeral_public_key="key",
                encrypted_user_code="",
            ),
        }
        self.locks: dict[str, Any] = {
            "l1": self.lock("Unit 2B Door", locked="1", lock_status="1", battery_status="1"),
            "l2": self.lock("Cellar", locked="0", lock_status="1", battery_status="2"),
        }
        self.written: list[tuple[str, str, dict[str, str]]] = []

    @staticmethod
    def lock(name: str, settable: bool = True, **values: str) -> Any:
        return _peripheral(LOCK, settable, display_name=name, **values)

    def mode(self, number: int) -> None:
        self.ring["alarm"].variables["current_system_mode"].value = str(number)

    # --- LoadControl, as far as the security part of the bridge uses it
    def device(self, name: str) -> Any:
        peripherals = {RING: self.ring, SCHLAGE: self.locks}.get(name)
        return types.SimpleNamespace(peripherals=peripherals) if peripherals else None

    def var(self, device: str, peripheral: str, name: str) -> str:
        return str(self.device(device).peripherals[peripheral].variables[name].value)

    def variables(self, _peripheral: str) -> dict[str, str]:
        return {"current_release_tag": "v1"}

    def set_on(self, device: str, peripheral: str, values: dict[str, str]) -> None:
        self.written.append((device, peripheral, values))


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def home(
    load_bridge: Callable[..., Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> Any:
    """The bridge on a panel with full access, a home that is armed (away), and codes "encrypted"
    as code:<pin>. ``home.checks`` are the waiting looks at whether a code was right."""
    bridge = load_bridge({"gangbox_peripheral_0": DIMMER})
    made = Home()
    bridge.bus = made
    bridge.checks = []
    bridge.woken = []
    bridge.clock = Clock()

    class Thread:
        def __init__(self, target: Callable[[], None], daemon: bool) -> None:
            self.target = target

        def start(self) -> None:
            bridge.checks.append(self.target)

    monkeypatch.setattr(bridge, "control", made)
    monkeypatch.setattr(bridge, "SEC_STATE", str(tmp_path / "security.json"))
    monkeypatch.setattr(bridge, "time", bridge.clock)
    monkeypatch.setattr(
        bridge, "threading", types.SimpleNamespace(Thread=Thread, Lock=threading.Lock)
    )
    monkeypatch.setattr(bridge, "_encrypt_pin", lambda pin, key: f"{key}:{pin}")
    monkeypatch.setattr(bridge, "wake_screen", lambda: bridge.woken.append(True))
    bridge.health = bridge.SecurityHealth()
    bridge.ring = bridge.RingWatch()
    bridge.access = bridge.SecurityAccess({})
    bridge.health.caps = dict.fromkeys(("arm", "disarm", "lock"), True)
    _look(bridge)
    return bridge


def _look(home: Any) -> None:
    home.ring._scan(home.bus.ring)
    home.ring._scan_locks()


def _may(home: Any, **settings: str) -> None:
    home.access = home.SecurityAccess({f"SECURITY_{k.upper()}": v for k, v in settings.items()})


# ---------- what this panel may see and control ----------
@pytest.mark.parametrize(
    ("written", "mode"),
    [
        (None, "control"),
        ("", "control"),
        ("Control", "control"),
        (" view ", "view"),
        ("OFF", "off"),
        ("0", "view"),
        ("no", "view"),
        ("read only", "view"),
        ("veiw", "view"),
    ],
)
def test_a_word_that_is_not_an_access_mode_never_opens_the_locks(
    home: Any, capsys: pytest.CaptureFixture[str], written: str | None, mode: str
) -> None:
    capsys.readouterr()
    access = home.SecurityAccess({} if written is None else {"SECURITY_ACCESS": written})
    assert access.mode == mode
    slip = written in ("0", "no", "read only", "veiw")
    assert ("view only" in capsys.readouterr().out) is slip


@pytest.mark.parametrize(
    ("settings", "alarm", "locks", "devices"),
    [
        ({}, True, ["Unit 2B Door", "Cellar"], ["Front Door", "Yard"]),
        ({"access": "view"}, True, ["Unit 2B Door", "Cellar"], ["Front Door", "Yard"]),
        ({"access": "off"}, False, [], []),
        ({"devices": "unit 2b door"}, False, ["Unit 2B Door"], []),
        ({"devices": "Alarm, YARD"}, True, [], ["Yard"]),
        ({"devices": "Home Alarm"}, True, [], []),
    ],
)
def test_a_panel_shows_only_what_it_may_see(
    home: Any, settings: dict[str, str], alarm: bool, locks: list[str], devices: list[str]
) -> None:
    _may(home, **settings)
    shown = home.ring.status()
    assert bool(shown["alarm"]) is alarm
    assert [lock["name"] for lock in shown["locks"]] == locks
    assert [device["name"] for device in shown["devices"]] == devices


@pytest.mark.parametrize("settings", [{"access": "view"}, {"access": "off"}, {"devices": "Yard"}])
def test_a_panel_controls_nothing_it_may_not(home: Any, settings: dict[str, str]) -> None:
    _may(home, **settings)
    for mode, command in ((3, {**DISARM, "pin": PIN}), (1, HOME), (1, AWAY)):
        home.bus.mode(mode)
        _look(home)
        with pytest.raises(ValueError, match="on this panel"):
            home.alarm_command(command)
    for locked in (True, False):
        with pytest.raises(ValueError, match="on this panel"):
            home.lock_command({"id": "l1", "locked": locked})
    assert home.bus.written == []


# ---------- locks ----------
@pytest.mark.parametrize(("locked", "value"), [(True, "1"), (False, "0")])
def test_a_lock_is_told_to_lock_or_unlock(home: Any, locked: bool, value: str) -> None:
    _may(home, devices="Unit 2B Door")
    assert home.lock_command({"id": "l1", "locked": locked}) == {"ok": True}
    assert home.bus.written == [(SCHLAGE, "l1", {"locked": value})]


@pytest.mark.parametrize(
    "request_", [{"id": "l9", "locked": True}, {"id": "l1"}, {"id": "l1", "locked": 0}, {}]
)
def test_a_lock_command_that_is_not_plain_does_nothing(home: Any, request_: Any) -> None:
    with pytest.raises(ValueError, match=r"[a-z]"):
        home.lock_command(request_)
    assert home.bus.written == []


def test_what_a_lock_says_is_read_as_brilliant_means_it(home: Any) -> None:
    home.bus.locks["l3"] = home.bus.lock("Gate", locked="1", lock_status="2", battery_status="")
    home.bus.locks["hub"] = _peripheral(7, display_name="Bridge")
    _look(home)
    said = {
        lock["name"]: (lock["state"], lock["battery_low"]) for lock in home.ring.status()["locks"]
    }
    assert said == {
        "Unit 2B Door": ("locked", False),
        "Cellar": ("unlocked", True),
        "Gate": ("jammed", False),
    }


# ---------- the alarm ----------
@pytest.mark.parametrize(("command", "value"), [(HOME, "2"), (AWAY, "3")])
def test_a_disarmed_alarm_is_armed_without_a_code(
    home: Any, command: dict[str, str], value: str
) -> None:
    home.bus.mode(1)
    _look(home)
    home.alarm_command(command)
    assert home.bus.written == [(RING, "alarm", {"current_system_mode": value})]


def test_an_armed_alarm_is_not_armed_another_way(home: Any) -> None:
    with pytest.raises(ValueError, match="disarm first"):
        home.alarm_command(HOME)
    assert home.bus.written == []


def test_a_code_goes_out_encrypted_and_is_never_written_down(
    home: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    home.alarm_command({**DISARM, "pin": PIN})
    sent = {"current_system_mode": "1", "encrypted_user_code": f"key:{PIN}"}
    assert home.bus.written == [(RING, "alarm", sent)]
    home.checks.pop()()
    assert PIN not in capsys.readouterr().out
    assert PIN not in json.dumps(home.ring.status())


@pytest.mark.parametrize("pin", ["", "123", "123456789", "12a4", None])
def test_something_that_is_not_a_code_is_not_sent(home: Any, pin: Any) -> None:
    with pytest.raises(ValueError, match="enter the alarm code"):
        home.alarm_command({**DISARM, "pin": pin})
    assert home.bus.written == []
    assert home.health.checking == 0  # it takes none of the tries


@pytest.mark.parametrize("mode", [1, 7, 15])
def test_an_alarm_that_is_off_takes_no_code(home: Any, mode: int) -> None:
    """Any code would then look accepted."""
    home.bus.mode(mode)
    _look(home)
    with pytest.raises(ValueError, match="already disarmed"):
        home.alarm_command({**DISARM, "pin": PIN})
    assert home.bus.written == []


def _try(home: Any, times: int) -> int:
    """How many of ``times`` codes in a row were sent."""
    before = len(home.bus.written)
    for n in range(times):
        try:
            home.alarm_command({**DISARM, "pin": f"{1000 + n}"})
        except ValueError as err:
            assert "try again" in str(err) or "paused" in str(err)
    return len(home.bus.written) - before


def _all_checked(home: Any) -> None:
    while home.checks:
        home.checks.pop(0)()


def test_three_codes_and_no_more_before_the_first_was_checked(home: Any) -> None:
    assert _try(home, 200) == 3
    _all_checked(home)
    assert home.ring.status()["security"]["lockout_until"] is not None
    assert _try(home, 5) == 0


def test_after_the_pause_one_code_at_a_time_until_one_is_right(home: Any) -> None:
    _try(home, 3)
    _all_checked(home)
    home.clock.now = home.health.lockout_until + 1
    assert _try(home, 5) == 1
    _all_checked(home)  # wrong again: the next pause
    assert _try(home, 5) == 0
    home.clock.now = home.health.lockout_until + 1
    assert _try(home, 1) == 1
    home.bus.mode(1)
    _look(home)
    _all_checked(home)
    status = home.ring.status()["security"]
    assert (status["last_disarm"], status["lockout_until"], home.health.fails) == (
        "accepted",
        None,
        0,
    )
    home.bus.mode(3)
    _look(home)
    assert _try(home, 5) == 3


def test_a_code_that_never_left_the_panel_takes_no_try(home: Any) -> None:
    home.bus.ring["alarm"].variables["ephemeral_public_key"].value = ""
    for _ in range(5):
        with pytest.raises(ValueError, match="key not available"):
            home.alarm_command({**DISARM, "pin": PIN})
    home.bus.ring["alarm"].variables["ephemeral_public_key"].value = "key"
    assert _try(home, 5) == 3


def test_a_code_that_worked_is_remembered_for_this_firmware(home: Any) -> None:
    home.health.firmware = "v1"
    home.alarm_command({**DISARM, "pin": PIN})
    home.bus.mode(1)
    _look(home)
    _all_checked(home)
    assert home.ring.status()["security"]["disarm_unverified"] is False
    assert home.SecurityHealth().verified_fw == "v1"  # also after a restart


# ---------- the controls after a firmware update ----------
@pytest.mark.parametrize(
    ("ability", "command", "match"),
    [
        ("arm", lambda b: b.alarm_command(HOME), "arming from the panel is unavailable"),
        ("lock", lambda b: b.lock_command({"id": "l1", "locked": True}), "lock control is unavail"),
        ("disarm", lambda b: b.alarm_command({**DISARM, "pin": PIN}), "disarm from the panel is"),
    ],
)
def test_an_ability_the_check_did_not_find_is_off(
    home: Any, ability: str, command: Callable[[Any], Any], match: str
) -> None:
    home.health.caps[ability] = False
    if ability == "arm":
        home.bus.mode(1)
        _look(home)
    with pytest.raises(ValueError, match=match):
        command(home)
    assert home.bus.written == []


def test_the_check_writes_nothing_and_says_what_is_gone(home: Any) -> None:
    for peripheral in (*home.bus.ring.values(), *home.bus.locks.values()):
        for variable in peripheral.variables.values():
            variable.externally_settable = False
    home.health.check()
    status = home.ring.status()["security"]
    assert status["caps"] == {"arm": False, "disarm": False, "lock": False}
    assert status["status"] == "limited"
    assert set(status["reasons"]) == {"arm", "disarm", "lock"}
    assert home.bus.written == []


# ---------- the encrypted code ----------
def test_the_alarm_can_read_the_encrypted_code(
    load_bridge: Callable[..., Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """X25519, HKDF-SHA256 and AES-GCM, undone here with the alarm's private key."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    bridge = load_bridge({"gangbox_peripheral_0": DIMMER})
    raw = serialization.Encoding.Raw, serialization.PublicFormat.Raw
    alarm = X25519PrivateKey.generate()
    key = types.SimpleNamespace(key_id="k1", public_bytes=alarm.public_key().public_bytes(*raw))
    types_of = types.SimpleNamespace(
        PublicKey=types.SimpleNamespace, EncryptedMessage=types.SimpleNamespace
    )
    for name, module in {
        "lib": types.ModuleType("lib"),
        "lib.serialization": types.SimpleNamespace(
            deserialize=lambda _t, _v: key, serialize=lambda m: m
        ),
        "thrift_types": types.ModuleType("thrift_types"),
        "thrift_types.crypto": types.SimpleNamespace(ttypes=types_of),
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    sys.modules["lib"].serialization = sys.modules["lib.serialization"]  # type: ignore[attr-defined]
    messages = [bridge._encrypt_pin(PIN, "the key as Brilliant sends it") for _ in range(2)]
    for message in messages:
        shared = alarm.exchange(X25519PublicKey.from_public_bytes(message.public_key.public_bytes))
        secret = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"").derive(shared)
        assert AESGCM(secret).decrypt(message.nonce, message.ciphertext, None) == PIN.encode()
        assert (message.peer_key_id, len(message.nonce)) == ("k1", 12)
    assert messages[0].nonce != messages[1].nonce
    assert messages[0].public_key.public_bytes != messages[1].public_key.public_bytes


# ---------- the doorbell ----------
def _ding(home: Any, value: str) -> None:
    home.bus.ring["bell"].variables["last_ding"].value = value
    _look(home)


def test_a_press_wakes_the_screen_and_the_first_reading_does_not(home: Any) -> None:
    assert (home.woken, home.ring.status()["seq"]) == ([], 0)
    _ding(home, "2")
    _look(home)  # the same press, read again
    status = home.ring.status()
    assert (len(home.woken), status["seq"]) == (1, 1)
    assert status["doorbell"] == {"name": "Front Door", "ts": 1000}


def test_a_doorbell_this_panel_may_not_see_does_not_wake_it(home: Any) -> None:
    _may(home, devices="Yard")
    _ding(home, "2")
    assert (home.woken, home.ring.status()["doorbell"]) == ([], None)


# ---------- the requests of the screen ----------
@pytest.fixture
def ask(home: Any, socket_enabled: None) -> Iterator[Callable[[str, Any], Any]]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), home.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def request(path: str, body: Any) -> Any:
        link = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        link.request("POST" if body is not None else "GET", path, json.dumps(body))
        return json.loads(link.getresponse().read())

    yield request
    server.shutdown()
    server.server_close()


def test_the_screen_reaches_the_alarm_the_locks_and_the_doorbell(home: Any, ask: Any) -> None:
    assert ask("/lock", {"id": "l2", "locked": True}) == {"ok": True}
    assert ask("/alarm", {**DISARM, "pin": PIN}) == {"ok": True}
    assert [written[:2] for written in home.bus.written] == [(SCHLAGE, "l2"), (RING, "alarm")]
    assert ask("/alarm", HOME) == {"ok": False, "error": "disarm first"}
    assert ask("/ring", None)["alarm"]["state"] == "armed_away"
    assert ask("/wake", {}) == {"ok": True}
    assert home.woken == [True]


# ---------- the start of the bridge ----------
@pytest.mark.parametrize("mqtt", [None, OSError("no route"), ValueError("bad port")])
def test_the_doorbell_and_the_alarm_do_not_wait_for_mqtt(
    home: Any, monkeypatch: pytest.MonkeyPatch, mqtt: Exception | None
) -> None:
    def start_mqtt() -> None:
        if mqtt:
            raise mqtt

    monkeypatch.setattr(home, "start_mqtt", start_mqtt)
    monkeypatch.setattr(home, "start_photo_sync", lambda: None)
    monkeypatch.setattr(home, "read_kiosk_env", dict)
    monkeypatch.setattr(home.bus, "has_load", lambda: False, raising=False)
    monkeypatch.setattr(
        home, "ThreadingHTTPServer", lambda *_a: types.SimpleNamespace(serve_forever=lambda: None)
    )
    home.main()
    assert {target.__qualname__ for target in home.checks} == {
        "watch_motion",
        "watch_night",
        "movement_notices",
        "RingWatch.run",
        "SecurityHealth.run",
    }
