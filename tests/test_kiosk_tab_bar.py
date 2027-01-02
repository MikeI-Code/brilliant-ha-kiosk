"""A tap on a tab: to its page, or back to the top of the page that is already open."""

from __future__ import annotations

from typing import Any

from tests.test_kiosk_hardening import ROOT, _functions, _node


def _taps(steps: str) -> Any:
    return _node(f"""
      var current = 0, moves = [];
      function page(y) {{ return {{ contentY: y, flicking: true, cancelFlick: function () {{ this.flicking = false; }} }}; }}
      var items = [page(0), page(0), {{}}, null];       // two that scroll, one that does not, one still loading
      var destinations = {{ get currentItem() {{ return {{ item: items[current] }}; }} }};
      var toTop = {{ target: null, restart: function () {{
        moves.push([items.indexOf(this.target), this.target.contentY, this.target.flicking]);
        this.target.contentY = 0; }} }};
      {_functions("main.qml", "tapTab")}
      {steps}
      process.stdout.write(JSON.stringify([current, moves]));
    """)


def test_a_tap_on_the_open_tab_goes_back_to_the_top_every_time() -> None:
    steps = "for (var i = 1; i < 4; i++) { items[0].contentY = i * 100; tapTab(0); tapTab(0); }"
    assert _taps(steps) == [0, [[0, 100, False], [0, 200, False], [0, 300, False]]]


def test_a_tap_on_another_tab_opens_it_and_scrolls_nothing() -> None:
    steps = "items[0].contentY = 500; items[1].contentY = 300; tapTab(1);"
    assert _taps(steps) == [1, []]
    assert _taps(steps + "tapTab(1); tapTab(0);") == [0, [[1, 300, False]]]


def test_a_page_that_does_not_scroll_or_is_not_there_yet_is_left_alone() -> None:
    assert _taps("for (var i = 0; i < 3; i++) { tapTab(2); tapTab(2); tapTab(3); tapTab(3); }") == [
        3,
        [],
    ]


def test_the_tabs_use_it() -> None:
    qml = (ROOT / "native" / "main.qml").read_text(encoding="utf-8")
    assert qml.count("onClicked: win.tapTab(index)") == 1
