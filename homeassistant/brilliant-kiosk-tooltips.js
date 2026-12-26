/* Brilliant kiosk: says what a panel setting does when the mouse rests on it in Home Assistant.
 *
 * Home Assistant's own hover text is only the name again, and MQTT discovery has no field for a
 * description. The panel sends one with every setting as the attribute "explanation"; this shows it.
 * Without this file the same text is in the entity's own window, under its attributes.
 *
 * Install: copy this file and brilliant-kiosk-rules.js to /config/www/, then in configuration.yaml
 *   frontend:
 *     extra_module_url:
 *       - /local/brilliant-kiosk-tooltips.js?v=1
 * and restart Home Assistant. After replacing the file, raise the number: browsers keep it for a month.
 */
const V = new URL(import.meta.url).search; // "?v=N" of this file's own address: the same for the next
const { panelsOf, unusedBecause, valuesOf } = await import("./brilliant-kiosk-rules.js" + V);

const ROW = /^hui-.*-row$/;
const DELAY = 350; // ms the mouse rests on a setting before the text shows
const GAP = 6;

export function explanationFor(path, states) {
  for (const el of path) {
    const id = ROW.test(el.localName || "") && (el.config || el._config)?.entity;
    if (id) return { row: el, id, text: states?.[id]?.attributes?.explanation };
  }
  return {};
}

/* The reason a setting does nothing now, from the other settings of its panel. */
export function reasonFor(entity, panels, states) {
  for (const own of Object.values(panels)) {
    const key = Object.keys(own).find((k) => own[k] === entity);
    if (key) return unusedBecause(key, valuesOf(own, states));
  }
  return "";
}

/* Where the text goes: under the row; above it where there is no room, or over an open menu. */
export function place(row, tip, view, above) {
  const under = row.bottom + GAP;
  const over = row.top - GAP - tip.height;
  const top = (above || under + tip.height > view.height) && over >= 0 ? over : under;
  const left = Math.max(GAP, Math.min(row.left, view.width - tip.width - GAP));
  return { top, left };
}

export function install(doc, win) {
  let tip = null;
  let current = null; // the row the mouse is on
  let quiet = null; // the row that was clicked: no text until the mouse has left it
  let timer = 0;
  let panels = null; // read once: which entity is which setting of which panel

  const readPanels = (hass) => {
    panels ||= hass
      .callWS({ type: "config/entity_registry/list" })
      .then(panelsOf)
      .catch(() => ({}));
    return panels;
  };

  const hide = () => {
    win.clearTimeout(timer);
    if (tip?.matches(":popover-open")) tip.hidePopover();
  };

  const show = (row, text, above) => {
    if (!row.isConnected) return;
    if (!tip) {
      tip = doc.createElement("div");
      tip.id = "brilliant-kiosk-tooltip";
      tip.setAttribute("popover", "manual");
      tip.setAttribute("role", "tooltip");
      tip.style.cssText =
        "position:fixed;inset:auto;margin:0;border:1px solid var(--divider-color,#555);" +
        "box-sizing:border-box;width:max-content;max-width:min(380px,calc(100vw - 12px));" +
        "white-space:pre-line;padding:10px 14px;border-radius:8px;pointer-events:none;" +
        "background:var(--ha-card-background,var(--card-background-color,#222));" +
        "color:var(--primary-text-color,#eee);box-shadow:0 4px 16px rgba(0,0,0,.45);" +
        "font:400 14px/1.45 var(--ha-font-family-body,Roboto,sans-serif)";
      doc.body.append(tip);
    }
    tip.textContent = text;
    tip.showPopover();
    const view = { width: win.innerWidth, height: win.innerHeight };
    const at = place(row.getBoundingClientRect(), tip.getBoundingClientRect(), view, above);
    tip.style.top = `${at.top}px`;
    tip.style.left = `${at.left}px`;
  };

  // mousemove, not mouseover: a move between two parts of one row stays inside its shadow root,
  // so a mouseover for it never gets here.
  const move = (event) => {
    if (event.buttons) return;
    const path = event.composedPath();
    const hass = doc.querySelector("home-assistant")?.hass;
    const { row, id, text } = explanationFor(path, hass?.states);
    if (row && text) {
      // The browser's own hover text, the name again, would show beside this one.
      for (const el of path) {
        if (el === row) break;
        if (el.getAttribute?.("title")) el.setAttribute("title", "");
      }
    }
    if (row === current) return;
    current = row;
    quiet = null;
    hide();
    if (!row || !text) return;
    const above = path.some((el) => el.localName === "ha-dropdown-item");
    const known = readPanels(hass);
    timer = win.setTimeout(async () => {
      const why = reasonFor(id, await known, hass.states);
      if (quiet !== row && current === row) show(row, why ? `Not used now: ${why}\n${text}` : text, above);
    }, DELAY);
  };

  const dismiss = () => {
    quiet = current;
    hide();
  };
  const leave = () => {
    current = quiet = null;
    hide();
  };
  const passive = { capture: true, passive: true };
  doc.addEventListener("mousemove", move, passive);
  doc.addEventListener("pointerdown", dismiss, passive);
  doc.addEventListener("keydown", dismiss, passive);
  doc.addEventListener("scroll", leave, passive);
  doc.documentElement.addEventListener("mouseleave", leave, passive);
}

if (typeof document !== "undefined") install(document, window);
