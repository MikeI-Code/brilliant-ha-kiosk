"""The panel's screens made from a Home Assistant dashboard (native/LovelaceLayout.mjs), what its
buttons do, and the weather note (native/WeatherNote.mjs).

Both files are plain JavaScript and run here in node. The QML is only read.
"""

from __future__ import annotations

import ast
import json
import re
import time
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_qml_env import NATIVE, _function, _node, needs_node

ROOT = Path(__file__).resolve().parent.parent
pytestmark = needs_node


def _run(file: str, call: str, data: object) -> Any:
    """``call`` (JavaScript, with ``input``) after the functions of ``file``."""
    source = (NATIVE / file).read_text(encoding="utf-8").replace("export function", "function")
    read = 'var input = JSON.parse(require("fs").readFileSync(0, "utf8"));\n'
    return _node(f"{source}\n{read}console.log(JSON.stringify({call}));", data)


def _items(*cards: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = _run(
        "LovelaceLayout.mjs", "[].concat.apply([], input.map(itemsOf))", cards
    )
    return found


def _button(action: str, target: object = None, **more: Any) -> dict[str, Any]:
    tap = {"action": "perform-action", "perform_action": action, **more}
    if target is not None:
        tap["target"] = target
    return {"type": "button", "name": "Go", "tap_action": tap}


# ---------- tiles ----------
@pytest.mark.parametrize(
    ("entity", "kind", "size"),
    [
        ("light.a", "light", "half"),
        ("switch.a", "switch", "half"),
        ("input_boolean.a", "switch", "half"),
        ("cover.a", "cover", "half"),
        ("valve.a", "cover", "half"),
        ("lock.a", "lock", "quarter"),
        ("humidifier.a", "fan", "half"),
        ("input_number.a", "number", "half"),
        ("select.a", "select", "half"),
        ("script.a", "scene", "quarter"),
        ("input_button.a", "scene", "quarter"),
        ("climate.a", "climate", "half"),
        ("camera.a", "camera", "full"),
        ("media_player.a", "media", "full"),
        ("binary_sensor.a", "binary", "half"),
        ("sensor.a", "sensor", "third"),
        ("person.a", "sensor", "third"),
    ],
)
def test_the_kind_and_width_of_a_tile_follow_its_entity(entity: str, kind: str, size: str) -> None:
    (item,) = _items({"type": "tile", "entity": entity, "icon": "mdi:star"})
    assert (item["type"], item["entity"], item["icon"], item["size"]) == (
        kind,
        entity,
        "star",
        size,
    )


@pytest.mark.parametrize(
    ("columns", "size"),
    [("full", "full"), (12, "full"), (11, "half"), (6, "half"), (4, "third"), (3, "quarter")],
)
def test_a_width_chosen_in_the_editor_counts(columns: object, size: str) -> None:
    card = {"type": "tile", "entity": "light.a", "grid_options": {"columns": columns}}
    assert _items(card)[0]["size"] == size


def test_cards_that_hold_others_are_opened_and_unknown_ones_left_out() -> None:
    items = _items(
        {
            "type": "entities",
            "entities": ["light.a", {"entity": "switch.b", "name": "B"}, {"type": "divider"}],
        },
        {"type": "vertical-stack", "cards": [{"type": "grid", "cards": [{"entity": "fan.c"}]}]},
        {"type": "picture-entity", "entity": "camera.d"},
        {"type": "markdown", "content": "hello"},
    )
    assert [item["entity"] for item in items] == ["light.a", "switch.b", "fan.c", "camera.d"]
    assert items[1]["name"] == "B"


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
        "var Ha = {}, _svc = {}, sent; function send(m) { sent = m; return 1; }\n"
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
        "var _svc = {}, sent; function send(m) { sent = m; return 1; }\n"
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


def test_a_confirmation_in_the_dashboard_is_kept() -> None:
    text = {"confirmation": {"text": "Sure?"}}
    scene = {
        "type": "button",
        "entity": "script.a",
        "tap_action": {"action": "toggle", "confirmation": True},
    }
    items = _items(
        _button("cover.open_cover", {"entity_id": "cover.garage"}, **text),
        _button("script.a", confirmation=False),
        scene,
        {"type": "button", "entity": "script.a"},
    )
    assert [item.get("confirm", False) for item in items] == [True, False, True, False]


@pytest.mark.parametrize(
    ("action", "entity", "twice"),
    [
        ("lock.unlock", "lock.front", True),
        ("lock.open", "lock.front", True),
        ("lock.lock", "lock.front", False),
        ("cover.open_cover", "cover.garage", True),
        ("cover.toggle", ["cover.blind", "cover.gate"], True),
        ("cover.stop_cover", "cover.garage", False),
        ("cover.open_cover", "cover.blind", False),
        ("light.turn_on", "light.a", False),
    ],
)
def test_a_button_that_opens_a_way_in_takes_two_taps_like_its_tile(
    action: str, entity: object, twice: bool
) -> None:
    (item,) = _items(_button(action, {"entity_id": entity}))
    classes = '{"cover.garage": "garage", "cover.gate": "gate", "cover.blind": "blind"}'
    call = f"guarded(input, function (e) {{ return ({classes})[e]; }})"
    assert _run("LovelaceLayout.mjs", call, item["action"]) is twice


def test_the_tile_asks_for_the_second_tap_before_it_sends_anything() -> None:
    tile = (NATIVE / "SceneTile.qml").read_text(encoding="utf-8")
    tapped = tile[tile.index("onTapped: {") : tile.index("Timer { id: unflash")]
    first = "if (!armed && twice()) { armed = true; disarm.restart(); return; }"
    assert tapped.index(first) < tapped.index("sent(")
    assert "return allOff || !!cfg.confirm || LovelaceLayout.guarded(cfg.action," in tile


# ---------- a whole dashboard ----------
def test_the_example_layout_survives_the_way_to_home_assistant_and_back() -> None:
    """scripts/publish_layout.py makes the dashboard that the panels then read."""
    source = ast.parse((ROOT / "scripts" / "publish_layout.py").read_text(encoding="utf-8"))
    keep = [n for n in source.body if isinstance(n, ast.FunctionDef | ast.Assign)]
    keep = [
        n for n in keep if not (isinstance(n, ast.Assign) and ast.unparse(n).startswith("ROOT"))
    ]
    scope: dict[str, Any] = {"re": re}
    exec(compile(ast.Module(list(keep), []), "publish_layout.py", "exec"), scope)  # noqa: S102
    layout = json.loads((NATIVE / "layout.example.json").read_text(encoding="utf-8"))
    back = _run("LovelaceLayout.mjs", "convert(input, String)", scope["to_lovelace"](layout))
    assert (back["weather"], back["insideTemp"]) == (layout["weather"], layout["insideTemp"])

    def shape(pages: list[dict[str, Any]]) -> list[Any]:
        return [
            (
                page["title"],
                page["icon"],
                [s["entity"] for s in page.get("speakers", [])],
                [
                    (
                        s.get("title", ""),
                        s.get("hideWhenEmpty", False),
                        *((i["type"], i.get("entity"), i.get("name")) for i in s.get("items", [])),
                    )
                    for s in page.get("sections", [])
                ],
            )
            for page in pages
        ]

    assert shape(back["pages"]) == shape(layout["pages"])


# ---------- the weather note ----------
def _hours(*conditions: str, rain: dict[int, int] | None = None) -> list[dict[str, Any]]:
    """An hourly forecast from 10 in the morning, in the panel's own time zone."""
    start = time.mktime((2026, 6, 1, 10, 0, 0, 0, 0, -1))
    return [
        {
            "datetime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start + 3600 * n)),
            "condition": condition,
            "precipitation_probability": (rain or {}).get(n, 0),
        }
        for n, condition in enumerate(conditions)
    ]


@pytest.mark.parametrize(
    ("hours", "now", "note"),
    [
        (_hours("rainy", "rainy", "cloudy"), "rainy", "Rain until about 12 PM"),
        (_hours("snowy", "snowy"), "snowy", "Snow for the next 2 hours"),
        (_hours("sunny", "sunny", "sunny", "lightning"), "sunny", "Storms from 1 PM"),
        (_hours("rainy", "sunny"), "cloudy", "Rain starting soon"),
        (_hours("cloudy", "cloudy", rain={1: 60}), "cloudy", "Rain from 11 AM"),
        (_hours("cloudy", "cloudy", rain={1: 59}), "cloudy", ""),
        (_hours(*["sunny"] * 12, "rainy"), "sunny", ""),  # not within the 12 hours it looks at
        ([], "rainy", ""),
    ],
)
def test_the_weather_note(hours: list[dict[str, Any]], now: str, note: str) -> None:
    assert _run("WeatherNote.mjs", f"note(input, {json.dumps(now)}, 12)", hours) == note
