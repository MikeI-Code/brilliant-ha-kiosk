"""The slot for the cards above the screensaver's clock (``SaverCards.qml``): which are shown, and where."""

from __future__ import annotations

import pytest

from tests.test_kiosk_dashboard_buttons import _node
from tests.test_kiosk_ha_settings import needs_node
from tests.test_kiosk_screensaver_color import _function


@needs_node
@pytest.mark.parametrize(
    ("heights", "room", "tops"),
    [
        ([], 100, [-1]),
        ([0, 0], 100, [-1, -1, -1]),  # nothing to show: no room taken, and no height
        ([30, 40], 100, [0, 40, 80]),
        ([30, 0, 40], 100, [0, -1, 40, 80]),  # a card with nothing to show leaves no gap
        ([30, 60], 100, [0, 40, 100]),  # just fits
        ([30, 61], 100, [0, -1, 30]),  # does not: left out
        ([30, 61, 20], 100, [0, -1, 40, 60]),  # but the one after it is still tried
        ([101, 20], 100, [-1, 0, 20]),
    ],
)
def test_cards_stand_below_each_other_and_what_does_not_fit_is_left_out(
    heights: list[int], room: int, tops: list[int]
) -> None:
    script = (
        f"{_function('SaverCards.qml', 'stack')}\n"
        f"console.log(JSON.stringify(stack({heights}, {room}, 10)));"
    )
    assert _node(script, {}) == tops


@needs_node
@pytest.mark.parametrize(
    ("overrides", "kiosk_env", "value"),
    [
        ("", "", None),
        ("", "KEY=a\nKEY=b c \n", "b c"),
        ('KEY=""\n', "KEY=a\n", ""),  # emptied in Home Assistant: not the one of kiosk.env
        ("OTHER_KEY=x\nKEY_TWO=y\n", "KEY='a'\n", "a"),
    ],
)
def test_a_setting_comes_from_the_overrides_first(overrides: str, kiosk_env: str, value: str | None) -> None:
    script = (
        'var files = JSON.parse(require("fs").readFileSync(0, "utf8"));\n'
        "function readFile(path) { return files[/overrides/.test(path) ? 0 : 1]; }\n"
        f"{_function('Ha.qml', 'setting')}\n"
        'console.log(JSON.stringify(setting("KEY")));'
    )
    assert _node(script, [overrides, kiosk_env]) == value
