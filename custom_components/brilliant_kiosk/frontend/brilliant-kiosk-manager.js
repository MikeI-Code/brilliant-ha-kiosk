/* Brilliant Panels: every panel of the house on one page of Home Assistant's sidebar.
 *
 * The first page draws each panel in the shape of the switch on the wall: its screen with what it is
 * doing, buttons for the lights wired to it and a picture from its camera, and beside the screen its
 * touch sliders, which work here as they do on the wall. Brilliant's screenless switches are drawn
 * too. "Settings" under a panel opens its own page, with the same drawing and all its settings
 * (brilliant-kiosk-settings.js). "Appearance" opens its colors and shapes beside a preview of its Home
 * screen (brilliant-kiosk-appearance.js), "Layout" the Home Assistant dashboard the panel shows.
 *
 * The integration puts it in the sidebar (../sidebar.py) and gives this file an address that ends in
 * "?v=" and the version of all the files: they fetch each other with the same one, because browsers
 * keep them for a month.
 */
const V = new URL(import.meta.url).search;
const { adopt, entityName, h, lastPanels, panelName } = await import("./brilliant-kiosk-settings.js" + V);
const { panelsOf } = await import("./brilliant-kiosk-rules.js" + V);
const { PALETTE } = await import("./brilliant-kiosk-appearance.js" + V);

const PICTURE_SECS = 60; // a camera picture on this page is asked for again after this
const HOLD = 3000; // ms a strip shows what was asked of it at least, whatever the light says on the way there
const LIMIT = 20000; // and at most, while Home Assistant has not heard from the light that it is so
const NEAR = 3; // per cent a light may report beside what was asked of it
const SAVER = "#screensaver"; // behind the address of a panel's page: opened at these settings
const DRAG = 5; // px a pointer moves on a strip before it dims instead of switching

const COLORS_KEY = "brilliant-kiosk-colors"; // {device id: colour}, kept with the Home Assistant user
/** The colours Brilliant's faceplates come in: [name, the plate]. */
export const COLORS = {
  white: ["White", "#f4f4f3"],
  ivory: ["Ivory", "#e7d5a9"],
  light_almond: ["Light Almond", "#ebe5d2"],
  silver: ["Silver", "#c9c9cb"],
  gray: ["Gray", "#a6a6a6"],
  black: ["Black", "#3d3d41"],
};
const SWITCH_COLORS = ["white", "light_almond", "gray", "black"]; // and those of the screenless switches

const PENCIL =
  "M20.71,7.04C21.1,6.65 21.1,6 20.71,5.63L18.37,3.29C18,2.9 17.35,2.9 16.96,3.29L15.12,5.12L18.87,8.87M3,17.25V21H6.75L17.81,9.93L14.06,6.18L3,17.25Z";
const GEAR =
  "M12,15.5A3.5,3.5 0 0,1 8.5,12A3.5,3.5 0 0,1 12,8.5A3.5,3.5 0 0,1 15.5,12A3.5,3.5 0 0,1 12,15.5M19.43,12.97C19.47,12.65 19.5,12.33 19.5,12C19.5,11.67 19.47,11.34 19.43,11L21.54,9.37C21.73,9.22 21.78,8.95 21.66,8.73L19.66,5.27C19.54,5.05 19.27,4.96 19.05,5.05L16.56,6.05C16.04,5.66 15.5,5.32 14.87,5.07L14.5,2.42C14.46,2.18 14.25,2 14,2H10C9.75,2 9.54,2.18 9.5,2.42L9.13,5.07C8.5,5.32 7.96,5.66 7.44,6.05L4.95,5.05C4.73,4.96 4.46,5.05 4.34,5.27L2.34,8.73C2.21,8.95 2.27,9.22 2.46,9.37L4.57,11C4.53,11.34 4.5,11.67 4.5,12C4.5,12.33 4.53,12.65 4.57,12.97L2.46,14.63C2.27,14.78 2.21,15.05 2.34,15.27L4.34,18.73C4.46,18.95 4.73,19.03 4.95,18.95L7.44,17.94C7.96,18.34 8.5,18.68 9.13,18.93L9.5,21.58C9.54,21.82 9.75,22 10,22H14C14.25,22 14.46,21.82 14.5,21.58L14.87,18.93C15.5,18.67 16.04,18.34 16.56,17.94L19.05,18.95C19.27,19.03 19.54,18.95 19.66,18.73L21.66,15.27C21.78,15.05 21.73,14.78 21.54,14.63L19.43,12.97Z";
const BULB =
  "M12,2A7,7 0 0,0 5,9C5,11.38 6.19,13.47 8,14.74V17A1,1 0 0,0 9,18H15A1,1 0 0,0 16,17V14.74C17.81,13.47 19,11.38 19,9A7,7 0 0,0 12,2M9,21A1,1 0 0,0 10,22H14A1,1 0 0,0 15,21V20H9V21Z";

/** "Ann's Room" -> "anns_room", as in the address of a panel's page. */
export function slug(name) {
  return String(name)
    .toLowerCase()
    .replace(/['’]/g, "")
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

/** The camera of the panel called `name` among `states`, or "". Home Assistant makes "ann_s_room" of
 * "Ann's Room" and "cafe" of "Café". */
export function cameraName(name, states) {
  const plain = name.normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  const ids = [plain, plain.replace(/['’]/g, " ")].map((room) => `camera.${slug(room)}_panel_camera`);
  return ids.find((id) => states[id]) || "";
}

/** The shape of a panel, from the entities it has: {loads: [keys], strips: [numbers]}. */
export function shapeOf(own) {
  const numbered = (pattern) =>
    Object.keys(own)
      .map((key) => pattern.exec(key))
      .filter(Boolean)
      .sort((a, b) => Number(a[1] || 0) - Number(b[1] || 0));
  const loads = numbered(/^load(?:_(\d+))?$/)
    .filter((m) => own[m[0]].startsWith("light."))
    .map((m) => m[0]);
  return { loads, strips: numbered(/^slider_target_(\d+)$/).map((m) => Number(m[1])) };
}

/** The light a strip works. What it is set to is a light of Home Assistant, or the name Brilliant
 * has for a light wired to the panel: that one is the light of the strip's gang (`ofGang`), since
 * Home Assistant may call it something else. Without one it is looked for by name in `wired`,
 * [[entity id, its name]]. "" when there is none. */
export function stripLight(target, wired, ofGang = "") {
  if (!target || target === "unknown" || target === "unavailable") return "";
  if (target.startsWith("light.")) return target;
  if (/^[a-z_]+\.[a-z0-9_]+$/.test(target)) return ""; // an entity of another kind is nobody's light
  if (ofGang) return ofGang;
  const said = target.trim().toLowerCase();
  const exact = wired.filter(([, name]) => name.toLowerCase() === said);
  const ends = wired.filter(([, name]) => name.toLowerCase().endsWith(` ${said}`));
  const one = exact[0] || (ends.length === 1 && ends[0]) || (wired.length === 1 && wired[0]);
  return one ? one[0] : "";
}

const SORT_KEY = "brilliant-kiosk-sort"; // the order chosen, for this browser
const SORTS = { area: "Area", name: "Name", type: "Type" };
const sortOf = () => {
  try {
    const kept = localStorage.getItem(SORT_KEY);
    return kept in SORTS ? kept : "area";
  } catch {
    return "area";
  }
};

/** More than one of a type, for a heading: "2nd Gen 3-Switch Panels", "1st Gen Plug-In Panels". */
export const plural = (type) =>
  type === "Loading" ? "Still loading" : /Panel$|Dimmer$|Plug$/.test(type) ? `${type}s` : `${type} Panels`;

/** The items {name, area, type, rank} in the order `sort` asks for, as [[heading, items]]: one
 * list without a heading by name, one under each type by type. By area a screenless device comes
 * right after the panel of its room, and those of no room last; where rooms have floors in Home
 * Assistant ({floor, level}), it goes floor by floor, one list under each. */
export function arranged(items, sort) {
  const by = (...keys) => (a, b) => {
    for (const key of keys) {
      const [x, y] = [key(a), key(b)];
      if (x !== y) return typeof x === "number" ? x - y : x.localeCompare(y, undefined, { numeric: true });
    }
    return 0;
  };
  const name = (i) => i.name;
  if (sort === "name") return [["", [...items].sort(by(name))]];
  if (sort === "type") {
    const sorted = [...items].sort(by((i) => i.rank, (i) => i.type, name));
    const groups = [];
    for (const item of sorted) {
      if (groups.at(-1)?.[0] !== plural(item.type)) groups.push([plural(item.type), []]);
      groups.at(-1)[1].push(item);
    }
    return groups;
  }
  const rooms = by((i) => (i.area ? 0 : 1), (i) => i.area, (i) => i.rank, name);
  if (!items.some((i) => i.floor)) return [["", [...items].sort(rooms)]];
  // The floors people live on from the lowest up, then the basement, then the attic, then what is
  // below the ground under another name (outside, a garage); rooms of no floor last.
  const part = (i) =>
    !i.floor ? 4 : /attic|loft/i.test(i.floor) ? 2 : /basement|cellar/i.test(i.floor) ? 1 : i.level < 0 ? 3 : 0;
  const floors = by(part, (i) => i.level ?? 0, (i) => i.floor || "");
  const groups = [];
  for (const item of [...items].sort((a, b) => floors(a, b) || rooms(a, b))) {
    const heading = item.floor || "No floor";
    if (groups.at(-1)?.[0] !== heading) groups.push([heading, []]);
    groups.at(-1)[1].push(item);
  }
  return groups;
}

/** How far up a strip a light is, 0 to 100. */
export function levelOf(state) {
  if (state?.state !== "on") return 0;
  const { brightness } = state.attributes;
  return brightness == null ? 100 : Math.max(1, Math.round((brightness / 255) * 100));
}

/** Whether a strip still shows what was asked of it (level, and at: when) and not the light's own level.
    Home Assistant can go on saying "on" for many seconds after a light went off: going by it before it
    has the news filled the strip again. A light that was only to come on (`lit`) has answered once it is on,
    at whatever level: Adaptive Lighting, say, gives it one of its own. The strip then shows that one. */
export function stillAsked(asked, level, now) {
  if (!asked) return false;
  if (asked.lit && level) Object.assign(asked, { level, met: true });
  else if (!level === !asked.level && Math.abs(level - asked.level) <= NEAR) asked.met = true;
  const age = now - asked.at;
  return age <= HOLD || (!asked.met && age <= LIMIT);
}

const CSS = `
:host{display:block;min-height:100vh;box-sizing:border-box;color:var(--primary-text-color);
 background:var(--primary-background-color);font:400 14px/1.45 var(--ha-font-family-body,Roboto,sans-serif)}
header{display:flex;align-items:center;gap:12px;min-height:56px;padding:0 16px;box-sizing:border-box;
 background:var(--app-header-background-color,var(--primary-color));color:var(--app-header-text-color,#fff);
 position:sticky;top:0;z-index:2}
[hidden]{display:none!important}
header h1{font-size:20px;font-weight:400;margin:0}header a{color:inherit;text-decoration:none}
/* As much room at the sides of the page as between two panels. */
main{padding:16px 32px 40px}main.one{max-width:760px;margin:0 auto;padding:16px 0 0}
main.one>.top{padding:0 16px}main.look{max-width:1080px}
.looks{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;margin:0 0 16px}.looks h1{font-size:22px;font-weight:400;margin:0}
.looks .links{margin:0}
h2{font-size:16px;font-weight:500;margin:28px 0 4px}
/* On the first page a heading divides: a line across, and the name on it. */
main:not(.one)>h2{display:flex;align-items:center;gap:12px;margin:34px 0 16px;color:var(--secondary-text-color);
 font-size:13px;letter-spacing:.06em;text-transform:uppercase}
main:not(.one)>h2::after{content:"";flex:1;height:1px;background:var(--divider-color)}
.wall{display:flex;flex-wrap:wrap;gap:28px 32px;align-items:flex-start}
.tools{display:flex;gap:8px;align-items:center;justify-content:flex-end;margin-bottom:8px;font-size:13px;color:var(--secondary-text-color)}
.tools select{font:inherit;color:var(--primary-text-color);background:var(--secondary-background-color);
 border:1px solid var(--divider-color);border-radius:8px;padding:6px 8px}
main:not(.one)>h2:first-of-type{margin-top:4px}
.first{max-width:460px;margin:12vh auto 0;padding:28px 32px;box-sizing:border-box;text-align:center;border-radius:12px;
 background:var(--card-background-color);border:1px solid var(--divider-color)}
.first h2{font-size:22px;font-weight:400;margin:0 0 8px}.first a{color:var(--primary-color)}
.first .main{margin:12px 0 4px;padding:10px 20px;border-color:transparent;background:var(--primary-color);color:var(--text-primary-color,#fff)}
.first .small{font-size:12.5px;margin:16px 0 0;color:var(--secondary-text-color)}
figure{margin:0;display:flex;flex-direction:column;align-items:flex-start;gap:8px}
figcaption{font-size:15px;font-weight:500}figcaption a{color:inherit;text-decoration:none}
figcaption a:hover{text-decoration:underline}
button{font:inherit;color:inherit;background:var(--secondary-background-color);cursor:pointer;
 border:1px solid var(--divider-color);border-radius:8px;padding:7px 12px;text-decoration:none}
button:focus-visible,a:focus-visible,.strip:focus-visible{outline:2px solid var(--primary-color);outline-offset:2px}
button.icon{width:40px;height:40px;padding:0;border-radius:50%;display:grid;place-items:center;font-size:18px}
/* The switch on the wall: a moulded plate with a raised edge, a black screen, and beside it the
   sensor window and the strips, which are grooves in the plate. */
.plate{position:relative;display:flex;gap:14px;padding:16px;border-radius:9px;
 background:linear-gradient(150deg,rgba(255,255,255,.38),rgba(255,255,255,0) 42%,rgba(0,0,0,.10)),var(--plate,#f4f4f3);
 box-shadow:inset 0 1.5px 0 rgba(255,255,255,.75),inset 1.5px 0 0 rgba(255,255,255,.35),inset 0 -2.5px 3px rgba(0,0,0,.22),
  inset -2px 0 3px rgba(0,0,0,.14),1px 2px 2px rgba(0,0,0,.37),5px 6px 7px rgba(0,0,0,.2)}
.usb::after{content:"";position:absolute;left:62%;top:100%;width:5px;height:22px;border-radius:0 0 2px 2px;
 background:linear-gradient(270deg,#b3b3b3,#fff 45%,#fff);box-shadow:inset 0 2px 3px #0000009e}
.screen{width:172px;height:268px;box-sizing:border-box;border-radius:4px;background:linear-gradient(160deg,#17171a,#070708 55%);
 box-shadow:0 0 0 1px rgba(0,0,0,.55),0 1px 0 1px rgba(255,255,255,.28),inset 0 0 0 1px rgba(255,255,255,.04);color:#f2f2f2;padding:10px;
 display:flex;flex-direction:column;gap:8px;font-size:12px;line-height:1.35;overflow:hidden}
.stat{min-height:66px}.stat b{display:block;font-size:13px;font-weight:500}
.stat .gone{color:#ff8a80}.dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:#555;margin-right:5px}
.dot.on{background:#7ddc7d}
.loads{display:flex;flex-direction:column;gap:5px;flex:1 1 auto;min-height:0;overflow:auto}
.load{display:flex;align-items:center;gap:6px;width:100%;text-align:left;padding:5px 7px;border-radius:7px;font-size:12px;
 background:#1d1d20;border-color:#3a3a3e;color:#ddd}
.loads.many{display:grid;grid-template-columns:1fr 1fr;align-content:start}
.loads.many .load{gap:4px;padding:5px 5px;min-width:0}
.load span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.load svg{flex:none;fill:#777}.load.on{border-color:#e08030;color:#fff}.load.on svg{fill:#ffc35c}
.load:disabled{opacity:.45;cursor:default}
.cam{padding:0;border:1px solid #3a3a3e;border-radius:6px;background:#1d1d20;color:#aaa;width:100%;height:84px;
 flex:none;overflow:hidden;display:grid;place-items:center;font-size:11.5px;text-align:center}
.cam.disabled{letter-spacing:.08em;font-weight:500;color:#777}
.cam img{width:100%;height:100%;object-fit:cover;display:block}.cam:disabled{cursor:default}
.side{display:flex;flex-direction:column;align-items:center;gap:12px;padding-top:2px}
.pill{width:56px;height:18px;border-radius:9px;box-sizing:border-box;transition:box-shadow .3s;
 background:linear-gradient(180deg,#34343a,#0b0b0d 60%);
 box-shadow:inset 0 1px 2px rgba(0,0,0,.9),inset 0 -1px 0 rgba(255,255,255,.08),0 1px 0 rgba(255,255,255,.45)}
.pill.on{box-shadow:inset 0 0 0 2px #7ddc7d,inset 0 0 9px #7ddc7d,0 0 8px rgba(125,220,125,.7)}
.strips{display:flex;gap:12px;flex:1}
.strip{position:relative;width:24px;height:218px;border-radius:12px;box-sizing:border-box;overflow:hidden;cursor:pointer;
 touch-action:none;
 background:linear-gradient(90deg,rgba(0,0,0,.20),rgba(0,0,0,.03) 32%,rgba(255,255,255,.26) 72%,rgba(0,0,0,.06)),var(--plate,#f4f4f3);
 box-shadow:inset 0 3px 4px rgba(0,0,0,.30),inset 0 -1.5px 1px rgba(255,255,255,.55),0 .5px 0 rgba(255,255,255,.5)}
.strip i{position:absolute;left:0;right:0;bottom:0;transition:height .15s;
 background:linear-gradient(90deg,#bf6a22,#f39b47 62%,#d27a2e);box-shadow:inset 0 2px 2px rgba(255,255,255,.35)}
.strip.drag i{transition:none}
.strip.none{cursor:default;opacity:.55}
.strip.none::after{content:"";position:absolute;inset:0;background:repeating-linear-gradient(135deg,rgba(0,0,0,.14) 0 4px,transparent 4px 9px)}
/* Asked, and the light has not said so yet: stripes that move up, seen where that takes longer than most
   lights do. They repeat every 9px across, which is 12.73px upwards. */
.strip.waiting::after{content:"";position:absolute;inset:0 0 -13px;opacity:0;
 background:repeating-linear-gradient(135deg,rgba(0,0,0,.2) 0 4.5px,rgba(255,255,255,.22) 4.5px 9px);
 animation:appear .25s .4s forwards,climb .8s linear infinite}
@keyframes appear{to{opacity:1}}
@keyframes climb{to{transform:translateY(-12.73px)}}
@media (prefers-reduced-motion:reduce){.strip.waiting::after{animation:appear 0s .4s forwards}}
/* Under each panel, at the same place whether or not a cable hangs there: they lie over it. */
.links{position:relative;z-index:1;display:flex;gap:6px;margin-top:4px;opacity:0;transition:opacity .15s}
figure:hover .links,.links:focus-within,main.one .links{opacity:1}
/* On a panel's page they stand in a column at the right of the drawing, the colours of the faceplate
   under them at the same width; where there is no room for that, below it. */
.beside{display:flex;flex-direction:column;gap:18px;width:172px}.beside .links{flex-direction:column;gap:8px;margin:0}
.beside .links a{padding:8px 12px;border-radius:8px;gap:8px;font-size:14px}
.beside .colors div{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;justify-items:center}
@media (hover:none){.links{opacity:1}}
/* A smaller device stands at the middle of a panel's height, its name on the line of theirs. */
.stand{height:300px;width:100%;display:flex;align-items:center;justify-content:center}
.wait{width:128px;height:128px;box-sizing:border-box;border:1px dashed var(--divider-color);border-radius:12px;display:flex;
 flex-direction:column;gap:10px;align-items:center;justify-content:center;font-size:13px;color:var(--secondary-text-color)}
.spin{width:28px;height:28px;border-radius:50%;border:3px solid var(--divider-color);border-top-color:var(--primary-color);
 animation:spin 1s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
.links a{display:inline-flex;align-items:center;gap:5px;padding:3px 9px;border-radius:14px;font-size:12.5px;text-decoration:none;
 color:var(--primary-text-color);background:var(--secondary-background-color);border:1px solid var(--divider-color)}
.links a:hover{border-color:var(--primary-color)}.links svg{fill:currentColor;opacity:.8}
/* What a strip works, said the moment the pointer is on it. */
.tip{position:fixed;z-index:5;transform:translate(-50%,-100%);margin-top:-8px;padding:4px 9px;border-radius:6px;white-space:nowrap;
 pointer-events:none;font-size:12.5px;background:#2b2b2e;color:#fff;border:1px solid #4a4a4e;box-shadow:0 2px 8px rgba(0,0,0,.5)}
/* A screenless switch: a wall plate, and in it the switch with its dark band, the well for the
   finger, and the light bar along its lower edge. */
.mini{display:block;padding:46px 38px 44px;border-radius:7px}
.module{position:relative;width:66px;display:flex;flex-direction:column;align-items:center;gap:9px;padding-bottom:22px;border-radius:7px;
 background:linear-gradient(150deg,rgba(255,255,255,.30),rgba(255,255,255,0) 45%,rgba(0,0,0,.06)),var(--plate,#f4f4f3);
 box-shadow:0 0 0 1.5px rgba(0,0,0,.6),0 3px 5px rgba(0,0,0,.28)}
.band{align-self:stretch;height:21px;border-radius:6px 6px 0 0;background:linear-gradient(180deg,rgba(0,0,0,.36),rgba(0,0,0,.27))}
.mini .strip{width:20px;height:104px;border-radius:10px}
.led{position:absolute;left:50%;bottom:-1.5px;width:24px;height:5px;margin-left:-12px;border-radius:3px 3px 0 0;background:rgba(0,0,0,.3)}
.led.on{background:#fff;box-shadow:0 0 9px 1px #fff,0 0 3px #bcd8ff}
.tints{display:flex;gap:7px;align-self:center;opacity:0;transition:opacity .15s}
figure:hover .tints,.tints:focus-within{opacity:1}
@media (hover:none){.tints{opacity:1}}
.tints .swatch{width:18px;height:18px}.tints .swatch[aria-checked=true]{outline-width:2px}
.plug{position:relative;width:128px;height:128px;padding:0;border:0;border-radius:40px;cursor:pointer;
 background:linear-gradient(150deg,#fff,#ececea 60%,#dcdcda);
 box-shadow:inset 0 1.5px 0 #fff,inset 0 -3px 4px rgba(0,0,0,.16),1px 2px 2px rgba(0,0,0,.37),5px 6px 7px rgba(0,0,0,.2)}
.plug:disabled{opacity:.5;cursor:default}
.plug .face{position:absolute;inset:9px;border-radius:50%;background:linear-gradient(160deg,#fbfbfa,#efefed);
 box-shadow:inset 0 1px 2px rgba(0,0,0,.10),0 1px 0 #fff}
.plug .slot{position:absolute;background:#9b9b9b;box-shadow:inset 0 1px 2px rgba(0,0,0,.55)}
.plug .slot.l{left:34%;top:30%;width:7px;height:24px;margin-left:-3px}
.plug .slot.r{left:66%;top:32%;width:6px;height:19px;margin-left:-3px}
.plug .slot.g{left:50%;top:60%;width:15px;height:15px;margin-left:-7px;border-radius:8px 8px 1px 1px}
.plug .lamp{position:absolute;left:50%;bottom:5px;width:7px;height:7px;margin-left:-3px;border-radius:50%;background:#c9c9c7}
.plug.on .lamp{background:#7ddc7d;box-shadow:0 0 7px #7ddc7d}
.which{display:block;max-width:100%;margin:0 0 14px;padding:8px 10px;font:inherit;font-size:16px;font-weight:500;cursor:pointer;
 color:var(--primary-text-color);background:var(--secondary-background-color);border:1px solid var(--divider-color);border-radius:8px}
.which option{background:var(--card-background-color);color:var(--primary-text-color)}
.back{display:inline-block;margin:0 0 12px;color:var(--primary-color);text-decoration:none}
.top .row{display:flex;flex-wrap:wrap;gap:20px 28px;align-items:flex-start;margin-bottom:20px}
.colors{display:flex;flex-direction:column;gap:8px;font-size:13px}
.colors div{display:flex;gap:10px;flex-wrap:wrap}
.swatch{width:30px;height:30px;padding:0;border-radius:50%;border:1px solid #8a8a8a;
 background:linear-gradient(150deg,rgba(255,255,255,.4),rgba(255,255,255,0) 45%,rgba(0,0,0,.12)),var(--c)}
.swatch[aria-checked=true]{outline:3px solid #e08030;outline-offset:2px}
`;

const icon = (path, size) => {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", path);
  svg.append(p);
  return svg;
};

/* Home Assistant's own dialog to add an integration. */
const ADD = "/config/integrations/dashboard/add?domain=";

const Base = typeof HTMLElement === "undefined" ? class {} : HTMLElement;

export class BrilliantKioskManager extends Base {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.panels = null; // {device id: {key: entity id}}
    this.live = []; // what follows the states: {ids, draw, light}, drawn again when one of them changes
    this.registryRead = 0;
    this.moved = () => this.render();
  }

  connectedCallback() {
    adopt(this);
    window.addEventListener("location-changed", this.moved);
    window.addEventListener("popstate", this.moved);
    this.timer = setInterval(() => document.hidden || this.refresh(true), PICTURE_SECS * 1000);
    // Back on the page: the address may be another panel's, or the first panel was just added.
    if (this.main) this.render(!Object.keys(this.panels || {}).length);
  }

  disconnectedCallback() {
    window.removeEventListener("location-changed", this.moved);
    window.removeEventListener("popstate", this.moved);
    clearInterval(this.timer);
  }

  set hass(hass) {
    const before = this._hass;
    this._hass = hass;
    if (this.settings) this.settings.hass = hass;
    if (this.appearance) this.appearance.hass = hass;
    if (!before) return this.start();
    if (before.entities !== hass.entities) this.readRegistry();
    // Home Assistant says so at every change in the house: only what shows a changed state is drawn
    // again. A strip also goes by the light it works, which may be any light and can change.
    const changed = (id) => id && before.states[id] !== hass.states[id];
    for (const { ids, draw, light } of this.live) if (ids.some(changed) || (light && changed(light()))) draw(false);
  }

  get hass() {
    return this._hass;
  }

  set narrow(narrow) {
    this._narrow = narrow;
    if (this.menu) this.menu.hidden = !narrow;
  }

  /* Home Assistant's word about this page: its address in the sidebar. */
  set panel(panel) {
    this._panel = panel;
  }

  get base() {
    return `/${this._panel?.url_path || "brilliant-panels"}`;
  }

  start() {
    this.menu = h("button", { className: "icon", ariaLabel: "Open the sidebar", textContent: "☰", hidden: !this._narrow });
    this.menu.onclick = () => this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true }));
    this.main = h("main", {}, h("p", { textContent: "Loading…" }));
    this.shadowRoot.append(
      h("style", { textContent: CSS }),
      h("header", {}, this.menu, h("h1", {}, this.link(this.base, "Brilliant Panels"))),
      this.main
    );
    this.panels = lastPanels(this._hass);
    if (this.panels) this.render();
    this.readRegistry();
    this.readColors();
  }

  async readColors() {
    try {
      const { value } = await this._hass.callWS({ type: "frontend/get_user_data", key: COLORS_KEY });
      this.colors = value && typeof value === "object" ? value : {};
    } catch {
      this.colors = {}; // all white, and a choice lasts until the page is left
    }
    this.render(true);
  }

  paint(plate, device) {
    plate.style.setProperty("--plate", COLORS[this.colorOf(device)][1]);
  }

  /* The colours to choose from for `id` (a panel, a screenless switch), as round buttons. `keys`
   * are those it comes in; `picked(key, kept)` is called with the choice and the promise of its
   * being kept. */
  swatches(id, keys, label, picked, names = {}) {
    const group = h("div", { role: "radiogroup", ariaLabel: label });
    const draw = () => {
      const now = keys.includes(this.colorOf(id)) ? this.colorOf(id) : "white";
      for (const b of group.children) b.setAttribute("aria-checked", String(b.value === now));
      return now;
    };
    const entity = this.panels[id]?.faceplate_color;
    const panel = COLORS[this.state(entity)?.state] ? entity : ""; // a panel that takes it; else the user keeps it
    if (panel) this.follow([panel], draw); // set elsewhere: the settings below, another browser
    for (const key of keys) {
      const name = names[key] || COLORS[key][0];
      const b = h("button", { className: "swatch", value: key, title: name, ariaLabel: name });
      b.setAttribute("role", "radio");
      b.style.setProperty("--c", COLORS[key][1]);
      b.onclick = () => {
        let kept;
        if (panel) kept = this._hass.callService("select", "select_option", { entity_id: panel, option: key });
        else {
          this.colors = { ...this.colors, [id]: key };
          kept = this._hass.callWS({ type: "frontend/set_user_data", key: COLORS_KEY, value: this.colors });
          draw();
        }
        picked(key, kept);
      };
      group.append(b);
    }
    return { group, now: draw() };
  }

  /* The colour of the faceplate on the wall, which nothing can read from the panel. */
  colorChoice(device) {
    const said = h("span", {});
    const say = () => (said.textContent = `Faceplate: ${COLORS[this.colorOf(device)][0]}`);
    const { group } = this.swatches(device, Object.keys(COLORS), "Faceplate color", (_key, kept) =>
      kept.catch(() => (said.textContent = "The panel did not take the color."))
    );
    this.follow([this.panels[device].faceplate_color], say);
    return h("div", { className: "colors" }, said, group);
  }

  async readRegistry() {
    const run = ++this.registryRead;
    let found;
    let shared;
    try {
      const registry = await this._hass.callWS({ type: "config/entity_registry/list" });
      found = panelsOf(registry);
      // The screenless switches are of no panel: the panels serve them in turn (brilliant_mesh_<id>).
      shared = registry
        .filter((e) => e.platform === "mqtt" && !e.disabled_by && /^brilliant_mesh_[0-9a-f]+$/.test(e.unique_id))
        .map((e) => e.entity_id);
    } catch (e) {
      if (!this.panels) this.main.replaceChildren(h("p", { textContent: `Could not read the panels: ${e.message || e}` }));
      return;
    }
    if (run !== this.registryRead) return;
    const same = JSON.stringify([found, shared]) === JSON.stringify([this.panels, this.shared]);
    this.shared = shared;
    this.panels = found;
    this.settings?.feed(found); // the settings below go by the same list: it is fetched once
    this.appearance?.feed(found);
    if (!same) this.render(true);
  }

  // ---------- names and addresses ----------
  nameOf(device) {
    return panelName(this._hass, device);
  }

  short(id) {
    return entityName(this._hass, id);
  }

  ids() {
    return Object.keys(this.panels).sort((a, b) => this.nameOf(a).localeCompare(this.nameOf(b)));
  }

  /* {device id: its name in the address}. Two panels of one room get a number; a name without a
   * letter or digit of the address gives the device's id. */
  slugs() {
    const taken = new Set();
    const out = {};
    for (const id of this.ids()) {
      const wanted = slug(this.nameOf(id)) || id;
      let name = wanted;
      for (let n = 2; taken.has(name); n++) name = `${wanted}_${n}`;
      taken.add(name);
      out[id] = name;
    }
    return out;
  }

  pageOf(device) {
    return `${this.base}/${this.slugs()[device]}`;
  }

  /* The dashboard this panel says it shows (LAYOUT_DASHBOARD), if Home Assistant has it. */
  layoutOf(device) {
    const path = this.said(device).dashboard;
    return path && this._hass.panels?.[path] ? `/${path}?edit=1` : "";
  }

  /* A panel says what it is a moment after it starts: what is drawn from that is drawn again then. */
  redrawWhenSaid(devices) {
    const facts = () => JSON.stringify(devices.map((id) => [this.state(this.panels[id].panel_generation)?.state, this.said(id).model, this.said(id).gangs, this.said(id).dashboard]));
    const drawn = facts();
    const page = this.shown;
    this.follow(devices.map((id) => this.panels[id].panel_generation), () => {
      if (facts() !== drawn) setTimeout(() => this.shown === page && this.render(true));
    });
  }

  /* What the panel says of itself: {model, gangs, dashboard, ...}, as far as it has said it. */
  said(device) {
    return this.state(this.panels[device]?.panel_generation)?.attributes || {};
  }

  /* The colour of a faceplate: a panel says its own (a setting of the panel); that of a screenless
   * switch, which has no settings, is kept with the Home Assistant user. */
  colorOf(id) {
    const said = this.state(this.panels[id]?.faceplate_color)?.state;
    const key = COLORS[said] ? said : this.colors?.[id]; // a panel that does not say: as the user chose
    return COLORS[key] ? key : "white";
  }

  cameraOf(device) {
    return cameraName(this.nameOf(device), this._hass.states);
  }

  go(path) {
    history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }

  link(path, text, props = {}) {
    const a = h("a", { href: path, textContent: text, ...props });
    a.onclick = (e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return; // a new tab or window: the browser's
      e.preventDefault();
      this.go(path);
    };
    return a;
  }

  // ---------- pages ----------
  /* The page the address names: a panel's, or the one with all of them. */
  render(again = false) {
    if (!this.main || !this.panels) return;
    const at = decodeURIComponent(location.pathname);
    if (at !== this.base && !at.startsWith(`${this.base}/`)) return; // another page of Home Assistant
    const [named, part] = at.slice(this.base.length + 1).split("/");
    const slugs = this.slugs();
    const device = (named && this.ids().find((id) => slugs[id] === named)) || "";
    const look = !!device && part === "appearance";
    const moved = this.shown !== device || this.look !== look;
    if (!again && !moved) return;
    this.shown = device;
    this.look = look;
    this.live = [];
    if (this.tip) this.tip.hidden = true;
    if (look) this.lookOf(device);
    else if (device) this.one(device);
    else this.all();
    this.refresh(true);
    if (moved) window.scrollTo(0, 0);
    if (moved && device && !look && location.hash === SAVER) this.settings.reveal("Screen & Screensaver", "stock_art");
  }

  all() {
    const ids = this.ids();
    if (!ids.length) {
      this.empty();
      return;
    }
    // Everything there is, panels and screenless devices alike, in the order chosen.
    const items = [
      ...ids.map((id) => {
        const type = this.said(id).model || "Panel";
        const at = this._hass.devices[id]?.area_id;
        return { name: this.nameOf(id), area: this.nameOf(id), ...this.floorOf(at), type, rank: 0, draw: () => this.unit(id) };
      }),
      // While Home Assistant starts it has no word yet of what one is, a dimmer or a plug: its place
      // is kept with a sign that it is still coming, and it is drawn when that is known.
      ...this.screenless().map((id) => {
        const e = this._hass.entities[id];
        const at = e?.area_id || this._hass.devices[e?.device_id]?.area_id;
        const area = this._hass.areas[at]?.name || "";
        const kind = this.kindOf(id);
        if (!kind) return { name: e?.name || "", area, ...this.floorOf(at), type: "Loading", rank: 3, draw: () => this.waiting(e?.name) };
        const dims = kind === "dimmer";
        return { name: this.short(id), area, ...this.floorOf(at), type: dims ? "Smart Dimmer" : "Smart Plug", rank: dims ? 1 : 2, draw: () => (dims ? this.mini(id) : this.plug(id)) };
      }),
    ];
    const kinds = Object.fromEntries(this.screenless().map((id) => [id, this.kindOf(id)]));
    this.follow(Object.keys(kinds), () => {
      if (Object.keys(kinds).some((id) => this.kindOf(id) !== kinds[id])) setTimeout(() => this.shown === "" && this.render(true));
    });
    this.redrawWhenSaid(ids);
    const sort = this.sortNow || sortOf();
    const pick = h("select", { id: "sort" }, ...Object.entries(SORTS).map(([value, textContent]) => h("option", { value, textContent })));
    pick.value = sort;
    pick.onchange = () => {
      try {
        localStorage.setItem(SORT_KEY, pick.value);
      } catch {
        // not allowed here: it holds until the page is left
      }
      this.sortNow = pick.value;
      this.render(true);
    };
    const tools = h("div", { className: "tools" }, h("label", { htmlFor: "sort", textContent: "Sort by" }), pick);
    const wall = (list) => h("div", { className: "wall" }, ...list.map((item) => item.draw()));
    this.main.className = "";
    this.main.replaceChildren(tools, ...arranged(items, sort).flatMap(([heading, list]) => (heading ? [h("h2", { textContent: heading }), wall(list)] : [wall(list)])));
  }

  /* No panel to draw: the way to the first one, or why the one that was added is not here. */
  async empty() {
    const asked = (this.asked = {});
    if (!this.main.querySelector(".first")) {
      this.main.className = "";
      this.main.replaceChildren(h("p", { textContent: "Loading…" }));
    }
    const there = async (domain) => {
      const entries = await this._hass.callWS({ type: "config_entries/get", domain });
      return entries.some((e) => e.source !== "ignore" && !e.disabled_by);
    };
    // Without an answer: as if nothing was added, which is what an empty page mostly means.
    const [added, mqtt] = await Promise.all([there("brilliant_kiosk").catch(() => false), there("mqtt").catch(() => true)]);
    if (asked !== this.asked || this.shown || this.ids().length) return; // something else is shown by now
    const p = (...parts) => h("p", {}, ...parts);
    const [title, text, button, path] = added
      ? ["Your panel isn't here yet", "You added a panel, but it hasn't sent its settings to Home Assistant. After you install or restart the kiosk, this can take a few minutes.",
         "Check your panels", "/config/integrations/integration/brilliant_kiosk"]
      : ["Set up your first panel", "This page shows your Brilliant panels as they look on the wall. You can control their lights and change their settings here.",
         "Add a panel", ADD + "brilliant_kiosk"];
    const go = h("button", { className: "main", textContent: button });
    go.onclick = () => this.go(path);
    this.main.replaceChildren(
      h("div", { className: "first" }, h("h2", { textContent: title }), p(text),
        ...(mqtt ? [] : [p("The page also needs MQTT, which isn't set up in Home Assistant yet. ", this.link(ADD + "mqtt", "Set up MQTT"))]),
        go,
        h("p", { className: "small", textContent: "Don't want this page? " + (added
          ? "Turn off “Show Brilliant Panels in the sidebar” in the options of your panel."
          : "Press and hold “Home Assistant” at the top of the sidebar to hide it.") }))
    );
  }

  /* The floor a room is on, as Home Assistant has it: {floor: its name, level} or nothing. */
  floorOf(area) {
    const floor = this._hass.floors?.[this._hass.areas[area]?.floor_id];
    return floor ? { floor: floor.name, level: floor.level ?? null } : {};
  }

  one(device) {
    if (!this.settings) {
      this.settings = document.createElement("brilliant-kiosk-settings");
      this.settings.setAttribute("embedded", "");
      this.settings.panel = device;
      this.settings.fed = true; // its list of entities comes from here
      this.settings.hass = this._hass;
      this.settings.feed(this.panels);
    } else this.settings.show(device);
    this.redrawWhenSaid(this.ids());
    const chosen = this.main.firstElementChild?.querySelector(".which");
    const inUse = chosen && this.shadowRoot.activeElement === chosen;
    const which = this.whichPanel(device);
    const top = h(
      "div",
      { className: "top" },
      this.link(this.base, "← All panels", { className: "back" }),
      which,
      h("div", { className: "row" }, this.unit(device, true),
        h("div", { className: "beside" }, this.linksOf(device, "Settings"), this.colorChoice(device)))
    );
    this.main.className = "one";
    // The settings stay where they are when only the drawing is made again: a slider may be in a hand.
    if (this.settings.parentNode === this.main) this.main.firstElementChild.replaceWith(top);
    else this.main.replaceChildren(top, this.settings);
    if (inUse) which.focus(); // chosen with the keyboard: the next one can be too
  }

  /* The name of the panel shown, with its generation and model: the list to go to another one. */
  whichPanel(device) {
    const list = h("select", { className: "which", ariaLabel: "Panel" }, ...this.ids().map((id) =>
      h("option", { value: id, textContent: [this.nameOf(id), this.said(id).model].filter(Boolean).join(" - ") })));
    list.value = device;
    list.onchange = () => this.go(this.pageOf(list.value));
    return list;
  }

  /* The Appearance page of a panel. */
  lookOf(device) {
    if (!this.appearance) {
      this.appearance = document.createElement("brilliant-kiosk-appearance");
      this.appearance.hass = this._hass;
      this.appearance.feed(this.panels);
    }
    this.redrawWhenSaid([device]);
    const top = h("div", { className: "top" },
      this.link(this.base, "← All panels", { className: "back" }),
      h("div", { className: "looks" }, h("h1", { textContent: `${this.nameOf(device)} Appearance` }), this.linksOf(device, "Appearance")));
    this.main.className = "one look";
    if (this.appearance.parentNode === this.main) this.main.firstElementChild.replaceWith(top);
    else this.main.replaceChildren(top, this.appearance);
    this.appearance.show(device, { settings: this.pageOf(device) + SAVER, go: (path) => this.go(path) });
  }

  /* The ways to what can be changed of a panel, without the page one is on. */
  linksOf(device, here = "") {
    const name = this.nameOf(device);
    const page = this.pageOf(device);
    const all = [
      [PENCIL, "Layout", this.layoutOf(device), `Change what ${name}'s own screen shows: its dashboard in Home Assistant`],
      [PALETTE, "Appearance", `${page}/appearance`, `The colors, shapes and text size of ${name}'s screen`],
      [GEAR, "Settings", page, `Settings of ${name}`],
    ];
    return h("div", { className: "links" }, ...all.filter(([, word, path]) => path && word !== here).map(([picture, word, path, title]) => {
      const a = this.link(path, "", { title });
      a.append(icon(picture, 14), word);
      return a;
    }));
  }

  /* Brilliant's screenless switches, which the panels give Home Assistant between them (and those
   * one panel gave it alone, before they did). */
  screenless() {
    const seen = new Set();
    const out = [...(this.shared || [])];
    for (const own of Object.values(this.panels))
      for (const [key, id] of Object.entries(own))
        if (/^mesh_(?!lights$)/.test(key) && !seen.has(key) && seen.add(key)) out.push(id);
    return out.sort((a, b) => this.short(a).localeCompare(this.short(b)));
  }

  // ---------- one panel, drawn ----------
  /* refresh(): what is drawn goes by the states again. `pictures`: also ask for the camera pictures. */
  refresh(pictures = false) {
    for (const { draw } of this.live) draw(pictures);
  }

  /* `draw` goes by the states of `ids`, and by that of the light `light()` names, if any. */
  follow(ids, draw, light) {
    this.live.push({ ids: ids.filter(Boolean), draw, light });
  }

  state(id) {
    return this._hass.states[id];
  }

  unit(device, alone = false) {
    const own = this.panels[device];
    const name = this.nameOf(device);
    const { gangs } = this.said(device);
    const { loads, strips } = shapeOf(own);
    const wired = loads.map((key) => [own[key], this.short(own[key])]);
    const screen = h("div", { className: "screen" }, this.stats(own), this.loadButtons(wired), this.camera(device, own));
    // The cable is the first generation's Plug-In's; the second's panel without a load is fed by its network cable.
    const plugIn = gangs === 0 && this.state(own.panel_generation)?.state === "i.MX6";
    const plate = h("div", { className: `plate${plugIn ? " usb" : ""}` }, screen);
    this.follow([own.faceplate_color], () => this.paint(plate, device));
    if (strips.length) {
      const pill = h("div", { className: "pill", title: "Lights up while the panel sees movement" });
      this.follow([own.motion], () => pill.classList.toggle("on", this.state(own.motion)?.state === "on"));
      plate.append(
        h(
          "div",
          { className: "side" },
          pill,
          h("div", { className: "strips" }, ...strips.map((n) => this.strip(() => this.lightOfStrip(own, n, wired), `Touch Slider #${n}`, own[`slider_target_${n}`], own[`slider_gang_${n}`])))
        )
      );
    }
    if (alone) return h("figure", { ariaLabel: name }, plate); // its page has the name and the links around it
    return h("figure", {}, h("figcaption", {}, this.link(this.pageOf(device), name)), plate, this.linksOf(device));
  }

  /* A strip set to a wired light works the one of its gang: gang 1 is "load", gang 2 "load_1". */
  lightOfStrip(own, n, wired) {
    const gang = Number(this.state(own[`slider_gang_${n}`])?.state) || n;
    const ofGang = own[gang === 1 ? "load" : `load_${gang - 1}`] || "";
    return stripLight(this.state(own[`slider_target_${n}`])?.state, wired, ofGang.startsWith("light.") ? ofGang : "");
  }

  stats(own) {
    const box = h("div", { className: "stat" });
    const words = { awake: "On", photos: "Photos", asleep: "Off", dim: "Dimmed", dimmed: "Dimmed" };
    const powers = Object.keys(own).filter((key) => /^load_power(_\d+)?$/.test(key));
    this.follow([own.screensaver, own.display_state, own.motion, own.cpu_temperature, own.live_view, ...powers.map((k) => own[k])], () => {
      if ((this.state(own.screensaver)?.state ?? "unavailable") === "unavailable") {
        box.replaceChildren(h("b", { className: "gone", textContent: "Not answering" }));
        return;
      }
      const display = this.state(own.display_state)?.state;
      const moving = this.state(own.motion)?.state === "on";
      const lines = [h("span", {}, h("i", { className: `dot${moving ? " on" : ""}` }), `Movement: ${moving ? "Yes" : "No"}`)];
      const watts = powers.map((k) => Number(this.state(own[k])?.state)).filter(Number.isFinite);
      const cpu = this.state(own.cpu_temperature);
      // What the lights wired to the panel draw together, as the panel measures it.
      if (watts.length) lines.push(h("div", { textContent: `Wired lights: ${Math.round(watts.reduce((a, b) => a + b, 0))} W` }));
      if (Number.isFinite(Number(cpu?.state)))
        lines.push(h("div", { textContent: `Panel: ${Math.round(Number(cpu.state))} ${cpu.attributes.unit_of_measurement || "°"}` }));
      if (this.state(own.live_view)?.state === "live") lines.push(h("div", { textContent: "Camera: Being watched" }));
      box.replaceChildren(h("b", { textContent: `Screen: ${words[display] || display || "?"}` }), ...lines);
    });
    return box;
  }

  loadButtons(wired) {
    // More than two: side by side, so that the four of the widest panel fit above the camera.
    const box = h("div", { className: `loads${wired.length > 2 ? " many" : ""}` });
    for (const [id, name] of wired) {
      const button = h("button", { className: "load", title: `${name}: switch on or off` }, icon(BULB, 15), h("span", { textContent: name }));
      button.onclick = () => this._hass.callService("light", "toggle", { entity_id: id }).catch(() => {});
      this.follow([id], () => {
        const state = this.state(id)?.state;
        button.classList.toggle("on", state === "on");
        button.setAttribute("aria-pressed", String(state === "on"));
        button.disabled = !state || state === "unavailable";
      });
      box.append(button);
    }
    return box;
  }

  /* The panel's camera: a picture now and then, and the live view on a click. */
  camera(device, own) {
    const id = this.cameraOf(device);
    const button = h("button", { className: "cam" });
    const img = h("img", { alt: `Camera of ${this.nameOf(device)}` });
    let shownFor = ""; // the picture's address that the img holds
    let failed = false;
    img.onerror = () => {
      failed = true;
      if (img.parentNode === button) button.replaceChildren("Click for live video");
    };
    button.onclick = () =>
      this.dispatchEvent(new CustomEvent("hass-more-info", { bubbles: true, composed: true, detail: { entityId: id } }));
    const watched = [id, own.capture_live_view, own.live_view_allowed, own.live_view, own.capture_live_still_secs];
    this.follow(watched, (pictures) => {
      const camera = id && this.state(id);
      const on = (key) => this.state(own[key])?.state === "on";
      // No live view on this panel, or none set up: nothing to open.
      const disabled = !camera || !on("capture_live_view") || this.state(own.live_view)?.state === "unsupported";
      const off =
        (!camera && on("capture_live_view") && `No camera.${slug(this.nameOf(device))}_panel_camera`) ||
        (disabled && "DISABLED") ||
        (this.state(own.live_view_allowed)?.state === "off" && "Live View is not allowed now") ||
        (camera.state === "unavailable" && "Camera is not answering");
      button.classList.toggle("disabled", !!disabled);
      button.disabled = !!off;
      button.title = off ? "" : "Open the live view";
      if (off) return button.replaceChildren(off);
      // A panel that takes no pictures for dashboards has none to show: the click is for live video.
      const stills = Number(this.state(own.capture_live_still_secs)?.state) > 0;
      const picture = stills && camera.attributes.entity_picture;
      if (!picture) return button.replaceChildren("Click for live video");
      if (pictures || picture !== shownFor) {
        shownFor = picture;
        failed = false;
        img.src = `${picture}${picture.includes("?") ? "&" : "?"}at=${Math.floor(Date.now() / 1000)}`;
      }
      if (failed) button.replaceChildren("Click for live video");
      else if (img.parentNode !== button) button.replaceChildren(img);
    });
    return button;
  }

  /* A touch slider: a tap switches its light, a drag dims it, as on the wall. A tap names no level: the
   * light comes on at the one it had. Until it says so, the strip shows the last one seen here. */
  strip(lightOf, label, ...also) {
    const fill = h("i");
    const el = h("div", { className: "strip", role: "slider", tabIndex: 0 }, fill);
    el.setAttribute("aria-valuemin", "0");
    el.setAttribute("aria-valuemax", "100");
    el.setAttribute("aria-orientation", "vertical");
    let asked = null; // see stillAsked
    const show = (level) => {
      fill.style.height = `${level}%`;
      el.setAttribute("aria-valuenow", String(level));
    };
    const last = (this.lastLevels ||= {});
    const draw = () => {
      const id = lightOf();
      const state = id && this.state(id);
      if (levelOf(state)) last[id] = levelOf(state);
      const usable = !!state && state.state !== "unavailable";
      el.classList.toggle("none", !usable);
      el.setAttribute("aria-disabled", String(!usable));
      el.tabIndex = usable ? 0 : -1;
      const name = usable ? this.short(id) : "";
      el.dataset.tip = usable ? name : "Not set";
      if (this.tip && this.tipFor === el) this.tip.textContent = el.dataset.tip;
      el.setAttribute("aria-label", usable ? `${label}: ${name}` : label);
      const level = shown();
      if (!el.classList.contains("drag")) show(level);
      const waiting = !!asked && !asked.met;
      el.classList.toggle("waiting", waiting);
      el.setAttribute("aria-busy", String(waiting));
    };
    const set = (level, tapped = false) => {
      const id = lightOf();
      if (!id) return;
      const dims = this.dims(id);
      if (!dims && level > 0) level = 100; // a light that is only on or off
      asked = { level, at: Date.now(), lit: level > 0 && (tapped || !levelOf(this.state(id))) };
      for (const ms of [HOLD, LIMIT]) setTimeout(draw, ms + 50);
      draw();
      const call =
        level <= 0
          ? this._hass.callService("light", "turn_off", { entity_id: id })
          : this._hass.callService("light", "turn_on", dims && !tapped ? { entity_id: id, brightness_pct: level } : { entity_id: id });
      call.catch(() => {
        asked = null; // refused: back to what the light says
        draw();
      });
    };
    const shown = () => {
      const level = levelOf(this.state(lightOf()));
      if (!stillAsked(asked, level, Date.now())) asked = null;
      return asked ? asked.level : level;
    };
    // By what was asked last: a second tap before the light has answered is the other way round.
    const toggle = () => set(shown() ? 0 : last[lightOf()] || 100, true);
    const at = (e) => {
      const box = el.getBoundingClientRect();
      return Math.max(0, Math.min(100, Math.round(((box.bottom - e.clientY) / box.height) * 100)));
    };
    let from = null;
    el.onpointerdown = (e) => {
      if (el.classList.contains("none") || e.button) return;
      from = e.clientY;
      el.setPointerCapture?.(e.pointerId);
    };
    el.onpointermove = (e) => {
      if (from === null || (!el.classList.contains("drag") && Math.abs(e.clientY - from) < DRAG)) return;
      el.classList.add("drag");
      show(at(e));
    };
    el.onpointerup = (e) => {
      if (from === null) return;
      const dragged = el.classList.contains("drag");
      from = null;
      el.classList.remove("drag");
      if (dragged) set(at(e));
      else toggle();
    };
    el.onpointercancel = () => {
      from = null;
      el.classList.remove("drag");
      draw();
    };
    el.onkeydown = (e) => {
      if (el.classList.contains("none")) return;
      const now = shown();
      if (e.key === " " || e.key === "Enter") toggle();
      else if (e.key === "ArrowUp" || e.key === "ArrowRight") set(Math.min(100, now + 10));
      else if (e.key === "ArrowDown" || e.key === "ArrowLeft") set(Math.max(0, now - (now === 100 && !this.dims(lightOf()) ? 100 : 10)));
      else return;
      e.preventDefault();
    };
    el.onpointerenter = el.onfocus = () => this.showTip(el);
    el.onpointerleave = el.onblur = () => this.hideTip(el);
    this.follow(also, draw, lightOf);
    return el;
  }

  showTip(el) {
    if (!this.tip) this.shadowRoot.append((this.tip = h("div", { className: "tip", role: "tooltip", hidden: true })));
    const box = el.getBoundingClientRect();
    this.tipFor = el;
    this.tip.textContent = el.dataset.tip || "";
    this.tip.style.left = `${box.left + box.width / 2}px`;
    this.tip.style.top = `${box.top}px`;
    this.tip.hidden = false;
  }

  hideTip(el) {
    if (this.tip && this.tipFor === el) this.tip.hidden = true;
  }

  mini(id) {
    const name = this.short(id);
    const led = h("div", { className: "led" });
    this.follow([id], () => led.classList.toggle("on", this.state(id)?.state === "on"));
    const module = h(
      "div",
      { className: "module" },
      h("div", { className: "band" }),
      this.strip(() => id, name),
      led
    );
    const plate = h("div", { className: "plate mini" }, module);
    this.paint(plate, id);
    return h("figure", {}, h("figcaption", { textContent: name, title: "Brilliant Smart Dimmer" }), h("div", { className: "stand" }, plate), this.tints(id, plate, name));
  }

  /* In the place of a device Home Assistant has not told of yet: its own spinner where it has one. */
  waiting(name) {
    const spinner = customElements.get("ha-spinner") ? document.createElement("ha-spinner") : h("i", { className: "spin" });
    spinner.setAttribute("aria-hidden", "true");
    return h(
      "figure",
      {},
      h("figcaption", { textContent: name || "Screenless switch" }),
      h("div", { className: "stand" }, h("div", { className: "wait", role: "status" }, spinner, h("span", { textContent: "Loading…" })))
    );
  }

  /* A Smart Plug is a switch in Home Assistant, a Smart Dimmer a light. "" while Home Assistant has
     not told of it, or not yet what the light can do. */
  kindOf(id) {
    const state = this.state(id);
    if (id.startsWith("switch.")) return state ? "plug" : "";
    return state?.attributes.supported_color_modes ? "dimmer" : "";
  }

  /* Whether a light can be dimmed, or only be on or off. */
  dims(id) {
    return (this.state(id)?.attributes.supported_color_modes || []).some((mode) => mode !== "onoff");
  }

  /* The Smart Plug: a socket that is on or off. A click switches it; the dot says which it is. */
  plug(id) {
    const name = this.short(id);
    const body = h(
      "button",
      { className: "plug" },
      h("span", { className: "face" }, h("i", { className: "slot l" }), h("i", { className: "slot r" }), h("i", { className: "slot g" })),
      h("i", { className: "lamp" })
    );
    body.onclick = () => this._hass.callService("switch", "toggle", { entity_id: id }).catch(() => {});
    this.follow([id], () => {
      const state = this.state(id)?.state;
      body.classList.toggle("on", state === "on");
      body.disabled = !state || state === "unavailable";
      body.setAttribute("aria-pressed", String(state === "on"));
      body.title = `${name}: ${state === "on" ? "on" : "off"}. Click to switch.`;
      body.setAttribute("aria-label", `${name}: switch ${state === "on" ? "off" : "on"}`);
    });
    return h("figure", {}, h("figcaption", { textContent: name, title: "Brilliant Smart Plug" }), h("div", { className: "stand" }, body));
  }

  /* The colours the screenless switches come in, small under each: nothing can read that either. */
  tints(id, plate, name) {
    const { group } = this.swatches(id, SWITCH_COLORS, `Color of ${name}`, (_key, kept) => {
      this.paint(plate, id);
      kept.catch(() => {});
    }, { light_almond: "Almond" });
    group.className = "tints";
    return group;
  }
}

if (typeof customElements !== "undefined" && !customElements.get("brilliant-kiosk-manager"))
  customElements.define("brilliant-kiosk-manager", BrilliantKioskManager);
