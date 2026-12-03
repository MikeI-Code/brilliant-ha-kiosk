"""Live video and fresh stills for Ring cameras: the ring-mqtt add-on.

Home Assistant's own Ring integration serves a camera picture from the last *recorded event*, often
hours old, and no live video a panel could play. The third-party ring-mqtt add-on
(https://github.com/tsightler/ring-mqtt-ha-addon, MIT) publishes fresh stills (on an interval and
on motion or a ring) and an RTSP stream per camera. This module

* raises one repair issue, for the whole integration, while the Ring integration has cameras and
  ring-mqtt is not installed (re-checked at most once an hour), and keeps it ignored once declined
  (the fix flow's "don't suggest this again", or Ignore in Settings, Repairs), and
* does the work of its fix flow (``repairs.RingLiveFlow``): install and start the add-on through the
  Supervisor, sign it in to Ring, and set the snapshot entities it creates.

Everything that needs the Supervisor client imports it inside the function: ``aiohasupervisor`` is
a requirement of Home Assistant's ``hassio`` integration only, so it does not exist on an
installation without a Supervisor, and this integration must still load there.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final

import aiohttp
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.hassio import is_hassio
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN, ISSUE_RING_LIVE, RING_LIVE_DOCS_URL, TRANSLATION_RING_LIVE_MANUAL

if TYPE_CHECKING:
    from aiohasupervisor import SupervisorClient

_LOGGER = logging.getLogger(__name__)

RING_DOMAIN: Final = "ring"
#: The repository the add-on comes from (its ``repository.yaml``), and the end of its store slug
#: (``<repository hash>_ring_mqtt``; an add-on built locally is ``local_ring_mqtt``).
REPOSITORY_URL: Final = "https://github.com/tsightler/ring-mqtt-ha-addon"
ADDON_SLUG_SUFFIX: Final = "_ring_mqtt"
ADDON_NAME: Final = "Ring-MQTT with Video Streaming"
#: The add-on's sign-in page and API (ingress port), reached by the add-on's hostname.
WEB_PORT: Final = 55123
#: The RTSP server of the add-on, opened on the Home Assistant host.
RTSP_PORT: Final = 8554
LIVESTREAM_USER: Final = "brilliant"
#: The defaults of the add-on's ``config.yaml`` (``livestream_*`` are set per install).
ADDON_OPTIONS: Final[Mapping[str, Any]] = {
    "mqtt_url": "mqtt://auto_username:auto_password@auto_hostname",
    "mqtt_options": "",
    "disarm_code": "",
    "enable_cameras": True,
    "enable_modes": False,
    "enable_panic": False,
    "branch": "addon",
    "debug": "ring-*",
    "location_ids": [],
}

#: What the fix sets on every Ring camera ring-mqtt publishes: ``All`` is every trigger the camera
#: supports (interval, motion and, for doorbells, a press), every 5 minutes.
SNAPSHOT_MODE: Final = "All"
SNAPSHOT_INTERVAL: Final = 300

#: Where declining the suggestion is kept: ``{"declined": bool}``. The issue registry alone cannot
#: keep it, because the issue is deleted (Ring unloaded, the last panel reloaded) and raised again,
#: and a new issue is not ignored.
STORAGE_KEY: Final = f"{DOMAIN}.ring_live"
STORAGE_VERSION: Final = 1

#: How often the issue is re-evaluated (the Supervisor is only asked then, and at start-up).
CHECK_INTERVAL: Final = timedelta(hours=1)

#: Bounded waits of the fix flow, in seconds (module level so tests can shorten them).
WEB_TIMEOUT: float = 60.0
WEB_POLL: float = 2.0
SNAPSHOT_TIMEOUT: float = 90.0
#: With at least one camera published, how long no further one has to appear before going on.
SNAPSHOT_SETTLE: float = 15.0
SNAPSHOT_POLL: float = 3.0
#: After the flow: how long, and how often, to look again for cameras that had not appeared yet
#: (ring-mqtt can take minutes to discover them after its first sign-in).
SNAPSHOT_LATER_TIMEOUT: float = 900.0
SNAPSHOT_LATER_POLL: float = 30.0
REQUEST_TIMEOUT: float = 60.0

_PROBE_TIMEOUT = aiohttp.ClientTimeout(total=5)


class RingLiveError(Exception):
    """A step of the fix failed; ``key`` is the translated form error, ``detail`` its reason."""

    def __init__(self, key: str, detail: str = "") -> None:
        """Remember the error key and the reason to show."""
        super().__init__(f"{key}: {detail}" if detail else key)
        self.key = key
        self.detail = detail


class AccountResult(StrEnum):
    """What the add-on answered to a sign-in or a 2-step code."""

    DONE = "done"
    NEEDS_CODE = "needs_code"


# -- what is there --------------------------------------------------------------------------------


@callback
def ring_camera_count(hass: HomeAssistant) -> int:
    """The number of cameras of the loaded Ring config entries (disabled entities do not count).

    Only the entity registry and the *state* of the Ring entry are looked at, never its data.
    """
    loaded: dict[str, bool] = {}

    def is_loaded(entry_id: str) -> bool:
        if entry_id not in loaded:
            entry = hass.config_entries.async_get_entry(entry_id)
            loaded[entry_id] = entry is not None and entry.state is ConfigEntryState.LOADED
        return loaded[entry_id]

    return sum(
        1
        for entity in er.async_get(hass).entities.values()
        if entity.domain == "camera"
        and entity.platform == RING_DOMAIN
        and not entity.disabled
        and entity.config_entry_id is not None
        and is_loaded(entity.config_entry_id)
    )


@dataclass(frozen=True, slots=True)
class SnapshotEntities:
    """The snapshot entities ring-mqtt created, by entity id."""

    modes: tuple[str, ...]
    intervals: tuple[str, ...]


@callback
def find_snapshot_entities(hass: HomeAssistant) -> SnapshotEntities:
    """The ``select`` and ``number`` entities ring-mqtt makes for each Ring camera.

    ring-mqtt announces them by MQTT discovery with the unique ids ``<device id>_snapshot_mode``
    and ``<device id>_snapshot_interval`` on a device whose manufacturer is "Ring" (``mf``).
    Disabled entities are left out.
    """
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    modes: list[str] = []
    intervals: list[str] = []
    for entry in entities.entities.values():
        if entry.platform != "mqtt" or entry.disabled:
            continue
        if entry.domain == "select" and entry.unique_id.endswith("_snapshot_mode"):
            found = modes
        elif entry.domain == "number" and entry.unique_id.endswith("_snapshot_interval"):
            found = intervals
        else:
            continue
        device = devices.async_get(entry.device_id) if entry.device_id else None
        if isinstance(device, dr.DeviceEntry) and device.manufacturer == "Ring":
            found.append(entry.entity_id)
    return SnapshotEntities(tuple(sorted(modes)), tuple(sorted(intervals)))


def _client(hass: HomeAssistant) -> SupervisorClient:
    """The Supervisor client of Home Assistant's hassio integration (imported only here)."""
    from homeassistant.components.hassio import get_supervisor_client

    return get_supervisor_client(hass)


async def async_find_addon(hass: HomeAssistant) -> str | None:
    """The slug of the installed ring-mqtt add-on, or None when it is not installed.

    Any repository: the slug ends with ``_ring_mqtt`` (also the Home Assistant "local" add-ons).
    """
    from aiohasupervisor import SupervisorError

    try:
        addons = await _client(hass).addons.list()
    except SupervisorError as err:
        raise RingLiveError("supervisor_failed", str(err)) from err
    return next((a.slug for a in addons if a.slug.endswith(ADDON_SLUG_SUFFIX)), None)


# -- the repair issue -----------------------------------------------------------------------------


@dataclass(slots=True)
class _Declined:
    """Whether the user declined ring-mqtt, and the store it is kept in."""

    store: Store[dict[str, bool]]
    value: bool


DATA_DECLINED: HassKey[_Declined] = HassKey(f"{DOMAIN}_ring_live_declined")


async def _async_declined(hass: HomeAssistant) -> _Declined:
    """The declined state, loaded from its store the first time."""
    if (declined := hass.data.get(DATA_DECLINED)) is None:
        store = Store[dict[str, bool]](hass, STORAGE_VERSION, STORAGE_KEY)
        data = await store.async_load() or {}
        declined = hass.data.setdefault(
            DATA_DECLINED, _Declined(store, bool(data.get("declined", False)))
        )
    return declined


async def async_set_declined(hass: HomeAssistant, value: bool) -> None:
    """Remember whether the user wants the suggestion (saved only when it changes)."""
    declined = await _async_declined(hass)
    if declined.value != value:
        declined.value = value
        await declined.store.async_save({"declined": value})


async def async_decline(hass: HomeAssistant) -> None:
    """Stop suggesting ring-mqtt: remember it and ignore the issue (it stays under "ignored")."""
    await async_set_declined(hass, True)
    if ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_RING_LIVE) is not None:
        ir.async_ignore_issue(hass, DOMAIN, ISSUE_RING_LIVE, True)


async def async_sync_issue(hass: HomeAssistant) -> None:
    """Raise or clear the ``ring_live_video`` issue.

    Raised when a loaded Ring entry has a camera and ring-mqtt is not installed: neither its
    add-on (asked of the Supervisor, when there is one) nor its entities (any other way of running
    it, and what clears the issue without a Supervisor) exist. When the Supervisor cannot be
    asked the issue stays as it is until the next check.

    Once declined it is raised ignored, so it does not come back. Ignoring or un-ignoring the issue
    in Settings, Repairs is what is remembered (an issue that is not there changes nothing).
    """
    if ring_camera_count(hass) == 0 or find_snapshot_entities(hass).modes:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_RING_LIVE)
        return
    supervisor = is_hassio(hass)
    if supervisor:
        try:
            installed = await async_find_addon(hass) is not None
        except RingLiveError as err:
            _LOGGER.debug("Cannot tell whether ring-mqtt is installed: %s", err)
            return
        if installed:
            ir.async_delete_issue(hass, DOMAIN, ISSUE_RING_LIVE)
            return
    existing = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_RING_LIVE)
    if existing is not None:
        await async_set_declined(hass, existing.dismissed_version is not None)
    declined = (await _async_declined(hass)).value
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_RING_LIVE,
        is_fixable=supervisor,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        learn_more_url=None if supervisor else RING_LIVE_DOCS_URL,
        translation_key=ISSUE_RING_LIVE if supervisor else TRANSLATION_RING_LIVE_MANUAL,
    )
    if declined and existing is None:
        ir.async_ignore_issue(hass, DOMAIN, ISSUE_RING_LIVE, True)


@dataclass(slots=True)
class RingLiveWatcher:
    """The one hourly check for all panels, and the config entries that use it."""

    unsub: CALLBACK_TYPE
    cancel_start: CALLBACK_TYPE
    users: set[str]


DATA_RING_LIVE: HassKey[RingLiveWatcher] = HassKey(f"{DOMAIN}_ring_live")


def async_acquire_ring_live(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Start checking for ring-mqtt (once for all entries) and stop with the last of them.

    The first check runs as soon as Home Assistant has started (Ring is loaded by then), then once
    an hour. It never delays the setup of a panel.
    """
    watcher = hass.data.get(DATA_RING_LIVE)
    if watcher is None:

        @callback
        def _check(_trigger: HomeAssistant | datetime) -> None:
            hass.async_create_background_task(
                async_sync_issue(hass), f"{DOMAIN} ring-mqtt check", eager_start=False
            )

        watcher = hass.data[DATA_RING_LIVE] = RingLiveWatcher(
            async_track_time_interval(hass, _check, CHECK_INTERVAL, cancel_on_shutdown=True),
            async_at_started(hass, _check),
            set(),
        )
    watcher.users.add(entry.entry_id)
    entry.async_on_unload(lambda: async_release_ring_live(hass, entry.entry_id))


@callback
def async_release_ring_live(hass: HomeAssistant, entry_id: str) -> None:
    """Drop ``entry_id``'s use of the check; with the last one the check and the issue go."""
    watcher = hass.data.get(DATA_RING_LIVE)
    if watcher is None:
        return
    watcher.users.discard(entry_id)
    if watcher.users:
        return
    del hass.data[DATA_RING_LIVE]
    watcher.unsub()
    watcher.cancel_start()
    ir.async_delete_issue(hass, DOMAIN, ISSUE_RING_LIVE)


# -- the fix: install, sign in, snapshots ---------------------------------------------------------


def _same_repository(url: str) -> bool:
    return url.lower().rstrip("/").removesuffix(".git") == REPOSITORY_URL


async def _install(client: SupervisorClient) -> str:
    """Add the repository, install the add-on and give it its options; returns its slug.

    The Supervisor calls raise ``SupervisorError`` (handled by the caller). Installing waits for the
    image download, which is why this runs as a progress task.
    """
    from aiohasupervisor.models import AddonsOptions, StoreAddRepository

    repositories = await client.store.repositories_list()
    if not any(_same_repository(repository.source) for repository in repositories):
        await client.store.add_repository(StoreAddRepository(repository=REPOSITORY_URL))
    await client.store.reload()
    store = await client.store.addons_list()
    slug = next((a.slug for a in store if a.slug.endswith(ADDON_SLUG_SUFFIX)), None)
    if slug is None:
        raise RingLiveError("addon_not_found", REPOSITORY_URL)
    await client.store.install_addon(slug)
    await client.addons.set_addon_options(
        slug,
        AddonsOptions(
            config={
                **ADDON_OPTIONS,
                "livestream_user": LIVESTREAM_USER,
                "livestream_pass": secrets.token_urlsafe(18),
            },
            network={f"{RTSP_PORT}/tcp": RTSP_PORT},
        ),
    )
    return slug


async def async_ensure_addon(hass: HomeAssistant) -> str:
    """Install (when missing) and start the add-on; returns the hostname it is reached by.

    An add-on that is already installed keeps its options (it may be configured already) and is
    only started when it is not running.
    """
    from aiohasupervisor import SupervisorError
    from aiohasupervisor.models import AddonState

    client = _client(hass)
    try:
        slug = await async_find_addon(hass) or await _install(client)
        info = await client.addons.addon_info(slug)
        if info.state not in (AddonState.STARTED, AddonState.STARTUP):
            await client.addons.start_addon(slug)
    except SupervisorError as err:
        raise RingLiveError("supervisor_failed", str(err)) from err
    return info.hostname


def web_url(hostname: str) -> str:
    """The address of the add-on's sign-in service on the internal network."""
    return f"http://{hostname}:{WEB_PORT}"


async def async_wait_for_web(hass: HomeAssistant, hostname: str) -> bool:
    """Wait (bounded) until the add-on answers; returns whether it is signed in to Ring."""
    session = async_get_clientsession(hass)
    deadline = hass.loop.time() + WEB_TIMEOUT
    while True:
        try:
            async with session.get(
                f"{web_url(hostname)}/get-state", timeout=_PROBE_TIMEOUT
            ) as response:
                if response.status == 200:
                    body = await response.json(content_type=None)
                    return isinstance(body, dict) and body.get("connected") is True
        except (aiohttp.ClientError, TimeoutError, ValueError):
            pass  # not up yet
        if hass.loop.time() >= deadline:
            raise RingLiveError("addon_not_responding", hostname)
        await asyncio.sleep(WEB_POLL)


async def _post(session: aiohttp.ClientSession, url: str, payload: dict[str, str]) -> AccountResult:
    """POST to the add-on and read its answer; the payload (a password) is never logged."""
    try:
        async with session.post(
            url, json=payload, timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
        ) as response:
            status = response.status
            body = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise RingLiveError("addon_unreachable", type(err).__name__) from err
    data: Mapping[str, Any] = body if isinstance(body, dict) else {}
    if status == 200 and data.get("success") is True:
        return AccountResult.DONE
    if status == 200 and data.get("requires2fa") is True:
        return AccountResult.NEEDS_CODE
    if status == 400:
        raise RingLiveError("ring_rejected", str(data.get("error") or ""))
    raise RingLiveError("addon_unreachable", f"HTTP {status}")


async def async_submit_account(
    session: aiohttp.ClientSession, hostname: str, email: str, password: str
) -> AccountResult:
    """Send the Ring sign-in to the add-on; Ring may then ask for a 2-step code."""
    return await _post(
        session, f"{web_url(hostname)}/submit-account", {"email": email, "password": password}
    )


async def async_submit_code(session: aiohttp.ClientSession, hostname: str, code: str) -> None:
    """Send the 2-step code (the add-on remembers the sign-in of the same session's last call)."""
    result = await _post(session, f"{web_url(hostname)}/submit-code", {"code": code})
    if result is not AccountResult.DONE:
        raise RingLiveError("addon_unreachable", "unexpected answer")


async def async_configure_snapshots(hass: HomeAssistant) -> int:
    """Wait (bounded) for ring-mqtt's camera entities, then set them; returns how many cameras.

    Done as soon as every camera of the Ring integration has appeared, or, once at least one has,
    when no other turns up for a while (ring-mqtt may know fewer cameras than the Ring
    integration). Returns 0 when none appeared in time (they then keep ring-mqtt's defaults).
    """
    expected = max(ring_camera_count(hass), 1)
    count, changed = 0, hass.loop.time()
    deadline = changed + SNAPSHOT_TIMEOUT
    while True:
        now = hass.loop.time()
        found = find_snapshot_entities(hass)
        # A camera counts when both of its entities exist (they are announced one after another).
        cameras = min(len(found.modes), len(found.intervals))
        if cameras != count:
            count, changed = cameras, now
        if count >= expected or now >= deadline or (count and now - changed >= SNAPSHOT_SETTLE):
            break
        await asyncio.sleep(SNAPSHOT_POLL)
    configured = 0
    for entity_id in found.modes:
        configured += await _set(
            hass, "select", "select_option", {ATTR_ENTITY_ID: entity_id, "option": SNAPSHOT_MODE}
        )
    for entity_id in found.intervals:
        await _set(
            hass,
            "number",
            "set_value",
            {ATTR_ENTITY_ID: entity_id, "value": SNAPSHOT_INTERVAL},
        )
    return configured


async def async_configure_snapshots_later(hass: HomeAssistant) -> int:
    """Keep looking (bounded) for ring-mqtt's camera entities after the flow, then set them.

    Started when none had appeared during the flow; returns how many cameras were set (0 when
    none appeared within ``SNAPSHOT_LATER_TIMEOUT``).
    """
    deadline = hass.loop.time() + SNAPSHOT_LATER_TIMEOUT
    while not find_snapshot_entities(hass).modes:
        if hass.loop.time() >= deadline:
            _LOGGER.warning(
                "ring-mqtt's cameras did not appear; snapshot settings left as they are"
            )
            return 0
        await asyncio.sleep(SNAPSHOT_LATER_POLL)
    return await async_configure_snapshots(hass)


async def _set(hass: HomeAssistant, domain: str, service: str, data: dict[str, Any]) -> int:
    """Call one entity service; 1 when it worked (a refusal leaves that camera its defaults)."""
    try:
        await hass.services.async_call(domain, service, data, blocking=True)
    except HomeAssistantError as err:
        _LOGGER.warning("Cannot set %s: %s", data[ATTR_ENTITY_ID], err)
        return 0
    return 1
