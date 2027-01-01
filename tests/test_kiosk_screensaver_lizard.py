"""The lizard (``SaverLizard.qml``): which place goes with which weather, and that it stays on the screen."""

from __future__ import annotations

from typing import Any

import pytest

from tests.test_kiosk_dashboard_buttons import _run
from tests.test_kiosk_ha_settings import needs_node
from tests.test_kiosk_screensaver_color import _native

SCENES, WALK = "LizardScenes.js", "LizardWalk.js"
# Home Assistant's weather conditions: the place by day, and at night
PLACES = {
    "sunny": ("sunny", "night"),
    "clear-night": ("night", "night"),
    "partlycloudy": ("cloudy", "night"),
    "cloudy": ("cloudy", "night"),
    "fog": ("cloudy", "night"),
    "exceptional": ("cloudy", "night"),
    "rainy": ("rainy", "rainy"),
    "pouring": ("rainy", "rainy"),
    "lightning": ("rainy", "rainy"),
    "lightning-rainy": ("rainy", "rainy"),
    "hail": ("rainy", "rainy"),
    "snowy": ("snowy", "snowy"),
    "snowy-rainy": ("snowy", "snowy"),
    "windy": ("windy", "night"),
    "windy-variant": ("windy", "night"),
}


def _js(file: str, script: str, given: Any) -> Any:
    return _run(file, f"(function () {{ {script} }})()", given)


@needs_node
def test_each_weather_has_its_place_by_day_and_at_night() -> None:
    script = (
        "return input.map(function (w) { return ['above_horizon', 'below_horizon'].map("
        "function (sun) { return scene(w, sun); }); });"
    )
    assert _js(SCENES, script, list(PLACES)) == [list(places) for places in PLACES.values()]


@needs_node
@pytest.mark.parametrize("weather", ["", "unavailable", "unknown", "constructor", "toString"])
def test_a_weather_that_is_none_says_nothing_about_the_weather(weather: str) -> None:
    script = (
        "return [scene(input, ''), scene(input, 'unavailable'), scene(input, 'below_horizon')];"
    )
    assert _js(SCENES, script, weather) == ["cloudy", "cloudy", "night"]


@needs_node
def test_each_place_has_a_lizard_and_the_other_way_round() -> None:
    names = {place for places in PLACES.values() for place in places}
    assert set(_js(SCENES, "return Object.keys(SCENES);", None)) == names
    assert set(_js(WALK, "return Object.keys(MOODS);", None)) == names


@needs_node
def test_it_keeps_going_on_the_screen_in_each_weather() -> None:
    """Ten minutes of each: no broken number, always near the screen, and it both runs and rests."""
    script = (
        "return Object.keys(MOODS).map(function (name) {"
        " var w = start(720, 1280), seed = 7, ran = 0, good = true, n = 15 * 600;"
        " function random() { seed = seed * 16807 % 2147483647; return seed / 2147483647; }"
        " for (var i = 0; i < n; i++) { step(w, MOODS[name], 1 / 15, random); if (w.moving) ran++;"
        "  good = good && w.x[0] > -100 && w.x[0] < 820 && w.y[0] > -100 && w.y[0] < 1380"
        "   && points(w).every(function (four) { return four.every(isFinite); }); }"
        " return [name, good, ran > 0, ran < n]; });"
    )
    found = _js(WALK, script, None)
    assert [one[1:] for one in found] == [[True, True, True]] * 6, found


def test_it_is_told_the_weather_and_draws_everything_together() -> None:
    saver, lizard = _native("Screensaver.qml"), _native("SaverLizard.qml")
    assert "if (item.weatherEntity !== undefined) item.weatherEntity = Qt.binding(" in saver
    assert 'property string weatherEntity: ""' in lizard
    assert lizard.count("bare: true; driven: true") == 4  # or each would have a clock of its own


def test_over_the_photos_it_has_no_place_behind_it() -> None:
    both, lizard = _native("SaverPhotosLizard.qml"), _native("SaverLizard.qml")
    assert both.index("SaverPhotos {") < both.index("SaverLizard {"), "the lizard is on top"
    assert "bare: true; weatherEntity: parent.weatherEntity" in both
    assert "function read(settings) { photos.read(settings); lizard.read(settings); }" in both
    scene = lizard[lizard.index("id: scene\n") :]
    assert "visible: !lizard.bare\n" in scene and "active: !lizard.bare\n" in scene
