"""Fixtures: the pybrilliantkiosk library is mocked at its boundary (Panel and Releases)."""

from __future__ import annotations

import json
import string
from collections.abc import Generator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import custom_components.brilliant_kiosk as package
import pytest
from custom_components.brilliant_kiosk import repairs
from custom_components.brilliant_kiosk.const import (
    CONF_HOST_KEY,
    CONF_MANAGE_INSTALLS,
    CONF_MQTT_DEVICE_ID,
    CONF_MQTT_PROVIDER,
    CONF_NODE,
    DOMAIN,
    ISSUE_ENV_DRIFT,
    ISSUE_INTEGRATION_UPDATE,
    ISSUE_MQTT_PROVIDER,
    ISSUE_RING_LIVE,
    PROVIDER_BUILTIN,
)
from custom_components.brilliant_kiosk.pinned import PinnedRelease
from homeassistant.components import frontend
from homeassistant.config_entries import OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import DOMAIN as HOMEASSISTANT_DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowHandler
from homeassistant.helpers import issue_registry as ir
from pybrilliantkiosk import (
    UNITS,
    BusListing,
    BusPeripheral,
    BusVariable,
    HostKeyInfo,
    PanelHealth,
    PanelIdentity,
    PanelSnapshot,
    Release,
    SetupStatus,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry, mock_component

HOST = "192.168.1.50"
FINGERPRINT = "SHA256:abcdef"
MD5_FINGERPRINT = "MD5:" + ":".join(["ab"] * 16)  # only ever refused
DEVICE_ID = "0123456789abcdef0123"
NODE = "brilliant_0123456789ab"
UNIQUE_ID = NODE

HEALTH = PanelHealth(
    uptime_seconds=1000.0,
    load_1=0.5,
    load_5=0.4,
    load_15=0.3,
    mem_total_kb=1000,
    mem_available_kb=400,
    version="v1.4.0",
    units={unit: ("active" if unit in UNITS[:4] else "inactive") for unit in UNITS},
)

SETTINGS = {
    "KIOSK_MQTT": "1",
    "DIM_LEVEL": "4",
    "MIN_LEVEL": "5",
    "MQTT_PASSWORD": "********",
}

STABLE = Release(
    tag="v1.5.0",
    prerelease=False,
    published_at=datetime(2026, 11, 1, tzinfo=UTC),
    body="Stable notes " + "x" * 300,
    bundle_url="https://example.invalid/stable.tar.gz",
    sha256_url="https://example.invalid/stable.tar.gz.sha256",
    version="v1.5.0",
)
NIGHTLY = Release(
    tag="nightly-20261108",
    prerelease=True,
    published_at=datetime(2026, 11, 8, tzinfo=UTC),
    body="",
    bundle_url="https://example.invalid/nightly.tar.gz",
    sha256_url=None,
    version="v1.5.0-nightly.20261108.g89ec239",
)
OLD = Release(
    tag="v1.4.0",
    prerelease=False,
    published_at=None,
    body="old",
    bundle_url="https://example.invalid/old.tar.gz",
    sha256_url=None,
    version="v1.4.0",
)


#: The pinned stable releases of the tests (the real table is in ``pinned.py``): the download
#: double returns ``b"bundle"``, 6 bytes, with this hash for v1.5.0.
PINNED = {
    "v1.5.0": PinnedRelease(sha256="a" * 64, size=6),
    "v1.4.0": PinnedRelease(sha256="b" * 64, size=6),
}


def make_panel() -> MagicMock:
    """A Panel double with sensible defaults."""
    panel = MagicMock(name="Panel")
    panel.host = HOST
    panel.connect = AsyncMock(return_value=FINGERPRINT)
    panel.close = AsyncMock()
    panel.health = AsyncMock(return_value=HEALTH)
    panel.get_settings = AsyncMock(return_value=dict(SETTINGS))
    panel.setup_status = AsyncMock(return_value=SetupStatus(state="active", version="v1.4.0"))
    panel.bus_peripherals = AsyncMock(return_value=BusListing(DEVICE_ID, (BusPeripheral("p", 1),)))
    panel.device_id = AsyncMock(return_value=DEVICE_ID)
    #: Brilliant's room name of the panel (None: not set); identity() follows device_id().
    panel.room = None

    async def identity() -> PanelIdentity:
        effect = panel.device_id.side_effect  # follows the knobs without counting as a call
        if isinstance(effect, BaseException):
            raise effect
        return PanelIdentity(panel.device_id.return_value, panel.room)

    panel.identity = AsyncMock(side_effect=identity)
    panel.bus_get = AsyncMock(return_value=(BusVariable("a", "1", False),))
    panel.bus_set = AsyncMock(return_value=())
    panel.set_env = AsyncMock(return_value=("DIM_LEVEL",))
    panel.env_drift = AsyncMock(return_value=())
    panel.reconcile_env = AsyncMock(return_value=())
    panel.restart = AsyncMock()
    panel.reboot = AsyncMock()
    panel.logs = AsyncMock(return_value="line1\nline2")
    panel.install = AsyncMock(return_value=SetupStatus(state="active"))
    panel.setup_diagnostics = AsyncMock(return_value={"state": "active", "logs": []})
    panel.setup_command = AsyncMock(return_value=SetupStatus(state="active"))
    panel.install_ssh_guard = AsyncMock()
    panel.remove_ssh_guard = AsyncMock()
    panel.unsafe = ()
    #: Set to a library error to make the next polls fail with it (reset with ``None``).
    panel.poll_error = None

    async def poll() -> PanelSnapshot:
        """The coordinator's one command: assembled from the values the knobs above hold."""
        if panel.poll_error is not None:
            raise panel.poll_error
        return PanelSnapshot(
            health=panel.health.return_value,
            setup=panel.setup_status.return_value,
            settings=panel.get_settings.return_value,
            drift=panel.env_drift.return_value,
            unsafe=panel.unsafe,
        )

    panel.poll = AsyncMock(side_effect=poll)
    return panel


class Connection:
    """What one ``Panel(...)`` call returns: the shared double, but with a ``close`` of its own."""

    def __init__(self, panel: MagicMock) -> None:
        self._panel = panel
        self.is_open = True

    def __getattr__(self, name: str) -> Any:
        return getattr(self._panel, name)

    async def close(self) -> None:
        self.is_open = False
        await self._panel.close()


@pytest.fixture
def panel() -> Generator[MagicMock]:
    """The one Panel double used by the coordinator and the config flow."""
    instance = make_panel()
    instance.connections = []

    def connection(*args: object, **kwargs: object) -> Connection:
        instance.connections.append(Connection(instance))
        return instance.connections[-1]

    scan = AsyncMock(return_value=HostKeyInfo(FINGERPRINT, "ssh-ed25519"))
    with (
        patch(
            "custom_components.brilliant_kiosk.coordinator.Panel", side_effect=connection
        ) as coordinator_panel,
        patch(
            "custom_components.brilliant_kiosk.config_flow.Panel", side_effect=connection
        ) as flow_panel,
        patch("custom_components.brilliant_kiosk.config_flow.fetch_host_key", scan),
    ):
        instance.fetch_host_key = scan  # the credential-less host key scan of the config flow
        instance.flow_panel_cls = flow_panel  # how the config flow built its (credentialed) Panel
        instance.coordinator_panel_cls = coordinator_panel  # how the coordinator built its Panel
        yield instance


def connected_with(panel: MagicMock) -> dict[str, Any]:
    """What the coordinator made its newest connection to the panel with."""
    call = panel.coordinator_panel_cls.call_args
    return {"host": call.args[0], **call.kwargs}


@pytest.fixture
def releases() -> Generator[MagicMock]:
    """The Releases client double (listing and download)."""
    client = MagicMock(name="Releases")
    all_releases = (NIGHTLY, STABLE, OLD)

    async def _list(*, include_prereleases: bool = True) -> tuple[Release, ...]:
        return tuple(r for r in all_releases if include_prereleases or not r.prerelease)

    client.list = AsyncMock(side_effect=_list)
    client.latest_stable = AsyncMock(return_value=STABLE)
    client.download = AsyncMock(return_value=(b"bundle", "a" * 64))
    with (
        patch("custom_components.brilliant_kiosk.coordinator.Releases", return_value=client),
        patch("custom_components.brilliant_kiosk.config_flow.Releases", return_value=client),
        patch("custom_components.brilliant_kiosk.install.PINNED_RELEASES", PINNED),
    ):
        yield client


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Allow loading custom_components in every test."""


@pytest.fixture(autouse=True)
def _no_mqtt_broker() -> Generator[None]:
    """The manifest depends on mqtt for discovery; tests need no broker.

    Home Assistant 2026.10 also sets up the MQTT config entries that exist when a dependent
    integration is set up (it used to leave them alone), which opens a socket to the broker.
    """
    with (
        patch("homeassistant.components.mqtt.async_setup", return_value=True),
        patch("homeassistant.components.mqtt.async_setup_entry", return_value=True),
    ):
        yield


@pytest.fixture(autouse=True)
def _a_frontend_without_its_files(request: pytest.FixtureRequest) -> None:
    """Home Assistant's own frontend is a large package that the tests do without: what the
    integration gives it lands in ``hass.data`` as usual."""
    if "hass" not in request.fixturenames:
        return
    hass: HomeAssistant = request.getfixturevalue("hass")
    for name in ("frontend", "panel_custom"):
        mock_component(hass, name)
    hass.data[frontend.DATA_EXTRA_MODULE_URL] = frontend.UrlManager(lambda change, url: None, [])


@pytest.fixture(autouse=True)
def _no_use_of_home_assistant_that_ends_soon(caplog: pytest.LogCaptureFixture) -> Generator[None]:
    """Home Assistant logs what it will drop; nothing this integration does may be on that list."""
    yield
    messages = [r.getMessage() for when in ("setup", "call") for r in caplog.get_records(when)]
    assert not [m for m in messages if "will stop working in Home Assistant" in m]


#: The repair issue each fix flow belongs to.
FIX_FLOWS: dict[type, str] = {
    repairs.ReapplyMqttProviderFlow: ISSUE_MQTT_PROVIDER,
    repairs.ReconcileEnvFlow: ISSUE_ENV_DRIFT,
    repairs.IntegrationUpdateFlow: ISSUE_INTEGRATION_UPDATE,
    repairs.RingLiveFlow: ISSUE_RING_LIVE,
}
#: What Home Assistant shows for a custom integration (it does not read strings.json).
TEXTS = json.loads(
    (Path(package.__file__).parent / "translations" / "en.json").read_text(encoding="utf-8")
)


def _placeholders(texts: object) -> set[str]:
    """The ``{names}`` in all strings of a part of the translations."""
    if isinstance(texts, Mapping):
        return {name for text in texts.values() for name in _placeholders(text)}
    return {name for _, name, _, _ in string.Formatter().parse(str(texts)) if name}


def _check_values(
    where: str, texts: object, given: Mapping[str, str] | None, elsewhere: object = ""
) -> list[str]:
    """Placeholders in ``texts`` without a value, and values shown neither there nor ``elsewhere``.

    A value that is empty right now (no error yet) need not be shown, nor the ``name`` that Home
    Assistant itself adds in a re-authentication, nor the link that only some errors have.
    """
    given, used = given or {}, _placeholders(texts)
    passed = {name for name, value in given.items() if value and name not in ("name", "report_url")}
    return [f"{where}: {{{name}}} has no value" for name in used - set(given)] + [
        f"{where}: {name} is not shown" for name in passed - used - _placeholders(elsewhere)
    ]


def _flow_texts(flow: FlowHandler) -> Mapping[str, Any]:
    if type(flow) in FIX_FLOWS:
        return TEXTS["issues"][FIX_FLOWS[type(flow)]]["fix_flow"]
    return TEXTS["options" if isinstance(flow, OptionsFlow) else "config"]


@pytest.fixture(autouse=True)
def _what_the_user_is_shown_has_texts(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    """Checks every form, abort and repair issue that a test reaches against the translations.

    The fields of a form have labels, its errors and the abort reasons have texts, and the values
    the code passes (the fingerprint to compare, the reason of a failure) appear in them.
    """
    problems: list[str] = []
    show_form, abort = FlowHandler.async_show_form, FlowHandler.async_abort
    create_issue = ir.async_create_issue

    def checked_form(self: FlowHandler, **kwargs: Any) -> Any:
        result = show_form(self, **kwargs)
        if self.__module__.startswith(package.__name__):
            texts, step_id = _flow_texts(self), result["step_id"]
            step = texts["step"].get(step_id, {})
            fields = {str(key) for key in result["data_schema"].schema}
            if fields != set(step.get("data", {})):
                problems.append(f"{step_id}: labels of {sorted(fields)}")
            shown = {"step": step}
            for error in (result["errors"] or {}).values():
                shown[error] = texts["error"].get(error)
                if not shown[error]:
                    problems.append(f"{step_id}: text of error {error}")
            problems.extend(_check_values(step_id, shown, result["description_placeholders"]))
        return result

    def checked_abort(self: FlowHandler, *, reason: str, **kwargs: Any) -> Any:
        ours = self.__module__.startswith(package.__name__)
        if ours and kwargs.get("translation_domain") != HOMEASSISTANT_DOMAIN:
            text = _flow_texts(self)["abort"].get(reason)
            if not text:
                problems.append(f"text of abort reason {reason}")
            problems.extend(_check_values(reason, text, kwargs.get("description_placeholders")))
        return abort(self, reason=reason, **kwargs)

    def checked_issue(hass: HomeAssistant, domain: str, issue_id: str, **kwargs: Any) -> None:
        if domain == DOMAIN:
            key = kwargs["translation_key"]
            texts = dict(TEXTS["issues"].get(key, {}))
            if not texts:
                problems.append(f"texts of issue {key}")
            fix_flow = texts.pop("fix_flow", "")
            given = kwargs.get("translation_placeholders")
            problems.extend(_check_values(key, texts, given, elsewhere=fix_flow))
        create_issue(hass, domain, issue_id, **kwargs)

    monkeypatch.setattr(FlowHandler, "async_show_form", checked_form)
    monkeypatch.setattr(FlowHandler, "async_abort", checked_abort)
    monkeypatch.setattr(ir, "async_create_issue", checked_issue)
    yield
    assert not problems


def make_entry(title: str | None = None, **options: object) -> MockConfigEntry:
    """A configured panel."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=title or f"Brilliant panel {HOST}",
        unique_id=UNIQUE_ID,
        version=2,
        data={
            CONF_HOST: HOST,
            CONF_USERNAME: "root",
            CONF_PASSWORD: "pw",
            CONF_HOST_KEY: FINGERPRINT,
            CONF_NODE: NODE,
        },
        options={
            CONF_MQTT_PROVIDER: PROVIDER_BUILTIN,
            CONF_MQTT_DEVICE_ID: "",
            CONF_MANAGE_INSTALLS: True,
            **options,
        },
    )


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Add the entry and set it up."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def entity_id(hass: HomeAssistant, platform: str, key: str) -> str | None:
    """Entity id for one of the panel's entities, by unique id."""
    from homeassistant.helpers import entity_registry as er

    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{UNIQUE_ID}_{key}")
