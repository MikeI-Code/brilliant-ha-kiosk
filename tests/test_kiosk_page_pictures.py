"""What is seen of a page is a picture of it, and what is out of sight is not drawn.

On the i.MX6 panels every drawing command takes about half a millisecond. A page was 50 to 400 of
them, drawn anew for every step of a swipe or a scroll: 7 to 8 pictures a second, or one.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests.test_kiosk_hardening import ROOT, _functions, _node


def _qml(name: str) -> str:
    return (ROOT / "native" / name).read_text(encoding="utf-8")


def _in_view(top: float, height: float, scrolled: float, window: float) -> Any:
    return _node(f"""
      {_functions("Theme.qml", "inView")}
      process.stdout.write(JSON.stringify(inView({top}, {height}, {scrolled}, {window})));
    """)


@pytest.mark.parametrize(
    ("top", "scrolled", "expected"),
    [
        (0, 0, True),
        (900, 0, True),  # in the window
        (1100, 0, True),  # a quarter of a window below it: there before it scrolls into sight
        (1249, 0, True),
        (1250, 0, False),
        (5000, 0, False),
        (0, 449, True),  # its lower edge is still a quarter of a window above
        (0, 451, False),
        (5000, 4000, True),
        (5000, 6000, False),
    ],
)
def test_only_what_is_in_or_near_the_window_counts_as_in_view(
    top: float, scrolled: float, expected: bool
) -> None:
    assert _in_view(top, 200, scrolled, 1000) is expected


def test_a_tile_out_of_sight_is_switched_off_and_keeps_its_place() -> None:
    """The tile, so that a camera tile out of sight loads nothing; its Loader stays in the Flow."""
    qml = _qml("Page.qml")
    tile = qml[qml.index("model: sec.s.items || []") :]
    tile = tile[: tile.index("Component.onCompleted")]
    assert "readonly property real fromTop: y + flow.y + sec.y + body.y" in tile
    in_view = "Theme.inView(fromTop, height, page.scrolled, page.height)"
    assert f"readonly property bool inView: {in_view}" in tile
    binding = 'Binding { target: place.item; property: "visible"; value: place.inView; '
    assert binding + "when: place.item !== null }" in tile
    assert "visible: shown" in tile  # what takes it out of the layout stays what it was
    assert tile.count("visible:") == 1


def test_a_favorite_is_only_its_card_until_it_comes_near_the_window() -> None:
    qml = _qml("MusicPage.qml")
    favorite = qml[qml.index("model: modelData.items") :]
    assert "readonly property real fromTop: y + grid.y + group.y + body.y" in favorite
    # where it is on the page is only known once the group and its grid have been laid out
    assert re.search(
        r"readonly property bool near: grid\.placed && group\.placed\s+"
        r"&& Theme\.inView\(fromTop, height, page\.scrolled, page\.height\)",
        favorite,
    )
    assert "readonly property bool makeNow: near && !Panel.sliding" in favorite
    assert "onMakeNowChanged: if (makeNow) made = true" in favorite  # made once, then kept
    rest = favorite[favorite.index("Loader {") : favorite.index("MouseArea { id: fm")]
    assert re.search(r"active: fav\.made\s+visible: fav\.near", rest)
    assert (
        "Picture { anchors.fill: parent; keep: true; from: page.pic(modelData.thumbnail) }" in rest
    )
    # the card itself is no clip any more: each clip is drawn apart from everything else
    card = favorite[favorite.index("id: fav") : favorite.index("Loader {")]
    assert "clip:" not in card
    assert favorite.count("clip: true") == 1  # the thumbnail, which crops its picture
    group = qml[qml.index("id: group") : qml.index("model: modelData.items")]
    assert "function onPositioningComplete() { group.placed = true; }" in group
    assert re.search(r"id: grid\s.*?onPositioningComplete: placed = true", group, re.DOTALL)


def _favorites(steps: str) -> Any:
    return _node(f"""
      var Panel = {{ sliding: false }}, favWaiting = null, favorites = "none";
      {_functions("MusicPage.qml", "showFavorites")}
      {steps}
      process.stdout.write(JSON.stringify([favorites, favWaiting]));
    """)


def test_favorites_that_come_during_a_swipe_wait_until_the_pages_stand_still() -> None:
    """Making a hundred cards takes an i.MX6 some tenths of a second, in which nothing moves."""
    assert _favorites('showFavorites(["a"]);') == [["a"], None]
    swiped = 'Panel.sliding = true; showFavorites(["a"]);'
    assert _favorites(swiped) == ["none", ["a"]]
    assert _favorites(swiped + 'showFavorites(["b"]);') == ["none", ["b"]]  # the newest count
    assert _favorites(swiped + "Panel.sliding = false; showFavorites(favWaiting);") == [["a"], None]
    qml = _qml("MusicPage.qml")
    waits = "if (!Panel.sliding && page.favWaiting) page.showFavorites(page.favWaiting);"
    assert f"function onSlidingChanged() {{ {waits} }}" in qml
    assert "page.showFavorites(out);" in qml
    assert "page.favorites = out" not in qml


# ---------- Picture.qml ----------
def _picture(steps: str, **start: Any) -> Any:
    """The picture's own functions with stand-ins: what it has done and how it stands."""
    state = {"visible": True, "keep": False, "go": False, "from": "", "front": -1, **start}
    return _node(f"""
      var did = [], Image = {{ Ready: 1, Error: 3 }}, Panel = {{ sliding: false }}, Window = {{ height: 1280 }};
      var visible = {str(state["visible"]).lower()}, keep = {str(state["keep"]).lower()};
      var go = {str(state["go"]).lower()}, from = {state["from"]!r}, front = {state["front"]};
      var loading = -1, shown = "", y = 0, there = true, Ha = {{ mayAsk: () => there }};
      var turn = {{ running: false, interval: 0, start: function () {{ this.running = true; did.push("wait " + this.interval); }},
                   stop: function () {{ if (this.running) did.push("stop"); this.running = false; }} }};
      function side(name) {{ var v = ""; return {{ get source() {{ return v; }},
        set source(s) {{ if (s !== v) did.push(name + (s ? " loads " + s : " let go")); v = s; }} }}; }}
      var a = side("a"), b = side("b"), fade = {{ restart: function () {{ did.push("fade in"); }} }};
      function mapToItem() {{ return {{ y: y }}; }}
      function failed() {{ did.push("failed"); }}
      {_functions("Picture.qml", "turnAfter", "arm", "load", "arrived")}
      {steps}
      process.stdout.write(JSON.stringify({{ did: did, go: go, front: front, shown: shown }}));
    """)


@pytest.mark.parametrize(
    ("down", "expected"), [(0, 0), (-50, 0), (320, 225), (640, 450), (1280, 900), (5000, 900)]
)
def test_pictures_take_their_turns_from_the_top_of_the_screen_down(
    down: int, expected: int
) -> None:
    done = _node(f"""
      {_functions("Picture.qml", "turnAfter")}
      process.stdout.write(JSON.stringify([turnAfter({down}, 1280), turnAfter({down}, 0)]));
    """)
    assert done == [expected, 0]


def test_a_picture_in_sight_waits_for_its_turn_and_only_then_loads() -> None:
    done = _picture("y = 640; arm(); load();", **{"from": "x.jpg"})
    assert done == {"did": ["wait 451"], "go": False, "front": -1, "shown": ""}
    done = _picture("arm(); go = true; load(); arrived(0, Image.Ready);", **{"from": "x.jpg"})
    assert done["did"] == ["wait 1", "a loads x.jpg", "fade in"]
    assert (done["front"], done["shown"]) == (0, "x.jpg")


def test_no_picture_begins_to_load_while_the_pages_are_swiped() -> None:
    swiped = "Panel.sliding = true; arm(); go = true; load();"
    assert _picture(swiped, **{"from": "x.jpg"})["did"] == []
    stood = swiped + "Panel.sliding = false; arm(); load();"
    assert _picture(stood, **{"from": "x.jpg"})["did"] == ["a loads x.jpg"]
    # one that was waiting for its turn stops waiting, and waits anew when they stand again
    begun = "arm(); Panel.sliding = true; arm(); Panel.sliding = false; arm();"
    assert _picture(begun, **{"from": "x.jpg"})["did"] == ["wait 1", "stop", "wait 1"]


def test_a_picture_waits_until_home_assistant_has_its_camera_and_the_old_one_stays() -> None:
    steps = """go = true; load(); arrived(0, Image.Ready); did = [];
               there = false; from = "y.jpg"; load(); did.push("front " + front);
               there = true; load();"""
    assert _picture(steps, **{"from": "x.jpg"})["did"] == ["front 0", "b loads y.jpg"]
    assert "function onStatesLoaded() { Qt.callLater(pic.load); }" in _qml("Picture.qml")


def test_a_picture_that_is_there_stays_while_its_page_is_swiped_away() -> None:
    there = (
        "go = true; load(); arrived(0, Image.Ready); did = []; Panel.sliding = true; arm(); load();"
    )
    done = _picture(there, **{"from": "x.jpg"})
    assert (done["did"], done["front"], done["go"]) == ([], 0, True)


def test_the_next_still_loads_behind_the_one_that_shows_and_then_takes_its_place() -> None:
    steps = """go = true; load(); arrived(0, Image.Ready); did = [];
               from = "y.jpg"; load(); did.push("front " + front); arrived(1, Image.Ready);"""
    done = _picture(steps, **{"from": "x.jpg"})
    assert done["did"] == ["b loads y.jpg", "front 0", "a let go"]  # no fade: nothing went blank
    assert (done["front"], done["shown"]) == (1, "y.jpg")
    # and back into the first one for the still after that
    again = steps + 'did = []; from = "z.jpg"; load(); arrived(0, Image.Ready);'
    assert _picture(again, **{"from": "x.jpg"})["did"] == ["a loads z.jpg", "b let go"]


def test_one_that_was_overtaken_or_failed_changes_nothing_on_screen() -> None:
    steps = """go = true; load(); arrived(0, Image.Ready); did = [];
               from = "y.jpg"; load(); arrived(0, Image.Ready); arrived(1, Image.Error);"""
    done = _picture(steps, **{"from": "x.jpg"})
    assert done["did"] == ["b loads y.jpg", "failed"]
    assert done["front"] == 0  # the old still stays


def test_out_of_sight_a_camera_still_is_let_go_and_album_art_stays() -> None:
    gone = "go = true; load(); arrived(0, Image.Ready); did = []; visible = false; arm(); load();"
    still = _picture(gone, **{"from": "x.jpg"})
    assert (still["did"], still["go"], still["front"]) == (["a let go"], False, -1)
    art = _picture(gone, **{"from": "x.jpg", "keep": True})
    assert (art["did"], art["go"], art["front"]) == ([], True, 0)


def test_a_picture_without_an_address_shows_nothing() -> None:
    assert _picture("arm(); go = true; load();")["did"] == []
    gone = 'go = true; load(); arrived(0, Image.Ready); did = []; from = ""; load();'
    assert _picture(gone, **{"from": "x.jpg"})["did"] == ["a let go"]


def test_the_pictures_of_the_pages_all_wait_their_turn() -> None:
    camera = _qml("CameraTile.qml")
    assert camera.count("Picture {") == 1
    assert "Image {" not in camera
    assert "cache: false" in camera  # a still is never the one of last time
    assert "wanted: Qt.size(width, 0)" in camera
    assert "Picture { anchors.fill: parent; keep: true; from: t.art }" in _qml("MediaTile.qml")
    music = _qml("MusicPage.qml")
    art = "Picture { anchors.fill: parent; keep: true; from: page.pic(page.a.entity_picture) }"
    assert art in music
    assert "Image {" not in music
    assert "onMovingChanged: Panel.sliding = moving" in _qml("main.qml")
    assert "property bool sliding: false" in _qml("Panel.qml")


def test_a_camera_of_the_security_page_out_of_sight_is_switched_off() -> None:
    qml = _qml("SecurityPage.qml")
    spot = qml[qml.index("id: spot") :]
    assert "readonly property real fromTop: y + parent.y + parent.parent.y + body.y" in spot
    assert "visible: Theme.inView(spot.fromTop, height, page.scrolled, page.height)" in spot
    assert "width: (body.width - Theme.gap) / 2; height: cam.height" in spot  # it keeps its place


def _picture_is_live(steps: str) -> Any:
    """The answers of the picture's `live` rule for a list of (on screen, moving, pictured)."""
    qml = _qml("main.qml")
    rule = re.search(
        r"^ +live: (slot\.onScreen && !\(pages\.moving && slot\.pictured\))$", qml, re.M
    )
    assert rule
    return _node(f"""
      var out = [];
      {steps}.forEach(function (c) {{
        var slot = {{ onScreen: c[0], pictured: c[2] }}, pages = {{ moving: c[1] }};
        out.push({rule.group(1)});
      }});
      process.stdout.write(JSON.stringify(out));
    """)


def test_the_picture_follows_a_page_that_stands_and_stays_as_it_is_while_pages_are_swiped() -> None:
    cases = "[[true,false,true],[true,true,true],[false,false,true],[false,true,true]]"
    assert _picture_is_live(cases) == [True, False, False, False]


def test_a_page_that_never_stood_on_the_screen_is_drawn_while_it_comes_in() -> None:
    """It has no picture yet. Off screen none is taken: Qt does not keep one up to date there."""
    cases = "[[true,true,false],[true,false,false],[false,true,false],[false,false,false]]"
    assert _picture_is_live(cases) == [True, True, False, False]


def _pauses(steps: str) -> Any:
    """The times (ms) at which the pages count as paused, for [time, contentX] steps of a swipe."""
    qml = _qml("main.qml")
    body = re.search(r"onContentXChanged: \{\n(.*?)\n        \}\n", qml, re.DOTALL)
    assert body
    assert "Timer { id: pause; interval: 100; onTriggered: pages.paused = pages.moving }" in qml
    return _node(f"""
      var Theme = {{ u: 2 }}, contentX = 0, pausedAt = 0, paused = false, due = null, now = 0, out = [];
      var pause = {{ restart() {{ due = now + 100; }} }};
      function step() {{ {body.group(1)} }}
      var steps = {steps};
      for (now = 0; now < 1000; now++) {{
        if (due === now) {{ due = null; paused = true; out.push(now); }}
        steps.forEach(function (s) {{ if (s[0] === now) {{ contentX = s[1]; step(); }} }});
      }}
      process.stdout.write(JSON.stringify([out, paused]));
    """)


def test_a_swipe_pauses_when_it_stops_and_not_while_it_moves() -> None:
    # 720 pixels in 0.22 s, a step for every frame: one pause, 0.1 s after the last step.
    swipe = "Array.from({length: 12}, (_, i) => [20 * (i + 1), 60 * (i + 1)])"
    assert _pauses(swipe) == [[340], True]


def test_a_finger_that_rests_halfway_and_trembles_counts_as_a_pause_once() -> None:
    held = "[[10,200],[20,360],[60,362],[90,359],[150,361],[300,363],[500,358]]"
    assert _pauses(held) == [[120], True]
    # and once more after it moved on
    assert _pauses("[[10,200],[20,360],[300,420],[320,480]]") == [[120, 420], True]


def test_each_pause_takes_the_pictures_of_the_pages_in_sight_once_more() -> None:
    qml = _qml("main.qml")
    assert "id: picture" in qml[qml.index("ShaderEffectSource {") :][:60]
    paused = "if (pages.paused && slot.onScreen) picture.scheduleUpdate();"
    assert f"function onPausedChanged() {{ {paused} }}" in qml


def test_a_page_shows_as_a_picture_of_itself() -> None:
    qml = _qml("main.qml")
    slot = qml[qml.index("delegate: Item {") : qml.index("Component { id: gridPage")]
    assert "readonly property Item item: loader.item" in slot  # tapTab scrolls the page itself
    picture = slot[slot.index("ShaderEffectSource {") :]
    # While the page itself scrolls it is drawn as it is: its picture would change with every step,
    # and the picture and then the screen are two drawing passes for each.
    assert re.search(
        r"sourceItem: loader\s+hideSource: !slot\.scrolling\s+"
        r"visible: slot\.onScreen && !slot\.scrolling\n",
        picture,
    )
    scrolling = "loader.item !== null && loader.item.moving === true"
    assert f"readonly property bool scrolling: {scrolling}" in slot
    loader = slot[slot.index("Loader {") : slot.index("ShaderEffectSource {")]
    assert "visible: slot.onScreen" in loader  # off screen its timers and camera pictures rest
    # "pictured" once it has stood there complete, and never before
    took = slot[slot.index("property bool pictured: false") : slot.index("Loader {")]
    assert "onTriggered: slot.pictured = true" in took
    assert (
        "running: slot.onScreen && !pages.moving && loader.status === Loader.Ready && !slot.pictured"
        in took
    )


# ---------- what comes when the page is gone ----------
def test_a_picture_on_a_page_that_is_deleted_out_of_sight_is_left_alone() -> None:
    """Qt says that it is visible while it takes the page apart. Its id is null then."""
    found = re.search(r"^    onVisibleChanged: (.*?)\s*(?://.*)?$", _qml("Picture.qml"), re.M)
    assert found
    script = "process.stdout.write(JSON.stringify([null, {}].map(function (pic) { var n = 0;"
    script += f" function arm() {{ n++; }} {found[1]}; return n; }})));"
    assert _node(script) == [0, 1]


@pytest.mark.parametrize(
    ("file", "function", "name"),
    [("Hero.qml", "loadForecast", "hero"), ("WeatherPage.qml", "load", "wp")],
)
@pytest.mark.parametrize("days", [0, 2])
def test_a_forecast_that_comes_when_the_page_is_gone_is_dropped(
    file: str, function: str, name: str, days: int
) -> None:
    done = _node(f"""
      var asked = [], weatherEntity = "weather.a", {name} = {{}};
      var Ha = {{ getForecast: function (e, type, cb) {{ asked.push(cb); }} }};
      var list = [{{ datetime: "2027-01-01" }}, {{ datetime: "2027-01-02" }}].slice(0, {days});
      {_functions(file, function)}
      function answer() {{ while (asked.length) asked.shift()(list); }}
      {function}(); answer(); var there = Object.keys({name}).length;
      {function}(); {name} = null; answer();
      process.stdout.write(JSON.stringify(there));
    """)
    assert done == 2
