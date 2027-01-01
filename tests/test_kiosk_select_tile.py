"""The list of options of a select tile (native/SelectTile.qml), and the page that scrolls to it."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

NATIVE = Path(__file__).resolve().parent.parent / "native"
TILE = (NATIVE / "SelectTile.qml").read_text(encoding="utf-8")
PAGE = (NATIVE / "Page.qml").read_text(encoding="utf-8")
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _function(source: str, name: str) -> str:
    found = re.search(rf"^    function {name}\(.*?^    }}$", source, re.M | re.S)
    assert found, f"function {name} not found"
    return found.group()


def _value(source: str, name: str) -> str:
    """The expression a property or an attribute of the QML file is bound to."""
    found = re.search(rf"^\s*(?:readonly property \w+ )?{name}: (.+?)(?:\s+//.*)?$", source, re.M)
    assert found, f"{name} not found"
    return found.group(1)


def _node(script: str) -> Any:
    assert NODE
    done = subprocess.run(  # noqa: S603
        [NODE, "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=True,
    )
    return json.loads(done.stdout)


@pytest.mark.parametrize(
    ("top", "tall", "was", "now"),
    [
        (100, 400, 0, 0),  # all of it can be seen: the page stays
        (700, 600, 0, 320),  # just far enough for its end
        (700, 600, 500, 500),  # the page is further down already
        (700, 2000, 0, 680),  # taller than the screen: not past its top
    ],
)
def test_an_opened_list_is_scrolled_into_view(top: int, tall: int, was: int, now: int) -> None:
    script = f"""
      var Theme = {{ gap: 20 }}, height = 1000, contentY = {was}, out = [];
      {_function(PAGE, "showAll")}
      var tile = {{ item: {{ open: true }}, fromTop: {top}, height: {tall} }};
      for (var i = 0; i < 3; i++) {{ showAll(tile); out.push(contentY); }}
      contentY = 0; tile.item.open = false; showAll(tile); out.push(contentY);
      tile.item = null; showAll(tile); out.push(contentY);
      console.log(JSON.stringify(out));"""
    assert _node(script) == [now, now, now, 0, 0]


def test_a_choice_is_sent_once_and_not_when_it_is_the_current_one() -> None:
    script = f"""
      var Ha = {{ callService: function (d, s, data, e) {{ calls.push([d, s, data.option, e]); return 1; }} }};
      var calls = [], chosen = "", unavailable = false, stateText = "Lizard", domain = "select", entity = "select.a";
      function sent() {{}}
      {_function(TILE, "pick")}
      for (var i = 0; i < 3; i++) {{ pick("Rain"); pick("Lizard"); }}
      unavailable = true; pick("Snow");
      console.log(JSON.stringify(calls));"""
    assert _node(script) == [["select", "select_option", "Rain", "select.a"]] * 3


@pytest.mark.parametrize(
    ("count", "open_", "unavailable", "listed"),
    [
        (4, True, False, False),
        (5, False, False, False),
        (5, True, False, True),
        (5, True, True, False),
    ],
)
def test_only_more_than_four_options_open_a_list(
    count: int, open_: bool, unavailable: bool, listed: bool
) -> None:
    script = f"""
      var options = new Array({count}), open = {json.dumps(open_)}, unavailable = {json.dumps(unavailable)};
      var chips = {_value(TILE, "chips")};
      console.log(JSON.stringify({_value(TILE, "listed")}));"""
    assert _node(script) is listed


@pytest.mark.parametrize(("count", "wide", "rows"), [(8, True, 4), (7, True, 4), (5, False, 5)])
def test_the_tile_has_room_for_every_option(count: int, wide: bool, rows: int) -> None:
    """Its height must not wait for the next picture that is drawn: the page scrolls by it."""
    script = f"""
      var Theme = {{ u: 2 }}, t = {{ width: {680 if wide else 330}, options: new Array({count}) }};
      var columns = {_value(TILE, "columns")};
      console.log(JSON.stringify({_value(TILE, "rows")}));"""
    assert _node(script) == rows
    assert "list.rows * (rowHeight + list.spacing)" in TILE
