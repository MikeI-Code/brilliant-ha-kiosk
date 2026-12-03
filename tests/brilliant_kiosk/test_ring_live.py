"""The ring-mqtt repair: the issue, and the fix flow that installs and sets the add-on up.

The Supervisor client is mocked at its boundary (``ring_live._client``), the add-on's web service
with ``aioclient_mock``, and the entity services of the camera entities with recorded services.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from aiohasupervisor import SupervisorError
from aiohasupervisor.models import AddonState
from custom_components.brilliant_kiosk import repairs, ring_live
from custom_components.brilliant_kiosk.const import (
    DOMAIN,
    ISSUE_RING_LIVE,
    RING_LIVE_DOCS_URL,
    TRANSLATION_RING_LIVE_MANUAL,
)
from custom_components.brilliant_kiosk.repairs import async_create_fix_flow
from homeassistant.components.repairs.issue_handler import RepairsFlowManager
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResult, FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    async_fire_time_changed,
    async_mock_service,
    mock_integration,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from .conftest import make_entry, setup_entry

HOSTNAME = "abc-ring-mqtt"
BASE = f"http://{HOSTNAME}:55123"
SLUG = "abc_ring_mqtt"
PASSWORD = "Sup3r-S3cret-ring-password"
REPOSITORY = "https://github.com/tsightler/ring-mqtt-ha-addon"


# -- fixtures and helpers -------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fast_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    """The flow waits for the add-on and the cameras; the tests must not."""
    monkeypatch.setattr(ring_live, "WEB_TIMEOUT", 0.2)
    monkeypatch.setattr(ring_live, "WEB_POLL", 0.01)
    monkeypatch.setattr(ring_live, "SNAPSHOT_TIMEOUT", 0.2)
    monkeypatch.setattr(ring_live, "SNAPSHOT_SETTLE", 0.05)
    monkeypatch.setattr(ring_live, "SNAPSHOT_POLL", 0.01)
    monkeypatch.setattr(ring_live, "SNAPSHOT_LATER_TIMEOUT", 0.2)
    monkeypatch.setattr(ring_live, "SNAPSHOT_LATER_POLL", 0.01)


def make_client(
    *,
    installed: list[str] | None = None,
    state: AddonState = AddonState.STOPPED,
    repositories: list[str] | None = None,
    store: list[str] | None = None,
) -> MagicMock:
    """A mocked ``SupervisorClient``: what it lists, and (as AsyncMock) every call it gets."""
    client = MagicMock()
    client.addons.list = AsyncMock(return_value=[SimpleNamespace(slug=s) for s in installed or []])
    client.addons.addon_info = AsyncMock(
        return_value=SimpleNamespace(state=state, hostname=HOSTNAME)
    )
    client.addons.start_addon = AsyncMock()
    client.addons.set_addon_options = AsyncMock()
    client.store.repositories_list = AsyncMock(
        return_value=[SimpleNamespace(source=url) for url in repositories or []]
    )
    client.store.add_repository = AsyncMock()
    client.store.reload = AsyncMock()
    client.store.addons_list = AsyncMock(
        return_value=[SimpleNamespace(slug=s) for s in (store if store is not None else [SLUG])]
    )
    client.store.install_addon = AsyncMock()
    return client


@pytest.fixture
def client() -> Iterator[MagicMock]:
    """A Home Assistant with a Supervisor whose client has nothing installed."""
    mocked = make_client()
    with (
        patch.object(ring_live, "is_hassio", return_value=True),
        patch("custom_components.brilliant_kiosk.repairs.is_hassio", return_value=True),
        patch.object(ring_live, "_client", return_value=mocked),
    ):
        yield mocked


@pytest.fixture
def no_supervisor() -> Iterator[None]:
    """A Home Assistant without a Supervisor (Container, Core)."""
    with (
        patch.object(ring_live, "is_hassio", return_value=False),
        patch("custom_components.brilliant_kiosk.repairs.is_hassio", return_value=False),
    ):
        yield


def add_ring(
    hass: HomeAssistant, cameras: int = 1, *, loaded: bool = True, disabled: bool = False
) -> MockConfigEntry:
    """A Ring config entry (loaded or not) with ``cameras`` camera entities."""
    mock_integration(hass, MockModule("ring"))  # the real one needs its library
    entry = MockConfigEntry(domain="ring", title="Ring")
    entry.add_to_hass(hass)
    if loaded:
        entry.mock_state(hass, ConfigEntryState.LOADED)
    registry = er.async_get(hass)
    for number in range(cameras):
        registry.async_get_or_create(
            "camera",
            "ring",
            f"ring_cam_{number}",
            config_entry=entry,
            disabled_by=er.RegistryEntryDisabler.USER if disabled else None,
        )
    return entry


def add_ring_mqtt(
    hass: HomeAssistant,
    names: tuple[str, ...] = ("front",),
    *,
    manufacturer: str | None = "Ring",
    with_device: bool = True,
) -> list[str]:
    """What ring-mqtt announces per camera: a device by Ring with the two snapshot entities."""
    entry = next(iter(hass.config_entries.async_entries("mqtt")), None)
    if entry is None:
        entry = MockConfigEntry(domain="mqtt", title="MQTT")
        entry.add_to_hass(hass)
    entity_ids = []
    for name in names:
        device_id = None
        if with_device:
            device_id = (
                dr.async_get(hass)
                .async_get_or_create(
                    config_entry_id=entry.entry_id,
                    identifiers={("mqtt", name)},
                    manufacturer=manufacturer,
                )
                .id
            )
        registry = er.async_get(hass)
        for domain, suffix in (("select", "snapshot_mode"), ("number", "snapshot_interval")):
            created = registry.async_get_or_create(
                domain,
                "mqtt",
                f"{name}_{suffix}",
                config_entry=entry,
                device_id=device_id,
                suggested_object_id=f"{name}_{suffix}",
            )
            entity_ids.append(created.entity_id)
    return entity_ids


def issue(hass: HomeAssistant) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_RING_LIVE)


# -- the issue --------------------------------------------------------------------------------------


async def test_issue_is_raised_and_fixable_with_a_supervisor(
    hass: HomeAssistant, client: MagicMock
) -> None:
    add_ring(hass)
    await ring_live.async_sync_issue(hass)
    raised = issue(hass)
    assert raised is not None
    assert raised.is_fixable is True
    assert raised.is_persistent is False
    assert raised.severity is ir.IssueSeverity.WARNING
    assert raised.translation_key == ISSUE_RING_LIVE
    assert raised.learn_more_url is None


async def test_issue_is_not_fixable_without_a_supervisor_and_links_the_docs(
    hass: HomeAssistant, no_supervisor: None
) -> None:
    add_ring(hass)
    await ring_live.async_sync_issue(hass)
    raised = issue(hass)
    assert raised is not None
    assert raised.is_fixable is False
    assert raised.is_persistent is False
    assert raised.severity is ir.IssueSeverity.WARNING
    assert raised.translation_key == TRANSLATION_RING_LIVE_MANUAL
    assert raised.learn_more_url == RING_LIVE_DOCS_URL
    assert RING_LIVE_DOCS_URL.endswith("#ring-cameras-live-video-and-fresh-stills")


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param(lambda hass: None, id="no ring"),
        pytest.param(lambda hass: add_ring(hass, 0), id="ring without cameras"),
        pytest.param(lambda hass: add_ring(hass, 1, loaded=False), id="ring not loaded"),
        pytest.param(lambda hass: add_ring(hass, 1, disabled=True), id="camera disabled"),
    ],
)
async def test_no_issue_without_a_ring_camera(
    hass: HomeAssistant, client: MagicMock, setup: Callable[[HomeAssistant], object]
) -> None:
    setup(hass)
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_RING_LIVE,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_RING_LIVE,
    )
    await ring_live.async_sync_issue(hass)
    assert issue(hass) is None  # also clears an issue that no longer applies
    client.addons.list.assert_not_called()  # the Supervisor is not asked for nothing


async def test_other_platform_cameras_are_not_ring_cameras(
    hass: HomeAssistant, client: MagicMock
) -> None:
    mock_integration(hass, MockModule("other"))
    other = MockConfigEntry(domain="other")
    other.add_to_hass(hass)
    other.mock_state(hass, ConfigEntryState.LOADED)
    er.async_get(hass).async_get_or_create("camera", "other", "x", config_entry=other)
    await ring_live.async_sync_issue(hass)
    assert issue(hass) is None
    assert ring_live.ring_camera_count(hass) == 0


@pytest.mark.parametrize("slug", [SLUG, "local_ring_mqtt"])
async def test_issue_is_cleared_once_the_add_on_is_installed(
    hass: HomeAssistant, client: MagicMock, slug: str
) -> None:
    add_ring(hass)
    await ring_live.async_sync_issue(hass)
    assert issue(hass) is not None
    client.addons.list.return_value = [
        SimpleNamespace(slug="core_mosquitto"),
        SimpleNamespace(slug=slug),
    ]
    await ring_live.async_sync_issue(hass)
    assert issue(hass) is None


async def test_other_add_ons_do_not_clear_the_issue(hass: HomeAssistant, client: MagicMock) -> None:
    add_ring(hass)
    client.addons.list.return_value = [SimpleNamespace(slug="core_mosquitto")]
    await ring_live.async_sync_issue(hass)
    assert issue(hass) is not None


async def test_issue_is_cleared_when_ring_mqtt_runs_some_other_way(
    hass: HomeAssistant, no_supervisor: None
) -> None:
    add_ring(hass)
    await ring_live.async_sync_issue(hass)
    assert issue(hass) is not None
    add_ring_mqtt(hass)
    await ring_live.async_sync_issue(hass)
    assert issue(hass) is None


async def test_unknown_install_state_leaves_the_issue_as_it_is(
    hass: HomeAssistant, client: MagicMock
) -> None:
    add_ring(hass)
    client.addons.list.side_effect = SupervisorError("down")
    await ring_live.async_sync_issue(hass)
    assert issue(hass) is None  # nothing was raised on a guess
    client.addons.list.side_effect = None
    await ring_live.async_sync_issue(hass)
    assert issue(hass) is not None
    client.addons.list.side_effect = SupervisorError("down")
    await ring_live.async_sync_issue(hass)
    assert issue(hass) is not None  # and nothing was cleared on a guess


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"manufacturer": "Somebody"}, id="other manufacturer"),
        pytest.param({"manufacturer": None}, id="no manufacturer"),
        pytest.param({"with_device": False}, id="no device"),
    ],
)
async def test_only_ring_devices_count_as_ring_mqtt(
    hass: HomeAssistant, no_supervisor: None, kwargs: dict[str, Any]
) -> None:
    add_ring_mqtt(hass, **kwargs)
    assert ring_live.find_snapshot_entities(hass) == ring_live.SnapshotEntities((), ())


async def test_finding_the_snapshot_entities(hass: HomeAssistant, no_supervisor: None) -> None:
    ids = add_ring_mqtt(hass, ("front", "back"))
    registry = er.async_get(hass)
    # Not ring-mqtt's: another platform, another entity, another domain, and a disabled one.
    registry.async_get_or_create("select", "other", "x_snapshot_mode")
    registry.async_get_or_create("select", "mqtt", "front_something_else")
    registry.async_get_or_create("sensor", "mqtt", "front_snapshot_mode")
    add_ring_mqtt(hass, ("garage",))
    registry.async_update_entity(
        "number.garage_snapshot_interval", disabled_by=er.RegistryEntryDisabler.USER
    )
    found = ring_live.find_snapshot_entities(hass)
    assert found.modes == (
        "select.back_snapshot_mode",
        "select.front_snapshot_mode",
        "select.garage_snapshot_mode",
    )
    assert found.intervals == ("number.back_snapshot_interval", "number.front_snapshot_interval")
    assert set(ids) <= {*found.modes, *found.intervals}


async def test_the_check_runs_at_setup_and_hourly_and_is_one_for_all_panels(
    hass: HomeAssistant, client: MagicMock, panel: MagicMock, releases: MagicMock
) -> None:
    add_ring(hass)
    first = make_entry()
    await setup_entry(hass, first)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert issue(hass) is not None
    assert client.addons.list.await_count == 1

    # A second panel does not start a second check.
    second = MockConfigEntry(
        domain=DOMAIN,
        entry_id="second",
        unique_id="brilliant_other",
        version=2,
        data=first.data,
        options=first.options,
    )
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert client.addons.list.await_count == 1
    assert hass.data[ring_live.DATA_RING_LIVE].users == {first.entry_id, "second"}

    # Hourly: the add-on has been installed by hand meanwhile.
    client.addons.list.return_value = [SimpleNamespace(slug=SLUG)]
    async_fire_time_changed(
        hass, dt_util.utcnow() + ring_live.CHECK_INTERVAL + timedelta(seconds=1)
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert client.addons.list.await_count == 2
    assert issue(hass) is None

    # Raised again; it goes away with the last panel, not before.
    client.addons.list.return_value = []
    await ring_live.async_sync_issue(hass)
    assert issue(hass) is not None
    assert await hass.config_entries.async_unload(first.entry_id)
    assert issue(hass) is not None
    assert await hass.config_entries.async_unload(second.entry_id)
    assert issue(hass) is None
    assert ring_live.DATA_RING_LIVE not in hass.data


async def test_releasing_without_a_check_is_harmless(hass: HomeAssistant) -> None:
    ring_live.async_release_ring_live(hass, "nothing")
    assert ring_live.DATA_RING_LIVE not in hass.data


async def test_the_client_comes_from_the_hassio_integration(hass: HomeAssistant) -> None:
    sentinel = object()
    with patch(
        "homeassistant.components.hassio.get_supervisor_client", return_value=sentinel
    ) as get_client:
        assert ring_live._client(hass) is sentinel
    get_client.assert_called_once_with(hass)


# -- declining ---------------------------------------------------------------------------------------


async def test_declining_in_the_fix_flow_ignores_the_issue_for_good(
    hass: HomeAssistant, client: MagicMock, hass_storage: dict[str, Any]
) -> None:
    add_ring(hass)
    manager, result = await open_flow(hass)
    result = await manager.async_configure(result["flow_id"], {"next_step_id": "ignore"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "ignored"
    client.store.add_repository.assert_not_called()
    raised = issue(hass)
    assert raised is not None  # still listed, under the ignored repairs
    assert raised.dismissed_version is not None
    await hass.async_block_till_done()
    assert hass_storage[ring_live.STORAGE_KEY]["data"] == {"declined": True}

    # The hourly check keeps it ignored.
    await ring_live.async_sync_issue(hass)
    assert issue(hass).dismissed_version is not None  # type: ignore[union-attr]

    # Deleted (the last panel reloaded, Ring unloaded) and raised again: still ignored.
    ir.async_delete_issue(hass, DOMAIN, ISSUE_RING_LIVE)
    await ring_live.async_sync_issue(hass)
    raised = issue(hass)
    assert raised is not None
    assert raised.dismissed_version is not None


async def test_declining_is_kept_across_restarts(
    hass: HomeAssistant, client: MagicMock, hass_storage: dict[str, Any]
) -> None:
    hass_storage[ring_live.STORAGE_KEY] = {
        "version": ring_live.STORAGE_VERSION,
        "key": ring_live.STORAGE_KEY,
        "data": {"declined": True},
    }
    add_ring(hass)
    await ring_live.async_sync_issue(hass)
    raised = issue(hass)
    assert raised is not None
    assert raised.dismissed_version is not None


async def test_ignore_and_unignore_in_repairs_are_remembered(
    hass: HomeAssistant, no_supervisor: None, hass_storage: dict[str, Any]
) -> None:
    # Without a Supervisor the issue is not fixable: Home Assistant's own Ignore dismisses it.
    add_ring(hass)
    await ring_live.async_sync_issue(hass)
    ir.async_ignore_issue(hass, DOMAIN, ISSUE_RING_LIVE, True)
    await ring_live.async_sync_issue(hass)
    await hass.async_block_till_done()
    assert hass_storage[ring_live.STORAGE_KEY]["data"] == {"declined": True}
    ir.async_delete_issue(hass, DOMAIN, ISSUE_RING_LIVE)
    await ring_live.async_sync_issue(hass)
    assert issue(hass).dismissed_version is not None  # type: ignore[union-attr]

    # Un-ignored: suggested again, also after the issue is deleted and raised again.
    ir.async_ignore_issue(hass, DOMAIN, ISSUE_RING_LIVE, False)
    await ring_live.async_sync_issue(hass)
    await hass.async_block_till_done()
    assert hass_storage[ring_live.STORAGE_KEY]["data"] == {"declined": False}
    ir.async_delete_issue(hass, DOMAIN, ISSUE_RING_LIVE)
    await ring_live.async_sync_issue(hass)
    assert issue(hass).dismissed_version is None  # type: ignore[union-attr]


async def test_declining_without_an_issue_only_remembers_it(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    await ring_live.async_decline(hass)
    assert issue(hass) is None
    await hass.async_block_till_done()
    assert hass_storage[ring_live.STORAGE_KEY]["data"] == {"declined": True}


# -- the fix flow -----------------------------------------------------------------------------------


async def open_flow(hass: HomeAssistant) -> tuple[RepairsFlowManager, FlowResult]:
    """Raise the issue (when Ring has a camera) and open its fix flow at the menu."""
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})  # registers its repairs platform
    await ring_live.async_sync_issue(hass)
    assert issue(hass) is not None
    manager = RepairsFlowManager(hass)
    result = await manager.async_init(DOMAIN, data={"issue_id": ISSUE_RING_LIVE})
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "init"
    assert result["menu_options"] == ["confirm", "ignore"]
    return manager, result


async def start_flow(hass: HomeAssistant) -> tuple[RepairsFlowManager, FlowResult]:
    """Open the fix flow and choose the setup: the confirmation."""
    manager, result = await open_flow(hass)
    result = await manager.async_configure(result["flow_id"], {"next_step_id": "confirm"})
    return manager, result


async def advance(
    hass: HomeAssistant, manager: RepairsFlowManager, result: FlowResult
) -> FlowResult:
    """Let a progress step finish and continue to the step after it."""
    while result["type"] is FlowResultType.SHOW_PROGRESS:
        await hass.async_block_till_done()
        result = await manager.async_configure(result["flow_id"])
    return result


async def consent(
    hass: HomeAssistant, manager: RepairsFlowManager, result: FlowResult
) -> FlowResult:
    """Submit the confirmation and wait for the install step."""
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["progress_action"] == "install"
    return await advance(hass, manager, result)


def web(aioclient_mock: AiohttpClientMocker, *, connected: bool = False) -> None:
    aioclient_mock.get(f"{BASE}/get-state", json={"connected": connected, "displayName": "x"})


def sequence(*answers: dict[str, Any] | Exception) -> Any:
    """A mock side effect: the answers in turn (the last one repeats)."""
    remaining = list(answers)

    async def answer(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        item = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        if isinstance(item, Exception):
            return AiohttpClientMockResponse(method, url, exc=item)
        return AiohttpClientMockResponse(method, url, **item)

    return answer


def posts(aioclient_mock: AiohttpClientMocker) -> list[tuple[str, Any]]:
    return [
        (str(url), data)
        for method, url, data, _ in aioclient_mock.mock_calls
        if method.lower() == "post"
    ]


async def test_confirmation_names_what_is_installed_and_opened(
    hass: HomeAssistant, client: MagicMock
) -> None:
    add_ring(hass)
    _, result = await start_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"] == {
        "addon": "Ring-MQTT with Video Streaming",
        "repository": REPOSITORY,
        "port": "8554",
        "user": "brilliant",
    }
    client.store.add_repository.assert_not_called()  # nothing before the consent


async def test_fix_without_a_supervisor_aborts(hass: HomeAssistant, no_supervisor: None) -> None:
    add_ring(hass)
    assert await async_setup_component(hass, "repairs", {})
    # Not offered without a Supervisor (the issue is not fixable); a flow started anyway aborts.
    flow = await async_create_fix_flow(hass, ISSUE_RING_LIVE, None)
    flow.hass = hass
    flow.handler = DOMAIN
    result = await flow.async_step_init()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_supervisor"


async def test_full_install_with_2fa_and_snapshot_settings(
    hass: HomeAssistant,
    client: MagicMock,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from aiohasupervisor.models import AddonsOptions, StoreAddRepository

    add_ring(hass, 2)
    caplog.set_level("DEBUG")
    select_calls = async_mock_service(hass, "select", "select_option")
    number_calls = async_mock_service(hass, "number", "set_value")
    manager, result = await start_flow(hass)
    web(aioclient_mock)
    aioclient_mock.post(f"{BASE}/submit-account", json={"requires2fa": True})
    aioclient_mock.post(f"{BASE}/submit-code", json={"success": True})
    add_ring_mqtt(hass, ("front", "back"))

    result = await consent(hass, manager, result)

    # Supervisor: repository, reload, install, options (consent, port, livestream login), start.
    client.store.add_repository.assert_awaited_once_with(StoreAddRepository(repository=REPOSITORY))
    client.store.reload.assert_awaited_once_with()
    client.store.install_addon.assert_awaited_once_with(SLUG)
    client.addons.start_addon.assert_awaited_once_with(SLUG)
    slug, options = client.addons.set_addon_options.await_args.args
    assert slug == SLUG
    assert isinstance(options, AddonsOptions)
    config = options.config
    assert config["livestream_user"] == "brilliant"
    assert len(config["livestream_pass"]) >= 20
    assert config["mqtt_url"] == "mqtt://auto_username:auto_password@auto_hostname"
    assert config["enable_cameras"] is True
    assert config["branch"] == "addon"
    assert config["debug"] == "ring-*"
    assert options.network == {"8554/tcp": 8554}
    # In that order: the options only make sense once installed, the start needs them.
    names = [
        call[0]
        for call in client.mock_calls
        if call[0].endswith(("install_addon", "start_addon", "set_addon_options"))
    ]
    assert names == [
        "store.install_addon",
        "addons.set_addon_options",
        "addons.start_addon",
    ]

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "account"
    assert posts(aioclient_mock) == []
    result = await manager.async_configure(
        result["flow_id"], {"email": "me@example.com", "password": PASSWORD}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "code"
    assert result["description_placeholders"]["email"] == "me@example.com"
    result = await manager.async_configure(result["flow_id"], {"code": "123456"})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    result = await advance(hass, manager, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert posts(aioclient_mock) == [
        (f"{BASE}/submit-account", {"email": "me@example.com", "password": PASSWORD}),
        (f"{BASE}/submit-code", {"code": "123456"}),
    ]
    assert sorted(c.data["entity_id"] for c in select_calls) == [
        "select.back_snapshot_mode",
        "select.front_snapshot_mode",
    ]
    assert {c.data["option"] for c in select_calls} == {"All"}
    assert sorted(c.data["entity_id"] for c in number_calls) == [
        "number.back_snapshot_interval",
        "number.front_snapshot_interval",
    ]
    assert {c.data["value"] for c in number_calls} == {300}
    assert issue(hass) is None  # the repair is done
    # The Ring password is never logged nor kept in the result.
    assert PASSWORD not in caplog.text
    assert PASSWORD not in json.dumps(result, default=str)


async def test_a_repository_that_is_already_added_is_not_added_again(
    hass: HomeAssistant, client: MagicMock, aioclient_mock: AiohttpClientMocker
) -> None:
    add_ring(hass)
    client.store.repositories_list.return_value = [
        SimpleNamespace(source="https://example.invalid/other"),
        SimpleNamespace(source=REPOSITORY.upper() + ".git/"),
    ]
    manager, result = await start_flow(hass)
    web(aioclient_mock)
    result = await consent(hass, manager, result)
    client.store.add_repository.assert_not_awaited()
    client.store.reload.assert_awaited_once_with()
    assert result["step_id"] == "account"


@pytest.mark.parametrize(
    ("state", "starts"),
    [
        (AddonState.STOPPED, 1),
        (AddonState.ERROR, 1),
        (AddonState.STARTED, 0),
        (AddonState.STARTUP, 0),
    ],
)
async def test_installed_but_not_signed_in_goes_straight_to_the_account(
    hass: HomeAssistant,
    client: MagicMock,
    aioclient_mock: AiohttpClientMocker,
    state: AddonState,
    starts: int,
) -> None:
    add_ring(hass)
    manager, result = await start_flow(hass)  # raised while it was not installed ...
    client.addons.list.return_value = [
        SimpleNamespace(slug="local_ring_mqtt")
    ]  # ... and then it is
    client.addons.addon_info.return_value = SimpleNamespace(state=state, hostname=HOSTNAME)
    web(aioclient_mock, connected=False)
    aioclient_mock.post(f"{BASE}/submit-account", json={"success": True})
    add_ring_mqtt(hass)
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")

    result = await consent(hass, manager, result)

    # An installed add-on keeps what it has: no repository, no install, no options.
    client.store.add_repository.assert_not_called()
    client.store.install_addon.assert_not_called()
    client.addons.set_addon_options.assert_not_called()
    assert client.addons.start_addon.await_count == starts
    assert result["step_id"] == "account"
    result = await manager.async_configure(
        result["flow_id"], {"email": "me@example.com", "password": PASSWORD}
    )  # no 2-step code: on to the snapshots
    result = await advance(hass, manager, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_installed_and_signed_in_goes_straight_to_the_snapshots(
    hass: HomeAssistant, client: MagicMock, aioclient_mock: AiohttpClientMocker
) -> None:
    add_ring(hass)
    manager, result = await start_flow(hass)
    client.addons.list.return_value = [SimpleNamespace(slug=SLUG)]
    web(aioclient_mock, connected=True)
    add_ring_mqtt(hass)
    select_calls = async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")

    result = await consent(hass, manager, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert posts(aioclient_mock) == []
    assert [c.data["entity_id"] for c in select_calls] == ["select.front_snapshot_mode"]


# -- install errors ---------------------------------------------------------------------------------


async def test_a_refusal_of_the_supervisor_aborts_with_its_reason(
    hass: HomeAssistant, client: MagicMock
) -> None:
    add_ring(hass)
    client.store.install_addon.side_effect = SupervisorError("no space left")
    manager, result = await start_flow(hass)
    result = await consent(hass, manager, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "supervisor_failed"
    assert result["description_placeholders"] == {"error": "no space left"}
    client.addons.start_addon.assert_not_called()
    assert issue(hass) is not None  # still there to try again


async def test_a_supervisor_that_cannot_list_the_add_ons_aborts(
    hass: HomeAssistant, client: MagicMock
) -> None:
    add_ring(hass)
    manager, result = await start_flow(hass)
    client.addons.list.side_effect = SupervisorError("unreachable")
    result = await consent(hass, manager, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "supervisor_failed"


async def test_a_repository_without_the_add_on_aborts(
    hass: HomeAssistant, client: MagicMock
) -> None:
    add_ring(hass)
    client.store.addons_list.return_value = [SimpleNamespace(slug="abc_something_else")]
    manager, result = await start_flow(hass)
    result = await consent(hass, manager, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "addon_not_found"
    client.store.install_addon.assert_not_called()


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(aiohttp.ClientError("refused"), id="refused"),
        pytest.param(TimeoutError(), id="timeout"),
        pytest.param({"status": 503, "json": {}}, id="503"),
        pytest.param({"text": "not json"}, id="not json"),
    ],
)
async def test_an_add_on_that_never_answers_aborts(
    hass: HomeAssistant,
    client: MagicMock,
    aioclient_mock: AiohttpClientMocker,
    answer: dict[str, Any] | Exception,
) -> None:
    add_ring(hass)
    aioclient_mock.get(f"{BASE}/get-state", side_effect=sequence(answer))
    manager, result = await start_flow(hass)
    result = await consent(hass, manager, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "addon_not_responding"
    assert result["description_placeholders"] == {"error": HOSTNAME}


async def test_the_flow_waits_for_the_add_on_to_come_up(
    hass: HomeAssistant, client: MagicMock, aioclient_mock: AiohttpClientMocker
) -> None:
    add_ring(hass)
    aioclient_mock.get(
        f"{BASE}/get-state",
        side_effect=sequence(
            aiohttp.ClientError("starting"),
            {"status": 503, "json": {}},
            {"json": ["not", "a", "dict"]},  # up, but not signed in
        ),
    )
    manager, result = await start_flow(hass)
    result = await consent(hass, manager, result)
    assert result["step_id"] == "account"
    assert len(aioclient_mock.mock_calls) == 3


# -- account and code errors --------------------------------------------------------------------------


async def to_account(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> tuple[RepairsFlowManager, FlowResult]:
    add_ring(hass)
    web(aioclient_mock)
    manager, result = await start_flow(hass)
    result = await consent(hass, manager, result)
    assert result["step_id"] == "account"
    return manager, result


@pytest.mark.parametrize(
    ("answer", "key", "detail"),
    [
        pytest.param(
            {"status": 400, "json": {"error": "Wrong email or password"}},
            "ring_rejected",
            "Wrong email or password",
            id="ring refuses",
        ),
        pytest.param({"status": 400, "json": {}}, "ring_rejected", "", id="no reason given"),
        pytest.param({"status": 400, "json": ["x"]}, "ring_rejected", "", id="no object"),
        pytest.param({"status": 500, "json": {}}, "addon_unreachable", "HTTP 500", id="500"),
        pytest.param(
            {"json": {"success": False}}, "addon_unreachable", "HTTP 200", id="no success"
        ),
        pytest.param({"text": "<html>"}, "addon_unreachable", "JSONDecodeError", id="not json"),
        pytest.param(aiohttp.ClientError("x"), "addon_unreachable", "ClientError", id="refused"),
        pytest.param(TimeoutError(), "addon_unreachable", "TimeoutError", id="timeout"),
    ],
)
async def test_account_errors_are_shown_on_the_form_and_the_password_is_not_kept(
    hass: HomeAssistant,
    client: MagicMock,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    answer: dict[str, Any] | Exception,
    key: str,
    detail: str,
) -> None:
    caplog.set_level("DEBUG")
    manager, result = await to_account(hass, aioclient_mock)
    aioclient_mock.post(f"{BASE}/submit-account", side_effect=sequence(answer))
    result = await manager.async_configure(
        result["flow_id"], {"email": "me@example.com", "password": PASSWORD}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "account"
    assert result["errors"] == {"base": key}
    assert result["description_placeholders"]["error"] == detail
    assert PASSWORD not in caplog.text
    assert PASSWORD not in repr(result["data_schema"])  # never pre-filled
    # The email is kept for the next try, the password is not.
    markers = {str(key): key for key in result["data_schema"].schema}
    assert markers["email"].default() == "me@example.com"
    assert not callable(markers["password"].default) or markers["password"].default() is None


async def test_the_account_form_can_be_corrected_and_resubmitted(
    hass: HomeAssistant, client: MagicMock, aioclient_mock: AiohttpClientMocker
) -> None:
    manager, result = await to_account(hass, aioclient_mock)
    aioclient_mock.post(
        f"{BASE}/submit-account",
        side_effect=sequence(
            {"status": 400, "json": {"error": "bad"}}, {"json": {"success": True}}
        ),
    )
    add_ring_mqtt(hass)
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    result = await manager.async_configure(result["flow_id"], {"email": "a@b.c", "password": "x"})
    assert result["errors"] == {"base": "ring_rejected"}
    result = await manager.async_configure(result["flow_id"], {"email": "a@b.c", "password": "y"})
    result = await advance(hass, manager, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("answer", "key", "detail"),
    [
        pytest.param(
            {"status": 400, "json": {"error": "code wrong"}},
            "ring_rejected",
            "code wrong",
            id="400",
        ),
        pytest.param(
            {"json": {"requires2fa": True}}, "addon_unreachable", "unexpected answer", id="again"
        ),
        pytest.param({"status": 502, "json": {}}, "addon_unreachable", "HTTP 502", id="502"),
    ],
)
async def test_code_errors_are_shown_on_the_form(
    hass: HomeAssistant,
    client: MagicMock,
    aioclient_mock: AiohttpClientMocker,
    answer: dict[str, Any],
    key: str,
    detail: str,
) -> None:
    manager, result = await to_account(hass, aioclient_mock)
    aioclient_mock.post(f"{BASE}/submit-account", json={"requires2fa": True})
    aioclient_mock.post(
        f"{BASE}/submit-code", side_effect=sequence(answer, {"json": {"success": True}})
    )
    result = await manager.async_configure(result["flow_id"], {"email": "a@b.c", "password": "x"})
    assert result["step_id"] == "code"
    result = await manager.async_configure(result["flow_id"], {"code": "000000"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "code"
    assert result["errors"] == {"base": key}
    assert result["description_placeholders"]["error"] == detail
    add_ring_mqtt(hass)
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    result = await manager.async_configure(result["flow_id"], {"code": "123456"})
    result = await advance(hass, manager, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY


# -- snapshots --------------------------------------------------------------------------------------


async def test_without_camera_entities_the_flow_finishes_with_a_note(
    hass: HomeAssistant, client: MagicMock, aioclient_mock: AiohttpClientMocker
) -> None:
    manager, result = await to_account(hass, aioclient_mock)
    aioclient_mock.post(f"{BASE}/submit-account", json={"success": True})
    result = await manager.async_configure(result["flow_id"], {"email": "a@b.c", "password": "x"})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["progress_action"] == "snapshots"
    result = await advance(hass, manager, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "no_snapshots"
    result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert issue(hass) is None


async def test_snapshots_wait_for_every_camera_then_settle_for_the_rest(
    hass: HomeAssistant, client: MagicMock
) -> None:
    add_ring(hass, 3)  # ring-mqtt only knows two of them
    select_calls = async_mock_service(hass, "select", "select_option")
    number_calls = async_mock_service(hass, "number", "set_value")
    add_ring_mqtt(hass, ("front",))

    async def later() -> None:
        await hass.async_block_till_done()
        add_ring_mqtt(hass, ("back",))

    hass.async_create_task(later())
    assert await ring_live.async_configure_snapshots(hass) == 2
    assert len(select_calls) == len(number_calls) == 2


async def test_snapshots_take_the_cameras_when_all_of_them_are_there(
    hass: HomeAssistant, client: MagicMock
) -> None:
    add_ring(hass, 2)
    add_ring_mqtt(hass, ("front", "back"))
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    loop_time = hass.loop.time()
    assert await ring_live.async_configure_snapshots(hass) == 2
    assert hass.loop.time() - loop_time < ring_live.SNAPSHOT_SETTLE  # no waiting at all


async def test_a_camera_refusing_its_settings_keeps_the_defaults_and_is_logged(
    hass: HomeAssistant, client: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    add_ring(hass, 1)
    add_ring_mqtt(hass)

    async def refuse(call: ServiceCall) -> None:
        raise HomeAssistantError("not available")

    hass.services.async_register("select", "select_option", refuse)
    interval = async_mock_service(hass, "number", "set_value")
    assert await ring_live.async_configure_snapshots(hass) == 0
    assert "Cannot set select.front_snapshot_mode: not available" in caplog.text
    assert len(interval) == 1  # the other setting is still tried


async def test_settings_are_applied_later_when_the_cameras_appear(
    hass: HomeAssistant, no_supervisor: None
) -> None:
    add_ring(hass, 1)
    select_calls = async_mock_service(hass, "select", "select_option")
    number_calls = async_mock_service(hass, "number", "set_value")
    task = hass.async_create_task(ring_live.async_configure_snapshots_later(hass))
    await asyncio.sleep(0.03)
    assert not task.done()  # still looking
    add_ring_mqtt(hass, ("front",))
    assert await task == 1
    assert [c.data["option"] for c in select_calls] == ["All"]
    assert [c.data["value"] for c in number_calls] == [300]


async def test_settings_later_give_up_quietly(
    hass: HomeAssistant, no_supervisor: None, caplog: pytest.LogCaptureFixture
) -> None:
    add_ring(hass, 1)
    assert await ring_live.async_configure_snapshots_later(hass) == 0
    assert "did not appear" in caplog.text


async def test_the_note_starts_the_later_settings(
    hass: HomeAssistant,
    client: MagicMock,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[bool] = []

    async def later(_hass: HomeAssistant) -> int:
        started.append(True)
        return 0

    monkeypatch.setattr(repairs, "async_configure_snapshots_later", later)
    manager, result = await to_account(hass, aioclient_mock)
    aioclient_mock.post(f"{BASE}/submit-account", json={"success": True})
    result = await manager.async_configure(result["flow_id"], {"email": "a@b.c", "password": "x"})
    result = await advance(hass, manager, result)
    assert result["step_id"] == "no_snapshots"
    await manager.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert started == [True]
