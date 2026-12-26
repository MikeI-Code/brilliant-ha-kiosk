"""The live view's options: no notice, no time limit, 720p and 30 fps, camera stills.

Same rig as ``test_kiosk_capture_live.py``: the service's own ``Live`` on a clock the test owns,
with a stand-in for the camera pipeline. The defaults are tested there; here only what changes.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_capture_camera import capture
from tests.test_kiosk_capture_live import (  # noqa: F401  (fixtures)
    Rig,
    camera,
    files,
    jpeg,
    notice,
    rig,
    said,
    state_file,
)


def options(rig: Rig, **given: Any) -> Any:  # noqa: F811
    """A ``Live`` with these options in place of the rig's own."""
    live = capture.Live(
        rig.rec,
        max_secs=given.pop("max_secs", 60.0),
        clock=rig.clock,
        wall=rig.clock.wall,
        **given,
    )
    live.support, live.final = "yes", True
    live.pictures = dict(rig.live.pictures)
    live.exit = rig.exits.append
    rig.live = rig.rec.live = live
    rig.tick()  # the first one writes the notice file, as in the service
    return live


# ---------- the settings ----------
@pytest.mark.parametrize(
    ("key", "name", "value", "taken"),
    [
        ("max", "CAPTURE_LIVE_MAX_SECS", "0", 0),
        ("max", "CAPTURE_LIVE_MAX_SECS", " 0 ", 0),
        ("max", "CAPTURE_LIVE_MAX_SECS", "-5", 30),  # only a plain 0 lifts the limit
        ("max", "CAPTURE_LIVE_MAX_SECS", "0x0", 600),
        ("max", "CAPTURE_LIVE_MAX_SECS", "7200", 7200),
        ("still", "CAPTURE_LIVE_STILL_SECS", None, 0),
        ("still", "CAPTURE_LIVE_STILL_SECS", "", 0),
        ("still", "CAPTURE_LIVE_STILL_SECS", "yes", 0),
        ("still", "CAPTURE_LIVE_STILL_SECS", "0", 0),
        ("still", "CAPTURE_LIVE_STILL_SECS", "5", 30),
        ("still", "CAPTURE_LIVE_STILL_SECS", "9999", 3600),
        ("fps", "CAPTURE_LIVE_FPS", "30", 30),
        ("fps", "CAPTURE_LIVE_FPS", "24", 10),
        ("size", "CAPTURE_LIVE_SIZE", None, "640x360"),
        ("size", "CAPTURE_LIVE_SIZE", " 1280X720 ", "1280x720"),
        ("size", "CAPTURE_LIVE_SIZE", "1920x1080", "640x360"),
        ("notice", "CAPTURE_LIVE_NOTICE", None, True),
        ("notice", "CAPTURE_LIVE_NOTICE", "", True),
        ("notice", "CAPTURE_LIVE_NOTICE", "off", True),  # only 0 takes the notice away
        ("notice", "CAPTURE_LIVE_NOTICE", "0", False),
    ],
)
def test_what_each_option_takes(key: str, name: str, value: str | None, taken: Any) -> None:
    assert capture._live_config({} if value is None else {name: value})[key] == taken


def test_the_large_picture_leaves_out_the_halving() -> None:
    small = capture._live_encode_cmd(30, 50, 7, "640x360")
    large = capture._live_encode_cmd(30, 50, 7, "1280x720")
    assert "downsample=1" in small
    assert [word for word in small if word != "downsample=1"] == large
    assert "video/x-bayer,format=bggr,width=1280,height=720,framerate=30/1" in large


# ---------- no notice ----------
def test_without_the_notice_the_camera_starts_at_once_and_the_screen_is_left_alone(
    rig: Rig,  # noqa: F811
) -> None:
    live = options(rig, notice=False)
    rig.dark = "screen"  # asleep, and the UI never confirms anything
    rig.viewer()
    rig.tick()
    assert live.camera
    assert rig.wakes == []
    assert notice() == "quiet"  # a word the UI shows no bar for
    for _ in range(20):
        rig.clock.step(1.0)
        rig.frame()
        live.tick(rig.clock.now)
    assert live.camera
    assert rig.wakes == []


def test_without_the_notice_everything_else_still_ends_a_viewing(rig: Rig) -> None:  # noqa: F811
    live = options(rig, notice=False)
    for end, reason in (
        (live.deny, "off"),
        (live.block, "blocked"),
        (lambda: rig.run(60), "limit"),
    ):
        live.allow("panel")
        rig.viewer()
        rig.tick()
        assert live.camera
        end()
        rig.tick()
        assert not live.camera
        assert live.end_reason == reason
        assert not rig.pipe.camera_on


def test_a_camera_that_did_not_stop_is_shown_even_without_the_notice(
    rig: Rig,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = options(rig, notice=False)
    rig.viewer()
    rig.tick()
    rig.camera_stops = False
    monkeypatch.setattr(capture, "_stream_state", lambda _cam: "stream on")
    live.deny()
    rig.tick()
    assert notice() == "stuck"


def test_the_ui_shows_no_bar_for_the_quiet_word() -> None:
    text = (Path(__file__).resolve().parent.parent / "native" / "main.qml").read_text("utf-8")
    line = next(row for row in text.splitlines() if "property bool liveOn:" in row)
    assert "quiet" not in line
    assert 'if (win.liveEnds <= 0) return "Home Assistant is watching";' in text


# ---------- no time limit ----------
def test_with_no_limit_a_viewing_runs_on_and_says_so(rig: Rig, said: list[str]) -> None:  # noqa: F811
    live = options(rig, max_secs=0)
    rig.watch()
    assert rig.pipe.limit == capture.LIVE_LONGEST  # the camera's own count stays finite
    assert "live view: camera on (1 viewer(s), no time limit)" in said
    rig.run(300)
    rig.clock.step(86400)
    live.seen()
    rig.frame()
    live.tick(rig.clock.now)
    assert live.camera
    assert live.allowed
    status = live.status()
    assert (status["left"], status["max"]) == (None, 0)
    assert live.snapshot()["ends"] == 0.0
    assert 0 < live._nap() <= 0.25


def test_with_no_limit_a_service_that_died_mid_viewing_does_not_lock_everyone_out(
    rig: Rig,  # noqa: F811
) -> None:
    options(rig, max_secs=0)
    rig.watch()
    assert state_file()["running_since"] is not None
    live = options(rig, max_secs=0)  # restarted without a clean end
    assert live.used == 0.0
    assert math.isinf(live.max)
    rig.watch()
    assert live.allowed


# ---------- camera stills ----------
def picture_soon(rig: Rig, picture: bytes, *, steady: bool = True) -> None:  # noqa: F811
    """The next camera run delivers this picture as soon as it is on."""

    def deliver() -> None:
        pipe = rig.pipe
        pipe.steady = steady  # type: ignore[attr-defined]
        pipe.on_jpeg(pipe, picture)

    rig.after_start = deliver


def test_nobody_asking_means_no_still_and_no_camera(rig: Rig) -> None:  # noqa: F811
    options(rig, still=60)
    for _ in range(50):
        rig.tick(60.0)
    assert rig.pipes == []


def test_a_dashboard_that_asks_gets_the_room_the_next_time(rig: Rig) -> None:  # noqa: F811
    live = options(rig, still=60)
    picture_soon(rig, jpeg("room 1"))
    assert live.still() is None  # nothing yet: the text picture is shown
    rig.tick()
    assert len(rig.pipes) == 1
    assert not rig.pipe.camera_on  # and off again
    assert rig.pipe.limit == capture.LIVE_STILL_RUN
    assert live.still() == jpeg("room 1")
    assert rig.wakes == []
    assert notice() == "idle"  # no bar
    assert live.used == 0.0  # and none of a viewing's time
    rig.tick(59.0)
    assert live.still() == jpeg("room 1")
    rig.tick()
    assert len(rig.pipes) == 1  # not 60 s old yet
    rig.tick(1.0)
    picture_soon(rig, jpeg("room 2"))
    assert live.still() == jpeg("room 1")  # the old one, while a new one is taken
    rig.tick()
    assert live.still() == jpeg("room 2")


def test_a_still_that_got_too_old_is_not_shown_as_now(rig: Rig) -> None:  # noqa: F811
    live = options(rig, still=60)
    picture_soon(rig, jpeg("room"))
    live.still()
    rig.tick()
    rig.start_error = OSError("no camera")  # no new one from here on
    rig.tick(180.0)
    assert live.still() == jpeg("room")
    rig.tick(1.0)
    assert live.still() is None


def test_a_camera_that_fails_is_not_asked_again_before_it_is_due(rig: Rig) -> None:  # noqa: F811
    live = options(rig, still=60)
    rig.start_error = OSError("no camera")
    for _ in range(5):
        assert live.still() is None
        rig.tick(10.0)
    assert len(rig.pipes) == 1
    assert not live.snapping


@pytest.mark.parametrize("ending", ["deny", "block"])
def test_switched_off_or_blocked_there_is_no_still_and_the_last_one_is_gone(
    rig: Rig,  # noqa: F811
    ending: str,
) -> None:
    live = options(rig, still=60)
    picture_soon(rig, jpeg("room"))
    live.still()
    rig.tick()
    live.still_want = True  # asked for just before
    getattr(live, ending)()
    assert live.still() is None
    rig.tick(100.0)
    live.still()
    rig.tick()
    assert len(rig.pipes) == 1
    live.allow("panel")
    assert live.still() is None


def test_a_switch_off_while_a_still_is_taken_keeps_nothing(rig: Rig) -> None:  # noqa: F811
    live = options(rig, still=60)

    def off_meanwhile() -> None:
        rig.pipe.steady = True  # type: ignore[attr-defined]
        rig.pipe.on_jpeg(rig.pipe, jpeg("room"))
        live.deny()

    rig.after_start = off_meanwhile
    live.still()
    rig.tick()
    assert "stop asked" in rig.pipe.calls
    assert live.still_jpeg is None


def test_a_viewer_who_arrives_ends_the_still_and_gets_the_camera(
    rig: Rig,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(capture, "LIVE_STILL_RUN", 30.0)  # one that is not ended is seen below
    started = time.monotonic()
    live = options(rig, still=60)

    def arrives() -> None:
        rig.viewer()
        rig.after_start = lambda: None

    rig.after_start = arrives
    live.still()
    rig.tick()
    assert time.monotonic() - started < 10
    assert live.session
    assert not live.snapping
    live.seen()
    rig.tick(1.0)
    live.seen()
    rig.tick(1.0)
    assert live.camera


def test_during_a_viewing_the_still_is_the_newest_frame_and_then_the_last_one(
    rig: Rig,  # noqa: F811
) -> None:
    live = options(rig, still=60)
    cid = rig.watch()
    rig.frame(jpeg("newest"))
    assert live.still() == jpeg("newest")
    live.leave(cid)
    rig.tick(3.0)
    assert not live.camera
    assert live.still() == jpeg("newest")
    rig.tick()
    assert len(rig.pipes) == 1  # fresh enough: no run of its own


def test_a_still_waits_for_the_recorder_and_the_recorder_for_a_still(
    rig: Rig,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = options(rig, still=60)
    busy = [True]
    monkeypatch.setattr(rig.rec, "camera_busy", lambda: busy[0])
    live.still()
    rig.tick()
    assert rig.pipes == []
    taken: list[bool] = []
    busy[0] = False
    rig.after_start = lambda: taken.append(live.camera_taken())
    rig.during_setup = lambda: taken.append(live.camera_taken())
    picture: Callable[[], None] = rig.after_start

    def both() -> None:
        picture()
        rig.pipe.steady = True  # type: ignore[attr-defined]
        rig.pipe.on_jpeg(rig.pipe, jpeg("room"))

    rig.after_start = both
    rig.tick(1.0)
    assert taken == [True, True]
    assert not live.camera_taken()


def test_an_exposure_that_never_settles_still_gives_a_picture(
    rig: Rig,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(capture, "LIVE_STILL_RUN", 0.02)
    live = options(rig, still=60)
    picture_soon(rig, jpeg("dark"), steady=False)
    live.still()
    rig.tick()
    assert live.still() == jpeg("dark")


def test_the_picture_that_is_kept_is_one_with_the_right_exposure(
    rig: Rig,  # noqa: F811
) -> None:
    live = options(rig, still=60)

    def deliver() -> None:
        pipe = rig.pipe
        for picture, steady in ((jpeg("dark"), False), (jpeg("right"), True)):
            pipe.steady = steady  # type: ignore[attr-defined]
            pipe.on_jpeg(pipe, picture)

    rig.after_start = deliver
    live.still()
    rig.tick()
    assert live.still() == jpeg("right")


def test_a_still_goes_on_until_the_exposure_is_right(rig: Rig) -> None:  # noqa: F811
    live = options(rig, still=60)
    late: list[threading.Timer] = []

    def deliver() -> None:
        pipe = rig.pipe
        pipe.steady = False  # type: ignore[attr-defined]
        pipe.on_jpeg(pipe, jpeg("dark"))

        def right() -> None:
            pipe.steady = True  # type: ignore[attr-defined]
            pipe.on_jpeg(pipe, jpeg("right"))

        late.append(threading.Timer(0.1, right))
        late[0].start()

    rig.after_start = deliver
    live.still()
    rig.tick()
    late[0].join()
    assert live.still() == jpeg("right")


def test_a_camera_that_does_not_stop_after_a_still_is_stuck(
    rig: Rig,  # noqa: F811
) -> None:
    live = options(rig, still=60)
    picture_soon(rig, jpeg("room"))
    rig.camera_stops = False
    live.still()
    rig.tick()
    assert live.stuck is rig.pipe
    assert live.still() is None


def test_stills_are_off_by_default_and_then_asking_starts_nothing(rig: Rig) -> None:  # noqa: F811
    assert capture.LIVE_STILL == 0
    for _ in range(5):
        assert rig.live.still() is None
        rig.tick(600.0)
    rig.watch()
    rig.frame(jpeg("room"))
    assert rig.live.still() is None  # nor during a viewing
    assert len(rig.pipes) == 1


def test_the_manager_thread_takes_a_still_when_it_is_kicked(rig: Rig) -> None:  # noqa: F811
    live = options(rig, still=60)
    taken = threading.Event()

    def deliver() -> None:
        rig.pipe.steady = True  # type: ignore[attr-defined]
        rig.pipe.on_jpeg(rig.pipe, jpeg("room"))
        taken.set()

    rig.after_start = deliver
    live.start()
    try:
        live.still()
        assert taken.wait(5)
    finally:
        live.shutdown()
    assert not live.thread.is_alive()


@pytest.mark.parametrize("ending", ["deny", "block", "limit"])
def test_the_last_frame_before_a_stop_is_not_shown_later(rig: Rig, ending: str) -> None:  # noqa: F811
    live = options(rig, still=600)
    rig.watch()
    rig.frame(jpeg("pressing Stop"))
    if ending == "limit":
        rig.clock.step(60.0)
    else:
        getattr(live, ending)()
    live.seen()
    live.tick(rig.clock.now)
    assert not live.camera
    assert live.still_jpeg is None
    live.allow("panel")
    assert live.still() is None


def test_time_watched_without_a_limit_does_not_count_against_a_later_one(rig: Rig) -> None:  # noqa: F811
    live = options(rig, max_secs=0)
    cid = rig.watch()
    rig.run(900)
    live.leave(cid)
    rig.run(3)
    assert not live.camera
    assert live.used == 0.0
    live = options(rig, max_secs=300)
    rig.watch()
    assert live.allowed


# ---------- a still that is always ready, or waited for ----------
def test_always_takes_one_each_time_the_last_is_that_old(rig: Rig) -> None:  # noqa: F811
    picture_soon(rig, jpeg("room 1"))
    live = options(rig, still=60, always=True)
    assert len(rig.pipes) == 1  # at once, with nobody asking
    rig.tick(59.0)
    assert len(rig.pipes) == 1
    picture_soon(rig, jpeg("room 2"))
    rig.tick(1.0)
    assert len(rig.pipes) == 2
    assert live.still_soon() == jpeg("room 2")
    assert notice() == "idle"
    live.deny()
    rig.tick(600.0)
    assert len(rig.pipes) == 2
    assert not options(rig, still=0, always=True).still_always


def test_a_viewing_puts_the_next_one_off(rig: Rig) -> None:  # noqa: F811
    picture_soon(rig, jpeg("room"))
    live = options(rig, still=60, always=True, max_secs=0)
    rig.after_start = lambda: None
    rig.watch()
    seen = len(rig.pipes)
    rig.run(200)
    assert len(rig.pipes) == seen
    assert not live.still_want


def test_a_dashboard_that_was_just_opened_waits_for_the_picture(rig: Rig) -> None:  # noqa: F811
    live = options(rig, still=60)
    picture_soon(rig, jpeg("room"))
    got: list[bytes | None] = []
    asking = threading.Thread(target=lambda: got.append(live.still_soon()))
    asking.start()
    until = time.monotonic() + 5
    while not live.still_want and time.monotonic() < until:
        time.sleep(0.01)
    assert got == []
    rig.tick()
    asking.join(5)
    assert got == [jpeg("room")]


def test_nobody_waits_for_a_picture_that_is_not_coming(
    rig: Rig,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(capture, "LIVE_STILL_WAIT", 30.0)
    began = time.monotonic()
    assert options(rig, still=0).still_soon() is None
    live = options(rig, still=60)
    live.deny()
    assert live.still_soon() is None
    live.allow("ha")
    rig.start_error = OSError("no camera")
    live.still()
    rig.tick()
    assert live.still_soon() is None  # it failed: the text picture, and no new try yet
    assert time.monotonic() - began < 5
    monkeypatch.setattr(capture, "LIVE_STILL_WAIT", 0.3)
    rig.tick(100.0)
    assert live.still_soon() is None  # no manager to take it: the wait ends


def test_switched_off_and_on_again_a_new_one_is_taken_at_once(rig: Rig) -> None:  # noqa: F811
    picture_soon(rig, jpeg("room 1"))
    live = options(rig, still=3600, always=True)
    live.deny()
    rig.tick(5.0)
    live.allow("ha")
    picture_soon(rig, jpeg("room 2"))
    rig.tick(1.0)
    assert live.still() == jpeg("room 2")


def test_one_that_failed_is_tried_again_soon(rig: Rig) -> None:  # noqa: F811
    rig.start_error = OSError("no camera")
    live = options(rig, still=3600, always=True)
    assert len(rig.pipes) == 1
    rig.tick(59.0)
    assert len(rig.pipes) == 1
    rig.start_error = None
    picture_soon(rig, jpeg("room"))
    rig.tick(1.0)
    assert live.still() == jpeg("room")


@pytest.mark.parametrize("ask", ["snapshot", "video", "preview"])
def test_a_still_makes_way_for_the_recorder(
    rig: Rig,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    ask: str,
) -> None:
    monkeypatch.setattr(capture, "LIVE_STILL_RUN", 30.0)  # one that is not ended is seen below
    started = time.monotonic()
    live = options(rig, still=60)
    monkeypatch.setattr(rig.rec, "_run", lambda target: None)
    monkeypatch.setattr(rig.rec, "_snapshot", lambda: (_ for _ in ()).throw(OSError("no picture")))
    monkeypatch.setattr(capture, "VIDEO", True)
    answers: list[Any] = []
    call = rig.rec.preview_frame if ask == "preview" else lambda: rig.rec.start(ask)
    asking = threading.Thread(target=lambda: answers.append(call()))

    def recorder_comes() -> None:
        asking.start()
        until = time.monotonic() + 5
        while not live.yielding and time.monotonic() < until:
            time.sleep(0.01)
        assert not live._still_on()

    rig.after_start = recorder_comes
    live.still()
    rig.tick()
    asking.join(5)
    assert time.monotonic() - started < 10
    assert answers == [(503, {}) if ask == "preview" else (True, "")]
    assert live.yielding == 0
    assert not rig.pipe.camera_on


# ---------- a still when somebody moves ----------
@pytest.fixture
def motion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    path = tmp_path / "motion"
    monkeypatch.setattr(capture, "MOTION_FILE", str(path))

    def write(text: str) -> None:
        path.write_text(text)

    return write


def test_movement_takes_a_still_with_no_dashboard_open(
    rig: Rig,  # noqa: F811
    motion: Callable[[str], None],
) -> None:
    motion("1000")
    live = options(rig, still=60, motion=True)
    rig.tick(100.0)
    assert rig.pipes == []  # movement from before the service started
    picture_soon(rig, jpeg("someone"))
    motion("2000")
    rig.tick(1.0)
    assert len(rig.pipes) == 1
    assert live.still() == jpeg("someone")
    assert notice() == "idle"
    rig.tick(300.0)
    assert len(rig.pipes) == 1  # once per start of movement


def test_movement_soon_after_a_still_waits_ten_seconds(
    rig: Rig,  # noqa: F811
    motion: Callable[[str], None],
) -> None:
    options(rig, still=60, motion=True)  # no movement ever yet: no file
    picture_soon(rig, jpeg("room"))
    motion("1")
    rig.tick(1.0)
    motion("2")
    rig.tick(5.0)
    motion("3")
    rig.tick(4.0)
    assert len(rig.pipes) == 1
    rig.tick(1.0)
    assert len(rig.pipes) == 2  # one for both
    rig.tick(30.0)
    assert len(rig.pipes) == 2


def test_movement_takes_nothing_during_a_viewing_switched_off_or_blocked(
    rig: Rig,  # noqa: F811
    motion: Callable[[str], None],
) -> None:
    live = options(rig, still=60, motion=True)
    cid = rig.watch()
    motion("1")
    rig.run(12)
    live.leave(cid)
    rig.run(3)
    rig.tick(20.0)
    assert len(rig.pipes) == 1
    for ending in (live.deny, live.block):
        ending()
        motion(ending.__name__)
        rig.tick(20.0)
        live.allow("panel")
        rig.tick(20.0)
        assert len(rig.pipes) == 1  # nor afterwards, for a movement from before


@pytest.mark.parametrize("given", [{"still": 60}, {"motion": True}, {"still": 0, "motion": True}])
def test_movement_alone_takes_nothing_unless_both_are_set(
    rig: Rig,  # noqa: F811
    motion: Callable[[str], None],
    given: dict[str, Any],
) -> None:
    options(rig, **given)
    motion("5")
    rig.tick(60.0)
    assert rig.pipes == []


def test_the_motion_file_is_the_one_the_bridge_writes() -> None:
    bridge = Path(__file__).resolve().parent.parent / "kiosk" / "ha-kiosk-bridge.py"
    assert f'MOTION_FILE = "{capture.MOTION_FILE}"' in bridge.read_text("utf-8")
