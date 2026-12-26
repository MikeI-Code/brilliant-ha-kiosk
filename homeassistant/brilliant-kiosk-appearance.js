/* Brilliant kiosk: the look of a panel. Its Home screen as it would be drawn on one side, the theme and
 * its settings, the text size and the tab names on the other.
 *
 * A change shows in the preview at once and nowhere else: "Save to…" sends it to the panels ticked there,
 * by the entities they publish. brilliant-kiosk-manager.js shows this on the address of a panel with
 * /appearance behind it, and its head says how these files are installed.
 */
const V = new URL(import.meta.url).search;
const { CSS, adopt, colorField, h, icon, notHex, panelName, setOptions } = await import("./brilliant-kiosk-settings.js" + V);
const { APPEARANCE, shownOf } = await import("./brilliant-kiosk-rules.js" + V);
const { NUMBERS, contrast, parse, settingsOf, write } = await import("./Style.mjs" + V);
await import("./brilliant-kiosk-preview.js" + V);

const SAVE_WAIT = 30000; // ms a panel gets to take a change
const KEYS = APPEARANCE.items.map((i) => i.key); // the custom theme first: it is there when its theme is chosen
const item = (key) => APPEARANCE.items.find((i) => i.key === key);
const drafts = {}; // {device id: {key: what was chosen and is not saved}}: also for when one comes back to the page
if (typeof window !== "undefined")
  window.addEventListener("beforeunload", (e) => Object.values(drafts).some((d) => Object.keys(d).length) && e.preventDefault());
const EMPTY = { theme: "default", custom_theme: "", text_scale: "1.0", tab_labels: "auto" };

const ROWS = [
  ["bg", "Background", "One color, or two to four for a gradient."],
  ["sky", "Weather Sky", "Behind the clock and on the weather page, in colors that follow the weather and the time of day. Off: the background shows there."],
  ["card", "Cards", "The tiles. Sliders, buttons and tiles that are on get shades of it."],
  ["accent", "Accent", "What is on or chosen: lights, the open tab, the level of a slider."],
  ["text", "Text", ""],
  ["dim", "Secondary Text", "Section names, states and icons of what is off."],
  ["border", "Borders", ""],
  ["line", "Border Width", ""],
  ["radius", "Rounded Corners", ""],
  ["gap", "Space Between Tiles", ""],
];
const STATUS = [
  ["green", "Green", "Locked and disarmed."],
  ["red", "Red", "Alarms, errors, and buttons that ask for a second tap."],
  ["blue", "Blue", "Scenes, music and cooling."],
  ["orange", "Orange", "Heating."],
];

export const PALETTE =
  "M17.5,12A1.5,1.5 0 0,1 16,10.5A1.5,1.5 0 0,1 17.5,9A1.5,1.5 0 0,1 19,10.5A1.5,1.5 0 0,1 17.5,12M14.5,8A1.5,1.5 0 0,1 13,6.5A1.5,1.5 0 0,1 14.5,5A1.5,1.5 0 0,1 16,6.5A1.5,1.5 0 0,1 14.5,8M9.5,8A1.5,1.5 0 0,1 8,6.5A1.5,1.5 0 0,1 9.5,5A1.5,1.5 0 0,1 11,6.5A1.5,1.5 0 0,1 9.5,8M6.5,12A1.5,1.5 0 0,1 5,10.5A1.5,1.5 0 0,1 6.5,9A1.5,1.5 0 0,1 8,10.5A1.5,1.5 0 0,1 6.5,12M12,3A9,9 0 0,0 3,12A9,9 0 0,0 12,21A1.5,1.5 0 0,0 13.5,19.5C13.5,19.11 13.35,18.76 13.11,18.5C12.88,18.23 12.73,17.88 12.73,17.5A1.5,1.5 0 0,1 14.23,16H16A5,5 0 0,0 21,11C21,6.58 16.97,3 12,3Z";
const LETTERS = "M2,4V7H7V19H10V7H15V4H2M21,9H12V12H15V19H18V12H21V9Z";

const LOOK = `
:host{height:auto;overflow:visible;container-type:inline-size}
main{max-width:1080px;padding:0 16px 40px;display:grid;grid-template-columns:auto minmax(0,1fr);gap:8px 32px;align-items:start}
.preview{position:sticky;top:72px}
.bezel{width:360px;height:640px;padding:12px;border-radius:14px;background:#070708;box-shadow:0 0 0 1px rgba(255,255,255,.12),0 6px 18px rgba(0,0,0,.4)}
.preview .hint{max-width:384px;margin:10px 0 0}.preview .why{max-width:384px;margin:6px 0 0}
.card{background:var(--ha-card-background,var(--card-background-color));margin:0 0 12px;padding:4px 16px;
 border:1px solid var(--divider-color);border-radius:12px}
h2{font-size:18px;font-weight:400;margin:0;padding:14px 0}h2 svg{margin:0 10px 0 0;vertical-align:-4px;color:var(--secondary-text-color)}
.fields details{margin:8px 0 12px}.fields summary{font-size:15px;padding:12px 0}.fields summary~.row:nth-child(2)::before{display:none}
.text{flex-basis:180px}
.small{padding:5px 10px;font-size:13px}
.fields{margin:0;padding:0;border:0;min-width:0}
.fields:disabled .ctl button{display:none}.fields:disabled .colors:has(>select[hidden]){display:none}.fields:disabled input{cursor:default}.fields:disabled input[type=text]{opacity:.75}.fields:disabled input.switch{opacity:.45}
.blank input[type=text],.blank .val{opacity:.55}
.save{position:sticky;bottom:0;z-index:2;display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:12px 0;
 background:var(--primary-background-color)}
.save .note{flex:1 1 200px}
.pop{position:absolute;bottom:calc(100% - 4px);left:0;z-index:3;width:min(340px,100%);max-height:min(70vh,560px);overflow:auto;box-sizing:border-box;
 padding:6px;border:1px solid var(--divider-color);border-radius:12px;background:var(--card-background-color,#1c1c1c);box-shadow:0 6px 20px rgba(0,0,0,.5)}
.pop label{display:flex;gap:10px;align-items:center;padding:7px 8px;border-radius:6px;cursor:pointer}
.pop label:hover{background:var(--secondary-background-color)}.pop label input{flex:none;margin:0}
.pop .every{border-bottom:1px solid var(--divider-color);border-radius:6px 6px 0 0;margin-bottom:4px}
.pop .off{cursor:default;color:var(--secondary-text-color)}.pop .off:hover{background:none}.pop small{display:block}
.pop .end{display:flex;gap:10px;align-items:center;padding:10px 8px 6px}.pop .end .hint{flex:1}
button:disabled{opacity:.5}
.callout{display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;padding:14px 16px;margin:4px 0 0;border-radius:12px;
 border:1px solid var(--divider-color);border-left:4px solid var(--primary-color);background:var(--ha-card-background,var(--card-background-color))}
.callout div{flex:1 1 220px}.callout strong{display:block;font-weight:500;font-size:15px}
.callout a{color:var(--primary-color);text-decoration:none;white-space:nowrap}.callout a:hover{text-decoration:underline}
@container (max-width:860px){main{grid-template-columns:minmax(0,1fr)}.preview{position:static;justify-self:center}}
@container (max-width:430px){.bezel{padding:6px;margin:0 -12px}}`;

/** What makes a theme hard to read, in a sentence each. `s`: Style.mjs's resolve. `sky`: whether the
 * clock stands on the weather sky, which has colors of its own, and not on the background. */
export function hardToRead(s, sky = s.sky) {
  const least = (color, ...on) => Math.min(...on.map((c) => contrast(color, c)));
  return [
    least(s.text, s.card) < 4.5 && "The text is hard to read on the tiles.",
    least(s.dim, s.card) < 3 && "The secondary text is hard to read on the tiles.",
    least(s.dim, ...s.colors) < 3 && "Section names are hard to read on the background.",
    !sky && least(s.text, ...s.colors) < 3 && "The clock and the weather are hard to read on the background.",
    least(s.accent, s.card, s.accentSoft) < 2.5 && "What is on hardly stands out from the tiles.",
  ].filter(Boolean);
}

const listed = (names) => (names.length > 3 ? `${names.length} panels` : names.join(", ").replace(/, ([^,]*)$/, " and $1"));

const Base = typeof HTMLElement === "undefined" ? class {} : HTMLElement;

export class BrilliantKioskAppearance extends Base {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.known = {}; // {device id: {key: the last value it had}}, for while a panel is away
    this.about = {}; // {device id: what it said of itself}, for then too
    this.saving = {}; // {device id: true while a save is on its way, to it or from its page}
    this.notes = {}; // {device id: [what to say about its settings, whether that is bad]}
  }

  connectedCallback() {
    adopt(this, ["hass"]);
  }

  set hass(hass) {
    const before = this._hass;
    this._hass = hass;
    if (!this.device || !this.isConnected) return; // show() draws all of it
    this.preview.update(hass);
    const own = this.panels[this.device] || {};
    if (KEYS.some((key) => own[key] && before.states[own[key]] !== hass.states[own[key]])) this.draw();
  }

  /** Which entity is which setting ({device id: {key: entity id}}), as the page around this one knows.
   * It calls show() when that changed. */
  feed(panels) {
    this.panels = panels;
  }

  /** Show this panel. `links`: {settings: the address of its screensaver settings, go(path)}. */
  async show(device, links = this.links) {
    this.links = links;
    if (!this.preview) this.build();
    if (this.device !== device) this.closePop();
    this.device = device;
    this.name = panelName(this._hass, device);
    this.saver.href = links.settings;
    const run = (this.run = {});
    const own = this.panels[device];
    // Home Assistant forgets what an entity said while its panel is away.
    const said = this._hass.states[own.panel_generation];
    if (said && said.state !== "unavailable") this.about[device] = said.attributes;
    this.draw();
    const about = this.about[device] || {};
    let config = null;
    let without = this.about[device] ? `${this.name} shows no dashboard of Home Assistant` : `${this.name} is not answering`;
    try {
      if (about.dashboard) config = await this._hass.callWS({ type: "lovelace/config", url_path: about.dashboard });
    } catch {
      without = `${this.name}'s dashboard could not be read`;
    }
    if (this.run !== run) return; // another panel meanwhile
    const on = (key) => this._hass.states[own[key]]?.state === "on";
    // One panel tells Home Assistant of the alarm and the locks for all that show them.
    const secure = !!own.security_controls && about.security !== "off";
    const may = (name) => !about.security_devices || about.security_devices.includes(name.toLowerCase());
    const alarm = secure && may("alarm") ? Object.values(this.panels).map((p) => p.ring_alarm).find(Boolean) : "";
    const locks = secure ? this.locks().filter(([, name]) => may(name)) : [];
    this.preview.show(
      {
        config,
        without,
        wired: about.load_entities || Object.keys(own).filter((k) => /^load(_\d+)?$/.test(k)).map((k) => own[k]),
        tabs: [
          ...((alarm || locks.length) && about.security_tab !== "off" && !on("security_hide_tab") ? [{ title: "Security", icon: "shield-home" }] : []),
          ...(on("kiosk_capture") && !on("capture_hide_tab") ? [{ title: "Capture", icon: "microphone" }] : []),
        ],
        alarm,
        locks,
      },
      this._hass
    );
  }

  locks() {
    const all = Object.values(this.panels).flatMap((p) => Object.keys(p).filter((k) => /^lock_/.test(k)).map((k) => p[k]));
    const name = (id) => (this._hass.entities?.[id]?.name || id.split(".")[1]).replace(/ lock$/i, "");
    return [...new Set(all)].map((id) => [id, name(id)]);
  }

  // ---------- values ----------
  /* The state of a setting; undefined while the panel is away. An empty text is "unknown" after a
   * restart of Home Assistant. */
  said(device, key) {
    const id = this.panels[device]?.[key];
    const state = this._hass.states[id];
    return state && state.state !== "unavailable" ? shownOf(id, state) : undefined;
  }

  /* What the panel has. A custom theme always in the same words, whoever wrote it. */
  saved(key) {
    const said = this.said(this.device, key);
    const known = (this.known[this.device] ||= {});
    if (said !== undefined && (said !== "unknown" || key === "custom_theme")) known[key] = key === "custom_theme" ? write(parse(said)) : said;
    return known[key] ?? EMPTY[key];
  }

  get draft() {
    return (drafts[this.device] ||= {});
  }

  has(key) {
    return !!this.panels[this.device][key];
  }

  /* Whether what the panel has is known: not on a first visit while it is away. */
  get answered() {
    return KEYS.every((key) => !this.has(key) || (this.saved(key), key in this.known[this.device]));
  }

  value(key) {
    return this.draft[key] ?? this.saved(key);
  }

  choose(key, value) {
    if (value === this.saved(key)) delete this.draft[key];
    else this.draft[key] = value;
    this.tell("");
    this.draw();
  }

  get changed() {
    return KEYS.filter((key) => this.has(key) && key in this.draft && this.draft[key] !== this.saved(key));
  }

  /* One setting of the custom theme; undefined: as in Default. */
  setStyle(key, value) {
    const own = parse(this.value("custom_theme"));
    if (value === undefined) delete own[key];
    else own[key] = value;
    this.choose("custom_theme", write(own));
  }

  // ---------- the page ----------
  build() {
    this.preview = document.createElement("brilliant-kiosk-preview");
    this.unread = h("p", { className: "why", role: "status" });
    this.under = h("p", { className: "hint" });
    this.theme = h("select", { id: "theme" });
    this.theme.onchange = () => this.choose("theme", this.theme.value);
    this.copy = h("button", { className: "small", textContent: "Copy to Custom" });
    this.copy.onclick = () => {
      const from = item("theme").options[this.value("theme")];
      const had = this.value("custom_theme");
      this.choose("custom_theme", write(settingsOf(this.value("theme"))));
      this.choose("theme", "custom");
      this.theme.focus(); // the button is gone
      this.tell(`${from} was copied to Custom${had ? ", in place of what Custom had" : ""}. Nothing is saved yet.`);
    };
    this.told = h("span", { className: "hint" });
    this.themeRow = this.row("theme", "Theme", this.told, this.theme, this.copy);
    this.rows = {};
    this.fields = h("fieldset", { className: "fields" }, ...ROWS.map((r) => this.setting(...r)),
      h("details", { className: "status-colors" }, h("summary", { textContent: "Status Colors" }), ...STATUS.map((r) => this.setting(...r))));
    this.scale = this.choice("text_scale");
    this.labels = this.choice("tab_labels");
    this.go = h("button", { className: "main", ariaHasPopup: "dialog" });
    this.go.onclick = () => (this.pop.hidden ? this.openPop() : this.closePop());
    this.buildPop();
    this.undo = h("button", { textContent: "Discard Changes" });
    this.undo.onclick = () => {
      drafts[this.device] = {};
      this.tell("");
      this.draw();
    };
    this.note = h("span", { className: "note", role: "status" });
    this.saver = h("a", { textContent: "Screensaver Settings →" });
    this.saver.onclick = (e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return; // a new tab or window: the browser's
      e.preventDefault();
      this.links.go(this.links.settings);
    };
    this.shadowRoot.append(
      h("style", { textContent: CSS + LOOK }),
      h("main", {},
        h("div", { className: "preview" }, h("div", { className: "bezel" }, this.preview), this.unread, this.under),
        h("div", {},
          this.section("Themes/Colors", PALETTE, this.themeRow, this.fields),
          this.section("Text", LETTERS, this.scale.row, this.labels.row),
          h("div", { className: "save" }, this.go, this.undo, this.note, this.pop),
          h("div", { className: "callout" },
            h("div", {}, h("strong", { textContent: "Screensaver" }),
              h("span", { className: "hint", textContent: "The screensaver has a look of its own: photos, a color or a gradient, with the clock and weather." })),
            this.saver)))
    );
  }

  section(title, picture, ...rows) {
    return h("div", { className: "card" }, h("h2", {}, icon(picture), title), ...rows);
  }

  row(id, name, hint, ...controls) {
    return h("div", { className: "row" },
      h("div", { className: "text" }, h("label", { className: "name", htmlFor: id, textContent: name }), hint),
      h("div", { className: "ctl" }, ...controls));
  }

  choice(key) {
    const { label, options } = item(key);
    const select = h("select", { id: key });
    select.onchange = () => this.choose(key, select.value);
    const hint = h("span", { className: "hint", textContent: key === "tab_labels" ? "The names under the icons of the tab bar. Automatic: hidden from Large (125 %) up." : "" });
    return { row: this.row(key, label, hint, select), set: (value, still) => {
        setOptions(select, Object.entries(options).filter(([o]) => this.offers(key, o)), value);
        select.disabled = still;
      } };
  }

  /* Whether this panel takes the choice: one with older software may have fewer. */
  offers(key, option) {
    const all = this._hass.states[this.panels[this.device][key]]?.attributes.options;
    return !all || all.includes(option);
  }

  /* A setting of a theme: its value, and in Custom a way to leave it as Default has it. */
  setting(key, name, about) {
    const id = `style-${key}`;
    const clear = h("button", { className: "small", textContent: "Clear", title: `Leave ${name} as in Default`, ariaLabel: `Clear ${name}` });
    clear.onclick = () => {
      this.setStyle(key, undefined);
      el.querySelector("input").focus(); // the button is gone
    };
    let set;
    let parts;
    let busy = false;
    if (key === "sky") {
      const box = h("input", { type: "checkbox", className: "switch", id });
      box.onchange = () => this.setStyle(key, box.checked ? undefined : false); // on is as in Default
      parts = [box];
      set = (value) => (box.checked = value);
    } else if (NUMBERS[key]) {
      const [min, max, step] = NUMBERS[key];
      const range = h("input", { type: "range", id, min, max, step });
      const val = h("span", { className: "val" });
      range.oninput = () => this.setStyle(key, Number(range.value));
      parts = [range, val];
      set = (value) => {
        range.value = value;
        val.textContent = String(value);
      };
    } else {
      const field = colorField({
        id, name, single: key !== "bg",
        typing: (on) => (busy = on),
        shown: (text) => busy && this.setStyle(key, text),
        done: (text) => this.setStyle(key, text),
        wrong: (typed) => this.tell(notHex(typed), true),
      });
      parts = field.parts;
      set = (value) => busy || field.set(value);
    }
    const hint = h("span", { className: "hint" });
    const el = this.row(id, name, hint, ...parts, clear);
    this.rows[key] = (value, own, mine) => {
      set(value);
      const blank = mine && !own && key !== "sky";
      clear.hidden = !mine || !own || key === "sky";
      el.classList.toggle("blank", blank);
      hint.textContent = [key === "sky" && !this.skies ? "Switched off in this panel's settings file (WEATHER_FX)." : about, blank && "Not set: as in Default."].filter(Boolean).join(" ");
    };
    return el;
  }

  /* Say it about the panel: seen until something is changed there, also after a look elsewhere. */
  tell(text, bad = false, device = this.device) {
    this.notes[device] = [text, bad];
    if (device === this.device) this.drawNote();
  }

  drawNote() {
    const [text, bad] = this.answered ? this.notes[this.device] || ["", false] : [`${this.name} is not answering: what it has set is not known.`, true];
    if (this.note.textContent !== text) this.note.textContent = text;
    this.note.classList.toggle("bad", bad);
  }

  draw() {
    const busy = !!this.saving[this.device];
    // What the panel has by now, by a late answer or from elsewhere, is no change any more.
    if (!busy && this.answered) for (const key of Object.keys(this.draft)) if (this.has(key) && this.draft[key] === this.saved(key)) delete this.draft[key];
    const still = busy || !this.answered;
    const [theme, custom] = [this.value("theme"), this.value("custom_theme")];
    const has = this.has("theme") && this.has("custom_theme");
    const mine = theme === "custom";
    this.fields.hidden = !has;
    this.theme.hidden = !has;
    this.copy.hidden = !has || mine;
    setOptions(this.theme, Object.entries(item("theme").options).filter(([o]) => this.offers("theme", o)), theme);
    this.told.textContent = !has
      ? "The software on this panel is too old for themes."
      : !mine
        ? "The settings of this theme can't be changed. Copy them to Custom to start from them."
        : custom
          ? "Your own theme. Change anything below."
          : "Custom is blank. Set what you want to be different from Default, or choose another theme and copy it here.";
    this.fields.disabled = !mine || still;
    this.theme.disabled = this.copy.disabled = still;
    this.drawNote();
    this.skies = this.about[this.device]?.weather_sky !== "off"; // WEATHER_FX in the panel's settings file
    const all = settingsOf(theme, custom);
    const own = parse(custom);
    for (const [key, set] of Object.entries(this.rows)) set(all[key], own[key] !== undefined, mine);
    for (const [key, choice] of [["text_scale", this.scale], ["tab_labels", this.labels]]) {
      choice.row.hidden = !this.has(key);
      choice.set(this.value(key), still);
    }
    const look = this.preview.look({ sky: this.skies, theme, custom, scale: Number(this.value("text_scale")) || 1, labels: this.value("tab_labels") });
    this.unread.textContent = mine ? hardToRead(look, this.skies && look.sky).join(" ") : "";
    const changes = this.changed.length;
    this.under.textContent = changes ? `A preview. ${this.name} keeps its look until you save.` : this.answered ? `This is how ${this.name}'s Home looks now.` : "";
    this.go.textContent = busy ? "Saving…" : "Save to…";
    this.go.disabled = still; // without a change too: another panel may get the look of this one
    this.undo.disabled = !changes || still;
    if (still) this.closePop();
    else if (!this.pop.hidden) this.drawPop();
  }

  // ---------- saving ----------
  /* What a save would send to a panel: [[key, value]]. Its own changes to the one shown; to another
   * whatever differs there, and the custom theme only when that is what it is to show. */
  wanted(device) {
    if (device === this.device) return this.changed.map((key) => [key, this.draft[key]]);
    return KEYS.filter((key) => this.has(key) && this.panels[device][key] && (key !== "custom_theme" || this.value("theme") === "custom"))
      .map((key) => [key, this.value(key)])
      .filter(([key, value]) => !this.took(device, key, value));
  }

  took(device, key, value) {
    const said = this.said(device, key);
    return said !== undefined && (key === "custom_theme" ? write(parse(said)) : said) === value;
  }

  /* Why this look cannot be saved to a panel, or "". */
  whyNot(device) {
    if (device === this.device) return "";
    const own = this.panels[device];
    if (this.saving[device]) return "Being saved to";
    if (!own.theme || !own.custom_theme) return "Its software is too old for themes";
    if (KEYS.some((key) => own[key] && this.said(device, key) === undefined)) return "Not answering";
    const takes = ([key, value]) => {
      const { options, pattern } = this._hass.states[own[key]].attributes;
      return options ? options.includes(value) : !pattern || new RegExp(`^(?:${pattern})$`).test(value);
    };
    return this.wanted(device).every(takes) ? "" : "Its software is too old for this look";
  }

  buildPop() {
    this.every = h("input", { type: "checkbox" });
    this.every.onchange = () => {
      for (const [, box] of this.boxes) if (!box.disabled) box.checked = this.every.checked;
      this.drawPop();
    };
    this.boxes = [];
    this.list = h("div", {});
    this.kept = h("span", { className: "hint" });
    this.confirm = h("button", { className: "main", textContent: "Save" });
    this.confirm.onclick = () => {
      const to = this.boxes.filter(([, box]) => box.checked).map(([device]) => device);
      this.closePop();
      this.save(to);
    };
    this.pop = h("div", { className: "pop", role: "dialog", ariaLabel: "Save to panels", hidden: true },
      h("label", { className: "every" }, this.every, "All panels"), this.list,
      h("div", { className: "end" }, this.kept, this.confirm));
    this.elsewhere = (e) => {
      const at = e.composedPath();
      if (!at.includes(this.pop) && !at.includes(this.go)) this.closePop();
    };
    this.pop.onkeydown = this.go.onkeydown = (e) => {
      if (e.key !== "Escape" || this.pop.hidden) return;
      e.stopPropagation();
      this.closePop();
      this.go.focus();
    };
  }

  openPop() {
    const name = (device) => panelName(this._hass, device);
    const others = Object.keys(this.panels).filter((d) => d !== this.device).sort((a, b) => name(a).localeCompare(name(b)));
    this.boxes = [this.device, ...others].map((device) => {
      const box = h("input", { type: "checkbox", value: device, checked: device === this.device });
      box.onchange = () => this.drawPop();
      const why = h("small", {});
      return [device, box, why, h("label", {}, box, h("span", {}, name(device), why))];
    });
    this.list.replaceChildren(...this.boxes.map(([, , , row]) => row));
    this.pop.hidden = false;
    this.go.ariaExpanded = "true";
    this.drawPop();
    window.addEventListener("click", this.elsewhere);
    this.boxes[0][1].focus();
  }

  closePop() {
    if (this.pop.hidden) return;
    this.pop.hidden = true;
    this.go.ariaExpanded = "false";
    window.removeEventListener("click", this.elsewhere);
  }

  disconnectedCallback() {
    if (this.pop) this.closePop();
  }

  drawPop() {
    for (const [device, box, why, row] of this.boxes) {
      why.textContent = this.whyNot(device);
      box.disabled = !!why.textContent;
      if (box.disabled) box.checked = false;
      row.classList.toggle("off", box.disabled);
    }
    const can = this.boxes.filter(([, box]) => !box.disabled);
    const chosen = can.filter(([, box]) => box.checked);
    this.every.checked = chosen.length === can.length;
    this.every.indeterminate = chosen.length > 0 && !this.every.checked;
    this.confirm.disabled = !chosen.length;
    this.kept.textContent = `Saves Themes/Colors and Text.${
      this.value("theme") === "custom" && chosen.some(([device]) => device !== this.device) ? " Replaces the Custom theme of the other panels." : ""}`;
  }

  async save(devices) {
    const page = this.device;
    if (this.saving[page]) return;
    const jobs = devices.map((device) => [device, this.wanted(device)]).filter(([, wanted]) => wanted.length);
    if (!jobs.length) {
      this.tell(`Nothing to save: ${listed(devices.map((d) => panelName(this._hass, d)))} already ${devices.length > 1 ? "have" : "has"} this look.`);
      return;
    }
    for (const [device] of [[page], ...jobs]) this.saving[device] = true;
    this.tell("");
    this.draw();
    const missed = await Promise.all(jobs.map(([device, wanted]) => this.saveOne(device, wanted)));
    for (const [device] of [[page], ...jobs]) delete this.saving[device];
    const name = ([device]) => panelName(this._hass, device);
    const done = jobs.filter((_, i) => !missed[i].length).map(name);
    const failed = jobs.map((job, i) => missed[i].length && `${name(job)} (${missed[i].join(", ")})`).filter(Boolean);
    this.tell([
      done.length && `Saved to ${listed(done)}. It shows within a few seconds.`,
      failed.length && `Not saved to ${failed.join(", ")}: the panel did not take it.`,
    ].filter(Boolean).join(" "), !!failed.length, page);
    this.draw();
  }

  /* Send a panel its new settings; resolves to the names of those it did not take. */
  async saveOne(device, wanted) {
    const sent = await Promise.all(wanted.map(([key, value]) => this.send(this.panels[device][key], value)));
    const open = () => wanted.filter(([key, value], i) => sent[i] && !this.took(device, key, value));
    for (const until = Date.now() + SAVE_WAIT; open().length && Date.now() < until; ) await new Promise((r) => setTimeout(r, 250));
    const draft = drafts[device] || {};
    for (const [key, value] of wanted) if (this.took(device, key, value) && draft[key] === value) delete draft[key];
    return wanted.filter(([key, value]) => !this.took(device, key, value)).map(([key]) => item(key).label || "Custom theme");
  }

  send(id, value) {
    const [domain] = id.split(".");
    const call = domain === "select" ? ["select", "select_option", { option: value }] : ["text", "set_value", { value }];
    return this._hass.callService(call[0], call[1], { entity_id: id, ...call[2] }).then(() => true, () => false);
  }
}

if (typeof customElements !== "undefined" && !customElements.get("brilliant-kiosk-appearance"))
  customElements.define("brilliant-kiosk-appearance", BrilliantKioskAppearance);
