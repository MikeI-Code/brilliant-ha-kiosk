"""The live view of the panel camera: the addresses, the panel's own controls, MQTT, set-up.

What a caller gets from ``/live.mjpg`` and ``/live.jpg`` on the clip server, who is turned away
and how, the three local routes of the panel's UI, the two MQTT entities, the ``--live-url``
command, the wiring in the service's start and stop, and the parts of the QML that the promises
rest on. When the camera may run is in ``test_kiosk_capture_live.py``, whose stand-ins are used
here.

A request is served by the real handler class over a socket pair, in a thread the test joins.
Sockets other than these are blocked by the Home Assistant test plug-in; the one test that
listens on 127.0.0.1 asks for them. Home Assistant is never involved: these are plain files and
threads.
"""
# ruff: noqa: F811  (the fixtures imported from the other file are named as parameters)

from __future__ import annotations

import ast
import contextlib
import datetime
import hmac
import json
import os
import re
import select
import socket
import stat
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.test_kiosk_capture_camera import capture
from tests.test_kiosk_capture_live import (
    FRAME,
    PICTURES,
    SECRET,
    LivePanel,
    Rig,
    camera,  # noqa: F401  (fixture)
    files,  # noqa: F401  (fixture)
    jpeg,
    notice,
    rig,  # noqa: F401  (fixture)
    said,  # noqa: F401  (fixture)
    threads_joined,
)

ROOT = Path(__file__).resolve().parent.parent
MAIN_QML = (ROOT / "native" / "main.qml").read_text(encoding="utf-8")
CAPTURE_QML = (ROOT / "native" / "CapturePage.qml").read_text(encoding="utf-8")
REAL_PIPE = capture.LivePipe

HA = "10.0.0.2"  # the one host in CAPTURE_ALLOW
STILL = capture._still_key(SECRET)
STREAM_URL = f"/live.mjpg?auth={SECRET}"
STILL_URL = f"/live.jpg?auth={STILL}"
CLIP = "A" * 32 + ".jpg"
LIVE_HEADER = {"X-Kiosk-Live": "1"}
BOUNDARY = b"\r\n--frame\r\n"
PART = re.compile(rb"Content-Type: image/jpeg\r\nContent-Length: (\d+)\r\n\r\n")


class Request:
    """One request to a handler class, over a socket pair."""

    def __init__(
        self,
        handler: Any,
        target: str,
        method: str = "GET",
        source: str = HA,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.client, self.server = socket.socketpair()
        self.client.settimeout(5)
        lines = [f"{method} {target} HTTP/1.1", "Host: panel"]
        lines += [f"{name}: {value}" for name, value in (headers or {}).items()]
        self.client.sendall("\r\n".join([*lines, "", ""]).encode("latin-1"))
        self.data = b""
        self.first = b""  # the first picture of a stream, once Web.viewer() has read it
        self.thread = threading.Thread(target=self._serve, args=(handler, source))
        self.thread.start()

    def _serve(self, handler: Any, source: str) -> None:
        try:
            handler(self.server, (source, 49152), SimpleNamespace())
        finally:
            self.server.close()

    def _more(self) -> bool:
        chunk = self.client.recv(65536)
        self.data += chunk
        return bool(chunk)

    def response(self) -> tuple[int, dict[str, str], bytes]:
        """The whole answer, read to the end of the connection."""
        while self._more():
            pass
        self.thread.join(5)
        assert not self.thread.is_alive()
        head, _, body = self.data.partition(b"\r\n\r\n")
        status, *lines = head.decode("latin-1").split("\r\n")
        headers = dict(line.split(": ", 1) for line in lines)
        return int(status.split()[1]), headers, body

    def head(self) -> tuple[int, dict[str, str]]:
        """Status and headers of a stream, up to its first boundary line."""
        while b"\r\n\r\n--frame\r\n" not in self.data:
            assert self._more(), self.data
        head, _, self.data = self.data.partition(b"\r\n\r\n--frame\r\n")
        status, *lines = head.decode("latin-1").split("\r\n")
        return int(status.split()[1]), dict(line.split(": ", 1) for line in lines)

    def part(self) -> bytes:
        """The next picture of a stream; it ends with the next boundary line."""
        while True:
            found = PART.match(self.data)
            if found and len(self.data) >= found.end() + int(found.group(1)) + len(BOUNDARY):
                break
            assert self._more(), self.data
        end = found.end() + int(found.group(1))
        picture, rest = self.data[found.end() : end], self.data[end:]
        assert rest.startswith(BOUNDARY)
        self.data = rest[len(BOUNDARY) :]
        return picture

    def nothing_waiting(self) -> bool:
        """Nothing was sent, and nothing arrives in the next moment either."""
        if self.data:
            return False
        if not select.select([self.client], [], [], 0.02)[0]:
            return True
        return not self.client.recv(1, socket.MSG_PEEK)

    def ended(self) -> bool:
        """The panel closed the connection and sent nothing more."""
        ended = not self.data and not self._more()
        self.thread.join(5)
        return ended and not self.thread.is_alive()

    def hang_up(self) -> None:
        self.client.close()
        self.thread.join(5)
        assert not self.thread.is_alive()


class Web:
    """The clip server's handler for one ``Live`` and the control server's for its recorder."""

    def __init__(self, rig: Rig, clip: Path) -> None:
        self.rig, self.live = rig, rig.live
        self.requests: list[Request] = []
        self.joins: list[Any] = []
        self.waiting: set[int | None] = set()  # the handler threads that wait for a frame
        clips = SimpleNamespace(
            get=lambda name: {"path": str(clip), "mime": "image/jpeg"} if name == CLIP else None
        )
        self.clip_handler = capture._clip_handler(clips, {HA}, rig.live)
        self.off_handler = capture._clip_handler(clips, {HA})  # CAPTURE_LIVE_VIEW unset
        self.control_handler = capture._control_handler(rig.rec)
        join = rig.live.join

        def counted(secret: str | None = None) -> Any:
            self.joins.append(join(secret))
            return self.joins[-1]

        rig.live.join = counted

    def get(self, target: str, **kwargs: Any) -> Request:
        self.requests.append(Request(kwargs.pop("handler", self.clip_handler), target, **kwargs))
        return self.requests[-1]

    def control(self, target: str, method: str = "GET", **kwargs: Any) -> Any:
        """A request of the panel's UI to the loopback server: (status, parsed JSON or text)."""
        request = self.get(
            target, handler=self.control_handler, method=method, source="127.0.0.1", **kwargs
        )
        status, headers, body = request.response()
        is_json = headers.get("Content-Type") == "application/json"
        return status, json.loads(body) if is_json else body.decode()

    def viewers(self, count: int) -> None:
        """Wait until this many viewers are connected."""
        deadline = time.monotonic() + 5
        while len(self.live.clients) != count:
            assert time.monotonic() < deadline, self.live.clients
            self.live.kick.wait(0.01)
            self.live.kick.clear()

    def viewer(self) -> Request:
        """A viewer who stays: connected, shown the first picture, and counted."""
        count = len(self.live.clients)
        request = self.get(STREAM_URL)
        assert request.head()[0] == 200
        request.first = request.part()
        self.viewers(count + 1)
        deadline = time.monotonic() + 5
        while request.thread.ident not in self.waiting:  # it has noted when it last sent a picture
            assert time.monotonic() < deadline
            time.sleep(0.001)
        return request

    def watching(self) -> Request:
        """A viewer and a camera that is on for them."""
        request = self.viewer()
        self.rig.tick()
        self.live.seen()
        self.rig.tick(1.0)
        self.live.seen()
        self.rig.tick(1.0)
        assert self.live.camera
        return request


@pytest.fixture
def web(rig: Rig, files: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Web]:
    Path(capture.LIVE_SECRET).write_text(SECRET + "\n")
    clip = files / "run" / CLIP
    clip.write_bytes(jpeg("a snapshot"))
    monkeypatch.setattr(capture, "LIVE_CONNECT_DELAY", 0.02)
    monkeypatch.setattr(capture, "_unsent", lambda sock: 0)
    before = set(threading.enumerate())
    made = Web(rig, clip)
    wait = rig.live.wait_frame

    def waited(gen: int, seen: int, timeout: float) -> Any:
        made.waiting.add(threading.get_ident())
        return wait(gen, seen, 0.01)

    rig.live.wait_frame = waited
    yield made
    for request in made.requests:
        request.client.close()
    threads_joined(before)


def _empty(answer: tuple[int, dict[str, str], bytes]) -> tuple[int, str | None, bytes]:
    status, headers, body = answer
    return status, headers.get("Content-Length"), body


# ---------- who is answered at all ----------
@pytest.mark.parametrize("target", [STREAM_URL, STILL_URL, "/live.mjpg", f"/clips/{CLIP}"])
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_a_host_that_is_not_allowed_gets_403_whatever_it_asks(
    web: Web, target: str, method: str
) -> None:
    answer = web.get(target, method=method, source="10.0.0.77").response()
    assert _empty(answer) == (403, "0", b"")
    assert web.joins == []
    assert web.rig.wakes == []


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "HEAD"])
def test_only_get_is_answered(web: Web, method: str) -> None:
    assert _empty(web.get(STREAM_URL, method=method).response()) == (405, "0", b"")
    assert web.joins == []


@pytest.mark.parametrize("target", [STREAM_URL, STILL_URL])
def test_with_live_view_off_the_addresses_do_not_exist(web: Web, target: str) -> None:
    """``CAPTURE_LIVE_VIEW`` unset: exactly the answer of any unknown path, secret or not."""
    off = web.get(target, handler=web.off_handler).response()
    unknown = web.get("/nothing-here", handler=web.off_handler).response()
    assert _empty(off) == _empty(unknown) == (404, "0", b"")
    assert set(off[1]) == set(unknown[1])


def test_a_clip_is_still_served_and_an_unknown_path_is_still_404(web: Web) -> None:
    for handler in (web.clip_handler, web.off_handler):
        status, headers, body = web.get(f"/clips/{CLIP}", handler=handler).response()
        assert (status, body) == (200, jpeg("a snapshot"))
        assert headers["Content-Type"] == "image/jpeg"
        assert headers["Cache-Control"] == "no-store"
        assert _empty(web.get("/clips/" + "B" * 32 + ".jpg", handler=handler).response())[0] == 404
        assert _empty(web.get("/", handler=handler).response()) == (404, "0", b"")
        assert web.get(f"/clips/{CLIP}", handler=handler, method="POST").response()[0] == 405
    (Path(capture.LIVE_NOTICE).parent / CLIP).unlink()
    assert web.get(f"/clips/{CLIP}").response()[0] == 404  # swept in the meantime


# ---------- the secret ----------
WRONG = [
    "/live.mjpg",
    "/live.mjpg?auth=",
    "/live.mjpg?auth=" + SECRET[:-1] + "A",  # the same length
    "/live.mjpg?auth=" + SECRET[:-1],
    "/live.mjpg?auth=" + SECRET + "A",
    f"/live.mjpg?auth={SECRET}&auth={SECRET}",  # repeated
    "/live.mjpg?auth=%C3%A9" + SECRET[1:],  # not ASCII
    "/live.mjpg?auth=\xe9" + SECRET[1:],
    f"/live.mjpg?auth={STILL}",  # the still key does not open the camera
    f"/live.jpg?auth={SECRET}",  # and the stream secret is not sent for stills
]


@pytest.mark.parametrize("target", WRONG)
def test_a_wrong_missing_or_repeated_secret_is_answered_like_live_view_switched_off(
    web: Web, target: str
) -> None:
    """Never 401: that makes Home Assistant's form try digest authentication."""
    wrong = web.get(target).response()
    off = web.get(target, handler=web.off_handler).response()
    assert _empty(wrong) == _empty(off) == (404, "0", b"")
    assert set(wrong[1]) == set(off[1])
    assert web.joins == []
    assert web.rig.wakes == []
    assert not web.live.session


@pytest.mark.parametrize(
    "target",
    [
        f"/live.mjpg/{SECRET}",
        f"/live.mjpg;auth={SECRET}",
        f"/live.mjpg%3Fauth={SECRET}",
        f"/Live.mjpg?auth={SECRET}",
        f"/live.mjpg/?auth={SECRET}",
    ],
)
def test_the_secret_counts_only_in_the_query_of_the_exact_path(web: Web, target: str) -> None:
    assert _empty(web.get(target).response()) == (404, "0", b"")
    assert web.joins == []


@pytest.mark.parametrize(
    ("stored", "given"),
    [
        (None, ""),
        (None, SECRET),
        ("", ""),
        ("short", "short"),
        ("has space " * 5, "has+space+" * 5),
    ],
)
def test_without_a_stored_secret_nothing_opens_either_address(
    web: Web, stored: str | None, given: str
) -> None:
    """An empty or damaged secret file must not make the empty secret the right one."""
    if stored is None:
        os.unlink(capture.LIVE_SECRET)
    else:
        Path(capture.LIVE_SECRET).write_text(stored)
    still = capture._still_key(given)
    for target in (
        f"/live.mjpg?auth={given}",
        f"/live.jpg?auth={given}",
        f"/live.jpg?auth={still}",
    ):
        assert _empty(web.get(target).response()) == (404, "0", b"")
    assert web.joins == []


def test_the_secret_is_compared_in_constant_time(web: Web, monkeypatch: pytest.MonkeyPatch) -> None:
    compared: list[tuple[bytes, bytes]] = []

    def compare(given: bytes, want: bytes) -> bool:
        compared.append((given, want))
        return False  # and its answer alone decides

    monkeypatch.setattr(capture, "hmac", SimpleNamespace(compare_digest=compare, new=hmac.new))
    assert web.get(STREAM_URL).response()[0] == 404
    assert web.get(STILL_URL).response()[0] == 404
    assert web.get("/live.mjpg?auth=guess").response()[0] == 404
    assert compared == [
        (SECRET.encode(), SECRET.encode()),
        (STILL.encode(), STILL.encode()),
        (b"guess", SECRET.encode()),
    ]


def test_a_new_secret_is_in_force_at_the_next_request(web: Web) -> None:
    assert web.get(STILL_URL).response()[0] == 200
    new = capture._new_secret()
    assert web.get(STILL_URL).response()[0] == 404
    assert web.get(STREAM_URL).response()[0] == 404
    assert web.get(f"/live.jpg?auth={capture._still_key(new)}").response()[0] == 200


def test_a_new_secret_ends_a_stream_that_was_opened_with_the_old_one(web: Web) -> None:
    """The secret is checked at the request only, so the manager ends what runs on an old one."""
    viewer = web.watching()
    assert web.live.key == SECRET  # the one this request was checked against
    web.rig.frame(jpeg("room"))
    assert viewer.part() == jpeg("room")
    new = capture._new_secret()
    web.rig.tick(0.25)
    assert [viewer.part(), viewer.part()] == [PICTURES["ended"]] * 2
    assert viewer.ended()
    assert not web.live.camera
    assert web.get(STREAM_URL).response()[0] == 404
    again = web.get(f"/live.mjpg?auth={new}")
    assert again.head()[0] == 200


# ---------- a panel that cannot do it ----------
@pytest.mark.parametrize("target", [STREAM_URL, STILL_URL])
def test_a_panel_that_cannot_do_it_answers_501(web: Web, target: str) -> None:
    """An i.MX6 panel or the web UI, asked with a secret that an earlier set-up left behind."""
    web.live.support = "no"
    status, headers, body = web.get(target).response()
    assert (status, body) == (501, b"live view is not supported on this panel\n")
    assert headers["Content-Type"] == "text/plain"
    assert web.joins == []
    assert _empty(web.get("/live.mjpg?auth=wrong").response()) == (404, "0", b"")


def test_a_panel_that_is_not_yet_sure_asks_the_caller_to_try_again(web: Web) -> None:
    """200 with a picture: Home Assistant's form must not fail for a camera that is only slow."""
    web.live.support = "unknown"
    status, _headers, body = web.get(STILL_URL).response()
    assert (status, body) == (200, PICTURES["wait"])
    stream = web.get(STREAM_URL)
    assert stream.head()[0] == 200
    assert [stream.part(), stream.part()] == [PICTURES["wait"]] * 2
    assert stream.ended()
    assert web.live.recheck is True  # and the manager looks again now
    assert web.joins == []


# ---------- the still address ----------
def test_the_still_address_shows_the_state_and_never_the_camera(web: Web) -> None:
    def still() -> bytes:
        status, headers, body = web.get(STILL_URL).response()
        assert status == 200
        assert headers["Content-Type"] == "image/jpeg"
        assert headers["Content-Length"] == str(len(body))
        assert headers["Cache-Control"] == "no-store"
        return body

    live = web.live
    assert still() == PICTURES["idle"]
    viewer = web.watching()
    web.rig.frame(jpeg("THE ROOM"))
    assert viewer.part() == jpeg("THE ROOM")
    assert still() == PICTURES["live"]  # a viewing is on: still a status picture
    live.block()
    web.rig.tick()
    assert still() == PICTURES["blocked"]
    live.allow("panel")
    live.deny()
    assert still() == PICTURES["off"]
    live.reason = "time_limit"
    assert still() == PICTURES["limit"]
    live.pictures = {}
    assert still() == capture._BLANK_JPEG  # before the pictures are made
    assert len(web.joins) == 1  # the viewer; no still ever joined
    assert len(web.rig.pipes) == 1


def test_with_camera_stills_on_the_still_address_shows_the_room_until_it_is_blocked(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capture, "LIVE_STILL_WAIT", 0)  # nobody takes one here
    live = web.live
    live.still_secs, live.still_at = 60, web.rig.clock.now
    live.still_jpeg = jpeg("THE ROOM")
    assert web.get(STILL_URL).response()[2] == jpeg("THE ROOM")
    live.block()
    web.rig.tick()
    assert web.get(STILL_URL).response()[2] == PICTURES["blocked"]
    assert web.joins == []


def test_fetching_stills_for_an_hour_starts_nothing(web: Web) -> None:
    """A dashboard card asks every ten seconds."""
    for _ in range(360):
        web.rig.tick(10.0)
        assert web.get(STILL_URL).response()[2] == PICTURES["idle"]
    assert web.joins == []
    assert web.rig.pipes == []
    assert web.rig.wakes == []
    assert not web.live.session


# ---------- the stream ----------
def test_an_accepted_viewer_gets_the_notice_picture_then_frames_then_the_reason(web: Web) -> None:
    viewer = web.get(STREAM_URL)
    status, headers = viewer.head()
    assert status == 200
    assert headers["Content-Type"] == "multipart/x-mixed-replace; boundary=frame"
    assert headers["Cache-Control"] == "no-store"
    assert headers["Pragma"] == "no-cache"
    assert headers["Connection"] == "close"
    assert "Content-Length" not in headers
    assert viewer.part() == PICTURES["starting"]
    web.viewers(1)
    web.rig.tick()
    web.live.seen()
    web.rig.tick(2.0)
    assert web.live.camera
    for n in range(3):
        web.rig.frame(jpeg(f"room {n}"))
        assert viewer.part() == jpeg(f"room {n}")
    web.live.block()
    web.rig.tick()
    assert [viewer.part(), viewer.part()] == [PICTURES["blocked"]] * 2  # twice: a browser paints
    assert viewer.ended()  # a picture when the next one begins
    assert web.live.clients == {}


@pytest.mark.parametrize(
    ("refusal", "picture"),
    [
        ("off", "off"),
        ("limit", "limit"),
        ("blocked", "blocked"),
        ("stopping", "ended"),
        ("stuck", "busy"),
    ],
)
def test_a_viewer_who_is_refused_gets_200_and_a_picture_that_says_why(
    web: Web, refusal: str, picture: str
) -> None:
    """Home Assistant's relay passes no status code on: a 503 would show as a broken image."""
    live = web.live
    if refusal == "off":
        live.deny()
    elif refusal == "limit":
        live.allowed, live.reason = False, "time_limit"
    elif refusal == "blocked":
        live.block()
    elif refusal == "stopping":
        live.closing = True
    else:
        live.stuck = SimpleNamespace(cam={}, kill_source=lambda: None)
    viewer = web.get(STREAM_URL)
    status, headers = viewer.head()
    assert status == 200
    assert headers["Content-Type"] == "multipart/x-mixed-replace; boundary=frame"
    assert [viewer.part(), viewer.part()] == [PICTURES[picture]] * 2
    assert viewer.ended()
    assert web.joins == []
    assert web.rig.pipes == []
    assert web.rig.wakes == []
    assert not live.session


def test_a_connection_that_leaves_within_the_first_second_starts_nothing(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Home Assistant's set-up check takes the headers and goes: no viewer, no wake, no camera."""
    monkeypatch.setattr(capture, "LIVE_CONNECT_DELAY", 30.0)
    check = web.get(STREAM_URL)
    assert check.head()[0] == 200
    assert check.part() == PICTURES["starting"]
    assert check.nothing_waiting()
    check.hang_up()
    web.live.seen()
    web.rig.tick(5.0)
    assert web.joins == []
    assert not web.live.session
    assert web.rig.wakes == []
    assert web.rig.pipes == []
    assert notice() == "idle"


def test_a_still_taken_from_the_stream_address_during_a_viewing_is_a_status_picture(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry without a still address makes Home Assistant cut the first JPEG out of the stream
    for thumbnails, ``camera.snapshot`` and notifications. It must never be the room, and such a
    fetch must not count as a viewer that keeps the camera on."""
    viewer = web.watching()
    web.rig.frame(jpeg("THE ROOM"))
    assert viewer.part() == jpeg("THE ROOM")
    monkeypatch.setattr(capture, "LIVE_CONNECT_DELAY", 30.0)
    fetch = web.get(STREAM_URL)
    assert fetch.head()[0] == 200
    assert fetch.part() == PICTURES["live"]
    assert fetch.nothing_waiting()  # the frame in the slot is not sent after it
    fetch.hang_up()
    assert len(web.joins) == 1
    assert len(web.live.clients) == 1


def test_a_second_viewer_waits_its_second_too_and_then_shares_the_frames(web: Web) -> None:
    first = web.watching()
    web.rig.frame(jpeg("room 1"))
    assert first.part() == jpeg("room 1")
    second = web.viewer()
    assert second.first == PICTURES["live"]
    assert second.part() == jpeg("room 1")  # the newest frame, once it counts as a viewer
    web.rig.frame(jpeg("room 2"))
    assert first.part() == second.part() == jpeg("room 2")
    assert len(web.rig.pipes) == 1


def test_no_log_line_names_a_viewer_or_a_secret(web: Web, said: list[str]) -> None:
    viewer = web.watching()
    web.get(STILL_URL).response()
    web.get(f"/live.mjpg?auth={SECRET[:-1]}A").response()
    web.get(STREAM_URL, source="10.0.0.77").response()
    web.live.block()
    web.rig.tick()
    assert [viewer.part(), viewer.part()] == [PICTURES["blocked"]] * 2
    web.get(STREAM_URL).response()
    text = "\n".join(said)
    assert "a viewer joined (1 connected)" in text
    assert "a viewer was refused (blocked)" in text
    for name in (SECRET, SECRET[:-1], STILL, "auth", HA, "10.0.0.77"):
        assert name not in text


def test_a_viewer_who_hangs_up_is_noticed_and_no_longer_counted(web: Web) -> None:
    viewer = web.watching()
    viewer.hang_up()
    assert web.live.clients == {}
    assert web.live.gone_at == web.rig.clock.now


def test_a_fifth_viewer_waits_a_moment_for_a_place_and_is_then_told_busy(web: Web) -> None:
    for _ in range(4):
        web.rig.viewer()
    fifth = web.get(STREAM_URL)
    assert fifth.head()[0] == 200
    assert [fifth.part(), fifth.part(), fifth.part()] == [
        PICTURES["starting"],
        PICTURES["busy"],
        PICTURES["busy"],
    ]
    assert fifth.ended()
    assert len(web.joins[4:]) >= 2  # asked again while it waited
    assert all(answer == (None, None, "full") for answer in web.joins[4:])
    assert len(web.live.clients) == 4


def test_a_viewer_who_reconnects_gets_the_place_its_old_connection_frees(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At Home Assistant's five-minute token change the new connection can come first."""
    old = [web.rig.viewer() for _ in range(4)]
    monkeypatch.setattr(capture, "LIVE_CONNECT_DELAY", 0.1)
    join = web.live.join

    def joined(secret: str | None = None) -> Any:
        answer = join(secret)
        if answer[2] == "full":
            web.live.leave(old[0])  # the old connection goes while the new one waits
        return answer

    web.live.join = joined
    new = web.get(STREAM_URL)
    assert new.head()[0] == 200
    assert new.part() == PICTURES["starting"]
    deadline = time.monotonic() + 5
    while len(web.joins) < 6:
        assert time.monotonic() < deadline
        web.live.kick.wait(0.01)
    assert [answer[2] for answer in web.joins[4:]] == ["full", None]
    assert len(web.live.clients) == 4


def test_a_viewer_who_gives_up_while_waiting_for_a_place_is_gone(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    for _ in range(4):
        web.rig.viewer()
    monkeypatch.setattr(capture, "LIVE_CONNECT_DELAY", 0.1)
    join = web.live.join
    waiting = web.get(STREAM_URL)

    def joined(secret: str | None = None) -> Any:
        waiting.client.close()
        return join(secret)

    web.live.join = joined
    waiting.thread.join(5)
    assert not waiting.thread.is_alive()
    assert [answer[2] for answer in web.joins[4:]] == ["full"]
    assert len(web.live.clients) == 4


def test_a_slow_viewer_skips_frames_and_delays_nobody(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked of the kernel (bytes not yet sent), which a Mac cannot say: the answer is given here."""
    fast = web.watching()
    slow = web.viewer()
    monkeypatch.setattr(capture, "_unsent", lambda sock: 4096 if sock is slow.server else 0)
    for n in range(5):
        web.rig.clock.step(0.1)
        web.rig.frame(jpeg(f"room {n}"))
        assert fast.part() == jpeg(f"room {n}")
    assert slow.nothing_waiting()
    monkeypatch.setattr(capture, "_unsent", lambda sock: 0)
    web.rig.frame(jpeg("room 5"))
    assert fast.part() == slow.part() == jpeg("room 5")  # caught up: the newest only
    assert slow.nothing_waiting()


def test_a_viewer_to_whom_nothing_got_through_for_five_seconds_is_dropped(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    viewer = web.watching()
    monkeypatch.setattr(capture, "_unsent", lambda sock: 4096)
    web.rig.clock.step(5.0)
    web.rig.frame(jpeg("room 1"))
    web.rig.clock.step(0.1)
    web.rig.frame(jpeg("room 2"))
    assert viewer.ended()
    assert web.live.clients == {}


def test_a_viewer_who_stops_reading_is_dropped_in_the_middle_of_a_picture(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kernel takes no more and says no error: without a limit the thread would wait for
    ever, and the camera with it."""
    with monkeypatch.context() as limit:
        limit.setattr(capture, "LIVE_STALL", 0.1)  # read when it connects
        web.viewer()
    for _ in range(3):
        web.live.seen()
        web.rig.tick(1.0)
    assert web.live.camera
    web.rig.frame(jpeg("room") * 1_000_000)  # more than any buffer in between holds
    web.viewers(0)


def test_a_viewer_who_hangs_up_while_its_frames_are_skipped_is_noticed(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing is written to it, so no write can fail: the socket itself is asked."""
    viewer = web.watching()
    monkeypatch.setattr(capture, "_unsent", lambda sock: 4096)
    web.rig.frame(jpeg("room 1"))
    viewer.hang_up()
    assert web.live.clients == {}


def test_a_new_picture_wakes_the_viewer_that_waits_for_it(rig: Rig) -> None:
    """The viewers wait up to a second at a time: without the wake-up, one picture a second."""
    rig.watch()
    live, got = rig.live, []
    gen, seen = live.gen, live.seq
    waiting = threading.Thread(target=lambda: got.append(live.wait_frame(gen, seen, 5.0)))
    started = time.monotonic()
    waiting.start()
    while not live.cond._waiters:
        time.sleep(0.001)
    rig.frame(jpeg("room"))
    waiting.join(6)
    assert time.monotonic() - started < 3
    assert got == [(False, None, seen + 1, jpeg("room"))]


def test_the_last_picture_is_sent_again_when_no_new_one_comes(web: Web) -> None:
    """Home Assistant gives a stream up after ten seconds of silence."""
    viewer = web.viewer()
    assert viewer.nothing_waiting()
    web.rig.clock.step(4.0)
    assert viewer.part() == PICTURES["starting"]
    web.rig.tick()
    web.live.seen()
    web.rig.tick(2.0)
    web.rig.frame(jpeg("room"))
    assert viewer.part() == jpeg("room")
    assert viewer.nothing_waiting()
    web.rig.clock.step(4.0)
    assert viewer.part() == jpeg("room")


@pytest.mark.parametrize(
    ("ending", "picture"),
    [
        ("limit", "limit"),
        ("switch", "off"),
        ("dark screen", "notice"),
        ("ui gone", "notice"),
        ("camera died", "ended"),
        ("shutdown", "ended"),
    ],
)
def test_a_viewing_ends_with_the_picture_for_its_reason_never_a_frozen_room(
    web: Web, ending: str, picture: str
) -> None:
    viewer = web.watching()
    web.rig.frame(jpeg("THE ROOM"))
    assert viewer.part() == jpeg("THE ROOM")
    if ending == "limit":
        web.rig.run(60)
    elif ending == "switch":
        web.live.deny()
        web.rig.tick()
    elif ending == "dark screen":
        web.rig.dark = "screen"
        web.rig.tick(0.25)
    elif ending == "ui gone":
        web.rig.tick(3.25)
    elif ending == "camera died":
        web.rig.pipe.is_alive = False
        web.rig.tick(0.25)
    else:
        web.live.shutdown()
    last: list[bytes] = []
    while not viewer.nothing_waiting() or not last or last[-1] != PICTURES[picture]:
        last.append(viewer.part())
    assert last[-2:] == [PICTURES[picture]] * 2
    assert viewer.ended()
    assert not web.live.camera


@pytest.mark.parametrize(
    ("why", "picture"), [("screen", "screen"), ("dim", "dim"), ("", "unconfirmed")]
)
def test_a_viewing_that_never_started_tells_its_viewer_why(
    web: Web, why: str, picture: str
) -> None:
    web.rig.dark = why
    viewer = web.viewer()
    web.rig.tick()
    for _ in range(12):
        web.rig.tick(1.0)
    seen = [viewer.part(), viewer.part()]
    while seen[-2:] != [PICTURES[picture]] * 2:
        seen.append(viewer.part())
    assert set(seen) <= {PICTURES["starting"], PICTURES[picture]}  # the notice again, to keep alive
    assert viewer.ended()
    assert web.rig.pipes == []


def test_a_viewer_whose_connection_breaks_in_a_send_is_removed(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    viewer = web.watching()
    part = capture._part

    def broken(picture: bytes) -> bytes:
        if picture == jpeg("room 2"):
            raise TimeoutError("timed out")  # a send that took longer than five seconds
        return part(picture)

    monkeypatch.setattr(capture, "_part", broken)
    web.rig.frame(jpeg("room 1"))
    assert viewer.part() == jpeg("room 1")
    web.rig.frame(jpeg("room 2"))
    assert viewer.ended()
    assert web.live.clients == {}


def test_a_caller_who_went_away_before_the_answer_breaks_nothing(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    def gone(handler: Any, data: bytes) -> None:
        raise BrokenPipeError("Broken pipe")

    monkeypatch.setattr(capture, "_jpeg", gone)
    request = web.get(STILL_URL)
    assert request.ended()  # no answer, and no error either


def test_one_part_of_the_stream_ends_with_the_next_boundary_line() -> None:
    assert capture._part(b"JPEG") == (
        b"Content-Type: image/jpeg\r\nContent-Length: 4\r\n\r\nJPEG\r\n--frame\r\n"
    )


# ---------- the two questions asked of the socket ----------
@pytest.fixture
def pair() -> Iterator[tuple[socket.socket, socket.socket, Any]]:
    import select

    ours, theirs = socket.socketpair()
    gone = select.poll()
    gone.register(ours, capture._HANGUP | select.POLLIN)
    yield ours, theirs, gone
    ours.close()
    theirs.close()


def test_a_viewer_that_is_still_there_has_not_left(pair: tuple[Any, Any, Any]) -> None:
    ours, _theirs, gone = pair
    assert capture._left(gone, ours, 0) is False
    assert capture._left(gone, ours, 0.02) is False


def test_a_viewer_that_closed_its_end_has_left(pair: tuple[Any, Any, Any]) -> None:
    ours, theirs, gone = pair
    theirs.close()
    assert capture._left(gone, ours, 0) is True
    assert capture._left(gone, ours, 30) is True  # at once, not after the wait


def test_what_a_viewer_still_sends_is_thrown_away_and_does_not_shorten_the_wait(
    pair: tuple[Any, Any, Any],
) -> None:
    ours, theirs, gone = pair
    theirs.sendall(b"GET /again HTTP/1.1\r\n\r\n")
    started = time.monotonic()
    assert capture._left(gone, ours, 0.03) is False
    assert time.monotonic() - started >= 0.025  # the wait is counted in whole milliseconds
    theirs.sendall(b"x")
    assert capture._left(gone, ours, 0) is False
    theirs.sendall(b"last words")
    theirs.close()
    assert capture._left(gone, ours, 1) is True


def test_a_socket_in_error_counts_as_left() -> None:
    sock = SimpleNamespace(recv=lambda n, flags: (_ for _ in ()).throw(ConnectionResetError()))
    import select

    assert capture._left(SimpleNamespace(poll=lambda ms: [(7, select.POLLIN)]), sock, 0) is True
    assert capture._left(SimpleNamespace(poll=lambda ms: [(7, select.POLLERR)]), sock, 0) is True
    closed = SimpleNamespace(recv=lambda n, flags: b"")  # readable and empty: the end of the file
    assert capture._left(SimpleNamespace(poll=lambda ms: [(7, select.POLLIN)]), closed, 0) is True
    quiet = SimpleNamespace(recv=lambda n, flags: (_ for _ in ()).throw(BlockingIOError()))
    assert capture._left(SimpleNamespace(poll=lambda ms: [(7, select.POLLIN)]), quiet, 0) is False


def test_unsent_bytes_are_asked_of_the_kernel_and_zero_where_it_cannot_say(
    pair: tuple[Any, Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import struct

    ours, _theirs, _gone = pair
    asked: list[tuple[int, int]] = []

    def ioctl(fd: int, request: int, buffer: bytes) -> bytes:
        asked.append((fd, request))
        return struct.pack("i", 1234)

    monkeypatch.setattr(capture.fcntl, "ioctl", ioctl)
    assert capture._unsent(ours) == 1234
    assert asked == [(ours.fileno(), 0x894B)]  # SIOCOUTQNSD

    def refused(fd: int, request: int, buffer: bytes) -> bytes:
        raise OSError(25, "Inappropriate ioctl for device")

    monkeypatch.setattr(capture.fcntl, "ioctl", refused)
    assert capture._unsent(ours) == 0


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux answers this question")
@pytest.mark.usefixtures("socket_enabled")
def test_the_kernel_counts_the_bytes_a_real_viewer_has_not_taken() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        viewer = socket.create_connection(server.getsockname())
        ours, _ = server.accept()
    with viewer, ours:
        assert capture._unsent(ours) == 0
        ours.setblocking(False)
        sent = 0
        with contextlib.suppress(BlockingIOError):
            while True:
                sent += ours.send(bytes(65536))
        assert capture._unsent(ours) > 0
        while sent:
            sent -= len(viewer.recv(65536))
            with contextlib.suppress(BlockingIOError):
                sent += ours.send(b"")
        assert capture._unsent(ours) == 0


# ---------- the panel's own routes (loopback) ----------
@pytest.mark.parametrize("route", ["/live/seen", "/live/block", "/live/allow"])
def test_the_panels_live_routes_need_the_header_a_web_page_cannot_send(
    web: Web, route: str
) -> None:
    for headers in ({}, {"X-Kiosk-Live": "0"}, {"X-Kiosk-Preview": "1"}):
        assert web.control(route, "POST", headers=headers)[0] == 404
    assert web.control(route, headers=LIVE_HEADER)[0] == 404  # and POST
    assert web.live.ui_seen == float("-inf")
    assert web.live.allowed is True
    assert not Path(capture.LIVE_STATE).exists()


def test_the_ui_confirms_its_notice_blocks_and_allows_through_them(web: Web) -> None:
    viewer = web.viewer()
    web.rig.tick()
    assert web.control("/live/seen", "POST", headers=LIVE_HEADER) == (200, {})
    assert web.live.confirmed_at == web.rig.clock.now
    web.rig.clock.step(2.0)
    assert web.control("/live/seen", "POST", headers=LIVE_HEADER) == (200, {})
    web.rig.tick()
    assert web.live.camera
    status, body = web.control("/live/block", "POST", headers=LIVE_HEADER)
    assert status == 200
    assert body["live"]["allowed"] is False
    assert web.rig.pipe.calls == [
        "start",
        "stop asked",
    ]  # the camera is released by the request itself
    web.rig.tick()
    assert [viewer.part(), viewer.part()] == [PICTURES["blocked"]] * 2
    assert web.control("/status")[1]["live"]["state"] == "blocked"
    status, body = web.control("/live/allow", "POST", headers=LIVE_HEADER)
    assert (status, body["live"]["state"], body["live"]["allowed"]) == (200, "idle", True)


def test_none_of_the_panels_routes_can_start_a_viewing(web: Web) -> None:
    for _ in range(20):
        web.rig.tick(1.0)
        web.control("/live/seen", "POST", headers=LIVE_HEADER)
        web.control("/live/allow", "POST", headers=LIVE_HEADER)
        web.control("/status")
    assert web.rig.pipes == []
    assert web.rig.wakes == []
    assert not web.live.session


@pytest.mark.parametrize("route", ["/live/seen", "/live/block", "/live/allow"])
def test_a_panel_without_live_view_has_no_such_routes(web: Web, route: str) -> None:
    web.live.support = "no"
    assert web.control(route, "POST", headers=LIVE_HEADER)[0] == 404
    web.rig.rec.live = None  # CAPTURE_LIVE_VIEW unset
    assert web.control(route, "POST", headers=LIVE_HEADER)[0] == 404
    assert web.control("/status") == (200, {**web.rig.rec.status(), "live": None})


def test_the_capture_tab_is_told_busy_during_a_viewing(web: Web) -> None:
    web.watching()
    status, body = web.control("/snapshot")
    assert (status, body["ok"], body["reason"]) == (200, False, "busy")
    status, body = web.control("/start?kind=video")
    assert (body["ok"], body["reason"]) == (False, "busy")
    assert web.control("/preview", "POST", headers={"X-Kiosk-Preview": "1"}) == (409, {})
    assert body["live"]["state"] == "live"
    assert body["state"] == "idle"


def test_the_other_local_routes_are_as_they_were(web: Web) -> None:
    web.rig.rec.live = None
    assert web.control("/nothing")[0] == 404
    assert web.control("/preview", "POST")[0] == 404
    assert web.control("/stop")[1]["ok"] is False
    assert web.control("/cancel")[1]["ok"] is False
    assert web.control("/start?kind=film")[1]["reason"] == "unknown kind"
    status, body = web.control("/status")
    assert status == 200
    assert "ok" not in body


@pytest.mark.usefixtures("socket_enabled")
def test_both_servers_hand_back_what_was_started_so_that_it_can_be_stopped(
    web: Web,
    monkeypatch: pytest.MonkeyPatch,
    said: list[str],
) -> None:
    """The one test on a real TCP socket: 127.0.0.1, a port the system picks."""
    import http.client

    asked: list[tuple[str, int]] = []

    class AnyPort(capture._Server):
        def __init__(self, address: tuple[str, int], handler: Any) -> None:
            asked.append(address)
            super().__init__((address[0], 0), handler)

        def serve_forever(self, poll_interval: float = 0.01) -> None:
            super().serve_forever(0.01)  # so that the shutdown below takes no half second

    monkeypatch.setattr(capture, "_Server", AnyPort)
    clips = SimpleNamespace(get=lambda name: None)
    servers = [
        capture.clip_server(clips, "127.0.0.1", {"127.0.0.1"}, web.live),
        capture.control_server(web.rig.rec),
    ]
    try:
        answers = []
        for server, target in zip(servers, (STILL_URL, "/status"), strict=True):
            connection = http.client.HTTPConnection(
                "127.0.0.1", server.server_address[1], timeout=5
            )
            connection.request("GET", target)
            answer = connection.getresponse()
            answers.append((answer.status, answer.read()))
            connection.close()
        # The panel's own controls have no password: they answer to the panel alone.
        assert asked == [("127.0.0.1", capture.PORT), ("127.0.0.1", capture.PORT + 1)]
        assert answers[0] == (200, PICTURES["idle"])
        assert json.loads(answers[1][1])["live"]["state"] == "idle"
        assert any(line.startswith("clip server on 127.0.0.1:") for line in said)
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


def test_the_clip_server_listens_on_the_panels_own_address_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[Any] = []

    def server(address: Any, _handler: Any) -> Any:
        asked.append(address)
        return SimpleNamespace(serve_forever=lambda: None)

    monkeypatch.setattr(capture, "_Server", server)
    capture.clip_server(None, "10.0.0.9", {HA})
    assert asked == [("10.0.0.9", capture.PORT)]


# ---------- MQTT ----------
NODE = "brilliant_0123456789ab"
BASE = f"kb/{NODE}/capture/live"
SENSOR_TOPIC = f"homeassistant/sensor/{NODE}/live_view/config"
SWITCH_TOPIC = f"homeassistant/switch/{NODE}/live_view_allowed/config"


class Broker:
    """Stands in for the paho client."""

    def __init__(self) -> None:
        self.published: list[tuple[str, str, bool]] = []
        self.subscribed: list[Any] = []

    def publish(self, topic: str, payload: str = "", qos: int = 0, retain: bool = False) -> None:
        self.published.append((topic, payload, retain))

    def subscribe(self, topic: Any, qos: int = 0) -> None:
        self.subscribed.append(topic)

    def last(self, topic: str) -> Any:
        return next(p for t, p, _ in reversed(self.published) if t == topic)


@pytest.fixture
def mqtt(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The service's MQTT side on a stand-in client; what it records for the uninstall is kept."""
    mq = capture.CaptureMqtt.__new__(capture.CaptureMqtt)
    mq.rec, mq.node, mq.room, mq.url_base = rig.rec, NODE, "Den", "http://10.0.0.9:10720"
    mq.base, mq.disc, mq.c = f"kb/{NODE}", "homeassistant", Broker()
    mq.recorded, mq.dropped = [], []
    monkeypatch.setattr(
        capture, "_TOPICS", SimpleNamespace(add=mq.recorded.append, discard=mq.dropped.append)
    )
    Path(capture.LIVE_SECRET).write_text(SECRET + "\n")
    return mq


def _message(topic: str, payload: str, retain: bool = False) -> Any:
    return SimpleNamespace(topic=topic, payload=payload.encode(), retain=retain)


def test_a_panel_with_live_view_announces_its_sensor_and_its_switch(mqtt: Any) -> None:
    mqtt.announce_live()
    configs = {t: json.loads(p) for t, p, _ in mqtt.c.published if t.endswith("/config")}
    assert set(configs) == {SENSOR_TOPIC, SWITCH_TOPIC}
    sensor, switch = configs[SENSOR_TOPIC], configs[SWITCH_TOPIC]
    assert sensor["name"] == "Live view"
    assert sensor["device_class"] == "enum"
    assert sensor["options"] == ["idle", "starting", "live", "off", "blocked", "unsupported"]
    assert sensor["state_topic"] == f"{BASE}/state"
    assert sensor["json_attributes_topic"] == f"{BASE}/attributes"
    assert switch["name"] == "Live view allowed"
    assert switch["state_topic"] == f"{BASE}/allowed"
    assert switch["command_topic"] == f"{BASE}/allowed/set"
    # a config entity: "turn on everything in this room" must not switch live view back on
    assert switch["entity_category"] == "config"
    assert mqtt.c.subscribed == [f"{BASE}/allowed/set"]
    assert mqtt.recorded == [SENSOR_TOPIC, SWITCH_TOPIC]  # withdrawn again by an uninstall
    assert mqtt.c.last(f"{BASE}/state") == "idle"
    assert mqtt.c.last(f"{BASE}/allowed") == "ON"
    assert all(retain for _, _, retain in mqtt.c.published)


def test_nothing_is_said_about_the_switch_before_the_panel_knows(mqtt: Any, rig: Rig) -> None:
    """After every restart it said "off" for a moment, and the switch in Home Assistant fell back."""
    rig.live.support = "unknown"
    mqtt.publish_live(rig.live.snapshot())
    assert f"{BASE}/allowed" not in [topic for topic, _, _ in mqtt.c.published]
    rig.live.support = "yes"
    mqtt.publish_live(rig.live.snapshot())
    assert mqtt.c.last(f"{BASE}/allowed") == "ON"


def test_a_panel_that_cannot_do_it_has_the_sensor_only(mqtt: Any, rig: Rig) -> None:
    rig.live.support = "no"
    mqtt.announce_live()
    assert json.loads(mqtt.c.last(SENSOR_TOPIC))["name"] == "Live view"
    assert mqtt.c.last(SWITCH_TOPIC) == ""  # withdrawn
    assert mqtt.c.last(f"{BASE}/state") == "unsupported"
    assert mqtt.c.last(f"{BASE}/allowed") == "OFF"
    assert mqtt.c.subscribed == []
    assert mqtt.dropped == [SWITCH_TOPIC]


def test_a_panel_that_is_not_yet_sure_neither_offers_nor_withdraws_the_switch(
    mqtt: Any,
    rig: Rig,
) -> None:
    rig.live.support = "unknown"
    mqtt.announce_live()
    assert [t for t, _, _ in mqtt.c.published if t.endswith("/config")] == [SENSOR_TOPIC]
    assert mqtt.c.subscribed == []


def test_with_live_view_off_both_entities_are_withdrawn(mqtt: Any, rig: Rig) -> None:
    """They go when the setting does, and nothing else of the live view is published."""
    rig.rec.live = None
    mqtt.announce_live()
    assert mqtt.c.published == [(SENSOR_TOPIC, "", True), (SWITCH_TOPIC, "", True)]
    assert mqtt.c.subscribed == []
    assert mqtt.recorded == []
    mqtt._on_message(mqtt.c, None, _message(f"{BASE}/allowed/set", "ON"))
    assert len(mqtt.c.published) == 2


def test_the_entities_are_announced_at_every_connect(mqtt: Any) -> None:
    mqtt._on_connect(mqtt.c, None, None, SimpleNamespace(is_failure=False))
    configs = [t for t, _, _ in mqtt.c.published if t.endswith("/config")]
    assert configs[-2:] == [SENSOR_TOPIC, SWITCH_TOPIC]
    own = f"kb/{NODE}/capture"
    assert mqtt.c.subscribed == [
        [(f"{own}/command", 0), (f"{own}/reply", 0), ("homeassistant/status", 0)],
        f"{own}/live/allowed/set",
    ]
    assert (f"{own}/availability", "online", True) in mqtt.c.published
    count = len(mqtt.c.published)
    mqtt._on_connect(mqtt.c, None, None, SimpleNamespace(is_failure=True))
    assert len(mqtt.c.published) == count
    mqtt._on_message(mqtt.c, None, _message("homeassistant/status", "online"))
    assert len(mqtt.c.published) == 2 * count


def test_the_state_is_published_with_times_a_person_can_read(mqtt: Any, rig: Rig) -> None:
    def iso(epoch: float) -> str:
        moment = datetime.datetime.fromtimestamp(epoch, datetime.UTC)
        return moment.isoformat(timespec="seconds")

    rig.live.mqtt = mqtt
    start = rig.clock.epoch
    rig.watch()
    assert mqtt.c.last(f"{BASE}/state") == "live"
    assert iso(start + 62).endswith("+00:00")
    assert json.loads(mqtt.c.last(f"{BASE}/attributes")) == {
        "viewers": 1,
        "ends": iso(start + 62),
        "blocked_until": None,
        "reason": None,
    }
    rig.live.block()
    rig.tick()
    assert mqtt.c.last(f"{BASE}/state") == "blocked"
    assert mqtt.c.last(f"{BASE}/allowed") == "OFF"
    assert json.loads(mqtt.c.last(f"{BASE}/attributes")) == {
        "viewers": 0,
        "ends": None,
        "blocked_until": iso(start + 2 + 1800),
        "reason": "panel",
    }


def test_the_switch_in_home_assistant_allows_and_denies(mqtt: Any, rig: Rig) -> None:
    topic = f"{BASE}/allowed/set"
    mqtt._on_message(mqtt.c, None, _message(topic, "OFF"))
    assert rig.live.allowed is False
    assert rig.live.reason == "ha"
    mqtt._on_message(mqtt.c, None, _message(topic, " on\n"))
    assert rig.live.allowed is True
    mqtt._on_message(mqtt.c, None, _message(topic, "toggle"))
    assert rig.live.allowed is True
    assert rig.pipes == []  # and a switch never starts the camera
    assert rig.wakes == []


def test_on_during_a_block_set_at_the_panel_is_refused_and_the_switch_falls_back(
    mqtt: Any,
    rig: Rig,
    said: list[str],
) -> None:
    rig.live.block()
    del mqtt.c.published[:]
    mqtt._on_message(mqtt.c, None, _message(f"{BASE}/allowed/set", "ON"))
    assert rig.live.snapshot()["state"] == "blocked"
    assert mqtt.c.last(f"{BASE}/allowed") == "OFF"
    assert "live view: allow refused (ha)" in said


@pytest.mark.parametrize("word", ["ON", "OFF"])
def test_a_retained_command_is_ignored(mqtt: Any, rig: Rig, said: list[str], word: str) -> None:
    """The broker delivers it again at every reconnect: an ON would undo the time limit each time."""
    rig.watch()
    rig.run(60)
    assert rig.live.allowed is False
    if word == "OFF":
        rig.live.allow("ha")
    before = rig.live.allowed
    for _ in range(3):
        mqtt._on_message(mqtt.c, None, _message(f"{BASE}/allowed/set", word, retain=True))
    assert rig.live.allowed is before
    assert said.count("live view: a retained command was ignored") == 1


def test_nothing_published_ever_carries_an_address_or_the_secret(mqtt: Any, rig: Rig) -> None:
    rig.live.mqtt = mqtt
    mqtt._on_connect(mqtt.c, None, None, SimpleNamespace(is_failure=False))
    cid = rig.watch()
    rig.run(5)
    rig.live.leave(cid)
    rig.run(4)
    rig.live.block()
    rig.tick()
    everything = json.dumps(mqtt.c.published) + json.dumps(mqtt.c.subscribed)
    assert f"{BASE}/state" in everything
    for secret in (SECRET, capture._still_key(SECRET), "auth", "live.mjpg", "live.jpg", "10.0.0.9"):
        assert secret not in everything


# ---------- --live-url and --live-rotate ----------
ENV_ON = {
    "KIOSK_CAPTURE": "1",
    "CAPTURE_VIDEO": "1",
    "CAPTURE_LIVE_VIEW": "1",
    "CAPTURE_ALLOW": "10.0.0.2",
    "CAPTURE_BIND": "10.0.0.9",
}


@pytest.fixture
def kiosk_env(files: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[dict[str, str]], None]:
    """Write the panel's kiosk.env. The process environment has none of it, as in a root shell."""
    path = files / "kiosk.env"
    monkeypatch.setattr(capture._common(), "KIOSK_ENV", str(path))

    def write(values: dict[str, str]) -> None:
        path.write_text("".join(f'{key}="{value}"\n' for key, value in values.items()))

    return write


def test_live_url_prints_the_two_addresses_for_home_assistants_form(
    camera: LivePanel,
    kiosk_env: Callable[[dict[str, str]], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    kiosk_env({**ENV_ON, "CAPTURE_PORT": "10800"})
    assert capture._live_cli(False) == 0
    secret = capture._live_secret()
    assert len(secret) == 43
    assert capsys.readouterr().out == (
        f"MJPEG URL:        http://10.0.0.9:10800/live.mjpg?auth={secret}\n"
        f"Still image URL:  http://10.0.0.9:10800/live.jpg?auth={capture._still_key(secret)}\n"
    )
    assert stat.S_IMODE(Path(capture.LIVE_SECRET).stat().st_mode) == 0o600
    assert not Path(capture.LIVE_STATE).exists()  # nothing else was made or started
    assert not Path(capture.LIVE_NOTICE).exists()


def test_live_url_shows_the_same_secret_again_and_live_rotate_a_new_one(
    camera: LivePanel,
    kiosk_env: Callable[[dict[str, str]], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    kiosk_env(ENV_ON)
    assert capture._live_cli(False) == 0
    first = capsys.readouterr().out
    assert capture._live_cli(False) == 0
    assert capsys.readouterr().out == first
    old = capture._live_secret()
    assert capture._live_cli(True) == 0
    rotated = capsys.readouterr().out
    assert capture._live_secret() != old
    assert old not in rotated
    assert capture._live_secret() in rotated
    assert ":10720/" in rotated


@pytest.mark.parametrize(
    ("change", "said_why"),
    [
        ({"CAPTURE_LIVE_VIEW": "0"}, "live view is off: CAPTURE_LIVE_VIEW is not 1\n"),
        ({"KIOSK_CAPTURE": "0"}, "live view is off: KIOSK_CAPTURE is not 1\n"),
        ({"CAPTURE_VIDEO": "0"}, "live view is off: CAPTURE_VIDEO is not 1\n"),
        ({"ALLOW_CAMERA": "0"}, "live view is off: the camera is locked (ALLOW_CAMERA=0)\n"),
        (
            {"KIOSK_MODE": "web"},
            "live view is not supported on this panel (the web UI has no camera notice)\n",
        ),
        (
            {"CAPTURE_ALLOW": "", "CAPTURE_BIND": ""},
            "no host may download clips: set HA_URL or CAPTURE_ALLOW\n",
        ),
        ({"CAPTURE_BIND": "127.0.0.1"}, "could not work out the LAN address; set CAPTURE_BIND\n"),
    ],
)
def test_where_live_view_is_off_or_cannot_work_the_command_says_why_and_makes_no_secret(
    camera: LivePanel,
    kiosk_env: Callable[[dict[str, str]], None],
    capsys: pytest.CaptureFixture[str],
    change: dict[str, str],
    said_why: str,
) -> None:
    """An address that answers 501 or 404 would put the secret into Home Assistant's log."""
    kiosk_env({**ENV_ON, **change})
    for rotate in (False, True):
        assert capture._live_cli(rotate) == 1
        assert capsys.readouterr().out == said_why
        assert not Path(capture.LIVE_SECRET).exists()


def test_the_command_knows_what_home_assistant_set(
    camera: LivePanel,
    kiosk_env: Callable[[dict[str, str]], None],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """As the service does: with the overrides on top, but never for a lock."""
    overrides = tmp_path / "overrides.env"
    monkeypatch.setattr(capture._common(), "OVERRIDES_ENV", str(overrides))
    kiosk_env({**ENV_ON, "CAPTURE_LIVE_VIEW": "0"})
    overrides.write_text('CAPTURE_LIVE_VIEW="1"\n')
    assert capture._live_cli(False) == 0
    assert "MJPEG URL:" in capsys.readouterr().out
    kiosk_env({**ENV_ON, "ALLOW_CAMERA": "0"})
    overrides.write_text('ALLOW_CAMERA="1"\n')
    assert capture._live_cli(False) == 1
    assert capsys.readouterr().out == "live view is off: the camera is locked (ALLOW_CAMERA=0)\n"


def test_with_no_kiosk_env_at_all_the_command_says_that_live_view_is_off(
    camera: LivePanel,
    kiosk_env: Callable[[dict[str, str]], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert capture._live_cli(False) == 1
    assert capsys.readouterr().out == "live view is off: CAPTURE_LIVE_VIEW is not 1\n"


@pytest.mark.parametrize(
    ("panel_state", "said_why"),
    [
        ("imx6", "live view is not supported on this panel (no media device)\n"),
        (
            "unreadable",
            "live view cannot be checked right now (the camera could not be read); try again\n",
        ),
    ],
)
def test_on_a_panel_without_the_camera_the_command_makes_no_secret(
    camera: LivePanel,
    kiosk_env: Callable[[dict[str, str]], None],
    capsys: pytest.CaptureFixture[str],
    panel_state: str,
    said_why: str,
) -> None:
    kiosk_env(ENV_ON)
    if panel_state == "imx6":
        camera.media = {}
    else:
        camera.failing.add("media-ctl")
    assert capture._live_cli(False) == 1
    assert capsys.readouterr().out == said_why
    assert not Path(capture.LIVE_SECRET).exists()


def test_the_command_says_so_when_the_home_assistant_host_cannot_be_looked_up(
    camera: LivePanel,
    kiosk_env: Callable[[dict[str, str]], None],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def lookup(host: str) -> str:
        raise socket.gaierror(8, "nodename nor servname provided")

    monkeypatch.setattr(capture.socket, "gethostbyname", lookup)
    kiosk_env({**ENV_ON, "CAPTURE_ALLOW": "", "HA_URL": "http://ha.example:8123/lovelace"})
    assert capture._live_cli(False) == 1
    assert capsys.readouterr().out.startswith("the Home Assistant host cannot be looked up:")
    assert not Path(capture.LIVE_SECRET).exists()


def test_the_command_says_so_when_the_secret_cannot_be_written(
    camera: LivePanel,
    kiosk_env: Callable[[dict[str, str]], None],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    Path(capture.LIVE_STATE).write_text("{}")
    monkeypatch.setattr(capture, "LIVE_SECRET", capture.LIVE_STATE + "/secret")
    kiosk_env(ENV_ON)
    assert capture._live_cli(False) == 1
    out = capsys.readouterr().out
    assert out.startswith("the secret could not be written:")
    assert "auth=" not in out


@pytest.mark.parametrize("flag", ["--live-url", "--live-rotate"])
def test_the_two_flags_run_the_command_and_nothing_of_the_service(
    monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    asked: list[bool] = []
    monkeypatch.setattr(capture.sys, "argv", ["ha-kiosk-capture.py", flag])
    monkeypatch.setattr(capture, "_live_cli", lambda rotate: asked.append(rotate) or 7)
    monkeypatch.setattr(capture, "Clips", None)  # the service itself would need it
    assert capture.main() == 7
    assert asked == [flag == "--live-rotate"]


# ---------- the hosts that may connect ----------
def test_the_allowed_hosts_and_the_address_come_from_the_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        capture.socket, "gethostbyname", lambda host: {"ha.example": "10.0.0.2"}[host]
    )
    monkeypatch.setattr(capture, "lan_address", lambda peer: f"panel-facing-{peer}")
    assert capture._addresses(
        {"CAPTURE_ALLOW": " 10.0.0.5 , 10.0.0.4,", "CAPTURE_BIND": "10.0.0.9"}
    ) == (
        {"10.0.0.4", "10.0.0.5"},
        "10.0.0.9",
        "",
    )
    assert capture._addresses({"HA_URL": "https://ha.example:8123/dash"}) == (
        {"10.0.0.2"},
        "panel-facing-ha.example",
        "",
    )
    assert capture._addresses({"CAPTURE_ALLOW": "10.0.0.5"})[1] == "panel-facing-10.0.0.5"
    assert capture._addresses({})[1:] == (
        "",
        "no host may download clips: set HA_URL or CAPTURE_ALLOW",
    )
    monkeypatch.setattr(capture, "lan_address", lambda peer: "")
    assert capture._addresses({"CAPTURE_ALLOW": "10.0.0.5"})[2] == (
        "could not work out the LAN address; set CAPTURE_BIND"
    )


# ---------- the service's start and stop ----------
def test_with_the_setting_unset_nothing_of_the_live_view_exists(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kept: list[str] = []
    monkeypatch.setattr(capture, "_keep_off_disk", lambda: kept.append("called"))
    monkeypatch.setattr(capture, "LIVE", False)
    rec = capture.Recorder(SimpleNamespace(), lambda *_: None)
    assert capture._live_setup(rec) is None
    assert rec.live is None
    assert rec.status()["live"] is None
    assert kept == []
    assert sorted(p.name for p in Path(capture.LIVE_SECRET).parent.iterdir()) == []
    assert sorted(p.name for p in Path(capture.LIVE_NOTICE).parent.iterdir()) == []


def test_with_the_setting_on_the_live_view_is_built_but_not_started(
    rig: Rig,
    camera: LivePanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kept: list[str] = []
    monkeypatch.setattr(capture, "_keep_off_disk", lambda: kept.append("called"))
    monkeypatch.setattr(capture, "LIVE", True)
    monkeypatch.setattr(capture, "LIVE_MAX", 120)
    rec = capture.Recorder(SimpleNamespace(), lambda *_: None)
    camera.commands.clear()
    live = capture._live_setup(rec)
    assert live is rec.live
    assert kept == ["called"]  # no core file, before anything else
    assert (live.support, live.final, live.max) == ("unknown", False, 120.0)
    assert live.thread is None
    assert camera.commands == []  # the camera is looked up by the manager thread, not here
    assert not Path(capture.LIVE_SECRET).exists()


def test_in_web_mode_the_live_view_exists_only_to_say_unsupported(
    rig: Rig,
    monkeypatch: pytest.MonkeyPatch,
    said: list[str],
) -> None:
    monkeypatch.setattr(capture, "_keep_off_disk", lambda: None)
    monkeypatch.setattr(capture, "LIVE", True)
    monkeypatch.setattr(capture, "LIVE_WEB", True)
    rec = capture.Recorder(SimpleNamespace(), lambda *_: None)
    live = capture._live_setup(rec)
    assert (live.support, live.final) == ("no", True)
    assert said[-1] == "live view: not supported on this panel (the web UI has no camera notice)"
    assert live.join() == (None, None, "wait")


def test_a_stopping_service_ends_the_live_view_before_anything_else(
    files: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []
    naps: list[float] = []
    clip_dir = files / "run" / "clips"
    clip_dir.mkdir()
    monkeypatch.setattr(capture, "CLIP_DIR", str(clip_dir))
    monkeypatch.setattr(capture, "firewall_close", lambda: order.append("firewall closed"))
    monkeypatch.setattr(capture, "_v4l2_restore", lambda: order.append("sensor restored"))
    monkeypatch.setattr(capture, "time", SimpleNamespace(sleep=naps.append))
    live = SimpleNamespace(shutdown=lambda: order.append("live view shut down"))
    rec = SimpleNamespace(
        kind="snapshot", state="processing", cancel=lambda: order.append("recorder cancelled")
    )

    def stop() -> None:
        order.append("mqtt stopped")
        raise RuntimeError("broker gone")

    capture._shutdown(live, rec, SimpleNamespace(stop=stop))
    assert order == [
        "live view shut down",
        "recorder cancelled",
        "sensor restored",
        "firewall closed",
        "mqtt stopped",
    ]
    assert naps == [0.1] * 50  # the recorder's worker was given its five seconds
    assert not clip_dir.exists()

    del order[:]
    rec = SimpleNamespace(
        kind=None, state="idle", cancel=lambda: order.append("recorder cancelled")
    )
    capture._shutdown(None, rec, None)  # CAPTURE_LIVE_VIEW unset, no MQTT: as it always was
    assert order == ["recorder cancelled", "firewall closed"]


@pytest.fixture
def start_up(monkeypatch: pytest.MonkeyPatch) -> Any:
    """``main()`` with a stand-in for everything it starts; ``order`` is what it did."""
    order: list[Any] = []
    live = SimpleNamespace(mqtt=None, start=lambda: order.append(("live view", live.mqtt)))
    made = SimpleNamespace(order=order, live=live, mqtt_error=None, signals={})

    class Mqtt:
        def __init__(self, rec: Any, node: str, room: str, url: str) -> None:
            assert rec.live is live  # its entities depend on it
            order.append(("mqtt", node, room, url))
            made.mqtt = self

        def start(self) -> None:
            if made.mqtt_error:
                raise made.mqtt_error

        def publish_state(self, state: str) -> None:
            order.append(("state", state))

    def live_setup(rec: Any) -> Any:
        rec.live = live
        return live

    class Stop(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            made.signals[capture.signal.SIGTERM](None, None)  # systemctl stop
            return self.is_set()

    class Bus:
        device_id = "0123456789abcdef"

        def __init__(self, name: str) -> None:
            pass

        def peripheral(self, _name: str) -> Any:
            return SimpleNamespace(variables={"display_name": SimpleNamespace(value=" Mud Room ")})

        def close(self) -> None:
            order.append("bus closed")

    monkeypatch.setitem(sys.modules, "brilliant_bus", SimpleNamespace(Bus=Bus))
    monkeypatch.setattr(capture.sys, "argv", ["ha-kiosk-capture.py"])
    monkeypatch.setattr(capture, "ENV", {"KIOSK_CAPTURE": "1", "MQTT_HOST": "10.0.0.2"})
    monkeypatch.setattr(capture, "AUDIO", True)
    monkeypatch.setattr(capture, "MIC_DENIED", False)
    monkeypatch.setattr(capture, "bus_name", lambda: "test", raising=False)
    monkeypatch.setattr(capture, "_addresses", lambda env: ({HA}, "10.0.0.9", None))
    monkeypatch.setattr(capture, "Clips", SimpleNamespace)
    monkeypatch.setattr(capture, "Recorder", lambda clips, publish: SimpleNamespace(clips=clips))
    monkeypatch.setattr(capture, "CaptureMqtt", Mqtt)
    monkeypatch.setattr(capture, "_live_setup", live_setup)
    monkeypatch.setattr(capture, "NODE_NAME", capture.NODE_NAME)
    monkeypatch.setattr(capture, "log", lambda *_a: None)
    monkeypatch.setattr(
        capture, "firewall_open", lambda port, allow: order.append(("firewall", port, allow))
    )
    monkeypatch.setattr(capture, "clip_server", lambda *a: order.append(("clip server", *a[1:])))
    monkeypatch.setattr(capture, "control_server", lambda rec: order.append("control server"))
    monkeypatch.setattr(capture, "_shutdown", lambda *a: order.append(("shutdown", a[0], a[2])))
    monkeypatch.setattr(capture.signal, "signal", made.signals.__setitem__)
    monkeypatch.setattr(capture, "threading", SimpleNamespace(Event=Stop))
    return made


def test_the_service_starts_everything_in_order_and_stops_at_a_signal(start_up: Any) -> None:
    """The live view exists before MQTT announces its entities, and starts last, with MQTT to
    tell of its state. SIGTERM (systemctl stop) goes through the clean stop."""
    assert capture.main() == 0
    mqtt, live = start_up.mqtt, start_up.live
    assert start_up.order == [
        "bus closed",
        ("mqtt", "brilliant_0123456789ab", "Mud Room", f"http://10.0.0.9:{capture.PORT}"),
        ("firewall", capture.PORT, {HA}),
        ("clip server", "10.0.0.9", {HA}, live),
        "control server",
        ("live view", mqtt),
        ("shutdown", live, mqtt),
    ]
    assert set(start_up.signals) == {capture.signal.SIGTERM, capture.signal.SIGINT}


def test_without_mqtt_the_service_runs_all_the_same(start_up: Any) -> None:
    start_up.mqtt_error = OSError("no route")
    assert capture.main() == 0
    assert start_up.order[-2:] == [("live view", None), ("shutdown", start_up.live, None)]


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"AUDIO": False, "VIDEO": False}, 0),  # both locked: nothing to do, no restart
        ({"_addresses": lambda env: (set(), None, "no address")}, 1),
    ],
)
def test_a_service_that_may_do_nothing_opens_nothing(
    start_up: Any, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], code: int
) -> None:
    for name, value in change.items():
        monkeypatch.setattr(capture, name, value)
    assert capture.main() == code
    assert start_up.order == []


def test_close_firewall_removes_the_rule_and_does_nothing_else(
    start_up: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capture.sys, "argv", ["ha-kiosk-capture.py", "--close-firewall"])
    monkeypatch.setattr(capture, "firewall_close", lambda: start_up.order.append("closed"))
    assert capture.main() == 0
    assert start_up.order == ["closed"]


def test_a_service_that_is_not_enabled_does_nothing(
    monkeypatch: pytest.MonkeyPatch,
    said: list[str],
) -> None:
    monkeypatch.setattr(capture.sys, "argv", ["ha-kiosk-capture.py"])
    monkeypatch.setattr(capture, "ENV", {})
    assert capture.main() == 0
    assert said == ["KIOSK_CAPTURE is not 1; nothing to do"]


# ---------- no picture is ever written to a file ----------
ROOM = b"\xa7"  # the level of every byte of the raw frames below: the room, as the camera sees it


def test_a_whole_viewing_writes_no_picture_to_any_file(
    web: Web,
    camera: LivePanel,
    files: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real pipeline between stand-in processes, a viewer over HTTP, and every way this
    process can write a file watched: frames exist in pipes and in memory only."""
    monkeypatch.setattr(capture, "LivePipe", REAL_PIPE)
    opened: list[tuple[str, str]] = []
    replaced: list[tuple[str, bytes]] = []
    file_writes: list[int] = []
    real_open, real_os_open, real_replace, real_write = open, os.open, os.replace, os.write

    def spy_open(path: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if any(flag in mode for flag in "wax+"):
            opened.append((str(path), mode))
        return real_open(path, mode, *args, **kwargs)

    def spy_os_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if flags & (os.O_WRONLY | os.O_RDWR):
            opened.append((str(path), "os.open"))
        return real_os_open(path, flags, *args, **kwargs)

    def spy_replace(source: Any, target: Any) -> None:
        replaced.append((str(target), Path(source).read_bytes()))
        real_replace(source, target)

    def spy_write(fd: int, data: Any) -> int:
        mode = os.fstat(fd).st_mode
        if not (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):
            file_writes.append(fd)
        return real_write(fd, data)

    monkeypatch.setattr(capture, "open", spy_open, raising=False)
    monkeypatch.setattr(os, "open", spy_os_open)
    monkeypatch.setattr(os, "replace", spy_replace)
    monkeypatch.setattr(os, "write", spy_write)

    viewer = web.watching()
    pipe = web.live.pipe
    assert isinstance(pipe, REAL_PIPE)
    camera.source.frame(0)
    camera.source.frame(0)
    for n in range(3):
        camera.source.frame(ROOM[0])
        assert camera.encoder.take() == ROOM * FRAME
        camera.encoder.emit(jpeg(f"THE ROOM {n}"))
        assert viewer.part() == jpeg(f"THE ROOM {n}")
    web.live.block()
    web.rig.tick()
    assert [viewer.part(), viewer.part()] == [PICTURES["blocked"]] * 2
    assert viewer.ended()
    assert pipe.stopped is True
    state, shown = capture.LIVE_STATE, capture.LIVE_NOTICE
    assert {path for path, _ in opened} == {state + ".tmp", shown + ".new"}
    assert {path for path, _ in replaced} == {state, shown}
    assert file_writes == []  # every os.write went to a pipe or a socket
    for _, content in replaced:
        assert len(content) < 200
        assert b"ROOM" not in content
        assert ROOM * 8 not in content
    on_disk = [p for p in files.rglob("*") if p.is_file()]
    assert sorted(p.name for p in on_disk) == sorted(
        [CLIP, "capture-live-secret", "capture-live-state", "live"]
    )
    for path in on_disk:
        assert b"ROOM" not in path.read_bytes()
        assert ROOM * 8 not in path.read_bytes()
    for command in camera.commands:
        assert "filesink" not in command
        assert not any(a.startswith("location=") for a in command)
        assert not any(a.startswith("--stream-to=") and a != "--stream-to=-" for a in command)


def _calls_that_open_a_file(node: ast.AST) -> list[str]:
    found = []
    for call in ast.walk(node):
        if not isinstance(call, ast.Call):
            continue
        name = ast.unparse(call.func)
        if name in ("open", "os.open", "os.fdopen", "io.open") or name.endswith(".open"):
            found.append(ast.unparse(call.args[0]) if call.args else name)
    return found


def test_the_live_view_code_opens_no_file_but_its_notice_and_its_state() -> None:
    """Read from the source: a file opened anywhere in the classes or the request functions of the
    two streams would be a place a picture, or the sound, could go."""
    tree = ast.parse((ROOT / "kiosk" / "ha-kiosk-capture.py").read_text(encoding="utf-8"))
    nodes = {
        node.name: node for node in tree.body if isinstance(node, (ast.ClassDef, ast.FunctionDef))
    }
    streams = [
        "LivePipe",
        "LiveVideoPipe",
        "_Mic",
        "_MkvStart",
        "_mkv_head",
        "_mkv_parts",
        "_live_stream",
        "_live_mkv",
        "_live_get",
        "_live_encode_cmd",
        "_live_h264_cmd",
        "_notice_jpeg",
    ]
    assert {name: _calls_that_open_a_file(nodes[name]) for name in streams} == {
        name: [] for name in streams
    }
    assert sorted(_calls_that_open_a_file(nodes["Live"])) == [
        "LIVE_NOTICE + '.new'",
        "LIVE_STATE",
        "LIVE_STATE + '.tmp'",
        "fd",
    ]
    for name in (*streams, "Live"):
        source = ast.unparse(nodes[name])
        assert "filesink" not in source
        assert "tmp_path" not in source
        assert "CLIP_DIR" not in source


# ---------- the panel's UI (read as text: there is no QML engine here) ----------
def _block(source: str, start: str) -> str:
    """The braces block of the QML item whose text begins at ``start``."""
    begin = source.index(start)
    depth, end = 0, source.index("{", begin)
    while True:
        depth += {"{": 1, "}": -1}.get(source[end], 0)
        if depth == 0:
            return source[begin : end + 1]
        end += 1


def _line(source: str, start: str) -> str:
    return next(line for line in source.splitlines() if line.strip().startswith(start))


BAR = _block(MAIN_QML, "Rectangle {\n            id: liveBar")
TIMER = _block(MAIN_QML, "Timer {\n        // Also mid-swipe")


def test_the_camera_bar_is_above_everything_else_on_the_screen() -> None:
    assert "z: 130" in BAR
    others = [int(z) for z in re.findall(r"\bz: (\d+)", MAIN_QML.replace(BAR, ""))]
    assert others
    assert max(others) < 130


def test_whether_the_bar_shows_depends_on_the_services_file_alone() -> None:
    """Not on the tab, the display state or an overlay."""
    visible = _line(BAR, "visible:")
    assert visible.strip() == "visible: win.liveOn || stopped"
    on = _line(MAIN_QML, "readonly property bool liveOn:")
    assert on.strip().endswith(
        'liveState === "starting" || liveState === "live" || liveState === "stuck"'
    )
    for name in ("displayState", "current", "pages", "screensaver"):
        assert name not in visible
        assert name not in on
    assert "color: win.liveOn ? Theme.red" in BAR


def test_the_file_is_read_twice_a_second_whatever_the_screen_shows() -> None:
    running = _line(TIMER, "interval:")
    assert "interval: 500" in running
    assert "running: win.liveEnabled" in running
    for name in ("displayState", "current", "pages.moving"):
        assert name not in running
    assert f'Ha.readFile("{capture.LIVE_NOTICE}")' in TIMER
    assert capture.LIVE_NOTICE == "/run/ha-kiosk-capture/live"


def test_the_ui_confirms_once_a_second_and_only_a_notice_on_an_awake_screen() -> None:
    assert (
        'if (announced && win.displayState === "awake" && win.liveNow - win.liveSeenAt >= 1000) {'
        in TIMER
    )
    assert 'win.liveCall("/live/seen")' in TIMER
    assert 'var announced = win.liveState === "starting" || win.liveState === "live";' in TIMER
    assert capture.LIVE_UI_TIMEOUT == 3.0  # one lost confirmation does not end a viewing


def test_stop_and_the_confirmation_are_posts_with_the_header_no_web_page_can_send() -> None:
    call = _block(MAIN_QML, "function liveCall(path)")
    assert 'x.open("POST", captureApi + path)' in call
    assert 'x.setRequestHeader("X-Kiosk-Live", "1")' in call
    assert 'captureApi: "http://127.0.0.1:10721"' in MAIN_QML
    stop = _block(BAR, "MouseArea { id: liveStopMa")
    assert 'win.liveCall("/live/block")' in stop
    assert 'win.liveCall("/live/block")' in TIMER  # said again until the camera is off


def test_a_touch_on_the_bar_presses_nothing_underneath() -> None:
    assert "MouseArea { anchors.fill: parent }" in BAR
    assert 'text: "Stop"' in BAR


@pytest.mark.parametrize("name", ["test_kiosk_capture_live.py", "test_kiosk_capture_live_http.py"])
def test_no_test_of_the_live_view_replaces_another_of_the_same_name(name: str) -> None:
    """This file switches ruff's check for a redefined name off (the imported fixtures)."""
    tree = ast.parse((ROOT / "tests" / name).read_text(encoding="utf-8"))
    names = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]
    assert sorted(set(names)) == sorted(names)


def test_the_capture_tab_switches_its_camera_buttons_off_during_a_viewing() -> None:
    viewing = _line(CAPTURE_QML, "readonly property bool viewing:")
    assert 'live.state === "starting" || live.state === "live"' in viewing
    assert "&& !page.viewing" in _line(CAPTURE_QML, "readonly property bool ok:")
    assert "&& !page.viewing" in _line(CAPTURE_QML, "enabled: page.previewAllowed")
    post = _block(CAPTURE_QML, "function post(path)")
    assert 'x.open("POST", api + path); x.setRequestHeader("X-Kiosk-Live", "1")' in post
    assert 'page.post(parent.off ? "/live/allow" : "/live/block")' in CAPTURE_QML
