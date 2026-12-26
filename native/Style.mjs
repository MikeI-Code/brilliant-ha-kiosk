// The panel's colors and shapes: the ready-made themes, a theme of one's own, and every color worked
// out from them. Used by Theme.qml on the panel and by the Appearance page in Home Assistant
// (brilliant-kiosk-appearance.js of the integration, which has a copy of this file), so that its preview cannot differ from the panel.
//
// Settings: UI_THEME, the name of a theme or "custom", and UI_STYLE, the custom one, as
//   "bg #0b1526 #1a2f4f 180; card #16243a; radius 12"
// with only what differs from the default theme. Read while the UI runs.

// bg: a color, or two to four and a direction in degrees as in CSS. accent: what is on. dim: secondary
// text. radius, gap and line (the borders) are in CSS pixels on a screen 360 wide. sky: whether
// the weather sky is drawn behind the clock and on the weather page (UI_STYLE has it as "sky off"), or else bg.
export const THEMES = {
    "default": { bg: "#0e1013", card: "#181b21", border: "#232730", accent: "#f5b54a", text: "#eef0f3", dim: "#a3a9b4",
                 green: "#7bd88f", red: "#ff6b6b", blue: "#5ec2e8", orange: "#ff8a4c", radius: 18, gap: 10, line: 0.5, sky: true },
    black: { bg: "#000000", card: "#0d0d0f", border: "#2c2c31", text: "#ffffff", dim: "#b4b4bb" },
    monochrome: { bg: "#000000", card: "#000000", border: "#ffffff", accent: "#ffffff", text: "#ffffff", dim: "#ffffff",
                  green: "#ffffff", blue: "#ffffff", orange: "#ffffff", sky: false },
    midnight: { bg: "#0a1428 #1b3358 180", card: "#15233d", border: "#27395a", accent: "#ffc46b", text: "#eaf1fb", dim: "#a4b5cf" },
    forest: { bg: "#0d1a14 #1d3a2c 180", card: "#15271e", border: "#264435", accent: "#e9c46a", text: "#edf5ef", dim: "#a5bbae",
              green: "#86dfa0" },
    dusk: { bg: "#1b1430 #4a2745 160", card: "#261c3b", border: "#3d2e56", accent: "#ffad7a", text: "#f6effa", dim: "#bcaecb",
            blue: "#86c5f4" },
    light: { bg: "#e9ecf0", card: "#ffffff", border: "#d3d8e0", accent: "#9a5b00", text: "#1a1d22", dim: "#555c69",
             green: "#1b7a37", red: "#c22f2f", blue: "#0f6a9c", orange: "#b24a12", sky: false },
    almond: { bg: "#ebe5d2", card: "#faf6ea", border: "#d8cfb5", accent: "#8f5300", text: "#2a241a", dim: "#655c49",
              green: "#2e6f33", red: "#b23127", blue: "#1f6484", orange: "#a5480f", sky: false }
};
export const COLORS = ["card", "border", "accent", "text", "dim", "green", "red", "blue", "orange"];
// What a number may be: [least, most, step].
export const NUMBERS = { radius: [0, 30, 1], gap: [4, 20, 1], line: [0, 3, 0.5] };

const BASE = THEMES["default"];
const BG = /^#[0-9a-f]{6}(( #[0-9a-f]{6}){1,3} \d{1,3})?$/;

/** The settings in UI_STYLE's text; what is no setting is left out. */
export function parse(text) {
    const own = {};
    String(text || "").toLowerCase().split(";").forEach(function (part) {
        const m = /^\s*([a-z]+) (.+?)\s*$/.exec(part);
        if (!m) return;
        const key = m[1], value = m[2];
        if (key === "bg") { if (BG.test(value)) own.bg = value; }
        else if (key === "sky") { if (value === "off") own.sky = false; }
        else if (COLORS.indexOf(key) >= 0) { if (/^#[0-9a-f]{6}$/.test(value)) own[key] = value; }
        else if (NUMBERS.hasOwnProperty(key) && /^\d{1,2}(\.\d)?$/.test(value))
            own[key] = Math.max(NUMBERS[key][0], Math.min(NUMBERS[key][1], Number(value)));
    });
    return own;
}

/** And the text for such settings. */
export function write(own) {
    return ["bg"].concat(COLORS, Object.keys(NUMBERS))
        .filter(function (key) { return own[key] !== undefined && own[key] !== ""; })
        .map(function (key) { return key + " " + own[key]; }).concat(own.sky === false ? ["sky off"] : []).join("; ");
}

/** The settings of a theme, complete. */
export function settingsOf(theme, custom) {
    return Object.assign({}, BASE, theme === "custom" ? parse(custom) : THEMES.hasOwnProperty(theme) ? THEMES[theme] : {});
}

function rgb(color) { return [1, 3, 5].map(function (i) { return parseInt(color.substr(i, 2), 16); }); }
/** `share` (0 to 1) of the way from color a to color b. */
export function mix(a, b, share) {
    const to = rgb(b);
    return "#" + rgb(a).map(function (c, i) { return ("0" + Math.round(c + (to[i] - c) * share).toString(16)).slice(-2); }).join("");
}
/** How light a color is, 0 to 1 (WCAG's relative luminance), and the contrast of two, 1 to 21. */
export function luminance(color) {
    const c = rgb(color).map(function (v) { v /= 255; return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
export function contrast(a, b) {
    const x = luminance(a), y = luminance(b);
    return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}

// The gradient's color at a place on a screen of 9 by 16 (x and y from 0 to 1, from the top left).
function colorAt(colors, angle, x, y) {
    const a = angle * Math.PI / 180, sin = Math.sin(a), cos = Math.cos(a), w = 9, h = 16;
    const along = 0.5 + ((x - 0.5) * w * sin - (y - 0.5) * h * cos) / (Math.abs(w * sin) + Math.abs(h * cos));
    const at = Math.max(0, Math.min(1, along)) * (colors.length - 1), i = Math.min(Math.floor(at), colors.length - 1);
    return mix(colors[i], colors[Math.min(i + 1, colors.length - 1)], at - i);
}

// Colors between two others: [from, to, share, what the default theme has there].
const SOFT = {
    cardPressed: ["card", "text", 0.05, "#22262e"], track: ["card", "text", 0.095, "#2a2f38"],
    faint: ["card", "text", 0.3, "#555b66"],
    accentSoft: ["card", "accent", 0.15, "#3a2f1b"], onTint: ["card", "accent", 0.05, "#231e16"],
    blueSoft: ["card", "blue", 0.13, "#1b3038"], redSoft: ["card", "red", 0.15, "#3a1f1f"],
    greenSoft: ["card", "green", 0.15, "#1d3324"], rain: ["card", "blue", 0.35, "#3a5e8a"]
};

// In a theme where what is on has the color of the text, these say it by being lighter than that.
const STRONG = { accentSoft: 0.35, blueSoft: 0.35, onTint: 0.14 };
function alike(a, b) { const y = rgb(b); return rgb(a).every(function (c, i) { return Math.abs(c - y[i]) < 32; }); }
function on(color) { return contrast(color, BASE.bg) >= contrast(color, "#ffffff") ? BASE.bg : "#ffffff"; }
/** The color of a slider's number where its bar, in `fill`, is behind it: the text's unless that would vanish. */
export function inkOn(fill, text) { return alike(fill, text) ? on(fill) : text; }

/** Everything the screens are drawn with: the settings, and
 *   colors, angle  the background's; base: one color for all of it; low: what it is above the tab bar
 *   bar            the tab bar
 *   SOFT's         a pressed card, the track of a slider, a card that is on, ...
 *   rain           the bars of the chance of rain, behind the line of the temperature
 *   onBlue, onRed  text on a field of `blue` or `red`
 *   mark           whether the open tab needs a mark, having the color of the others
 *   over           {text, dim, accent, green, red, blue} for what stands on the weather sky, which is
 *                  dark whatever the theme is */
export function resolve(theme, custom) {
    const s = settingsOf(theme, custom), parts = s.bg.split(" ");
    s.angle = parts.length > 1 ? Number(parts.pop()) : 180;
    s.colors = parts;
    s.base = colorAt(parts, s.angle, 0.5, 0.5);
    s.low = colorAt(parts, s.angle, 0.5, 0.9);
    s.bar = s.low === BASE.bg && s.card === BASE.card ? "#121418" : mix(s.low, s.card, 0.4);
    for (const key in SOFT) {
        const from = SOFT[key][0], to = SOFT[key][1];
        s[key] = s[from] === BASE[from] && s[to] === BASE[to] ? SOFT[key][3]
               : mix(s[from], s[to], STRONG[key] && alike(s[to], s.text) ? STRONG[key] : SOFT[key][2]);
    }
    s.mark = alike(s.accent, s.dim);
    s.onBlue = on(s.blue);
    s.onRed = s.red === BASE.red ? "#ffffff" : on(s.red);
    s.over = {};
    ["text", "dim", "accent", "green", "red", "blue"].forEach(function (key) {
        s.over[key] = luminance(s[key]) > 0.25 ? s[key] : BASE[key];
    });
    return s;
}

// ---------- the weather sky behind the clock ----------
// Palettes adapted from alexsto1an/ha-ani-weather-card (MIT).
// Condition group -> [top, bottom] per phase. Kept dark enough for the text on it (AA).
const SKY = {
    clear:  { day: ["#164a7d", "#2a6aa3"], dawn: ["#3a3f73", "#b0645a"], dusk: ["#2b2f63", "#a3504a"], night: ["#060b1f", "#14204a"] },
    cloud:  { day: ["#344859", "#4f6577"], dawn: ["#3c3f58", "#7d6366"], dusk: ["#33364f", "#6e5257"], night: ["#0d1119", "#232b38"] },
    rain:   { day: ["#2a3a4a", "#465a6c"], dawn: ["#2b2f43", "#5a4f58"], dusk: ["#262a3d", "#4f4450"], night: ["#0a0e14", "#1b2430"] },
    storm:  { day: ["#1e2432", "#3a4152"], dawn: ["#1f2030", "#46394a"], dusk: ["#1b1c2b", "#3f3242"], night: ["#07080d", "#161a26"] },
    snow:   { day: ["#3e5266", "#5c7387"], dawn: ["#4a4d66", "#8a7a86"], dusk: ["#40435c", "#7a6a78"], night: ["#141a26", "#2c3646"] },
    fog:    { day: ["#47515c", "#5f6a75"], dawn: ["#4e4e5c", "#867a7c"], dusk: ["#46465a", "#786a70"], night: ["#15181d", "#2b3038"] }
};
function skyGroup(c) {
    if (c === "sunny" || c === "clear-night") return "clear";
    if (c === "rainy" || c === "pouring") return "rain";
    if (c === "lightning" || c === "lightning-rainy" || c === "exceptional") return "storm";
    if (c === "snowy" || c === "snowy-rainy" || c === "hail") return "snow";
    if (c === "fog") return "fog";
    return "cloud";                   // cloudy, partlycloudy, windy, unknown
}
/** Sun phase from the state of sun.sun: night below -6°, dawn/dusk within ±6°, else day. */
export function skyPhase(sun) {
    if (!sun || !sun.attributes) return "day";
    const e = sun.attributes.elevation;
    if (e === undefined) return sun.state === "below_horizon" ? "night" : "day";
    if (e < -6) return "night";
    if (e < 6) return sun.attributes.rising ? "dawn" : "dusk";
    return "day";
}
export function skyColors(condition, phase) {
    return SKY[skyGroup(condition)][phase === "day" && condition === "clear-night" ? "night" : phase];
}
