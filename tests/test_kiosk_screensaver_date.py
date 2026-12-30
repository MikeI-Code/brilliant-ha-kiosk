"""The date and the weather's line at the bottom of the screensaver, which stand side by side.

"Wednesday, December 30" and "Partly cloudy  ·  75° / 58°" were drawn over each other. The choice
between one line and two is tested here; how wide a text is only Qt knows.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_kiosk_dashboard_buttons import _node
from tests.test_kiosk_ha_settings import needs_node
from tests.test_kiosk_screensaver_color import _function

ROOT = Path(__file__).resolve().parent.parent
A_LINE_EACH, WEATHER_IN_TWO, BOTH_IN_TWO = 0, 1, 2


@needs_node
@pytest.mark.parametrize(
    ("date", "sky", "word", "choice"),
    [
        (197, 263, 90, A_LINE_EACH),  # Friday, May 1 and Sunny  ·  75° / 58°
        (313, 263, 90, A_LINE_EACH),  # just fits
        (314, 263, 90, WEATHER_IN_TWO),
        (390, 362, 193, WEATHER_IN_TWO),  # Wednesday, December 30 and Partly cloudy  ·  75° / 58°
        (585, 543, 290, BOTH_IN_TWO),  # the same at TEXT_SCALE 1.5
        (390, 193, 193, A_LINE_EACH),  # no high and low: there is nothing for a second line
        (585, 290, 290, BOTH_IN_TWO),
    ],
)
def test_what_does_not_fit_goes_onto_two_lines(date: int, sky: int, word: int, choice: int) -> None:
    script = (
        f"{_function('Screensaver.qml', 'splitUp')}\n"
        f"console.log(JSON.stringify(splitUp(624, 24, {date}, {sky}, {word})));"
    )
    assert _node(script, {}) == choice


def test_both_lines_are_measured_as_they_are_drawn_and_lose_nothing() -> None:
    saver = (ROOT / "native" / "Screensaver.qml").read_text(encoding="utf-8")
    # In the font they are drawn in, which grows with TEXT_SCALE.
    assert saver.count("font: dateLine.font") == 1
    assert saver.count("font: skyLine.font") == 2
    # 24 at each edge, as the two columns have.
    assert saver.count("Margin: 24 * Theme.u") == 2
    assert "splitUp(width - 48 * Theme.u, 12 * Theme.u, " in saver
    assert 'Qt.formatDate(ss.now, "dddd\\nMMMM d")' in saver
    assert 'ss.split ? ss.sky + "\\n" + ss.highLow : wholeSky.text' in saver
