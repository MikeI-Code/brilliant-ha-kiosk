"""The switch for each dashboard page in Home Assistant, and the options of Nav start.

The screen writes the dashboard to layout-cache.json whenever it reads a new one, with the name and the
setting of each page (nameNavItems in native/LovelaceLayout.js). The MQTT service makes the switches from that file.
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
from pybrilliantkiosk.env import _PAGE_KEY_RE
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from tests.test_kiosk_discovery_withdraw import NODE
from tests.test_kiosk_ha_settings import OFFICE, _change, _overrides, _panel, _send, _state
from tests.test_kiosk_hardening import _node
from tests.test_kiosk_navigation import LAYOUT_JS, _screen, needs_node
from tests.test_kiosk_overrides import _setup_tool, mqtt_mod  # noqa: F401  (fixture)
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
KITCHEN = "k_ufc_che_page"  # küche: MQTT discovery topics must be ASCII
BAD_SETTING = '{"pages": [{"name": "x", "title": "X", "setting": "HA_URL"}]}'  # not a page setting
SWITCHES = {"home_page", "music_page", "cameras_page", "garden_page", KITCHEN}


class Dashboard:
    """The file that the screen writes. Each write gets a new modification time, as on the panel."""

    def __init__(self, path: Path) -> None:
        self.path, self.at = path, 1_000_000_000

    def write(self, pages: dict[str, str]) -> None:
        made = [
            {
                "name": name,
                "title": title,
                "setting": name.upper().replace("Ü", "_UFC_").replace("-", "_") + "_PAGE",
            }
            for name, title in pages.items()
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
    return {key for key in k.offered if key.endswith("_page")}


def _shown(k: Any, views: list[dict[str, Any]]) -> Any:
    """The titles of the nav items on the screen, with the settings that the service saved."""
    over = json.dumps(Path(k.mod.OVERRIDES).read_text(encoding="utf-8"))
    return _screen(f'files["overrides.env"] = {over}; readHere(); out = titles();', views)


def _published(k: Any) -> dict[str, dict[str, Any]]:
    """The page switches published since the last call. {} means that the switch was removed."""
    start, end = f"homeassistant/switch/{k.node}/", "/config"
    found = {
        topic[len(start) : -len(end)]: json.loads(payload) if payload else {}
        for topic, payload, _retain in k.c.published
        if topic.startswith(start) and topic.endswith(f"_page{end}")
    }
    k.c.published.clear()
    return found


def test_each_page_has_a_switch_that_is_on_by_default(panel: Any) -> None:
    assert _switches(panel) == SWITCHES
    assert {panel.last[key] for key in _switches(panel)} == {"ON"}
    panel.publish_discovery()
    configs = _published(panel)
    assert {c["name"] for c in configs.values()} == {f"{title} page" for title in PAGES.values()}
    for key, config in configs.items():
        assert config["entity_category"] == "config"
        assert config["command_topic"] == f"{panel.base}/{key}/set"
        assert key.isascii()
    panel._poll_settings()
    said = json.loads(panel.last["garden_page/attributes"])
    assert said["explanation"] == "Shows the dashboard page Garden on the panel."


@pytest.mark.parametrize(
    ("before", "key", "payload", "after"),
    [
        ("", "garden_page", "OFF", {"GARDEN_PAGE": "0"}),
        ("OFFICE_PAGE=0", "garden_page", "off", {"GARDEN_PAGE": "0"}),
        ("GARDEN_PAGE=0", "garden_page", "ON", {"GARDEN_PAGE": "1"}),
        ("GARDEN_PAGE=off", "garden_page", "ON", {"GARDEN_PAGE": "1"}),
        ("GARDEN_PAGE=0", KITCHEN, "OFF", {"K_UFC_CHE_PAGE": "0"}),
    ],
)
def test_a_switch_changes_only_its_own_page(
    panel: Any, before: str, key: str, payload: str, after: dict[str, str]
) -> None:
    panel.kiosk_env.write_text(f"LAYOUT_DASHBOARD=panel-layout\n{before}\n")
    assert _state(panel, key) == ("OFF" if payload == "ON" else "ON")
    _send(panel, key, payload)
    assert _overrides(panel) == after
    assert panel.last[key] == payload.upper()
    assert _change(panel) == ("applied", key, None)
    assert panel.mod.restarts == []  # the screen reads the file again without a restart
    _send(panel, key, payload)
    assert _change(panel) == ("unchanged", key, None)


def test_invalid_commands_and_unknown_pages_are_ignored(panel: Any) -> None:
    _send(panel, "garden_page", "garden,home")
    assert _change(panel) == ("refused", "garden_page", "not_an_option")
    for key in ("attic_page", "music_tab"):
        _send(panel, key, "OFF")
    assert _change(panel)[1] == "garden_page"
    assert _overrides(panel) == {}


def test_switches_are_added_and_removed_with_the_pages(panel: Any) -> None:
    panel._poll_settings()
    assert _published(panel) == {}  # no change, so nothing is published
    _send(panel, "garden_page", "OFF")
    panel.dashboard.write({"home": "Home", "garden": "Yard", "pool": "Pool"})
    panel._poll_settings()
    said = _published(panel)
    for key in ("music_page", "cameras_page", KITCHEN):
        assert said.pop(key) == {}  # the page was deleted
    assert {key: config["name"] for key, config in said.items()} == {
        "home_page": "Home page",
        "garden_page": "Yard page",  # the same page with a new title
        "pool_page": "Pool page",
    }
    assert (panel.last["pool_page"], panel.last["garden_page"]) == ("ON", "OFF")
    panel.dashboard.write({"home": "Home"})
    panel._poll_settings()
    panel.dashboard.write({"home": "Home", "garden": "Garden"})
    assert _state(panel, "garden_page") == "OFF"  # the page was added again, and keeps its setting


@pytest.mark.parametrize(
    "trouble",
    ["", '{"pages": [{"name"', '{"pages": [{"title": "Old"}]}', BAD_SETTING, "[]", "gone"],
)
def test_switches_are_kept_when_the_page_file_cannot_be_read(panel: Any, trouble: str) -> None:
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


def test_switches_are_kept_when_kiosk_env_cannot_be_read(panel: Any) -> None:
    before = _switches(panel)
    panel.kiosk_env.unlink()
    panel._poll_settings()
    assert _switches(panel) == before


def test_the_switch_of_a_page_deleted_while_the_service_was_stopped_is_removed(panel: Any) -> None:
    panel.c.published.clear()
    panel.pages, panel.pages_seen = None, None  # as after a restart
    panel.dashboard.path.unlink()
    panel.publish_discovery()
    assert _published(panel) == {}  # the pages are not read yet, so nothing is removed
    panel.dashboard.write({"home": "Home", "garden": "Garden"})
    panel.publish_discovery()
    said = _published(panel)
    for key in ("music_page", "cameras_page", KITCHEN):
        assert said.pop(key) == {}
    assert set(said) == {"home_page", "garden_page"}
    assert all(said.values())


@pytest.mark.parametrize(
    "during", ["security_tab", "photo_secs"]
)  # before Nav start is published, and after
@pytest.mark.parametrize("before", [None, {"home": "Home", "pool": "Pool"}])
def test_pages_written_during_discovery_get_their_switches(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    before: dict[str, str] | None,
    during: str,
) -> None:
    """At the first start of a new version, the screen can write the page file while the MQTT thread is
    publishing all entities. The polling thread checks the file at the same time."""
    k = _with_pages(mqtt_mod, tmp_path, before)
    k.c.published.clear()
    config = k._cfg

    def cfg(component: str, key: str, extra: dict[str, Any]) -> None:
        config(component, key, extra)
        if key == during:
            k.dashboard.write({"home": "Home", "garden": "Garden"})
            k._poll_settings()
            assert 0 < k.look_again - time.time() <= 1  # try again within a second

    k._cfg = cfg
    k.publish_discovery()
    del k._cfg
    k._poll_settings()
    start = [p for topic, p, _ in k.c.published if topic.endswith("/nav_start/config")][-1]
    assert json.loads(start)["options"] == [
        "First nav item",
        "Home",
        "Garden",
        "Security",
        "Capture",
    ]
    said = _published(k)
    assert said.pop("pool_page", {}) == {}
    assert set(said) == {"home_page", "garden_page"}
    assert all(said.values())
    assert k.last["garden_page"] == "ON"


def test_a_panel_without_a_dashboard_has_no_page_switches(panel: Any) -> None:
    panel.kiosk_env.write_text("TEXT_SCALE=1.0\n")
    panel.c.published.clear()
    panel._poll_settings()
    assert _switches(panel) == set()
    assert set(map(str, _published(panel).values())) == {"{}"}
    assert panel.offered["nav_start"].options == ("first_nav_item", "security", "capture")


def test_nav_start_lists_every_destination_once(panel: Any) -> None:
    start = panel.offered["nav_start"]
    assert start.options == ("first_nav_item", *PAGES, "security", "capture")
    assert start.names == ("First nav item", *PAGES.values(), "Security", "Capture")
    panel.dashboard.write(
        {"security-2": "Security", "a": "Room", "b": "Room", "c": "First nav item"}
    )
    panel._poll_settings()
    names = panel.offered["nav_start"].names
    assert names == (
        "First nav item",
        "Security",
        "Room",
        "Room (b)",
        "First nav item (c)",
        "Security (security)",
        "Capture",
    )


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("garden", "garden"),
        (" Küche ", "küche"),
        ("Capture", "capture"),
        ("attic", "first_nav_item"),  # this name does not exist, so the first nav item opens
        ("", "first_nav_item"),
        ("first_nav_item", "first_nav_item"),
    ],
)
def test_the_state_of_nav_start_is_the_destination_that_opens(
    panel: Any, written: str, shown: str
) -> None:
    panel.kiosk_env.write_text(f"LAYOUT_DASHBOARD=panel-layout\nNAV_START='{written}'\n")
    assert _state(panel, "nav_start") == shown


def test_nav_start_accepts_only_existing_destinations(panel: Any) -> None:
    for payload, value in (("garden", "garden"), ("küche", "küche"), ("first_nav_item", "")):
        _send(panel, "nav_start", payload)
        assert _overrides(panel) == {"NAV_START": value}
        assert panel.last["nav_start"] == payload
    _send(panel, "nav_start", "attic")
    assert _change(panel) == ("refused", "nav_start", "not_an_option")


def test_the_state_of_nav_start_is_sent_again_when_a_title_changes(
    panel: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The state is the same, but Home Assistant has to show the new title. It is sent immediately, and
    again after RESEND_SECS, when Home Assistant has processed the new options."""
    now = [1000.0]
    monkeypatch.setattr(panel.mod.time, "time", lambda: now[0])
    _send(panel, "nav_start", "garden")

    def said() -> list[str]:
        panel.c.published.clear()
        panel._poll_settings()
        return [p for topic, p, _retain in panel.c.published if topic == f"{panel.base}/nav_start"]

    panel.resend_at = 0.0
    assert said() == []
    panel.dashboard.write({"home": "Home", "garden": "Yard"})
    assert said() == ["garden"]
    assert said() == []
    now[0] += panel.mod.RESEND_SECS
    assert said() == ["garden"]
    assert said() == []


# ---------------------------------------------------------------- the screen and the MQTT service use the same names

ODD = [
    "Garden (back)",
    " Living  room ",
    "küche_und-bad",
    "ÄÖ",
    "a\tb",
    "--",
    "",
    "First_Nav_Item",
    "1",
    "☀ Sun",
    "x.y/z",
]


@needs_node
def test_the_screen_and_the_service_convert_names_the_same_way(mqtt_mod: types.ModuleType) -> None:  # noqa: F811
    script = LAYOUT_JS.replace(".pragma library", "") + (
        f"\nconsole.log(JSON.stringify([{json.dumps(ODD)}.map(navName), APPS]));"
    )
    names, own = _node(script)
    assert [mqtt_mod.nav_name(text) for text in ODD] == names
    assert mqtt_mod.FIRST_NAV_ITEM not in names
    assert [(name, app["title"]) for name, app in own.items()] == list(mqtt_mod.APPS.items())
    switches = {s.var for s in mqtt_mod.SETTINGS if s.kind == "switch"}
    assert {app["setting"] for app in own.values()} <= switches


def test_all_programs_accept_the_same_page_settings(mqtt_mod: types.ModuleType) -> None:  # noqa: F811
    pattern = mqtt_mod.PAGE_SETTING.pattern
    assert pattern in [p.pattern for p in _setup_tool().KEY_PATTERNS]
    assert _PAGE_KEY_RE.pattern == f"^{pattern}$"


@needs_node
def test_each_switch_hides_the_page_in_its_name(
    mqtt_mod: types.ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """Goes through every step: dashboard, page file, switch, setting, and screen."""
    views = [
        {"title": "Home", "path": "home", "cards": []},
        {"title": "Lights", "cards": []},
        {"title": "Lights", "cards": []},
        {"title": "Security", "cards": []},
        {"title": "Music", "cards": []},
        {"title": "Küche & Bad", "cards": []},
        {"title": "1st floor", "cards": []},
        {"title": "Songs", "path": "sonos", "cards": []},
        {"title": "Doors", "path": "camera", "cards": []},
    ]
    k = _with_pages(mqtt_mod, tmp_path, None)
    k.dashboard.text(json.dumps(_screen("out = made;", views)))
    k._poll_settings()
    titles = [view["title"] for view in views]
    switches = [s for s in k.offered.values() if s.key.endswith("_page")]
    assert [s.name for s in switches] == [f"{title} page" for title in titles]
    for at, s in enumerate(switches):
        _send(k, s.key, "OFF")
        assert _shown(k, views) == [*titles[:at], *titles[at + 1 :], "Security", "Capture"], s.name
        _send(k, s.key, "ON")


@needs_node
def test_the_order_from_home_assistant_is_the_order_on_the_screen(panel: Any) -> None:
    """The service saves the order, and the screen reads it. An empty text means the dashboard's order."""
    views = [{"title": title, "path": name, "cards": []} for name, title in PAGES.items()]
    order = ["capture", "küche", "music", "security", "home", "garden", "cameras"]
    for payload, expected in (
        (
            ",".join(order),
            [{**PAGES, **panel.mod.APPS}[t] for t in order],
        ),
        ("", [*PAGES.values(), "Security", "Capture"]),
    ):
        _send(panel, "nav_order", payload)
        assert _change(panel) == ("applied", "nav_order", None)
        assert panel.last["nav_order"] == payload
        assert _shown(panel, views) == expected
    assert panel.mod.restarts == []
    for payload in ('home"', "home;music", "$(home)", "a" * 256):
        _send(panel, "nav_order", payload)
        assert _change(panel) == ("refused", "nav_order", "not_nav_names")
    assert _overrides(panel) == {"NAV_ORDER": ""}


# ---------------------------------------------------------------- with Home Assistant's MQTT integration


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
    garden, start = _entity(hass, "switch", "garden_page"), _entity(hass, "select", "nav_start")
    assert hass.states.get(garden).state == "on"
    assert hass.states.get(garden).attributes["friendly_name"].endswith("Garden page")
    assert hass.states.get(_entity(hass, "switch", KITCHEN)).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": garden}, blocking=True)
    assert await _to_panel(hass, mqtt_mock, k) == [f"{k.base}/garden_page/set"]
    assert hass.states.get(garden).state == "off"
    assert _overrides(k) == {"GARDEN_PAGE": "0"}

    assert hass.states.get(start).state == "First nav item"
    assert hass.states.get(start).attributes["options"] == [
        "First nav item",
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
        assert _overrides(k)["NAV_START"] == written

    # Change the title of one page, and delete another page.
    k.dashboard.write({"home": "Home", "garden": "Yard"})
    k._poll_settings()
    await _deliver(hass, k)
    k.resend_at = 1.0  # RESEND_SECS later
    k._poll_settings()
    await _deliver(hass, k)
    assert hass.states.get(garden).attributes["friendly_name"].endswith("Yard page")
    assert hass.states.get(garden).state == "off"
    assert hass.states.get(start).state == "Yard"
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("switch", "mqtt", f"{NODE}_{KITCHEN}") is None
    assert registry.async_get_entity_id("switch", "mqtt", f"{NODE}_home_page")
