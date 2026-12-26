// Ring cameras through the ring-mqtt add-on: which entity has the freshest still, and how old it is.
// Used by Ha.qml on the panel and by the preview of the Appearance page in Home Assistant.

/** {still, stream, activity} for a camera, "" where there is none: ring-mqtt's "<Name> Snapshot" camera,
 * the RTSP address in "<Name> Info", and Ring's own "<Name> Last activity". Matched by name. */
export function ring(states, entityId) {
    var s = states[entityId], out = { still: "", stream: "", activity: "" };
    var base = ((s && s.attributes.friendly_name) || "")
        .replace(/\s+(Live view|Last recording|Snapshot|Ding|Doorbell|Motion)$/i, "").trim().toLowerCase();
    if (base) for (var id in states) {
        var a = states[id].attributes || {}, n = String(a.friendly_name || "").toLowerCase();
        // only once it has taken a picture (no timestamp yet: HA's still, with its age, meanwhile)
        if (n === base + " snapshot" && id.indexOf("camera.") === 0 && id !== entityId) { if (a.timestamp) out.still = id; }
        else if (n === base + " info" && id.indexOf("sensor.") === 0 && a.stream_Source) out.stream = String(a.stream_Source);
        else if (n === base + " last activity" && id.indexOf("sensor.") === 0) out.activity = id;
    }
    return out;
}

// When the still was taken (ms), or 0 when unknown: ring-mqtt's snapshot timestamp, else Ring's
// "Last activity" sensor (HA's Ring still is a frame of that event).
function taken(states, found) {
    var s = states[found.still];
    if (s && s.attributes.timestamp) return Number(s.attributes.timestamp) * 1000;
    var act = states[found.activity];
    return (act && Date.parse(act.state)) || 0;
}

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "From 4:31 PM", "From yesterday 4:31 PM", "From Mon 4:31 PM", "From Nov 3 4:31 PM"; "" when it is
 * fresh (under 5 minutes) or unknown. */
export function age(states, found, now) {
    var t = taken(states, found);
    if (!t || now - t < 300000) return "";
    var d = new Date(t), today = new Date(now), h = d.getHours();
    today.setHours(0, 0, 0, 0);
    var time = (h % 12 || 12) + ":" + ("0" + d.getMinutes()).slice(-2) + (h < 12 ? " AM" : " PM");
    if (t >= today.getTime()) return "From " + time;
    if (t >= today.getTime() - 86400000) return "From yesterday " + time;
    if (t >= today.getTime() - 6 * 86400000) return "From " + DAYS[d.getDay()] + " " + time;
    return "From " + MONTHS[d.getMonth()] + " " + d.getDate() + " " + time;
}
