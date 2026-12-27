"""The doorbell pop-up's lock button: which lock it shows, and what each tap does."""

from __future__ import annotations

import json
from typing import Any

from tests.test_kiosk_hardening import _functions, _node

GARAGE = {"id": "g", "name": "garage", "state": "locked"}
FRONT = {"id": "f", "name": "Front Door Lock", "state": "locked"}
JS = _functions("LockButton.qml", "lockFor", "parsePairs", "reset", "tap")
NAME = (
    'function name(n) { return String(n || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim(); }'
)


def _lock_for(door: str, locks: list[Any], pairs: str = "") -> Any:
    call = f"lockFor({json.dumps(door)}, {json.dumps(locks)}, parsePairs({json.dumps(pairs)}))"
    found = _node(f"{NAME}\n{JS}\nprocess.stdout.write(JSON.stringify({call}));")
    return found and found["id"]


def test_name_is_the_one_in_the_file() -> None:
    from tests.test_kiosk_hardening import ROOT

    assert NAME in (ROOT / "native" / "LockButton.qml").read_text(encoding="utf-8")


def test_the_lock_with_the_doorbells_name_is_shown() -> None:
    assert _lock_for("Garage", [GARAGE, FRONT]) == "g"
    assert _lock_for("Front Door", [GARAGE, FRONT]) == "f"
    assert _lock_for("Back Door", [GARAGE, FRONT]) is None
    assert _lock_for("", [GARAGE, {**FRONT, "name": ""}]) is None
    assert _lock_for("Garage", []) is None


def test_two_locks_that_fit_show_none() -> None:
    assert _lock_for("Garage", [GARAGE, {**FRONT, "name": "Garage deadbolt"}]) is None


def test_paired_names_win() -> None:
    assert _lock_for("Front Door", [GARAGE, FRONT], "Front Door=garage") == "g"
    assert _lock_for("Front Door", [GARAGE, FRONT], "Front Door=Gone") is None
    assert _lock_for("Garage", [GARAGE, FRONT], "nonsense,=,a=b=c") == "g"


def _taps(state: str, steps: str) -> Any:
    """Runs ``steps`` (JavaScript) against the button's own functions; returns what was sent."""
    return _node(f"""
      var lock = {{ id: "g" }}, lockId = "g", locked = {json.dumps(state == "locked")};
      var confirm = false, pending = false, failed = "", confirmAt = 0, sent = [], stayed = 0, answer;
      var timer = {{ restart: function () {{}} }};
      var confirmTimer = timer, pendingTimer = timer, failedTimer = timer;
      function used() {{ stayed++; }}
      var Panel = {{ bridgePost: function (p, b, cb) {{ sent.push([p, b.id, b.locked]); answer = cb; }} }};
      console.log = function () {{}};
      {NAME}
      {JS}
      {steps}
      process.stdout.write(JSON.stringify({{ sent: sent, confirm: confirm, pending: pending,
                                             failed: failed, stayed: stayed }}));
    """)


def test_unlocking_takes_two_separate_taps_every_time() -> None:
    out = _taps(
        "locked",
        """for (var i = 0; i < 3; i++) {
             var t = 1e6 * (i + 1);
             tap(t); if (sent.length !== i) throw "one tap unlocked";
             tap(t + 200); if (sent.length !== i) throw "a double-tap unlocked";
             tap(t + 900); tap(t + 1000);            // sent once; taps while waiting do nothing
             reset();
           }""",
    )
    assert out["sent"] == [["/lock", "g", False]] * 3
    assert out["stayed"] == 12


def test_a_first_tap_expires() -> None:
    out = _taps("locked", "for (var i = 1; i < 4; i++) { tap(i * 1e6); confirm = false; }")
    assert out["sent"] == []


def test_locking_takes_one_tap() -> None:
    out = _taps("unlocked", "for (var i = 1; i < 4; i++) { tap(i * 1e6); reset(); }")
    assert out["sent"] == [["/lock", "g", True]] * 3


def test_a_refusal_is_shown_and_can_be_retried() -> None:
    steps = 'tap(1000); tap(2000); answer({ ok: false, error: "no" });'
    out = _taps("locked", steps)
    assert (out["failed"], out["pending"], out["confirm"]) == ("Couldn't unlock", False, False)
    out = _taps("locked", steps + "tap(3000);")
    assert (out["failed"], out["confirm"], len(out["sent"])) == ("", True, 1)
