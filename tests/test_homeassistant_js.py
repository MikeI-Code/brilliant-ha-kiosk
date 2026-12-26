"""The scripts Home Assistant loads (frontend/ of the integration), run with node where there is one."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.test_kiosk_ha_settings import KEYS, TABLE, UNSET, _load

ROOT = Path(__file__).parent.parent
HERE = ROOT / "custom_components" / "brilliant_kiosk" / "frontend"
NODE = shutil.which("node")
RULES = HERE / "brilliant-kiosk-rules.js"
SETTINGS = HERE / "brilliant-kiosk-settings.js"

ALL_ON = {
    "screensaver": "on",
    "night_mode": "on",
    "night_source": "clock",
    "night_tint": "off",
    "smart_dim": "on",
    "motion_wake": "on",
    "motion_shows": "kiosk",
    "idle_brightness": "100",
    "screensaver_secs": "60",
    "night_motion_shows": "nothing",
    "night_idle_brightness": "0",
    "night_screensaver_secs": "0",
    "motion_keeps_open": "on",
    "panel_generation": "i350",
    "kiosk_capture": "on",
    "capture_video": "on",
    "capture_live_view": "on",
    "capture_live_h264": "on",
    "capture_live_still_secs": "60",
}


# As much of a browser as the pages use: elements that hold what is put into them. A list has only
# the values it offers and a slider keeps to its ends, as in a real one. The clock stands still
# until tick() moves it.
BROWSER = r"""
import { mock } from "node:test";
mock.timers.enable({ apis: ["setTimeout", "setInterval", "Date"] });
const { clearTimeout: clear } = globalThis;
globalThis.clearTimeout = (timer) => timer && clear(timer); // some versions of node refuse none
const rest = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); };
const tick = async (ms) => {
  for (let left = ms; left > 0; left -= 500) { mock.timers.tick(Math.min(left, 500)); await rest(); }
};
const matches = (el, query) => query.split(",").some((one) => {
  const [, tag, cls, prop, is] = /^([\w-]+)?(?:\.(\w+))?(?:\[(\w+)(?:=(\w+))?\])?$/.exec(one);
  return (!tag || el.localName === tag) && (!cls || el.classes.has(cls)) && (!prop || (is ? el[prop] === is : el[prop]));
});
globalThis.HTMLElement = class El extends EventTarget {
  localName = ""; childNodes = []; parentNode = null; isConnected = true; dataset = {}; attributes = {};
  classes = new Set(); given = undefined; type = ""; min = null; max = null; step = null; id = "";
  title = ""; name = ""; href = ""; alt = ""; htmlFor = ""; placeholder = ""; accept = "";
  hidden = false; disabled = false; checked = false; indeterminate = false; multiple = false; open = false;
  tabIndex = -1; scrollTop = 0; ariaLabel = null; ariaExpanded = null; ariaHidden = null;
  style = { setProperty(name, value) { this[name] = value; } };
  get children() { return this.childNodes.filter((c) => typeof c !== "string"); }
  get firstElementChild() { return this.children[0] ?? null; }
  get textContent() { return this.childNodes.map((c) => (typeof c === "string" ? c : c.textContent)).join(""); }
  set textContent(text) { this.replaceChildren(String(text)); }
  get className() { return [...this.classes].join(" "); }
  set className(names) { this.classes = new Set(names.split(" ").filter(Boolean)); }
  get classList() {
    const all = this.classes;
    return {
      add: (c) => all.add(c), remove: (c) => all.delete(c), contains: (c) => all.has(c),
      toggle: (c, on = !all.has(c)) => (on ? all.add(c) : all.delete(c)),
    };
  }
  get value() {
    if (this.localName === "select") {
      const offered = this.children.map((o) => o.value);
      return this.given === undefined ? offered[0] ?? "" : offered.includes(this.given) ? this.given : "";
    }
    if (this.type !== "range") return this.given ?? "";
    return String(Math.max(this.min ?? 0, Math.min(this.max ?? 100, Number(this.given ?? 50))));
  }
  set value(value) { this.given = String(value ?? ""); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  closest(tag) { return this.localName === tag ? this : this.parentNode?.closest(tag) ?? null; }
  append(...more) {
    for (const c of more) {
      if (typeof c === "object") { c.parentNode?.childNodes.splice(c.parentNode.childNodes.indexOf(c), 1); c.parentNode = this; }
      this.childNodes.push(typeof c === "object" ? c : String(c));
    }
  }
  replaceChildren(...more) {
    for (const c of this.children) c.parentNode = null;
    this.childNodes = [];
    this.append(...more);
  }
  replaceWith(other) {
    this.parentNode.childNodes[this.parentNode.childNodes.indexOf(this)] = other;
    [other.parentNode, this.parentNode] = [this.parentNode, null];
  }
  contains(other) { return other === this || this.children.some((c) => c.contains(other)); }
  querySelectorAll(query) { return this.children.flatMap((c) => [...(matches(c, query) ? [c] : []), ...c.querySelectorAll(query)]); }
  querySelector(query) { return this.querySelectorAll(query)[0] ?? null; }
  getBoundingClientRect() { return { top: 0, bottom: 100, height: 100, left: 0, width: 20 }; }
  attachShadow() { this.shadowRoot = new HTMLElement(); }
  focus() {}
  click() { if (this.disabled) throw new Error(`disabled: ${this.textContent}`); return this.onclick({ preventDefault() {} }); }
};
const defined = new Map();
globalThis.customElements = { get: (name) => defined.get(name), define: (name, made) => defined.set(name, made) };
globalThis.document = {
  hidden: false,
  createElement: (tag) => Object.assign(new (defined.get(tag) || HTMLElement)(), { localName: tag }),
  createElementNS: (_ns, tag) => document.createElement(tag),
};
globalThis.window = new EventTarget();
window.scrollTo = () => {};
globalThis.location = { pathname: "/", search: "" };
globalThis.history = { pushState: (_s, _t, path) => (location.pathname = path), replaceState() {} };
// Someone at the page: chooses `value`, or ticks or unticks a box.
const choose = (el, value) => {
  if (el.disabled) throw new Error("disabled");
  el[el.type === "checkbox" ? "checked" : "value"] = value;
  el.oninput?.();
  return el.onchange();
};
"""


def _node(tmp_path: Path, name: str, code: str, setup: str = "") -> Any:
    if NODE is None:
        if os.environ.get("CI"):
            pytest.fail("node is not installed: the pages of Home Assistant are not tested")
        pytest.skip("node is not installed")
    # The panel's own files that the pages use lie beside them in Home Assistant.
    for path in [*HERE.glob("*.js"), *HERE.glob("*.mjs")]:
        # Each file fetches the next with the "?v=N" of its own address: here they are plain files.
        text = re.sub(
            r'import\("(\./[\w-]+)\.m?js" \+ V\)', r'import("\1.mjs")', path.read_text("utf-8")
        )
        (tmp_path / path.with_suffix(".mjs").name).write_text(text, "utf-8")
    script = tmp_path / "run.mjs"
    script.write_text(
        f'{setup}\nconst m = await import("./{name}.mjs");\n'
        f"console.log(JSON.stringify({code}));\nprocess.exit(0);",
        "utf-8",
    )
    done = subprocess.run([NODE, str(script)], capture_output=True, text=True, timeout=60)  # noqa: S603
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


# (setting, what is changed from ALL_ON, a part of the reason it does nothing; "" = it is used)
REASONS: list[tuple[str, dict[str, str], str]] = [
    ("photo_level", {}, ""),
    ("photo_level", {"screensaver": "off"}, "screensaver is off"),
    ("photo_level", {"idle_brightness": "0", "screensaver_secs": "0"}, "not shown by day"),
    ("photo_level", {"idle_brightness": "0"}, ""),
    ("night_photo_level", {}, "not shown at night"),
    ("night_photo_level", {"night_motion_shows": "screensaver"}, ""),
    ("night_photo_level", {"night_screensaver_secs": "60"}, ""),
    ("idle_brightness", {}, "screensaver is always on"),
    ("idle_brightness", {"idle_brightness": "50"}, ""),
    ("night_idle_brightness", {}, ""),
    ("night_idle_brightness", {"night_idle_brightness": "100"}, "screensaver is always on"),
    ("min_level", {"smart_dim": "off"}, "Smart dimming is off"),
    ("light_sensor", {"smart_dim": "off"}, "Smart dimming is off"),
    ("light_sensor", {"night_mode": "off"}, ""),
    ("night_tint_strength", {}, "Night red tint is off"),
    ("night_tint_strength", {"night_tint": "on"}, ""),
    ("night_tint_strength", {"night_tint": "on", "night_mode": "off"}, "Night mode is off"),
    ("sleep_start", {"night_mode": "off"}, "Night mode is off"),
    ("sleep_end", {"night_mode": "off"}, "Night mode is off"),
    ("night_entity", {}, "set times"),
    ("night_entity", {"night_source": "entity"}, ""),
    ("night_entity", {"night_source": "entity", "night_mode": "off"}, "Night mode is off"),
    ("motion_stay_score", {}, "photos first"),
    ("motion_stay_score", {"motion_shows": "screensaver_then_kiosk"}, ""),
    (
        "motion_stay_score",
        {"motion_shows": "screensaver_then_kiosk", "panel_generation": "i.MX6"},
        "does not report how strong",
    ),
    # What the panel says about itself counts, not its generation.
    (
        "motion_stay_score",
        {"motion_shows": "screensaver_then_kiosk", "motion_strength": "off"},
        "does not report how strong",
    ),
    ("motion_ends_screensaver", {}, ""),
    ("motion_ends_screensaver", {"motion_wake": "off"}, "brings up nothing"),
    ("motion_ends_screensaver", {"idle_brightness": "50"}, "does not stay on"),
    ("capture_video", {"kiosk_capture": "off"}, "Recording at the panel is off"),
    ("capture_hide_tab", {"kiosk_capture": "off"}, "Recording at the panel is off"),
    ("capture_live_audio", {}, ""),
    ("capture_live_audio", {"capture_live_h264": "off"}, "Only compressed video"),
    (
        "capture_live_still_motion",
        {"capture_live_still_secs": "0"},
        "Dashboard pictures are off",
    ),
    ("capture_live_max_secs", {"capture_video": "off"}, "The camera is off"),
    ("capture_live_still_secs", {"live_view_allowed": "off"}, "Live View is paused"),
    ("live_view_allowed", {}, ""),
    ("live_view_allowed", {"live_view": "blocked"}, "pressed Stop"),
    # An unused screen that is off shows no photos, unless movement lights them.
    ("photo_secs", {"idle_brightness": "0", "screensaver_secs": "0"}, "never shown"),
    (
        "photo_secs",
        {"idle_brightness": "0", "screensaver_secs": "0", "motion_shows": "screensaver"},
        "",
    ),
    (
        "photo_secs",
        {"idle_brightness": "0", "screensaver_secs": "0", "night_motion_shows": "screensaver"},
        "",
    ),
    ("intercom_mic", {"kiosk_intercom": "off"}, "Intercom is off"),
    ("intercom_mic", {"kiosk_intercom": "on"}, ""),
    ("slider_feed_1", {"slider_target_1": "Chandelier"}, "smart bulbs"),
    ("slider_feed_1", {"slider_target_1": "light.porch"}, ""),
    ("slider_gang_1", {"slider_target_1": "light.porch"}, "no wired light"),
    ("slider_gang_1", {"slider_target_1": "Chandelier"}, ""),
]


def test_a_setting_says_why_it_does_nothing(tmp_path: Path) -> None:
    asked = json.dumps([[key, {**ALL_ON, **change}] for key, change, _why in REASONS])
    said = _node(
        tmp_path, "brilliant-kiosk-rules", f"{asked}.map(([key, v]) => m.unusedBecause(key, v))"
    )
    wrong = [
        (key, change, got)
        for (key, change, why), got in zip(REASONS, said, strict=True)
        if (why not in got if why else got)
    ]
    assert wrong == []


def test_panels_are_found_by_their_unique_ids(tmp_path: Path) -> None:
    def entity(unique: str, entity_id: str, **more: Any) -> dict[str, Any]:
        base = {"platform": "mqtt", "device_id": "d1", "disabled_by": None}
        return {**base, "unique_id": unique, "entity_id": entity_id, **more}

    registry = [
        entity("brilliant_0123456789ab_screensaver", "switch.renamed"),
        entity("brilliant_0123456789ab_load_1", "light.hall"),
        entity("brilliant_0123456789ab_min_dim", "sensor.x", disabled_by="integration"),
        entity("zigbee_1", "light.other"),
        entity("brilliant_0123456789ab_screensaver", "switch.y", platform="other", device_id="d2"),
        entity("brilliant_ba9876543210_load", "light.alone", device_id="d3"),
    ]
    found = _node(tmp_path, "brilliant-kiosk-rules", f"m.panelsOf({json.dumps(registry)})")
    assert found == {"d1": {"screensaver": "switch.renamed", "load_1": "light.hall"}}


def test_times_and_durations_are_said_as_home_assistant_does(tmp_path: Path) -> None:
    got = _node(
        tmp_path,
        "brilliant-kiosk-settings",
        """[m.timeText("21:05", true), m.timeText("00:30", true), m.timeText("06:30", false),
        m.twelveHour({time_format: "12"}), m.twelveHour({time_format: "24", language: "en"}),
        m.twelveHour({time_format: "language", language: "en"}),
        m.twelveHour({time_format: "language", language: "de"}),
        m.stops(10, 600, [47]).slice(0, 4), m.stops(10, 600).at(-1),
        m.stops(10, 3600).every((s, i, a) => !i || s > a[i - 1])]""",
    )
    assert got[:7] == ["9:05 PM", "12:30 AM", "06:30", True, False, True, False]
    assert got[7:] == [[10, 15, 20, 25], 600, True]


def test_an_empty_text_is_empty_and_not_unknown(tmp_path: Path) -> None:
    entities = {"a": "text.a", "b": "number.b", "c": "text.c"}
    states = {"text.a": {"state": "unknown"}, "number.b": {"state": "unavailable"}}
    code = f"m.valuesOf({json.dumps(entities)}, {json.dumps(states)})"
    assert _node(tmp_path, "brilliant-kiosk-rules", code) == {"a": ""}


@pytest.mark.parametrize(
    ("change", "by_day", "at_night"),
    [
        ({"motion_ends_screensaver": "off"}, "photos stay until you touch", "Only a touch"),
        (
            {"motion_ends_screensaver": "off", "night_motion_shows": "kiosk"},
            "photos stay until you touch",
            "Any movement opens the controls.",
        ),
        ({"motion_ends_screensaver": "on"}, "Any movement opens the controls.", "Only a touch"),
        ({"motion_wake": "off", "night_motion_shows": "kiosk"}, "Only a touch", "Only a touch"),
        (
            {
                "motion_shows": "screensaver",
                "screensaver": "off",
                "night_motion_shows": "screensaver",
            },
            "lights the dimmed screen for 1 min",
            "lights the dimmed screen for 1 min",
        ),
        (
            {"night_motion_shows": "screensaver", "night_screensaver_secs": "20"},
            "",
            "lights the photos for 20 sec",
        ),
        ({"motion_shows": "screensaver_then_kiosk"}, "strength 60 or more for 3 sec", "Only"),
        (
            {
                "motion_shows": "screensaver_then_kiosk",
                "night_motion_shows": "screensaver",
                "night_idle_brightness": "20",
                "night_screensaver_secs": "20",
            },
            "The photos are always up. The controls open once",
            "up at 20 %. Any movement brightens them to [27 %](night_photo_level) for 20 sec.",
        ),
        (
            {"motion_shows": "screensaver_then_kiosk", "panel_generation": "i.MX6"},
            "after 15 sec of movement without a break",
            "Only a touch",
        ),
    ],
)
def test_the_page_says_how_the_controls_open(
    tmp_path: Path, change: dict[str, str], by_day: str, at_night: str
) -> None:
    numbers = {"motion_stay_score": "60", "motion_strong_secs": "3"}
    values = json.dumps({**ALL_ON, **numbers, **change})
    code = f"[m.motionStory({values}, m.DAY), m.motionStory({values}, m.NIGHT)]"
    said = _node(tmp_path, "brilliant-kiosk-rules", code)
    assert by_day in said[0]
    assert at_night in said[1]


@pytest.mark.parametrize(
    ("key", "change", "says"),
    [
        ("motion_keeps_open", {}, "close 5 min after the last touch or movement"),
        ("motion_keeps_open", {}, "(3 min at night)"),
        (
            "motion_keeps_open",
            {"motion_keeps_open": "off"},
            "even if someone is still moving (3 min at night). To change",
        ),
        ("motion_keeps_open", {"night_mode": "off"}, "however slight. To change"),
    ],
)
def test_the_page_says_whether_movement_counts_like_a_touch(
    tmp_path: Path, key: str, change: dict[str, str], says: str
) -> None:
    values = json.dumps({**ALL_ON, **change})
    code = f"m.withoutLinks(m.SECTIONS.flatMap((s) => s.items).find((i) => i.key === {key!r}).hint({values}))"
    assert says in _node(tmp_path, "brilliant-kiosk-rules", code)


def test_a_copy_turns_off_what_only_shows_as_off(tmp_path: Path) -> None:
    """The target stores live view on, which shows as off while recording is off. Copying from a
    panel with recording on and live view off must not bring it on."""
    code = """await (async () => {
      const stored = {kiosk_capture: "off", capture_video: "off", capture_live_view: "on"};
      const source = {kiosk_capture: "on", capture_video: "on", capture_live_view: "off"};
      const panels = {a: {}, b: {}};
      for (const k in source) { panels.a[k] = "switch.a_" + k; panels.b[k] = "switch.b_" + k; }
      const states = {};
      const show = () => {
        for (const k in source) states["switch.a_" + k] = {state: source[k]};
        const on = stored.kiosk_capture === "on" && stored.capture_video === "on";
        for (const k in stored) states["switch.b_" + k] = {state: stored[k]};
        if (!on) states["switch.b_capture_live_view"] = {state: "off"};
      };
      show();
      const order = [];
      const page = Object.create(m.BrilliantKioskSettings.prototype);
      page.panels = panels;
      page.deviceName = (id) => id;
      page._hass = {states, callService: async (_d, service, {entity_id}) => {
        const key = entity_id.slice("switch.b_".length);
        // A panel with its microphone locked takes recording only once the camera is on.
        if (key === "kiosk_capture" && stored.capture_video !== "on") throw new Error("refused");
        stored[key] = service === "turn_on" ? "on" : "off";
        order.push(key);
        show();
      }};
      const said = await page.copy("a", ["b"], ["Camera & Live View"], () => {});
      return {stored, said, order};
    })()"""
    got = _node(tmp_path, "brilliant-kiosk-settings", code)
    assert got["stored"] == {
        "kiosk_capture": "on",
        "capture_video": "on",
        "capture_live_view": "off",
    }
    assert got["said"] == "2 settings changed."
    assert got["order"] == ["capture_live_view", "capture_video", "kiosk_capture"]


def test_a_copy_goes_to_all_panels_at_once_and_to_each_in_one_message(tmp_path: Path) -> None:
    code = """await (async () => {
      const panels = {}, states = {};
      for (const p of ["a", "b", "c"]) {
        panels[p] = {day_level: `number.${p}_day`, night_motion_shows: `select.${p}_wake`,
          firmware_updates_disabled: `switch.${p}_fw`, settings_change: `sensor.${p}`};
        states[`number.${p}_day`] = {state: p === "a" ? "9" : "15"};
        states[`select.${p}_wake`] = {state: p === "a" ? "kiosk" : "nothing"};
        states[`switch.${p}_fw`] = {state: p === "a" ? "on" : "off"};
        states[`sensor.${p}`] = {state: "none", attributes: {settings_topic: `kiosk/${p}/settings/set`}};
      }
      const page = Object.create(m.BrilliantKioskSettings.prototype);
      const sent = [], told = [];
      Object.assign(page, {panels, deviceName: (id) => id});
      page._hass = {states, callService: async (domain, service, {topic, payload, entity_id}) => {
        if (domain === "switch") {
          states[entity_id] = {state: service === "turn_on" ? "on" : "off"};
          return;
        }
        sent.push([domain, service, topic, JSON.parse(payload)]);
        const p = topic.split("/")[1];
        setTimeout(() => {
          states[`number.${p}_day`] = {state: "9"};
          states[`select.${p}_wake`] = {state: "kiosk"};
        }, 50);
      }};
      const titles = ["Motion", "Backlight", "System"];
      const said = await page.copy("a", ["b", "c"], titles, (text, done) => told.push([text, done]));
      return {sent, said, first: told[0], last: told.at(-1)[1]};
    })()"""
    got = _node(tmp_path, "brilliant-kiosk-settings", code)
    wanted = {"day_level": "9", "night_motion_shows": "kiosk"}
    assert got["sent"] == [["mqtt", "publish", f"kiosk/{p}/settings/set", wanted] for p in "bc"]
    assert got["said"] == "6 settings changed."
    assert got["first"] == ["0 of 6 settings copied. Working on: b, c", 0]
    assert got["last"] == 1


MQTT = _load()


def test_the_progress_of_a_copy_goes_on_while_a_panel_restarts(tmp_path: Path) -> None:
    """All its settings are away then, also those that it had from the start."""
    code = """await (async () => {
      const keys = ["day_level", "photo_level", "idle_dim_secs", "photo_secs"];
      const panels = {}, states = {};
      const show = (p, all) => keys.forEach((k, i) => (states[`number.${p}_${k}`] = {state: all[i]}));
      for (const p of ["a", "b"]) {
        panels[p] = {settings_change: `sensor.${p}`};
        for (const k of keys) panels[p][k] = `number.${p}_${k}`;
        states[`sensor.${p}`] = {state: "none", attributes: {settings_topic: `kiosk/${p}/settings/set`}};
      }
      show("a", ["9", "7", "120", "20"]);
      show("b", ["15", "7", "120", "15"]);
      const page = Object.create(m.BrilliantKioskSettings.prototype), told = [];
      Object.assign(page, {panels, deviceName: (id) => id});
      page._hass = {states, callService: async () => {
        setTimeout(() => show("b", ["9", "7", "120", "15"]), 100);
        setTimeout(() => show("b", keys.map(() => "unavailable")), 700);
        setTimeout(() => show("b", ["9", "7", "120", "20"]), 1500);
      }};
      const said = await page.copy("a", ["b"], ["Backlight", "Screensaver"], (_, done) => told.push(done));
      return {said, told: [...new Set(told)]};
    })()"""
    got = _node(tmp_path, "brilliant-kiosk-settings", code)
    assert got == {"said": "2 settings changed.", "told": [0, 0.5, 1]}


def test_what_a_panel_does_not_take_together_is_copied_by_itself(tmp_path: Path) -> None:
    """Every setting the page copies is one of SETTINGS, or named in ALONE."""
    code = """(m.COPIED_KEYS)"""
    copied = set(_node(tmp_path, "brilliant-kiosk-settings", code))
    assert copied - set(MQTT.SETTING_BY_KEY) == {"firmware_updates_disabled", "speaker_volume"}


def _entity(kind: str, state: str, **attributes: Any) -> dict[str, Any]:
    return {"kind": kind, "state": state, "attributes": attributes}


def _panel() -> dict[str, Any]:
    """What a panel with two wired lights gives Home Assistant, each setting as its own table has
    it. Everything another setting could keep off is on."""
    in_use = {
        **UNSET,
        **{key: value for key, value in ALL_ON.items() if key in UNSET},
        "motion_shows": "screensaver_then_kiosk",
        "night_tint": "on",
        "kiosk_intercom": "on",
    }
    told = ("min", "max", "step", "options", "unit_of_measurement")
    entities = {}
    for s in TABLE:
        config = MQTT.setting_config(s, "base")
        state = in_use[s.key].lower() if s.kind == "switch" else in_use[s.key]
        attributes = {name: config[name] for name in told if name in config}
        entities[s.key] = _entity(s.kind, state, explanation=s.says, **attributes)
    wired = ["Ceiling", "Porch"]
    for n, (load, name) in enumerate(zip(("load", "load_1"), wired, strict=True)):
        entities[load] = _entity(
            "light", "on", brightness=255, supported_color_modes=["brightness"]
        )
        entities[f"load_name_{n}"] = _entity("text", name, max=32)
        entities[f"slider_target_{n + 1}"] = _entity("text", name)
        entities[f"slider_gang_{n + 1}"] = _entity("number", str(n + 1))
        entities[f"slider_feed_{n + 1}"] = _entity("text", "")
    entities["panel_generation"] = _entity(
        "sensor", "i350", wired_loads=wired, motion_strength=True
    )
    entities["settings_change"] = _entity("sensor", "none")
    entities["live_view"] = _entity("sensor", "ready")
    entities["live_view_allowed"] = _entity("switch", "on")
    entities["firmware_updates_disabled"] = _entity("switch", "off")
    return entities


# Home Assistant with the panels p and q. It says so at every change by a new `hass`, as the real
# one does. `sent` is what the panels were told; they answer only through put(), or with `answers`.
# A service that is not there for the entity, or without its value, is refused and not in `sent`.
HOUSE = (
    BROWSER
    + f"const PANEL = {json.dumps(_panel())};\n"
    + r"""
let page, answers = false;
const sent = [], refused = [], registry = [];
const ws = {
  "config/entity_registry/list": () => registry,
  "frontend/get_user_data": () => ({}),
  "media_source/browse_media": () => ({ children: [] }),
};
const services = {
  "switch.turn_on": [], "switch.turn_off": [], "light.toggle": [], "light.turn_on": [], "light.turn_off": [],
  "select.select_option": ["option"], "number.set_value": ["value"], "text.set_value": ["value"],
};
let hass = {
  states: {}, entities: {}, devices: {}, areas: {}, panels: {}, locale: { time_format: "12", language: "en" },
  callWS: async (message) => ws[message.type](message),
  callService: async (domain, service, { entity_id, ...data }) => {
    const needs = entity_id.startsWith(`${domain}.`) && services[`${domain}.${service}`];
    if (!needs || needs.some((name) => !(name in data))) throw new Error(`no ${domain}.${service} for ${entity_id}`);
    const value = Object.values(data)[0] ?? service;
    sent.push([entity_id, value]);
    await null;
    if (refused.includes(entity_id)) throw new Error("refused");
    if (answers) says(entity_id, { turn_on: "on", turn_off: "off" }[value] ?? String(value));
  },
};
const says = (id, state, attributes = {}) => {
  const now = { state, attributes: { ...hass.states[id]?.attributes, ...attributes }, last_updated: Math.random() };
  hass = { ...hass, states: { ...hass.states, [id]: now } };
  if (page) page.hass = hass;
};
const idOf = (key, device = "p") => `${PANEL[key].kind}.${device}_${key}`;
const put = (key, state, attributes) => says(idOf(key), state, attributes);
const settle = (rooms) => {
  for (const [device, room] of Object.entries(rooms)) {
    hass.areas[device] = { name: room };
    hass.devices[device] = { area_id: device, name: `${room} Brilliant panel` };
    for (const [key, { state, attributes }] of Object.entries(PANEL)) {
      const id = idOf(key, device);
      const unique_id = `brilliant_${{ p: "0", q: "1" }[device].repeat(12)}_${key}`;
      registry.push({ platform: "mqtt", device_id: device, disabled_by: null, unique_id, entity_id: id });
      hass.entities[id] = { device_id: device };
      says(id, state, attributes);
    }
  }
};
"""
)

PAGE = """await (async () => {
  settle({ p: "Kitchen", q: "Office" });
  page = new m.BrilliantKioskSettings();
  page.panel = "p";
  page.hass = hass;
  await rest();
  const row = (key) => page.rows.find((r) => r.item.key === key);
  const note = (key) => row(key).note.textContent;
  const box = (key) => row(key).controls.querySelector("input,select");
  // What the control of a setting says: of a slider, the words beside it.
  const shows = (key) => {
    const said = row(key).controls.querySelector(".val"), el = box(key);
    if (said) return said.textContent;
    if (el.localName !== "select") return el.type === "checkbox" ? el.checked : el.value;
    return el.children.find((o) => o.value === el.value).textContent;
  };
  const press = (within, text) => within.querySelectorAll("button").find((b) => b.textContent.startsWith(text)).click();
  %s
})()"""


def _page(tmp_path: Path, steps: str) -> Any:
    return _node(tmp_path, "brilliant-kiosk-settings", PAGE % steps, HOUSE)


def test_every_setting_of_the_panel_has_a_row_with_its_control(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """return page.rows.map((r) => [
          r.item.key, r.label, r.el.hidden ? "" : r.why.textContent, r.controls.querySelectorAll("input,select,button").length,
        ]);""",
    )
    # The two halves of the night row, and the switch that is the short form of its select.
    # What motion brings up, whose row is two settings of the panel.
    # And the colour of the faceplate, which has its swatches at the top of the panel's page.
    inside = {
        "sleep_start",
        "sleep_end",
        "night_entity",
        "motion_wake",
        "screensaver",
        "motion_ends_screensaver",
        "faceplate_color",
    }
    others = {"live_view_allowed", "firmware_updates_disabled"}
    elsewhere = {"theme", "custom_theme", "text_scale", "tab_labels"}  # on the Appearance page
    of_lights = {f"load_name_{n}" for n in (0, 1)} | {
        f"slider_{what}_{n}" for what in ("target", "feed") for n in (1, 2)
    }
    assert {key for key, *_ in got} == set(KEYS) - inside - elsewhere | others | of_lights
    assert [row for row in got if not row[1] or not row[3]] == []
    unused = {key: why for key, _label, why, _controls in got if why}
    bulbs = "Not used: Only for a slider that controls smart bulbs."
    assert unused == {
        "idle_brightness": "Not used: The screensaver is always on.",
        "night_level": "Not used: Smart dimming sets the screen backlight at night.",
        "night_photo_level": "Not used: The screensaver is not shown at night.",
        "slider_feed_1": bulbs,
        "slider_feed_2": bulbs,
    }


def test_each_kind_of_control_shows_its_setting_and_sends_what_is_chosen(tmp_path: Path) -> None:
    """The sliders for times have their stops by number: what is sent is the seconds."""
    # (setting, what it shows, what is chosen, what it shows then, what the panel is sent)
    table = [
        ("kiosk_voice", False, True, True, "turn_on"),
        ("stock_art", "My Photos", "color", "Color", "color"),
        (
            "capture_live_h264",
            "Compressed video (H.264)",
            "off",
            "Picture by picture (MJPEG)",
            "turn_off",
        ),
        ("day_level", "100 %", "9", "60 %", 9),
        ("night_idle_brightness", "Off", "3", "Photos at 20 %", 20),
        ("night_screensaver_secs", "Don't show it", "1", "10 sec", 10),
        ("idle_dim_secs", "5 min", "1", "15 sec", 15),
        ("motion_strong_secs", "1 sec", "4", "5 sec", 5),
        ("capture_live_max_secs", "10 min", "999", "No limit", 0),
        ("capture_live_still_secs", "1 min", "0", "Off", 0),
        ("light_sensor", "No sensor", "sensor.hall", "Hall", "sensor.hall"),
        ("load_name_0", "Ceiling", " Big lamp ", "Big lamp", "Big lamp"),
        ("smart_dim", True, False, False, "turn_off"),
    ]
    got = _page(
        tmp_path,
        f"""says("sensor.hall", "12", {{ unit_of_measurement: "lx", friendly_name: "Hall" }});
        return {json.dumps(table)}.map(([key, , choice]) => {{
          const before = shows(key);
          choose(box(key), choice);
          const [id, value] = sent.at(-1);
          return [key, before, choice, shows(key), value, id === idOf(key)];
        }});""",
    )
    assert got == [[*row, True] for row in table]


def test_a_control_offers_what_suits_the_panel_and_its_other_settings(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """const photos = box("stock_art").children.map((o) => o.textContent);
        put("day_level", "9");
        put("panel_generation", "i.MX6", { motion_strength: false });
        return [photos, box("min_level").max, shows("motion_strong_secs")];""",
    )
    # The panel takes one more choice of photos, an older one. The darkest backlight is no brighter
    # than the day's. And a panel that only says "movement" says so for 12 seconds after one.
    assert got == [["My Photos", "Built-in Pictures", "Both", "Color"], 9, "13 sec"]


COLOR = """put("stock_art", "color");
const at = () => row("screensaver_color");
const inputs = (type) => at().controls.querySelectorAll("input").filter((i) => i.type === type);
const seen = () => [inputs("color").map((i) => i.value), at().controls.querySelector("select").hidden];
// The panel takes what was sent last, and what that was.
const last = () => { const value = sent.at(-1)[1]; put("screensaver_color", value); return value; };
"""


def test_a_color_is_picked_or_typed_and_a_wrong_one_is_not_sent(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        COLOR
        + """choose(inputs("color")[0], "#336699");
        const picked = last();
        choose(inputs("text")[0], "FA0");
        const typed = last(), before = sent.length;
        choose(inputs("text")[0], "blue");
        return [picked, typed, sent.length - before, inputs("text")[0].value, note("screensaver_color")];""",
    )
    refused = '"blue" is not a hex color. Use six digits, like #1B2A41.'
    assert got == ["#336699", "#ffaa00", 0, "#FFAA00", refused]


def test_more_colors_make_a_gradient_with_a_direction(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        COLOR
        + """put("screensaver_color", "#000000");
        const one = seen();
        press(at().controls, "Make a gradient");
        const two = [last(), ...seen()];
        choose(at().controls.querySelector("select"), "90");
        const turned = last();
        press(at().controls, "Add a color");
        last();
        press(at().controls, "Add a color");
        const more = at().controls.querySelectorAll("button").find((b) => b.textContent === "Add a color");
        const full = [seen()[0].length, more.hidden];
        for (let i = 0; i < 3; i++) { last(); press(at().controls, "\\u00d7"); }
        return [one, two, turned, full, seen()];""",
    )
    assert got[0] == [["#000000"], True]
    assert got[1] == ["#000000 #666666 180", ["#000000", "#666666"], False]
    assert got[2:4] == ["#000000 #666666 90", [4, True]]
    assert got[4][1] is True
    assert len(got[4][0]) == 1


def test_a_color_being_chosen_is_left_alone_when_the_panel_changes_something(
    tmp_path: Path,
) -> None:
    got = _page(
        tmp_path,
        COLOR
        + """const pick = inputs("color")[0];
        pick.value = "#abcdef";
        pick.oninput();
        put("day_level", "9");
        const choosing = inputs("color")[0].value;
        pick.onblur();
        put("day_level", "8");
        return [choosing, inputs("color")[0].value, inputs("color")[0] === pick];""",
    )
    assert got == ["#abcdef", "#000000", True]


def test_a_name_being_typed_is_left_alone_when_the_panel_changes_something(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """const input = box("load_name_0");
        input.value = "Big la";
        input.oninput();
        put("day_level", "9");
        const typing = input.value;
        input.onblur();
        put("day_level", "8");
        return [typing, input.value];""",
    )
    assert got == ["Big la", "Ceiling"]


def test_lights_are_picked_from_a_list_and_taken_away_again(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """answers = true;
        says("light.sofa", "off", { friendly_name: "Sofa" });
        const pick = async (key, button, light) => {
          press(row(key).controls, button);
          press(row(key).controls.querySelector("ul"), light);
          await rest();
        };
        await pick("gesture_lights", "Add a light", "Sofa");
        await pick("gesture_lights", "Add a light", "light.p_load_1");
        press(row("gesture_lights").controls, "\\u00d7");
        await rest();
        await pick("slider_target_1", "Choose a light", "Sofa");
        choose(row("slider_feed_1").controls.querySelector("select"), "Ceiling");
        return sent;""",
    )
    assert got == [
        ["text.p_gesture_lights", "light.sofa"],
        ["text.p_gesture_lights", "light.sofa,light.p_load_1"],
        ["text.p_gesture_lights", "light.p_load_1"],
        ["text.p_slider_target_1", "light.sofa"],
        ["text.p_slider_feed_1", "Ceiling"],
    ]


def test_live_view_is_paused_and_resumed_until_someone_stops_it_at_the_panel(
    tmp_path: Path,
) -> None:
    got = _page(
        tmp_path,
        """const seen = [];
        const look = () => {
          const [said, act] = row("live_view_allowed").controls.children;
          seen.push([said.textContent, act.textContent, act.disabled]);
          return act;
        };
        look().click();
        put("live_view_allowed", "off");
        look().click();
        put("live_view_allowed", "off", { again: true });
        put("live_view", "blocked");
        page.pending = {};
        page.update();
        look();
        return [seen, sent.map(([, service]) => service)];""",
    )
    assert got == [
        [
            ["Ready", "Pause", False],
            ["Paused", "Resume", False],
            ["Stopped at the panel", "Resume", True],
        ],
        ["turn_off", "turn_on"],
    ]


def test_a_row_that_does_nothing_is_greyed_and_one_that_is_beside_the_point_is_gone(
    tmp_path: Path,
) -> None:
    got = _page(
        tmp_path,
        """const keys = ["kiosk_capture", "capture_video", "capture_live_size", "day_level", "motion_stay_score"];
        const look = () => keys.map((key) => [row(key).el.hidden, box(key).disabled, row(key).why.textContent]);
        const before = look();
        put("kiosk_capture", "off");
        put("motion_shows", "kiosk");
        put("day_level", "unavailable");
        const after = look();
        page.known = {};
        page.remember();
        page.update();
        return [before, after, look()[3]];""",
    )
    fine, off = [False, False, ""], "Not used: Recording at the panel is off."
    assert got[0] == [fine] * 5
    # The camera can still be turned on first: a panel with a locked microphone wants it that way.
    assert got[1][:4] == [fine, [False, False, off], [False, True, off], fine]
    assert got[1][4][0] is True
    assert got[2] == [False, True, "Not known until the panel answers."]


def test_a_change_shows_before_the_panel_has_taken_it(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """choose(box("capture_video"), false);
        const at_once = [shows("capture_video"), note("capture_video")];
        put("capture_video", "off");
        const then = [shows("capture_video"), note("capture_video"), Object.keys(page.pending)];
        await tick(3000);
        return [at_once, then, note("capture_video")];""",
    )
    assert got == [[False, "Saving…"], [False, "Saved", []], ""]


def test_a_quick_change_of_mind_waits_for_the_first_answer(tmp_path: Path) -> None:
    """Off and on again before the panel has said anything: the page stays with what was chosen
    last, and the panel ends there too."""
    got = _page(
        tmp_path,
        """page.save("capture_video", "off");
        page.save("capture_video", "on");
        const before = [page.values().capture_video, sent.length];
        put("capture_video", "off");
        const between = page.values().capture_video;
        put("capture_video", "on");
        return [before, between, page.values().capture_video, sent, Object.keys(page.pending)];""",
    )
    assert got == [
        ["on", 1],
        "on",
        "on",
        [["switch.p_capture_video", "turn_off"], ["switch.p_capture_video", "turn_on"]],
        [],
    ]


def test_settings_stay_as_they_were_while_the_panel_restarts_something(tmp_path: Path) -> None:
    """Moving a slider restarts the camera service: the switches beside it must not look off."""
    got = _page(
        tmp_path,
        """put("capture_live_view", "unavailable");
        const away = page.values().capture_live_view;
        put("capture_live_view", "unknown");
        return [away, page.values().capture_live_view];""",
    )
    assert got == ["on", "on"]


def test_a_change_the_panel_missed_is_sent_again(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """page.save("capture_video", "off");
        put("capture_video", "unavailable");
        page.save("capture_live_max_secs", "300");
        put("capture_video", "on");
        await tick(1700);
        put("capture_video", "off");
        put("capture_live_max_secs", "300");
        return [sent, Object.keys(page.pending)];""",
    )
    assert got == [
        [
            ["switch.p_capture_video", "turn_off"],
            ["number.p_capture_live_max_secs", 300],
            ["switch.p_capture_video", "turn_off"],
        ],
        [],
    ]


def test_a_change_made_while_the_panel_is_away_is_sent_when_it_is_back(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """put("capture_video", "unavailable");
        page.save("capture_video", "off");
        const first = sent.length;
        put("capture_video", "on");
        await tick(1700);
        const then = [...sent];
        put("capture_video", "off");
        return [first, then, Object.keys(page.pending)];""",
    )
    assert got == [0, [["switch.p_capture_video", "turn_off"]], []]


def test_a_refusal_puts_the_old_value_back(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """const taken = page.save("capture_video", "off");
        put("settings_change", "refused", {entity: "capture_video", reason: "locked_by_x"});
        return [await taken, shows("capture_video"), note("capture_video")];""",
    )
    assert got == [False, True, "The panel did not take this (locked by x)."]


@pytest.mark.parametrize(
    ("before", "wait"),
    [("", "await tick(31000);"), ('refused.push("switch.p_capture_video");', "await rest();")],
    ids=["no answer", "rejected"],
)
def test_a_change_nothing_came_of_puts_the_old_value_back(
    tmp_path: Path, before: str, wait: str
) -> None:
    """Or the page would go on showing a camera as off that is on."""
    got = _page(
        tmp_path,
        f"""{before}
        const taken = page.save("capture_video", "off");
        const at_once = shows("capture_video");
        {wait}
        const then = await Promise.race([taken, "still waits"]);
        return [at_once, shows("capture_video"), note("capture_video"), then];""",
    )
    assert got == [False, True, "The panel did not take this.", False]


def test_a_panel_that_is_away_has_two_minutes_to_come_back(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """put("capture_video", "unavailable");
        const taken = page.save("capture_video", "off");
        await tick(119000);
        const before = [shows("capture_video"), note("capture_video")];
        await tick(2000);
        return [before, shows("capture_video"), note("capture_video"), await taken, sent];""",
    )
    assert got == [[False, "Saving…"], True, "The panel did not take this.", False, []]


def test_a_refused_change_does_not_take_a_newer_one_with_it(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """page.save("capture_live_max_secs", "20");
        page.save("capture_live_max_secs", "300");
        put("settings_change", "refused", {entity: "capture_live_max_secs", reason: "too_low"});
        const then = [...sent];
        put("capture_live_max_secs", "300");
        return [then, Object.keys(page.pending), note("capture_live_max_secs")];""",
    )
    limit = "number.p_capture_live_max_secs"
    assert got == [[[limit, 20], [limit, 300]], [], "Saved"]


def test_a_switch_that_is_kept_off_can_be_turned_off_for_good(tmp_path: Path) -> None:
    """Its state is off while the camera is off; beside it the panel says what is stored."""
    got = _page(
        tmp_path,
        """put("capture_video", "off");
        put("capture_live_view", "off", {stored: "ON", blocked_by: "capture_camera_is_off"});
        const shown = page.values().capture_live_view;
        page.save("capture_video", "on");
        page.save("capture_live_view", "off");
        put("day_level", "9"); // the panel has not answered yet
        const waits = note("capture_live_view");
        put("capture_live_view", "off", {stored: "OFF", blocked_by: ""});
        return [shown, sent, waits, page.values().capture_live_view, note("capture_live_view")];""",
    )
    assert got == [
        "on",
        [["switch.p_capture_video", "turn_on"], ["switch.p_capture_live_view", "turn_off"]],
        "Saving…",
        "off",
        "Saved",
    ]


def test_a_switch_that_a_privacy_lock_keeps_off_shows_off(tmp_path: Path) -> None:
    """No rule of the page knows the locks: it would show on, with nothing said about why not."""
    got = _node(
        tmp_path,
        "brilliant-kiosk-rules",
        """[
          m.shownOf("switch.x", {state: "off", attributes: {stored: "ON", blocked_by: "locked_by_allow_camera"}}),
          m.shownOf("switch.x", {state: "off", attributes: {stored: "ON", blocked_by: "microphone_locked_and_camera_off"}}),
          m.shownOf("switch.x", {state: "off", attributes: {stored: "ON", blocked_by: "capture_is_off"}}),
          m.shownOf("switch.x", {state: "on", attributes: {}}),
          m.shownOf("select.x", {state: "mix", attributes: {stored: "ON"}}),
        ]""",
    )
    assert got == ["off", "off", "on", "on", "mix"]


def test_a_copy_takes_what_the_source_does_and_not_what_it_has_in_store(tmp_path: Path) -> None:
    """A switch kept off on the source goes as off: nothing is turned on at a panel where it could
    run. And the colour of a faceplate is that panel's own."""
    got = _node(
        tmp_path,
        "brilliant-kiosk-settings",
        """(() => {
          const page = Object.create(m.BrilliantKioskSettings.prototype);
          const ids = (p) => ({kiosk_capture: `switch.${p}_capture`, capture_video: `switch.${p}_video`,
            faceplate_color: `select.${p}_color`, screensaver: `switch.${p}_saver`});
          const states = {};
          for (const p of ["a", "b"]) for (const id of Object.values(ids(p))) states[id] = {state: "on", attributes: {}};
          states["switch.a_video"] = {state: "off", attributes: {stored: "ON", blocked_by: "capture_is_off"}};
          states["switch.a_capture"].state = "off";
          states["select.a_color"].state = "black";
          states["select.b_color"].state = "white";
          Object.assign(page, {panels: {a: ids("a"), b: ids("b")}, _hass: {states}});
          const {all, offs} = page.wanted("a", "b", ["Camera & Live View", "System"]);
          return [Object.fromEntries(all), offs.map(([k]) => k)];
        })()""",
    )
    assert got == [{"kiosk_capture": "off", "capture_video": "off"}, ["capture_video"]]


def test_a_switch_kept_off_by_another_one_shows_the_choice_that_is_stored(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """put("capture_video", "off");
        put("capture_live_view", "off", {stored: "ON", blocked_by: "capture_camera_is_off"});
        const kept = page.values().capture_live_view;
        put("capture_video", "on");
        put("capture_live_view", "on", {stored: "ON", blocked_by: ""});
        const free = page.values().capture_live_view;
        put("capture_live_view", "off", {stored: "OFF", blocked_by: ""});
        return [kept, free, page.values().capture_live_view];""",
    )
    assert got == ["on", "on", "off"]


OLD_FOLDER = "Brilliant Panels/Den"
MOVE = """const folder = (name) => "media-source://media_source/local/" + name;
  const photo = (title) => ({ title, media_content_id: `${folder("Brilliant Panels/Den")}/${title}` });
  const done = [];
  ws["media_source/browse_media"] = ({ media_content_id: id }) =>
    ({ children: id === folder("Brilliant Panels/Den") ? [photo("a.jpg"), photo("b.jpg")] : [] });
  ws["media_source/resolve_media"] = ({ media_content_id: id }) => ({ url: `/media/${id.split("/").at(-1)}` });
  ws["media_source/local_source/remove"] = ({ media_content_id: id }) => done.push(`remove ${id.split("/").at(-1)}`);
  hass.fetchWithAuth = async (url, { body } = {}) => {
    if (!body) return { ok: url !== fails, blob: async () => new Blob(["photo"]) };
    const name = body.get("file").name;
    const ok = body.get("media_content_id") === folder("Brilliant Panels/Kitchen") && fails !== `upload ${name}`;
    if (ok) done.push(`put ${name}`);
    return { ok, status: ok ? 200 : 413 };
  };
  put("ha_photo_folder", "Brilliant Panels/Den");
  answers = true;
  const moving = press(row("ha_photo_folder").controls, 'Move photos to "Kitchen"');
"""
MOVED = """await moving;
  await tick(3000);  // longer than a "Saved" stays
  return [done, sent.map(([, value]) => value), shows("ha_photo_folder"), note("ha_photo_folder")];"""


def test_photos_move_to_the_panels_new_folder_one_by_one(tmp_path: Path) -> None:
    done, sent, shown, said = _page(tmp_path, "const fails = '';" + MOVE + MOVED)
    assert done == ["put a.jpg", "remove a.jpg", "put b.jpg", "remove b.jpg"]
    assert sent == ["Brilliant Panels/Kitchen"]
    assert shown == "Brilliant Panels/Kitchen (this panel's own)"
    assert said == "2 moved. The old folder is empty now and can be deleted in Media."


@pytest.mark.parametrize("fails", ["/media/b.jpg", "upload b.jpg"], ids=["read", "upload"])
def test_a_photo_that_could_not_be_copied_is_not_removed(tmp_path: Path, fails: str) -> None:
    done, sent, shown, said = _page(tmp_path, f"const fails = '{fails}';" + MOVE + MOVED)
    assert done == ["put a.jpg", "remove a.jpg"]
    assert (sent, shown) == ([], OLD_FOLDER)
    assert said.startswith("Stopped: b.jpg could not be")


def test_photos_that_moved_without_the_panel_are_not_called_done(tmp_path: Path) -> None:
    """The panel refuses the new folder: it goes on showing the old one, which is empty now."""
    refuse = "const fails = ''; refused.push('text.p_ha_photo_folder');"
    done, _sent, shown, said = _page(tmp_path, refuse + MOVE + MOVED)
    assert len(done) == 4
    assert shown == OLD_FOLDER
    assert said == "2 moved, but the panel did not take the new folder. Choose it in the list."


def test_photos_moved_while_another_panel_is_looked_at_stay_with_their_own(tmp_path: Path) -> None:
    look = "page.show('q'); await moving; return [done.length, sent];"
    got = _page(tmp_path, "const fails = '';" + MOVE + look)
    assert got == [4, [["text.p_ha_photo_folder", "Brilliant Panels/Kitchen"]]]


def test_the_night_begins_at_the_hour_that_was_picked(tmp_path: Path) -> None:
    """Picked with AM and PM or by 24 hours, as the user has it; the panel gets HH:MM."""
    got = _page(
        tmp_path,
        """answers = true;
        const start = () => row("night_source").controls.querySelectorAll("select").slice(1, 4);
        const says = () => start().filter((s) => !s.hidden).map((s) => s.value).join(" ");
        const seen = [says()];
        for (const [part, value] of [[0, "9"], [2, "AM"], [0, "12"], [2, "PM"], [1, "35"], [0, "3"]]) {
          choose(start()[part], value);
          await rest();
          seen.push([sent.at(-1)?.[1], says()]);
        }
        page.hass = hass = { ...hass, locale: { time_format: "24" } };
        seen.push(says());
        choose(start()[0], "0");
        await rest();
        const [hour, minute] = row("night_source").controls.querySelectorAll("select").slice(4);
        const end = `${hour.value} ${minute.value}`;
        choose(hour, "8");
        return [...seen, ...sent.slice(-2), end];""",
    )
    assert got == [
        "9 00 PM",
        [None, "9 00 PM"],  # chosen as it was: nothing to send
        ["09:00", "9 00 AM"],
        ["00:00", "12 00 AM"],
        ["12:00", "12 00 PM"],
        ["12:35", "12 35 PM"],
        ["15:35", "3 35 PM"],
        "15 35",
        ["text.p_sleep_start", "00:35"],
        ["text.p_sleep_end", "08:30"],
        "6 30",
    ]


@pytest.mark.parametrize("refuses", [False, True])
def test_the_night_goes_by_a_switch_only_once_the_panel_has_its_name(
    tmp_path: Path, refuses: bool
) -> None:
    got = _page(
        tmp_path,
        f"""answers = true;
        if ({json.dumps(refuses)}) refused.push("text.p_night_entity");
        hass.entities["switch.adaptive_lighting_sleep_mode_home"] = {{ platform: "adaptive_lighting" }};
        says("switch.adaptive_lighting_sleep_mode_home", "off");
        choose(box("night_source"), "adaptive");
        await rest();
        return sent;""",
    )
    entity = ["text.p_night_entity", "switch.adaptive_lighting_sleep_mode_home"]
    assert got == ([entity] if refuses else [entity, ["select.p_night_source", "entity"]])


def test_the_name_and_the_shape_of_a_panel(tmp_path: Path) -> None:
    got = _node(
        tmp_path,
        "brilliant-kiosk-manager",
        """[
          m.slug("Ann's Room"), m.slug("Bob\\u2019s Room "),
          m.shapeOf({load: "light.a", load_1: "light.b", load_power: "sensor.p", load_power_1: "sensor.q",
                     slider_target_2: "text.t2", slider_target_1: "text.t1", slider_feed_1: "select.f"}),
          m.shapeOf({load: "sensor.not_a_light", load_power: "sensor.p", slider_target_1: "text.t1"}),
        ]""",
    )
    assert got[:2] == ["anns_room", "bobs_room"]
    assert got[2] == {"loads": ["load", "load_1"], "strips": [1, 2]}
    assert got[3] == {"loads": [], "strips": [1]}


PHOTO_ROWS = """(() => {
  const rows = Object.fromEntries(m.SECTIONS.flatMap((s) => s.items).map((row) => [row.key, row]));
  const shown = (key, v) => !rows[key].only || rows[key].only(v);
  return Object.fromEntries(["fallback", "only", "mix", "color"].map((stock_art) => {
    const v = { stock_art };
    return [stock_art, {
      choices: Object.values(rows.stock_art.options),
      chosen: rows.stock_art.options[stock_art],
      backup: rows.ha_photo_folder.hint(v).includes("as a backup"),
      below: ["ha_photo_folder", "photo_secs", "screensaver_color"].filter((key) => shown(key, v)),
    }];
  }));
})()"""


def test_the_screensaver_photos_choices_and_the_rows_below_them(tmp_path: Path) -> None:
    got = _node(tmp_path, "brilliant-kiosk-rules", PHOTO_ROWS)
    usual = ["My Photos", "Built-in Pictures", "Both", "Color"]
    both = ["ha_photo_folder", "photo_secs"]
    assert got == {
        "fallback": {"choices": usual, "chosen": "My Photos", "backup": True, "below": both},
        "only": {
            "choices": usual,
            "chosen": "Built-in Pictures",
            "backup": True,
            "below": ["photo_secs"],
        },
        "mix": {"choices": usual, "chosen": "Both", "backup": True, "below": both},
        "color": {
            "choices": usual,
            "chosen": "Color",
            "backup": True,
            "below": ["screensaver_color"],
        },
    }


def test_what_a_strip_is_set_to_is_found_among_the_lights(tmp_path: Path) -> None:
    got = _node(
        tmp_path,
        "brilliant-kiosk-manager",
        """(() => {
          const wired = [["light.hall_lantern", "Hall Lantern"], ["light.porch", "Porch"]];
          return [
            m.stripLight("light.hue_lamp", wired), m.stripLight("Lantern", wired), m.stripLight("porch", wired),
            m.stripLight("Chandelier", wired), m.stripLight("Chandelier", wired.slice(0, 1)),
            m.stripLight("Light", [["light.fan", "Fan Light"], ["light.l", "Light"]]),
            m.stripLight("Light", [["light.fan", "Fan Light"], ["light.l", "Wall Light"]]),
            m.stripLight("switch.fan", wired.slice(0, 1)),
            m.stripLight("Office Ceiling Lights", wired, "light.of_its_gang"),
            m.stripLight("light.hue_lamp", wired, "light.of_its_gang"), m.stripLight("", wired, "light.of_its_gang"),
            m.stripLight("", wired), m.stripLight("unknown", wired), m.stripLight(undefined, wired),
            m.levelOf({state: "on", attributes: {brightness: 128}}), m.levelOf({state: "on", attributes: {brightness: 1}}),
            m.levelOf({state: "on", attributes: {}}), m.levelOf({state: "off", attributes: {brightness: 200}}),
            m.levelOf(undefined),
          ];
        })()""",
    )
    assert (
        got
        == [
            "light.hue_lamp",
            "light.hall_lantern",
            "light.porch",
            "",
            "light.hall_lantern",  # the only light wired to the panel
            "light.l",  # the very name before one that only ends in it
            "",  # two end in it: neither
            "",  # not a light at all
            "light.of_its_gang",  # Brilliant's name is not Home Assistant's: the light of the strip's gang
            "light.hue_lamp",
            "",  # a strip that is not set
            "",
            "",
            "",
            50,
            1,
            100,  # a light that is only on or off
            0,
            0,
        ]
    )


MANAGER = """await (async () => {
  location.pathname = "/brilliant-panels";
  settle(%s);
  page = new m.BrilliantKioskManager();
  page.connectedCallback();
  page.hass = hass;
  await rest();
  const find = (query) => page.shadowRoot.querySelectorAll(query);
  %s
})()"""


def _manager(tmp_path: Path, steps: str, rooms: dict[str, str] | None = None) -> Any:
    code = MANAGER % (json.dumps({"p": "Kitchen"} if rooms is None else rooms), steps)
    return _node(tmp_path, "brilliant-kiosk-manager", code, HOUSE)


def test_a_strip_works_and_shows_the_wired_light_of_its_gang(tmp_path: Path) -> None:
    """Brilliant's name for the light is not Home Assistant's: only the gang tells which it is."""
    got = _manager(
        tmp_path,
        """put("slider_gang_1", "2");
        put("slider_gang_2", "1");
        put("load_1", "off");
        const levels = find(".strip").map((strip) => strip.getAttribute("aria-valuenow"));
        const tap = (strip) => { strip.onpointerdown({ clientY: 50 }); strip.onpointerup({ clientY: 50 }); };
        const [first, second] = find(".strip");
        tap(first);
        second.onkeydown({ key: "Enter", preventDefault() {} });
        await tick(1000);
        tap(first); // the light has not answered yet: the other way round
        put("slider_target_2", "light.elsewhere");
        says("light.elsewhere", "off");
        page.render(true);
        tap(find(".strip")[1]);
        find(".load")[1].click();
        return [levels, sent];""",
    )
    assert got[0] == ["0", "100"]
    assert got[1] == [
        ["light.p_load_1", "turn_on"],
        ["light.p_load", "turn_off"],
        ["light.p_load_1", "turn_off"],
        ["light.elsewhere", "turn_on"],
        ["light.p_load_1", "toggle"],
    ]


def test_two_panels_of_one_room_have_an_address_each_that_opens_their_own_page(
    tmp_path: Path,
) -> None:
    got = _manager(
        tmp_path,
        """const opened = [];
        const links = find("a").filter((a) => a.textContent === "Settings").map((a) => a.href);
        for (const path of links) {
          page.go(path);
          await rest();
          opened.push([path, page.shown, page.settings.device, page.settings.rows.length > 40]);
        }
        page.go("/brilliant-panels");
        return [...opened, find("figure").length];""",
        {"p": "Kitchen", "q": "Kitchen"},
    )
    assert got == [
        ["/brilliant-panels/kitchen", "p", "p", True],
        ["/brilliant-panels/kitchen_2", "q", "q", True],
        2,
    ]


def test_a_page_without_panels_leads_to_the_first_one(tmp_path: Path) -> None:
    """A panel Home Assistant ignores, or one that is disabled, was not added."""
    got = _manager(
        tmp_path,
        """const entries = { mqtt: [], brilliant_kiosk: [{ source: "ignore" }, { source: "user", disabled_by: "user" }] };
        ws["config_entries/get"] = ({ domain }) => entries[domain] ?? Promise.reject(new Error("no"));
        const seen = [];
        const look = async () => {
          page.disconnectedCallback();
          page.connectedCallback(); // back from Home Assistant's settings
          await rest();
          const links = find("a").map((a) => a.href).filter((path) => path.startsWith("/config"));
          find("button").find((b) => b.className === "main").click();
          seen.push([find("h2")[0].textContent, location.pathname, links]);
          location.pathname = "/brilliant-panels";
        };
        await look();
        entries.mqtt = [{ source: "user" }];
        await look();
        entries.brilliant_kiosk = [{ source: "user" }];
        await look();
        entries.brilliant_kiosk = undefined; // no answer
        await look();
        settle({ p: "Kitchen" });
        page.hass = hass = { ...hass, entities: { ...hass.entities } }; // the panel has come
        await rest();
        return [seen, find("figure").length, find("h2").length];""",
        {},
    )
    add = "/config/integrations/dashboard/add?domain="
    first = ["Set up your first panel", f"{add}brilliant_kiosk"]
    added = ["Your panel isn't here yet", "/config/integrations/integration/brilliant_kiosk"]
    assert got[0] == [[*first, [f"{add}mqtt"]], [*first, []], [*added, []], [*first, []]]
    assert got[1:] == [1, 0]


def test_the_camera_opens_only_where_the_panel_allows_it(tmp_path: Path) -> None:
    got = _manager(
        tmp_path,
        """says("camera.kitchen_panel_camera", "idle", { entity_picture: "/picture" });
        page.render(true);
        const opened = [];
        page.addEventListener("hass-more-info", (e) => opened.push(e.detail.entityId));
        const cam = find(".cam")[0];
        const look = () => [cam.disabled, cam.querySelector("img")?.src.split("?")[0] ?? cam.textContent];
        const seen = [look()];
        cam.click();
        put("live_view_allowed", "off");
        seen.push(look());
        put("capture_live_view", "off");
        return [...seen, look(), opened];""",
    )
    assert got == [
        [False, "/picture"],
        [True, "Live View is not allowed now"],
        [True, "DISABLED"],
        ["camera.kitchen_panel_camera"],
    ]


def test_a_camera_is_found_however_home_assistant_wrote_the_name(tmp_path: Path) -> None:
    got = _node(
        tmp_path,
        "brilliant-kiosk-manager",
        """[["Ann's Room", "ann_s_room"], ["Ann\\u2019s Room", "anns_room"], ["Caf\\u00e9", "cafe"], ["Hall", "attic"]]
          .map(([name, room]) => m.cameraName(name, { [`camera.${room}_panel_camera`]: {} }))""",
    )
    assert got == [
        "camera.ann_s_room_panel_camera",
        "camera.anns_room_panel_camera",
        "camera.cafe_panel_camera",
        "",
    ]


def test_the_table_of_the_page_names_every_setting_and_no_other(tmp_path: Path) -> None:
    placed = _node(
        tmp_path,
        "brilliant-kiosk-rules",
        "m.SECTIONS.flatMap((s) => s.items).filter((i) => i.key).map((i) => i.key)",
    )
    # What the page has a row for beside the settings of the panel's own table.
    others = {"live_view_allowed", "firmware_updates_disabled", "speaker_volume"}
    assert set(placed) - others <= set(KEYS)


def test_the_page_shows_the_idle_brightness_the_panel_has_under_every_maximum(
    tmp_path: Path,
) -> None:
    """The same rule as in ha-kiosk-display.sh (test_kiosk_idle_display.py), and a slider that ends
    where the screen is before it is dimmed."""
    got = _node(
        tmp_path,
        "brilliant-kiosk-rules",
        """[["on", m.DAY, "photo_level"], ["on", m.NIGHT, "night_photo_level"],
            ["off", m.DAY, "dim_level"], ["off", m.NIGHT, "dim_level"]].map(([screensaver, hour, key]) =>
          Array.from({length: 15}, (_, i) => Array.from({length: 100}, (_, share) =>
            m.idleLevel({screensaver, [key]: String(i + 1), [hour.share]: String(share)}, hour))))""",
    )
    want = [
        [0, *(max(1, min(top, int(n * 15 / 100 + 0.5))) for n in range(1, 100))]
        for top in range(1, 16)
    ]
    assert got == [want] * 4


def test_smart_dimming_leaves_the_night_backlight_nothing_to_do(tmp_path: Path) -> None:
    got = _node(
        tmp_path,
        "brilliant-kiosk-rules",
        """["on", "off"].map((smart_dim) => ["day_level", "night_level", "night_photo_level"].map((key) =>
          !!m.SECTIONS.flatMap((s) => s.items).find((i) => i.key === key)
            .unused?.({smart_dim, night_mode: "on", screensaver: "on", night_screensaver_secs: "60"})))""",
    )
    assert got == [[False, True, False], [False, False, False]]


def test_the_sections_stand_in_the_order_they_build_on_each_other(tmp_path: Path) -> None:
    """Whether night mode is on decides what the sections after it show."""
    titles, columns = _node(
        tmp_path,
        "brilliant-kiosk-rules",
        """(() => {
          const items = m.SECTIONS.flatMap((s) => s.items);
          return [m.SECTIONS.map((s) => s.title), Object.keys(m.DAY).map((part) =>
            [m.DAY, m.NIGHT].map((hour) => items.find((i) => i.key === hour[part])?.column))];
        })()""",
    )
    assert titles == [
        "Lights",
        "Night Mode",
        "Motion",
        "Backlight",
        "Screensaver",
        "When Nobody Is Using the Screen",
        "Sound & Voice",
        "Camera & Live View",
        "System",
    ]
    assert columns == [["Day Mode", "Night Mode"]] * 6


def test_the_page_takes_every_name_it_uses_from_the_table() -> None:
    """What moved to the shared table is exported there and taken here: a name left behind is only
    found when its row is drawn."""
    page = SETTINGS.read_text("utf-8")
    table = RULES.read_text("utf-8")
    names = re.search(r"const \{([^}]+)\} =\s*await import", page)
    assert names
    taken = set(re.findall(r"\w+", names[1]))
    exported = set(re.findall(r"^export (?:const|function) (\w+)", table, re.M))
    assert taken <= exported
    for name in exported - taken:
        assert not re.search(rf"\b{name}\b", page), name


def test_what_was_set_before_the_class_was_there_reaches_its_setter(tmp_path: Path) -> None:
    """Home Assistant can give the element `hass` while the files are still fetching each other."""
    code = """(() => {
      const got = [];
      class Page { set hass(value) { got.push(value); } }
      const page = new Page();
      Object.defineProperty(page, "hass", {value: "early", writable: true, configurable: true, enumerable: true});
      Object.defineProperty(page, "route", {value: "r", writable: true, configurable: true, enumerable: true});
      m.adopt(page);
      page.hass = "late";
      return [got, page.route, Object.hasOwn(page, "hass")];
    })()"""
    assert _node(tmp_path, "brilliant-kiosk-settings", code) == [["early", "late"], "r", False]


STRIP = """(async () => {
  const calls = [];
  const page = Object.create(m.BrilliantKioskManager.prototype);
  const light = (state, brightness) => ({ state, attributes: { brightness, supported_color_modes: ["hs"] } });
  Object.assign(page, {
    live: [], short: () => "Lamp",
    _hass: {
      states: {},
      callService: (domain, service, data) => {
        calls.push([service, data.brightness_pct ?? null]);
        return service === page.refuse ? Promise.reject(new Error("no")) : Promise.resolve();
      },
    },
  });
  const strip = page.strip(() => "light.a", "Strip 1");
  const says = (...what) => { page._hass.states["light.a"] = light(...what); page.live[0].draw(); };
  const shows = () => Number(strip.getAttribute("aria-valuenow"));
  const waits = () => strip.classList.contains("waiting");
  const at = (ms) => {
    mock.timers.tick(ms - Date.now());
    return shows();
  };
  const press = (y) => strip.onpointerdown({ clientY: y, pointerId: 1 });
  const tap = () => { press(50); strip.onpointerup({ clientY: 50 }); return shows(); };
  const drag = (y) => { press(50); strip.onpointermove({ clientY: y }); strip.onpointerup({ clientY: y }); return shows(); };
  %s
})()"""


def _strip(tmp_path: Path, steps: str) -> Any:
    return _node(tmp_path, "brilliant-kiosk-manager", "await " + STRIP % steps, BROWSER)


def test_a_strip_tapped_off_stays_empty_until_a_slow_light_says_so(tmp_path: Path) -> None:
    got = _strip(
        tmp_path,
        """says("on", 255);
        const seen = [shows(), tap(), at(3100)];
        says("on", 254); // told again, and still from before the tap
        seen.push(shows(), at(9000));
        says("off");
        return [...seen, shows(), at(30000), calls];""",
    )
    assert got == [100, 0, 0, 0, 0, 0, 0, [["turn_off", None]]]


def test_a_strip_goes_back_to_a_light_that_never_followed(tmp_path: Path) -> None:
    got = _strip(
        tmp_path,
        """says("on", 255);
        return [tap(), at(19900), at(20100)];""",
    )
    assert got == [0, 0, 100]


def test_a_strip_looks_as_if_it_waits_until_the_light_says_so(tmp_path: Path) -> None:
    got = _strip(
        tmp_path,
        """says("on", 255);
        const seen = [waits()];
        tap();
        seen.push(waits());
        at(3100);
        seen.push(waits());
        says("off");
        seen.push(waits());
        tap();
        at(3600); says("on", 255); // a quick light: the waiting ends with its answer
        return [...seen, waits(), strip.getAttribute("aria-busy")];""",
    )
    assert got == [False, True, True, False, False, "false"]


@pytest.mark.parametrize("end", ["at(20100);", "await Promise.resolve();"], ids=["late", "refused"])
def test_a_strip_that_gives_up_on_its_light_waits_no_more(tmp_path: Path, end: str) -> None:
    refuse = 'page.refuse = "turn_off";' if "Promise" in end else ""
    got = _strip(
        tmp_path,
        f"""says("on", 255);
        {refuse}
        tap();
        const before = waits();
        {end}
        return [before, waits()];""",
    )
    assert got == [True, False]


@pytest.mark.parametrize("ask", ["tap()", "drag(20)"])
def test_a_light_that_comes_on_at_a_level_of_its_own_has_answered(tmp_path: Path, ask: str) -> None:
    """Adaptive Lighting turned a light on at 46 % that was asked for 100: the strip waited 20 s."""
    got = _strip(
        tmp_path,
        f"""says("off");
        const seen = [{ask}, waits()];
        at(600); says("on", 117);
        seen.push(waits(), shows());
        // Dimmed from there it waits for the level it was dimmed to.
        drag(70); at(5000);
        seen.push(waits(), shows());
        says("on", 77);
        return [...seen, waits(), shows()];""",
    )
    assert got == [100 if ask == "tap()" else 80, True, False, 46, True, 30, False, 30]


def test_a_tap_brings_a_light_back_at_its_last_level(tmp_path: Path) -> None:
    """As on the wall: no level is sent, and the strip shows the one the light had."""
    got = _strip(
        tmp_path,
        """says("on", 128);
        tap(); says("off"); at(5000);
        const seen = [shows(), tap()];
        says("on", 128);
        return [...seen, shows(), waits(), calls];""",
    )
    assert got == [0, 50, 50, False, [["turn_off", None], ["turn_on", None]]]


def test_a_strip_tapped_off_and_on_again_does_not_blink(tmp_path: Path) -> None:
    got = _strip(
        tmp_path,
        """says("on", 117);
        const seen = [tap(), tap()];
        at(500); says("off"); // the first tap's
        seen.push(shows());
        at(1000); says("on", 117);
        return [...seen, shows(), waits()];""",
    )
    assert got == [0, 46, 46, 46, False]


def test_a_strip_shows_what_was_switched_elsewhere_once_the_light_had_followed(
    tmp_path: Path,
) -> None:
    got = _strip(
        tmp_path,
        """says("on", 255);
        tap();
        at(1000); says("off");
        at(5000); says("on", 128);
        return shows();""",
    )
    assert got == 50


def test_a_strip_does_not_flicker_while_a_light_changes_its_mind_at_first(tmp_path: Path) -> None:
    got = _strip(
        tmp_path,
        """says("on", 255);
        tap();
        at(500); says("off");
        at(1000); says("on", 255); // an older message that came late
        const seen = [shows()];
        at(1500); says("off");
        return [...seen, at(3100)];""",
    )
    assert got == [0, 0]


def test_a_strip_whose_request_is_refused_shows_the_light_at_once(tmp_path: Path) -> None:
    got = _strip(
        tmp_path,
        """says("on", 255);
        page.refuse = "turn_off";
        const seen = [tap()];
        await Promise.resolve();
        return [...seen, shows()];""",
    )
    assert got == [0, 100]


def test_a_strip_dragged_down_keeps_its_level_while_the_light_fades_to_it(tmp_path: Path) -> None:
    got = _strip(
        tmp_path,
        """says("on", 255);
        const seen = [drag(70)];
        at(4000); says("on", 180);
        seen.push(shows());
        says("on", 79); // 31 %, beside the 30 asked for
        return [...seen, shows(), calls];""",
    )
    assert got == [30, 30, 31, [["turn_on", 30]]]


def test_home_assistant_finds_the_icon_by_its_name(tmp_path: Path) -> None:
    """`sidebar_icon: brilliant:panel`; older versions ask in the second way."""
    got = _node(
        tmp_path,
        "brilliant-kiosk-icon",
        """[
          await window.customIcons.brilliant.getIcon("panel"), await window.customIconsets.brilliant("panel"),
          m.PANEL_ICON,
        ]""",
        "globalThis.window = {};",
    )
    drawn = {"path": got[2], "viewBox": "0 0 24 24"}
    assert got[:2] == [drawn, drawn]
    assert got[2].startswith("M")


def test_the_hover_text_is_that_of_the_row_under_the_mouse(tmp_path: Path) -> None:
    got = _node(
        tmp_path,
        "brilliant-kiosk-tooltips",
        """(() => {
          const states = {"switch.a": {attributes: {explanation: "What it does."}}};
          const row = (entity) => ({localName: "hui-toggle-entity-row", config: {entity}});
          const said = (...path) => { const {id, text} = m.explanationFor(path, states); return [id, text]; };
          const icon = {localName: "ha-icon"}, card = {localName: "hui-entities-card", config: {entity: "switch.a"}};
          return [said(icon, row("switch.a"), card), said(icon, row("switch.b")), said(icon, card)];
        })()""",
    )
    assert got == [["switch.a", "What it does."], ["switch.b", None], [None, None]]


def test_the_hover_text_gives_the_reason_of_the_panel_the_setting_is_on(tmp_path: Path) -> None:
    got = _node(
        tmp_path,
        "brilliant-kiosk-tooltips",
        """(() => {
          const own = (p) => ({screensaver: `switch.${p}_saver`, photo_level: `number.${p}_level`});
          const states = {"switch.a_saver": {state: "on"}, "switch.b_saver": {state: "off"},
            "number.a_level": {state: "9"}, "number.b_level": {state: "9"}};
          return ["number.a_level", "number.b_level", "light.other"]
            .map((id) => m.reasonFor(id, {a: own("a"), b: own("b")}, states));
        })()""",
    )
    assert got == ["", "The screensaver is off.", ""]


def test_the_hover_text_stays_inside_the_window(tmp_path: Path) -> None:
    got = _node(
        tmp_path,
        "brilliant-kiosk-tooltips",
        """(() => {
          const tip = {width: 200, height: 50}, view = {width: 800, height: 600};
          const at = (top, left, above) => Object.values(m.place({top, bottom: top + 40, left}, tip, view, above));
          return [at(100, 20), at(540, 20), at(100, 20, true), at(10, 20, true), at(100, 750), at(100, -30)];
        })()""",
    )
    assert got == [
        [146, 20],  # under the row
        [484, 20],  # no room there: above it
        [44, 20],  # over an open menu
        [56, 20],  # and no room above either
        [146, 594],
        [146, 6],
    ]


def test_a_smart_plug_is_drawn_as_one_and_switched_as_the_switch_it_is(tmp_path: Path) -> None:
    """By what it is in Home Assistant. A light that is only on or off is a wall switch."""
    code = """(() => {
      const calls = [];
      const page = Object.create(m.BrilliantKioskManager.prototype);
      Object.assign(page, {
        live: [], short: () => "Heater",
        _hass: {
          states: {
            "switch.heater": { state: "on", attributes: {} },
            "light.hall": { state: "on", attributes: { supported_color_modes: ["onoff"] } },
            "light.starting": { state: "unavailable", attributes: {} },
          },
          callService: (...call) => { calls.push(call); return Promise.resolve(); },
        },
      });
      const find = (el) => (el.onclick ? el : [...(el.children || [])].map(find).find(Boolean));
      find(page.plug("switch.heater")).onclick();
      const ids = ["switch.heater", "light.hall", "light.starting", "switch.unknown"];
      return [ids.map((id) => page.kindOf(id)), calls];
    })()"""
    kinds, calls = _node(tmp_path, "brilliant-kiosk-manager", code, BROWSER)
    assert kinds == ["plug", "dimmer", "", ""]
    assert calls == [["switch", "toggle", {"entity_id": "switch.heater"}]]


def test_a_copy_gives_a_panel_without_photos_then_controls_the_controls(tmp_path: Path) -> None:
    code = """(() => {
      const states = {}, panels = {}, all = ["kiosk", "screensaver", "screensaver_then_kiosk"];
      for (const [p, options] of [["a", all], ["old", all.slice(0, 2)], ["new", all]]) {
        panels[p] = {motion_shows: `select.${p}`, motion_ends_screensaver: `switch.${p}`};
        states[`switch.${p}`] = {state: "off", attributes: {}};
        states[`select.${p}`] = {state: "kiosk", attributes: {options}};
      }
      states["select.a"].state = "screensaver_then_kiosk";
      const page = Object.create(m.BrilliantKioskSettings.prototype);
      Object.assign(page, {panels, _hass: {states}});
      return ["old", "new"].map((p) => page.wanted("a", p, ["Motion"]).all.sort());
    })()"""
    assert _node(tmp_path, "brilliant-kiosk-settings", code) == [
        [["motion_ends_screensaver", "on"], ["motion_shows", "kiosk"]],
        [["motion_ends_screensaver", "off"], ["motion_shows", "screensaver_then_kiosk"]],
    ]


def test_every_setting_a_text_names_is_on_the_page(tmp_path: Path) -> None:
    """[words](key) in brilliant-kiosk-rules.js: a mistyped key would show as plain words."""
    rules = (HERE / "brilliant-kiosk-rules.js").read_text("utf-8")
    named = set(re.findall(r"\]\((\w+)\)", rules)) - {"key"}
    keys = _node(
        tmp_path,
        "brilliant-kiosk-rules",
        "m.SECTIONS.flatMap((s) => s.items).map((i) => i.key).filter(Boolean)",
    )
    assert len(named) > 15
    assert named <= set(keys)


def test_a_setting_named_in_a_text_is_a_link_to_it(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """const el = row("min_level").el, to = row("smart_dim").el, seen = [];
        to.scrollIntoView = () => seen.push(to.parentNode.open);
        to.parentNode.open = false;
        const link = el.querySelectorAll("a")[0];
        link.click();
        const marked = to.classes.has("found");
        await tick(2500);
        page.update();
        const kept = el.querySelectorAll("a")[0] === link;
        put("smart_dim", "off");
        return [link.textContent, seen, marked, to.classes.has("found"), kept, row("min_level").why.textContent,
          row("min_level").why.querySelectorAll("a").map((a) => a.textContent)];""",
    )
    off = "Not used: Smart dimming is off."
    assert got == ["Smart dimming", [True], True, False, True, off, ["Smart dimming"]]


def test_a_time_is_said_with_its_units(tmp_path: Path) -> None:
    got = _node(
        tmp_path, "brilliant-kiosk-rules", "[0, 1, 15, 60, 90, 3600, 5400, 3661].map(m.spelled)"
    )
    assert got == [
        *["0 sec", "1 sec", "15 sec", "1 min", "1 min 30 sec"],
        *["1 hr", "1 hr 30 min", "1 hr 1 min 1 sec"],
    ]


def test_what_movement_brings_up_is_one_choice_for_two_settings(tmp_path: Path) -> None:
    """A panel as it comes leaves photos to a touch: motion_shows "kiosk" is not what it does."""
    got = _page(
        tmp_path,
        """const select = box("motion_shows"), seen = [];
        const look = () => seen.push(select.value);
        put("motion_shows", "kiosk"); put("motion_ends_screensaver", "off"); look();
        choose(select, "kiosk"); look();
        const sent = Object.values(page.pending).map((p) => [p.key, p.want]);
        put("motion_ends_screensaver", "on"); await tick(3000); look();
        choose(select, "screensaver"); look();
        sent.push(...Object.values(page.pending).map((p) => [p.key, p.want]));
        put("motion_shows", "kiosk"); put("motion_ends_screensaver", "off"); await tick(60000);
        put("idle_brightness", "50"); look();
        return [seen, sent, select.children.map((o) => o.value)];""",
    )
    # Where the unused screen is dimmed or off, movement always opens the controls.
    assert got[0] == ["screensaver", "kiosk", "kiosk", "screensaver", "kiosk"]
    assert got[1] == [["motion_ends_screensaver", "on"], ["motion_shows", "screensaver"]]
    assert got[2] == ["nothing", "kiosk", "screensaver", "screensaver_then_kiosk"]


# "Home Assistant has taken it": every change that waits, as the panel would answer.
TAKEN = """const taken = async () => {
          const all = Object.values(page.pending).map((p) => [p.key, p.want]);
          for (const [key, want] of all) put(key, want);
          await tick(3000);
          return all;
        };
        """


def test_a_choice_for_the_night_leaves_the_day_as_it_was(tmp_path: Path) -> None:
    """Two settings behind the choices are shared: what the other hour shows is saved with them."""
    got = _page(
        tmp_path,
        TAKEN
        + """put("motion_ends_screensaver", "off"); put("motion_shows", "kiosk");
        const seen = () => ["motion_shows", "night_motion_shows"].map((key) => box(key).value);
        const before = seen();
        choose(box("night_motion_shows"), "kiosk");
        const sent = await taken(), after = seen();
        put("motion_wake", "off");
        const off = seen();
        choose(box("motion_shows"), "screensaver");
        const again = await taken();
        return [before, sent.sort(), after, off, seen(), again];""",
    )
    assert got[0] == ["screensaver", "nothing"]
    assert got[1] == [
        ["motion_ends_screensaver", "on"],
        ["motion_shows", "screensaver"],
        ["night_motion_shows", "kiosk"],
    ]
    assert got[2] == ["screensaver", "kiosk"]
    assert got[3] == ["nothing", "nothing"]
    assert got[5] == [["night_motion_shows", "nothing"], ["motion_wake", "on"]]
    assert got[4] == ["screensaver", "nothing"]


def test_always_and_not_at_all_are_steps_of_the_screensavers_time(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        TAKEN
        + """const at = (key) => [shows(key), row("idle_brightness").why.textContent !== ""];
        const steps = [at("screensaver_secs")], el = box("screensaver_secs");
        for (const step of ["1", "0", el.max]) {
          choose(el, step === el.max ? box("screensaver_secs").max : step);
          steps.push((await taken()).sort(), at("screensaver_secs"));
        }
        put("screensaver", "off");
        steps.push(at("screensaver_secs"));
        choose(el, "1");
        steps.push((await taken()).sort());
        return steps;""",
    )
    ten = ["screensaver_secs", "10"]
    assert got == [
        ["Always", True],
        [["idle_brightness", "0"], ten],
        ["10 sec", False],
        [["screensaver_secs", "0"]],
        ["Don't show it", False],
        [["idle_brightness", "100"]],
        ["Always", True],
        ["Don't show it", False],
        [["idle_brightness", "0"], ["screensaver", "on"], ten],
    ]


def test_the_night_has_no_column_while_night_mode_is_off(tmp_path: Path) -> None:
    got = _page(
        tmp_path,
        """const el = row("night_wake_secs").el, both = el.parentNode.parentNode;
        const seen = () => [row("idle_dim_secs").el.hidden, el.hidden];
        const before = seen();
        put("night_mode", "off");
        return [both.attributes, before, seen()];""",
    )
    said = {"role": "group", "aria-label": "Close controls after:"}
    assert got == [said, [False, False], [False, True]]
