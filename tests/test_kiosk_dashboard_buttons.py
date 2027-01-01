"""The buttons of a Home Assistant dashboard on the panel (native/LovelaceLayout.js): what they act on.

Plain JavaScript, run here in node.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

NATIVE = Path(__file__).resolve().parent.parent / "native"
HA_QML = (NATIVE / "Ha.qml").read_text(encoding="utf-8")
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _function(name: str) -> str:
    """The text of one function of Ha.qml (a member of the singleton, four spaces in)."""
    found = re.search(rf"^    function {name}\(.*?^    }}$", HA_QML, re.M | re.S)
    assert found, f"function {name} not found in Ha.qml"
    return found.group()


def _node(script: str, data: object) -> object:
    assert NODE
    done = subprocess.run(  # noqa: S603
        [NODE, "-e", script],
        input=json.dumps(data),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=True,
    )
    return json.loads(done.stdout)


def _run(file: str, call: str, data: object) -> Any:
    """``call`` (JavaScript, with ``input``) after the functions of ``file``."""
    source = (NATIVE / file).read_text(encoding="utf-8").replace(".pragma library", "")
    read = 'var input = JSON.parse(require("fs").readFileSync(0, "utf8"));\n'
    return _node(f"{source}\n{read}console.log(JSON.stringify({call}));", data)


def _items(*cards: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = _run(
        "LovelaceLayout.js", "[].concat.apply([], input.map(itemsOf))", cards
    )
    return found


def _button(action: str, target: object = None, **more: Any) -> dict[str, Any]:
    tap = {"action": "perform-action", "perform_action": action, **more}
    if target is not None:
        tap["target"] = target
    return {"type": "button", "name": "Go", "tap_action": tap}


# ---------- buttons ----------
@pytest.mark.parametrize(
    "target",
    [
        {"entity_id": "light.a"},
        {"entity_id": ["light.a", "light.b"]},
        {"area_id": "kitchen"},
        {"device_id": ["d1"], "label_id": "x"},
    ],
)
def test_a_button_acts_on_all_that_the_dashboard_names(target: dict[str, Any]) -> None:
    """An area or a device was dropped: the action was sent for nothing at all."""
    (item,) = _items(_button("light.turn_on", target, data={"brightness_pct": 40}))
    assert item["action"] == {
        "domain": "light",
        "service": "turn_on",
        "data": {"brightness_pct": 40},
        "target": target,
    }
    call = (
        "var Ha = {}, _svc = {}, sent, unlockPin = false, replyTimer = { running: true }; function send(m) { sent = m; return 1; }\n"
        + _function("callService")
        + '\nvar i = JSON.parse(require("fs").readFileSync(0, "utf8"));\n'
        + "callService(i.domain, i.service, i.data, i.target); console.log(JSON.stringify(sent));"
    )
    sent = _node(call, item["action"])
    assert isinstance(sent, dict)
    assert sent["target"] == target


@pytest.mark.parametrize(
    ("target", "sent"),
    [
        ("light.a", {"entity_id": "light.a"}),
        (["light.a"], {"entity_id": ["light.a"]}),
        (None, None),
    ],
)
def test_the_tiles_and_a_layout_from_before_name_entities(target: object, sent: object) -> None:
    call = (
        "var _svc = {}, sent, unlockPin = false, replyTimer = { running: true }; function send(m) { sent = m; return 1; }\n"
        + _function("callService")
        + '\nvar i = JSON.parse(require("fs").readFileSync(0, "utf8"));\n'
        + 'callService("light", "toggle", null, i); console.log(JSON.stringify(sent.target || null));'
    )
    assert _node(call, target) == sent


def test_an_entity_in_the_data_is_the_target_too() -> None:
    (item,) = _items(_button("light.turn_on", data={"entity_id": "light.a"}))
    assert item["action"]["target"] == {"entity_id": "light.a"}
    assert _items(_button("script.good_night"))[0]["action"]["target"] is None


@pytest.mark.parametrize("target", ["all", ["all"]])
def test_all_lights_off_is_the_all_off_button(target: object) -> None:
    (item,) = _items(_button("light.turn_off", {"entity_id": target}))
    assert (item["type"], "action" in item) == ("alloff", False)
    assert _items(_button("light.turn_off", {"entity_id": "light.all"}))[0]["type"] == "scene"
    assert _items(_button("light.turn_off", {"area_id": "all"}))[0]["type"] == "scene"


# ---------- a second tap ----------
CLASSES = {
    "cover.garage": "garage",
    "cover.gate": "gate",
    "cover.shade": "shade",
    "cover.blind": "blind",
}


def _asks(*buttons: dict[str, Any]) -> Any:
    call = (
        f"[].concat.apply([], input.map(itemsOf)).map((i) => needsSecondTap(i.action, "
        f"(id) => id in {json.dumps(CLASSES)} ? {json.dumps(CLASSES)}[id] : null))"
    )
    return _run("LovelaceLayout.js", call, buttons)


def test_what_unlocks_opens_or_disarms_asks_for_a_second_tap() -> None:
    area = {"area_id": "hall"}
    assert (
        _asks(
            _button("lock.unlock", area),
            _button("lock.open", {"entity_id": "lock.a"}),
            _button("alarm_control_panel.alarm_disarm", area),
            _button("cover.open_cover", area),
            _button("cover.toggle", {"entity_id": "cover.shade", **area}),
            _button("cover.open_cover", {"entity_id": ["cover.shade", "cover.garage"]}),
            _button("cover.set_cover_position", {"entity_id": "cover.gate"}),
            _button("cover.open_cover", {"entity_id": "cover.not_loaded"}),
            _button("cover.open_cover", data={"entity_id": "cover.gate"}),
            _button("cover.open_cover", {"entity_id": "cover.without_a_class"}),
            _button("cover.open_cover", data=area),
            _button("cover.open_cover", {"entity_id": "cover.shade"}, data={"label_id": "x"}),
            _button("cover.open_cover", {"entity_id": "group.doors"}),
            _button("homeassistant.toggle", {"entity_id": "group.doors"}),
            _button("homeassistant.toggle", {"entity_id": ["light.a", "lock.a"]}),
            _button("homeassistant.toggle", area),
            _button("homeassistant.toggle", {"entity_id": "cover.garage"}),
            _button("light.turn_on", area, confirmation={"text": "Sure?"}),
        )
        == [True] * 18
    )


def test_other_buttons_work_at_the_first_tap() -> None:
    area = {"area_id": "hall"}
    assert (
        _asks(
            _button("light.turn_on", area),
            _button("lock.lock", area),
            _button("alarm_control_panel.alarm_arm_away", area),
            _button("cover.close_cover", area),
            _button("cover.stop_cover", area),
            _button("cover.open_cover", {"entity_id": ["cover.shade", "cover.blind"]}),
            _button("homeassistant.toggle", {"entity_id": "light.a"}),
            _button("script.good_night"),
            _button("light.turn_on", area, confirmation=False),
        )
        == [False] * 9
    )


def test_the_button_waits_for_the_second_tap() -> None:
    """Three unlocks in one run, each with a double-tap first, then a tap that came too late."""
    qml = (NATIVE / "SceneTile.qml").read_text(encoding="utf-8")
    tapped = re.search(r"^    onTapped: \{\n(.*?)^    \}$", qml, re.M | re.S)
    assert tapped
    script = f"""
        var clock = 1e6, calls = 0, armed = false, armedAt = 0, flash, allOff = false;
        Date.now = () => clock;
        const LovelaceLayout = {{ needsSecondTap: () => true }}, classOf = null, out = [];
        const disarm = {{ restart() {{}} }}, unflash = {{ restart() {{}} }};
        const Ha = {{ callService: () => ++calls }}, sent = () => {{}};
        const cfg = {{ action: {{ domain: "lock", service: "unlock" }} }};
        function tap(ms) {{ clock += ms; (function () {{ {tapped[1]} }})(); out.push(calls); }}
        for (let i = 0; i < 3; i++) {{ tap(5000); tap(100); tap(900); }}
        tap(5000); armed = false; tap(4000);
        console.log(JSON.stringify(out));"""
    assert _node(script, None) == [0, 0, 1, 1, 1, 2, 2, 2, 3, 3, 3]


@pytest.mark.parametrize("target", ["cover.gate", ["cover.gate"], {"entity_id": "cover.gate"}])
def test_a_layout_from_before_asks_too(target: object) -> None:
    action = {"domain": "cover", "service": "open_cover", "data": None, "target": target}
    assert _run("LovelaceLayout.js", "needsSecondTap(input, () => 'gate')", action) is True


def test_a_cover_without_a_class_has_none() -> None:
    qml = (NATIVE / "SceneTile.qml").read_text(encoding="utf-8")
    found = re.search(r"function classOf\(id\) .*", qml)
    assert found
    script = f"""const states = {{ a: {{ attributes: {{ device_class: "gate" }} }}, b: {{ attributes: {{}} }}, c: {{}} }};
        const Ha = {{ get: (id) => states[id] || null }}; {found[0]}
        console.log(JSON.stringify(["a", "b", "c", "d"].map(classOf)));"""
    assert _node(script, None) == ["gate", None, None, None]
