"""The Brilliant Panels page in Home Assistant's sidebar: one page for all panels.

The page and what it needs are in ``frontend/``. It is there while at least one panel is configured
and enabled, also while that panel does not answer, unless it was hidden in the options of a panel.
That choice is about the one page, so it is kept here and not in the options of the panels.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig  # type: ignore[attr-defined]
from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryChange,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from .const import CONF_SHOW_PAGE, DOMAIN

_LOGGER = logging.getLogger(__name__)

FILES = Path(__file__).parent / "frontend"
FILES_URL = f"/{DOMAIN}_files"
PAGE_PATH = "brilliant-panels"
PAGE_ELEMENT = "brilliant-kiosk-manager"  # the custom element, and the name of its file
#: Loaded with every page of Home Assistant: the sidebar's icon, and what a panel's setting does
#: when the mouse rests on it.
EVERYWHERE = ("brilliant-kiosk-icon.js", "brilliant-kiosk-tooltips.js")


@dataclass
class _Page:
    store: Store[dict[str, bool]]
    chosen: bool  # what the user wants
    version: str  # of the files
    shown: bool = False


_PAGE: HassKey[_Page] = HassKey(f"{DOMAIN}_page")


def _version_of_the_files() -> str:
    """Changes with any of the files: browsers keep them for a month under one address."""
    digest = hashlib.sha256()
    for path in sorted(FILES.iterdir()):
        if path.is_file():
            digest.update(path.name.encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:12]


async def async_setup_page(hass: HomeAssistant) -> None:
    """Serve the files, show the page, and keep it in step with the panels there are."""
    store: Store[dict[str, bool]] = Store(hass, 1, f"{DOMAIN}.page")
    chosen = (await store.async_load() or {}).get(CONF_SHOW_PAGE, True)
    version = await hass.async_add_executor_job(_version_of_the_files)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(FILES_URL, str(FILES), cache_headers=True)]
    )
    hass.data[_PAGE] = _Page(store, chosen, version)

    @callback
    def changed(change: ConfigEntryChange, entry: ConfigEntry) -> None:
        """A panel was added, removed, enabled or disabled (or anything else happened to it)."""
        if entry.domain == DOMAIN:
            hass.async_create_task(_async_update_page(hass), "brilliant_kiosk page")

    async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, changed)
    await _async_update_page(hass)


@callback
def async_page_chosen(hass: HomeAssistant) -> bool:
    """Whether the user wants the page: yes, until it is hidden."""
    return hass.data[_PAGE].chosen


async def async_choose_page(hass: HomeAssistant, show: bool) -> None:
    """Show or hide the page from now on."""
    page = hass.data[_PAGE]
    page.chosen = show
    await page.store.async_save({CONF_SHOW_PAGE: show})
    await _async_update_page(hass)


async def _async_update_page(hass: HomeAssistant) -> None:
    page = hass.data[_PAGE]
    panels = hass.config_entries.async_entries(DOMAIN, include_ignore=False, include_disabled=False)
    show = page.chosen and bool(panels)
    if show is page.shown:
        return
    if show and frontend.async_panel_exists(hass, PAGE_PATH):
        _LOGGER.warning(
            "configuration.yaml has a page of its own at /%s (panel_custom), so the one of this "
            "integration is not shown. Remove it there and restart Home Assistant to use this one",
            PAGE_PATH,
        )
        return
    page.shown = show  # before anything can wait: the next change may come at any time
    everywhere = [f"{FILES_URL}/{name}?v={page.version}" for name in EVERYWHERE]
    if show:
        for url in everywhere:
            frontend.add_extra_js_url(hass, url)
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PAGE_PATH,
            webcomponent_name=PAGE_ELEMENT,
            sidebar_title="Brilliant Panels",
            sidebar_icon="brilliant:panel",
            module_url=f"{FILES_URL}/{PAGE_ELEMENT}.js?v={page.version}",
            require_admin=True,
        )
    else:
        frontend.async_remove_panel(hass, PAGE_PATH)
        for url in everywhere:
            frontend.remove_extra_js_url(hass, url)
