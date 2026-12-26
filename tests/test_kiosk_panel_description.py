"""What a panel tells Home Assistant about itself: its generation, gangs, model and dashboard.

Plain pytest: MQTT is a stand-in, nothing of a panel is read.
"""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import DIMMER
from tests.test_kiosk_ha_settings import _panel
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)


@pytest.fixture
def panel(mqtt_mod: types.ModuleType, tmp_path: Path) -> Any:  # noqa: F811
    return _panel(mqtt_mod, tmp_path, {"gangbox_peripheral_0": DIMMER})


@pytest.mark.parametrize(("most", "generation"), [("15", "i.MX6"), ("1023", "i350")])
def test_the_panel_says_which_generation_it_is(
    panel: Any, tmp_path: Path, most: str, generation: str
) -> None:
    panel.mod.BL = str(tmp_path)
    (tmp_path / "max_brightness").write_text(most)
    panel._poll_display()
    assert panel.last["panel_generation"] == generation


def test_the_panel_says_whether_it_measures_how_strong_a_movement_is(panel: Any) -> None:
    def said(faceplate: dict[str, str]) -> Any:
        panel.motion_until = 0.0
        panel.control.variables = lambda _peripheral: faceplate
        panel._poll_motion()
        return json.loads(panel.last["panel_generation/attributes"])["motion_strength"]

    assert said({"movement_detected": "0", "enable_pir_motion_score": "1"}) is True
    assert said({"movement_detected": "0", "enable_pir_motion_score": "0"}) is False


def test_the_panel_says_how_many_wired_switches_it_has(panel: Any) -> None:
    """One gang box each, also for a load Brilliant keeps always on; none on a panel that plugs in."""

    def said(peripherals: set[str]) -> Any:
        panel.peripherals = peripherals
        panel.last.pop("panel_generation/attributes", None)
        panel._publish_panel()
        return json.loads(panel.last["panel_generation/attributes"]).get("gangs")

    assert said({"gangbox_peripheral_0", "gangbox_peripheral_1", "faceplate_peripheral"}) == 2
    assert said({"faceplate_peripheral", "hardware_peripheral"}) == 0
    assert said(set()) is None  # not read yet: nothing is said


@pytest.mark.parametrize(
    ("generation", "gangs", "model"),
    [
        ("i350", 3, "2nd Gen 3-Switch Panel"),
        ("i.MX6", 1, "1st Gen 1-Switch Panel"),
        ("i.MX6", 0, "1st Gen Plug-In"),  # nothing wired to it: it plugs in
        ("i350", 0, "2nd Gen PoE 2-Switch Panel"),  # or is fed by its network cable
    ],
)
def test_the_panel_says_what_brilliant_calls_it(
    panel: Any, generation: str, gangs: int, model: str
) -> None:
    assert panel.mod.panel_model(generation, gangs) == model


def test_the_panel_says_its_model_and_the_dashboard_its_screens_come_from(panel: Any) -> None:
    def said(dashboard: str | None) -> dict[str, Any]:
        panel.env = {**panel.env, "LAYOUT_DASHBOARD": dashboard}
        panel.peripherals = {"gangbox_peripheral_0", "gangbox_peripheral_1"}
        panel.last.pop("panel_generation/attributes", None)
        panel._publish_panel()
        return json.loads(panel.last["panel_generation/attributes"])

    first = said("panel-office")
    assert first["dashboard"] == "panel-office"
    assert first["model"] == panel.mod.panel_model(panel.generation, 2)
    assert (
        said("panel-office; rm -rf /")["dashboard"] == "panel-office"
    )  # a dashboard's path and no more
    assert "dashboard" not in said(None)
    assert "dashboard" not in said("")
    panel.env = {**panel.env, "KIOSK_MODE": " Web "}  # Home Assistant's own pages instead
    assert "dashboard" not in said("panel-office")


@pytest.mark.parametrize(
    ("env", "facts"),
    [
        ({}, {"load_entities": []}),
        (
            {"WEATHER_FX": "sky", "SECURITY_TAB": "1", "SECURITY_ACCESS": "view"},
            {"load_entities": []},
        ),
        ({"WEATHER_FX": "off"}, {"load_entities": [], "weather_sky": "off"}),
        ({"SECURITY_TAB": "0"}, {"load_entities": [], "security_tab": "off"}),
        (
            {"SECURITY_ACCESS": "off"},
            {"load_entities": [], "security": "off", "security_tab": "off"},
        ),
        (
            {"SECURITY_DEVICES": "Unit 2B Door, alarm"},
            {"load_entities": [], "security_devices": ["unit 2b door", "alarm"]},
        ),
        (
            {"LOAD_ENTITY": "light.a", "LOAD_ENTITIES": "light.a,,light.b, no entity"},
            {"load_entities": ["light.a", "light.b"]},
        ),
    ],
)
def test_the_panel_says_what_else_its_screens_go_by(
    panel: Any, env: dict[str, str], facts: dict[str, Any]
) -> None:
    panel.env = env
    panel._publish_panel()
    said = json.loads(panel.last["panel_generation/attributes"])
    known = ("load_entities", "weather_sky", "security", "security_tab", "security_devices")
    assert {key: said[key] for key in known if key in said} == facts
