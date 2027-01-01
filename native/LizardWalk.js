// How the lizard walks: nothing here draws. One step() for each picture.
// The body is a chain of 8 points: the head goes to a target, each other point is pulled after the one before it.
var COUNT = 8;

// What each kind of weather does. Lengths in units of 1/360 of the screen's width, speeds in units a second.
var MOODS = {
    sunny:  { skin: "#e2703a", band: "#5a2338", pace: 190, rest: 9,  pushups: 1 },     // basks, does push-ups
    cloudy: { skin: "#c8584f", band: "#4b2438", pace: 190, rest: 5,  pushups: 0 },     // roams
    rainy:  { skin: "#4fa3b8", band: "#1f4660", pace: 300, rest: 2,  pushups: 0 },     // dashes
    snowy:  { skin: "#5f7fae", band: "#2f4468", pace: 22,  rest: 12, pushups: 0 },     // slow with cold
    windy:  { skin: "#d9962f", band: "#6b3420", pace: 150, rest: 6,  pushups: 0 },
    night:  { skin: "#8379c4", band: "#3a3474", pace: 120, rest: 14, pushups: 0 }      // mostly asleep
};

function start(width, height) {
    var u = width / 360, w = { u: u, width: width, height: height, x: [], y: [], heading: -1.2, pace: 0, gone: 0, wave: 0,
                               rest: 0, age: 0, target: null, lift: 0, blink: 0, tongue: 0, moving: false };
    for (var i = 0; i < COUNT; i++) { w.x.push(width * 0.4 - i * 8 * u); w.y.push(height * 0.5 + i * 18 * u); }
    return w;
}
// It stops only in the middle of the screen (30 to 62 % of its height): no place for a widget is near there unless many
// rows are used. That is a fixed rule and not a question to the widgets. Elsewhere it only runs through.
function choose(w, random) {
    var edge = random() < 0.35;
    w.through = edge;
    w.target = { x: w.width * (0.15 + 0.7 * random()),
                 y: w.height * (!edge ? 0.30 + 0.32 * random() : random() < 0.5 ? 0.08 : 0.92) };
    w.age = 0;
}
function step(w, mood, dt, random) {
    var u = w.u, turn, i, dx, dy, far;
    w.age += dt;
    if (w.rest > 0) { w.rest -= dt; if (w.rest <= 0) choose(w, random); }
    else if (!w.target) choose(w, random);
    var goal = 0;
    if (w.rest <= 0) {
        dx = w.target.x - w.x[0]; dy = w.target.y - w.y[0]; far = Math.sqrt(dx * dx + dy * dy);
        turn = Math.atan2(dy, dx) - w.heading;
        turn = Math.atan2(Math.sin(turn), Math.cos(turn));
        goal = mood.pace * u * (1 - 0.55 * Math.min(1, Math.abs(turn) / 1.5));
        // Turns no tighter than a circle of 30 units, or the body folds.
        var most = Math.max(w.pace, 10 * u) / (30 * u) * dt;
        w.heading += Math.max(-most, Math.min(most, turn));
        if (far < 35 * u || w.age > 20) {
            if (w.through) choose(w, random); else { w.rest = mood.rest * (0.6 + 0.8 * random()); w.age = 0; w.target = null; }
        }
    }
    w.pace += (goal - w.pace) * Math.min(1, dt * 5);
    if (w.rest > 0 && w.pace < 2 * u) w.pace = 0;
    w.moving = w.pace > 0;
    var way = w.pace * dt, gap = 20 * u;
    w.gone = (w.gone + way / (64 * u)) % 1;            // one round of the legs every 64 units
    w.x[0] += Math.cos(w.heading) * way; w.y[0] += Math.sin(w.heading) * way;
    for (i = 1; i < COUNT; i++) {
        dx = w.x[i] - w.x[i - 1]; dy = w.y[i] - w.y[i - 1]; far = Math.sqrt(dx * dx + dy * dy) || 1;
        w.x[i] = w.x[i - 1] + dx / far * gap; w.y[i] = w.y[i - 1] + dy / far * gap;
    }
    w.wave = (w.wave + dt * 0.25) % 1;
    w.lift = w.rest > 0 && mood.pushups && w.age > 2 && w.age < 6 ? Math.pow(Math.sin(w.age * Math.PI), 2) : 0;
    w.blink = w.age % 4 < 0.2 ? 0.1 : 1;
    w.tongue = w.age % 5 > 4.6 ? 1 : 0;
    return w;
}
// The points with the sway of the body: [x of 0-3, x of 4-7, y of 0-3, y of 4-7].
function points(w) {
    var out = [[], [], [], []], share = Math.min(1, w.pace / (60 * w.u));
    for (var i = 0; i < COUNT; i++) {
        var a = Math.max(0, i - 1), b = Math.min(COUNT - 1, i + 1), dx = w.x[b] - w.x[a], dy = w.y[b] - w.y[a];
        var long = Math.sqrt(dx * dx + dy * dy) || 1;
        var sway = w.u * (share * (1.2 + 0.5 * i) * Math.sin(2 * Math.PI * w.gone - i * 0.9)
                          + (1 - share) * Math.max(0, i - 4) * 2.2 * Math.sin(2 * Math.PI * w.wave - i * 0.7));
        out[i >> 2].push(w.x[i] - dy / long * sway); out[2 + (i >> 2)].push(w.y[i] + dx / long * sway);
    }
    return out;
}
