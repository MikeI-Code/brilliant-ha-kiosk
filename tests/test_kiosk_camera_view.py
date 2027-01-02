"""Live video, sound and talking back on the full-screen camera view, through Home Assistant.

Plain pytest. ha-kiosk-camera.py runs whole against a stand-in for Home Assistant on a local port, with
stand-ins for GStreamer and ALSA that count what is open; the bridge runs real processes; the screen's
JavaScript runs in Node. No camera, microphone or speaker is used.
"""

from __future__ import annotations

import asyncio
import http.client
import importlib.util
import json
import re
import sys
import threading
import time
import types
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web

from tests.test_kiosk_bridge_bus import bridge  # noqa: F401  (fixture)
from tests.test_kiosk_hardening import ROOT, _functions, _node

FRAME = b"\1\2" * 320
ANSWER = (
    "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=sendonly\r\na=rtpmap:111 opus/48000/2\r\n"
    "m=audio 9 UDP/TLS/RTP/SAVPF 8\r\na=recvonly\r\n"
    "m=video 9 UDP/TLS/RTP/SAVPF 102\r\na=sendonly\r\na=rtpmap:102 H264/90000\r\n"
)
TALK_ON = {"CAMERA_TALK": "1"}


def until(met: Callable[[], bool], what: str = "", seconds: float = 8) -> None:
    end = time.monotonic() + seconds
    while not met():
        assert time.monotonic() < end, what or "it never came"
        time.sleep(0.005)


class Alsa(types.ModuleType):
    PCM_CAPTURE, PCM_PLAYBACK, PCM_FORMAT_S16_LE = "microphone", "speaker", "S16_LE"

    def __init__(self) -> None:
        super().__init__("alsaaudio")
        self.opened = {"microphone": 0, "speaker": 0}
        self.open = {"microphone": 0, "speaker": 0}
        self.most = 0
        self.played = 0
        self.close_secs = 0.0

    def PCM(self, kind: str, **_settings: Any) -> Any:
        self.opened[kind] += 1
        self.open[kind] += 1
        self.most = max(self.most, self.open["microphone"])

        def read() -> tuple[int, bytes]:
            time.sleep(0.002)
            return 320, FRAME

        def write(_pcm: bytes) -> None:
            self.played += 1

        def close() -> None:
            time.sleep(self.close_secs)
            self.open[kind] -= 1

        return types.SimpleNamespace(read=read, write=write, close=close)


@pytest.fixture
def alsa(monkeypatch: pytest.MonkeyPatch) -> Alsa:
    made = Alsa()
    monkeypatch.setitem(sys.modules, "alsaaudio", made)
    return made


@pytest.fixture
def cam(alsa: Alsa) -> Any:
    spec = importlib.util.spec_from_file_location(
        "ha_kiosk_camera_under_test", ROOT / "kiosk" / "ha-kiosk-camera.py"
    )
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Link:
    """In place of the WebRTC connection."""

    last: Link

    def __init__(self, *args: Any) -> None:
        self.video, self.microphone, self.native, self.servers, self.said, self.speaker = args
        self.answers: list[str] = []
        self.candidates: list[Any] = []
        self.spoken: list[Any] = []
        self.closed = False
        self.gains: list[float] = []
        Link.last = self

    def offer(self) -> str:
        self.said(candidate=(0, "candidate:mine"))
        return "the offer"

    def answer(self, text: str) -> Any:
        self.answers.append(text)
        got = self.cam.answered(text)
        self.said(heard=True)
        if got["video"] and self.video:
            self.said(port=40123, width=1600, height=1200)
        return got

    def candidate(self, line: int, text: str) -> None:
        self.candidates.append((line, text))

    def speak(self, pcm: Any) -> None:
        self.spoken.append(pcm)

    def loudness(self, factor: float) -> None:
        self.gains.append(factor)

    def close(self) -> None:
        self.closed = True

    cam: Any


class Assistant:
    """Home Assistant's side, and the running program."""

    def __init__(self, cam: Any, answer: str) -> None:
        self.cam, self.answer = cam, answer
        self.asked: list[dict[str, Any]] = []
        self.posts: list[bytes] = []
        self.post_status = 200
        self.webrtc = True
        self.event: dict[str, Any] = {}
        self.states: list[dict[str, Any]] = []
        self.view: Any = None
        self.cubo: dict[str, Any] = {
            "talks": [],
            "ready": 0.02,
            "refuse": "",
            "fail": "",
            "open": 0,
            "most": 0,
            "late": False,  # it is ready at the moment the button is let go
        }

    async def baby(self, ws: web.WebSocketResponse, m: dict[str, Any]) -> None:
        """The CuboAI integration's side of one talk, as its talk.py has it."""
        cubo, number = self.cubo, 7
        talk = {"asked": m, "sound": b"", "early": b"", "ended": False}
        cubo["talks"].append(talk)

        async def event(**fields: Any) -> None:
            await ws.send_json({"id": m["id"], "type": "event", "event": fields})

        if cubo["refuse"]:
            error = {"code": cubo["refuse"], "message": "no"}
            await ws.send_json({"id": 1, "type": "result", "success": False, "error": error})
            return
        cubo["open"] += 1
        cubo["most"] = max(cubo["most"], cubo["open"])
        await ws.send_json({"id": m["id"], "type": "result", "success": True, "result": None})
        await event(type="started", handler_id=number)
        ready = asyncio.get_running_loop().time() + cubo["ready"]
        live = False
        while True:
            left = None if live else max(0.0, ready - asyncio.get_running_loop().time())
            try:
                message = await ws.receive(timeout=left)
            except TimeoutError:
                live = True
                await event(type="live")
                if cubo["fail"]:
                    await event(type="error", code=cubo["fail"], message="no")
                    break
                continue
            if message.type is not web.WSMsgType.BINARY:
                break  # the program has gone
            assert message.data[0] == number
            if len(message.data) == 1:
                talk["ended"] = True
                if cubo["late"]:
                    await event(type="live")
                await asyncio.sleep(0.05)  # the camera's speaker is closed
                break
            talk["sound" if live else "early"] += message.data[1:]
        cubo["open"] -= 1
        if not ws.closed:
            await event(type="ended", reason="client_end")

    async def socket(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required"})
        assert await ws.receive_json() == {"type": "auth", "access_token": "token"}
        await ws.send_json({"type": "auth_ok"})
        async for message in ws:
            m = message.json()
            self.asked.append(m)
            if m["type"] == "cuboai/talk":
                await self.baby(ws, m)
                continue
            done = {"id": m["id"], "type": "result", "success": True, "result": None}
            if m["type"] == "camera/webrtc/get_client_config":
                servers = [{"urls": ["stun:stun.example:3478"]}]
                done["result"] = {"configuration": {"iceServers": servers}}
                done["success"] = self.webrtc
            await ws.send_json(done)
            if m["type"] == "camera/webrtc/offer":
                for event in [self.event] if self.event else self.events():
                    await ws.send_json({"id": m["id"], "type": "event", "event": event})
        return ws

    def events(self) -> list[dict[str, Any]]:
        theirs = {"candidate": "candidate:theirs", "sdpMLineIndex": 2}
        return [
            {"type": "session", "session_id": "s1"},
            {"type": "answer", "answer": self.answer},
            {"type": "candidate", "candidate": theirs},
        ]

    async def talk(self, request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer token"
        assert request.match_info["camera"] == "camera.door"
        self.posts.append(await request.read() if self.post_status == 200 else b"")
        return web.Response(status=self.post_status)

    def open(self, env: dict[str, str] | None = None, **ask: Any) -> None:
        ready = threading.Event()
        self.lines: Any = Lines()

        async def run() -> None:
            app = web.Application()
            app.router.add_get("/api/websocket", self.socket)
            app.router.add_post("/api/brilliant_kiosk/talk/{camera}", self.talk)
            runner = web.AppRunner(app, shutdown_timeout=0.1)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
            settings = {"HA_URL": f"http://127.0.0.1:{port}/lovelace", **(env or {})}
            self.view = self.cam.View(
                {"camera": "camera.door", "video": True, **ask},
                settings,
                "token",
                lambda state: self.states.append(dict(state)),
            )
            ready.set()
            await self.cam.serve(self.view, self.lines)
            await runner.cleanup()

        self.thread = threading.Thread(target=lambda: asyncio.run(run()), daemon=True)
        self.thread.start()
        assert ready.wait(8)

    def order(self, **what: Any) -> None:
        self.lines.put(json.dumps(what) + "\n")

    def is_(self, **state: Any) -> bool:
        now = self.states[-1] if self.states else {}
        return all(now.get(k) == v for k, v in state.items())

    def close(self) -> None:
        self.lines.put(None)
        self.thread.join(8)
        assert not self.thread.is_alive()


class Lines:
    """stdin: lines as they are written, until it is closed."""

    def __init__(self) -> None:
        import queue

        self.waiting: Any = queue.Queue()
        self.put = self.waiting.put

    def __iter__(self) -> Iterator[str]:
        return iter(self.waiting.get, None)


@pytest.fixture
def ha(cam: Any, monkeypatch: pytest.MonkeyPatch, socket_enabled: None) -> Iterator[Assistant]:
    Link.cam = cam
    monkeypatch.setattr(cam, "Connection", Link)
    made = Assistant(cam, ANSWER)
    yield made
    if made.view and made.thread.is_alive():
        made.close()


# ---------- the program: connecting ----------
def test_video_and_sound_come_through_home_assistant(ha: Assistant, alsa: Alsa) -> None:
    ha.open()
    until(lambda: ha.is_(state="live", port=40123, width=1600, height=1200, sound=True))
    until(lambda: any(m["type"] == "camera/webrtc/candidate" for m in ha.asked))
    until(lambda: Link.last.candidates == [(2, "candidate:theirs")])
    assert Link.last.servers == ("stun://stun.example:3478", [])
    assert Link.last.microphone is False  # not even offered: CAMERA_TALK is not set
    mine = next(m for m in ha.asked if m["type"] == "camera/webrtc/candidate")
    assert mine["session_id"] == "s1"
    assert mine["entity_id"] == "camera.door"
    for _ in range(3):
        Link.last.speaker(FRAME)
        assert alsa.open["speaker"] == 0  # off until somebody turns it on
        ha.order(sound=True)
        until(lambda: ha.is_(on=True))
        before = alsa.played
        until(lambda b=before: (Link.last.speaker(FRAME), alsa.played > b)[1])  # type: ignore[misc]
        ha.order(sound=False)
        until(lambda: ha.is_(on=False))
        until(lambda: (Link.last.speaker(FRAME), alsa.open["speaker"] == 0)[1])
    ha.close()
    assert Link.last.closed
    assert alsa.opened["microphone"] == 0


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"webrtc": False}, "unsupported"),
        ({"event": {"type": "error", "code": "x", "message": "no stream"}}, "lost"),
    ],
)
def test_a_camera_that_cannot_be_opened(ha: Assistant, change: dict[str, Any], error: str) -> None:
    for name, value in change.items():
        setattr(ha, name, value)
    ha.open(TALK_ON, two_way=True)
    until(lambda: ha.is_(state="failed", error=error, talk=False, port=0))


def test_a_camera_without_h264_still_has_sound(ha: Assistant) -> None:
    ha.answer = ANSWER.replace("H264", "H265")
    ha.open()
    until(lambda: ha.is_(state="live", error="no_h264", port=0, sound=True))


def test_a_lost_connection_stays_lost(ha: Assistant) -> None:
    ha.open(TALK_ON, two_way=True)
    until(lambda: ha.is_(state="live", talk=True, port=40123))
    Link.last.said(failed="gone")
    Link.last.said(port=40123, width=1, height=1)  # was still on its way
    until(lambda: ha.is_(state="failed", error="lost", port=0, sound=False, talk=False))
    time.sleep(0.05)
    assert ha.is_(state="failed")


# ---------- the program: talking ----------
@pytest.mark.parametrize("media", [False, True])
def test_the_microphone_is_open_only_while_the_button_is_held(
    ha: Assistant, alsa: Alsa, media: bool
) -> None:
    ha.open(TALK_ON, two_way=not media, speaker=media)
    until(lambda: ha.is_(state="live", talk=True, sound=True))
    assert Link.last.microphone is not media
    ha.order(sound=True)
    for press in range(1, 5):
        assert alsa.open["microphone"] == 0
        ha.order(talk=True, press=press)
        until(lambda: ha.is_(talking=True) and alsa.open["microphone"] == 1)
        until(lambda: alsa.open["speaker"] == 0)
        played = alsa.played
        for _ in range(5):
            Link.last.speaker(FRAME)
            time.sleep(0.004)
        assert alsa.played == played  # no echo
        ha.order(talk=False, press=press)
        until(lambda: ha.is_(talking=False) and alsa.open["microphone"] == 0)
    if media:
        until(lambda: len(ha.posts) == 4)
        assert all(post and not post.replace(FRAME, b"") for post in ha.posts)
        assert not Link.last.spoken
    else:
        assert Link.last.spoken.count(None) == 4
        assert Link.last.spoken.count(FRAME) == len(Link.last.spoken) - 4 > 4
        assert not ha.posts
    # The camera is heard again, after the room is silent.
    before = alsa.played
    until(lambda: (Link.last.speaker(FRAME), alsa.played > before)[1])


@pytest.mark.parametrize("media", [False, True])
def test_quick_presses_whose_requests_overtake_each_other(
    ha: Assistant, alsa: Alsa, media: bool
) -> None:
    """As it was seen with ten quick taps: +11 -11 -10 +10. Nobody holds the button afterwards."""
    alsa.close_secs = 0.02
    ha.open(TALK_ON, two_way=not media, speaker=media)
    until(lambda: ha.is_(state="live", talk=True))
    for first in range(1, 60, 4):
        a, b, c = first, first + 1, first + 2
        for press, on in ((a, True), (b, True), (a, False), (b, False), (c, False), (c, True)):
            ha.order(talk=on, press=press)
        ha.order(talk=True, press=b)
    time.sleep(0.2)
    until(lambda: ha.is_(talking=False) and alsa.open["microphone"] == 0)
    time.sleep(0.1)
    assert alsa.open["microphone"] == 0
    opened = alsa.opened["microphone"]
    # One that is still held while the last is being closed does talk.
    for held in (100, 200, 300):
        ha.order(talk=True, press=held)
        ha.order(talk=False, press=held)
        ha.order(talk=True, press=held + 1)
        until(lambda n=opened: alsa.opened["microphone"] == n + 2)  # type: ignore[misc]
        opened += 2
        until(lambda: ha.is_(talking=True))
        ha.order(talk=False, press=held)  # late: the older one's
        time.sleep(0.05)
        assert ha.is_(talking=True)
        ha.order(talk=False, press=held + 1)
        until(lambda: ha.is_(talking=False))
    assert alsa.most == 1
    if media:
        until(lambda: len(ha.posts) == opened)


def test_a_press_ends_by_itself_and_is_not_taken_up_again(
    ha: Assistant, alsa: Alsa, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ha.cam, "MAX_TALK", 0.05)
    ha.open(TALK_ON, two_way=True)
    until(lambda: ha.is_(state="live", talk=True))
    for press in (1, 2, 3):
        ha.order(talk=True, press=press)
        ha.order(talk=True, press=press)
        until(lambda p=press: alsa.opened["microphone"] == p and ha.is_(talking=False))  # type: ignore[misc]
        time.sleep(0.05)
        ha.order(talk=True, press=press)
    time.sleep(0.1)
    assert alsa.opened["microphone"] == 3
    assert alsa.open["microphone"] == 0


def test_closing_the_view_closes_the_microphone(cam: Any, alsa: Alsa, ha: Assistant) -> None:
    for turn in range(3):
        ha.states.clear()
        ha.open(TALK_ON, two_way=True)
        until(lambda: ha.is_(state="live", talk=True))
        ha.order(talk=True, press=1)
        until(lambda n=turn: alsa.opened["microphone"] == n + 1)  # type: ignore[misc]
        ha.close()
        until(lambda: alsa.open["microphone"] == 0)
        assert Link.last.closed


def test_a_camera_that_does_not_play_it_says_so_until_the_next_try(
    ha: Assistant, alsa: Alsa
) -> None:
    ha.open(TALK_ON, speaker=True)
    until(lambda: ha.is_(state="live", talk=True))
    for press in (1, 2, 3):
        ha.post_status = 502
        ha.order(talk=True, press=press * 2)
        until(lambda: ha.is_(error="talk", talking=False))
        assert alsa.open["microphone"] == 0
        ha.post_status = 200
        ha.order(talk=True, press=press * 2 + 1)
        until(lambda: ha.is_(error="", talking=True))
        ha.order(talk=False, press=press * 2 + 1)
        until(lambda: ha.is_(talking=False))


def test_a_baby_monitor_is_talked_to_once_it_is_ready(ha: Assistant, alsa: Alsa) -> None:
    ha.cubo["ready"] = 0.3
    ha.open(TALK_ON, cubo="device-1")
    until(lambda: ha.is_(state="live", talk=True, sound=True))
    assert Link.last.microphone is False
    for press in (1, 2, 3):
        ha.order(talk=True, press=press)
        until(lambda: ha.is_(opening=True, talking=False))
        assert alsa.open["microphone"] == 0  # what would be said now is not heard there
        until(lambda: ha.is_(opening=False, talking=True))
        until(lambda p=press: len(ha.cubo["talks"][p - 1]["sound"]) > 5 * len(FRAME))  # type: ignore[misc]
        ha.order(talk=False, press=press)
        until(lambda: ha.is_(talking=False) and alsa.open["microphone"] == 0)
        until(lambda: ha.cubo["open"] == 0)
    assert len(ha.cubo["talks"]) == alsa.opened["microphone"] == 3
    for talk in ha.cubo["talks"]:
        assert talk["ended"]
        assert not talk["sound"].replace(FRAME, b"")  # whole frames, nothing of ours in between
        asked = {k: talk["asked"][k] for k in ("device_id", "sample_rate", "max_secs")}
        assert asked == {"device_id": "device-1", "sample_rate": 16000, "max_secs": 100}
        assert "dry_run" not in talk["asked"]


def test_a_baby_monitor_that_takes_long_hears_silence_until_then(ha: Assistant, alsa: Alsa) -> None:
    """Its integration gives up after 6 seconds without a sound."""
    ha.cubo["ready"] = 2.5
    ha.open(TALK_ON, cubo="device-1")
    until(lambda: ha.is_(talk=True))
    ha.order(talk=True, press=1)
    until(lambda: ha.is_(talking=True))
    early = ha.cubo["talks"][0]["early"]
    assert len(early) >= 2 * len(FRAME)
    assert not early.strip(b"\0")


def test_letting_go_before_a_baby_monitor_is_ready_opens_no_microphone(
    ha: Assistant, alsa: Alsa
) -> None:
    ha.cubo["ready"] = 0.15
    ha.open(TALK_ON, cubo="device-1")
    until(lambda: ha.is_(talk=True))
    for press in range(1, 13, 2):
        ha.order(talk=True, press=press)
        until(lambda: ha.is_(opening=True))
        ha.order(talk=False, press=press)
        ha.order(talk=False, press=press + 1)  # a quick second tap, the wrong way round
        ha.order(talk=True, press=press + 1)
        until(lambda: ha.is_(opening=False))
    time.sleep(0.3)
    assert alsa.opened["microphone"] == 0
    assert all(talk["ended"] and not talk["sound"] for talk in ha.cubo["talks"])
    ha.cubo["late"] = True
    for press in (13, 15, 17):
        ha.order(talk=True, press=press)
        until(lambda: ha.is_(opening=True))
        ha.order(talk=False, press=press)
        until(lambda: ha.is_(opening=False))
    time.sleep(0.1)
    assert alsa.opened["microphone"] == 0
    ha.cubo["late"] = False
    # Pressed again while the last one is still ending: this one counts.
    for press in (21, 31, 41):
        opened = alsa.opened["microphone"]
        ha.order(talk=True, press=press)
        ha.order(talk=False, press=press)
        ha.order(talk=True, press=press + 1)
        until(lambda n=opened: alsa.opened["microphone"] == n + 1 and ha.is_(talking=True))  # type: ignore[misc]
        ha.order(talk=False, press=press + 1)
        until(lambda: ha.is_(talking=False, opening=False) and ha.cubo["open"] == 0)
    # The same while it is talked to.
    talks = len(ha.cubo["talks"])
    for press in (51, 61, 71):
        ha.order(talk=True, press=press)
        until(lambda: ha.is_(talking=True))
        ha.order(talk=False, press=press)
        ha.order(talk=True, press=press + 1)
        until(lambda n=talks: len(ha.cubo["talks"]) == n + 2 and ha.is_(talking=True))  # type: ignore[misc]
        ha.order(talk=False, press=press + 1)
        until(lambda: ha.is_(talking=False, opening=False) and ha.cubo["open"] == 0)
        talks += 2
    assert alsa.most == ha.cubo["most"] == 1
    assert not ha.is_(error="talk")


def test_a_press_waits_until_a_talk_that_broke_off_is_closed(ha: Assistant, alsa: Alsa) -> None:
    alsa.close_secs = 0.1
    ha.open(TALK_ON, cubo="device-1")
    until(lambda: ha.is_(talk=True))
    for press in (1, 11, 21):
        ha.cubo["fail"] = "camera_lost"
        ha.order(talk=True, press=press)
        until(lambda: ha.is_(error="talk"))
        ha.cubo["fail"] = ""
        ha.order(talk=False, press=press)
        ha.order(talk=True, press=press + 1)
        until(lambda p=press: ha.view.pressed == p + 1 and ha.is_(talking=True))  # type: ignore[misc]
        time.sleep(0.15)
        assert ha.is_(talking=True)
        assert alsa.open["microphone"] == 1
        ha.order(talk=False, press=press + 1)
        until(lambda: ha.is_(talking=False, opening=False) and ha.cubo["open"] == 0)
    assert alsa.most == ha.cubo["most"] == 1


@pytest.mark.parametrize(
    ("how", "code", "error"),
    [
        ("refuse", "speaker_busy", "busy"),  # it plays a lullaby
        ("refuse", "busy", "busy"),
        ("refuse", "unauthorized", "talk"),
        ("refuse", "unknown_command", "talk"),
        ("fail", "camera_lost", "talk"),
    ],
)
def test_a_baby_monitor_that_takes_no_talk(
    ha: Assistant, alsa: Alsa, how: str, code: str, error: str
) -> None:
    ha.open(TALK_ON, cubo="device-1")
    until(lambda: ha.is_(talk=True))
    for press in (1, 3, 5):
        ha.cubo[how] = code
        ha.order(talk=True, press=press)
        until(lambda: ha.is_(error=error, opening=False, talking=False))
        until(lambda: alsa.open["microphone"] == 0)
        ha.cubo[how], ha.cubo["open"] = "", 0
        ha.order(talk=False, press=press)
        ha.order(talk=True, press=press + 1)
        until(lambda: ha.is_(error="", talking=True))
        ha.order(talk=False, press=press + 1)
        until(lambda: ha.is_(talking=False))


def test_closing_the_view_ends_the_talk_to_a_baby_monitor(ha: Assistant, alsa: Alsa) -> None:
    for ready in (5, 0.01, 0.01):
        ha.cubo["ready"] = ready
        ha.states.clear()
        ha.open(TALK_ON, cubo="device-1")
        until(lambda: ha.is_(talk=True))
        ha.order(talk=True, press=1)
        until(lambda r=ready: ha.is_(opening=True) if r == 5 else ha.is_(talking=True))  # type: ignore[misc]
        until(lambda: ha.cubo["open"] == 1)
        ha.close()
        assert ha.cubo["open"] == 0
        until(lambda: alsa.open["microphone"] == 0)


def test_how_loud_the_camera_is(ha: Assistant) -> None:
    ha.open({"CAMERA_VOLUME": "25"})
    until(lambda: ha.is_(state="live", volume=25))
    for volume, shown in ((100, 100), (0, 0), (50, 50), (999, 100), (-5, 0)):
        ha.order(volume=volume)
        until(lambda s=shown: ha.is_(volume=s))  # type: ignore[misc]
    until(lambda: len(Link.last.gains) == 6)
    assert Link.last.gains == [0.25, 4, 0, 1, 4, 0]


@pytest.mark.parametrize(
    ("value", "volume"),
    [
        (None, 50),
        ("", 50),
        ("70", 70),
        ("70.6", 70),
        ("200", 100),
        ("-1", 0),
        ("x", 50),
        ("inf", 50),
        ("nan", 50),
    ],
)
def test_the_volume_setting(cam: Any, value: str | None, volume: int) -> None:
    assert cam.common.camera_volume({} if value is None else {"CAMERA_VOLUME": value}) == volume


@pytest.mark.parametrize(
    ("env", "ask", "may"),
    [
        ({}, {"two_way": True}, False),
        ({"CAMERA_TALK": "1"}, {"two_way": True}, True),
        ({"CAMERA_TALK": "1"}, {"speaker": True}, True),
        ({"CAMERA_TALK": "1"}, {"cubo": "device-1"}, True),
        ({}, {"cubo": "device-1"}, False),
        ({"CAMERA_TALK": "1", "ALLOW_MIC": "0"}, {"cubo": "device-1"}, False),
        ({"CAMERA_TALK": "1"}, {}, False),
        ({"CAMERA_TALK": "1", "CAMERA_TALK_CAMERAS": "camera.a, camera.door"}, {}, True),
        ({"CAMERA_TALK": "0", "CAMERA_TALK_CAMERAS": "camera.door"}, {}, False),
        ({"CAMERA_TALK": "1", "ALLOW_MIC": "0"}, {"two_way": True}, False),
        ({"CAMERA_TALK": "1", "ALLOW_MIC": "off"}, {"speaker": True}, False),
        ({"CAMERA_TALK": "1", "SECURITY_ACCESS": "view"}, {"two_way": True}, False),
        ({"CAMERA_TALK": "1", "SECURITY_ACCESS": "off"}, {"speaker": True}, False),
        ({"CAMERA_TALK": "1", "SECURITY_ACCESS": "contrl"}, {"two_way": True}, False),
        ({"CAMERA_TALK": "1", "SECURITY_ACCESS": "Control"}, {"two_way": True}, True),
    ],
)
def test_who_may_talk(
    ha: Assistant, alsa: Alsa, env: dict[str, str], ask: dict[str, bool], may: bool
) -> None:
    ha.open(env, **ask)
    until(lambda: ha.is_(state="live", port=40123))
    until(lambda: ha.is_(talk=may))
    ha.order(talk=True, press=1)
    if may:
        until(lambda: alsa.opened["microphone"] == 1)
    else:
        time.sleep(0.05)
        assert alsa.opened["microphone"] == 0
        assert Link.last.microphone is False


# ---------- the program: session descriptions ----------
def test_the_microphones_stream_is_announced_once(cam: Any) -> None:
    offer = (
        "v=0\r\nm=audio 9 X 111\r\na=recvonly\r\nm=audio 9 X 111\r\na=sendonly\r\n"
        "m=video 9 X 102\r\na=recvonly\r\n"
    )
    for _ in range(3):
        offer = cam.with_microphone(offer)
    first, second, third = offer.split("m=")[1:]
    assert "ssrc" not in first + third
    assert second.count(f"a=ssrc:{cam.SSRC} cname:") == 1


@pytest.mark.parametrize(
    ("answer", "video", "microphone"),
    [
        (ANSWER, True, ("PCMA", 8)),
        (ANSWER.replace("m=video 9", "m=video 0"), False, ("PCMA", 8)),
        (ANSWER.replace("a=recvonly", "a=inactive"), True, None),
        (ANSWER.replace("a=recvonly\r\n", "a=recvonly\r\na=rtpmap:8 G722/8000\r\n"), True, None),
        ("v=0\r\nm=audio 9 X 96 0\r\na=rtpmap:96 opus/48000/2\r\n", False, ("OPUS", 96)),
    ],
)
def test_what_an_answer_takes_up(cam: Any, answer: str, video: bool, microphone: Any) -> None:
    got = cam.answered(answer)
    assert got["video"] is video
    assert (got["microphone"] and got["microphone"][:2]) == microphone


def test_turn_servers_keep_their_login(cam: Any) -> None:
    servers = [
        {"urls": "stun:a:1"},
        {"urls": ["turn:b:2?transport=udp"], "username": "u:1", "credential": "p@/"},
        {"urls": ["turn:no-login:2"]},
    ]
    assert cam.ice_servers({"configuration": {"iceServers": servers}}) == (
        "stun://a:1",
        ["turn://u%3A1:p%40%2F@b:2?transport=udp"],
    )
    assert cam.ice_servers({}) == (None, [])


def test_the_address_of_a_stream_stays_out_of_the_log(
    ha: Assistant, capsys: pytest.CaptureFixture[str]
) -> None:
    ha.event = {"type": "error", "code": "c", "message": "dial rtsps://10.0.0.9:7441/SecRet?x: no"}
    ha.open()
    until(lambda: ha.is_(state="failed"))
    said = capsys.readouterr()
    assert "camera: c: dial rtsps://... no" in said.err
    assert "SecRet" not in said.err + said.out + json.dumps(ha.states)


# ---------- the bridge ----------
PROGRAM = """
import json, sys
ask = json.loads(sys.stdin.readline())
print(json.dumps({"state": "connecting", "ask": ask}), flush=True)
if ask["camera"] == "camera.dies":
    sys.exit(1)
for line in sys.stdin:
    print(json.dumps({"state": "live", "order": json.loads(line)}), flush=True)
if ask["camera"] == "camera.hangs":
    import time
    time.sleep(60)
"""


@pytest.fixture
def view(
    bridge: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Any]:
    made = bridge.CameraView()
    made.PROGRAM = str(tmp_path / "program.py")
    Path(made.PROGRAM).write_text(PROGRAM, encoding="utf-8")
    made.env = dict(TALK_ON)
    monkeypatch.setattr(bridge, "read_kiosk_env", lambda: made.env)
    yield made
    with made.cv:
        made._close()
    until(lambda: not any("_follow" in t.name or "_reap" in t.name for t in threading.enumerate()))


def states(view: Any, number: int, wanted: str) -> dict[str, Any]:
    """Follows a view like the screen does, until its state is ``wanted``."""
    seq = -1
    for _ in range(20):
        now: dict[str, Any] = view.wait(number, seq)
        if now.get("state") == wanted:
            return now
        seq = now["seq"]
    raise AssertionError(now)


def test_one_program_for_the_view_that_is_open(view: Any) -> None:
    procs = []
    for turn in range(1, 4):
        asked = {"camera": "camera.door", "video": True, "native": False, "two_way": True}
        asked |= {"speaker": False, "cubo": "device-1"}
        opened = view.order({"open": True, **asked})
        assert opened == {"ok": True, "id": turn}
        procs.append(view.proc)
        until(lambda: bool(view.state))
        assert states(view, turn, "connecting")["ask"] == asked
        assert view.order({"id": turn, "talk": True, "press": 1, "x": 2}) == {"ok": True}
        assert states(view, turn, "live")["order"] == {"talk": True, "press": 1}
        # Opened anew without closing: the old one ends, and its orders go nowhere.
        assert view.order({"id": turn - 1, "sound": True}) == {"ok": False}
    for proc in procs[:-1]:
        until(lambda p=proc: p.poll() is not None)  # type: ignore[misc]
    for _ in range(3):
        view.order({"id": 3, "open": False})
    until(lambda: procs[-1].poll() is not None)
    assert view.wait(3, 99)["state"] == "ended"


def test_the_volume_chosen_on_the_screen_is_kept(
    view: Any,
    bridge: types.ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved: list[Any] = []
    link = types.SimpleNamespace(set_own=lambda *what: saved.append(what))
    for turn, mqtt in ((1, None), (2, link), (3, link)):
        monkeypatch.setattr(bridge, "mqtt_link", mqtt)
        view.order({"open": True, "camera": "camera.door"})
        until(lambda: bool(view.state))
        if turn > 1:  # the next camera starts as loud as the last one was left
            assert states(view, turn, "live")["order"] == {"volume": 20 + turn - 1}
        view.order({"id": turn, "volume": 20 + turn})
        until(lambda t=turn: view.state.get("order") == {"volume": 20 + t})  # type: ignore[misc]
        view.order({"id": turn, "open": False})
    assert saved == [("camera_volume", 22), ("camera_volume", 23)]
    # From Home Assistant, also while a camera is open.
    monkeypatch.setattr(bridge, "camera_view", view)
    view.order({"open": True, "camera": "camera.door"})
    for volume in (1, 2, 3):
        bridge.settings_written({"CAMERA_VOLUME": str(volume)})
        until(lambda v=volume: view.state.get("order") == {"volume": v})  # type: ignore[misc]
    bridge.settings_written({"DAY_LEVEL": "3"})
    assert view.volume == 3


STILL = r"""
import pathlib, sys, time
log = pathlib.Path(__file__).with_name("stills.log")
with log.open("a") as f: f.write("+")
address = sys.stdin.readline()
time.sleep(0.1)
if "none" not in address:
    sys.stdout.buffer.write(b"\xff\xd8" + address.encode())
with log.open("a") as f: f.write("-")
"""


def test_pictures_for_the_tiles(
    bridge: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "still.py").write_text(STILL, encoding="utf-8")
    stills = bridge.CameraStills()
    monkeypatch.setattr(stills, "PROGRAM", str(tmp_path / "still.py"))

    def ask(name: str, address: str = "rtsp://u:p@h:1/x") -> dict[str, Any]:
        answer: dict[str, Any] = stills.take({"camera": f"camera.{name}", "address": address})
        return answer

    with ThreadPoolExecutor(6) as pool:  # every tile at once, and one camera on two of them
        got = list(pool.map(ask, ["a", "b", "c", "a", "b", "a"]))
    log = (tmp_path / "stills.log").read_text()
    assert sorted(log) == ["+"] * 3 + ["-"] * 3  # each once
    assert "+++" not in log  # and no more than two at a time
    assert all(g["ok"] and g["age"] == 0 for g in got)
    assert got[0] == got[3] == got[5]
    assert len({g["key"] for g in got}) == 3
    assert stills.picture(got[0]["key"]) == b"\xff\xd8rtsp://u:p@h:1/x"
    assert stills.picture("0" * 16) is None
    monkeypatch.setattr(stills, "FRESH_SECS", 0)
    key = got[0]["key"]
    for _ in range(3):
        new = ask("a")["key"]
        assert new != key
        assert stills.picture(key) is None  # only the newest is kept
        key = new
        assert ask("a", "rtsp://h/none")["key"] == key  # none came: the old one, with its age
        assert ask("d", "rtsp://h/none") == {"ok": False}
    for address in ("http://h/x", 'rtsp://h/x" ! filesink', "rtsp://h/ x", ""):
        with pytest.raises(ValueError, match="stream"):
            ask("a", address)
    monkeypatch.setattr(stills, "TIMEOUT", 0.01)
    assert ask("e") == {"ok": False}


def test_a_tiles_picture_over_http(
    bridge: types.ModuleType,  # noqa: F811
    socket_enabled: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stills = bridge.CameraStills()
    monkeypatch.setattr(stills, "_picture", lambda _address: b"\xff\xd8picture")
    monkeypatch.setattr(bridge, "camera_stills", stills)
    httpd = bridge.ThreadingHTTPServer(("127.0.0.1", 0), bridge.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(path: str, what: Any = None, kiosk: str = "1") -> tuple[int, str | None, bytes]:
        link = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
        body = None if what is None else json.dumps(what)
        link.request("POST" if body else "GET", path, body, {"X-Kiosk": kiosk} if body else {})
        r = link.getresponse()
        return r.status, r.getheader("Content-Type"), r.read()

    try:
        asked = {"camera": "camera.crib", "address": "rtsp://h:1/x"}
        for _ in range(3):
            status, _kind, body = call("/still", asked)
            assert status == 200
            key = json.loads(body)["key"]
            assert call(f"/still?{key}") == (200, "image/jpeg", b"\xff\xd8picture")
        assert call("/still", asked, kiosk="")[0] == 403
        assert call("/still", {"camera": "camera.crib"})[0] == 400
        assert call("/still?" + "0" * 16)[0] == 404
        assert call("/still?camera.crib")[0] == 404
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_closing_answers_the_request_that_is_held_open(view: Any) -> None:
    """Otherwise a few quick openings leave the screen without a free connection to the bridge."""
    for turn in range(1, 4):
        view.order({"open": True, "camera": "camera.door"})
        until(lambda: bool(view.state))
        seq = view.wait(turn, -1)["seq"]
        threading.Timer(0.05, view.order, ({"id": turn, "open": False},)).start()
        start = time.monotonic()
        assert view.wait(turn, seq)["state"] == "ended"
        assert time.monotonic() - start < 2


def test_nobody_looking_any_more_ends_it(view: Any, capsys: pytest.CaptureFixture[str]) -> None:
    view.UNSEEN_SECS, view.HOLD_SECS = 0.5, 0.1
    for turn in range(1, 4):
        view.order({"open": True, "camera": "camera.door"})
        proc = view.proc
        end = time.monotonic() + 0.8
        while time.monotonic() < end:  # longer than that, but it is being looked at
            view.wait(turn, view.seq)
        assert proc.poll() is None
        until(lambda p=proc: p.poll() is not None)  # type: ignore[misc]
    assert capsys.readouterr().out.count("nobody looks") == 3


def test_a_program_that_dies_or_hangs(view: Any, bridge: types.ModuleType) -> None:  # noqa: F811
    number = view.order({"open": True, "camera": "camera.dies"})["id"]
    assert states(view, number, "ended")
    number = view.order({"open": True, "camera": "camera.hangs"})["id"]
    proc = view.proc
    states(view, number, "connecting")
    view.order({"id": number, "open": False})
    until(lambda: proc.poll() is not None)  # killed after 3 s


def test_what_the_bridge_refuses(view: Any) -> None:
    for camera in ("camera.x; reboot", "light.x", None, "camera.X", "camera.x\n"):
        with pytest.raises(ValueError, match="not a camera"):
            view.order({"open": True, "camera": camera})
    assert view.proc is None
    number = view.order({"open": True, "camera": "camera.door"})["id"]
    until(lambda: bool(view.state))
    assert view.order({"ask": "camera.door"}) == {"talk": True, "two_way": False}
    view.env["CAMERA_TALK_CAMERAS"] = "camera.door"
    assert view.order({"ask": "camera.door"}) == {"talk": True, "two_way": True}
    for lock in ({"CAMERA_TALK": "0"}, {"ALLOW_MIC": "0"}, {"SECURITY_ACCESS": "view"}):
        view.env = {**TALK_ON, **lock}
        assert view.order({"id": number, "talk": True, "press": 1}) == {"ok": False}
        assert view.order({"id": number, "talk": False, "press": 1}) == {"ok": True}
        assert view.order({"ask": "camera.door"})["talk"] is False


# ---------- the screen ----------
def _link(steps: str) -> Any:
    """CameraLink.qml's functions, with the bridge and Home Assistant played by ``steps``."""
    code = _functions(
        "CameraLink.qml",
        *(
            "start",
            "stop",
            "open",
            "follow",
            "changed",
            "again",
            "ended",
            "order",
            "listen",
            "talk",
        ),
    )
    return _node(f"""
      var camera = "", video = false, webrtc = false, direct = false, twoWay = false, speaker = false,
          cubo = "", attributes = {{}}, mayTalk = false, opening = 0, view = 0, starting = false, st = {{}}, wantSound = false,
          held = false, press = 0, link = globalThis, posts = [], asks = [], polls = [];
      var timer = () => ({{ on: false, restart() {{ this.on = true }}, stop() {{ this.on = false }} }});
      var retry = timer(), soundWait = timer();
      var Ha = {{ get: () => ({{ attributes: attributes }}), send: (m, cb) => asks.push([m.type, cb]) }};
      function call(method, path, what, cb) {{
        if (method === "GET") polls.push([path, cb]); else posts.push([JSON.stringify(what), cb]); }}
      {re.sub(r"^    function (\w+)", r"globalThis.\1 = function", code, flags=re.M)}
      var caps = (types, two) => ({{ success: true,
        result: {{ frontend_stream_types: types, two_way_audio: two }} }});
      function known(types, two, mine, may) {{ asks[0][1](caps(types, two)); asks[1][1](mine);
        posts.shift()[1](may); asks = []; }}
      var out = [];
      {steps}
      console.log(JSON.stringify(out));""")


MAY = '{"talk": true, "two_way": false}'


def test_video_through_home_assistant_only_where_it_has_webrtc() -> None:
    out = _link(f"""
      for (var types of [["hls", "web_rtc"], ["web_rtc"], ["hls"], []]) {{
        start("camera.x", true); known(types, true, {{ success: false }}, {MAY});
        out.push([posts.map(p => JSON.parse(p[0])), direct]); posts = []; starting = false; stop();
      }}""")
    asked = {"open": True, "camera": "camera.x", "video": True, "two_way": True, "speaker": False}
    asked["cubo"] = ""
    assert out == [
        [[{**asked, "native": False}], False],
        [[{**asked, "native": True}], True],
        [[], False],
        [[], True],
    ]


def test_a_baby_monitor_is_found_where_its_integration_can_talk() -> None:
    out = _link(f"""
      for (var code of ["not_found", "unknown_command"]) {{
        attributes = {{ uid: "U", device_id: "device-1", rtsp_port: 8557 }};
        start("camera.x", false); out.push(asks[2][0]);
        asks[2][1]({{ success: false, error: {{ code: code }} }});
        known(["hls", "web_rtc"], false, {{}}, {MAY}); listen(true);
        out.push(JSON.parse(posts.pop()[0]).cubo); posts = []; starting = false; stop();
      }}
      // Nothing is opened before it has answered, and the next camera is not taken for it.
      start("camera.x", true); var last = asks[2][1]; known(["web_rtc"], false, {{}}, {MAY}); out.push(posts.length);
      last({{ success: false, error: {{ code: "not_found" }} }}); out.push(JSON.parse(posts.pop()[0]).cubo);
      posts = []; starting = false; stop();
      attributes = {{}}; start("camera.y", true); out.push(asks.length);
      known(["web_rtc"], false, {{}}, {MAY}); out.push(JSON.parse(posts.pop()[0]).cubo);""")
    assert out == ["cuboai/talk", "device-1", "cuboai/talk", "", 0, "device-1", 2, ""]


def test_an_answer_for_a_view_that_was_closed_opens_nothing() -> None:
    assert _link(f"""
      start("camera.x", true); var old = asks; asks = []; var first = posts.shift(); stop();
      old[0][1](caps(["web_rtc"], true)); old[1][1]({{ success: false }}); first[1]({MAY});
      out.push(posts.length, view);
      start("camera.x", true); known(["web_rtc"], true, {{}}, {MAY}); var late = posts.shift(); stop();
      late[1]({{ ok: true, id: 7 }});
      out.push(posts.map(p => p[0]), view);""") == [0, 0, ['{"id":7,"open":false}'], 0]


def test_a_press_before_the_camera_is_there_counts_while_it_is_held() -> None:
    out = _link(f"""
      for (var keep of [true, false, true]) {{
        start("camera.x", false); known(["hls", "web_rtc"], true, {{}}, {MAY});
        out.push(posts.length);
        talk(true); var opened = posts.shift(); if (!keep) talk(false);
        posts = []; opened[1]({{ ok: true, id: 5 }});
        polls.pop()[1]({{ seq: 1, state: "live", talk: true, talking: false }});
        out.push(posts.filter(p => p[0].includes('"talk":true')).length > 0, video, press); posts = [];
        starting = false; stop(); posts = [];
      }}""")
    assert out == [0, True, False, 1, 0, False, False, 2, 0, True, False, 3]


def test_a_lost_view_is_opened_again_but_not_while_talking() -> None:
    out = _link("""
      view = 3; video = true;
      changed({ state: "failed", error: "lost" }); out.push(retry.on); retry.on = false;
      held = true; changed({ state: "failed", error: "lost" }); out.push(retry.on); held = false;
      changed({ state: "failed", error: "unsupported" }); out.push(retry.on);
      follow(3, 1); polls.pop()[1]({ state: "ended" }); out.push(retry.on, view);
      view = 4; again(); out.push(posts.map(p => JSON.parse(p[0]).open), view);""")
    assert out == [True, False, False, True, 0, [False, True], 0]


def test_the_sound_follows_the_button_whatever_order_requests_arrive_in() -> None:
    out = _link("""
      view = 1;
      for (var [want, on] of [[true, false], [true, true], [false, true], [false, false]]) {
        wantSound = want; changed({ state: "live", sound: true, on: on });
        out.push(posts.map(p => JSON.parse(p[0]).sound)); posts = [];
      }""")
    assert out == [[True], [], [False], []]


@pytest.mark.parametrize(
    ("decoder", "width", "height", "scaled"),
    [
        ("imx", 1600, 1200, None),
        ("imx", 1080, 1080, "width=720,height=720"),
        ("imx", 1000, 562, "width=720,height=404"),
        ("imx", 638, 360, "width=624,height=352"),
        ("v4l2", 1080, 1080, "width=720,height=720"),
    ],
)
def test_the_player_gets_time_stamps_and_a_width_it_can_draw(
    decoder: str, width: int, height: int, scaled: str | None
) -> None:
    got = _node(f"""
      var decoder = "{decoder}", decoders = {{
        imx: ["imxvpudec_h264 ! ", "imxvpudec_h264 ! t ! c,width=720,height=720,format=BGRx ! "],
        v4l2: ["d ! c ! ", "d ! c,width=720,height=720 ! "] }};
      {_functions("Doorbell.qml", "linkPipeline")}
      console.log(JSON.stringify(linkPipeline("tcp://127.0.0.1:40123", {width}, {height})));""")
    start = "gst-pipeline: tcpclientsrc host=127.0.0.1 port=40123 do-timestamp=true ! h264parse ! "
    assert got.startswith(start)
    assert got.endswith("qtvideosink sync=false")
    assert (scaled in got) if scaled else ("width" not in got)
