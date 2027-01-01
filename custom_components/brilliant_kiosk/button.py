"""Buttons: check for updates, create the default dashboard, restart units, reboot, and
(managed installs) reapply, rollback."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.button import (
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.components.button.const import ButtonDeviceClass
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    EVENT_LOVELACE_UPDATED,
    EVENT_PANELS_UPDATED,
    STATE_ON,
    EntityCategory,
)
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from pybrilliantkiosk import Panel

from . import BrilliantKioskConfigEntry
from .const import DOMAIN
from .coordinator import BrilliantKioskCoordinator
from .entity import BrilliantKioskEntity
from .errors import panel_errors
from .repairs import find_integration_update_entity
from .starter import async_create_dashboard, async_dashboard_in_use

PARALLEL_UPDATES = 1

#: Home Assistant's built-in store, which keeps its own list of available integration versions.
MARKETPLACE = "marketplace"


@dataclass(frozen=True, kw_only=True)
class BrilliantButtonDescription(ButtonEntityDescription):
    """Button with the panel call it performs."""

    press_fn: Callable[[Panel], Awaitable[object]]
    #: Needs install management (ha-kiosk-setup lifecycle commands).
    managed: bool = False


BUTTONS: tuple[BrilliantButtonDescription, ...] = (
    BrilliantButtonDescription(
        key="restart_kiosk",
        translation_key="restart_kiosk",
        device_class=ButtonDeviceClass.RESTART,
        press_fn=lambda p: p.restart("ha-kiosk"),
    ),
    BrilliantButtonDescription(
        key="restart_voice",
        translation_key="restart_voice",
        device_class=ButtonDeviceClass.RESTART,
        entity_registry_enabled_default=False,
        press_fn=lambda p: p.restart("ha-kiosk-voice"),
    ),
    BrilliantButtonDescription(
        key="reboot",
        translation_key="reboot",
        device_class=ButtonDeviceClass.RESTART,
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda p: p.reboot(),
    ),
    BrilliantButtonDescription(
        key="reapply",
        translation_key="reapply",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        managed=True,
        press_fn=lambda p: p.setup_command("reapply"),
    ),
    BrilliantButtonDescription(
        key="rollback",
        translation_key="rollback",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        managed=True,
        press_fn=lambda p: p.setup_command("rollback"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BrilliantKioskConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons."""
    coordinator = entry.runtime_data
    async_add_entities([CheckForUpdatesButton(coordinator), CreateDashboardButton(coordinator)])
    async_add_entities(
        BrilliantButton(coordinator, description)
        for description in BUTTONS
        if coordinator.manage_installs or not description.managed
    )


class BrilliantButton(BrilliantKioskEntity, ButtonEntity):
    """A panel action."""

    entity_description: BrilliantButtonDescription

    def __init__(
        self, coordinator: BrilliantKioskCoordinator, description: BrilliantButtonDescription
    ) -> None:
        """Initialise."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        """Perform the action."""
        with panel_errors():
            await self.entity_description.press_fn(self.coordinator.panel)
        await self.coordinator.async_request_refresh()


async def async_check_integration_update(hass: HomeAssistant) -> None:
    """Make the Marketplace look for a newer version of this integration now.

    It has no action for that and its update entity only re-reads the cached list, but it fetches
    the list when its config entry loads. Nothing to do when it already offers an update, or when
    this integration was not installed from the Marketplace.
    """
    entity_id = find_integration_update_entity(hass)
    registered = er.async_get(hass).async_get(entity_id) if entity_id else None
    if registered is None or registered.platform != MARKETPLACE or not registered.config_entry_id:
        return
    state = hass.states.get(registered.entity_id)
    if state is not None and state.state == STATE_ON:
        return
    entry = hass.config_entries.async_get_entry(registered.config_entry_id)
    if entry is None or entry.state is not ConfigEntryState.LOADED:
        return
    if not await hass.config_entries.async_reload(entry.entry_id):
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="marketplace_check_failed"
        )


class CheckForUpdatesButton(BrilliantKioskEntity, ButtonEntity):
    """Look for new kiosk releases and a new version of this integration now."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: BrilliantKioskCoordinator) -> None:
        """Initialise."""
        super().__init__(coordinator, "check_for_updates")

    async def async_press(self) -> None:
        """Refresh the release list shared by all panels, then the Marketplace's."""
        releases = self.coordinator.releases
        await releases.async_refresh()
        if releases.last_exception is not None:
            raise releases.last_exception
        await async_check_integration_update(self.hass)


class CreateDashboardButton(BrilliantKioskEntity, ButtonEntity):
    """Make the dashboard of the panels' screens, or fill an empty one.

    Unavailable while that dashboard has cards: a press acts at once, without a question first.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _in_use = True

    def __init__(self, coordinator: BrilliantKioskCoordinator) -> None:
        """Initialise."""
        super().__init__(coordinator, "create_dashboard")

    @property
    def available(self) -> bool:
        """Only while there is nothing to lose."""
        return super().available and not self._in_use

    async def async_added_to_hass(self) -> None:
        """Follow the dashboard: it is made, deleted, filled or emptied."""
        await super().async_added_to_hass()
        for event in (EVENT_PANELS_UPDATED, EVENT_LOVELACE_UPDATED):
            self.async_on_remove(self.hass.bus.async_listen(event, self._async_look))
        self._in_use = await async_dashboard_in_use(self.hass)

    async def _async_look(self, _event: Event) -> None:
        self._in_use = await async_dashboard_in_use(self.hass)
        self.async_write_ha_state()

    async def async_press(self) -> None:
        """Create it; one with cards on it is refused, never changed."""
        await async_create_dashboard(self.hass, self.coordinator.data.env.get("LAYOUT_DASHBOARD"))
