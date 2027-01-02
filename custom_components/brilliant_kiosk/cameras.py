"""What the panels ask about cameras: which one a doorbell belongs to, and how to talk through it.

A panel shows a camera over Home Assistant's own WebRTC, and talks back over the same connection
where the camera's integration supports it. Two things it cannot find out by itself:

* **Which camera goes with a doorbell.** It tries the names first, which fails for an integration
  that names its cameras after something else (UniFi Protect: "High resolution channel"). The
  websocket command ``brilliant_kiosk/camera`` answers with the camera of the same device.
* **How to talk where Home Assistant offers no two-way audio.** UniFi Protect only plays media on a
  camera's speaker. The panel posts what its microphone hears to ``TalkView``, and the speaker is
  told to play it from ``ListenView``, while it is still being spoken. Nothing is stored.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import struct
from http import HTTPStatus
from typing import Any, Final

import probatio
from aiohttp import web
from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.components.http.const import KEY_HASS_USER
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import websocket_command
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import Context, HomeAssistant, State, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.http import KEY_HASS, HomeAssistantView
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

#: Integrations whose camera speaker is a media player that plays a stream while it is being made.
SPEAKER_PLATFORMS: Final = frozenset({"unifiprotect"})
#: The end of the unique id of UniFi Protect's package camera, which looks at the floor.
PACKAGE_CAMERA: Final = "_3"
#: The largest picture a first-generation panel decodes.
MAX_WIDTH: Final = 1920
MAX_HEIGHT: Final = 1456
#: ``CameraEntityFeature.STREAM``, without importing the camera integration.
FEATURE_STREAM: Final = 2

#: 16 bit, mono: what the panels send.
RATE: Final = 16000
#: The longest single talk, with some room: the panel stops after a minute.
MAX_BYTES: Final = 70 * RATE * 2

type Talk = asyncio.Queue[bytes | None]
DATA_TALKS: HassKey[dict[str, Talk]] = HassKey(f"{DOMAIN}_talks")
DATA_LOCKS: HassKey[dict[str, asyncio.Lock]] = HassKey(f"{DOMAIN}_talk_locks")


def _element(number: str, data: bytes) -> bytes:
    """One element of a Matroska file."""
    return bytes.fromhex(number) + (len(data) | 1 << 28).to_bytes(4, "big") + data


#: The start of a Matroska file without an end, with one track of what the panels send. Not WAV:
#: that has no time stamps, and FFmpeg then reads 50 packets (3 seconds) before it plays the first.
MATROSKA_START: Final = (
    _element(
        "1a45dfa3",
        _element("4282", b"matroska") + _element("4287", b"\4") + _element("4285", b"\2"),
    )
    + bytes.fromhex("18538067 01ffffffffffffff")  # the segment, of unknown length
    + _element("1549a966", _element("2ad7b1", (1_000_000).to_bytes(3, "big")))  # times are in ms
    + _element(
        "1654ae6b",
        _element(
            "ae",
            _element("d7", b"\1")  # number, id and type (audio) of the track
            + _element("73c5", b"\1")
            + _element("83", b"\2")
            + _element("86", b"A_PCM/INT/LIT")
            + _element(
                "e1",
                _element("b5", struct.pack(">f", RATE))
                + _element("9f", b"\1")
                + _element("6264", b"\x10"),
            ),
        ),
    )
)


def _cluster(start: int, pcm: bytes) -> bytes:
    """``pcm`` as the part of the file that begins ``start`` bytes into the talk."""
    at = start * 1000 // (RATE * 2)
    return _element(
        "1f43b675", _element("e7", at.to_bytes(4, "big")) + _element("a3", b"\x81\0\0\x80" + pcm)
    )


@callback
def async_setup_cameras(hass: HomeAssistant) -> None:
    """Register the websocket command and the two views, once for all panels."""
    hass.data[DATA_TALKS] = {}
    hass.data[DATA_LOCKS] = {}
    websocket_api.async_register_command(hass, ws_camera)
    hass.http.register_view(TalkView)
    hass.http.register_view(ListenView)


@callback
def _on_device(hass: HomeAssistant, entity_id: str, domain: str) -> list[er.RegistryEntry]:
    """The enabled entities of ``domain`` on the device of ``entity_id``."""
    registry = er.async_get(hass)
    entry = registry.async_get(entity_id)
    if entry is None or entry.device_id is None:
        return []
    return [
        other
        for other in er.async_entries_for_device(registry, entry.device_id)
        if other.domain == domain
    ]


def _size(state: State | None) -> tuple[int, int]:
    attributes = state.attributes if state else {}
    width, height = attributes.get("width"), attributes.get("height")
    return (width, height) if isinstance(width, int) and isinstance(height, int) else (0, 0)


@callback
def async_camera_of(hass: HomeAssistant, entity_id: str) -> str | None:
    """The camera on the same device that a panel shows best, or None.

    One with live video comes first, then one a panel can decode, then the largest picture.
    """

    def rank(entry: er.RegistryEntry) -> tuple[bool, bool, int]:
        state = hass.states.get(entry.entity_id)
        width, height = _size(state)
        features = state.attributes.get("supported_features", 0) if state else 0
        return (
            bool(features & FEATURE_STREAM),
            width <= MAX_WIDTH and height <= MAX_HEIGHT,
            width * height,
        )

    cameras = [
        entry
        for entry in _on_device(hass, entity_id, "camera")
        if not (entry.platform == "unifiprotect" and entry.unique_id.endswith(PACKAGE_CAMERA))
    ]
    return max(cameras, key=rank).entity_id if cameras else None


@callback
def async_speaker_of(hass: HomeAssistant, camera: str) -> str | None:
    """The media player to talk through, for a camera without two-way audio in Home Assistant."""
    return next(
        (
            entry.entity_id
            for entry in _on_device(hass, camera, "media_player")
            if entry.platform in SPEAKER_PLATFORMS
        ),
        None,
    )


@websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/camera",
        probatio.Required("entity_id"): cv.entity_id,
    }
)
@callback
def ws_camera(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Answer a panel: the camera of a doorbell, or the camera itself, and whether ``TalkView`` can
    be used to talk through it.
    """
    asked: str = msg["entity_id"]
    camera = asked if asked.startswith("camera.") else async_camera_of(hass, asked)
    allowed = connection.user.permissions.check_entity
    if camera is not None and not allowed(camera, POLICY_READ):
        camera = None
    speaker = async_speaker_of(hass, camera) if camera else None
    connection.send_result(
        msg["id"],
        {"camera": camera, "speaker": speaker is not None and allowed(speaker, POLICY_CONTROL)},
    )


def _own_url(hass: HomeAssistant, path: str) -> str:
    """An address of this Home Assistant for itself: the sound does not leave the computer."""
    api = hass.config.api
    if api is None:  # the HTTP server is a dependency, so it has started
        raise RuntimeError("Home Assistant has no HTTP server")
    everywhere = {"0.0.0.0", "::", "127.0.0.1"}  # noqa: S104 - compared with, nothing is bound
    hosts = hass.http.server_host
    host = "127.0.0.1" if not hosts or everywhere & set(hosts) else api.host
    return f"{'https' if api.use_ssl else 'http'}://{host}:{api.port}{path}"


class TalkView(HomeAssistantView):
    """Takes what is said at a panel, and has it played on the camera's speaker meanwhile."""

    url = f"/api/{DOMAIN}/talk/{{entity_id}}"
    name = f"api:{DOMAIN}:talk"

    async def post(self, request: web.Request, entity_id: str) -> web.Response:
        """Body: 16 kHz mono 16 bit PCM, for as long as the button is held."""
        hass = request.app[KEY_HASS]
        user = request[KEY_HASS_USER]
        speaker = async_speaker_of(hass, entity_id)
        if speaker is None:
            return self.json_message("No speaker to talk through", HTTPStatus.NOT_FOUND)
        if not user.permissions.check_entity(speaker, POLICY_CONTROL):
            return self.json_message("Not allowed", HTTPStatus.FORBIDDEN)
        talk: Talk = asyncio.Queue()
        token = secrets.token_urlsafe(32)
        hass.data[DATA_TALKS][token] = talk
        playing = hass.async_create_background_task(
            _async_play(hass, speaker, token, self.context(request)), f"{DOMAIN} talk"
        )
        size = 0
        try:
            async for chunk in request.content.iter_any():
                size += len(chunk)
                if playing.done() or size > MAX_BYTES:
                    break
                talk.put_nowait(chunk)
        finally:
            talk.put_nowait(None)
        if playing.done() and not playing.result():
            return self.json_message("The camera did not play it", HTTPStatus.BAD_GATEWAY)
        return self.json_message("ok")


async def _async_play(hass: HomeAssistant, speaker: str, token: str, context: Context) -> bool:
    """Have ``speaker`` play one talk, after the one before it has ended; whether it did."""
    lock = hass.data[DATA_LOCKS].setdefault(speaker, asyncio.Lock())
    try:
        async with lock:
            await hass.services.async_call(
                "media_player",
                "play_media",
                {
                    ATTR_ENTITY_ID: speaker,
                    "media_content_id": _own_url(hass, f"/api/{DOMAIN}/listen/{token}"),
                    "media_content_type": "music",
                },
                blocking=True,
                context=context,
            )
    except Exception as err:  # whatever the integration raises; the address stays out of the log
        _LOGGER.warning("Cannot talk through %s: %s", speaker, type(err).__name__)
        return False
    finally:
        hass.data[DATA_TALKS].pop(token, None)
    return True


class ListenView(HomeAssistantView):
    """One talk as sound without an end, for the camera's integration.

    The token is the permission: it is random, known to that integration only, and good for one
    request.
    """

    url = f"/api/{DOMAIN}/listen/{{token}}"
    name = f"api:{DOMAIN}:listen"
    requires_auth = False

    async def get(self, request: web.Request, token: str) -> web.StreamResponse:
        """Send the talk as it comes in."""
        talk = request.app[KEY_HASS].data[DATA_TALKS].pop(token, None)
        if talk is None:
            return self.json_message("Not found", HTTPStatus.NOT_FOUND)
        response = web.StreamResponse(headers={"Content-Type": "audio/x-matroska"})
        await response.prepare(request)
        await response.write(MATROSKA_START)
        sent, rest = 0, b""
        while (chunk := await talk.get()) is not None:
            rest += chunk
            whole = len(rest) // 2 * 2  # a sample can be cut in two on its way
            if whole:
                await response.write(_cluster(sent, rest[:whole]))
                sent, rest = sent + whole, rest[whole:]
        await response.write_eof()
        return response
