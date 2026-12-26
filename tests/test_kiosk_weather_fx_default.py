"""WEATHER_FX defaults to the cheap ``sky`` mode; ``full`` (about one CPU core) is opt-in."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_sky_qml_falls_back_to_sky_without_a_setting() -> None:
    src = (ROOT / "native" / "Sky.qml").read_text(encoding="utf-8")
    block = re.search(r"readonly property string set: \{(.*?)\n    \}", src, re.S)
    assert block, "set property not found"
    fallback = re.search(r"return m \? m\[1\]\.toLowerCase\(\) : \"(\w+)\";", block.group(1))
    assert fallback, "fallback of set not found"
    assert fallback.group(1) == "sky"
    assert "(off|sky|full)" in block.group(1), "full must stay selectable"


def test_no_other_qml_file_picks_its_own_default() -> None:
    for qml in (ROOT / "native").glob("*.qml"):
        if qml.name != "Sky.qml":
            code = re.sub(r"//.*", "", qml.read_text(encoding="utf-8"))
            assert "WEATHER_FX" not in code, qml.name


def test_a_theme_can_have_no_sky() -> None:
    sky = (ROOT / "native" / "Sky.qml").read_text(encoding="utf-8")
    assert 'readonly property string mode: Theme.style.sky ? set : "off"\n' in sky


def test_a_tap_opens_the_weather_page_without_a_sky_too() -> None:
    """An invisible item takes no touches: only what is drawn may be hidden, not the sky itself."""
    sky = (ROOT / "native" / "Sky.qml").read_text(encoding="utf-8")
    assert not re.search(r"^    visible:", sky, re.M)
    assert "enabled: sky.touchable\n" in sky
    assert sky.count('visible: sky.mode !== "off"') == 2  # both layers of the gradient


def test_the_animated_weather_is_loaded_only_with_full() -> None:
    """The setting saves the CPU core only if nothing else brings the animation in."""
    users = {}
    for qml in (ROOT / "native").glob("*.qml"):
        code = re.sub(r"//.*", "", qml.read_text(encoding="utf-8"))
        if "WeatherFx" in code:
            users[qml.name] = code
    assert list(users) == ["Sky.qml"]
    loader = re.search(r"\n    Loader \{(.*?)\n    \}", users["Sky.qml"], re.S)
    assert loader
    assert 'source: "WeatherFx.qml"' in loader.group(1)
    assert 'active: sky.mode === "full"' in loader.group(1)
    assert users["Sky.qml"].count("WeatherFx") == 1


def test_the_example_file_sets_sky() -> None:
    text = (ROOT / "config" / "kiosk.env.example").read_text(encoding="utf-8")
    assert re.search(r"^WEATHER_FX=sky\s*$", text, re.MULTILINE)
    assert "Default sky" in text
