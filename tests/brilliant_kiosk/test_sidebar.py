"""The Brilliant Panels page: in the sidebar by itself, once for all panels, and hidden on request."""

from __future__ import annotations

import asyncio
import re
from ipaddress import IPv4Address
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from custom_components.brilliant_kiosk import sidebar
from custom_components.brilliant_kiosk.const import (
    CONF_NODE,
    CONF_SHOW_PAGE,
    DOMAIN,
    PROVIDER_BRILLIANT_MQTT,
)
from homeassistant.components import frontend, panel_custom
from homeassistant.config_entries import (
    SOURCE_MQTT,
    SOURCE_ZEROCONF,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.service_info.mqtt import MqttServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from pybrilliantkiosk import CannotConnect
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from .conftest import make_entry, setup_entry

NATIVE = Path(__file__).parents[2] / "native"
PATH = "brilliant-panels"
EXTRA = {"brilliant-kiosk-icon.js", "brilliant-kiosk-tooltips.js"}

pytestmark = pytest.mark.usefixtures("panel", "releases")


def page(hass: HomeAssistant) -> frontend.Panel | None:
    return hass.data.get(frontend.DATA_PANELS, {}).get(PATH)


def everywhere(hass: HomeAssistant) -> set[str]:
    """The files Home Assistant loads with every page."""
    urls = hass.data[frontend.DATA_EXTRA_MODULE_URL].urls
    return {url.rpartition("/")[2].partition("?")[0] for url in urls}


def another(title: str, **changes: Any) -> MockConfigEntry:
    node = f"brilliant_{title}"
    first = make_entry()
    return MockConfigEntry(
        domain=DOMAIN,
        title=title,
        unique_id=node,
        version=2,
        data={**first.data, CONF_NODE: node},
        options=dict(first.options),
        **changes,
    )


async def choose(hass: HomeAssistant, entry: MockConfigEntry, show: bool) -> bool:
    """Save ``show`` in the options of a panel; returns what they said before."""
    form = await hass.config_entries.options.async_init(entry.entry_id)
    fields = {str(key): key.default() for key in form["data_schema"].schema}
    await hass.config_entries.options.async_configure(
        form["flow_id"], {**fields, CONF_SHOW_PAGE: show}
    )
    await hass.async_block_till_done()
    return fields[CONF_SHOW_PAGE]


async def test_the_page_is_there_as_soon_as_a_panel_is_added(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    await setup_entry(hass, make_entry())
    shown = page(hass)
    assert shown is not None
    assert (shown.sidebar_title, shown.sidebar_icon) == ("Brilliant Panels", "brilliant:panel")
    assert shown.require_admin is True
    custom = shown.config["_panel_custom"]
    assert custom["name"] == "brilliant-kiosk-manager"
    urls = {custom["module_url"], *hass.data[frontend.DATA_EXTRA_MODULE_URL].urls}
    assert {url.rpartition("/")[2].partition("?")[0] for url in urls} == {
        "brilliant-kiosk-manager.js",
        *EXTRA,
    }
    client = await hass_client_no_auth()  # a browser loads modules without a login
    for url in urls:
        assert re.search(r"\?v=[0-9a-f]{12}$", url)
        response = await client.get(url)
        assert (response.status, response.content_type) == (200, "text/javascript")


async def test_the_page_is_there_while_the_panel_does_not_answer(
    hass: HomeAssistant, panel: MagicMock
) -> None:
    panel.poll_error = CannotConnect("down")
    entry = make_entry()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert page(hass)


async def test_more_panels_share_one_page_and_hiding_it_in_one_hides_it_for_all(
    hass: HomeAssistant,
) -> None:
    first, second, third = make_entry(), another("hall"), another("den")
    await setup_entry(hass, first)
    await setup_entry(hass, second)
    assert await choose(hass, first, show=False) is True
    assert page(hass) is None
    assert everywhere(hass) == set()
    await setup_entry(hass, third)  # added later: the page stays hidden
    assert page(hass) is None
    assert await choose(hass, third, show=True) is False
    assert page(hass)
    assert everywhere(hass) == EXTRA


async def test_the_choice_is_kept_over_a_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage["brilliant_kiosk.page"] = {"version": 1, "data": {"show_page": False}}
    entry = make_entry()
    await setup_entry(hass, entry)
    assert page(hass) is None
    assert await choose(hass, entry, show=True) is False
    assert hass_storage["brilliant_kiosk.page"]["data"] == {"show_page": True}


async def test_hiding_the_page_changes_nothing_on_or_about_any_panel(
    hass: HomeAssistant, panel: MagicMock
) -> None:
    """Not even on one that runs another MQTT provider than its options say: that is for a repair."""
    first, second = make_entry(), another("hall")
    await setup_entry(hass, first)
    await setup_entry(hass, second)
    second.runtime_data.mqtt_provider = PROVIDER_BRILLIANT_MQTT
    before = [(e.runtime_data, dict(e.options)) for e in (first, second)]
    await choose(hass, first, show=False)
    assert [(e.runtime_data, dict(e.options)) for e in (first, second)] == before
    panel.set_env.assert_not_awaited()


async def test_the_page_stays_when_the_last_panel_goes(hass: HomeAssistant) -> None:
    """It then shows the way to the first one again."""
    entry = make_entry()
    await setup_entry(hass, entry)
    shown = page(hass)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert page(hass) is shown


async def seen(hass: HomeAssistant, number: int) -> str:
    """A panel announces itself on the network; returns what Home Assistant makes of it."""
    address = IPv4Address(f"192.168.1.{number}")
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=ZeroconfServiceInfo(
            ip_address=address,
            ip_addresses=[address],
            port=5455,
            hostname=f"panel{number}.local.",
            type="_brilliant._tcp.local.",
            name=f"panel{number}._brilliant._tcp.local.",
            properties={},
        ),
    )
    return str(result["reason"])


async def test_panels_seen_on_the_network_bring_the_page_before_one_is_added(
    hass: HomeAssistant,
) -> None:
    """All at a time, as when Home Assistant starts: one page, and no panel is offered."""
    assert await asyncio.gather(*(seen(hass, n) for n in range(10, 19))) == ["seen_on_network"] * 9
    shown = page(hass)
    assert shown is not None
    assert everywhere(hass) == EXTRA
    assert not hass.config_entries.flow.async_progress()
    entry = make_entry()
    await setup_entry(hass, entry)  # the first one is added: the same page
    assert page(hass) is shown
    assert await choose(hass, entry, show=False) is True
    assert page(hass) is None
    assert await seen(hass, 10) == "seen_on_network"  # it says so every now and then
    assert page(hass) is None


async def test_a_panel_heard_over_mqtt_brings_the_page_before_one_is_added(
    hass: HomeAssistant,
) -> None:
    await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_MQTT},
        data=MqttServiceInfo(
            topic="brilliant_kiosk/brilliant_hall/kiosk_state",
            payload="active",
            qos=0,
            retain=True,
            subscribed_topic="x",
            timestamp=0.0,
        ),
    )
    assert page(hass)


async def test_a_hidden_page_stays_hidden_when_a_panel_is_seen(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage["brilliant_kiosk.page"] = {"version": 1, "data": {"show_page": False}}
    await seen(hass, 10)
    assert page(hass) is None


async def test_a_page_of_that_address_from_configuration_yaml_is_left_alone(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    await panel_custom.async_register_panel(hass, PATH, "mine", module_url="/local/mine.js")
    entry = make_entry()
    await setup_entry(hass, entry)
    assert page(hass).config["_panel_custom"]["name"] == "mine"
    assert everywhere(hass) == set()
    assert "Remove it there" in caplog.text
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert page(hass)


def test_the_version_changes_with_every_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sidebar, "FILES", tmp_path)
    (tmp_path / "folder").mkdir()
    seen = set()
    for name, text in (("a.js", "1"), ("a.js", "2"), ("b.woff2", "2")):
        (tmp_path / name).write_text(text)
        seen.add(sidebar._version_of_the_files())
    assert len(seen) == 3


def test_the_page_has_the_code_of_the_panel_itself() -> None:
    """The preview must not differ from the panel. After a change:
    cp native/*.mjs custom_components/brilliant_kiosk/frontend/"""
    panels = {path.name: path.read_text("utf-8") for path in NATIVE.glob("*.mjs")}
    assert panels
    assert {p.name: p.read_text("utf-8") for p in sidebar.FILES.glob("*.mjs")} == panels


def test_every_file_a_page_fetches_is_there() -> None:
    wanted = {
        name
        for path in sidebar.FILES.glob("*.js")
        for name in re.findall(r'"\./([\w.-]+\.(?:m?js|woff2))" \+ V', path.read_text("utf-8"))
    }
    assert len(wanted) > 5
    assert {name for name in wanted if not (sidebar.FILES / name).is_file()} == set()
