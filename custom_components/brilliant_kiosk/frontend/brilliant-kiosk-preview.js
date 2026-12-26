/* Brilliant kiosk: the Home screen of a panel, drawn in the browser as the panel draws it.
 *
 * brilliant-kiosk-appearance.js shows it beside the settings of a theme. The tiles follow the files of
 * the panel's own screens (native/*.qml), where one "u" is one pixel here: a change of a tile there
 * belongs here too. What a dashboard becomes and every color come from the panel's own code
 * (LovelaceLayout.mjs, WeatherNote.mjs, RingStill.mjs, Style.mjs). It only shows: nothing in it can be
 * pressed. Not in it: the mode and fan buttons a thermostat has with CLIMATE_CONTROLLER.
 */
const V = new URL(import.meta.url).search;
const { h } = await import("./brilliant-kiosk-settings.js" + V);
const { convert } = await import("./LovelaceLayout.mjs" + V);
const { byDay, note } = await import("./WeatherNote.mjs" + V);
const { age, ring } = await import("./RingStill.mjs" + V);
const { inkOn, resolve, skyColors, skyPhase } = await import("./Style.mjs" + V);

export const WIDTH = 360; // the panel's screen, in its own pixels of a phone's size
export const HEIGHT = 640;
const COLS = { full: 1, half: 2, third: 3, quarter: 4 };
const FONT = "Brilliant Panel";

const CSS = `
:host{display:block;width:${WIDTH}px;height:${HEIGHT}px}
.screen{--g:calc((var(--ts) - 1)*1.4px);--r:calc(var(--radius)*1px/18);position:relative;width:100%;height:100%;overflow:hidden;
 display:flex;flex-direction:column;background:var(--bg);color:var(--text);
 font:400 14px/1.3618 "${FONT}","Open Sans",sans-serif;-webkit-font-smoothing:antialiased;cursor:default;user-select:none}
.page{position:relative;flex:1;min-height:0;overflow:hidden auto;scrollbar-width:none;box-sizing:border-box;
 padding:calc(var(--gap)*1px) calc(var(--gap)*1px) 0;isolation:isolate}
.page::-webkit-scrollbar{display:none}
.sections{display:flex;flex-direction:column;gap:18px;padding-bottom:14px}
section{display:flex;flex-direction:column;gap:8px}
.flow{display:flex;flex-wrap:wrap;gap:calc(var(--gap)*1px);align-items:flex-start}
.t{display:block;font-size:calc(var(--s)*var(--ts)*1px);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.t.big{flex:none;overflow:visible;font-size:calc(var(--s)*1px);font-weight:300}
.b{font-weight:600}.dim{color:var(--dim)}.on{color:var(--accent)}
ha-icon{display:block;flex:none;--mdc-icon-size:calc(var(--s)*1px);width:calc(var(--s)*1px);height:calc(var(--s)*1px);line-height:0}
.title{text-transform:uppercase;padding-left:4px}
.tile{position:relative;box-sizing:border-box;flex:none;border-radius:calc(var(--radius)*1px);background:var(--card);
 height:calc(var(--h)*1px + var(--more)*var(--g))}
.tile::after,.forecast::after{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;
 box-shadow:inset 0 0 0 calc(var(--line)*1px) var(--border)}
.tile.lit{background:var(--onTint)}.tile.gone{opacity:.8}
.head{position:absolute;left:14px;right:14px;top:14px;height:38px;display:flex;gap:10px;align-items:center}
.head.mid{top:calc(50% - 19px)}.names{flex:1;min-width:0}
.badge{flex:none;width:38px;height:38px;border-radius:50%;background:var(--track);color:var(--dim);display:grid;place-items:center}
.badge.lit{background:var(--accentSoft);color:var(--accent)}
.bar{position:absolute;left:14px;right:14px;bottom:14px;height:calc(40px + 12*var(--g));overflow:hidden;border-radius:calc(10*var(--r));background:var(--track)}
.bar i{position:absolute;left:0;top:0;bottom:0;min-width:calc(20*var(--r));border-radius:inherit;opacity:.9;background:var(--fill,var(--accent))}
.bar .t{position:absolute;right:10px;top:50%;transform:translateY(-50%)}
.bar .over{display:none;position:absolute;inset:0;color:var(--ink);clip-path:inset(0 calc(100% - var(--share)) 0 0)}.inked .bar .over{display:block}
.bar .over::after{content:attr(data-number);position:absolute;right:10px;top:50%;transform:translateY(-50%);font-size:calc(12px*var(--ts))}
.keys{position:absolute;left:14px;right:14px;display:flex;gap:8px}
.keys>*{flex:1;min-width:0;height:44px;box-sizing:border-box;padding:0 4px;border-radius:calc(12*var(--r));background:var(--track);display:flex;align-items:center;justify-content:center}
.keys .lit{background:var(--accentSoft);color:var(--accent)}
.scene{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px}
.scene .t{overflow:visible}.scene ha-icon{color:var(--blue)}
.frame{position:absolute;left:14px;right:14px;top:14px;aspect-ratio:16/9;background:var(--track);color:var(--dim);display:grid;place-items:center;border-radius:calc(10*var(--r))}
.frame img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.old{position:absolute;left:8px;bottom:8px;height:22px;padding:0 7px;border-radius:11px;background:var(--card);color:var(--accent);display:flex;align-items:center}
.under{position:absolute;left:14px;right:14px;top:calc(100% - 38px - 14*var(--g));display:flex;gap:6px;align-items:center}
.keys.chips{gap:6px}.keys .next{padding:0 12px;justify-content:space-between}.keys .next ha-icon{color:var(--text)}
.gone .next .t{color:var(--dim)}.gone .keys ha-icon{color:var(--faint)}
.lines .t{overflow:visible}
.hero{display:flex;flex-direction:column;gap:12px}
.now{position:relative}
.sky .now{color:var(--overText)}.sky .now .dim{color:var(--overDim)}.sky .now .on{color:var(--overAccent)}
.sky .now::before{content:"";position:absolute;z-index:-1;inset:calc(-1px*min(10,var(--gap)));border-radius:calc(var(--radius)*1px);background:var(--sky)}
.now .side{position:absolute;right:0;top:50%;transform:translateY(-50%);display:flex;flex-direction:column;align-items:flex-end;gap:2px;flex:none}
.row{display:flex;align-items:center;gap:6px}.row.house{padding-top:4px}.row.locks{gap:14px}.row.locks .row{gap:4px}
.good{color:var(--green)}.bad{color:var(--red)}.sky .now .good{color:var(--overGreen)}.sky .now .bad{color:var(--overRed)}
.forecast{position:relative;box-sizing:border-box;height:92px;padding:8px;display:flex;border-radius:calc(var(--radius)*1px);background:var(--card)}
.forecast div{flex:1;min-width:0;display:flex;flex-direction:column;align-items:center;gap:2px}
.fade{position:absolute;left:0;right:0;height:28px;pointer-events:none;
 background:linear-gradient(color-mix(in srgb,var(--low) 0%,transparent),color-mix(in srgb,var(--low) 90%,transparent))}
.tabs{flex:none;display:flex;box-sizing:border-box;height:calc(62px + 11*var(--g));background:var(--bar);border-top:.5px solid var(--border)}
.tabs.bare{height:52px}
.tabs div{flex:1;min-width:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;color:var(--dim)}
.tabs div.on{color:var(--accent)}
.mark .tabs div.on ha-icon{box-sizing:content-box;padding:1px 13px;margin:-1px 0;border-radius:14px;background:var(--accentSoft)}
.tabs .t{max-width:calc(100% - 4px)}
.none{margin:auto;padding:24px;text-align:center;white-space:normal}
[hidden]{display:none!important}`;

const COND_ICON = {
  "clear-night": "weather-night", cloudy: "weather-cloudy", exceptional: "alert-circle-outline", fog: "weather-fog",
  hail: "weather-hail", lightning: "weather-lightning", "lightning-rainy": "weather-lightning-rainy",
  partlycloudy: "weather-partly-cloudy", pouring: "weather-pouring", rainy: "weather-rainy", snowy: "weather-snowy",
  "snowy-rainy": "weather-snowy-rainy", sunny: "weather-sunny", windy: "weather-windy", "windy-variant": "weather-windy-variant",
};
const COND_TEXT = {
  "clear-night": "Clear", partlycloudy: "Partly cloudy", "lightning-rainy": "Storms", "snowy-rainy": "Sleet",
  "windy-variant": "Windy", exceptional: "Alert",
};
const ALARM = {
  disarmed: "Disarmed", armed_home: "Armed home", armed_away: "Armed away", armed_night: "Armed night", disarming: "Disarming…",
  disarmed_not_ready: "Not ready", intrusion_alarm: "INTRUSION", fire_alarm: "FIRE", carbon_monoxide_alarm: "CO ALARM",
  medical_alarm: "MEDICAL", police_alarm: "POLICE", armed_away_bypass: "Armed away (bypass)",
  armed_home_bypass: "Armed home (bypass)", disarmed_bypass: "Disarmed (bypass)", disabled: "Off",
};
const LOCK = { locked: "Locked", unlocked: "Unlocked", locking: "Locking…", unlocking: "Unlocking…", jammed: "Jammed", open: "Open", opening: "Opening…" };
const COVER = { open: "Open", closed: "Closed", opening: "Opening…", closing: "Closing…" };
const MODE = { heat_cool: "Heat/Cool", fan_only: "Fan" };

const first = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : "");
const styled = (el, vars) => {
  for (const [name, value] of Object.entries(vars)) el.style.setProperty(name, value);
  return el;
};
/** A line of text `size` high; `look`: names of classes. */
const text = (words, size, look = "") => styled(h("span", { className: `t${size < 28 ? "" : " big"} ${look}`.trim(), textContent: words }), { "--s": size });
const icon = (name, size, look = "") => styled(h("ha-icon", { className: look, icon: `mdi:${name}` }), { "--s": size });
const tile = (high, more, look, ...inside) => styled(h("div", { className: `tile ${look}`.trim() }, ...inside), { "--h": high, "--more": more });
const head = (mid, picture, on, name, status, look = on ? "on" : "dim") =>
  h("div", { className: `head${mid ? " mid" : ""}` },
    h("div", { className: `badge${on ? " lit" : ""}` }, icon(picture, 22)),
    h("div", { className: "names" }, text(name, 15, "b"), text(status, 14, look)));
const bar = (share, blue = false) => {
  const level = Math.max(0, Math.min(1, share || 0));
  const fill = styled(h("i", { hidden: !level }), blue ? { "--fill": "var(--blue)" } : {});
  fill.style.width = `${level * 100}%`;
  // The number twice: where the bar is behind it, in a color that shows on it (Bar.qml).
  const number = `${Math.round(level * 100)}%`;
  const over = styled(h("div", { className: "over", "data-number": number }), { "--share": level ? `max(${level * 100}%, calc(20 * var(--r)))` : "0%", "--ink": `var(--${blue ? "blue" : "accent"}Ink)` });
  return h("div", { className: "bar" }, fill, text(number, 12), over);
};
const keys = (place, ...inside) => {
  const row = h("div", { className: "keys" }, ...inside);
  Object.assign(row.style, place);
  return row;
};
const at = (el, place) => {
  Object.assign(el.style, place);
  return el;
};
const key = (inside, on = false) => h("div", { className: on ? "lit" : "" }, inside);
const BOTTOM = { bottom: "14px" };

/** What a tile of the panel shows: {type, entity, name, icon, ...} of the layout and the entity's state.
 * null where the panel leaves it out. */
export function tileOf(item, st, { wired = false, picture = null, old = "" } = {}) {
  const a = st?.attributes || {};
  const state = st?.state ?? "unavailable";
  const gone = !st || state === "unavailable" || state === "unknown";
  const name = item.name || a.friendly_name || "";
  const lit = (on) => `${on && !gone ? "lit" : ""}${gone ? " gone" : ""}`.trim();
  const say = (words) => (gone ? "Unavailable" : words);
  const on = state === "on";
  switch (item.type) {
    case "light": {
      const level = on ? (a.brightness == null ? 1 : a.brightness / 255) : 0;
      const status = say(on ? `On · ${Math.round(level * 100)}%` : "Off") + (wired && !gone ? " · this switch" : "");
      return tile(118, 29, lit(on), head(false, item.icon || (on ? "lightbulb" : "lightbulb-outline"), on, name, status), gone ? null : bar(level));
    }
    case "switch":
      return tile(70, 29, lit(on), head(true, item.icon || "power", on, name, say(on ? "On" : "Off")));
    case "scene":
    case "alloff":
      return tile(86, 13, "scene", icon(item.icon || "palette", 26), text(name, 13, "b"));
    case "fan": {
      const humid = item.entity.startsWith("humidifier.");
      const speeds = humid || (a.supported_features & 1) === 1;
      const now = humid ? a.humidity || 0 : on ? a.percentage || 0 : 0;
      const [min, max] = humid ? [a.min_humidity ?? 0, a.max_humidity ?? 100] : [0, 100];
      const kind = humid ? "air-humidifier" : "fan";
      const status = say(on ? `On${speeds ? ` · ${Math.round(now)}%` : ""}` : "Off");
      const bars = speeds && !gone;
      return tile(bars ? 118 : 70, 29, lit(on), head(!bars, item.icon || (on ? kind : `${kind}-off`), on, name, status), bars ? bar((now - min) / (max - min)) : null);
    }
    case "lock": {
      const shut = state === "locked" || state === "locking";
      const jammed = state === "jammed";
      const look = gone ? "dim" : jammed ? "bad" : shut ? "good" : "on";
      const made = tile(70, 29, lit(!shut && !jammed),
        head(true, jammed ? "lock-alert" : shut ? item.icon || "lock" : "lock-open-variant", !gone && !shut && !jammed, name, say(LOCK[state] || state), look));
      made.querySelector("ha-icon").className = look;
      return made;
    }
    case "cover": {
      const kind = item.entity.startsWith("valve.") ? "valve" : a.device_class || "";
      const open = state !== "closed";
      const guarded = kind === "garage" || kind === "gate";
      const can = a.supported_features ?? 11;
      const place = a.current_position;
      const bars = !guarded && (can & 4) !== 0 && Number.isFinite(place);
      const own = {
        garage: ["garage-open", "garage"], gate: ["garage-open", "garage"], door: ["door-open", "door"], valve: ["valve-open", "valve-closed"],
        blind: ["blinds-open", "blinds"], shade: ["blinds-open", "blinds"], curtain: ["blinds-open", "blinds"],
      }[kind] || ["window-shutter-open", "window-shutter"];
      const status = say((COVER[state] || first(state)) + (Number.isFinite(place) ? ` · ${Math.round(place)}%` : ""));
      const does = [[1, "arrow-up"], [8, "stop"], [2, "arrow-down"]].filter(([bit]) => can & bit);
      return tile(bars ? 170 : 120, 29, lit(open), head(false, item.icon || own[open ? 0 : 1], open && !gone, name, status),
        keys({ top: "62px" }, ...does.map(([, picto]) => key(icon(picto, 20)))), bars ? at(bar(place / 100), { top: "116px", bottom: "auto" }) : null);
    }
    case "climate": {
      const action = a.hvac_action || "";
      const half = (v) => (v == null ? "--" : String(Math.round(v * 2) / 2));
      const target = gone ? "Unavailable" : state === "off" ? "Off"
        : a.temperature == null ? `${half(a.target_temp_low)}–${half(a.target_temp_high)}°` : `${half(a.temperature)}°`;
      const doing = action || state;
      const warm = action === "heating" || (action !== "cooling" && state === "heat");
      const cool = action === "cooling" || (action !== "heating" && state === "cool");
      const mode = text(MODE[doing] || first(doing).replace(/_/g, " "), 13);
      mode.style.color = `var(--${warm ? "orange" : cool ? "blue" : "dim"})`;
      const top = h("div", { className: "names" }, text(name, 15, "b"),
        h("div", { className: "row" }, text(`${half(a.current_temperature)}°`, 30), h("div", { className: "lines" }, mode, text(`→ ${target}`, 13, "dim"))));
      Object.assign(top.style, { position: "absolute", left: "14px", right: "14px", top: "14px" });
      const steps = keys(BOTTOM, key(icon("minus", 20)), key(icon("plus", 20)));
      if (state === "off") steps.style.opacity = ".5";
      return tile(136, 55, lit(false), top, steps);
    }
    case "number": {
      const [min, max] = [Number(a.min ?? 0), Number(a.max ?? 100)];
      const now = Number(state);
      const valid = !gone && Number.isFinite(now);
      const places = (String(a.step ?? 1).split(".")[1] || "").length;
      const status = valid ? now.toFixed(places) + (a.unit_of_measurement ? ` ${a.unit_of_measurement}` : "") : say(state);
      const box = a.mode === "box";
      const slider = bar(valid && max > min ? (now - min) / (max - min) : 0);
      slider.style.height = "44px";
      return tile(136, 43, valid ? "" : "gone", head(false, item.icon || "numeric", valid, name, status),
        box ? keys(BOTTOM, key(icon("minus", 20)), key(icon("plus", 20))) : slider);
    }
    case "select": {
      const options = a.options || [];
      const few = options.length > 0 && options.length <= 4;
      const chips = few
        ? options.map((o) => key(text(o, 13, o === state ? "b" : ""), o === state))
        : [h("div", { className: "lit next" }, text(say(state), 14, "b"), icon("chevron-right", 20))];
      const row = keys(BOTTOM, ...chips);
      if (few) row.classList.add("chips");
      return tile(136, 43, lit(false), head(false, item.icon || "form-select", !gone, name, say(state)), row);
    }
    case "media": {
      const playing = state === "playing";
      if (item.onlyPlaying && !playing) return null;
      const can = a.supported_features || 0;
      const art = h("div", { className: "frame" }, picture || styled(icon("music", 26), { color: `var(--${playing ? "blue" : "dim"})` }));
      Object.assign(art.style, { right: "auto", width: "56px", aspectRatio: "1", borderRadius: "calc(10*var(--r))" });
      const lines = h("div", { className: "names" }, text(name, 15, "b"), text(say(a.media_title || first(state)), 12, playing ? "" : "dim"),
        a.media_artist ? text(a.media_artist, 12, "dim") : null);
      const acts = [[16, "skip-previous", 24], [16385, playing ? "pause" : "play", 32], [32, "skip-next", 24]].filter(([bits]) => can & bits);
      const buttons = acts.map(([, picto, size]) => {
        const button = h("div", { className: "row" }, icon(picto, size));
        Object.assign(button.style, { width: "40px", justifyContent: "center" });
        return button;
      });
      const top = h("div", { className: "head" }, lines, h("div", { className: "row" }, ...buttons));
      Object.assign(top.style, { left: "80px", right: "7px", height: "56px", gap: "6px" });
      if (buttons.length) top.lastChild.style.gap = "0";
      return tile(128, 39, lit(false), art, top, !gone && can & 4 ? bar(a.volume_level, true) : null);
    }
    case "camera": {
      const frame = h("div", { className: "frame" }, picture || icon("cctv", 34), old ? h("span", { className: "old" }, text(old, 11, "b")) : null);
      const under = h("div", { className: "under" }, icon(item.icon || "cctv", 18, "dim"), text(name.replace(/\s+Live view$/i, ""), 14, "b"));
      const made = tile(0, 14, gone ? "gone" : "", frame, under);
      const cols = COLS[item.size] || 2;
      made.style.height = `calc(((${WIDTH}px - (${cols} + 1)*var(--gap)*1px)/${cols} - 28px)*9/16 + 58px + 14*var(--g))`;
      return made;
    }
    default: {
      const active = item.type === "binary" && on;
      const number = /^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(String(state).trim()) ? Number(state) : NaN;
      const unit = a.unit_of_measurement || "";
      const ways = /^(door|window|opening|garage_door)$/.test(a.device_class) ? ["Open", "Closed"] : ["Detected", "Clear"];
      const value = item.type === "binary" ? ways[active ? 0 : 1]
        : (Number.isNaN(number) ? state : String(Math.abs(number) >= 100 ? Math.round(number) : Math.round(number * 10) / 10)) +
          (unit ? (/^[°%]/.test(unit) ? "" : " ") + unit : "");
      const line = h("div", { className: "head mid" }, icon(item.icon || "eye", 22, active ? "on" : "dim"),
        h("div", { className: "names" }, text(name, 13, "dim"), text(say(value), gone ? 14 : 19, `b${active ? " on" : ""}`)));
      line.style.right = "7px";
      return tile(72, 32, lit(false), line);
    }
  }
}

/** The clock as the panel has it: "9:05", without AM or PM. */
const clock = (now) => `${now.getHours() % 12 || 12}:${String(now.getMinutes()).padStart(2, "0")}`;

const Base = typeof HTMLElement === "undefined" ? class {} : HTMLElement;

export class BrilliantKioskPreview extends Base {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.pictures = new Map(); // address -> its img: one that is there is not fetched again
    this.rings = new Map(); // camera -> what RingStill.mjs found for it
    this.weather = {}; // {entity, daily, hourly}
    this.page = h("div", { className: "page" });
    this.fade = h("div", { className: "fade" });
    this.tabs = h("div", { className: "tabs" });
    this.screen = h("div", { className: "screen", role: "img", ariaLabel: "How the panel's Home screen will look" }, this.page, this.fade, this.tabs);
    this.shadowRoot.append(h("style", { textContent: CSS }), this.screen);
    this.page.onscroll = () => this.more();
  }

  connectedCallback() {
    if (typeof FontFace !== "undefined" && ![...document.fonts].some((f) => f.family.replace(/"/g, "") === FONT)) {
      // The panel's own typeface, Open Sans. A font face of a shadow root is not looked at: the page's.
      const url = new URL("./brilliant-kiosk-font.woff2" + V, import.meta.url).href;
      document.fonts.add(new FontFace(FONT, `url("${url}") format("woff2")`, { weight: "300 700" }));
    }
    this.timer = setInterval(() => this.clock && (this.clock.textContent = clock(new Date())), 5000);
  }

  disconnectedCallback() {
    clearInterval(this.timer);
  }

  /** The look: a theme's name, the text of the custom one, the text size, the tab names, and
   * whether the clock stands on the weather sky. */
  look({ theme, custom, scale, labels, sky }) {
    const s = resolve(theme, custom);
    const vars = {
      "--bg": s.colors.length > 1 ? `linear-gradient(${s.angle}deg,${s.colors.join(",")})` : s.colors[0],
      "--ts": scale, "--radius": s.radius, "--gap": s.gap, "--line": s.line,
    };
    for (const name of ["low", "bar", "card", "border", "track", "text", "dim", "accent", "accentSoft", "faint", "onTint", "blue", "orange", "green", "red"])
      vars[`--${name}`] = s[name];
    for (const name of ["accent", "blue"]) vars[`--${name}Ink`] = inkOn(s[name], s.text);
    for (const name of ["text", "dim", "accent", "green", "red"]) vars[`--over${first(name)}`] = s.over[name];
    styled(this.screen, vars);
    this.screen.classList.toggle("sky", sky && s.sky);
    this.screen.classList.toggle("mark", s.mark);
    this.screen.classList.toggle("inked", vars["--accentInk"] !== s.text || vars["--blueInk"] !== s.text);
    const bare = labels === "off" || (labels !== "on" && scale >= 1.25);
    this.tabs.classList.toggle("bare", bare);
    this.bare = bare;
    for (const name of this.tabs.querySelectorAll("span")) name.hidden = bare;
    this.more();
    return s;
  }

  /** Whose screen: the config of its dashboard in Home Assistant (or `without`, why there is none), the
   * lights wired to it, the extra tabs, and the alarm's and the locks' entities. */
  show({ config, without = "", wired = [], tabs = [], alarm = "", locks = [] }, hass) {
    this.of = { wired: new Set(wired), alarm, locks };
    this.layout = config ? convert(config, (id) => hass.states[id]?.attributes.friendly_name || id) : { pages: [] };
    this.extra = tabs;
    this.without = without;
    this.used = null;
    this.update(hass);
    this.forecast(hass);
  }

  /** The states of Home Assistant changed: draw again if one of them is on this screen. */
  update(hass) {
    const before = this.hass;
    this.hass = hass;
    if (!this.layout || (this.used && before && ![...this.used].some((id) => before.states[id] !== hass.states[id]))) return;
    this.used = new Set(["sun.sun"]);
    this.draw();
  }

  state(id) {
    if (!id) return undefined;
    this.used.add(id);
    return this.hass.states[id];
  }

  /* Looked for by name in all of Home Assistant: kept for a minute, as on the panel. */
  ringOf(id) {
    const known = this.rings.get(id);
    if (known && Date.now() - known.at < 60000) return known;
    const found = { at: Date.now(), ...ring(this.hass.states, id) };
    this.rings.set(id, found);
    return found;
  }

  picture(st) {
    const url = st?.attributes.entity_picture;
    if (!url) return null;
    if (!this.pictures.has(url)) {
      const img = h("img", { alt: "", src: url });
      img.onerror = () => (img.hidden = true);
      this.pictures.set(url, img);
    }
    this.kept.add(url);
    return this.pictures.get(url);
  }

  draw() {
    const page = this.layout.pages[0];
    const top = this.page.scrollTop;
    this.kept = new Set();
    const sections = (page?.sections || []).map((s) => (s.type === "hero" ? this.hero() : this.section(s))).filter(Boolean);
    this.page.replaceChildren(
      sections.length ? h("div", { className: "sections" }, ...sections) : text(page ? "This panel's Home shows no cards" : this.without, 15, "none dim")
    );
    for (const url of this.pictures.keys()) if (!this.kept.has(url)) this.pictures.delete(url);
    this.page.scrollTop = top;
    this.tabs.replaceChildren(
      ...[...this.layout.pages, ...this.extra].map((p, i) => {
        const name = text(p.title, 11);
        name.hidden = !!this.bare;
        return h("div", { className: i ? "" : "on" }, icon(p.icon, 26), name);
      })
    );
    this.more();
  }

  section(s) {
    const tiles = s.items
      .map((item) => {
        const st = this.state(item.entity);
        const shown = { wired: this.of.wired.has(item.entity) };
        if (item.type === "media") shown.picture = this.picture(st);
        if (item.type === "camera") {
          const found = this.ringOf(item.entity);
          shown.picture = this.picture(this.state(found.still) || st);
          this.state(found.activity);
          shown.old = age(this.hass.states, found, Date.now());
        }
        const made = tileOf(item, st, shown);
        const cols = COLS[item.size] || 2;
        if (made) made.style.width = `calc((100% - ${cols - 1}*var(--gap)*1px)/${cols} - .01px)`;
        return made;
      })
      .filter(Boolean);
    if (s.hideWhenEmpty && !tiles.length) return null;
    return h("section", {}, s.title ? text(s.title, 15, "title dim b") : null, h("div", { className: "flow" }, ...tiles));
  }

  hero() {
    const w = this.state(this.layout.weather);
    const inside = this.state(this.layout.insideTemp);
    const alarm = this.state(this.of.alarm)?.state;
    const { daily = [], hourly = [] } = this.weather;
    const now = new Date();
    this.clock = text(clock(now), 64);
    const left = h("div", {}, this.clock, text(now.toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" }), 16, "dim"));
    if (ALARM[alarm]) {
      const look = alarm.includes("alarm") ? "bad" : alarm.startsWith("armed") ? "on" : "good";
      const picto = { bad: "shield-alert", on: "shield-lock", good: "shield-home-outline" }[look];
      left.append(h("div", { className: `row house ${look}` }, icon(picto, 18), text(`Alarm · ${ALARM[alarm]}`, 15)));
    }
    const locks = this.of.locks.map(([id, name]) => [this.state(id)?.state, name]).filter(([state]) => LOCK[state]);
    if (locks.length) {
      const line = locks.map(([state, name]) =>
        h("div", { className: `row ${{ locked: "good", jammed: "bad" }[state] || "on"}` },
          icon({ locked: "lock", jammed: "lock-alert" }[state] || "lock-open-variant", 18), text(`${name} · ${LOCK[state]}`, 15)));
      left.append(h("div", { className: "row house locks" }, ...line));
    }
    const said = note(hourly, w?.state || "", 12);
    const side = h("div", { className: "side" },
      h("div", { className: "row" }, icon(COND_ICON[w?.state] || "weather-cloudy", 34, "on"), text(w ? `${Math.round(w.attributes.temperature)}°` : "--", 30)),
      text(w ? COND_TEXT[w.state] || first(w.state) : " ", 12, "dim"),
      text(inside ? `Inside ${Math.round(parseFloat(inside.state))}°` : " ", 12, "dim"),
      said ? text(said, 12) : null);
    const head = h("div", { className: "now" }, left, side);
    head.style.setProperty("--sky", `linear-gradient(${skyColors(w?.state || "", skyPhase(this.state("sun.sun"))).join(",")})`);
    const days = daily.slice(0, 5).map((d) =>
      h("div", {}, text(new Date(d.datetime).toLocaleDateString("en-US", { weekday: "short" }), 12, "dim"),
        icon(COND_ICON[d.condition] || "weather-cloudy", 24), text(`${Math.round(d.temperature)}°`, 13),
        text(d.templow === undefined ? "" : `${Math.round(d.templow)}°`, 11, "dim")));
    return h("div", { className: "hero" }, head, days.length ? h("div", { className: "forecast" }, ...days) : null);
  }

  async forecast(hass) {
    const id = this.layout.weather;
    if (!id) return;
    const ask = async (type) => {
      try {
        const said = await hass.callWS({ type: "call_service", domain: "weather", service: "get_forecasts", service_data: { type }, target: { entity_id: id }, return_response: true });
        return said.response?.[id]?.forecast;
      } catch {
        return null; // this weather has none of the kind
      }
    };
    const days = async () => (await ask("daily")) || byDay((await ask("twice_daily")) || []);
    const [daily, hourly] = await Promise.all([days(), ask("hourly")]);
    if (this.layout.weather !== id) return; // another panel meanwhile
    this.weather = { daily, hourly: (hourly || []).slice(0, 12) };
    this.used = new Set(["sun.sun"]);
    this.draw();
  }

  /* The fade above the tab bar, while there is more of the page below. */
  more() {
    const { scrollHeight = 0, clientHeight = 0, scrollTop } = this.page;
    this.fade.hidden = scrollHeight - clientHeight - scrollTop <= 4;
    this.fade.style.bottom = `${this.tabs.offsetHeight || 0}px`;
  }
}

if (typeof customElements !== "undefined" && !customElements.get("brilliant-kiosk-preview"))
  customElements.define("brilliant-kiosk-preview", BrilliantKioskPreview);
