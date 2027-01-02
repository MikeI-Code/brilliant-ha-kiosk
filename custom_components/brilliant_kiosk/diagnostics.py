"""Diagnostics for Brilliant Kiosk."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from pybrilliantkiosk import PanelError, is_secret

from . import BrilliantKioskConfigEntry
from .const import (
    CONF_HOST_KEY,
    CONF_MQTT_DEVICE_ID,
    CONF_MQTT_PASSWORD,
    CONF_NODE,
    CONF_PRIVATE_KEY,
    CONF_TOKEN,
)
from .coordinator import BrilliantKioskCoordinator
from .redact import REDACTED, hide_entities, scrub, scrub_panel_report

#: Keys of the config entry, options and ``ha-kiosk-setup status`` that identify the panel or
#: carry a secret. ``message`` is the free text of the last setup run, which names hosts and paths.
TO_REDACT = {
    CONF_PASSWORD,
    CONF_PRIVATE_KEY,
    CONF_HOST_KEY,
    CONF_HOST,
    CONF_USERNAME,
    CONF_NODE,
    CONF_TOKEN,
    CONF_MQTT_PASSWORD,
    CONF_MQTT_DEVICE_ID,
    "mqtt_base",
    "message",
    "error",
}

#: A kiosk.env setting is redacted when its name contains one of these: addresses, logins,
#: allow-lists of clients, entity and device names, directories, the names of dashboard pages,
#: locks and loads. Entity ids in any other setting are hidden too (``hide_entities``).
_SENSITIVE_PARTS = (
    "HOST",
    "USER",
    "URL",
    "BIND",
    "ALLOW",
    "BASE",
    "DEVICE_ID",
    "DEVICE",
    "NAME",
    "ENTITY",
    "SPEAKERS",
    "LIGHTS",
    "CAMERAS",
    "THERMOSTATS",
    "SENSOR",
    "GROUP",
    "FOLDER",
    "DIRS",
    "DIR",
    "NAV_",
    "DOORBELL_LOCKS",
    "SLIDER_TARGET",
    "SLIDER_FEED",
    "ACCESS",
    "PASSWORD",
    "TOKEN",
    "SECRET",
)


def _page_numbers(settings: Mapping[str, str]) -> dict[str, str]:
    """``EMMAS_ROOM_PAGE`` -> ``PAGE_1``: the setting that hides a dashboard page is named after it.

    The numbers still show how many there are, and which ones are off.
    """
    pages = (key for key in settings if key.upper().endswith("_PAGE"))
    return {key: f"PAGE_{number}" for number, key in enumerate(pages, 1)}


def _redact_settings(settings: Mapping[str, str]) -> dict[str, str]:
    """Settings without anything that names the panel, its network, a login, a page or an entity."""
    pages = _page_numbers(settings)
    return {
        pages.get(key, key): REDACTED
        if value and (is_secret(key) or any(part in key.upper() for part in _SENSITIVE_PARTS))
        else hide_entities(value)
        for key, value in settings.items()
    }


async def _panel_report(coordinator: BrilliantKioskCoordinator) -> dict[str, Any]:
    """Logs, loads and the last failed install, read from the panel now.

    The rest of the diagnostics is useful without it, so a panel that is unreachable or has no
    setup tool only leaves a note.
    """
    try:
        report = await coordinator.panel.setup_diagnostics()
    except PanelError as err:
        report = {"unavailable": f"{type(err).__name__}: {err}"}
    # The status fields are in ``setup`` already, and ``mqtt`` names the topic of this panel.
    report = {key: value for key, value in report.items() if key != "mqtt"}
    scrubbed: dict[str, Any] = scrub_panel_report(
        report, coordinator.config_entry, coordinator.data.env
    )
    return scrubbed


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BrilliantKioskConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a panel, with its address, ids and logins removed."""
    coordinator = entry.runtime_data
    data = coordinator.data
    pages = _page_numbers(data.env)
    report = {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": async_redact_data(dict(entry.options), TO_REDACT),
        "health": asdict(data.health),
        "settings": _redact_settings(data.env),
        "setup": async_redact_data(asdict(data.setup), TO_REDACT),
        "env_drift": [pages.get(key, key) for key in data.drift],
        "env_unsafe": [pages.get(key, key) for key in data.unsafe],
        "releases": [r.tag for r in coordinator.releases.data or ()],
        "last_update_success": coordinator.last_update_success,
    }
    # What identifies the panel is also removed from free text (the setup tool's messages, ...).
    scrubbed: dict[str, Any] = scrub(report, entry, data.env)
    scrubbed["panel"] = await _panel_report(coordinator)
    return scrubbed
