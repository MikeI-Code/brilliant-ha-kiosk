"""The Music page fetches its favourites, and their artwork, only while it is on screen.

All pages stay loaded, on a sleeping panel too. Fetching at every reconnect, several panels filled
the Wi-Fi with artwork nobody saw, lost Home Assistant because of it, reconnected and began again.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from tests.test_kiosk_hardening import _functions, _node

ROOT = Path(__file__).resolve().parent.parent
PAGE = (ROOT / "native" / "MusicPage.qml").read_text(encoding="utf-8")
MAIN = (ROOT / "native" / "main.qml").read_text(encoding="utf-8")


def test_nothing_loads_the_favourites_but_a_visible_page() -> None:
    calls = [line.strip() for line in PAGE.splitlines() if re.search(r"\bloadFavorites\(\)", line)]
    assert calls == [
        "function wantFavorites() { favStale = true; if (visible) loadFavorites(); }",
        "onVisibleChanged: if (visible && favStale) loadFavorites()",
        "function loadFavorites() {",
    ]


def test_a_reconnect_and_another_speaker_ask_for_new_ones() -> None:
    assert "function onStatesLoaded() { page.refresh(); page.wantFavorites(); }" in PAGE
    assert (
        "onEntityChanged: { refresh(); favWaiting = null; favorites = []; wantFavorites(); }"
        in PAGE
    )


def test_a_page_that_is_not_on_screen_is_not_visible() -> None:
    on_screen = "onScreen: x + width > destinations.contentX && x < destinations.contentX + destinations.width"
    assert f"readonly property bool {on_screen}" in MAIN
    loader = MAIN[MAIN.index("id: loader") : MAIN.index("ShaderEffectSource {")]
    assert loader.count("visible: slot.onScreen") == 1  # see also test_kiosk_page_pictures.py


def _calls(steps: str) -> dict[str, Any]:
    """Taps on the page's favourites against the real call and answer code."""
    done: dict[str, Any] = _node(f"""
      var unlockPin = false, WebSocket = {{ Open: 1 }}, sock = {{ status: 1, sendTextMessage: function (t) {{ sent.push(JSON.parse(t)); }} }};
      var sent = [], shown = [], done = [], log = [], _nextId = 1, _pending = {{}}, _svc = {{}}, _subs = {{}};
      var playingId = "", titleAtTap = "", playCall = -1, entity = "media_player.bath", a = {{}};
      var playingClear = {{ restart: function () {{}} }}, page;
      var speakers = [{{ entity: "media_player.bath", name: "Bathroom" }}];
      console.log = function (t) {{ log.push(t); }};
      function callDone(id) {{ done.push(id); }}
      function callFailed(id, message) {{ shown.push(message); page.onCallFailed(id); }}
      function _received() {{}} function _expectReply() {{}} var replyTimer = {{}};
      {_functions("Ha.qml", "send", "callService", "_described", "_handle")}
      var Ha = {{ callService: callService }};
      {_functions("MusicPage.qml", "play")}
      {re.search(r"function nameOf.*", PAGE)[0]}
      page = {{ get playCall() {{ return playCall; }}, set playingId(v) {{ playingId = v; }},
               {re.search(r"function (onCallFailed.*)", PAGE)[1]} }};
      var highway = {{ title: "The Highway", media_content_id: "FV:2/2", media_content_type: "favorite_item_id" }};
      function refuse() {{ _handle({{ id: sent[sent.length - 1].id, type: "result", success: false,
                                    error: {{ code: "home_assistant_error", message: "UPnP Error 402" }} }}); }}
      function accept() {{ _handle({{ id: sent[sent.length - 1].id, type: "result", success: true, result: null }}); }}
      var marks = [];
      {steps}
      process.stdout.write(JSON.stringify({{ shown: shown, log: log, marks: marks, done: done, left: Object.keys(_svc) }}));""")
    return done


def test_a_favourite_that_fails_is_named_every_time() -> None:
    seen = _calls("""for (var i = 0; i < 3; i++) {
        play(highway); marks.push(playingId); refuse(); marks.push(playingId); }""")
    assert seen["marks"] == ["FV:2/2", ""] * 3
    assert len(seen["shown"]) == 3
    assert all(m.startswith("Couldn't play The Highway on Bathroom. ") for m in seen["shown"])
    assert len(seen["log"]) == 3
    for line in seen["log"]:
        assert "media_player.play_media" in line
        assert "media_player.bath" in line
        assert "(FV:2/2)" in line
        assert "UPnP Error 402" in line
    assert seen["left"] == []


def test_a_favourite_that_plays_says_nothing() -> None:
    seen = _calls("for (var i = 0; i < 3; i++) { play(highway); accept(); marks.push(playingId); }")
    assert seen["marks"] == ["FV:2/2"] * 3
    assert (seen["shown"], seen["log"], len(seen["done"])) == ([], [], 3)


def test_another_failure_keeps_the_mark_and_shows_what_home_assistant_said() -> None:
    seen = _calls("""play(highway); callService("media_player", "volume_set", { volume_level: 1 }, "media_player.bath");
        refuse(); marks.push(playingId);""")
    assert seen["marks"] == ["FV:2/2"]
    assert seen["shown"] == ["Couldn't do that: UPnP Error 402"]


def test_a_tap_without_a_connection_says_so() -> None:
    seen = _calls("sock.status = 0; play(highway); marks.push(playingId);")
    assert seen["marks"] == [""]
    assert seen["shown"] == ["Couldn't do that: Not connected to Home Assistant"]


def test_a_code_is_never_logged() -> None:
    seen = _calls('callService("lock", "unlock", { code: "4711" }, "lock.front"); refuse();')
    assert "lock.unlock" in seen["log"][0]
    assert "4711" not in seen["log"][0]
