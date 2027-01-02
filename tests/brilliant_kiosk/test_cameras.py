"""What the panels ask about cameras: a doorbell's camera, and talking through a camera's speaker."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import pytest
from custom_components.brilliant_kiosk import cameras
from custom_components.brilliant_kiosk.const import DOMAIN
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockUser

WORD = b"\x01\x02" * 320


@pytest.fixture(autouse=True)
async def _set_up(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "websocket_api", {})
    cameras.async_setup_cameras(hass)


def device(hass: HomeAssistant, name: str, platform: str, *entities: tuple[str, str, Any]) -> None:
    """A device with ``entities``: (entity id, unique id, attributes or None for no state)."""
    entry = MockConfigEntry(domain=platform)
    entry.add_to_hass(hass)
    made = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(platform, name)}
    )
    for entity_id, unique_id, attributes in entities:
        domain, object_id = entity_id.split(".")
        er.async_get(hass).async_get_or_create(
            domain, platform, unique_id, suggested_object_id=object_id, device_id=made.id
        )
        if attributes is not None:
            hass.states.async_set(entity_id, "idle", attributes)


def size(width: int, height: int, features: int = 2) -> dict[str, int]:
    return {"width": width, "height": height, "supported_features": features}


def unifi(hass: HomeAssistant, name: str = "front", **high: Any) -> None:
    device(
        hass,
        name,
        "unifiprotect",
        (f"event.{name}_doorbell", f"{name}_doorbell", {"device_class": "doorbell"}),
        (f"camera.{name}_package_camera", f"{name}_3", size(1600, 1200)),
        (f"camera.{name}_high_resolution_channel", f"{name}_0", high or size(1600, 1200)),
        (f"camera.{name}_medium_resolution_channel", f"{name}_1", size(960, 720)),
        (f"media_player.{name}_speaker", f"{name}_speaker", {}),
    )


async def ask(client: Any, entity_id: str) -> Any:
    await client.send_json_auto_id({"type": f"{DOMAIN}/camera", "entity_id": entity_id})
    reply = await client.receive_json()
    assert reply["success"], reply
    return reply["result"]


async def test_a_doorbell_gets_the_camera_of_its_own_device(
    hass: HomeAssistant, hass_ws_client: Any
) -> None:
    unifi(hass)
    unifi(hass, "back")
    client = await hass_ws_client(hass)
    for _ in range(3):
        for name in ("front", "back"):
            assert await ask(client, f"event.{name}_doorbell") == {
                "camera": f"camera.{name}_high_resolution_channel",
                "speaker": True,
            }
    assert (await ask(client, "camera.front_medium_resolution_channel"))["speaker"] is True


async def test_a_picture_too_large_for_a_panel_gives_way_to_a_smaller_one(
    hass: HomeAssistant,
) -> None:
    unifi(hass, **size(3840, 2160))
    found = cameras.async_camera_of(hass, "event.front_doorbell")
    assert found == "camera.front_medium_resolution_channel"


async def test_a_camera_with_live_video_comes_before_a_larger_still(hass: HomeAssistant) -> None:
    device(
        hass,
        "door",
        "other",
        ("event.ding", "a", {}),
        ("camera.door_last_event", "b", size(1920, 1080, features=0)),
        ("camera.door_live", "c", size(640, 480)),
    )
    assert cameras.async_camera_of(hass, "event.ding") == "camera.door_live"
    # Only UniFi Protect's speakers play a stream while it is made.
    assert cameras.async_speaker_of(hass, "camera.door_live") is None


async def test_a_doorbell_without_a_camera(hass: HomeAssistant, hass_ws_client: Any) -> None:
    device(hass, "chime", "other", ("event.chime", "a", {}))
    client = await hass_ws_client(hass)
    for entity_id in ("event.chime", "event.unknown"):
        assert await ask(client, entity_id) == {"camera": None, "speaker": False}
    assert await ask(client, "camera.unknown") == {"camera": "camera.unknown", "speaker": False}


async def test_a_disabled_camera_is_not_used(hass: HomeAssistant) -> None:
    unifi(hass)
    er.async_get(hass).async_update_entity(
        "camera.front_high_resolution_channel", disabled_by=er.RegistryEntryDisabler.USER
    )
    found = cameras.async_camera_of(hass, "event.front_doorbell")
    assert found == "camera.front_medium_resolution_channel"


async def test_a_user_who_may_not_see_or_use_it(
    hass: HomeAssistant, hass_ws_client: Any, hass_client: Any, hass_admin_user: MockUser
) -> None:
    unifi(hass)
    hass_admin_user.groups = []
    client = await hass_ws_client(hass)
    http = await hass_client()
    url = f"/api/{DOMAIN}/talk/camera.front_high_resolution_channel"
    hass_admin_user.mock_policy({})
    assert await ask(client, "event.front_doorbell") == {"camera": None, "speaker": False}
    hass_admin_user.mock_policy({"entities": {"domains": {"camera": {POLICY_READ: True}}}})
    assert await ask(client, "event.front_doorbell") == {
        "camera": "camera.front_high_resolution_channel",
        "speaker": False,
    }
    assert (await http.post(url, data=WORD)).status == 403


def read(file: bytes) -> tuple[bytes, list[int]]:
    """The sound in a Matroska file as ``ListenView`` makes it, and the time stamps (ms)."""

    def parts(data: bytes) -> list[tuple[str, bytes]]:
        found = []
        while data:
            id_size = next(n for n in range(1, 5) if data[0] >> (8 - n))
            number, data = data[:id_size].hex(), data[id_size:]
            length = int.from_bytes(data[:4], "big") - (1 << 28)
            assert 0 <= length <= len(data) - 4
            found.append((number, data[4 : 4 + length]))
            data = data[4 + length :]
        return found

    start = cameras.MATROSKA_START
    assert file.startswith(start)
    clusters = [dict(parts(data)) for number, data in parts(file[len(start) :])]
    assert all(c["a3"][:4] == b"\x81\0\0\x80" and len(c["a3"]) % 2 == 0 for c in clusters)
    times = [int.from_bytes(c["e7"], "big") for c in clusters]
    return b"".join(c["a3"][4:] for c in clusters), times


class Protect:
    """UniFi Protect's media player: it opens the address and reads to the end, as its library does."""

    def __init__(self, hass: HomeAssistant, client: Any) -> None:
        self.client = client
        self.heard: list[bytes] = []
        self.first = asyncio.Event()
        self.playing = 0
        self.most = 0
        self.urls: list[str] = []
        self.fails = False
        hass.services.async_register("media_player", "play_media", self.play)

    async def play(self, call: ServiceCall) -> None:
        if self.fails:
            raise HomeAssistantError(f"cannot open {call.data['media_content_id']}")
        assert call.data["entity_id"] == "media_player.front_speaker"
        assert call.data["media_content_type"] == "music"
        self.urls.append(call.data["media_content_id"])
        self.playing += 1
        self.most = max(self.most, self.playing)
        reply = await self.client.get(urlsplit(self.urls[-1]).path)
        assert reply.status == 200
        data = b""
        async for chunk in reply.content.iter_any():
            data += chunk
            if len(data) > len(cameras.MATROSKA_START):
                self.first.set()
        self.heard.append(data)
        self.playing -= 1


@pytest.fixture
async def protect(hass: HomeAssistant, hass_client_no_auth: Any) -> Protect:
    unifi(hass)
    hass.config.api = SimpleNamespace(
        use_ssl=False, port=8123, local_ip="192.0.2.1", host="192.0.2.1"
    )
    return Protect(hass, await hass_client_no_auth())


URL = f"/api/{DOMAIN}/talk/camera.front_high_resolution_channel"


async def test_what_is_said_is_played_while_it_is_being_said(
    hass: HomeAssistant, hass_client: Any, protect: Protect
) -> None:
    client = await hass_client()
    for turn in range(3):
        protect.first.clear()

        async def speak() -> AsyncIterator[bytes]:
            yield WORD
            await asyncio.wait_for(protect.first.wait(), 5)
            yield WORD * 2

        assert (await client.post(URL, data=speak())).status == 200
        await hass.async_block_till_done(wait_background_tasks=True)
        assert [read(heard)[0] for heard in protect.heard[turn:]] == [WORD * 3]
    assert not hass.data[cameras.DATA_TALKS]


async def test_the_address_is_good_once_and_stays_on_this_computer(
    hass: HomeAssistant, hass_client: Any, protect: Protect
) -> None:
    client = await hass_client()
    for _ in range(2):
        await client.post(URL, data=WORD)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(set(protect.urls)) == 2
    for url in protect.urls:
        assert url.startswith("http://127.0.0.1:8123/")
        assert (await protect.client.get(urlsplit(url).path)).status == 404
    assert (await protect.client.post(URL, data=WORD)).status == 401


async def test_two_panels_do_not_cut_each_other_off(
    hass: HomeAssistant, hass_client: Any, protect: Protect
) -> None:
    client = await hass_client()
    replies = await asyncio.gather(*(client.post(URL, data=WORD * n) for n in (1, 2, 3)))
    assert [r.status for r in replies] == [200] * 3
    await hass.async_block_till_done(wait_background_tasks=True)
    assert protect.most == 1
    assert sorted(read(heard)[0] for heard in protect.heard) == [WORD * n for n in (1, 2, 3)]


async def test_sound_cut_in_the_middle_of_a_sample_stays_whole_and_in_time(
    hass: HomeAssistant, hass_client: Any, protect: Protect
) -> None:
    said = bytes(range(256)) * 25  # 200 ms

    async def speak() -> AsyncIterator[bytes]:
        for start in range(0, len(said), 1601):
            yield said[start : start + 1601]
            await asyncio.sleep(0.02)

    assert (await (await hass_client()).post(URL, data=speak())).status == 200
    await hass.async_block_till_done(wait_background_tasks=True)
    assert read(protect.heard[0]) == (said, [0, 50, 100, 150])


async def test_a_camera_that_does_not_play_it(
    hass: HomeAssistant, hass_client: Any, protect: Protect, caplog: pytest.LogCaptureFixture
) -> None:
    client = await hass_client()
    caplog.set_level(logging.DEBUG, "custom_components.brilliant_kiosk")
    protect.fails = True

    async def speak() -> AsyncIterator[bytes]:
        for _ in range(5):
            yield WORD
            await asyncio.sleep(0.02)

    for _ in range(3):
        assert (await client.post(URL, data=speak())).status == 502
    ours = [r.getMessage() for r in caplog.records if r.name.endswith("brilliant_kiosk.cameras")]
    assert ours == ["Cannot talk through media_player.front_speaker: HomeAssistantError"] * 3
    assert not hass.data[cameras.DATA_TALKS]
    protect.fails = False
    assert (await client.post(URL, data=WORD)).status == 200
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(protect.heard) == 1


async def test_no_speaker(hass: HomeAssistant, hass_client: Any) -> None:
    client = await hass_client()
    assert (await client.post(f"/api/{DOMAIN}/talk/camera.nothing", data=WORD)).status == 404


@pytest.mark.parametrize(
    ("ssl", "hosts", "start"),
    [
        (False, None, "http://127.0.0.1:8123/x"),
        (True, ["::"], "https://127.0.0.1:8123/x"),
        (False, ["192.0.2.7"], "http://192.0.2.7:8123/x"),
    ],
)
async def test_the_address_home_assistant_has_for_itself(
    hass: HomeAssistant, ssl: bool, hosts: list[str] | None, start: str
) -> None:
    hass.config.api = SimpleNamespace(use_ssl=ssl, port=8123, host=(hosts or ["192.0.2.1"])[0])
    hass.http.server_host = hosts
    assert cameras._own_url(hass, "/x") == start


async def test_without_a_web_server_there_is_no_address(hass: HomeAssistant) -> None:
    hass.config.api = None
    with pytest.raises(RuntimeError, match="no HTTP server"):
        cameras._own_url(hass, "/x")
