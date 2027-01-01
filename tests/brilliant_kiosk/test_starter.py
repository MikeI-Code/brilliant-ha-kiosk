"""The dashboard made for a new panel's screens."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from custom_components.brilliant_kiosk.const import CONF_STARTER_DONE
from custom_components.brilliant_kiosk.starter import (
    MAX_LIGHTS,
    URL_PATH,
    async_create_dashboard,
    async_watch_dashboard,
    starter_config,
)
from homeassistant.components.frontend import async_panel_exists
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_HOMEASSISTANT_STARTED,
    STATE_UNAVAILABLE,
    EntityCategory,
)
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests.test_kiosk_hardening import ROOT, _node

from .conftest import SETTINGS, entity_id, make_entry, setup_entry

ASKS = {**SETTINGS, "LAYOUT_DASHBOARD": URL_PATH}
COMMANDS = "websocket_api"


@pytest.fixture(autouse=True)
async def _lovelace(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    """Home Assistant's own dashboards, for real."""
    with patch("homeassistant.components.frontend.async_setup", return_value=True):
        assert await async_setup_component(hass, "lovelace", {})
    await hass.async_block_till_done()


async def _saved(hass: HomeAssistant) -> dict[str, Any]:
    config: dict[str, Any] = await hass.data[LOVELACE_DATA].dashboards[URL_PATH].async_load(False)
    return config


def _entities(config: dict[str, Any], view: str) -> list[str]:
    cards = [
        card
        for page in config["views"]
        if page["title"] == view
        for section in page["sections"]
        for card in section["cards"]
    ]
    return [card["entity"] for card in cards if "entity" in card]


async def test_a_new_panel_gets_a_dashboard(
    hass: HomeAssistant, hass_storage: dict[str, Any], panel: MagicMock, releases: MagicMock
) -> None:
    hass.states.async_set("light.kitchen", "off")
    panel.get_settings.return_value = ASKS
    entry = make_entry()
    await setup_entry(hass, entry)
    assert async_panel_exists(hass, URL_PATH)
    assert _entities(await _saved(hass), "Lights") == ["light.kitchen"]
    assert entry.data[CONF_STARTER_DONE] is True
    assert hass_storage["lovelace.panel_layout"]["data"]["config"]["title"] == "Panel Layout"


async def test_it_stays_when_another_dashboard_is_added(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    hass_ws_client: Any,
    panel: MagicMock,
    releases: MagicMock,
) -> None:
    """It is in Home Assistant's own list: a list of our own would be overwritten here."""
    panel.get_settings.return_value = ASKS
    await setup_entry(hass, make_entry())
    client = await hass_ws_client(hass)
    for n in range(3):
        await client.send_json_auto_id(
            {"type": "lovelace/dashboards/create", "url_path": f"other-{n}", "title": "Other"}
        )
        assert (await client.receive_json())["success"]
    await client.send_json_auto_id({"type": "lovelace/dashboards/list"})
    listed = [d["url_path"] for d in (await client.receive_json())["result"]]
    assert [url for url in listed if url in (URL_PATH, "other-0", "other-1", "other-2")] == [
        URL_PATH,
        "other-0",
        "other-1",
        "other-2",
    ]


async def test_an_existing_dashboard_is_not_touched(
    hass: HomeAssistant, panel: MagicMock, releases: MagicMock
) -> None:
    panel.get_settings.return_value = ASKS
    first = make_entry()
    await setup_entry(hass, first)
    mine = {"views": [{"title": "Mine"}]}
    await hass.data[LOVELACE_DATA].dashboards[URL_PATH].async_save(mine)
    for _ in range(3):  # as a panel added later finds it
        data = {key: value for key, value in first.data.items() if key != CONF_STARTER_DONE}
        hass.config_entries.async_update_entry(first, data=data)
        assert await hass.config_entries.async_reload(first.entry_id)
        await hass.async_block_till_done()
        assert first.data[CONF_STARTER_DONE] is True
        assert await _saved(hass) == mine


async def test_panels_set_up_together_share_one(
    hass: HomeAssistant,
    panel: MagicMock,
    releases: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entries = [make_entry(title=f"Panel {n}") for n in range(3)]
    env = MagicMock()
    env.data.env = ASKS
    for entry in entries:
        entry.add_to_hass(hass)
        async_watch_dashboard(hass, entry, env)
    await hass.async_block_till_done()
    assert [entry.data.get(CONF_STARTER_DONE) for entry in entries] == [True] * 3
    assert "Could not create" not in caplog.text
    assert caplog.text.count("Created the dashboard") == 1


async def test_a_deleted_dashboard_stays_deleted(
    hass: HomeAssistant, hass_ws_client: Any, panel: MagicMock, releases: MagicMock
) -> None:
    panel.get_settings.return_value = ASKS
    entry = make_entry()
    await setup_entry(hass, entry)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "lovelace/dashboards/delete", "dashboard_id": "panel_layout"}
    )
    assert (await client.receive_json())["success"]
    for _ in range(3):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert not async_panel_exists(hass, URL_PATH)


@pytest.mark.parametrize(
    "settings",
    [
        SETTINGS,
        {**SETTINGS, "LAYOUT_DASHBOARD": ""},
        {**SETTINGS, "LAYOUT_DASHBOARD": "my-own"},
        {**ASKS, "KIOSK_MODE": "web"},
    ],
)
async def test_a_panel_that_does_not_ask_for_it_gets_none(
    hass: HomeAssistant, panel: MagicMock, releases: MagicMock, settings: dict[str, str]
) -> None:
    panel.get_settings.return_value = settings
    entry = make_entry()
    await setup_entry(hass, entry)
    assert not async_panel_exists(hass, URL_PATH)
    assert CONF_STARTER_DONE not in entry.data


async def test_a_kiosk_installed_later_gets_it_then(
    hass: HomeAssistant, panel: MagicMock, releases: MagicMock
) -> None:
    panel.get_settings.return_value = {}
    entry = make_entry()
    await setup_entry(hass, entry)
    await entry.runtime_data.async_refresh()
    assert not async_panel_exists(hass, URL_PATH)
    panel.get_settings.return_value = ASKS
    for _ in range(3):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert async_panel_exists(hass, URL_PATH)


async def test_it_waits_until_home_assistant_has_started(
    hass: HomeAssistant, panel: MagicMock, releases: MagicMock
) -> None:
    hass.set_state(CoreState.starting)
    panel.get_settings.return_value = ASKS
    await setup_entry(hass, make_entry())
    assert not async_panel_exists(hass, URL_PATH)
    hass.states.async_set("light.late", "on")
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    assert _entities(await _saved(hass), "Lights") == ["light.late"]


@pytest.mark.parametrize("found", [None, MagicMock()])
async def test_a_change_in_home_assistant_never_stops_a_panel(
    hass: HomeAssistant,
    panel: MagicMock,
    releases: MagicMock,
    caplog: pytest.LogCaptureFixture,
    found: MagicMock | None,
) -> None:
    commands = hass.data[COMMANDS]
    if found is None:
        del commands["lovelace/dashboards/create"]
    else:

        class Other:
            storage_collection = object()

            def create(self) -> None: ...

        commands["lovelace/dashboards/create"] = (Other().create, None)
    panel.get_settings.return_value = ASKS
    entry = make_entry()
    await setup_entry(hass, entry)
    for _ in range(3):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert entry.state.name == "LOADED"
    assert CONF_STARTER_DONE not in entry.data
    assert caplog.text.count("Could not create the dashboard") == 1
    with pytest.raises(HomeAssistantError) as failed:
        await _press(hass)
    assert failed.value.translation_key == "dashboard_failed"


# ---------- the button ----------
async def _press(hass: HomeAssistant) -> None:
    button = entity_id(hass, "button", "create_dashboard")
    await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: button}, blocking=True)


def _can_press(hass: HomeAssistant) -> bool:
    state = hass.states.get(entity_id(hass, "button", "create_dashboard"))
    assert state is not None
    return state.state != STATE_UNAVAILABLE


@pytest.mark.parametrize("settings", [ASKS, {}])
async def test_the_button_makes_it_again_every_time(
    hass: HomeAssistant,
    hass_ws_client: Any,
    panel: MagicMock,
    releases: MagicMock,
    settings: dict[str, str],
) -> None:
    panel.get_settings.return_value = settings
    await setup_entry(hass, make_entry())
    client = await hass_ws_client(hass)
    if not settings:
        await _press(hass)
    for _ in range(3):
        await client.send_json_auto_id(
            {"type": "lovelace/dashboards/delete", "dashboard_id": "panel_layout"}
        )
        assert (await client.receive_json())["success"]
        assert not async_panel_exists(hass, URL_PATH)
        await hass.async_block_till_done()
        await _press(hass)
        assert (await _saved(hass))["title"] == "Panel Layout"


@pytest.mark.parametrize(
    "empty",
    [
        None,
        {},
        {"views": []},
        {"views": [{"title": "Home"}]},
        {"views": [{"type": "sections", "sections": [{"cards": [{"type": "heading"}]}]}]},
    ],
)
async def test_the_button_fills_an_empty_one(
    hass: HomeAssistant, panel: MagicMock, releases: MagicMock, empty: dict[str, Any] | None
) -> None:
    panel.get_settings.return_value = ASKS
    await setup_entry(hass, make_entry())
    dashboard = hass.data[LOVELACE_DATA].dashboards[URL_PATH]
    for _ in range(3):
        if empty is None:
            await dashboard.async_delete()
        else:
            await dashboard.async_save(empty)
        await hass.async_block_till_done()
        await _press(hass)
        assert (await _saved(hass))["title"] == "Panel Layout"


CARD = {"type": "tile", "entity": "light.mine"}


@pytest.mark.parametrize(
    "mine",
    [
        {"views": [{"cards": [CARD]}]},
        {"views": [{"title": "Home"}, {"sections": [{"cards": [{"type": "heading"}, CARD]}]}]},
        {"views": [{"badges": [CARD]}]},
        {"views": [{"strategy": {"type": "map"}}]},
        {"views": [{"sections": [{"strategy": {"type": "x"}}]}]},
        {"strategy": {"type": "original-states"}},
    ],
)
async def test_the_button_never_changes_one_that_is_used(
    hass: HomeAssistant, panel: MagicMock, releases: MagicMock, mine: dict[str, Any]
) -> None:
    panel.get_settings.return_value = ASKS
    await setup_entry(hass, make_entry())
    await hass.data[LOVELACE_DATA].dashboards[URL_PATH].async_save(mine)
    await hass.async_block_till_done()
    for _ in range(3):
        assert not _can_press(hass)
        await _press(hass)
        assert await _saved(hass) == mine
        # and if cards were put on it at the same moment
        with pytest.raises(ServiceValidationError) as refused:
            await async_create_dashboard(hass, URL_PATH)
        assert refused.value.translation_key == "dashboard_in_use"
        assert await _saved(hass) == mine


async def test_the_button_can_be_pressed_only_while_there_is_nothing_to_lose(
    hass: HomeAssistant, hass_ws_client: Any, panel: MagicMock, releases: MagicMock
) -> None:
    """A press acts at once, and Home Assistant has no question to ask before it."""
    panel.get_settings.return_value = ASKS
    hass.states.async_set("light.kitchen", "off")
    entry = make_entry()
    await setup_entry(hass, entry)
    client = await hass_ws_client(hass)
    mine = {"views": [{"cards": [CARD]}]}
    for _ in range(3):
        assert not _can_press(hass)  # it has the cards it was made with
        await hass.data[LOVELACE_DATA].dashboards[URL_PATH].async_save({"views": []})
        await hass.async_block_till_done()
        assert _can_press(hass)
        await hass.data[LOVELACE_DATA].dashboards[URL_PATH].async_save(mine)
        await hass.async_block_till_done()
        assert not _can_press(hass)
        await client.send_json_auto_id(
            {"type": "lovelace/dashboards/delete", "dashboard_id": "panel_layout"}
        )
        assert (await client.receive_json())["success"]
        await hass.async_block_till_done()
        assert _can_press(hass)
        await _press(hass)
        await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert not _can_press(hass)


@pytest.mark.parametrize("other", ["", "my-own"])
async def test_the_button_says_when_the_panel_shows_another(
    hass: HomeAssistant, panel: MagicMock, releases: MagicMock, other: str
) -> None:
    panel.get_settings.return_value = {**SETTINGS, "LAYOUT_DASHBOARD": other}
    await setup_entry(hass, make_entry())
    with pytest.raises(ServiceValidationError) as refused:
        await _press(hass)
    assert refused.value.translation_key == "other_dashboard"
    assert not async_panel_exists(hass, URL_PATH)


# ---------- what is on it ----------
def _home(hass: HomeAssistant) -> None:
    entry = MockConfigEntry()
    entry.add_to_hass(hass)
    areas, devices, entities = ar.async_get(hass), dr.async_get(hass), er.async_get(hass)
    kitchen, attic = areas.async_create("Kitchen"), areas.async_create("attic")
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "lamp")}
    )
    devices.async_update_device(device.id, area_id=attic.id)
    bare = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "bare")}
    )
    for name, more in {
        "island": {},
        "lamp": {"device_id": device.id},
        "bare": {"device_id": bare.id},
        "hidden": {"hidden_by": er.RegistryEntryHider.USER},
        "led": {"entity_category": EntityCategory.CONFIG},
    }.items():
        entities.async_get_or_create("light", "test", name, suggested_object_id=name, **more)
        hass.states.async_set(f"light.{name}", "off")
    entities.async_update_entity("light.island", area_id=kitchen.id)
    hass.states.async_set("light.yaml", "off")
    hass.states.async_set("weather.home", "sunny")
    hass.states.async_set("climate.hall", "heat")
    hass.states.async_set("media_player.sonos", "idle", {"device_class": "speaker"})
    hass.states.async_set("media_player.tv", "off", {"device_class": "tv"})
    for private in ("lock.front", "cover.garage", "camera.hall", "alarm_control_panel.home"):
        hass.states.async_set(private, "unknown")


async def test_lights_are_grouped_by_room(hass: HomeAssistant) -> None:
    _home(hass)
    config = starter_config(hass)
    assert [view["title"] for view in config["views"]] == ["Home", "Lights", "Music"]
    rooms = {
        section["cards"][0]["heading"]: [card["entity"] for card in section["cards"][1:]]
        for section in config["views"][1]["sections"]
    }
    assert list(rooms.items()) == [
        ("attic", ["light.lamp"]),
        ("Kitchen", ["light.island"]),
        ("Other", ["light.bare", "light.yaml"]),
    ]


async def test_nothing_that_opens_a_door_or_shows_a_camera_is_put_on_it(
    hass: HomeAssistant,
) -> None:
    _home(hass)
    text = json.dumps(starter_config(hass))
    assert "media_player.sonos" in text
    for left_out in ("lock.", "cover.", "camera.", "alarm_", "_player.tv", ".hidden", ".led"):
        assert left_out not in text


async def test_a_home_with_very_many_lights_gets_a_start(hass: HomeAssistant) -> None:
    for n in range(MAX_LIGHTS * 3):
        hass.states.async_set(f"light.l{n:03}", "off")
    assert len(_entities(starter_config(hass), "Lights")) == MAX_LIGHTS


async def test_a_home_without_anything_gets_a_page(hass: HomeAssistant) -> None:
    assert [view["title"] for view in starter_config(hass)["views"]] == ["Home"]


async def test_the_panel_shows_all_of_it(hass: HomeAssistant) -> None:
    """Through the converter of the panel's own screen."""
    _home(hass)
    js = (ROOT / "native" / "LovelaceLayout.js").read_text(encoding="utf-8")
    layout = _node(f"""{js.replace(".pragma library", "")}
      var layout = convert({json.dumps(starter_config(hass))}, function (e) {{ return e; }});
      process.stdout.write(JSON.stringify(layout));""")
    assert layout["weather"] == "weather.home"
    assert [page["title"] for page in layout["pages"]] == ["Home", "Lights", "Music"]
    home, lights, music = layout["pages"]
    assert [s.get("title", s.get("type")) for s in home["sections"]] == [
        "hero",
        "Climate",
        "Lights",
        "Now playing",
    ]
    assert home["sections"][2]["items"][-1]["type"] == "alloff"
    assert len(lights["sections"]) == 3
    assert (music["type"], [s["entity"] for s in music["speakers"]]) == (
        "music",
        ["media_player.sonos"],
    )
