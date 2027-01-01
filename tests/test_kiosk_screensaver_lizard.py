"""The lizard (``SaverLizard.qml``, ``SaverLizardTrip.qml``): what goes with which weather, and that it stays on the screen."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_dashboard_buttons import _run
from tests.test_kiosk_ha_settings import needs_node
from tests.test_kiosk_screensaver_color import _native

ROOT = Path(__file__).resolve().parent.parent
SCENES, WALK, TRIP = "LizardScenes.js", "LizardWalk.js", "LizardTrip.js"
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
    saver, lizard, trip, field = (
        _native(name)
        for name in ("Screensaver.qml", "SaverLizard.qml", "SaverLizardTrip.qml", "LizardField.qml")
    )
    assert "if (item.weatherEntity !== undefined) item.weatherEntity = Qt.binding(" in saver
    for background in (lizard, trip):
        assert 'property string weatherEntity: ""' in background
        assert background.count("field.step();") == 1
    assert field.count("bare: true; driven: true") == 4  # or each would have a clock of its own


def test_over_the_photos_it_has_no_place_behind_it() -> None:
    both, lizard = _native("SaverPhotosLizard.qml"), _native("SaverLizard.qml")
    assert both.index("SaverPhotos {") < both.index("SaverLizard {"), "the lizard is on top"
    assert "bare: true; weatherEntity: parent.weatherEntity" in both
    assert "function read(settings) { photos.read(settings); lizard.read(settings); }" in both
    scene = lizard[lizard.index("id: scene\n") :]
    assert "visible: !lizard.bare\n" in scene and "active: !lizard.bare; kind:" in scene


@needs_node
def test_each_place_has_a_trip_and_everything_on_it_has_a_picture() -> None:
    plans, stops, rest, does, rides = _js(
        TRIP,
        "return [PLANS, STOPS, REST, Object.keys(DOES), Object.keys(RIDES)];",
        None,
    )
    sets, things, land, scenes = _js(
        SCENES, "return [SETS, Object.keys(THINGS), LAND, Object.keys(SCENES)];", None
    )
    assert set(plans) == set(sets) == set(land) == set(scenes)
    used = [name for plan in plans.values() for name in plan["stops"]]
    assert sorted(used) == sorted(stops) == sorted(does), "each stop is at one place"
    assert set(rest) <= set(stops)
    assert sorted(plan["ride"] for plan in plans.values()) == sorted(rides)
    for place, one in sets.items():
        assert one["ride"] == plans[place]["ride"]
        shown = [one["ride"], *one["move"].values()]
        shown += [line[0] for line in one["stand"] + one.get("lie", []) if line[0]]
        assert set(shown) <= set(things), place
        assert len(one["stand"]) == 2


def test_a_lizard_that_the_panel_cannot_draw_is_hidden() -> None:
    """Qt paints everything purple when the graphics chip refuses a shader."""
    assert "visible: status !== ShaderEffect.Error" in _native("SaverLizardTrip.qml")


@needs_node
def test_a_painted_place_has_all_its_pictures_and_they_are_in_the_bundle() -> None:
    pictures, sets = _js(SCENES, "return [PICTURES, SETS];", None)
    folder = ROOT / "native" / "lizard"
    assert sorted([*pictures, "coat"]) == sorted(one.name for one in folder.iterdir())
    for place in pictures:
        one = sets[place]
        shown = [one["ride"], *one["move"].values()]
        shown += [line[0] for line in one["stand"] + one.get("lie", []) if line[0]]
        land = [f"{strip}-{part}" for strip in ("far", "mid", "near") for part in (0, 1)]
        wanted = {f"{name}.png" for name in [*shown, *land, "shade", "cloud"]} | {"sky.jpg"}
        assert {file.name for file in (folder / place).iterdir()} == wanted, place
    names = ["van", "rock", "shade", "banjo", ""]
    asked = _js(SCENES, "return input.map(function (n) { return pictureOf('night', n); });", names)
    assert asked == ["lizard/night/van.png", "", "lizard/night/shade.png", "", ""]
    assert _js(SCENES, "return pictureOf('rainy', 'banjo');", None) == ""
    coats = {f"{place}.png" for place in _js(WALK, "return Object.keys(MOODS);", None)}
    assert {file.name for file in (folder / "coat").iterdir()} == {*coats, "shape.png"}
    script = (ROOT / "scripts" / "build-bundle.sh").read_text(encoding="utf-8")
    assert 'cp -r "$ROOT"/native/lizard "$B/ha-kiosk/native/"' in script


@needs_node
def test_a_trip_goes_on_and_on_in_each_weather() -> None:
    """Thirty minutes of each: every part comes again and again, no number is broken, the lizard is seen, and what it
    uses is known to the place."""
    script = (
        "return Object.keys(PLANS).map(function (name) {"
        " var w = start(name), parts = {}, last = -1, good = true, low = 1e9, high = -1e9, used = {}, sunk = 0;"
        " for (var i = 0; i < 15 * 1800; i++) { step(w, 1 / 30); step(w, 1 / 30);"
        "  if (w.phase !== last) { last = w.phase; parts[last] = (parts[last] || 0) + 1; }"
        "  var all = look(w), f = all.figure, x = f.x - w.cam;"
        "  JSON.stringify(all, function (key, v) { if (typeof v === 'number' && !isFinite(v)) good = false; return v; });"
        "  if (i > 15) { low = Math.min(low, x); high = Math.max(high, x); }"
        "  sunk = Math.max(sunk, f.y - ground(w.plan.hill, f.x));"
        "  for (var id in all.things) if (id !== 'car' && id !== 'shade') used[id] = true; }"
        " return { name: name, good: good, parts: parts, low: low, high: high, sunk: sunk, used: Object.keys(used) }; });"
    )
    sets = _js(SCENES, "return SETS;", None)
    for one in _js(TRIP, script, None):
        assert one["good"], one
        assert sorted(one["parts"]) == ["0", "1", "2", "3", "4"], one
        assert min(one["parts"].values()) >= 8, one
        assert one["low"] > 20, one
        assert one["high"] < 340, one
        assert one["sunk"] < 1, one  # never in the ground
        assert set(one["used"]) == set(sets[one["name"]]["move"]), one


@needs_node
def test_what_does_not_move_at_a_stop_is_where_it_lies_between_the_visits() -> None:
    """Nothing jumps when the lizard comes: a ball lies where it will pick it up."""
    script = (
        "return Object.keys(REST).map(function (stop) { var out = {}; DOES[stop](0.01, 0.01, STOPS[stop][0], out);"
        " return [stop, Object.keys(REST[stop]).map(function (id) { return [id, Math.abs(out[id].x - REST[stop][id][0])]; })]; });"
    )
    for stop, things in _js(TRIP, script, None):
        for name, off in things:
            assert off < 6, (stop, name, off)


@needs_node
def test_the_land_has_no_seam() -> None:
    """Each strip comes again after 720 units, and it is flat where the stops are."""
    found = _js(
        TRIP,
        "return [0, 100, 260, 300, 411.5].map(function (x) { return ground(30, x) - ground(30, x + 7 * LAP); })"
        ".concat([-130, -60, 0, 60, 130].map(function (x) { return ground(30, x) - LINE; }));",
        None,
    )
    assert all(abs(one) < 0.01 for one in found), found
    seam = _js(SCENES, "return range(400, 20, 1.3)(0) - range(400, 20, 1.3)(720);", None)
    assert abs(seam) < 0.01
