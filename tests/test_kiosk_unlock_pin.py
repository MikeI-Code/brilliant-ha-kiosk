"""UNLOCK_SECRET_PIN: the PIN a panel asks for before it unlocks anything."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from pybrilliantkiosk import EnvFile, is_secret

from tests.test_kiosk_always_on_load import load_bridge  # noqa: F401  (fixture)
from tests.test_kiosk_env_readers import setup_tool  # noqa: F401  (fixture)
from tests.test_kiosk_hardening import ROOT, _functions, _node
from tests.test_kiosk_security import SCHLAGE, ask, home  # noqa: F401  (fixtures)

NATIVE = ROOT / "native"
PIN = "2468"
UNLOCK, LOCK = {"id": "l1", "locked": False}, {"id": "l1", "locked": True}
UNLOCKED = (SCHLAGE, "l1", {"locked": "0"})


def _set(home: Any, text: str = f'UNLOCK_SECRET_PIN="{PIN}"\n') -> None:  # noqa: F811
    home.settings.write_text(text, encoding="utf-8")


def _says(home: Any, pin: Any) -> str:  # noqa: F811
    try:
        home.pin_command({"pin": pin})
    except ValueError as e:
        return str(e)
    return "ok"


# ---------- the bridge ----------
def test_without_a_pin_nothing_changes(home: Any) -> None:  # noqa: F811
    for text in ("", 'UNLOCK_SECRET_PIN=""\n', "#UNLOCK_SECRET_PIN=1\n"):
        _set(home, text)
        assert home.lock_command(UNLOCK) == {"ok": True}
        assert _says(home, None) == "ok"
    assert home.bus.written == [UNLOCKED] * 3


def test_a_brilliant_lock_is_unlocked_with_the_pin_only(home: Any) -> None:  # noqa: F811
    _set(home)
    for _ in range(4):
        for wrong in ({}, {"pin": "1111"}):
            with pytest.raises(ValueError, match="Wrong PIN"):
                home.lock_command({**UNLOCK, **wrong})
        assert home.lock_command({**UNLOCK, "pin": PIN}) == {"ok": True}
    assert home.bus.written == [UNLOCKED] * 4


def test_locking_never_needs_it(home: Any) -> None:  # noqa: F811
    _set(home)
    for _ in range(5):
        _says(home, "0000")
        assert home.lock_command(LOCK) == {"ok": True}


def test_three_wrong_ones_pause_every_time(home: Any) -> None:  # noqa: F811
    _set(home)
    assert [_says(home, "0000") for _ in range(3)] == [
        "Wrong PIN",
        "Wrong PIN",
        "Too many wrong PINs. Try again in 5 min",
    ]
    for _ in range(3):
        assert _says(home, PIN) == "Too many wrong PINs. Try again in 5 min"  # even the right one
        home.clock.now += 290
        assert _says(home, PIN) == "Too many wrong PINs. Try again in 1 min"
        home.clock.now += 11
        assert _says(home, "0000") == "Too many wrong PINs. Try again in 5 min"
    home.clock.now += 301
    assert _says(home, PIN) == "ok"
    assert [_says(home, "0000") for _ in range(2)] == ["Wrong PIN"] * 2  # counted anew
    assert _says(home, PIN) == "ok"


@pytest.mark.parametrize(
    "pin", [2468, None, "", " 2468", "24680", "\uff12\uff14\uff16\uff18", ["2468"], True]
)
def test_only_the_very_same_digits_count(home: Any, pin: Any) -> None:  # noqa: F811
    _set(home)
    assert _says(home, pin) == "Wrong PIN"


@pytest.mark.parametrize(
    "value", ["123", "123456789", "12a4", '"12$4"', "\uff11\uff12\uff13\uff14"]
)
def test_a_pin_that_cannot_be_used_keeps_it_locked(home: Any, value: str) -> None:  # noqa: F811
    _set(home, f"UNLOCK_SECRET_PIN={value}\n")
    for _ in range(4):
        assert "can't be used" in _says(home, value.strip('"'))
        with pytest.raises(ValueError, match="can't be used"):
            home.lock_command(UNLOCK)
    assert home.bus.written == []


def test_settings_that_cannot_be_read_keep_it_locked(home: Any) -> None:  # noqa: F811
    home.settings.unlink()
    assert _says(home, "") == "This panel's settings can't be read"


def test_the_screen_asks_the_bridge_and_the_log_never_has_it(
    home: Any,  # noqa: F811
    ask: Any,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    _set(home)
    for _ in range(3):
        assert ask("/pin", {"pin": "1357"}) == {"ok": False, "error": "Wrong PIN"}
        assert ask("/lock", UNLOCK) == {"ok": False, "error": "Wrong PIN"}
        assert ask("/pin", {"pin": PIN}) == {"ok": True}
        assert ask("/lock", {**UNLOCK, "pin": PIN}) == {"ok": True}
    assert home.bus.written == [UNLOCKED] * 3
    said = "".join(capsys.readouterr())
    assert "wrong unlock PIN" in said
    assert "1357" not in said
    assert PIN not in said


# ---------- the setting ----------
def test_the_setting_is_checked_and_masked(setup_tool: Any) -> None:  # noqa: F811
    for good in ("", "1234", "12345678"):
        assert setup_tool.parse_env(f"UNLOCK_SECRET_PIN={good}\n")[1] == []
    for bad in ("123", "123456789", "12a4", "\uff11\uff12\uff13\uff14"):
        errors = setup_tool.parse_env(f"UNLOCK_SECRET_PIN={bad}\n")[1]
        assert errors == ["UNLOCK_SECRET_PIN must be 4 to 8 digits"]
    assert is_secret("UNLOCK_SECRET_PIN")
    masked = EnvFile.parse(f"UNLOCK_SECRET_PIN={PIN}\n").masked_values()
    assert PIN not in str(masked)


# ---------- the screen ----------
HA = _functions("Ha.qml", "pinIsSet", "unlocks")


@pytest.mark.parametrize(
    ("text", "on"),
    [
        ("", False),
        ("#UNLOCK_SECRET_PIN=1234", False),
        ("UNLOCK_SECRET_PIN=\nDAY_LEVEL=5", False),
        ('UNLOCK_SECRET_PIN=""\r\nDAY_LEVEL=5', False),
        ('UNLOCK_SECRET_PIN="1234"', True),
        ("A=1\nUNLOCK_SECRET_PIN='1234'\nB=2", True),
        ("UNLOCK_SECRET_PIN=1234\nUNLOCK_SECRET_PIN=", False),
        ('UNLOCK_SECRET_PIN="12$4"', True),  # the bridge refuses it: locked, not open
    ],
)
def test_the_screen_knows_whether_there_is_one(text: str, on: bool) -> None:
    script = f"{HA}\nprocess.stdout.write(JSON.stringify(pinIsSet({json.dumps(text)})));"
    assert _node(script) is on


def _screen(steps: str, pin: str = PIN) -> Any:
    """The real callService, withPin and pad, with a bridge that knows ``pin`` ("": none set)."""
    call = _functions("Ha.qml", "callService", "pinIsSet", "unlocks")
    panel = _functions("Panel.qml", "withPin", "run")
    pad = _functions("PinPad.qml", "show", "hide", "key", "submit")
    return _node(f"""
      var sent = [], said = [], asked_ = [], answers = [], out = [], _svc = {{}}, n = 0;
      var unlockPin = {json.dumps(bool(pin))}, pinGiven = false;
      console.log = function () {{}};
      function send(m) {{ sent.push(m.domain + "." + m.service); return ++n; }}
      function callFailed(id, text) {{ said.push(text); }}
      function _expectReply() {{}} var replyTimer = {{}};
      {call}
      var Ha = {{ callService: callService, unlocks: unlocks, get: function () {{ return null; }},
                 get unlockPin() {{ return unlockPin; }},
                 set pinGiven(v) {{ pinGiven = v; }}, get pinGiven() {{ return pinGiven; }} }};
      {panel}
      var padUi = (function () {{
        var pin = "", msg = "", title = "", busy = false, then = null, asked = 0, open = false;
        var idle = {{ restart: function () {{}}, stop: function () {{}} }};
        var Panel = {{ pinUsed: function () {{}}, bridgePost: function (path, body, cb) {{
          asked_.push(path);
          answers.push(function () {{ cb(body.pin === "{pin}" ? {{ ok: true }} : {{ ok: false, error: "Wrong PIN" }}); }}); }} }};
        {pad}
        return {{ show: show, hide: hide, key: key, state: function () {{ return [open, pin, msg, busy]; }} }};
      }})();
      function askPin(title, go) {{ padUi.show(title, go); }}
      function type(code) {{ code.split("").forEach(function (k) {{ padUi.key(k); }}); padUi.key("OK"); }}
      function answer() {{ answers.shift()(); }}
      {steps}
      process.stdout.write(JSON.stringify({{ sent: sent, said: said, out: out, pinGiven: pinGiven }}));
    """)


def test_no_unlock_leaves_the_screen_without_the_pin() -> None:
    """Whatever button or gesture forgets to ask: the call itself is refused."""
    out = _screen("""for (var i = 0; i < 3; i++) {
        if (callService("lock", "unlock", null, "lock.a") !== -1) throw "sent";
        callService("lock", "open", null, "lock.a"); callService("Lock", "UNLOCK", null, "lock.a");
        callService("lock", "lock", null, "lock.a"); callService("light", "turn_on", null, "light.a"); }""")
    assert out["sent"] == ["lock.lock", "light.turn_on"] * 3
    assert out["said"] == ["Couldn't do that: unlocking needs the PIN"] * 9


def test_the_right_pin_unlocks_once_every_time() -> None:
    out = _screen(f"""for (var i = 0; i < 4; i++) {{
        run("lock.unlock:lock.a", null);
        type("1111"); answer(); out.push(padUi.state());
        type("{PIN}"); if (sent.length !== i) throw "before the answer"; answer(); out.push(padUi.state());
        callService("lock", "unlock", null, "lock.a"); }}""")
    assert out["sent"] == ["lock.unlock"] * 4
    assert out["said"] == ["Couldn't do that: unlocking needs the PIN"] * 4  # one PIN, one unlock
    assert out["out"] == [[True, "", "Wrong PIN", False], [False, "", "Checking…", False]] * 4
    assert out["pinGiven"] is False


def test_an_answer_after_the_pad_was_closed_unlocks_nothing() -> None:
    out = _screen(f"""for (var i = 0; i < 3; i++) {{
        run("lock.unlock:lock.a", null); type("{PIN}"); padUi.hide(); answer();
        run("lock.unlock:lock.b", null); type("{PIN}"); run("lock.unlock:lock.c", null); answer();
        out.push(padUi.state()[0]); padUi.hide(); }}""")
    assert (out["sent"], out["out"]) == ([], [True] * 3)


def test_the_pad_takes_four_to_eight_digits_and_one_try_at_a_time() -> None:
    out = _screen("""for (var i = 0; i < 3; i++) {
        padUi.show("Gate", null); type("123"); out.push(asked_.length);
        type("4567890"); out.push(asked_.length); type("9999"); out.push(asked_.length, padUi.state()[1]);
        answer(); padUi.key("1"); padUi.key("⌫"); out.push(padUi.state()[1]); padUi.hide(); }""")
    assert out["out"] == [n for i in range(3) for n in (i, i + 1, i + 1, "", "")]


def test_without_a_pin_the_screen_asks_nothing() -> None:
    out = _screen('for (var i = 0; i < 3; i++) run("lock.unlock:lock.a", null);', pin="")
    assert (out["sent"], out["said"]) == (["lock.unlock"] * 3, [])


def test_a_call_that_fails_does_not_leave_the_way_open() -> None:
    out = _screen(f"""for (var i = 0; i < 3; i++) {{
        withPin("Gate", function () {{ throw "gone"; }}); type("{PIN}");
        try {{ answer(); }} catch (e) {{ out.push(e); }}
        callService("lock", "unlock", null, "lock.a"); }}""")
    assert (out["sent"], out["out"], out["pinGiven"]) == ([], ["gone"] * 3, False)


def test_the_buttons_on_the_pop_up_ask_in_place_of_the_second_tap() -> None:
    out = _node(f"""
      var Ha = {{ unlockPin: true, callService: function (d, s, x, id) {{ sent.push([s, id]); return 7; }} }};
      var sent = [], go = null, titles = [];
      var Panel = {{ withPin: function (title, f) {{ titles.push(title); go = f; }},
                    bridgePost: function (p, b) {{ sent.push([p, b.id, b.locked, b.pin]); }} }};
      var timer = {{ restart: function () {{}} }};
      function used() {{}}
      var ofHa = (function () {{
        var state = {{ locked: true }}, needsCode = false, unavailable = false, moving = false, entity = "lock.gate";
        var locked = true, attrs = {{ friendly_name: "Gate" }}, confirm = false, pending = false, note, failed;
        var unlocking, callId, confirmAt = 0, confirmTimer = timer, pendingTimer = timer, noteTimer = timer;
        {_functions("EntityLockButton.qml", "say", "tap", "act", "refused")}
        return {{ tap: tap, done: function () {{ pending = false; }}, set: function (v) {{ locked = v; }} }};
      }})();
      var ofBrilliant = (function () {{
        var lock = {{ id: "g", name: "Garage" }}, lockId = "g", locked = true, confirm = false, pending = false;
        var failed, confirmAt = 0, confirmTimer = timer, pendingTimer = timer, failedTimer = timer;
        {_functions("LockButton.qml", "tap", "act")}
        return {{ tap: tap, done: function () {{ pending = false; }}, set: function (v) {{ locked = v; }} }};
      }})();
      for (var i = 0; i < 3; i++) [ofHa, ofBrilliant].forEach(function (b) {{
        b.tap(1e6); b.tap(2e6); b.tap(3e6);
        var before = sent.length; go("{PIN}"); if (sent.length !== before + 1) throw "not once";
        go("{PIN}"); if (sent.length !== before + 1) throw "twice"; b.done();
        b.tap(4e6); b.set(false); go("{PIN}"); if (sent.length !== before + 1) throw "already open";
        b.tap(5e6); b.done(); b.set(true);                       // locking: one tap, no PIN
      }});
      process.stdout.write(JSON.stringify([sent, titles]));
    """)
    each = [
        ["unlock", "lock.gate"],
        ["lock", "lock.gate"],
        ["/lock", "g", False, PIN],
        ["/lock", "g", True, ""],
    ]
    assert out == [each * 3, (["Gate"] * 4 + ["Garage"] * 4) * 3]


def test_every_place_that_unlocks_asks() -> None:
    """A new one would be refused by callService or the bridge; this says so before a person does."""
    asking = {"EntityLockButton", "LockButton", "LockTile", "SceneTile", "SecurityPage", "Panel"}
    found = {
        p.stem
        for p in NATIVE.glob("*.qml")
        if re.search(r'"unlock"|bridgePost\("/lock"|unlocks\(', p.read_text(encoding="utf-8"))
    }
    assert found - {"Ha"} == asking
    for name in asking:
        assert "withPin(" in (NATIVE / f"{name}.qml").read_text(encoding="utf-8")
    doorbell = (NATIVE / "Doorbell.qml").read_text(encoding="utf-8")
    assert doorbell.count("Panel.cancelPin();") == 2
    assert "function onPinUsed() { if (db.active) closeTimer.restart(); }" in doorbell
