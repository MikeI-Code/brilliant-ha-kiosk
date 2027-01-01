"""A switch in Home Assistant for each page of the dashboard, and Start tab as a list of the tabs.

The screen writes the dashboard to layout-cache.json whenever it reads a new one, with the name of
each page (nameTabs in native/LovelaceLayout.js). The MQTT service makes the switches from that file.
"""

from __future__ import annotations

import json
import os
import time
import types
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from tests.test_kiosk_discovery_withdraw import NODE
from tests.test_kiosk_ha_settings import OFFICE, _change, _overrides, _panel, _send, _state
from tests.test_kiosk_hardening import _node
from tests.test_kiosk_hide_tabs import LAYOUT_JS, _screen, needs_node
from tests.test_kiosk_overrides import mqtt_mod  # noqa: F401  (fixture)
from tests.test_kiosk_settings_in_home_assistant import (
    _deliver,
    _entity,
    _to_panel,
    expected_lingering_timers,  # noqa: F401  (fixture)
    mod,  # noqa: F401  (fixture)
)

PAGES = {
    "home": "Home",
    "music": "Music",
    "cameras": "Cameras",
    "garden": "Garden",
    "küche": "Küche",
}
KINDS = {"music": "music", "cameras": "camera"}
KITCHEN = "page_d4b04d033b0e"  # küche: a topic of MQTT discovery is ASCII


class Dashboard:
    """The file the screen writes. Each writing is a new one for the service, as on the panel."""

    def __init__(self, path: Path) -> None:
        self.path, self.at = path, 1_000_000_000

    def write(self, pages: dict[str, str]) -> None:
        made = [
            {"tab": tab, "title": title, "kind": KINDS.get(tab, "")} for tab, title in pages.items()
        ]
        self.text(json.dumps({"pages": made}))

    def text(self, text: str) -> None:
        self.path.write_text(text, encoding="utf-8")
        self.at += 1
        os.utime(self.path, (self.at, self.at))


def _with_pages(module: types.ModuleType, tmp_path: Path, pages: dict[str, str] | None) -> Any:
    module.PAGES = str(tmp_path / "layout-cache.json")
    (tmp_path / "kiosk.env").write_text("LAYOUT_DASHBOARD=panel-layout\n")
    dashboard = Dashboard(tmp_path / "layout-cache.json")
    if pages is not None:
        dashboard.write(pages)
    k = _panel(module, tmp_path, OFFICE)
    k.dashboard = dashboard
    k._poll_settings()
    return k


@pytest.fixture
def panel(mqtt_mod: types.ModuleType, tmp_path: Path) -> Any:  # noqa: F811
    return _with_pages(mqtt_mod, tmp_path, PAGES)


def _switches(k: Any) -> set[str]:
    return {key for key in k.offered if key.startswith("page_")}


def _published(k: Any) -> dict[str, dict[str, Any]]:
    """What was said of the page switches since the last call: {} for one that is withdrawn."""
    start, end = f"homeassistant/switch/{k.node}/", "/config"
    found = {
        topic[len(start) : -len(end)]: json.loads(payload) if payload else {}
        for topic, payload, _retain in k.c.published
        if topic.startswith(f"{start}page_") and topic.endswith(end)
    }
    k.c.published.clear()
    return found


def test_each_page_without_a_setting_of_its_own_has_a_switch_that_is_on(panel: Any) -> None:
    assert _switches(panel) == {"page_home", "page_garden", KITCHEN}
    assert {panel.last[key] for key in _switches(panel)} == {"ON"}
    panel.publish_discovery()
    configs = _published(panel)
    assert {c["name"] for c in configs.values()} == {"Home tab", "Garden tab", "Küche tab"}
    for key, config in configs.items():
        assert config["entity_category"] == "config"
        assert config["command_topic"] == f"{panel.base}/{key}/set"
        assert key.isascii()
    panel._poll_settings()
    said = json.loads(panel.last["page_garden/attributes"])
    assert said["explanation"] == "Shows the page Garden of the dashboard on the panel's screen."


@pytest.mark.parametrize(
    ("before", "key", "payload", "after"),
    [
        ("", "page_garden", "OFF", "garden"),
        ("office", "page_garden", "off", "office,garden"),
        ("Office, Garden ,,pool", "page_garden", "ON", "Office,pool"),  # typed by hand
        ("garden", "page_garden", "ON", ""),
        ("garden", KITCHEN, "OFF", "garden,küche"),
    ],
)
def test_a_switch_changes_its_own_page_and_leaves_the_others(
    panel: Any, before: str, key: str, payload: str, after: str
) -> None:
    panel.kiosk_env.write_text(f"LAYOUT_DASHBOARD=panel-layout\nHIDDEN_PAGES='{before}'\n")
    assert _state(panel, key) == ("OFF" if payload == "ON" else "ON")
    _send(panel, key, payload)
    assert _overrides(panel) == {"HIDDEN_PAGES": after}
    assert panel.last[key] == payload.upper()
    assert _change(panel) == ("applied", key, None)
    assert panel.mod.restarts == []  # the screen reads the file by itself
    _send(panel, key, payload)
    assert _change(panel) == ("unchanged", key, None)


def test_what_is_no_switch_command_or_no_page_changes_nothing(panel: Any) -> None:
    _send(panel, "page_garden", "garden,home")
    assert _change(panel) == ("refused", "page_garden", "not_an_option")
    for key in ("page_attic", "page_music", "hidden_pages", "tab_order"):
        _send(panel, key, "OFF")
    assert _change(panel)[1] == "page_garden"
    assert _overrides(panel) == {}


def test_the_switches_follow_the_dashboard(panel: Any) -> None:
    panel._poll_settings()
    assert _published(panel) == {}  # nothing new, nothing said
    _send(panel, "page_garden", "OFF")
    panel.dashboard.write({"home": "Home", "garden": "Yard", "pool": "Pool"})
    panel._poll_settings()
    said = _published(panel)
    assert said.pop(KITCHEN) == {}  # gone
    assert {key: config["name"] for key, config in said.items()} == {
        "page_home": "Home tab",
        "page_garden": "Yard tab",  # another title, the same page
        "page_pool": "Pool tab",
    }
    assert (panel.last["page_pool"], panel.last["page_garden"]) == ("ON", "OFF")
    panel.dashboard.write({"home": "Home"})
    panel._poll_settings()
    panel.dashboard.write({"home": "Home", "garden": "Garden"})
    assert _state(panel, "page_garden") == "OFF"  # it is back, and as it was left


@pytest.mark.parametrize(
    "trouble", ["", '{"pages": [{"tab"', '{"pages": [{"title": "Old"}]}', "[]", "gone"]
)
def test_no_switch_goes_away_because_the_pages_cannot_be_read(panel: Any, trouble: str) -> None:
    before = _switches(panel)
    panel.c.published.clear()
    if trouble == "gone":
        panel.dashboard.path.unlink()
    else:
        panel.dashboard.text(trouble)
    panel._poll_settings()
    panel.publish_discovery()
    assert set(_published(panel)) == before
    assert _switches(panel) == before


def test_no_switch_goes_away_while_the_settings_file_cannot_be_read(panel: Any) -> None:
    before = _switches(panel)
    panel.kiosk_env.unlink()
    panel._poll_settings()
    assert _switches(panel) == before


def test_a_page_that_went_while_the_service_was_off_loses_its_switch(panel: Any) -> None:
    panel.c.published.clear()
    panel.pages, panel.pages_seen = None, None  # as after a restart
    panel.dashboard.path.unlink()
    panel.publish_discovery()
    assert _published(panel) == {}  # not known yet: nothing is taken away
    panel.dashboard.write({"home": "Home", "garden": "Garden"})
    panel.publish_discovery()
    said = _published(panel)
    assert said.pop(KITCHEN) == {}
    assert set(said) == {"page_home", "page_garden"}
    assert all(said.values())


@pytest.mark.parametrize(
    "during", ["music_tab", "photo_secs"]
)  # before Start tab is said, and after
@pytest.mark.parametrize("before", [None, {"home": "Home", "pool": "Pool"}])
def test_pages_that_come_while_everything_is_announced_get_their_switches(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    before: dict[str, str] | None,
    during: str,
) -> None:
    """At the first start of a new version, the screen writes its pages while the connection to MQTT
    is made, and that thread says every entity. The other one looks for pages once a second."""
    k = _with_pages(mqtt_mod, tmp_path, before)
    k.c.published.clear()
    config = k._cfg

    def cfg(component: str, key: str, extra: dict[str, Any]) -> None:
        config(component, key, extra)
        if key == during:
            k.dashboard.write({"home": "Home", "garden": "Garden"})
            k._poll_settings()
            assert 0 < k.look_again - time.time() <= 1  # soon, and not when something else happens

    k._cfg = cfg
    k.publish_discovery()
    del k._cfg
    k._poll_settings()
    start = [p for topic, p, _ in k.c.published if topic.endswith("/start_tab/config")][-1]
    assert json.loads(start)["options"] == ["First tab", "Home", "Garden", "Security", "Capture"]
    said = _published(k)
    assert said.pop("page_pool", {}) == {}
    assert set(said) == {"page_home", "page_garden"}
    assert all(said.values())
    assert k.last["page_garden"] == "ON"


def test_a_panel_without_a_dashboard_has_no_page_switches(panel: Any) -> None:
    panel.kiosk_env.write_text("TEXT_SCALE=1.0\n")
    panel.c.published.clear()
    panel._poll_settings()
    assert _switches(panel) == set()
    assert set(map(str, _published(panel).values())) == {"{}"}
    assert panel.offered["start_tab"].options == ("first_tab", "security", "capture")


def test_start_tab_offers_every_tab_once(panel: Any) -> None:
    start = panel.offered["start_tab"]
    assert start.options == ("first_tab", *PAGES, "security", "capture")
    assert start.names == ("First tab", *PAGES.values(), "Security", "Capture")
    panel.dashboard.write({"security-2": "Security", "a": "Room", "b": "Room", "c": "First tab"})
    panel._poll_settings()
    names = panel.offered["start_tab"].names
    assert names == (
        "First tab",
        "Security",
        "Room",
        "Room (b)",
        "First tab (c)",
        "Security (security)",
        "Capture",
    )


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("garden", "garden"),
        (" Küche ", "küche"),
        ("Capture", "capture"),
        ("attic", "first_tab"),  # no such tab: the first one opens
        ("", "first_tab"),
        ("first_tab", "first_tab"),
    ],
)
def test_start_tab_shows_what_opens(panel: Any, written: str, shown: str) -> None:
    panel.kiosk_env.write_text(f"LAYOUT_DASHBOARD=panel-layout\nSTART_TAB='{written}'\n")
    assert _state(panel, "start_tab") == shown


def test_start_tab_takes_a_page_that_is_there(panel: Any) -> None:
    for payload, value in (("garden", "garden"), ("küche", "küche"), ("first_tab", "")):
        _send(panel, "start_tab", payload)
        assert _overrides(panel) == {"START_TAB": value}
        assert panel.last["start_tab"] == payload
    _send(panel, "start_tab", "attic")
    assert _change(panel) == ("refused", "start_tab", "not_an_option")


def test_start_tab_is_said_again_when_a_page_has_another_title(
    panel: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its state stays the same word, and Home Assistant shows another title for it: once right away,
    and once when Home Assistant has surely taken the new options."""
    now = [1000.0]
    monkeypatch.setattr(panel.mod.time, "time", lambda: now[0])
    _send(panel, "start_tab", "garden")

    def said() -> list[str]:
        panel.c.published.clear()
        panel._poll_settings()
        return [p for topic, p, _retain in panel.c.published if topic == f"{panel.base}/start_tab"]

    panel.resend_at = 0.0
    assert said() == []
    panel.dashboard.write({"home": "Home", "garden": "Yard"})
    assert said() == ["garden"]
    assert said() == []
    now[0] += panel.mod.RESEND_SECS
    assert said() == ["garden"]
    assert said() == []


# ---------------------------------------------------------------- the screen and the service agree

ODD = [
    "Garden (back)",
    " Living  room ",
    "küche_und-bad",
    "ÄÖ",
    "a\tb",
    "--",
    "",
    "First_Tab",
    "1",
    "☀ Sun",
    "x.y/z",
]


@needs_node
def test_both_make_the_same_name_of_a_text(mqtt_mod: types.ModuleType) -> None:  # noqa: F811
    script = LAYOUT_JS.replace(".pragma library", "") + (
        f"\nconsole.log(JSON.stringify([{json.dumps(ODD)}.map(tabName), OWN_TABS]));"
    )
    names, own = _node(script)
    assert [mqtt_mod.tab_name(text) for text in ODD] == names
    assert mqtt_mod.FIRST_TAB not in names
    assert own == list(mqtt_mod.OWN_TABS)


@needs_node
def test_a_switch_takes_the_page_it_says_off_the_screen(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """From the dashboard to the file, the switch, the setting, and back to the screen."""
    views = [
        {"title": "Home", "path": "home", "cards": []},
        {"title": "Lights", "cards": []},
        {"title": "Lights", "cards": []},
        {"title": "Security", "cards": []},
        {"title": "Music", "cards": []},  # MUSIC_TAB goes by the URL, and this one has none
        {"title": "Küche & Bad", "cards": []},
    ]
    own = [  # these have the switches Music tab and Cameras tab
        {"title": "Songs", "path": "sonos", "cards": []},
        {"title": "Doors", "path": "camera", "cards": []},
    ]
    k = _with_pages(mqtt_mod, tmp_path, None)
    k.dashboard.text(json.dumps(_screen("out = made;", views + own)))
    k._poll_settings()
    titles = [view["title"] for view in views]
    switches = [s for s in k.offered.values() if s.reader == "page"]
    assert [s.name for s in switches] == [f"{title} tab" for title in titles]
    for at, s in enumerate(switches):
        _send(k, s.key, "OFF")
        over = Path(mqtt_mod.OVERRIDES).read_text(encoding="utf-8")
        shown = _screen(
            f'files["overrides.env"] = {json.dumps(over)}; readHere(); out = titles();', views
        )
        assert shown == [*titles[:at], *titles[at + 1 :], "Security", "Capture"], s.name
        _send(k, s.key, "ON")


# ---------------------------------------------------------------- in Home Assistant itself


async def test_home_assistant_has_the_switches_and_the_list(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    sun = {**PAGES, "sun": 'Sun ☀️ 🌻 "{{ x }}"'}
    k = _with_pages(mod, tmp_path, sun)
    k.publish_discovery()
    await _deliver(hass, k)
    k.c.publish(f"{k.base}/availability", "online", retain=True)
    k._poll_settings()
    await _deliver(hass, k)
    garden, start = _entity(hass, "switch", "page_garden"), _entity(hass, "select", "start_tab")
    assert hass.states.get(garden).state == "on"
    assert hass.states.get(garden).attributes["friendly_name"].endswith("Garden tab")
    assert hass.states.get(_entity(hass, "switch", KITCHEN)).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": garden}, blocking=True)
    assert await _to_panel(hass, mqtt_mock, k) == [f"{k.base}/page_garden/set"]
    assert hass.states.get(garden).state == "off"
    assert _overrides(k) == {"HIDDEN_PAGES": "garden"}

    assert hass.states.get(start).state == "First tab"
    assert hass.states.get(start).attributes["options"] == [
        "First tab",
        *sun.values(),
        "Security",
        "Capture",
    ]
    for option, written in ((sun["sun"], "sun"), ("Küche", "küche"), ("Garden", "garden")):
        await hass.services.async_call(
            "select", "select_option", {"entity_id": start, "option": option}, blocking=True
        )
        await _to_panel(hass, mqtt_mock, k)
        assert hass.states.get(start).state == option
        assert _overrides(k)["START_TAB"] == written

    # The page gets another title, and another page goes.
    k.dashboard.write({"home": "Home", "garden": "Yard"})
    k._poll_settings()
    await _deliver(hass, k)
    k.resend_at = 1.0  # RESEND_SECS later
    k._poll_settings()
    await _deliver(hass, k)
    assert hass.states.get(garden).attributes["friendly_name"].endswith("Yard tab")
    assert hass.states.get(garden).state == "off"
    assert hass.states.get(start).state == "Yard"
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("switch", "mqtt", f"{NODE}_{KITCHEN}") is None
    assert registry.async_get_entity_id("switch", "mqtt", f"{NODE}_page_home")
