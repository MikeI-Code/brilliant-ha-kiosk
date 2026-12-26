/* Brilliant kiosk: the settings of a panel, in sections.
 *
 * It only shows and sets the entities the panels publish. brilliant-kiosk-manager.js shows it on
 * each panel's page.
 */
const V = new URL(import.meta.url).search; // "?v=N" of this file's own address: the same for the next
const {
  APPEARANCE, DAY, NIGHT, SECTIONS, SET_FIRST, broughtUp, hexColor, spelled, panelsOf, partsOf, photoHint, readColors, shareOf, shownOf,
  fullLevel, idleLevel, percentOf,
  staysOn, valuesOf, whyUnused, writeColors,
} =
  await import("./brilliant-kiosk-rules.js" + V);

const pause = (ms) => new Promise((r) => setTimeout(r, ms));
const SAVE_WAIT = 30000; // ms a panel gets to take a change: some restart its screen
const GONE_WAIT = 120000; // and one that is not answering at that moment
const SETTLE = 1500; // ms after a panel is back before a change it may have missed is sent again
const CACHE = "brilliant-kiosk-panels"; // which entity is which setting, from the last visit
const PHOTOS = "media-source://media_source/local/.";
const PANEL_FOLDERS = "Brilliant Panels"; // in the media library: a folder of its own for each panel
const OPEN = "brilliant-kiosk-open"; // the sections left open, for this browser tab
/* What this tab kept under `name`, and keeping it. Without storage nothing is kept. */
export function kept(name) {
  try {
    return JSON.parse(sessionStorage.getItem(name));
  } catch {
    return null;
  }
}
export function keep(name, value) {
  try {
    sessionStorage.setItem(name, JSON.stringify(value));
  } catch {
    // not allowed here
  }
}
const COPIED = [...SECTIONS, APPEARANCE]; // what a panel can hand to another one
const MAX_LIGHTS = 8;
const ALONE = /^(firmware_updates_disabled|speaker_volume)$/; // not among the settings a panel takes together
const PER_PANEL = /^(gesture_lights|load_name_|slider_|faceplate_color$)/; // never copied to another panel
/* The settings a row looks after besides its own. */
const PARTS_OF = {
  night: ["sleep_start", "sleep_end", "night_entity"],
  motion: ["motion_ends_screensaver", "motion_wake"],
  saver: ["screensaver"],
};
/* The settings of these rows that can be copied. */
const keysOf = (items) => {
  const keys = items.flatMap((i) => (i.key ? [...(PARTS_OF[i.kind] || []), i.key] : []));
  return [...new Set(keys)].filter((k) => !PER_PANEL.test(k) && k !== "live_view_allowed");
};
export const COPIED_KEYS = keysOf(COPIED.flatMap((s) => s.items));


/** The stops of a duration slider: fine at the low end, coarser further up. */
export function stops(low, high, extra = []) {
  const all = new Set(extra);
  for (let s = 0; s <= high; s += s < 60 ? 5 : s < 300 ? 15 : s < 1800 ? 60 : 300)
    if (s >= low) all.add(s);
  return [...all].sort((a, b) => a - b);
}

/** Whether Home Assistant shows this user 12-hour times. */
export function twelveHour(locale) {
  const f = locale?.time_format;
  if (f === "12") return true;
  if (f === "24") return false;
  const lang = f === "system" ? undefined : locale?.language;
  return new Intl.DateTimeFormat(lang, { hour: "numeric" }).resolvedOptions().hour12 === true;
}

export function timeText(hhmm, twelve) {
  const [h, m] = (hhmm || "").split(":");
  if (m === undefined) return "";
  return twelve ? `${h % 12 || 12}:${m} ${h < 12 ? "AM" : "PM"}` : `${h}:${m}`;
}




export const CSS = `
:host{display:block;height:100%;overflow:auto;box-sizing:border-box;color:var(--primary-text-color);
 background:var(--primary-background-color);font:400 14px/1.45 var(--ha-font-family-body,Roboto,sans-serif)}
header{display:flex;align-items:center;gap:12px;min-height:56px;padding:0 16px;box-sizing:border-box;
 background:var(--app-header-background-color,var(--primary-color));color:var(--app-header-text-color,#fff);
 position:sticky;top:0;z-index:2}
header h1{font-size:20px;font-weight:400;margin:0}
:host([embedded]){height:auto;overflow:visible}:host([embedded]) header{display:none}
main{max-width:760px;margin:0 auto;padding:16px}
details{background:var(--ha-card-background,var(--card-background-color));margin:0 0 12px;
 border:1px solid var(--divider-color);border-radius:var(--ha-card-border-radius,12px);padding:0 16px}
summary{font-size:18px;padding:14px 0;cursor:pointer}
summary svg{margin:0 10px 0 8px;vertical-align:-4px;color:var(--secondary-text-color)}
/* A setting under another one is a branch of it: a line comes down from the one above and turns in
   at the middle of the row. The line between two rows starts where the lower row does. */
.row{position:relative;display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;padding:12px 0}
.row.under{padding-left:calc(var(--under)*30px + 14px)} /* and room between the line and what the row says */
.row::before{content:"";position:absolute;top:0;right:0;left:0;border-top:1px solid var(--divider-color)}
.row.under::before{left:calc(var(--under)*30px)} /* the line above it starts where the branch turns in */
.tree{position:absolute;left:0;top:0;bottom:0;display:flex;pointer-events:none;color:var(--secondary-text-color);opacity:.7}
.tree i{flex:0 0 30px;position:relative}
.tree i::before,.tree i::after{content:"";position:absolute;left:11px;box-sizing:border-box}
.tree .pass::before,.tree .tee::before{top:0;bottom:0;border-left:1.5px solid}
.tree .tee::after{top:50%;right:6px;border-top:1.5px solid}
.tree .end::before{top:0;height:50%;right:6px;border-left:1.5px solid;border-bottom:1.5px solid;border-bottom-left-radius:7px}
.row{scroll-margin-top:110px}
/* The same setting for the day and for the night, side by side where there is room. */
.row.both{display:block}
.cells{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,270px),1fr));gap:10px 28px;margin-top:10px}
.cell{min-width:0;padding:8px 12px;border:1px solid var(--divider-color);border-radius:10px}
.cell .head{margin-bottom:6px}.cell .name{font-size:13px;font-weight:500;color:var(--secondary-text-color)}
.cell .head.alone .name{display:none}
.cell .hint{display:block;margin-top:6px}.cell .ctl{flex-wrap:nowrap}.cell input[type=range]{flex:1 1 90px;width:90px;min-width:60px}
.cell select{width:100%}.cell .val{min-width:104px}
.text{flex:1 1 260px;min-width:0}.name{font-size:15px;display:block}
.hint{color:var(--secondary-text-color);font-size:13px;white-space:pre-line}
.why{color:var(--warning-color,#ffa600);font-size:13px}.why:empty,.note:empty{display:none}
.note{font-size:13px;color:var(--primary-color)}.note.bad{color:var(--error-color,#db4437)}
/* Beside the name: a line of its own would move what is below it from under the pointer. */
.head .name{display:inline}.head .note:not(.bad){display:inline;margin-left:10px}
.ctl{display:flex;flex-wrap:wrap;gap:8px;align-items:center;max-width:100%}
.unknown .ctl{visibility:hidden}
.hint a,.why a{color:inherit;text-decoration:underline;text-underline-offset:2px}.hint a:hover,.why a:hover{color:var(--primary-color)}
.row,.cell{transition:background-color .4s}.found{background-color:color-mix(in srgb,var(--primary-color) 22%,transparent)}
.unused .name,.unused .hint,.unused .ctl{opacity:.45}
select,input[type=text],button{font:inherit;color:inherit;background:var(--secondary-background-color);
 border:1px solid var(--divider-color);border-radius:8px;padding:8px 10px;max-width:100%;box-sizing:border-box}
select option{background:var(--card-background-color);color:var(--primary-text-color)}
button{cursor:pointer}button.icon{width:40px;height:40px;padding:0;border-radius:50%;display:grid;place-items:center}
button.icon.on{color:var(--state-light-on-color,#ffc107);border-color:currentColor}
button.main{background:var(--primary-color);color:var(--text-primary-color,#fff)}
input[type=range]{width:170px;accent-color:var(--primary-color)}
input[type=checkbox]{width:20px;height:20px;accent-color:var(--primary-color)}
input.switch{appearance:none;width:44px;height:24px;border-radius:12px;background:var(--disabled-color,#777);
 position:relative;cursor:pointer;margin:0}
input.switch::after{content:"";position:absolute;width:18px;height:18px;border-radius:50%;background:#fff;
 top:3px;left:3px;transition:left .12s}
input.switch:checked{background:var(--primary-color)}input.switch:checked::after{left:23px}
:disabled{cursor:not-allowed!important}
:focus-visible{outline:2px solid var(--primary-color);outline-offset:2px}
.colors{display:flex;flex-direction:column;gap:8px}.colors div{display:flex;gap:8px;align-items:center}
.colors input[type=text]{width:96px;font-variant-numeric:tabular-nums}
input[type=color]{width:44px;height:36px;padding:3px;box-sizing:border-box;cursor:pointer;border-radius:8px;
 border:1px solid var(--divider-color);background:var(--secondary-background-color)}
.swatch{width:60px;height:100px;border-radius:6px;border:1px solid var(--divider-color)}
.val{min-width:88px;white-space:nowrap;text-align:right;font-variant-numeric:tabular-nums}
.chip{display:inline-flex;align-items:center;gap:4px;background:var(--secondary-background-color);
 border-radius:16px;padding:4px 4px 4px 12px}
.chip button{border:0;background:none;padding:2px 8px;border-radius:50%}
.pick{position:relative}.pick ul{position:absolute;right:0;top:100%;z-index:3;margin:4px 0;padding:4px;list-style:none;
 width:min(340px,80vw);max-height:300px;overflow:auto;background:var(--card-background-color);
 border:1px solid var(--divider-color);border-radius:8px;box-shadow:0 6px 20px rgba(0,0,0,.4)}
.pick li button{display:block;width:100%;text-align:left;border:0;background:none;border-radius:6px}
.pick li button:hover,.pick li button:focus{background:var(--secondary-background-color)}
.pick small{display:block;color:var(--secondary-text-color)}
.copy{border:1px solid var(--divider-color);border-radius:12px;padding:12px 16px;margin-bottom:12px}
.status{font-weight:500;color:var(--success-color,#4caf50)}.status.off{color:var(--warning-color,#ffa600)}
.copy .line{display:flex;flex-wrap:wrap;gap:10px;align-items:center}.copy .hint{margin:8px 0 0}
.copy progress{display:block;width:100%;height:14px;margin-top:14px;appearance:none;-webkit-appearance:none;border:0;border-radius:7px;overflow:hidden;background:var(--divider-color)}
.copy progress::-webkit-progress-bar{background:none}
.copy progress::-webkit-progress-value{background:var(--primary-color);border-radius:7px;transition:width .4s}
.copy progress::-moz-progress-bar{background:var(--primary-color);border-radius:7px}
.copy progress[hidden]{display:none}
.copy .busy::before{content:"";display:inline-block;box-sizing:border-box;width:1em;height:1em;margin-right:8px;vertical-align:-.12em;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;animation:copying .8s linear infinite}
@keyframes copying{to{transform:rotate(1turn)}}
@media (prefers-reduced-motion:reduce){.copy .busy::before{animation-duration:4s}}
.multi{position:relative;margin:0;padding:0;border:0;border-radius:0;background:none}
.multi summary{list-style:none;position:relative;font-size:14px;min-width:170px;max-width:280px;box-sizing:border-box;
 padding:8px 30px 8px 10px;border:1px solid var(--divider-color);border-radius:8px;background:var(--secondary-background-color);
 white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.multi summary::-webkit-details-marker{display:none}
.multi summary::after{content:"";position:absolute;right:11px;top:50%;margin-top:-2px;border:5px solid transparent;border-top-color:currentColor;opacity:.7}
.multi .list{position:absolute;z-index:3;top:calc(100% + 4px);left:0;min-width:100%;display:flex;flex-direction:column;padding:6px;
 border:1px solid var(--divider-color);border-radius:8px;background:var(--card-background-color,#1c1c1c);box-shadow:0 6px 16px rgba(0,0,0,.5)}
.multi .list label{display:flex;gap:8px;align-items:center;padding:6px 8px;border-radius:6px;white-space:nowrap;cursor:pointer}
.multi .list label:hover{background:var(--secondary-background-color)}
.multi .every{border-bottom:1px solid var(--divider-color);border-radius:6px 6px 0 0;margin-bottom:4px}
[hidden]{display:none!important}`;

export const icon = (path) => {
  const make = (tag, attributes) => {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attributes)) el.setAttribute(name, value);
    return el;
  };
  const svg = make("svg", { viewBox: "0 0 24 24", width: "22", "aria-hidden": "true" });
  svg.append(make("path", { d: path, fill: "currentColor" }));
  return svg;
};
const POWER =
  "M16.56,5.44L15.11,6.89C16.84,7.94 18,9.83 18,12A6,6 0 0,1 12,18A6,6 0 0,1 6,12C6,9.83 7.16,7.94 8.88,6.88" +
  "L7.44,5.44C5.36,6.88 4,9.28 4,12A8,8 0 0,0 12,20A8,8 0 0,0 20,12C20,9.28 18.64,6.88 16.56,5.44M13,3H11V13H13";

const WAYS = [
  ["180", "Top to bottom"], ["0", "Bottom to top"], ["90", "Left to right"], ["270", "Right to left"],
  ["135", "To the lower right"], ["225", "To the lower left"], ["45", "To the upper right"], ["315", "To the upper left"],
];

/** A color to begin a gradient's next one with: the last one lighter, or darker where it is light. */
export function nextColor(color) {
  const parts = [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16));
  const to = parts.reduce((a, b) => a + b) > 380 ? 0 : 255;
  return `#${parts.map((c) => Math.round(c + (to - c) * 0.4).toString(16).padStart(2, "0")).join("")}`;
}

/** A color or a gradient as the panel keeps it, for a CSS background. */
export function cssOf(text) {
  const { colors, angle } = readColors(text);
  return colors.length > 1 ? `linear-gradient(${angle}deg, ${colors.join(", ")})` : colors[0];
}
export const notHex = (typed) => `"${typed}" is not a hex color. Use six digits, like #1B2A41.`;

/** The controls for a color, and unless `single` for a gradient of up to four: {parts, set(text)}.
 * `typing(on)`: they are in use, `shown(text)`: at every move of the picker, `done(text)`: chosen,
 * `wrong(typed)`: no hex value. The text is that of readColors. */
export function colorField({ id, name = "Color", single = false, typing = () => {}, shown = () => {}, done, wrong }) {
  const list = h("div", { className: "colors" });
  const more = h("button");
  const way = h("select", { ariaLabel: "Direction of the gradient" });
  let now = readColors();
  let lines = [];
  const show = () => shown(writeColors(now));
  const change = (colors, angle = now.angle) => {
    now = { colors, angle };
    draw();
    done(writeColors(now));
  };
  const replace = (i, color) => now.colors.map((c, k) => (k === i ? color : c));
  const line = (i) => {
    const label = single ? name : `${name} ${i + 1}`;
    const pick = h("input", { type: "color", ariaLabel: label });
    const hex = h("input", { type: "text", maxLength: 7, ariaLabel: `${label}, hex value` });
    if (i === 0) pick.id = id;
    const drop = h("button", { className: "icon", textContent: "×", ariaLabel: `Remove color ${i + 1}`, title: "Remove this color" });
    // Until it is chosen the panel's own word does not come in between.
    pick.oninput = () => {
      typing(true);
      now = { ...now, colors: replace(i, pick.value) };
      hex.value = pick.value.toUpperCase();
      show();
    };
    pick.onchange = () => {
      typing(false);
      change(replace(i, pick.value));
    };
    hex.oninput = () => typing(true);
    pick.onblur = hex.onblur = () => typing(false);
    hex.onchange = () => {
      typing(false);
      const color = hexColor(hex.value);
      if (color) return change(replace(i, color));
      wrong(hex.value);
      draw();
    };
    drop.onclick = () => change(now.colors.filter((_, k) => k !== i));
    return { el: h("div", {}, pick, hex, drop), pick, hex, drop };
  };
  const draw = () => {
    const { colors, angle } = now;
    if (lines.length !== colors.length) {
      lines = colors.map((_, i) => line(i));
      list.replaceChildren(...lines.map((l) => l.el));
    }
    colors.forEach((color, i) => {
      lines[i].pick.value = color;
      lines[i].hex.value = color.toUpperCase();
      lines[i].drop.hidden = colors.length < 2;
    });
    more.textContent = colors.length > 1 ? "Add a color" : "Make a gradient";
    more.hidden = colors.length > 3;
    way.hidden = colors.length < 2;
    setOptions(way, WAYS.some(([a]) => a === String(angle)) ? WAYS : [...WAYS, [String(angle), `${angle}°`]], String(angle));
    show();
  };
  more.onclick = () => change([...now.colors, nextColor(now.colors.at(-1))]);
  way.onchange = () => change(now.colors, Number(way.value));
  return {
    parts: single ? [list] : [list, h("div", { className: "colors" }, way, more)],
    set: (value) => {
      now = readColors(value);
      draw();
    },
  };
}

/** A panel's name: its room, or its own without "Brilliant panel" at the end. */
export function panelName(hass, device) {
  const d = hass.devices[device];
  const area = d?.area_id && hass.areas[d.area_id]?.name;
  return area || (d?.name_by_user || d?.name || "Panel").replace(/ (Control )?Brilliant panel$/, "");
}

/** Hand an element what was set on it before its class was there. These files fetch each other
 * before they define their elements, and Home Assistant may make the element and give it `hass`
 * meanwhile: that sits on the element as a plain value and hides the class's own setter. */
export function adopt(el, names = ["panel", "narrow", "route", "hass"]) {
  for (const name of names) {
    if (!Object.hasOwn(el, name)) continue;
    const value = el[name];
    delete el[name];
    el[name] = value;
  }
}

/** An entity's name without its device's in front. */
export function entityName(hass, id) {
  const full = hass.states[id]?.attributes.friendly_name || id;
  const d = hass.devices[hass.entities[id]?.device_id];
  for (const prefix of [d?.name_by_user, d?.name]) if (prefix && full.startsWith(`${prefix} `)) return full.slice(prefix.length + 1);
  return full;
}

/** Which entity is which setting, as the last visit left it: {device id: {key: entity id}} of the
 * panels that are still there, or null. The list of every entity in the house takes a while. */
export function lastPanels(hass) {
  try {
    const last = Object.entries(JSON.parse(localStorage.getItem(CACHE)) || {});
    const still = last.filter(([id, keys]) => hass.devices[id] && hass.entities[keys.screensaver]);
    return still.length ? Object.fromEntries(still) : null;
  } catch {
    return null; // nothing kept, or not in this form
  }
}

export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, value] of Object.entries(props)) {
    if (k in el) el[k] = value;
    else el.setAttribute(k, value);
  }
  el.append(...children.filter((c) => c !== undefined && c !== null));
  return el;
}

export const setOptions = (select, pairs, value) => {
  const now = JSON.stringify(pairs);
  if (select.dataset.pairs !== now) {
    select.dataset.pairs = now;
    select.replaceChildren(...pairs.map(([val, text]) => h("option", { value: val, textContent: text })));
  }
  select.value = value;
};

const Base = typeof HTMLElement === "undefined" ? class {} : HTMLElement;

export class BrilliantKioskSettings extends Base {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.panels = null; // {device id: {key: entity id}}
    this.rows = [];
    this.pending = {}; // {"device key": {key, device, want, sent, lost, since, timer, done}}, of every panel
    this.known = {}; // {device id: {key: the last value it had}}, for while a panel restarts something
    this.nightRun = {}; // {device id: number of choices in its night row}: only the last one counts
    this.registryRead = 0;
  }

  set hass(hass) {
    const before = this._hass;
    this._hass = hass;
    if (!before) this.start();
    else if (before.entities !== hass.entities) this.readRegistry();
    this.checkPending();
    // Home Assistant says so at every change in the house: a page that is not shown waits.
    if (!this.device || !this.rows.length || this.isConnected === false) return;
    const own = !before || Object.values(this.panels[this.device]).some((id) => before.states[id] !== hass.states[id]);
    if (own) this.remember();
    if (own || before.locale !== hass.locale || this.lampsChanged(before)) this.update();
  }

  /* Shown again: by what the settings are now. */
  connectedCallback() {
    adopt(this);
    if (!this.device || !this.rows.length) return;
    this.remember();
    this.update();
  }

  /** Show this panel (a device id): for a page that has this one inside it. */
  show(panel) {
    this.panel = panel;
    if (!this.panels?.[panel] || this.device === panel) return;
    this.device = panel;
    this.nightChoice = null;
    this.build();
  }

  /* Home Assistant says when its sidebar is folded away: only then is there a button for it. */
  set narrow(narrow) {
    this._narrow = narrow;
    if (this.menu) this.menu.hidden = !narrow;
  }

  get hass() {
    return this._hass;
  }

  lampsChanged(before) {
    return Object.keys(this._hass.states).some(
      (id) => /^(light|switch\.adaptive_lighting)/.test(id) && before.states[id] !== this._hass.states[id]
    );
  }

  start() {
    this.menu = h("button", { className: "icon", ariaLabel: "Open the sidebar", textContent: "☰", hidden: !this._narrow });
    this.menu.onclick = () =>
      this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true }));
    this.main = h("main", {}, h("p", { textContent: "Loading…" }));
    this.shadowRoot.append(
      h("style", { textContent: CSS }),
      h("header", {}, this.menu, h("h1", { textContent: "Brilliant Panels" })),
      this.main
    );
    this.fromLastVisit();
    this.readRegistry();
  }

  /* The list of every entity in the house takes a while to come: begin with what it said last time. */
  fromLastVisit() {
    this.panels = lastPanels(this._hass);
    if (this.panels) this.build();
  }

  async readRegistry() {
    if (this.fed) return; // the page this one is in fetches the list, once for both (feed)
    const run = ++this.registryRead;
    let found;
    try {
      found = panelsOf(await this._hass.callWS({ type: "config/entity_registry/list" }));
    } catch (e) {
      if (!this.panels) this.main.replaceChildren(h("p", { textContent: `Could not read the panels: ${e.message || e}` }));
      return;
    }
    if (run === this.registryRead) this.feed(found);
  }

  /** Take which entity is which setting ({device id: {key: entity id}}), and show what changed. */
  feed(found) {
    if (!found || !this.main) return;
    const old = this.panels;
    this.panels = found;
    // Another panel's entities may come and go without a flicker here.
    // Nor does the live view's own switch, which goes and comes with the camera: its row stays.
    const lasting = (own) => Object.entries(own || {}).filter(([key]) => !/^live_view/.test(key)).sort();
    const shown = (panels) => panels && JSON.stringify([Object.keys(panels).sort(), lasting(panels[this.device])]);
    try {
      localStorage.setItem(CACHE, JSON.stringify(found));
    } catch {
      // no room, or not allowed: the next visit waits for the list again
    }
    if (shown(old) === shown(found)) {
      if (this.rows.length) this.update();
      return;
    }
    const top = this.scrollTop;
    this.build();
    this.scrollTop = top;
  }

  deviceName(id) {
    return panelName(this._hass, id);
  }

  build() {
    const ids = Object.keys(this.panels).sort((a, b) => this.deviceName(a).localeCompare(this.deviceName(b)));
    if (!ids.length) {
      this.device = null;
      this.main.replaceChildren(h("p", { textContent: "No Brilliant panel publishes its settings to Home Assistant." }));
      return;
    }
    const wanted = this.panel || this.device;
    this.device = ids.includes(wanted) ? wanted : ids[0];
    this.open ||= new Set(kept(OPEN) || SECTIONS.slice(0, 3).map((s) => s.title));
    this.copyBox ||= h("div", { className: "copy", hidden: true }); // a copy goes on while the page is rebuilt
    this.offerCopy(ids);
    this.offline = h("p", { className: "note bad", role: "status" });
    this.rows = [];
    this.remember();
    const sections = SECTIONS.map((section) => this.section(section)).filter(Boolean);
    this.main.replaceChildren(this.copyBox, this.offline, ...sections);
    for (const p of Object.values(this.pending)) this.tell(p.device, p.key, "Saving…");
    this.update();
    if (this.toReveal) this.reveal(...this.toReveal);
  }

  /** Open the section `title` and bring the row of the setting `key` into view. */
  reveal(title, key) {
    if (!this.rows.length) return void (this.toReveal = [title, key]); // until there are rows
    this.toReveal = null;
    const row = this.rows.find((r) => r.item.key === key);
    if (!row) return;
    this.open.add(title);
    row.el.closest("details").open = true;
    row.el.scrollIntoView({ block: "start" });
  }

  itemsOf(section) {
    const have = Object.keys(this.panels[this.device]);
    if (have.includes("capture_live_view") && !have.includes("live_view_allowed")) have.push("live_view_allowed");
    const out = [];
    for (const item of section.items) {
      if (item.key) {
        if (have.includes(item.key)) out.push(item);
        continue;
      }
      for (const key of have) {
        const m = item.match.exec(key);
        if (m) out.push({ ...item, key, n: Number(m[1]), label: item.label?.(m[1]) });
      }
    }
    // Each touch slider with its own two settings, not all of one kind and then all of the next.
    const strip = (i) => /^slider_/.test(i.key);
    const strips = out.filter(strip).sort((a, b) => a.n - b.n);
    let k = 0;
    return out.map((i) => (strip(i) ? strips[k++] : i));
  }

  section(section) {
    const items = this.itemsOf(section);
    if (!items.length) return null;
    const box = h("details", { open: this.open.has(section.title) }, h("summary", {}, icon(section.icon), section.title));
    box.ontoggle = () => {
      this.open[box.open ? "add" : "delete"](section.title);
      keep(OPEN, [...this.open]); // for coming back to the page as it was left
    };
    let both = null; // the row that holds the settings for the day and for the night
    for (const item of items) {
      if (!item.column) box.append(this.row(item));
      else {
        if (both?.label !== item.label) {
          both = { label: item.label, cells: h("div", { className: "cells" }), about: h("span", { className: "hint" }) };
          const text = h("div", { className: "text" }, h("span", { className: "name", textContent: item.label }), both.about);
          const el = h("div", { className: "row both", role: "group" }, text, both.cells);
          el.setAttribute("aria-label", item.label);
          box.append(el);
        }
        both.cells.append(this.row(item, both.about));
      }
    }
    return box;
  }

  // ---------- one setting ----------
  /* `about`: it is one of two side by side, and this is where to say what they are for. */
  row(item, about = null) {
    const id = this.panels[this.device][item.key];
    const state = this._hass.states[id];
    const domain = id?.split(".")[0];
    const kind = item.kind || { switch: "switch", select: "select", number: "slider", text: "text" }[domain];
    const label = item.label || this.plainName(id);
    const rowId = `s-${item.id || item.key}`;
    const row = {
      item, rowId, label, about,
      why: h("span", { className: "why" }),
      hint: h("span", { className: "hint", id: `${rowId}-h` }),
      note: h("div", { className: "note", role: "status" }),
      controls: h("div", { className: "ctl" }),
    };
    const name = h("label", { className: "name", textContent: item.column || label, htmlFor: rowId });
    row.tree = h("span", { className: "tree", ariaHidden: "true" });
    const says = [h("div", { className: "head" }, name, row.note), row.hint, h("div", {}, row.why)];
    if (about) row.el = h("div", { className: "cell" }, says[0], row.controls, ...says.slice(1));
    else row.el = h("div", { className: "row" }, row.tree, h("div", { className: "text" }, ...says), row.controls);
    if (item.under) {
      row.el.style.setProperty("--under", item.under);
      row.el.classList.add("under");
    }
    row.set = this[`make_${kind}`](row, state);
    // Safari gives a slider no focus: the drag itself says that it is in use.
    for (const range of row.controls.querySelectorAll("input[type=range]")) {
      range.onpointerdown = () => (row.dragging = true);
      range.onpointerup = range.onpointercancel = range.onblur = () => (row.dragging = false);
    }
    this.rows.push(row);
    return row.el;
  }

  plainName(id) {
    return this._hass.entities[id]?.name || this.nameOf(id);
  }

  make_switch(row) {
    const box = h("input", { type: "checkbox", className: "switch", id: row.rowId });
    box.setAttribute("role", "switch");
    box.onchange = () => this.save(row.item.key, box.checked ? "on" : "off");
    row.controls.append(box);
    return (value) => (box.checked = value === "on");
  }

  make_select(row) {
    const select = h("select", { id: row.rowId });
    select.onchange = () => this.save(row.item.key, select.value);
    row.controls.append(select);
    return (value, v, state) => {
      const given = typeof row.item.options === "function" ? row.item.options(v) : row.item.options;
      // `listed`: the page offers these and no others, in this order, of what the panel takes.
      const all = state?.attributes.options || [];
      const offered = row.item.listed ? Object.keys(given).filter((o) => all.includes(o)) : all;
      setOptions(select, offered.map((o) => [o, given?.[o] || o]), value);
    };
  }

  /* What movement brings up, by day or at night: that setting, motion_ends_screensaver, and motion_wake
   * as one choice. */
  make_motion(row) {
    const select = h("select", { id: row.rowId });
    select.onchange = () => {
      const v = this.values();
      const have = this.panels[this.device];
      const choice = select.value; // read once: a save draws the page again
      const shows = { [DAY.shows]: broughtUp(v, DAY), [NIGHT.shows]: broughtUp(v, NIGHT), [row.item.key]: choice };
      // The two shared settings must not change what the other one brings up: it is set to that.
      if (have.motion_ends_screensaver && Object.values(shows).includes("kiosk")) this.save("motion_ends_screensaver", "on");
      for (const [key, want] of Object.entries(shows)) if (have[key] && want) this.save(key, want);
      if (have.motion_wake && choice !== "nothing") this.save("motion_wake", "on");
    };
    row.controls.append(select);
    return (_value, v, state) => {
      const all = state?.attributes.options || [];
      setOptions(select, Object.entries(row.item.options).filter(([o]) => all.includes(o)), broughtUp(v, row.item.hour));
    };
  }

  /* How long the screensaver is shown: not at all, for a time, or always (nothing makes the screen darker). */
  make_saver(row) {
    const { hour } = row.item;
    const words = (s) => (s === 0 ? "Don't show it" : s === Infinity ? "Always" : spelled(s));
    const draw = this.steps(row, words, (secs) => {
      const v = this.values();
      if (secs) this.save("screensaver", "on");
      if (secs === Infinity) return this.save(hour.share, "100");
      if (shareOf(v, hour) >= 100 && (secs || staysOn(v, hour))) this.save(hour.share, "0");
      return this.save(hour.secs, String(secs));
    });
    return (value, v, state) => {
      const now = staysOn(v, hour) ? Infinity : v.screensaver === "off" ? 0 : Math.round(Number(value)) || 0;
      if (this.panels[this.device][hour.share]) draw([...stops(10, state?.attributes?.max ?? 3600, [0, ...(now < Infinity ? [now] : [])]), Infinity], now);
      else draw(stops(10, state?.attributes?.max ?? 3600, [0, now]), now);
    };
  }

  /* How bright the screen is after that, in percent; 0 is off. */
  make_share(row) {
    const { hour } = row.item;
    let what = "";
    const words = (n) => (n === 0 ? "Off" : n >= 100 ? "Unchanged" : `${what} ${n} %`);
    const draw = this.steps(row, words, (n) => this.save(hour.share, String(n)));
    // All of it is the choice "Always" above. Where the screen dims instead, there is no such choice.
    return (value, v) => {
      what = v.screensaver === "off" ? "Dimmed to" : "Photos at"; // these stay up, only darker
      // In the steps the panel has, up to what the screen has before it is dimmed.
      const all = Array.from({ length: fullLevel(v, hour).level + 1 }, (_, level) => percentOf(level)).filter((n) => n < 100);
      const always = Number(value) >= 100;
      if (always || v.screensaver === "off") all.push(100);
      draw(all, always ? 100 : percentOf(idleLevel(v, hour)));
    };
  }

  /* A slider over a list of numbers, with words for them beside it: draw(list, the one that is set). */
  steps(row, words, done) {
    const range = h("input", { type: "range", id: row.rowId, step: 1, min: 0 });
    const val = h("span", { className: "val" });
    let list = [];
    const show = () => {
      val.textContent = words(list[range.value] ?? 0);
      range.setAttribute("aria-valuetext", val.textContent);
    };
    range.oninput = show;
    range.onchange = () => done(list[range.value]);
    row.controls.append(range, val);
    return (all, now) => {
      list = all;
      range.max = list.length - 1;
      range.value = Math.max(0, list.indexOf(now));
      show();
    };
  }

  /* The Live View's state, which the panel changes by itself, and the one thing to do about it. */
  make_live(row) {
    const said = h("span", { className: "status", id: `${row.rowId}-s` });
    const act = h("button", { id: row.rowId });
    act.setAttribute("aria-describedby", said.id);
    row.controls.append(said, act);
    let now;
    act.onclick = () => this.save(row.item.key, now === "on" ? "off" : "on");
    return (value, v) => {
      now = value;
      const stopped = v.live_view === "blocked";
      said.textContent =
        value === "on" ? (v.live_view === "live" ? "Being watched" : "Ready") : stopped ? "Stopped at the panel" : "Paused";
      said.classList.toggle("off", value !== "on");
      act.textContent = value === "on" ? "Pause" : "Resume";
    };
  }

  make_format(row) {
    const select = h("select", { id: row.rowId });
    setOptions(select, [["on", "Compressed video (H.264)"], ["off", "Picture by picture (MJPEG)"]], "on");
    select.onchange = () => this.save(row.item.key, select.value);
    row.controls.append(select);
    return (value) => (select.value = value ?? "on");
  }

  /* The photos of the screensaver: every panel fetches those in Home Assistant's media library. */
  /* The buttons that put photos into the folder chosen in the row, and how many are there. */
  photoButtons(row) {
    const files = h("input", { type: "file", accept: "image/jpeg,image/png", multiple: true, hidden: true });
    const add = h("button", { textContent: "Add photos…" });
    const see = h("button", { textContent: "Remove photos…", title: "Opens Home Assistant's media library, where a photo can be deleted" });
    add.onclick = () => files.click();
    see.onclick = () => {
      history.pushState(null, "", "/media-browser/browser");
      window.dispatchEvent(new CustomEvent("location-changed"));
    };
    files.onchange = async () => {
      row.busy = true;
      this.update();
      const failed = [];
      const list = [...files.files];
      for (const [i, file] of list.entries()) {
        this.say(row, `Adding ${i + 1} of ${list.length}…`);
        const sent = await this.upload(this.photoRoot(), file).catch(() => null);
        if (!sent?.ok) failed.push(`${file.name}${sent?.status === 413 ? " (too large)" : ""}`);
      }
      files.value = "";
      row.busy = false;
      const added = list.length - failed.length;
      this.say(
        row,
        `${added} added.${added ? " The panels fetch them within 30 minutes." : ""}` +
          (failed.length ? ` Not added: ${failed.join(", ")}.` : ""),
        failed.length > 0
      );
      count();
    };
    row.controls.append(add, see, files);
    const count = async () => {
      const n = await this.countPhotos(this.photoRoot()).catch(() => null);
      const have = n === null ? "" : n ? `${n} there now. ` : "None there yet. ";
      row.item = {
        ...row.item,
        hint: (v) => have + photoHint(v),
      };
      this.update();
    };
    count();
    this.recount = count;
  }

  /* Put a file into a folder of the media library; Home Assistant makes a folder that is not there. */
  upload(folder, file) {
    const body = new FormData();
    body.append("media_content_id", folder);
    body.append("file", file);
    return this._hass.fetchWithAuth("/api/media_source/local_source/upload", { method: "POST", body });
  }

  /* Where this panel's photos are in the media library: its folder, or all of it. */
  photoRoot(folder = this.values().ha_photo_folder) {
    return folder ? `media-source://media_source/local/${folder}` : PHOTOS;
  }

  /* The folder of the media library that is this panel's own: "Brilliant Panels/Kitchen". */
  ownFolder(device = this.device) {
    const name = this.deviceName(device).replace(/[^A-Za-z0-9 _()&+,.-]/g, "").trim() || "Panel";
    return `${PANEL_FOLDERS}/${name}`;
  }

  /* The folders of the media library, as paths inside it. */
  async mediaFolders(root = PHOTOS, depth = 0) {
    const { children = [] } = await this._hass.callWS({ type: "media_source/browse_media", media_content_id: root });
    const own = children.filter((c) => c.can_expand).map((c) => c.media_content_id);
    const below = depth < 2 ? await Promise.all(own.map((id) => this.mediaFolders(id, depth + 1))) : [];
    return [...own.map((id) => decodeURIComponent(id.split("/local/")[1] || "").replace(/^\.\//, "")), ...below.flat()].filter(Boolean);
  }

  /* Home Assistant cannot rename a folder of the media library: its photos are put into the new one
   * and taken out of the old, one at a time, and then the panel is told. Photos in folders inside
   * it stay where they are. */
  async moveFolder(row, from, to, button) {
    const { device } = this; // the page may show another panel by the time the photos are moved
    button.disabled = true;
    try {
      const { children = [] } = await this._hass.callWS({ type: "media_source/browse_media", media_content_id: this.photoRoot(from) });
      const photos = children.filter((c) => !c.can_expand);
      for (const [i, photo] of photos.entries()) {
        this.say(row, `Moving ${i + 1} of ${photos.length}…`);
        const { url } = await this._hass.callWS({ type: "media_source/resolve_media", media_content_id: photo.media_content_id });
        const got = await this._hass.fetchWithAuth(url);
        if (!got.ok) throw new Error(`${photo.title} could not be read`);
        const file = new File([await got.blob()], photo.title, { type: photo.media_content_type || "image/jpeg" });
        const put = await this.upload(this.photoRoot(to), file);
        if (!put.ok) throw new Error(`${photo.title} could not be put into the new folder`);
        await this._hass.callWS({ type: "media_source/local_source/remove", media_content_id: photo.media_content_id });
      }
      if (await this.save(row.item.key, to, device)) this.say(row, `${photos.length} moved. The old folder is empty now and can be deleted in Media.`);
      else this.say(row, `${photos.length} moved, but the panel did not take the new folder. Choose it in the list.`, true);
      this.recount?.();
    } catch (e) {
      // What was moved is in the new folder, the rest in the old one, and the panel still shows the old one.
      this.say(row, `Stopped: ${e.message || e}. The panel still shows the old folder.`, true);
    } finally {
      button.disabled = false;
    }
  }

  make_folder(row) {
    const select = h("select", { id: row.rowId });
    let folders = [];
    let shown;
    const draw = (value) => {
      shown = value;
      // The panel's own folder is always offered: Home Assistant makes it with the first photo put there.
      const own = this.ownFolder();
      const all = [...new Set([...folders, ...(value ? [value] : [])])].filter((f) => f !== own && f !== PANEL_FOLDERS);
      all.sort((a, b) => a.localeCompare(b));
      setOptions(select, [["", "All photos"], [own, `${own} (this panel's own)`], ...all.map((f) => [f, f])], value || "");
      // The panel was renamed: it still shows the folder it had, under the old name.
      const others = Object.keys(this.panels).map((id) => this.ownFolder(id));
      const old = value && value.startsWith(`${PANEL_FOLDERS}/`) && !others.includes(value) ? value : "";
      rename.hidden = !old;
      rename.textContent = old ? `Move photos to "${own.slice(PANEL_FOLDERS.length + 1)}"` : "";
      rename.title = old
        ? `The panel has another name now. Moves the photos from "${old}" to "${own}" and has the panel show that folder.`
        : "";
      rename.onclick = () => this.moveFolder(row, old, own, rename);
    };
    const rename = h("button", { hidden: true });
    select.onchange = async () => {
      await this.save(row.item.key, select.value);
      this.recount?.(); // how many there are is of that folder now
    };
    row.controls.append(select, rename);
    this.photoButtons(row);
    this.mediaFolders()
      .then((found) => {
        folders = found;
        draw(shown);
      })
      .catch(() => {});
    return (value) => draw(value || "");
  }

  async countPhotos(folder) {
    const { children = [] } = await this._hass.callWS({ type: "media_source/browse_media", media_content_id: folder });
    const inside = await Promise.all(children.filter((c) => c.can_expand).map((c) => this.countPhotos(c.media_content_id)));
    // The panels leave out what they recorded and uploaded themselves.
    const photo = (c) => c.media_class === "image" && !/-\d{8}-\d{6}-(audio|snapshot|video)-[0-9a-f]{6}\./.test(c.title);
    return children.filter(photo).length + inside.reduce((a, b) => a + b, 0);
  }

  make_slider(row) {
    const range = h("input", { type: "range", id: row.rowId });
    const val = h("span", { className: "val" });
    const ends = row.item.ends || [];
    const level = /_level$/.test(row.item.key); // 1 to 15 for the panel, in percent for people
    let unit = "";
    const show = () => {
      val.textContent = level ? `${percentOf(range.value)} %` : `${range.value}${unit}`;
      if (level) range.setAttribute("aria-valuetext", val.textContent);
    };
    range.oninput = show;
    range.onchange = () => this.save(row.item.key, range.value);
    row.controls.append(...ends.slice(0, 1), range, ...ends.slice(1), val);
    return (value, v, state) => {
      const a = state?.attributes || {};
      // The panel keeps these two no brighter than the screen in use.
      const cap = /^(dim|min)_level$/.test(row.item.key) && Number(v.day_level);
      Object.assign(range, { min: a.min ?? 0, max: Math.min(a.max ?? 100, cap || Infinity), step: a.step ?? 1 });
      unit = a.unit_of_measurement ? ` ${a.unit_of_measurement}` : "";
      range.value = value;
      show();
    };
  }

  make_duration(row) {
    const words = (s) => (s === 0 && row.item.zero) || spelled(row.plus ? row.plus + Math.max(1, s) : s);
    const draw = this.steps(row, words, (s) => this.save(row.item.key, String(s)));
    return (value, v, state) => {
      row.plus = row.item.plus?.(v) || 0;
      const { min = 0, max: most = 600 } = state?.attributes || {};
      const max = Math.min(most, row.item.max ?? most);
      const now = Math.round(Number(value));
      const usable = Number.isFinite(now) ? [now] : [];
      if (max <= 60) draw(Array.from({ length: max - min + 1 }, (_, i) => min + i), now);
      else if (row.item.zeroLast) draw([...stops(30, max, usable.filter(Boolean)), 0], now);
      else if (row.item.zero) draw(stops(30, max, [0, ...usable]), now);
      else draw(stops(min, max, usable), now);
    };
  }

  make_text(row) {
    const input = h("input", { type: "text", id: row.rowId });
    input.oninput = () => (row.typing = true);
    input.onblur = () => (row.typing = false);
    input.onchange = () => {
      row.typing = false;
      this.save(row.item.key, input.value.trim());
    };
    row.controls.append(input);
    return (value, _v, state) => {
      input.maxLength = state?.attributes.max ?? 255;
      input.value = value ?? "";
    };
  }

  /* The color of the screensaver, or the colors of its gradient and their direction. */
  make_color(row) {
    const sample = h("div", { className: "swatch", title: "How it looks on the panel" });
    const field = colorField({
      id: row.rowId,
      typing: (on) => (row.typing = on),
      shown: (text) => (sample.style.background = cssOf(text)),
      done: (text) => this.save(row.item.key, text),
      wrong: (typed) => this.say(row, notHex(typed), true),
    });
    row.controls.append(sample, ...field.parts);
    return field.set;
  }

  make_load(row) {
    row.label = `Name for load #${row.item.n + 1}`;
    row.el.querySelector(".name").textContent = row.label;
    const set = this.make_text(row);
    const own = this.panels[this.device];
    const lamp = own[`load_${row.item.n}`] || own.load;
    const power = h("button", { className: "icon", title: "Turn this light on or off, to see which one it is" }, icon(POWER));
    power.onclick = () => this._hass.callService("light", "toggle", { entity_id: lamp }).catch((e) => this.say(row, e.message, true));
    if (lamp) row.controls.append(power);
    return (value, v, state) => {
      set(value, v, state);
      const on = this._hass.states[lamp]?.state === "on";
      power.classList.toggle("on", on);
      power.setAttribute("aria-label", `${row.label}: turn ${on ? "off" : "on"}`);
    };
  }

  /* A button that opens a searchable list; `list()` gives [id, name, more]. */
  picker(label, list, chosen) {
    const button = h("button", { textContent: label, ariaExpanded: "false" });
    const input = h("input", { type: "text", placeholder: "Search", ariaLabel: `Search: ${label}` });
    const ul = h("ul", { hidden: true });
    const close = () => {
      ul.hidden = true;
      button.ariaExpanded = "false";
    };
    const fill = () => {
      const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
      const hits = list().filter((e) => words.every((w) => e.join(" ").toLowerCase().includes(w)));
      const lines = hits.slice(0, 60).map(([id, name, more]) => {
        const b = h("button", {}, name, h("small", { textContent: more }));
        b.onclick = () => {
          close();
          button.focus();
          chosen(id);
        };
        return h("li", {}, b);
      });
      ul.replaceChildren(h("li", {}, input), ...(lines.length ? lines : [h("li", { textContent: "Nothing found" })]));
      input.focus();
    };
    input.oninput = fill;
    button.onclick = () => {
      if (!ul.hidden) return close();
      input.value = "";
      ul.hidden = false;
      button.ariaExpanded = "true";
      fill();
    };
    const box = h("div", { className: "pick" }, button, ul);
    box.onkeydown = (e) => {
      if (e.key !== "Escape" || ul.hidden) return;
      close();
      button.focus();
    };
    box.addEventListener("focusout", (e) => {
      if (e.relatedTarget && !box.contains(e.relatedTarget)) close();
    });
    box.button = button;
    return box;
  }

  /* The name without that of the device it is on: "Hall Lantern", not "… Brilliant panel Hall Lantern". */
  nameOf(id) {
    return entityName(this._hass, id);
  }

  areaOf(id) {
    const e = this._hass.entities[id];
    const area = e?.area_id || this._hass.devices[e?.device_id]?.area_id;
    return this._hass.areas[area]?.name || "";
  }

  wired() {
    const own = this.panels[this.device];
    return Object.keys(own).filter((k) => /^load(_\d+)?$/.test(k)).map((k) => own[k]);
  }

  lampList(skip = []) {
    const wired = this.wired();
    const line = (id, first) => [id, this.nameOf(id), first ? "Wired to this panel" : [this.areaOf(id), id].filter(Boolean).join(" · ")];
    const others = Object.keys(this._hass.states).filter((id) => id.startsWith("light.") && !wired.includes(id));
    others.sort((a, b) => this.nameOf(a).localeCompare(this.nameOf(b)));
    return [...wired.map((id) => line(id, true)), ...others.map((id) => line(id))].filter(([id]) => !skip.includes(id));
  }

  make_lights(row) {
    let ids = [];
    const chips = h("span", { className: "ctl" });
    const store = (next) => this.save(row.item.key, next.join(","));
    const add = this.picker("Add a light", () => this.lampList(ids), (id) => store([...ids, id]));
    add.button.id = row.rowId;
    row.item = { ...row.item, hint: "Tap with two fingers to switch, slide with two to dim. Up to eight lights." };
    row.controls.append(chips, add);
    return (value) => {
      ids = (value || "").split(",").map((s) => s.trim()).filter((s) => s.startsWith("light."));
      chips.replaceChildren(
        ...(ids.length ? [] : [h("span", { className: "hint", textContent: "All lights wired to this panel" })]),
        ...ids.map((id) => {
          const name = this.nameOf(id);
          const x = h("button", { textContent: "×", ariaLabel: `Remove ${name}` });
          x.onclick = () => store(ids.filter((other) => other !== id));
          return h("span", { className: "chip", title: id }, name, x);
        })
      );
      add.hidden = ids.length >= MAX_LIGHTS;
    };
  }

  make_strip(row) {
    const now = h("span", { className: "ctl" });
    const list = () => [
      ...this.loadNames().map((name) => [name, name, "Wired to this panel"]),
      ...this.lampList(this.loadNames().length ? this.wired() : []),
    ];
    const pick = this.picker("Choose a light", list, (id) => this.save(row.item.key, id));
    pick.button.id = row.rowId;
    row.controls.append(now, pick);
    return (value) => {
      const x = h("button", { textContent: "×", ariaLabel: `Remove ${value}` });
      x.onclick = () => this.save(row.item.key, "");
      now.replaceChildren(
        value ? h("span", { className: "chip" }, value.startsWith("light.") ? this.nameOf(value) : value, x) : h("span", { className: "hint", textContent: "Nothing" })
      );
    };
  }

  /* A light sensor of Home Assistant, or none: a plain list, as there are never many. */
  make_sensor(row) {
    const select = h("select", { id: row.rowId });
    select.onchange = () => this.save(row.item.key, select.value);
    row.controls.append(select);
    const lux = (id) => {
      const a = this._hass.states[id].attributes;
      return id.startsWith("sensor.") && (a.device_class === "illuminance" || a.unit_of_measurement === "lx");
    };
    const name = (id) => {
      const where = this.areaOf(id);
      const said = this._hass.states[id]?.attributes.friendly_name || id;
      return where && !said.includes(where) ? `${said} (${where})` : said;
    };
    return (value) => {
      const ids = Object.keys(this._hass.states).filter(lux);
      if (value && !ids.includes(value)) ids.push(value); // one that is gone still shows as what is set
      ids.sort((a, b) => name(a).localeCompare(name(b)));
      setOptions(select, [["", ids.length ? "No sensor" : "No light sensor in Home Assistant"], ...ids.map((id) => [id, name(id)])], value || "");
    };
  }

  /* The lines of the tree, for the rows in sight: at each level a row is under, the line passes by
   * ("pass"), or at its own level turns in to it, going on to a later row of that level ("tee") or
   * ending here ("end"). */
  drawTree() {
    const shown = this.rows.filter((row) => !row.el.hidden);
    shown.forEach((row, i) => {
      const depth = row.item.under || 0;
      const marks = [];
      for (let level = 1; level <= depth; level++) {
        // The next row that is not deeper than this level, in the same section: one of this level goes on.
        const next = shown.slice(i + 1).find((r) => r.el.parentNode !== row.el.parentNode || (r.item.under || 0) <= level);
        const on = !!next && next.el.parentNode === row.el.parentNode && (next.item.under || 0) === level;
        marks.push(level === depth ? (on ? "tee" : "end") : on ? "pass" : "");
      }
      if (row.tree.dataset.marks !== marks.join()) {
        row.tree.dataset.marks = marks.join();
        row.tree.replaceChildren(...marks.map((className) => h("i", { className })));
      }
    });
  }

  /* The names Brilliant has for this panel's wired lights: a strip works those without Home Assistant. */
  loadNames() {
    return this._hass.states[this.panels[this.device].panel_generation]?.attributes.wired_loads || [];
  }

  make_feed(row) {
    const select = h("select", { id: row.rowId });
    select.onchange = () => this.save(row.item.key, select.value);
    row.controls.append(select);
    return (value) => {
      const names = [...new Set([...this.loadNames(), ...(value ? [value] : [])])];
      setOptions(select, [["", "None: always powered"], ...names.map((n) => [n, n])], value || "");
    };
  }

  // ---------- the night: set times, Adaptive Lighting, or a switch ----------
  sleepSwitches() {
    return Object.keys(this._hass.states)
      .filter((id) => this._hass.entities[id]?.platform === "adaptive_lighting" && /^switch\..*sleep_mode/.test(id))
      .sort();
  }

  timePicker(key, label) {
    const hour = h("select", { ariaLabel: `${label}: hour` });
    const minute = h("select", { ariaLabel: `${label}: minutes` });
    const half = h("select", { ariaLabel: `${label}: AM or PM` });
    const two = (n) => String(n).padStart(2, "0");
    const store = () => {
      const base = Number(hour.value);
      const hours = half.hidden ? base : (base % 12) + (half.value === "PM" ? 12 : 0);
      this.save(key, `${two(hours)}:${minute.value}`);
    };
    for (const s of [hour, minute, half]) s.onchange = store;
    const el = h("span", { className: "ctl" }, hour, ":", minute, half);
    return {
      el,
      set: (value) => {
        const [hh, mm] = (value || "00:00").split(":");
        const twelve = twelveHour(this._hass.locale);
        const list = twelve ? [12, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11] : Array.from({ length: 24 }, (_, i) => i);
        setOptions(hour, list.map((n) => [n, twelve ? n : two(n)]), twelve ? Number(hh) % 12 || 12 : Number(hh));
        const minutes = [...new Set([...Array.from({ length: 12 }, (_, i) => two(i * 5)), mm])].sort();
        setOptions(minute, minutes.map((m) => [m, m]), mm);
        half.hidden = !twelve;
        setOptions(half, [["AM", "AM"], ["PM", "PM"]], Number(hh) < 12 ? "AM" : "PM");
      },
    };
  }

  make_night(row) {
    const way = h("select", { id: row.rowId });
    const start = this.timePicker("sleep_start", "Night starts");
    const end = this.timePicker("sleep_end", "Night ends");
    const times = h("span", { className: "ctl" }, "from", start.el, "to", end.el);
    const adaptive = h("select", { ariaLabel: "Which Adaptive Lighting" });
    const on = (id) => [id, this.nameOf(id), [this.areaOf(id), id].filter(Boolean).join(" · ")];
    const follow = async (id) => {
      const { device } = this; // the panel may be another one by the time this is saved
      const run = (this.nightRun[device] = (this.nightRun[device] || 0) + 1);
      if ((await this.save("night_entity", id, device)) && run === this.nightRun[device]) await this.save("night_source", "entity", device);
    };
    const pick = this.picker(
      "Choose a switch",
      () => {
        const sleeps = new Set(this.sleepSwitches());
        return Object.keys(this._hass.states)
          .filter((id) => /^(input_boolean|switch|binary_sensor|schedule)\./.test(id) && !sleeps.has(id))
          .map(on)
          .sort((a, b) => a[1].localeCompare(b[1]));
      },
      follow
    );
    way.onchange = () => {
      this.nightChoice = way.value;
      this.nightRun[this.device] = (this.nightRun[this.device] || 0) + 1;
      if (way.value === "clock") this.save("night_source", "clock");
      else if (way.value === "adaptive") follow(adaptive.value || this.sleepSwitches()[0]);
      this.update();
    };
    adaptive.onchange = () => follow(adaptive.value);
    row.controls.append(way, times, adaptive, pick);
    return (value, v) => {
      const sleeps = this.sleepSwitches();
      const saved = value !== "entity" ? "clock" : sleeps.includes(v.night_entity) ? "adaptive" : "switch";
      if (this.nightChoice === saved) this.nightChoice = null;
      const choice = this.nightChoice || saved;
      const ways = [["clock", "Between set times"]];
      if (sleeps.length) ways.push(["adaptive", "When Adaptive Lighting is in sleep mode"]);
      ways.push(["switch", "When another switch is on"]);
      setOptions(way, ways, choice);
      times.hidden = choice !== "clock";
      adaptive.hidden = choice !== "adaptive" || sleeps.length < 2;
      pick.hidden = choice !== "switch";
      start.set(v.sleep_start);
      end.set(v.sleep_end);
      const short = (id) => {
        const d = this._hass.devices[this._hass.entities[id]?.device_id];
        return (d?.name_by_user || d?.name || this.nameOf(id)).replace(/^Adaptive Lighting:\s*/i, "");
      };
      setOptions(adaptive, sleeps.map((id) => [id, short(id)]), sleeps.includes(v.night_entity) ? v.night_entity : sleeps[0]);
      pick.button.textContent = saved === "switch" && v.night_entity ? this.nameOf(v.night_entity) : "Choose a switch";
      const twelve = twelveHour(this._hass.locale);
      const else_ = `If the panel cannot reach Home Assistant it goes by ${timeText(v.sleep_start, twelve)} to ${timeText(v.sleep_end, twelve)}.`;
      row.item = {
        ...row.item,
        hint: {
          clock: "The same hours every day.",
          adaptive: `Night lasts while sleep mode is on. Adaptive Lighting does not turn it on by itself: you or an automation do. ${else_}`,
          switch: `Night lasts while that switch is on, so one switch can serve every panel. ${else_}`,
        }[choice],
      };
    };
  }

  // ---------- showing ----------
  /* Keep what each setting was last. While a panel restarts its camera or its screen for a change, its
   * settings are away for some seconds; they must not look switched off then. */
  remember() {
    Object.assign((this.known[this.device] ||= {}), valuesOf(this.panels[this.device], this._hass.states));
  }

  /* What the page shows: the last known values, and over them what the user has chosen since. */
  values() {
    const v = { ...this.known[this.device] };
    for (const { device, key, want } of Object.values(this.pending)) if (device === this.device) v[key] = want;
    return v;
  }

  /* What a setting is set to as the page shows it (shownOf), or "unavailable", "unknown", undefined. */
  stateOf(device, key) {
    const id = this.panels?.[device]?.[key];
    const state = this._hass.states[id];
    return state && state.state !== "unavailable" && state.state !== "unknown" ? shownOf(id, state) : state?.state;
  }

  away(device, key) {
    const state = this.stateOf(device, key);
    return state === undefined || state === "unavailable";
  }

  /* Changes the panels have taken, refused, or may have missed while they restarted something. */
  checkPending() {
    for (const [id, p] of Object.entries(this.pending)) {
      if (this.away(p.device, p.key)) {
        p.lost = true;
        clearTimeout(p.again);
        p.again = null;
      } else if (p.sent !== null && this.same(this.stateOf(p.device, p.key), p.sent)) {
        if (p.want === p.sent) this.settle(id, true);
        else this.send(id); // changed again while the panel was still busy with the last one
      } else if (p.lost) {
        p.again ||= setTimeout(() => this.pending[id] === p && this.send(id), SETTLE);
      } else if (this.refusal(p) && this.lastChange(p.device).last_updated !== p.heard) this.fail(id);
    }
  }

  lastChange(device) {
    return this._hass.states[this.panels?.[device]?.settings_change];
  }

  /* Why the panel refused the last change of this setting, if that is what it said last. */
  refusal(p) {
    const last = this.lastChange(p.device);
    return last?.state === "refused" && last.attributes.entity === p.key ? last.attributes.reason || "refused" : "";
  }

  update() {
    const own = this.panels[this.device];
    const v = this.values();
    const gone = this.away(this.device, "screensaver");
    this.offline.textContent = gone
      ? "This panel is not answering right now. It may be restarting its screen. You can go on: it gets your changes when it is back."
      : "";
    const active = this.shadowRoot.activeElement;
    for (const row of this.rows) {
      const { key, only, kind } = row.item;
      row.el.hidden = !!only && !only(v);
      const state = this._hass.states[own[key]];
      // Not under the user's hands: a slider being moved, a name being typed.
      const typing =
        row.typing || (active?.id === row.rowId && active.type === "text" && !this.pending[`${this.device} ${key}`]);
      if (!typing && !row.dragging) row.set(v[key], v, state);
      row.explained = state?.attributes.explanation || row.explained;
      if (row.item.name) row.el.querySelector(".name").textContent = row.item.name(v);
      // A row says itself when it does nothing; one made for each strip or load goes by its key.
      const why = row.item.unused ? row.item.unused(v) || "" : whyUnused(key, v);
      const unknown = v[key] === undefined;
      this.write(row.why, why ? `Not used: ${why}` : unknown ? "Not known until the panel answers." : "", v);
      const locked = !!why && key !== SET_FIRST;
      row.el.classList.toggle("unused", locked || unknown);
      row.el.classList.toggle("unknown", unknown);
      for (const el of row.controls.querySelectorAll("input,select,button")) el.disabled = locked || unknown || !!row.busy;
      const { hint } = row.item;
      const says = (typeof hint === "function" ? hint(v) : hint) || (!row.about && row.explained) || "";
      this.write(row.hint, kind !== "night" && why ? "" : says, v);
      const { about, column } = row.item;
      if (row.about) this.write(row.about, (typeof about === "function" ? about(v) : about) || "", v);
      if (column === "Day Mode") row.el.querySelector(".head").classList.toggle("alone", v.night_mode === "off"); // no other one beside it
    }
    this.drawTree();
  }

  /* `text`, with a link where it names another setting that is on the page now. Left as it is while
   * it says the same: a link can have the focus. */
  write(el, text, v) {
    const parts = partsOf(text).map((part) => {
      if (typeof part === "string") return part;
      const to = this.rows.find(({ item }) => item.key === part[1] && !(item.only && !item.only(v)));
      return to ? part : part[0];
    });
    const now = JSON.stringify(parts);
    if (el.dataset.says === now) return;
    el.dataset.says = now;
    el.replaceChildren(...parts.map((part) => {
      if (typeof part === "string") return part;
      const a = h("a", { href: "#", textContent: part[0] });
      a.onclick = (e) => {
        e.preventDefault(); // Home Assistant would go to another page
        this.goTo(part[1]);
      };
      return a;
    }));
  }

  /* Bring the row of the setting `key` into view, and mark it for a moment. */
  goTo(key) {
    const row = this.rows.find((r) => r.item.key === key && !r.el.hidden);
    if (!row) return;
    row.el.closest("details").open = true;
    row.el.scrollIntoView({ block: "center", behavior: "smooth" });
    row.controls.querySelector("input,select,button")?.focus({ preventScroll: true });
    row.el.classList.add("found");
    setTimeout(() => row.el.classList.remove("found"), 2000);
  }

  same(state, want) {
    if (state === undefined || state === "unavailable") return false;
    if (state === want || (want === "" && state === "unknown")) return true;
    return want !== "" && state !== "" && Number(state) === Number(want);
  }

  say(row, text, bad = false) {
    if (!row) return;
    row.note.textContent = text;
    row.note.classList.toggle("bad", bad);
  }

  /* Say it at each row of this setting: which of them is in sight can change meanwhile. */
  tell(device, key, text, bad, insteadOf) {
    if (device !== this.device) return;
    const shown = /^(sleep_start|sleep_end|night_entity)$/.test(key) ? "night_source" : (PARTS_OF.motion.includes(key) ? DAY.shows : key);
    for (const row of this.rows)
      if (row.item.key === shown && (!insteadOf || row.note.textContent === insteadOf)) this.say(row, text, bad);
  }

  settle(id, ok) {
    const p = this.pending[id];
    const { key, device } = p;
    const why = ok ? "" : this.refusal(p);
    clearTimeout(p.timer);
    clearTimeout(p.again);
    delete this.pending[id];
    if (ok) (this.known[device] ||= {})[key] = p.want;
    if (ok) {
      this.tell(device, key, "Saved");
      setTimeout(() => this.tell(device, key, "", false, "Saved"), 2500); // not what was said since
    } else this.tell(device, key, `The panel did not take this${why ? ` (${why.replaceAll("_", " ")})` : ""}.`, true);
    p.done(ok);
  }

  fail(id) {
    const p = this.pending[id];
    if (p.sent !== null && p.want !== p.sent && !p.lost) return this.send(id); // there is a newer wish
    this.settle(id, false);
    this.update();
  }

  call(id, want) {
    const [domain] = id.split(".");
    const data = { entity_id: id };
    if (domain === "switch") return this._hass.callService("switch", want === "on" ? "turn_on" : "turn_off", data);
    if (domain === "select") return this._hass.callService("select", "select_option", { ...data, option: want });
    return this._hass.callService(domain, "set_value", { ...data, value: domain === "number" ? Number(want) : want });
  }

  /* Give the panel what is wanted now. While it is away nothing is sent: it would be lost. */
  send(id) {
    const p = this.pending[id];
    clearTimeout(p.timer);
    clearTimeout(p.again);
    p.again = null;
    p.lost = this.away(p.device, p.key);
    p.heard = this.lastChange(p.device)?.last_updated;
    p.timer = setTimeout(() => this.late(id, p), SAVE_WAIT);
    if (p.lost) return;
    p.sent = p.want;
    this.call(this.panels[p.device][p.key], p.want).catch(() => this.pending[id] === p && !p.lost && this.fail(id));
  }

  late(id, p) {
    if (this.pending[id] !== p) return;
    if (p.lost && Date.now() - p.since < GONE_WAIT) p.timer = setTimeout(() => this.late(id, p), SAVE_WAIT);
    else this.fail(id);
  }

  /** Set one setting of a panel; resolves to whether the panel took it. The page shows it at once. */
  save(key, want, device = this.device) {
    if (!this.panels[device]) return Promise.resolve(false);
    const id = `${device} ${key}`;
    const before = this.pending[id];
    const known = this.known[device]?.[key] ?? want; // what it is, also while something keeps it off
    if (!before && this.same(this.stateOf(device, key), want) && this.same(known, want)) return Promise.resolve(true);
    this.tell(device, key, "Saving…");
    return new Promise((done) => {
      if (before) {
        // Sent when the panel has answered the last one: two in a row could be answered in turn, and
        // the page would flicker between them.
        before.done(false);
        Object.assign(before, { want, done, since: Date.now() });
      } else {
        this.pending[id] = { key, device, want, done, sent: null, lost: false, since: Date.now() };
        this.send(id);
      }
      this.update();
    });
  }

  // ---------- copying ----------
  /* The box that copies from the panel shown to the others. It is made anew for another panel, but
   * not while it copies, nor for the same panels: it keeps what was picked and what it said last. */
  offerCopy(ids) {
    const about = JSON.stringify([this.device, ids.map((id) => [id, this.deviceName(id)])]);
    if (this.copying || this.copyAbout === about) return;
    this.copyAbout = about;
    this.copyBox.hidden = ids.length < 2;
    const to = this.multi("To", "Choose panels", ids.filter((id) => id !== this.device).map((id) => [id, this.deviceName(id)]), "All panels");
    const what = this.multi("What", "Choose settings", COPIED.filter((s) => s.title !== "Lights").map((s) => [s.title, s.title]), "All settings");
    const out = h("p", { className: "note", role: "status" });
    const bar = h("progress", { max: 1, hidden: true });
    bar.setAttribute("aria-label", "Copying settings");
    const go = h("button", { className: "main", textContent: "Copy" });
    const from = this.device;
    go.onclick = async () => {
      const targets = to.picked();
      const titles = what.picked();
      if (!targets.length || !titles.length) {
        out.textContent = "Choose at least one panel and one section.";
        return;
      }
      const busy = (on) => {
        go.disabled = this.copying = on;
        go.classList.toggle("busy", on);
        out.classList.toggle("busy", on);
        go.textContent = on ? "Copying…" : "Copy";
        bar.hidden = !on;
      };
      busy(true);
      bar.value = 0;
      out.textContent = "Starting…";
      let said = "Copying stopped because something went wrong. Please try again.";
      try {
        said = await this.copy(from, targets, titles, (text, done) => {
          out.textContent = text;
          bar.value = done;
        });
      } finally {
        busy(false);
        out.textContent = said;
        this.offerCopy(Object.keys(this.panels).sort((a, b) => this.deviceName(a).localeCompare(this.deviceName(b))));
        if (!out.isConnected) this.copyBox.lastChild.textContent = said; // another panel is shown by now
      }
    };
    this.copyBox.replaceChildren(
      h("div", { className: "line" }, h("span", { textContent: `Copy settings from ${this.deviceName(from)}` }), to.el, what.el, go),
      h("p", { className: "hint", textContent: "The names and choices of lights are never copied: they belong to each panel." }),
      bar,
      out
    );
    if (!this.closesLists) {
      this.closesLists = true; // a click anywhere else closes an open list
      this.shadowRoot.addEventListener("click", (e) => {
        for (const list of this.shadowRoot.querySelectorAll("details.multi[open]")) if (!e.composedPath().includes(list)) list.open = false;
      });
    }
  }

  /* A list to tick several of `pairs` [[value, name]] in, folded into one button that says what is chosen. */
  multi(label, none, pairs, all) {
    const summary = h("summary", {});
    const boxes = pairs.map(([value, name]) => h("input", { type: "checkbox", value, name }));
    const every = h("input", { type: "checkbox" });
    const picked = () => boxes.filter((b) => b.checked).map((b) => b.value);
    const draw = () => {
      const names = boxes.filter((b) => b.checked).map((b) => b.name);
      every.checked = names.length === boxes.length;
      every.indeterminate = names.length > 0 && !every.checked;
      const said = every.checked ? all : names.length > 2 ? `${names.length} chosen` : names.join(", ") || none;
      summary.textContent = `${label}: ${said}`;
    };
    every.onchange = () => {
      for (const b of boxes) b.checked = every.checked;
      draw();
    };
    for (const b of boxes) b.onchange = draw;
    const list = h(
      "div",
      { className: "list" },
      h("label", { className: "every" }, every, all),
      ...boxes.map((b) => h("label", {}, b, b.name))
    );
    draw();
    return { el: h("details", { className: "multi" }, summary, list), picked };
  }

  /** Copy the settings in the sections `titles` to all `targets` at the same time; resolves to what
   * to say about it. `progress` gets a text and how much is done, 0 to 1. */
  async copy(from, targets, titles, progress) {
    const jobs = targets.map((target) => {
      const total = this.differing(from, target, titles).length;
      return { target, name: this.deviceName(target), total, left: total, missed: [] };
    });
    const tell = () => {
      const sum = (key) => jobs.reduce((n, job) => n + job[key], 0);
      const busy = jobs.filter((job) => !job.over).map((job) => job.name);
      const done = sum("total") - sum("left");
      progress(`${done} of ${sum("total")} settings copied. Working on: ${busy.join(", ")}`, sum("total") ? done / sum("total") : 0);
    };
    tell();
    await Promise.all(jobs.map(async (job) => {
      await this.copyTo(from, job, titles, tell);
      job.over = true;
      tell();
    }));
    const changed = jobs.reduce((n, job) => n + job.total - job.left, 0);
    const missed = jobs.flatMap((job) => job.missed.map((key) => `${job.name}: ${key.replaceAll("_", " ")}`));
    return `${changed} setting${changed === 1 ? "" : "s"} changed.${missed.length ? ` Not taken: ${missed.join(", ")}.` : ""}`;
  }

  /* What of `wanted` the panel does not have yet. */
  differing(from, target, titles) {
    return this.wanted(from, target, titles).all.filter((pair) => !this.away(target, pair[0]) && this.differs(target, pair));
  }

  differs(target, [key, want]) {
    return !this.same(this._hass.states[this.panels[target][key]]?.state, want);
  }

  async copyTo(from, job, titles, tell) {
    const { target } = job;
    // One of the two may be restarting something: its settings cannot be read or set just then.
    const gone = () => this.shared(from, target, titles).filter((k) => this.away(from, k) || this.away(target, k));
    for (const until = Date.now() + SAVE_WAIT; gone().length && Date.now() < until; ) await pause(300);
    job.missed.push(...gone());
    const { all, offs } = this.wanted(from, target, titles);
    // While the panel restarts something its settings are away: what it had before that, it still has.
    const has = new Set();
    const left = () =>
      all.filter((pair) => {
        const [key] = pair;
        if (!this.away(target, key)) has[this.differs(target, pair) ? "delete" : "add"](key);
        return !has.has(key);
      });
    const count = () => {
      job.left = Math.min(left().length, job.total);
      tell();
    };
    job.total = left().length;
    count();
    const topic = this.lastChange(target)?.attributes?.settings_topic;
    if (topic) await this.sendTogether(target, topic, left, offs, count);
    else await this.sendOneByOne(target, left, offs, count);
    count();
    job.missed.push(...left().map(([key]) => key));
  }

  /* All in one message: the panel checks each, and restarts what they need once. `offs`: a switch
   * whose main switch is off shows as off whatever is stored: say off, or it could come on together
   * with the main one. */
  async sendTogether(target, topic, every, offs, count) {
    // Two are looked after by something else on the panel: each goes by itself.
    const left = () => every().filter(([key]) => !ALONE.test(key));
    for (const [key, want] of every().filter(([key]) => ALONE.test(key))) {
      const sent = await this.call(this.panels[target][key], want).then(() => true, () => false);
      if (sent) await this.taken(target, key, want, SAVE_WAIT / 3);
      count();
    }
    for (let round = 0; round < 2; round++) {
      const pairs = [...(round ? [] : offs), ...left()];
      if (!pairs.length) return;
      const said = ([key, want]) => [key, this.panels[target][key].startsWith("switch.") ? want.toUpperCase() : String(want)];
      const payload = JSON.stringify(Object.fromEntries(pairs.map(said)));
      if (!(await this._hass.callService("mqtt", "publish", { topic, payload }).then(() => true, () => false))) return;
      let before = left().length;
      // Until it has all, or it is there and has taken no more for a while.
      for (let until = Date.now() + SAVE_WAIT / 3, end = Date.now() + 2 * SAVE_WAIT; left().length && Date.now() < Math.min(until, end); ) {
        await pause(300);
        if (left().length < before || left().some(([key]) => this.away(target, key))) until = Date.now() + SAVE_WAIT / 3;
        before = left().length;
        count();
      }
    }
  }

  /* For a panel with an older kiosk, which takes one setting at a time. */
  async sendOneByOne(target, left, offs, count) {
    for (const [key] of offs) await this.call(this.panels[target][key], "off").catch(() => {});
    // Twice: some are only taken once another one is set.
    for (let round = 0; round < 2; round++) {
      for (const [key, want] of left()) {
        const sent = await this.call(this.panels[target][key], want).then(() => true, () => false);
        if (sent) await this.taken(target, key, want, round ? SAVE_WAIT : SAVE_WAIT / 3);
        count();
      }
    }
  }

  itemsIn(titles) {
    return COPIED.filter((s) => titles.includes(s.title)).flatMap((s) => s.items);
  }

  /* The settings of these sections that both panels have and that can be copied. */
  shared(from, target, titles) {
    return keysOf(this.itemsIn(titles)).filter(
      (k) => this.panels[from][k] && this.panels[target][k]
    );
  }

  /** What the panel `target` is to have, as [[key, value]] in the order to set it. */
  wanted(from, target, titles) {
    const mine = valuesOf(this.panels[from], this._hass.states);
    const theirs = valuesOf(this.panels[target], this._hass.states);
    const items = this.itemsIn(titles);
    const all = this.shared(from, target, titles)
      .filter((k) => k in mine && k in theirs)
      .sort((a, b) => (b === SET_FIRST) - (a === SET_FIRST))
      // What the source panel does, not what it has in store: a switch that something keeps off there
      // goes as off, or it would turn a camera or a microphone on at a panel where nothing does.
      .map((k) => [k, this.panels[from][k].startsWith("switch.") ? this._hass.states[this.panels[from][k]].state : mine[k]])
      // A first generation panel has no "photos, then the controls": there movement opens them right away.
      .map(([k, want]) => {
        const options = (k === DAY.shows || k === NIGHT.shows) && this._hass.states[this.panels[target][k]]?.attributes?.options;
        return [k, options && !options.includes(want) ? "kiosk" : want];
      });
    // There it opens them over photos too, as this panel's choice did in the end.
    const staged = (k) => (k === DAY.shows || k === NIGHT.shows) && mine[k] === "screensaver_then_kiosk";
    if (all.some(([k, want]) => staged(k) && want === "kiosk"))
      for (const pair of all) if (pair[0] === "motion_ends_screensaver") pair[1] = "on";
    const nested = new Set(items.filter((i) => i.under).map((i) => i.key));
    return { all, offs: all.filter(([k, want]) => nested.has(k) && want === "off") };
  }

  async taken(device, key, want, wait) {
    const until = Date.now() + wait;
    while (Date.now() < until) {
      if (this.same(this._hass.states[this.panels[device][key]]?.state, want)) return true;
      await new Promise((r) => setTimeout(r, 300));
    }
    return false;
  }
}

if (typeof customElements !== "undefined" && !customElements.get("brilliant-kiosk-settings"))
  customElements.define("brilliant-kiosk-settings", BrilliantKioskSettings);
