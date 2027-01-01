"""The dashboard a panel builds its screens from, made once with what this home has.

The kiosk reads the Home Assistant dashboard named by ``LAYOUT_DASHBOARD``. A new panel asks for
``panel-layout``, which nobody has made yet, and would show an empty screen. An existing dashboard
is never changed, and one that was deleted afterwards is not made again for the same panel.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components import websocket_api
from homeassistant.components.frontend import async_panel_exists
from homeassistant.components.lovelace.const import LOVELACE_DATA, MODE_STORAGE, ConfigNotFound
from homeassistant.components.lovelace.dashboard import DashboardsCollection, LovelaceConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.start import async_at_started
from homeassistant.util.hass_dict import HassKey

from .const import CONF_STARTER_DONE, DOMAIN

if TYPE_CHECKING:
    from .coordinator import BrilliantKioskCoordinator

_LOGGER = logging.getLogger(__name__)

URL_PATH = "panel-layout"
HELP = "https://github.com/MikeI-Code/ha-brilliant-kiosk#creating-the-screens"
_LOCK: HassKey[asyncio.Lock] = HassKey("brilliant_kiosk_starter_dashboard")

# What is on it is a start, not everything: a panel is small and slow next to a phone.
MAX_LIGHTS = 40
MAX_SPEAKERS = 12
MAX_ON_HOME = 4


@callback
def async_watch_dashboard(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: BrilliantKioskCoordinator
) -> None:
    """Make the panel's dashboard if it asks for the usual one and that does not exist.

    Not before Home Assistant has started: the lights and speakers to put on it exist by then. A
    kiosk that is installed later asks for it later, so every poll looks until it was tried once.
    """
    tried = bool(entry.data.get(CONF_STARTER_DONE))

    @callback
    def look() -> None:
        nonlocal tried
        env = coordinator.data.env
        if tried or env.get("LAYOUT_DASHBOARD") != URL_PATH or env.get("KIOSK_MODE") == "web":
            return
        tried = True
        entry.async_create_task(hass, _async_ensure(hass, entry), "starter dashboard")

    @callback
    def started(_hass: HomeAssistant) -> None:
        look()
        if not tried:
            entry.async_on_unload(coordinator.async_add_listener(look))

    entry.async_on_unload(async_at_started(hass, started))


async def _async_ensure(hass: HomeAssistant, entry: ConfigEntry) -> None:
    async with hass.data.setdefault(_LOCK, asyncio.Lock()):  # panels are set up at the same time
        if not async_panel_exists(hass, URL_PATH):
            try:
                await _async_create(hass)
            except Exception:  # Home Assistant may change here: never stop a panel's setup
                _LOGGER.warning(
                    "Could not create the dashboard for the panel's screens; see %s",
                    HELP,
                    exc_info=True,
                )
                return
            _LOGGER.info("Created the dashboard %s for the panel's screens", URL_PATH)
    hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_STARTER_DONE: True})


async def async_create_dashboard(hass: HomeAssistant, asked: str | None) -> None:
    """The button: make the dashboard, or fill it if it is there without a card.

    ``asked`` is the panel's LAYOUT_DASHBOARD, None while it has no kiosk yet.
    """
    if asked is not None and asked != URL_PATH:  # it would make one this panel doesn't show
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="other_dashboard",
            translation_placeholders={"dashboard": asked or "layout.json", "url": URL_PATH},
        )
    async with hass.data.setdefault(_LOCK, asyncio.Lock()):
        if not async_panel_exists(hass, URL_PATH):
            try:
                await _async_create(hass)
            except (AttributeError, KeyError, TypeError) as err:  # Home Assistant changed here
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="dashboard_failed",
                    translation_placeholders={"help": HELP},
                ) from err
            return
        if await async_dashboard_in_use(hass):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="dashboard_in_use",
                translation_placeholders={"url": URL_PATH},
            )
        await hass.data[LOVELACE_DATA].dashboards[URL_PATH].async_save(starter_config(hass))


async def async_dashboard_in_use(hass: HomeAssistant) -> bool:
    """Whether the dashboard is there and has something on it that must not be lost."""
    if not async_panel_exists(hass, URL_PATH):
        return False
    found = hass.data[LOVELACE_DATA].dashboards.get(URL_PATH)
    return found is None or found.mode != MODE_STORAGE or not await _async_is_empty(found)


async def _async_is_empty(dashboard: LovelaceConfig) -> bool:
    """Whether nobody has put anything on it: at most views and headings, as a new one has."""
    try:
        config = await dashboard.async_load(False)
    except ConfigNotFound:
        return True
    if "strategy" in config:
        return False
    for view in config.get("views", []):
        if "strategy" in view or view.get("badges"):
            return False
        cards = list(view.get("cards", []))
        for section in view.get("sections", []):
            if "strategy" in section:
                return False
            cards += section.get("cards", [])
        if any(card.get("type") != "heading" for card in cards):
            return False
    return True


async def _async_create(hass: HomeAssistant) -> None:
    """Add the dashboard the way the dashboard settings do, then fill it.

    Home Assistant keeps its list of dashboards to itself. A second copy of the list would be
    overwritten by the first at the next change, so the one behind the settings page is used.
    """
    handler, _schema = hass.data[websocket_api.DOMAIN]["lovelace/dashboards/create"]
    dashboards = inspect.unwrap(handler).__self__.storage_collection
    if not isinstance(dashboards, DashboardsCollection):
        raise TypeError(f"unexpected list of dashboards: {type(dashboards)}")
    await dashboards.async_create_item(
        {
            "url_path": URL_PATH,
            "title": "Panel Layout",
            "icon": "mdi:tablet-dashboard",
            "show_in_sidebar": True,
            "require_admin": False,  # the panel's own user need not be an administrator
        }
    )
    await hass.data[LOVELACE_DATA].dashboards[URL_PATH].async_save(starter_config(hass))


@callback
def starter_config(hass: HomeAssistant) -> dict[str, Any]:
    """The weather, climate, lights and speakers of this home. No locks, doors or cameras:
    those are for the user to add."""
    lights = _entities(hass, "light")[:MAX_LIGHTS]
    climates = _entities(hass, "climate")[:MAX_ON_HOME]
    speakers = [
        state
        for state in _entities(hass, "media_player")
        if state.attributes.get("device_class") != "tv"
    ][:MAX_SPEAKERS]

    home: list[dict[str, Any]] = []
    if weather := _entities(hass, "weather"):
        home.append(
            _section(
                {
                    "type": "weather-forecast",
                    "entity": weather[0].entity_id,
                    "forecast_type": "daily",
                    "grid_options": {"columns": 12},
                }
            )
        )
    if climates:
        home.append(_section(_heading("Climate"), *_tiles(climates, 6)))
    if lights:
        home.append(_section(_heading("Lights"), *_tiles(lights[:MAX_ON_HOME], 6), _ALL_OFF))
    if speakers:
        home.append(_section(_heading("Now playing"), *_tiles(speakers[:MAX_ON_HOME], 12)))

    views = [_view("Home", "home", home or [_section(_heading("Add your cards here"))])]
    if lights:
        rooms: dict[str, list[State]] = {}
        for state in lights:
            rooms.setdefault(_room(hass, state.entity_id), []).append(state)
        views.append(
            _view(
                "Lights",
                "lightbulb-group",
                [
                    _section(_heading(room or "Other"), *_tiles(rooms[room], 6))
                    for room in sorted(rooms, key=lambda name: (not name, name.casefold()))
                ],
            )
        )
    if speakers:  # the path makes it the panel's Music tab
        views.append(
            _view(
                "Music",
                "speaker-multiple",
                [_section(_heading("Speakers"), *_tiles(speakers, 6))],
            )
        )
    return {"title": "Panel Layout", "views": views}


_ALL_OFF = {
    "type": "button",
    "name": "All off",
    "icon": "mdi:lightbulb-group-off-outline",
    "tap_action": {
        "action": "perform-action",
        "perform_action": "light.turn_off",
        "target": {"entity_id": "all"},
    },
    "grid_options": {"columns": 6},
}


def _view(title: str, icon: str, sections: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "title": title,
        "path": title.lower(),
        "icon": f"mdi:{icon}",
        "type": "sections",
        "sections": sections,
    }


def _section(*cards: dict[str, Any]) -> dict[str, Any]:
    return {"type": "grid", "cards": list(cards)}


def _heading(text: str) -> dict[str, Any]:
    return {"type": "heading", "heading": text}


def _tiles(states: list[State], columns: int) -> list[dict[str, Any]]:
    """Tiles without a name: they follow the entity's own."""
    return [
        {"type": "tile", "entity": state.entity_id, "grid_options": {"columns": columns}}
        for state in states
    ]


@callback
def _entities(hass: HomeAssistant, domain: str) -> list[State]:
    """The entities of a domain by name, without hidden, settings and diagnostic ones."""
    registry = er.async_get(hass)
    found = []
    for state in hass.states.async_all(domain):
        known = registry.async_get(state.entity_id)
        if known is None or (known.hidden_by is None and known.entity_category is None):
            found.append(state)
    return sorted(found, key=lambda state: (state.name.casefold(), state.entity_id))


@callback
def _room(hass: HomeAssistant, entity_id: str) -> str:
    """The name of the entity's area, or its device's; empty without one."""
    if (known := er.async_get(hass).async_get(entity_id)) is None:
        return ""
    area_id = known.area_id
    if area_id is None and known.device_id is not None:
        device = dr.async_get(hass).async_get(known.device_id)
        area_id = device.area_id if device else None
    area = ar.async_get(hass).async_get_area(area_id) if area_id else None
    return area.name if area else ""
