// Convert a Home Assistant dashboard (Lovelace config) into the native panel layout, so the
// screens can be edited in HA's own drag-and-drop dashboard editor.
//
// Mapping (see README "Editing the screens"):
//   view                    -> tab (title, icon). A view whose URL/path is "music" (or "sonos") -> the Music tab,
//                              with every media_player on it as a speaker.
//   heading card            -> starts a titled section
//   tile / button / entity  -> a tile; kind comes from the entity's domain
//   weather-forecast card   -> the clock/weather hero; a temperature sensor in the same section
//                              becomes the hero's "inside" temperature
//   button that runs light.turn_off on "all"  -> the All-off button (tap twice)
//   button with any other perform-action      -> an action button
//   entities / grid / vertical-stack cards    -> flattened into sections
//   grid_options.columns 12/6/4/3            -> full / half / third / quarter width
.pragma library

function stripMdi(i) { return i ? String(i).replace(/^mdi:/, "") : ""; }

var DEFAULT_SIZE = { light: "half", "switch": "half", scene: "quarter", climate: "half",
                     media: "full", sensor: "third", binary: "half", alloff: "quarter",
                     cover: "half", lock: "quarter", fan: "half", number: "half", select: "half", camera: "full" };

function sizeOf(card, kind) {
    var c = card.grid_options && card.grid_options.columns;
    if (c === "full") return "full";
    if (typeof c === "number") return c >= 12 ? "full" : c >= 6 ? "half" : c >= 4 ? "third" : "quarter";
    return DEFAULT_SIZE[kind] || "half";
}

function kindFor(entity) {
    var d = String(entity || "").split(".")[0];
    if (d === "light") return "light";
    if (d === "cover" || d === "valve") return "cover";
    if (d === "lock") return "lock";
    if (d === "fan" || d === "humidifier") return "fan";
    if (d === "number" || d === "input_number") return "number";
    if (d === "select" || d === "input_select") return "select";
    if (["switch", "input_boolean", "automation", "siren"].indexOf(d) >= 0) return "switch";
    if (["scene", "script", "button", "input_button"].indexOf(d) >= 0) return "scene";
    if (d === "climate") return "climate";
    if (d === "camera") return "camera";
    if (d === "media_player") return "media";
    if (d === "binary_sensor") return "binary";
    if (d === "weather") return "weather";
    return "sensor";
}

// Returns {domain, service, data, target} for a perform-action / call-service tap action, or null.
// target is what Home Assistant takes: {entity_id, device_id, area_id, floor_id, label_id}.
function actionOf(card) {
    var t = card.tap_action;
    if (!t || (t.action !== "perform-action" && t.action !== "call-service")) return null;
    var svc = String(t.perform_action || t.service || "").split(".");
    if (svc.length !== 2) return null;
    var data = t.data || t.service_data || null;
    var target = t.target && Object.keys(t.target).length ? t.target
               : data && data.entity_id ? { entity_id: data.entity_id } : null;
    var act = { domain: svc[0], service: svc[1], data: data, target: target };
    if (t.confirmation) act.confirm = true;
    return act;
}

// Whether an action needs a second tap: the dashboard asks for one, or it unlocks a lock, disarms an
// alarm, or can open a garage door, gate or door. What an area, device or label holds is not known
// here, so opening one of those always does. classOf(entity) is its device class, null if it has none.
function needsSecondTap(act, classOf) {
    if (!act) return false;
    if (act.confirm) return true;
    var d = act.domain, s = act.service;
    if (d === "lock") return s !== "lock";
    if (d === "alarm_control_panel") return s === "alarm_disarm";
    var any = d === "homeassistant" && s === "toggle";
    if (!any && !((d === "cover" || d === "valve") && !/^(close|stop)_/.test(s))) return false;
    var t = act.target || {}, data = act.data || {};       // Home Assistant takes a target from both
    if (typeof t === "string" || t.length !== undefined) t = { entity_id: t };
    if (["area_id", "device_id", "floor_id", "label_id"].some(function (k) { return t[k] || data[k]; })) return true;
    return [].concat(t.entity_id || [], data.entity_id || []).some(function (id) {
        var of = String(id).split(".")[0];
        if (id === "all" || of === "lock" || of === "group") return true;
        if (of !== "cover" && of !== "valve") return false;
        var c = classOf(id);
        return c === null || c === "garage" || c === "gate" || c === "door";
    });
}

// One card -> zero or more items (entities/grid/stack cards expand). Item = layout tile spec.
function itemsOf(card) {
    if (!card || typeof card !== "object") return [];
    var out = [];
    if (card.type === "entities" || card.type === "glance") {
        (card.entities || []).forEach(function (e) {
            if (typeof e === "string") e = { entity: e };
            if (e && e.entity) out = out.concat(itemsOf({ type: "tile", entity: e.entity, name: e.name, icon: e.icon }));
        });
        return out;
    }
    if (card.type === "grid" || card.type === "vertical-stack" || card.type === "horizontal-stack") {
        (card.cards || []).forEach(function (c) { out = out.concat(itemsOf(c)); });
        return out;
    }
    if (card.type === "weather-forecast") return [{ type: "hero", entity: card.entity || "" }];
    if ((card.type === "picture-entity" || card.type === "picture-glance") && (card.camera_image || card.entity)) {
        var cam = String(card.camera_image || card.entity);      // picture cards showing a camera
        if (cam.indexOf("camera.") === 0)
            return [{ type: "camera", entity: cam, name: card.name || card.title || "", icon: stripMdi(card.icon), size: sizeOf(card, "camera") }];
    }
    if (card.type === "heading") return [{ type: "heading", title: card.heading || "" }];

    var act = actionOf(card);
    if (act) {
        var all = act.domain === "light" && act.service === "turn_off" &&
                  [].concat((act.target && act.target.entity_id) || [])[0] === "all";
        var kind = all ? "alloff" : "scene";
        return [{ type: kind, name: card.name || (all ? "All off" : ""), icon: stripMdi(card.icon) ||
                  (all ? "lightbulb-group-off-outline" : ""), size: sizeOf(card, kind), action: all ? undefined : act }];
    }
    if (!card.entity) return [];
    var k = kindFor(card.entity);
    if (k === "weather") return [{ type: "hero", entity: card.entity }];
    var it = { type: k, entity: card.entity, name: card.name || "", icon: stripMdi(card.icon), size: sizeOf(card, k) };
    if (k === "media") it.onlyPlaying = card.type === "tile";   // tile = only while playing; media-control = always
    return [it];
}

// Which of the tabs that a setting can hide a page is ("music", "camera", "security", "capture"), else "".
// The Cameras tab is a view with that URL, or a page that shows cameras and nothing else.
function tabKind(page) {
    if (page.type === "music" || page.type === "sonos") return "music";
    if (page.type) return page.type;
    if (page.path === "cameras" || page.path === "camera") return "camera";
    var items = [];
    (page.sections || []).forEach(function (s) { items = items.concat(s.type === "hero" ? s : s.items || []); });
    return items.length > 0 && items.every(function (it) { return it.type === "camera"; }) ? "camera" : "";
}

// What TAB_ORDER, HIDDEN_PAGES, and a gesture's "page:" call a tab by: "Living room" is living-room, and
// "Garden (back)" is garden-back. Everything in ASCII that is no letter or digit counts as a space.
function tabName(text) {
    return String(text || "").toLowerCase().replace(/[\s\x00-\x2f\x3a-\x40\x5b-\x60\x7b-\x7f]+/g, "-").replace(/^-|-$/g, "");
}
function tabNames(list) { return String(list || "").split(",").map(tabName).filter(Boolean); }

// The kiosk's own tabs, by their type, which is their name too. HIDDEN_PAGES is not for these: each has its switch.
var OWN_TABS = ["security", "capture"];

// Gives every page its name, as page.tab: the end of the view's URL, or its title where it has none.
// Two pages never have the same one: the second is lights-2. The names of OWN_TABS are taken.
function nameTabs(pages) {
    var taken = OWN_TABS.slice();
    pages.forEach(function (page) {
        if (OWN_TABS.indexOf(page.type) >= 0) { page.tab = page.type; return; }
        var name = tabName(page.path) || tabName(page.title) || "page", free = name;
        for (var n = 2; taken.indexOf(free) >= 0; n++) free = name + "-" + n;
        taken.push(free);
        page.tab = free;
    });
}

// The tabs of a panel. said: { kinds, pages, order }, the kinds (tabKind) and the names of pages that
// are hidden, and the names in the order that is wanted. A tab that is not in it comes after those
// that are, so a page that is new in the dashboard is the last one.
function tabsOf(pages, said) {
    nameTabs(pages);
    function place(page) { return said.order.indexOf(page.tab); }
    var shown = pages.filter(function (page) {
        return said.kinds.indexOf(tabKind(page)) < 0
            && (OWN_TABS.indexOf(page.type) >= 0 || said.pages.indexOf(page.tab) < 0);
    });
    return shown.filter(function (page) { return place(page) >= 0; })
        .sort(function (a, b) { return place(a) - place(b); })          // no two have the same place
        .concat(shown.filter(function (page) { return place(page) < 0; }));
}

// Lovelace config -> { weather, insideTemp, pages: [...] }. nameOf(entity) gives HA friendly names.
function convert(config, nameOf) {
    var layout = { weather: "", insideTemp: "", pages: [], source: "ha" };
    (config.views || []).forEach(function (view) {
        var page = { title: view.title || "Page", icon: stripMdi(view.icon) || "view-dashboard" };
        // Gather every card in order, as groups (one per HA section, or one per card in masonry views).
        var groups = [];
        if (view.sections) view.sections.forEach(function (s) { groups.push(s.cards || []); });
        if (view.cards) view.cards.forEach(function (c) {
            if ((c.type === "entities" || c.type === "grid") && c.title)
                groups.push([{ type: "heading", heading: c.title }, c]);
            else groups.push([c]);
        });

        var vpath = String(view.path || "").toLowerCase();
        if (vpath) page.path = vpath;
        if (vpath === "music" || vpath === "sonos") {
            page.type = "music"; page.speakers = [];
            groups.forEach(function (g) { g.forEach(function (c) { itemsOf(c).forEach(function (it) {
                if (it.type === "media") page.speakers.push({ entity: it.entity, name: it.name || nameOf(it.entity) });
            }); }); });
            layout.pages.push(page);
            return;
        }

        page.sections = [];
        groups.forEach(function (g) {
            var items = [];
            g.forEach(function (c) { items = items.concat(itemsOf(c)); });
            var cur = null;
            var hero = null;
            items.forEach(function (it) {
                if (it.type === "heading") { cur = { title: it.title, items: [] }; page.sections.push(cur); return; }
                if (it.type === "hero") {
                    if (it.entity && !layout.weather) layout.weather = it.entity;
                    hero = { type: "hero" }; page.sections.push(hero); cur = null; return;
                }
                // A temperature sensor next to the weather card is the hero's inside temperature.
                if (hero && it.type === "sensor" && !layout.insideTemp && !cur) { layout.insideTemp = it.entity; return; }
                if (!cur) { cur = { title: "", items: [] }; page.sections.push(cur); }
                cur.items.push(it);
            });
        });
        page.sections = page.sections.filter(function (s) { return s.type === "hero" || s.items.length > 0; });
        page.sections.forEach(function (s) {
            if (s.items && s.items.every(function (i) { return i.type === "media" && i.onlyPlaying; }))
                s.hideWhenEmpty = true;
        });
        layout.pages.push(page);
    });
    return layout;
}
