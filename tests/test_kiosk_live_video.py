"""The full-screen camera view keeps its live video going: another picture size, a stream that fails,
stops or ends, and a slow network. Plain pytest; the view's JavaScript runs in Node.
"""

from __future__ import annotations

import itertools
import json
import re
from typing import Any

import pytest

from tests.test_kiosk_hardening import ROOT, _functions, _node

DOORBELL = (ROOT / "native" / "Doorbell.qml").read_text(encoding="utf-8")
STAGE = DOORBELL[
    DOORBELL.index("id: stage") : DOORBELL.index("    Label {", DOORBELL.index("id: imgB"))
]


def test_each_size_of_picture_has_an_i350_decoder_of_its_own() -> None:
    """Measured on an i350: v4l2h264dec stops for good when the picture changes size."""
    match = re.search(
        r"readonly property string v4l2Decoder: (\{.*?^    \})$", DOORBELL, re.M | re.S
    )
    assert match, "v4l2Decoder not found"
    chain = str(_node(f"console.log(JSON.stringify((() => {match.group(1)})()))"))
    head, *paths = re.split(r" (?=path\d::element)", chain.removesuffix(" ! "))
    assert head == f"switchbin num-paths={len(paths)}"
    ranges = []
    for i, path in enumerate(paths):
        found = re.fullmatch(
            rf'path{i}::element="v4l2h264dec capture-io-mode=dmabuf"'
            rf' path{i}::caps="video/x-h264,height=\(int\)\[(\d+),(\d+)\]"',
            path,
        )
        assert found, path
        ranges.append((int(found[1]), int(found[2])))
    assert ranges[0][0] == 1
    assert ranges[-1][1] >= 2160
    assert all(a[1] + 1 == b[0] for a, b in itertools.pairwise(ranges))
    # The usual sizes, 16:9 and square: no two of them share a decoder.
    for sizes in ((270, 360, 540, 720, 1080, 1440), (360, 480, 720, 1080, 1440)):
        used = [next(r for r in ranges if r[0] <= lines <= r[1]) for lines in sizes]
        assert len(set(used)) == len(sizes)


@pytest.mark.parametrize(("closed", "players"), [(False, 2), (True, 1)])
def test_a_stream_that_fails_is_tried_again_while_the_view_is_open(
    closed: bool, players: int
) -> None:
    on_error = re.search(r"onError: (\{.*\})\n", DOORBELL)
    retry = re.search(r"id: videoRetry; interval: \d+; onTriggered: (.*) \}\n", DOORBELL)
    assert on_error
    assert retry
    out: Any = _node(f"""
      var made = 0, live = "", camera = "", active = false, errorString = "Not found";
      console.log = function () {{}};
      function timer(run) {{ return {{ on: false, start() {{ this.on = true; }}, restart() {{ this.on = true; }},
        stop() {{ this.on = false; }}, fire() {{ if (this.on) {{ this.on = false; run(); }} }} }}; }}
      var video = null, videoLoader = {{ set active(on) {{
        if (on && !video) {{ made++; video = {{ play() {{}}, stop() {{}} }}; }} else if (!on) video = null; }} }};
      var Ha = {{ ring() {{ return {{ stream: "" }}; }} }}, link = {{ source: "" }}, pipeline = () => "";
      {_functions("Doorbell.qml", "startVideo")}
      {_functions("Doorbell.qml", "stopVideo")}
      var db = {{ get active() {{ return active; }}, get live() {{ return live; }}, startVideo, stopVideo }};
      var videoStart = timer(startVideo), videoRetry = timer(function () {{ {retry[1]} }});
      active = true; live = "rtsp://x"; videoStart.start(); videoStart.fire();
      (function () {on_error[1]})();
      if ({json.dumps(closed)}) {{ active = false; stopVideo(); live = ""; }}
      videoRetry.fire(); videoStart.fire();
      process.stdout.write(JSON.stringify(made));""")
    assert out == players


@pytest.mark.parametrize(
    ("answer", "waited", "shown"),
    [
        ("true", 300, True),
        ("false", 5000, False),
        ("false", 29000, False),  # no key frame yet: the still stays
        ("false", 31000, True),  # so green that it can't be told from an empty one
        ("null", 5000, False),
        ("null", 7000, True),  # no copy can be made here: live after all
    ],
)
def test_live_video_shows_only_once_it_has_a_real_picture(
    answer: str, waited: int, shown: bool
) -> None:
    out: Any = _node(f"""
      console.log = function () {{}};
      var video = {{}}, decoding = true, settled = false, decodingSince = Date.now() - {waited}, again = 0;
      var settleTimer = {{ restart() {{ again++; }} }};
      var pictureCheck = {{ check(item, done) {{ done({answer}); }} }};
      function hold() {{}}
      {_functions("Doorbell.qml", "checkPicture")}
      checkPicture();
      process.stdout.write(JSON.stringify([settled, again]));""")
    assert out == [shown, 0 if shown else 1]


def test_the_view_loads_a_still_only_when_there_is_a_new_one() -> None:
    out: Any = _node(f"""
      var tick = 0, camera = "camera.gate", taken = 0, stillAt = 0, loads = 0, seen = [], warm = 0;
      var frontIsA = true, imgA = {{}}, imgB = {{ set source(u) {{ loads++; }} }};
      var there = true, Ha = {{ mayAsk: () => there, stillTaken() {{ return taken; }}, keepWarm() {{ warm++; }} }}, camUrl = function () {{ return "u"; }};
      {_functions("Doorbell.qml", "load")}
      function run(n) {{ for (var i = 0; i < n; i++) load(); seen.push(loads); }}
      run(3);                                  // when it was taken is not known: load it every time
      taken = 1000; run(1); stillAt = 1000; run(5);
      taken = 31000; run(1); stillAt = 31000; run(5);
      taken = 61000; there = false; run(5); there = true; run(1);      // Home Assistant was without the camera
      process.stdout.write(JSON.stringify([seen, tick, warm]));""")
    assert out == [[3, 4, 4, 5, 5, 5, 6], 21, 7]


def test_a_stream_that_stops_sending_is_opened_again() -> None:
    """The last picture must not stay up, marked LIVE: first it gets its age, then a new try."""
    assert "readonly property bool playing: decoding && settled && !stalled\n" in DOORBELL
    assert "readonly property bool stalled: idle >= 4\n" in DOORBELL
    out: Any = _node(f"""
      console.log = function () {{}};
      var opened = 0, idle = 0, lastPosition = -1, settled = true, video = {{ position: 0 }};
      var stopVideo = function () {{}}, videoStart = {{ start() {{ opened++; idle = 0; lastPosition = -1; }} }};
      var playing = false, live = "rtsp://x", link = {{ source: "" }};
      {_functions("Doorbell.qml", "hold")}
      {_functions("Doorbell.qml", "watch")}
      var seen = [];
      for (var s = 0; s < 60; s++) {{ video.position += 1000; watch(); }}
      seen.push([idle, opened]);                      // it plays
      for (s = 0; s < 4; s++) watch();
      seen.push([idle, opened]);                      // stalled
      video.position += 1000; watch();
      seen.push([idle, opened]);                      // and on
      for (s = 0; s < 10; s++) watch();
      seen.push([idle, opened]);                      // opened again
      settled = false;
      for (s = 0; s < 30; s++) watch();
      seen.push(opened);                              // a camera that wakes up gets longer
      watch(); seen.push(opened);
      process.stdout.write(JSON.stringify(seen));""")
    assert out == [[0, 0], [4, 0], [0, 0], [0, 1], 1, 2]
    assert "idle = 0; lastPosition = -1;" in _functions("Doorbell.qml", "startVideo")


def test_the_wait_for_the_first_picture_does_not_count_as_a_stall() -> None:
    """Seen on two panels: the picture was ready after 12.6 s, and the stream was thrown away at 12.9 s."""
    out: Any = _node(f"""
      console.log = function () {{}};
      var decoding = true, settled = false, decodingSince = Date.now(), opened = 0, playing = false;
      var idle = 12, lastPosition = 0, video = {{ position: 0 }};
      var heldAt = 0, held = {{ scheduleUpdate() {{}} }};
      var stopVideo = function () {{}}, videoStart = {{ start() {{ opened++; }} }}, settleTimer = {{ restart() {{}} }};
      var pictureCheck = {{ check(item, done) {{ done(true); }} }};
      {_functions("Doorbell.qml", "checkPicture")}
      {_functions("Doorbell.qml", "hold")}
      {_functions("Doorbell.qml", "watch")}
      checkPicture(); watch();
      process.stdout.write(JSON.stringify([settled, opened, idle]));""")
    assert out == [True, 0, 1]


def test_a_stream_that_ends_without_an_error_is_tried_again() -> None:
    assert (
        "if (playbackState === MediaPlayer.StoppedState && !stopping) videoRetry.restart();"
        in DOORBELL
    )
    # but not when the view itself stops it
    assert "function stop() { stopping = true; player.stop();" in DOORBELL


def test_the_last_live_picture_is_copied_while_the_video_plays() -> None:
    out: Any = _node(f"""
      console.log = function () {{}};
      var idle = 0, lastPosition = -1, settled = true, playing = false, heldAt = 0, copies = 0;
      var video = {{ position: 0 }}, held = {{ scheduleUpdate() {{ copies++; }} }};
      var stopVideo = function () {{}}, videoStart = {{ start() {{}} }};
      {_functions("Doorbell.qml", "hold")}
      {_functions("Doorbell.qml", "watch")}
      var seen = [];
      function run(n, moves) {{ for (var i = 0; i < n; i++) {{ if (moves) video.position++; watch(); }} seen.push(copies); }}
      run(5, true);                         // not on screen yet: maybe an empty picture
      playing = true; run(5, true);
      run(3, false);                        // stalled: the last picture once more, then no more copies
      playing = false; run(5, true);
      process.stdout.write(JSON.stringify([seen, heldAt > 0]));""")
    assert out == [[0, 5, 7, 7], True]


def test_the_first_live_picture_is_copied_at_once() -> None:
    """Seen on a panel: a stream that broke off 0.4 s after it brought the old still back."""
    out: Any = _node(f"""
      console.log = function () {{}};
      var decoding = true, settled, decodingSince = Date.now(), heldAt, idle = 0, copies, answer;
      var video = {{}}, held = {{ scheduleUpdate() {{ copies++; }} }}, settleTimer = {{ restart() {{}} }};
      var pictureCheck = {{ check(item, done) {{ done(answer); }} }};
      {_functions("Doorbell.qml", "hold")}
      {_functions("Doorbell.qml", "checkPicture")}
      var seen = [];
      [[true, 0], [false, 0], [null, 7000]].forEach(function (c) {{    // a picture, none yet, cannot tell
        answer = c[0]; decodingSince = Date.now() - c[1]; settled = false; heldAt = 0; copies = 0;
        checkPicture(); seen.push([settled, copies, heldAt > 0]);
      }});
      process.stdout.write(JSON.stringify(seen));""")
    assert out == [[True, 1, True], [False, 0, False], [True, 0, False]]


def test_the_last_live_picture_is_shown_instead_of_an_older_still() -> None:
    """A still of a battery camera can be hours old."""
    assert (
        "readonly property bool holding: active && !playing && heldAt > 0 && heldAt >= stillAt\n"
        in DOORBELL
    )
    held = STAGE[STAGE.index("ShaderEffectSource {") :]
    held = held[: held.index("\n    }\n")]
    assert "visible:" not in held  # what is not drawn is not copied
    assert "z: db.holding ? 1 : -1" in held
    assert "sourceItem: videoLoader; live: false" in held
    assert "stillAt = Ha.stillTaken(camera)" in _functions("Doorbell.qml", "swapIfReady")
    assert "heldAt = 0; stillAt = 0;" in _functions("Doorbell.qml", "open")


def test_a_ring_camera_without_a_still_gets_no_stream_nobody_watches() -> None:
    """A stream brings a still back for some cameras, never for Ring's: it only takes from the video."""
    tile = (ROOT / "native" / "CameraTile.qml").read_text(encoding="utf-8")
    out: Any = _node(f"""
      var _warm = {{}}, asked = [], states = {{}}, stillTime = () => 5;
      function keepWarm(id) {{ asked.push(id); }}
      function ring(id) {{ return {{ still: "", stream: id === "camera.gate" ? "rtsp://x" : "", activity: "" }}; }}
      {_functions("Ha.qml", "stillFailed")}
      {_functions("Ha.qml", "stillTaken")}
      ["camera.gate", "camera.crib", "camera.crib"].forEach(stillFailed);
      process.stdout.write(JSON.stringify([asked, stillTaken("camera.gate"), stillTaken("camera.crib") > 1e12]));""")
    assert out == [["camera.crib"], 5, True]
    assert "t.warm = !Ha.ring(t.entity).stream; Ha.stillFailed(t.entity);" in tile


def test_a_tile_without_a_still_gets_a_picture_from_the_cameras_stream() -> None:
    """A CuboAI camera gives Home Assistant a still only while somebody watches it."""
    out: Any = _node(f"""
      var tick = 0, warm = false, own = false, shot = "", shotAt = 0, asking = false, notBefore = 0, t = globalThis;
      var entity = "camera.crib", address = "rtsp://h:1/x", now = 1e12, sent = [], out = [], last;
      Date.now = () => now;
      var Panel = {{ liveUrl: () => address }};
      var Ha = {{ ring: () => ({{ stream: "" }}), answered: () => true, stillFailed: () => out.push("warm") }};
      function XMLHttpRequest() {{ this.open = this.setRequestHeader = () => 0;
        this.send = (w) => {{ sent.push(JSON.parse(w)); last = this; }}; }}
      function answer(status, a) {{ last.status = status; last.responseText = JSON.stringify(a);
        last.onreadystatechange(); }}
      {
        _functions("CameraTile.qml", "still", "warmUp", "failed")
        .replace("function still", "still = function")
        .replace("function warmUp", "warmUp = function")
        .replace("function failed", "failed = function")
    }
      for (var k = 1; k < 4; k++) {{          // three minutes
        failed(); still(); still(); out.push(own, sent.length);
        answer(200, {{ ok: true, key: "k" + k, age: 7 }}); out.push(shot.slice(-3), now - shotAt); now += 60000;
      }}
      failed(); out.push(own);                // a picture that did not load: the next one comes by itself
      for (k = 0; k < 3; k++) {{               // no answer: Home Assistant's turn for a minute
        still(); answer(k ? 200 : 503, {{ ok: false }}); out.push(own, shot.slice(-3)); failed(); out.push(own);
        now += 60000; failed(); out.push(own);
      }}
      address = ""; still(); out.push(own, sent.length);      // its stream is gone: Home Assistant's turn
      failed(); still(); out.push(own, sent.length);
      process.stdout.write(JSON.stringify([sent[0], out]));""")
    assert out[0] == {"camera": "camera.crib", "address": "rtsp://h:1/x"}
    assert out[1] == [
        *(x for k in (1, 2, 3) for x in (True, k, f"?k{k}", 7000)),
        True,
        *([False, "?k3", "warm", False, True] * 3),
        *(False, 6),
        *("warm", False, 6),
    ]


def test_the_tiles_load_no_stills_under_the_live_view() -> None:
    """On a slow network they would take from the video."""
    tile = (ROOT / "native" / "CameraTile.qml").read_text(encoding="utf-8")
    panel = (ROOT / "native" / "Panel.qml").read_text(encoding="utf-8")
    assert "    onActiveChanged: Panel.cameraOpen = active\n" in DOORBELL
    assert "    property bool cameraOpen: false" in panel
    assert "running: t.visible && !Panel.cameraOpen && t.pic" in tile
