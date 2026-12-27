"""The on-screen overlay for the physical strips (#32): slider service -> bridge -> UI."""

from __future__ import annotations

import json
import threading
import time
import types
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_always_on_load import load_bridge  # noqa: F401  (fixture)
from tests.test_kiosk_every_gang import _gangs

ROOT = Path(__file__).resolve().parent.parent
STRIPS = [
    {"strip": 1, "label": "light.hue", "entity": "light.hue"},
    {"strip": 2, "label": "Hallway", "gang": 1},
    {"strip": 4, "label": "Porch", "gang": 3},
]


@pytest.fixture
def slider(monkeypatch: pytest.MonkeyPatch) -> types.SimpleNamespace:
    monkeypatch.syspath_prepend(str(ROOT / "kiosk"))
    import slider_output  # type: ignore[import-not-found]
    import slider_overlay  # type: ignore[import-not-found]
    import slider_worker  # type: ignore[import-not-found]

    return types.SimpleNamespace(worker=slider_worker, output=slider_output, overlay=slider_overlay)


class Shown(list[tuple[Any, ...]]):
    def __call__(self, *event: Any) -> None:
        self.append(event)


def test_strips_are_described_by_light_or_gang(slider: Any) -> None:
    settings = {
        "SLIDER_TARGET_1": "light.hue",
        "SLIDER_FEED_1": "Lamp power",
        "SLIDER_TARGET_2": "Hallway",
        "SLIDER_TARGET_4": "Porch",
        "SLIDER_GANG_4": "4",
    }
    assert slider.overlay.describe(settings, [1, 2, 4]) == STRIPS


@pytest.mark.parametrize(("value", "on"), [(None, True), ("1", True), ("0", False), ("Off", False)])
def test_the_overlay_can_be_turned_off(slider: Any, value: str | None, on: bool) -> None:
    assert slider.overlay.enabled({} if value is None else {"SLIDER_OVERLAY": value}) is on


def test_gestures_report_touch_slide_and_tap(slider: Any) -> None:
    shown, loads = Shown(), slider.worker.MockLoads([0, 400])
    output = slider.output.GestureOutput(loads, shown)
    worker = slider.worker.Worker(
        loads, slot_map={2: 2, 4: 1}, touched=lambda strip: shown(strip, "touch")
    )
    worker.submit = output.apply
    for now, *events in (
        (1.0, (47, 2), (57, 5), (54, 400)),
        (1.2, (54, 600)),
        (1.4, (57, -1)),
        (2.0, (47, 4), (57, 6), (54, 500)),
        (2.1, (57, -1)),
        (3.0, (47, 3), (57, 7), (54, 500)),  # a strip without a target
        (3.1, (57, -1)),
    ):
        for code, value in events:
            worker.feed(now, 3, code, value)
        worker.feed(now, 0, 0, 0)
    assert shown == [(2, "touch"), (2, "slide", 602), (1, "touch"), (1, "tap")]


def test_a_second_finger_does_not_move_the_overlay(slider: Any) -> None:
    shown = Shown()
    worker = slider.worker.Worker(slider.worker.MockLoads([0, 0]), touched=shown)
    for code, value in ((47, 1), (57, 5), (47, 2), (57, 6)):
        worker.feed(1.0, 3, code, value)
    assert shown == [(1,)]


def test_a_rejected_command_is_shown(slider: Any) -> None:
    class Broken:
        def toggle(self, _strip: int) -> None:
            raise ValueError("Bulbs are unavailable in Home Assistant.")

    shown, done = Shown(), threading.Event()
    live = slider.output.LiveOutput(
        Broken(), lambda _text: None, show=lambda *e: (shown(*e), done.set())
    )
    live.submit((1, 5, None))
    assert done.wait(5)
    live.close()
    assert shown == [(1, "error")]


def test_a_dead_bridge_never_holds_up_the_strips(slider: Any) -> None:
    release, reports, posted = threading.Event(), [], []

    def post(event: dict[str, Any]) -> None:
        posted.append(event["level"])
        release.wait(5)
        raise OSError("connection refused")

    feed = slider.overlay.OverlayFeed(STRIPS, post, reports.append, sleep=lambda _s: None)
    feed.show(2, "slide", 0)
    while not posted:
        time.sleep(0.001)
    started = time.monotonic()
    for level in range(1, 50):
        feed.show(2, "slide", level)
    assert time.monotonic() - started < 1
    release.set()
    deadline = time.monotonic() + 5
    while len(posted) < 2 and time.monotonic() < deadline:
        time.sleep(0.001)
    assert posted == [0, 49]  # only the newest one is worth showing
    feed.close()
    assert len(reports) == 1


@pytest.fixture
def server(load_bridge: Any, socket_enabled: None) -> Iterator[Any]:  # noqa: F811
    """The bridge's real HTTP server on a free port."""
    bridge = load_bridge(_gangs())
    bridge.StripFeed.HOLD_SECS = 0.3
    httpd = bridge.ThreadingHTTPServer(("127.0.0.1", 0), bridge.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/strips"

    def call(after: int | None = None, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        with urllib.request.urlopen(  # noqa: S310  (our own http://127.0.0.1 server)
            urllib.request.Request(  # noqa: S310
                url + (f"?after={after}" if after is not None else ""), data, {"X-Kiosk": "1"}
            ),
            timeout=5,
        ) as r:
            return json.load(r)

    yield call
    httpd.shutdown()
    httpd.server_close()
    thread.join(5)


def test_the_ui_waits_and_gets_the_newest_event_with_wired_levels(server: Any) -> None:
    assert server(-1) == {"seq": 0, "event": None}
    assert server(0) == {"seq": 0, "event": None}  # nothing happened: held, then let go

    answers: list[Any] = []
    waiting = threading.Thread(target=lambda: answers.append(server(0)))
    waiting.start()
    server(body={"strip": 4, "kind": "touch", "level": None, "strips": STRIPS})
    waiting.join(5)
    assert answers[0]["seq"] == 1
    event = answers[0]["event"]
    assert (event["strip"], event["kind"]) == (4, "touch")
    assert event["levels"] == {
        "2": {"on": False, "level": 1000, "dims": True},
        "4": {"on": True, "level": 250, "dims": True},
    }

    server(body={"strip": 4, "kind": "slide", "level": 500, "strips": STRIPS})
    assert server(1)["event"]["level"] == 500


def test_a_malformed_event_is_refused(server: Any) -> None:
    with pytest.raises(urllib.error.HTTPError) as err:
        server(body={"strip": 1})
    assert err.value.code == 400
    assert server(-1)["event"] is None


def test_the_overlay_module_is_in_the_bundle() -> None:
    script = (ROOT / "scripts" / "build-bundle.sh").read_text(encoding="utf-8")
    assert "kiosk/slider_overlay.py" in script
