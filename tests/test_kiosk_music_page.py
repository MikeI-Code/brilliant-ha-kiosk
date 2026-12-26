"""The Music page fetches its favourites, and their artwork, only while it is on screen.

All pages stay loaded, on a sleeping panel too. Fetching at every reconnect, several panels filled
the Wi-Fi with artwork nobody saw, lost Home Assistant because of it, reconnected and began again.
"""

from __future__ import annotations

import re
from pathlib import Path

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
    assert "function onStatesLoaded() { page.refresh(); page.wantFavorites();" in PAGE
    # which rooms are offline is known only then
    assert "page.wantFavorites(); page.roomTick++; page.volTick++; }" in PAGE
    assert "onEntityChanged: { refresh(); favorites = []; wantFavorites(); }" in PAGE


def test_a_page_that_is_not_on_screen_is_not_visible() -> None:
    assert "visible: x + width > pages.contentX && x < pages.contentX + pages.width" in MAIN
