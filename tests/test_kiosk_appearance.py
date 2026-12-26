"""The look of a panel: its themes (native/Style.mjs), the Appearance page in Home Assistant that
sets them, and the preview of the Home screen there (homeassistant/brilliant-kiosk-appearance.js and
-preview.js). They run in node, with as much of a browser as tests/test_homeassistant_js.py has."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from tests.test_homeassistant_js import HERE, HOUSE, MQTT, _manager, _node

NATIVE = HERE.parent / "native"
THEMES = [name for name in MQTT.THEMES if name != "custom"]


def _style(tmp_path: Path, code: str) -> Any:
    return _node(tmp_path, "Style", code)


# ---------------------------------------------------------------- the themes


def test_the_panel_offers_the_themes_there_are(tmp_path: Path) -> None:
    assert _style(tmp_path, "Object.keys(m.THEMES)") == THEMES


def test_the_page_offers_every_choice_of_the_panel(tmp_path: Path) -> None:
    code = (
        "Object.fromEntries(m.APPEARANCE.items.map((i) => [i.key, Object.keys(i.options || {})]))"
    )
    offered = _node(tmp_path, "brilliant-kiosk-rules", code)
    options = {s.key: list(s.options) for s in MQTT.SETTINGS if s.key in offered}
    assert {key: sorted(names) for key, names in offered.items()} == {
        key: sorted(names) for key, names in options.items()
    }


def test_the_default_theme_looks_as_the_panel_always_did(tmp_path: Path) -> None:
    look = _style(tmp_path, 'm.resolve("default", "")')
    before = {
        "base": "#0e1013",
        "bar": "#121418",
        "card": "#181b21",
        "cardPressed": "#22262e",
        "border": "#232730",
        "track": "#2a2f38",
        "text": "#eef0f3",
        "dim": "#a3a9b4",
        "faint": "#555b66",
        "accent": "#f5b54a",
        "accentSoft": "#3a2f1b",
        "onTint": "#231e16",
        "blue": "#5ec2e8",
        "blueSoft": "#1b3038",
        "green": "#7bd88f",
        "greenSoft": "#1d3324",
        "red": "#ff6b6b",
        "redSoft": "#3a1f1f",
        "orange": "#ff8a4c",
        "radius": 18,
        "gap": 10,
    }
    assert {key: look[key] for key in before} == before


@pytest.mark.parametrize("theme", THEMES)
def test_a_theme_copied_to_custom_looks_the_same_and_the_panel_takes_it(
    tmp_path: Path, theme: str
) -> None:
    code = f"""(() => {{
      const text = m.write(m.settingsOf("{theme}"));
      return [text, m.write(m.parse(text)), m.resolve("{theme}", ""), m.resolve("custom", text)];
    }})()"""
    text, again, own, copied = _style(tmp_path, code)
    assert again == text
    assert copied == own
    assert len(text) <= 255
    assert re.fullmatch(MQTT.STYLE_PATTERN, text)


def test_the_longest_custom_theme_fits_in_a_state_of_home_assistant(tmp_path: Path) -> None:
    code = """(() => {
      const own = { bg: "#aaaaaa #bbbbbb #cccccc #dddddd 315", radius: 30, gap: 20, line: 2.5, sky: false };
      for (const key of m.COLORS) own[key] = "#abcdef";
      return m.write(own);
    })()"""
    text = _style(tmp_path, code)
    assert len(text) <= 255
    assert re.fullmatch(MQTT.STYLE_PATTERN, text)


def test_what_is_no_setting_of_a_theme_is_left_out(tmp_path: Path) -> None:
    cases = {
        "": "",
        "unknown": "",
        "card #ABCDEF": "card #abcdef",
        "card blue; accent #111111": "accent #111111",
        "bg #111111 #222222": "",  # a gradient without its direction
        "constructor #111111; radius 12": "radius 12",
        "sky off; radius 12": "radius 12; sky off",
        "sky on": "",  # as in Default
        "radius 99; gap 1; line 9": "radius 30; gap 4; line 3",
    }
    code = f"{json.dumps(list(cases))}.map((text) => m.write(m.parse(text)))"
    assert _style(tmp_path, code) == list(cases.values())


@pytest.mark.parametrize("theme", THEMES)
def test_every_theme_can_be_read(tmp_path: Path, theme: str) -> None:
    """With the weather sky behind the clock, and with the theme's own background there."""
    look = f"(await import('./Style.mjs')).resolve('{theme}', '')"
    code = f"[m.hardToRead({look}, true), m.hardToRead({look}, false)]"
    assert _node(tmp_path, "brilliant-kiosk-appearance", code, HOUSE) == [[], []]


def test_no_screen_of_the_panel_has_a_color_of_its_own() -> None:
    """A color written into a screen would stay as it is in every theme."""
    found = {}
    for path in NATIVE.glob("*.qml"):
        text = re.sub(r"//.*", "", path.read_text("utf-8"))
        colors = [
            c for c in re.findall(r'"(#[0-9a-fA-F]{3,8})"', text) if not c[1:].startswith("00")
        ]
        if colors:
            found[path.name] = sorted(set(colors))
    # What stands on a photo, a camera picture or a sky; the button on
    # the red bar while the camera is live.
    assert set(found) == {
        "Doorbell.qml",
        "Screensaver.qml",
        "Sky.qml",
        "WeatherFx.qml",
        "main.qml",
    }


# ---------------------------------------------------------------- the page

DASHBOARD = {
    "views": [
        {
            "title": "Home",
            "icon": "mdi:home",
            "sections": [
                {
                    "cards": [
                        {"type": "heading", "heading": "Lights"},
                        {"type": "tile", "entity": "light.p_load", "name": "Lamp"},
                        {"type": "tile", "entity": "switch.heater", "name": "Heater"},
                        {"type": "markdown", "content": "Only in Home Assistant"},
                    ]
                }
            ],
        },
        {"title": "Music", "icon": "mdi:music", "sections": [{"cards": []}]},
    ]
}

LOOK = f"""ws["lovelace/config"] = ({{ url_path }}) => (url_path === "panel-kitchen" ? {json.dumps(DASHBOARD)} : null);
ws["call_service"] = () => ({{ response: {{}} }});
says("switch.heater", "off", {{ friendly_name: "Heater" }});
put("panel_generation", "i350", {{ dashboard: "panel-kitchen" }});
page.go("/brilliant-panels/kitchen/appearance");
await rest();
const own = find("brilliant-kiosk-appearance")[0];
const screen = own.preview;
const inPage = (query) => own.shadowRoot.querySelectorAll(query);
const press = (text) => inPage("button").find((b) => b.textContent.startsWith(text)).click();
const styleRow = (key) => inPage("input").find((i) => i.id === `style-${{key}}`).parentNode;
const drag = (key, value) => {{ const el = inPage("input").find((i) => i.id === `style-${{key}}`); el.value = value; el.oninput(); }};
const hex = (key, value) => choose(inPage("input").find((i) => i.id === `style-${{key}}`).parentNode.querySelector("input[type=text]"), value);
const save = (...names) => {{
  own.go.click();
  for (const [, box, , row] of own.boxes) if (names.length) box.checked = names.some((name) => row.textContent.startsWith(name));
  own.drawPop();
  own.confirm.click();
}};
const drawn = (name) => screen.screen.style[`--${{name}}`];
"""


def _look(tmp_path: Path, steps: str) -> Any:
    return _manager(tmp_path, LOOK + steps, {"p": "Kitchen", "q": "Office"})


def test_the_preview_shows_what_the_panel_makes_of_its_dashboard(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """const words = () => screen.page.textContent;
        const first = words();
        says("switch.heater", "on");
        return [first, words(), screen.tabs.textContent];""",
    )
    assert got == [
        "LightsLampOn · 100% · this switch100%HeaterOff",
        "LightsLampOn · 100% · this switch100%HeaterOn",
        "HomeMusicCapture",
    ]


def test_a_change_shows_in_the_preview_and_is_sent_only_by_save(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """choose(own.theme, "custom");
        hex("card", "#abc");
        drag("radius", "4");
        choose(inPage("select").find((s) => s.id === "text_scale"), "1.25");
        const seen = [drawn("card"), drawn("radius"), drawn("ts"), own.undo.disabled];
        const before = [...sent];
        answers = true;
        save();
        await tick(1000);
        return [seen, before, sent, own.note.textContent, own.undo.disabled];""",
    )
    assert got == [
        ["#aabbcc", 4, 1.25, False],
        [],
        [
            ["text.p_custom_theme", "card #aabbcc; radius 4"],
            ["select.p_theme", "custom"],
            ["select.p_text_scale", "1.25"],
        ],
        "Saved to Kitchen. It shows within a few seconds.",
        True,
    ]


def test_save_to_asks_which_panels_and_gives_them_the_theme_and_the_text(tmp_path: Path) -> None:
    """The panel of the page is ticked to begin with. Another one's custom theme stays its own
    unless a custom theme is what it gets."""
    got = _look(
        tmp_path,
        """answers = true;
        own.go.click();
        const ticks = () => own.boxes.map(([, box]) => box.checked);
        const first = [own.pop.hidden, ticks(), own.every.indeterminate, own.list.textContent];
        own.every.checked = true; own.every.onchange();
        const all = ticks();
        own.go.click();
        const closed = own.pop.hidden;
        choose(own.theme, "dusk");
        choose(inPage("select").find((s) => s.id === "text_scale"), "1.25");
        save("Office");
        await tick(1000);
        const office = [sent.splice(0), own.note.textContent, own.changed];
        press("Copy to Custom");
        save("Kitchen", "Office");
        await tick(1000);
        const both = [sent.splice(0).map(([id]) => id).sort(), own.note.textContent, own.changed];
        save("Kitchen", "Office");
        return [first, all, closed, office, both, own.note.textContent, sent];""",
    )
    assert got == [
        [False, [True, False], True, "KitchenOffice"],
        [True, True],
        True,
        [
            [["select.q_theme", "dusk"], ["select.q_text_scale", "1.25"]],
            "Saved to Office. It shows within a few seconds.",
            ["theme", "text_scale"],  # still to be saved here
        ],
        [
            [
                "select.p_text_scale",
                "select.p_theme",
                "select.q_theme",
                "text.p_custom_theme",
                "text.q_custom_theme",
            ],
            "Saved to Kitchen and Office. It shows within a few seconds.",
            [],
        ],
        "Nothing to save: Kitchen and Office already have this look.",
        [],
    ]


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ("delete page.panels.q.theme;", "Its software is too old for themes"),
        ('state("select.q_theme").state = "unavailable";', "Not answering"),
        (
            'state("select.q_theme").attributes.options = ["default", "black"];',
            "Its software is too old for this look",
        ),
        (
            'press("Copy to Custom"); state("text.q_custom_theme").attributes.pattern = "(card #[0-9a-f]{6})?";',
            "Its software is too old for this look",
        ),
    ],
)
def test_a_panel_that_cannot_have_the_look_cannot_be_ticked(
    tmp_path: Path, change: str, why: str
) -> None:
    got = _look(
        tmp_path,
        f"""const state = (id) => (hass.states[id] = {{ ...hass.states[id], attributes: {{ ...hass.states[id].attributes }} }});
        choose(own.theme, "monochrome");
        {change}
        own.go.click();
        own.every.checked = true; own.every.onchange();
        const [, box, reason] = own.boxes[1];
        return [box.disabled, box.checked, reason.textContent, own.every.checked, own.confirm.disabled];""",
    )
    assert got == [True, False, why, True, False]


def test_save_and_the_preview_stay_in_view_while_the_page_scrolls() -> None:
    """The window scrolls. An element around them with a scroll bar of its own, even one that never
    shows, would hold them in place at the wrong end of a long page."""
    page = (HERE.parent / "homeassistant" / "brilliant-kiosk-manager.js").read_text("utf-8")
    (host,) = re.findall(r"^:host\{(.*)$", page, re.M)
    assert "overflow" not in host and "min-height:100vh" in host


def test_discard_goes_back_to_what_the_panel_has(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """choose(own.theme, "light");
        const light = drawn("card");
        press("Discard");
        return [light, drawn("card"), own.theme.value, own.undo.disabled, sent];""",
    )
    assert got == ["#ffffff", "#181b21", "default", True, []]


def test_a_ready_made_theme_is_only_read_until_it_is_copied(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """const now = () => [own.fields.disabled, own.copy.hidden, own.theme.value, own.value("custom_theme").length > 0];
        choose(own.theme, "custom");
        const blank = now();
        choose(own.theme, "almond");
        const almond = now();
        press("Copy to Custom");
        const copied = [...now(), drawn("card")];
        inPage("button").find((b) => b.ariaLabel === "Clear Cards").click();
        return [blank, almond, copied, drawn("card"), sent];""",
    )
    assert got == [
        [False, True, "custom", False],
        [True, False, "almond", False],
        [False, True, "custom", True, "#faf6ea"],
        "#181b21",  # as in Default
        [],
    ]


def test_what_the_panel_does_not_take_is_said_and_kept_on_the_page(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """refused.push("select.p_theme");
        answers = true;
        choose(own.theme, "dusk");
        choose(inPage("select").find((s) => s.id === "tab_labels"), "off");
        save();
        await tick(31000);
        return [own.note.textContent, own.theme.value, own.undo.disabled, own.changed];""",
    )
    assert got == [
        "Not saved to Kitchen (Theme): the panel did not take it.",
        "dusk",
        False,
        ["theme"],
    ]


def test_each_panel_keeps_its_own_changes(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """choose(own.theme, "dusk");
        page.go("/brilliant-panels/office/appearance");
        await rest();
        const office = own.theme.value;
        page.go("/brilliant-panels/kitchen/appearance");
        await rest();
        return [office, own.theme.value];""",
    )
    assert got == ["default", "dusk"]


def test_status_colors_are_folded_away_and_the_screensaver_is_a_click_away(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """const box = inPage("details")[0];
        const seen = [];
        globalThis.HTMLElement.prototype.scrollIntoView = function () { seen.push(this.textContent.slice(0, 11)); };
        const pushed = history.pushState;
        history.pushState = (s, t, path) => { [location.pathname, location.hash] = path.split("#").map((p, i) => (i ? "#" + p : p)); };
        own.saver.onclick({ preventDefault() {} });
        await rest();
        return [box.open, box.querySelectorAll("label").map((l) => l.textContent), location.pathname, page.settings.isConnected, seen.length];""",
    )
    assert got == [
        False,
        ["Green", "Red", "Blue", "Orange"],
        "/brilliant-panels/kitchen",
        True,
        1,
    ]


def test_the_settings_stand_in_sections_with_a_heading(tmp_path: Path) -> None:
    got = _look(tmp_path, """return inPage("h2").map((el) => el.textContent);""")
    assert got == ["Themes/Colors", "Text"]


def test_a_panel_with_older_software_says_that_it_has_no_themes(tmp_path: Path) -> None:
    got = _manager(
        tmp_path,
        """delete page.panels.p.theme;
        delete page.panels.p.custom_theme;
        page.go("/brilliant-panels/kitchen/appearance");
        await rest();
        const own = find("brilliant-kiosk-appearance")[0];
        return [own.told.textContent, own.fields.hidden, own.theme.hidden, own.copy.hidden];""",
    )
    assert got == ["The software on this panel is too old for themes.", True, True, True]


def test_nothing_can_be_set_while_what_the_panel_has_is_not_known(tmp_path: Path) -> None:
    """A custom theme started from nothing would take the place of the one the panel has."""
    got = _manager(
        tmp_path,
        """for (const key of ["theme", "custom_theme", "text_scale", "tab_labels"]) put(key, "unavailable");
        page.go("/brilliant-panels/kitchen/appearance");
        await rest();
        const own = find("brilliant-kiosk-appearance")[0];
        const seen = [own.theme.disabled, own.fields.disabled, own.go.disabled, own.note.textContent];
        put("theme", "custom"); put("custom_theme", "card #222222; radius 5"); put("text_scale", "1.0"); put("tab_labels", "auto");
        return [...seen, own.theme.disabled, own.note.textContent, own.value("custom_theme")];""",
    )
    assert got == [
        True,
        True,
        True,
        "Kitchen is not answering: what it has set is not known.",
        False,
        "",
        "card #222222; radius 5",
    ]


def test_a_setting_the_panel_does_not_have_is_not_shown(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """delete page.panels.p.tab_labels;
        page.render(true);
        await rest();
        return [own.labels.row.hidden, own.scale.row.hidden];""",
    )
    assert got == [True, False]


def test_the_weather_sky_is_a_setting_of_the_theme(tmp_path: Path) -> None:
    """Locked in a ready-made theme, a switch in Custom, and copied to it with the other settings."""
    got = _look(
        tmp_path,
        """const box = inPage("input").find((i) => i.id === "style-sky");
        const seen = () => [own.fields.disabled, box.checked, screen.screen.classList.contains("sky")];
        const flip = (on) => { box.checked = on; box.onchange(); return [...seen(), own.value("custom_theme")]; };
        const of = {};
        for (const name of ["default", "black", "monochrome", "midnight", "light", "almond", "custom"]) {
          choose(own.theme, name);
          of[name] = seen();
        }
        const off = flip(false);
        const on = flip(true);
        choose(own.theme, "light");
        press("Copy to Custom");
        const copied = [...seen(), own.value("custom_theme").endsWith("; sky off")];
        return [of, off, on, copied, sent];""",
    )
    shown, hidden = [True, True, True], [True, False, False]
    assert got == [
        {
            "default": shown,
            "black": shown,
            "monochrome": hidden,
            "midnight": shown,
            "light": hidden,
            "almond": hidden,
            "custom": [False, True, True],
        },
        [False, False, False, "sky off"],
        [False, True, True, ""],
        [False, False, False, True],
        [],
    ]


def test_a_panel_whose_settings_file_has_no_sky_shows_none(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """put("panel_generation", "i350", { dashboard: "panel-kitchen", weather_sky: "off" });
        page.render(true);
        await rest();
        return [screen.screen.classList.contains("sky"), styleRow("sky").parentNode.textContent.includes("settings file")];""",
    )
    assert got == [False, True]


def test_monochrome_is_black_and_white_but_for_red(tmp_path: Path) -> None:
    code = """(() => {
      const s = m.settingsOf("monochrome");
      return [s.bg, s.card, m.COLORS.filter((key) => s[key] !== "#ffffff"), s.red === m.settingsOf("default").red, s.sky];
    })()"""
    assert _style(tmp_path, code) == ["#000000", "#000000", ["card", "red"], True, False]


def test_what_is_on_can_be_told_apart_where_everything_is_white(tmp_path: Path) -> None:
    """The open tab gets a mark, what is on a lighter shade, and the number of a full slider is dark.
    No other theme has or needs any of it."""
    code = f"""Object.fromEntries({json.dumps(THEMES)}.map((name) => {{
      const s = m.resolve(name, "");
      const dark = ["accent", "blue"].map((key) => m.contrast(m.inkOn(s[key], s.text), s[key]) > 15);
      return [name, [s.mark, m.contrast(s.accentSoft, s.track) > 2, ...dark]];
    }}))"""
    got = _style(tmp_path, code)
    assert got.pop("monochrome") == [True, True, True, True]
    assert set(map(tuple, got.values())) == {(False, False, False, False)}


def test_the_preview_and_the_panel_draw_what_monochrome_needs(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """const seen = () => ["mark", "inked"].map((name) => screen.screen.classList.contains(name));
        const before = seen();
        choose(own.theme, "monochrome");
        return [before, seen(), screen.page.querySelectorAll(".over").map((e) => e["data-number"] ?? e.getAttribute("data-number"))];""",
    )
    assert got == [[False, False], [True, True], ["100%"]]
    bar = (NATIVE / "Bar.qml").read_text("utf-8")
    assert "Style.inkOn(String(bar.fill), String(Theme.text))" in bar
    assert "width: level.visible ? level.width : 0" in bar  # as wide as what is drawn there
    assert "visible: Theme.style.mark" in (NATIVE / "main.qml").read_text("utf-8")


def test_without_the_sky_the_clock_has_to_be_readable_on_the_background(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """choose(own.theme, "custom");
        hex("bg", "#f0f0f0");
        const warned = () => own.unread.textContent.includes("The clock and the weather");
        const on = warned();
        const box = inPage("input").find((i) => i.id === "style-sky");
        box.checked = false; box.onchange();
        return [on, warned()];""",
    )
    assert got == [False, True]


def test_the_preview_stays_while_the_panel_is_away(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """const before = screen.page.textContent;
        const { dashboard, load_entities, ...rest_ } = hass.states[idOf("panel_generation")].attributes;
        hass.states[idOf("panel_generation")] = { state: "unavailable", attributes: {} };
        page.hass = { ...hass };
        page.render(true);
        await rest();
        return screen.page.textContent === before && before.length > 0;""",
    )
    assert got is True


def test_what_became_of_a_save_is_said_on_the_page_of_its_panel(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """refused.push("select.p_theme");
        choose(own.theme, "dusk");
        save();
        page.go("/brilliant-panels/office/appearance");
        await rest();
        const office = [own.note.textContent, own.theme.disabled];
        await tick(31000);
        const later = own.note.textContent;
        page.go("/brilliant-panels/kitchen/appearance");
        await rest();
        return [office, later, own.note.textContent, own.theme.value];""",
    )
    assert got == [
        ["", False],
        "",
        "Not saved to Kitchen (Theme): the panel did not take it.",
        "dusk",
    ]


def test_a_change_the_panel_has_by_now_is_no_change(tmp_path: Path) -> None:
    got = _look(
        tmp_path,
        """choose(own.theme, "dusk");
        put("theme", "dusk");
        const same = own.undo.disabled;
        put("theme", "light");
        return [same, own.theme.value];""",
    )
    assert got == [True, "light"]


@pytest.mark.parametrize(
    ("facts", "tabs", "words"),
    [
        ({}, "HomeMusicSecurityCapture", "Alarm · DisarmedFront Door · Locked"),
        ({"security_tab": "off"}, "HomeMusicCapture", "Alarm · DisarmedFront Door · Locked"),
        ({"security": "off", "security_tab": "off"}, "HomeMusicCapture", ""),
        ({"security_devices": ["front door"]}, "HomeMusicSecurityCapture", "Front Door · Locked"),
    ],
)
def test_the_preview_has_the_alarm_and_locks_the_panel_shows(
    tmp_path: Path, facts: dict[str, Any], tabs: str, words: str
) -> None:
    got = _look(
        tmp_path,
        f"""for (const [key, name, state] of [["security_controls", "", "ok"], ["ring_alarm", "", "disarmed"], ["lock_front_door", "Front Door lock", "locked"]]) {{
          page.panels.p[key] = `sensor.p_${{key}}`;
          hass.entities[`sensor.p_${{key}}`] = {{ device_id: "p", name }};
          says(`sensor.p_${{key}}`, state);
        }}
        const view = {json.dumps(DASHBOARD)};
        view.views[0].sections.unshift({{ cards: [{{ type: "weather-forecast", entity: "weather.home" }}] }});
        ws["lovelace/config"] = () => view;
        put("panel_generation", "i350", {json.dumps(facts)});
        page.render(true);
        await rest();
        return [screen.tabs.textContent, inShadow(".house").filter((el) => !el.classes.has("locks")).map((el) => el.textContent).join("") + inShadow(".locks").map((el) => el.textContent).join("")];
        function inShadow(query) {{ return screen.page.querySelectorAll(query); }}""",
    )
    assert got == [tabs, words]


def test_a_weather_with_days_and_nights_apart_gives_days(tmp_path: Path) -> None:
    given = [
        {
            "datetime": "2026-12-25T18:00",
            "is_daytime": False,
            "condition": "cloudy",
            "temperature": 30,
        },
        {
            "datetime": "2026-12-26T06:00",
            "is_daytime": True,
            "condition": "sunny",
            "temperature": 41,
        },
        {
            "datetime": "2026-12-26T18:00",
            "is_daytime": False,
            "condition": "snowy",
            "temperature": 28,
        },
    ]
    code = f"m.byDay({json.dumps(given)}).map((d) => [d.condition, d.temperature, d.templow])"
    assert _node(tmp_path, "WeatherNote", code) == [["cloudy", 30, 30], ["sunny", 41, 28]]


def test_the_freshest_picture_of_a_ring_camera_is_found_and_its_age(tmp_path: Path) -> None:
    code = """(() => {
      const at = (h, d = 25) => new Date(2026, 11, d, h, 31).getTime();
      const states = {
        "camera.porch": { state: "idle", attributes: { friendly_name: "Porch Live view" } },
        "camera.porch_snapshot": { state: "idle", attributes: { friendly_name: "Porch Snapshot", timestamp: at(16) / 1000 } },
        "sensor.porch_last_activity": { state: new Date(at(9, 24)).toISOString(), attributes: { friendly_name: "Porch Last activity" } },
      };
      const found = m.ring(states, "camera.porch");
      const old = m.age(states, found, at(18));
      delete states["camera.porch_snapshot"];
      const other = m.ring(states, "camera.porch");
      return [found.still, old, m.age(states, found, at(16) + 1000), other.still, m.age(states, other, at(18)), m.age(states, other, at(18, 27)), m.ring(states, "camera.none").still];
    })()"""
    assert _node(tmp_path, "RingStill", code) == [
        "camera.porch_snapshot",
        "From 4:31 PM",
        "From yesterday 9:31 AM",
        "",
        "From yesterday 9:31 AM",
        "From Thu 9:31 AM",
        "",
    ]


# Every kind of tile: what is drawn for it, by the layout's item and the entity's state.
TILES: list[tuple[dict[str, str], str, dict[str, Any], str]] = [
    ({"type": "light", "entity": "light.a"}, "on", {"brightness": 128}, "AOn · 50%50%"),
    ({"type": "light", "entity": "light.a"}, "unavailable", {}, "AUnavailable"),
    ({"type": "fan", "entity": "fan.a"}, "on", {"supported_features": 1, "percentage": 33}, "AOn · 33%33%"),
    ({"type": "fan", "entity": "fan.a"}, "off", {}, "AOff"),
    ({"type": "lock", "entity": "lock.a"}, "jammed", {}, "AJammed"),
    ({"type": "cover", "entity": "cover.a"}, "open", {"current_position": 40, "supported_features": 15}, "AOpen · 40%40%"),
    ({"type": "climate", "entity": "climate.a"}, "heat", {"current_temperature": 20.4, "temperature": 21}, "A20.5°Heat→ 21°"),
    ({"type": "number", "entity": "number.a"}, "5", {"min": 0, "max": 10, "unit_of_measurement": "s"}, "A5 s50%"),
    ({"type": "select", "entity": "select.a"}, "x", {"options": ["x", "y"]}, "Axxy"),
    ({"type": "select", "entity": "select.a"}, "e", {"options": ["a", "b", "c", "d", "e"]}, "Aee"),
    ({"type": "sensor", "entity": "sensor.a"}, "21.46", {"unit_of_measurement": "°C"}, "A21.5°C"),
    ({"type": "binary", "entity": "binary_sensor.a"}, "on", {"device_class": "door"}, "AOpen"),
    ({"type": "media", "entity": "media_player.a"}, "playing", {"media_title": "Song"}, "ASong"),
    ({"type": "scene", "entity": "scene.a"}, "unknown", {}, "A"),
]  # fmt: skip


def test_each_kind_of_tile_says_what_it_says_on_the_panel(tmp_path: Path) -> None:
    given = [
        [item, {"state": s, "attributes": {"friendly_name": "A", **a}}] for item, s, a, _ in TILES
    ]
    code = f"{json.dumps(given)}.map(([item, state]) => m.tileOf(item, state).textContent)"
    assert _node(tmp_path, "brilliant-kiosk-preview", code, HOUSE) == [t[3] for t in TILES]


def test_the_preview_draws_every_tile_the_panel_has() -> None:
    """A new kind of tile in native/Page.qml needs its drawing in the preview."""
    page = (NATIVE / "Page.qml").read_text("utf-8")
    table = re.search(r"files: \(\{(.*?)\}\)", page, re.S)
    assert table
    kinds = set(re.findall(r'"?(\w+)"?: "\w+\.qml"', table.group(1)))
    preview = (HERE / "brilliant-kiosk-preview.js").read_text("utf-8")
    drawn = set(re.findall(r'case "(\w+)":', preview)) | {"hero", "sensor", "binary"}
    assert {"light", "camera"} <= kinds <= drawn
