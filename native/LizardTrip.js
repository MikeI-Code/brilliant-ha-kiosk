// The lizard's trips: where it is, what it does there, and how it holds itself. Nothing here draws.
// The world is a line that goes to the right. It is flat around every LAP, where the stops are, and hilly between them. One round:
// the first stop, a ride over four laps, the second stop, and a walk of one lap to the next first stop.
// Lengths in units of 1/360 of the screen's width, down is more; speeds in units a second.
var LAP = 720, LINE = 452, WALK = 52, RIDE = 4, MOUNT = 176, LEAVE = 160, PULL = 430, TAU = 6.28319;

// For each place of LizardScenes.js: how high its hills are, its two stops, and what it rides, how fast.
var PLANS = {
    sunny:  { hill: 15, stops: ["hoop", "bask"],      ride: "skate",    fast: 150 },
    cloudy: { hill: 18, stops: ["goal", "mushroom"],  ride: "unicycle", fast: 115 },
    rainy:  { hill: 14, stops: ["porch", "shower"],   ride: "tub",      fast: 130 },
    snowy:  { hill: 32, stops: ["cocoa", "ice"],      ride: "sled",     fast: 180 },
    windy:  { hill: 16, stops: ["leaves", "golf"],    ride: "sail",     fast: 165 },
    night:  { hill: 7,  stops: ["camp", "sleep"],     ride: "van",      fast: 115 }
};
// Where it stands at a stop, from the middle of it, and for how many seconds.
var STOPS = {
    hoop: [-52, 42], bask: [-4, 40], goal: [-78, 42], mushroom: [0, 36], porch: [-16, 45], shower: [6, 34],
    cocoa: [-44, 42], ice: [0, 40], leaves: [-96, 36], golf: [-62, 40], camp: [-62, 50], sleep: [-20, 60]
};

function smooth(a, b, v) { v = Math.max(0, Math.min(1, (v - a) / (b - a))); return v * v * (3 - 2 * v); }
function mix(a, b, v) { return a + (b - a) * v; }
// How far down the ground is at x.
function ground(hill, x) {
    var in_ = ((x % LAP) + LAP) % LAP, far = Math.min(in_, LAP - in_), a = TAU * x / LAP;
    return LINE - hill * smooth(135, 260, far) * (0.55 * Math.sin(2 * a + 1.6) + 0.45 * Math.sin(5 * a + 0.5));
}

function start(name) {
    var w = { name: name, plan: PLANS[name], phase: 0, first: 0, second: RIDE * LAP, x: 0, y: LINE, fall: 0, v: 0, t: 0, lean: 0, gone: 0, age: 0, air: 0, cam: 0, car: MOUNT };
    w.x = STOPS[w.plan.stops[0]][0] - 120;          // it comes walking
    w.phase = 4; w.first = -LAP; w.second = -LAP; w.next = 0;
    w.cam = -180;
    return w;
}
// Where the middle of the first and of the second stop is now.
function stands(w) { return [w.phase === 4 ? w.next : w.first, w.second]; }

// Phases: 0 at the first stop, 1 walks to what it rides, 2 rides, 3 walks to the second stop and is there (t > 0), 4 walks on.
function step(w, dt) {
    var hill = w.plan.hill, a = STOPS[w.plan.stops[0]], b = STOPS[w.plan.stops[1]], to, goal = 0, middle = null;
    w.age += dt;
    if (w.phase === 0) {
        w.t += dt; middle = w.first;
        if (w.t > a[1]) { w.phase = 1; w.t = 0; }
    } else if (w.phase === 1) {
        to = w.first + MOUNT; goal = WALK;
        if (w.x >= to - 1) { w.phase = 2; w.t = 0; w.x = to; }
    } else if (w.phase === 2) {
        w.t += dt;
        to = w.second - LEAVE;
        goal = Math.min(w.plan.fast, 30 + Math.max(0, to - w.x) * 0.9);
        if (w.t < 0.9) goal = 0;                    // it gets on
        if (w.x >= to - 2) { w.phase = 3; w.t = 0; }
    } else if (w.phase === 3) {
        to = w.second + b[0]; middle = w.second;
        if (w.t > 0) { w.t += dt; if (w.t > b[1]) { w.phase = 4; w.t = 0; w.next = w.second + LAP; } }
        else if (w.x >= to - 1) { w.x = to; w.t = dt; }
        else goal = WALK;
    } else {
        to = w.next + a[0]; goal = WALK;
        if (w.cam - w.car > 90 || w.car < w.next - LAP * 2) w.car = w.next + MOUNT;     // what it rides waits there, once it is out of sight here
        if (w.x > w.next - 190) middle = w.next;
        if (w.x >= to - 1) { w.x = to; w.phase = 0; w.t = 0; w.first = w.next; w.second = w.first + RIDE * LAP; w.car = w.first + MOUNT; middle = w.first; }
    }
    w.v += (goal - w.v) * Math.min(1, dt * (w.phase === 2 ? 1.6 : 7));
    if (goal === 0 && w.v < 2) w.v = 0;
    w.x += w.v * dt;
    w.gone = (w.gone + w.v * dt / 46) % 1;
    // The ground carries it, and when it rides fast over a hill, it flies for a moment.
    var floor = ground(hill, w.x), slope = (ground(hill, w.x + 6) - ground(hill, w.x - 6)) / 12;
    if (w.phase === 2 && w.v > 60) { w.fall += PULL * dt; w.y += w.fall * dt; if (w.y >= floor) { w.y = floor; w.fall = slope * w.v; } }
    else { w.y = floor; w.fall = 0; }
    w.air += ((w.y < floor - 3 ? 1 : 0) - w.air) * Math.min(1, dt * 8);
    w.lean += ((w.phase === 2 ? Math.atan(slope) * (1 - 0.6 * w.air) : 0) - w.lean) * Math.min(1, dt * 9);
    if (w.phase === 2) w.car = w.x;
    // At a stop its middle is in the middle of the screen; on the way the lizard is a little left of it, and more so when it is fast.
    var want = middle !== null ? middle - 180 : w.x - 165 + w.v * 0.28;
    w.camv = w.camv || 0;
    var pull = (want - w.cam) * 5 + (w.v * (middle !== null ? 0 : 1) - w.camv) * 4.5;
    w.camv += pull * dt; w.cam += w.camv * dt;
    return w;
}

// ---------------------------------------------------------------- how it holds itself
// A figure that looks to the right, its feet at 0, 0. hands and feet: the near one, then the far one.
function standing(age) {
    var breath = Math.sin(age * 2) * 0.6;
    return { hip: [-4, -25], chest: [2, -43 + breath], head: [10, -61 + breath], tail: [-22, -15, -45, -10 + 3 * Math.sin(age * 1.3)], hands: [7, -27, 10, -28], feet: [-3, 0, 5, 0],
             look: 0, face: 1, turn: 0, up: 0, side: 0, blink: age % 4.3 < 0.16 ? 0.1 : 1 };
}
function walking(gone, age) {
    var p = standing(age), i, f;
    for (i = 0; i < 2; i++) {
        f = (gone + i * 0.5) % 1;
        p.feet[2 * i] = -1 + (f < 0.5 ? 11.5 - 46 * f : -11.5 + 46 * (f - 0.5));
        p.feet[2 * i + 1] = f < 0.5 ? 0 : -7 * Math.sin((f - 0.5) * TAU);
        p.hands[2 * i] = 4 - 11 * Math.cos(f * TAU); p.hands[2 * i + 1] = -28 - 3 * Math.abs(Math.cos(f * TAU));
    }
    var bob = 1.4 * Math.cos(gone * 2 * TAU);
    p.hip[1] += bob; p.chest[1] += bob; p.head[1] += bob * 0.6; p.tail[3] += 3 * Math.sin(gone * TAU); p.tail[1] += bob;
    return p;
}
function sitting(age, high) {       // on something that is `high` above the ground
    var p = standing(age);
    p.hip = [-6, -high - 6]; p.chest = [-1, -high - 25]; p.head = [7, -high - 43]; p.tail = [-26, -high * 0.6 - 2, -46, -4 + 2 * Math.sin(age * 1.1)];
    p.feet = [15, 0, 20, 0]; p.hands = [12, -high - 12, 15, -high - 13];
    return p;
}
function curled(out) {              // small enough for a pile of leaves; `out`, 0 to 1: how far the head looks out of it
    var p = standing(0);
    p.hip = [-8, -9]; p.chest = [5, -11 - 18 * out]; p.head = [11, -12 - 35 * out]; p.tail = [-24, -7, -14, -4]; p.hands = [14, -5, 16, -5]; p.feet = [-2, 0, 2, 0];
    return p;
}
function blend(a, b, v) {
    ["hip", "chest", "head", "tail", "hands", "feet"].forEach(function (part) { a[part] = a[part].map(function (x, i) { return mix(x, b[part][i], v); }); });
    return a;
}
function put(x, y, r, s) { return { x: x, y: y, r: r || 0, s: s === undefined ? 1 : s }; }

// What it does: each is given t, the seconds since it began, and changes the figure and the things (x from the middle of the stop,
// y from the ground). `k` is how large the lizard is.
var K = 1.2;
var DOES = {
    hoop: function (t, age, me, out) {          // it bounces the ball, throws it, and it comes back
        var p = standing(age), u = t % 7, h;
        if (u < 3) {                            // bounces
            h = Math.abs(Math.cos(u * 1.5 * Math.PI)); p.hands[0] = 20; p.hands[1] = -24 - 6 * h; p.head[1] += 1.5 * (1 - h);
            out.ball = put(me + 24, -9 - 20 * h, u * 90);
        } else if (u < 3.7) {                   // bends its knees, and holds it up
            h = smooth(3, 3.5, u); p.hip[1] += 6 * Math.sin(h * Math.PI); p.chest[1] += 6 * Math.sin(h * Math.PI); p.hands = [mix(20, 13, h), mix(-24, -76, h), mix(12, 17, h), mix(-26, -74, h)];
            p.look = -0.3 * h; out.ball = put(me + 24 - 6 * h, mix(-29, -98, h), 0);
        } else if (u < 4.7) {                   // it flies
            h = u - 3.7; p.up = 10 * Math.sin(Math.min(1, h * 2) * Math.PI); p.hands = [16, -78, 20, -74]; p.look = -0.4;
            out.ball = put(mix(me + 18, 64, h), mix(-98, -142, h) - 62 * 4 * h * (1 - h) * 0.8, h * 400);
        } else if (u < 5.3) { h = (u - 4.7) / 0.6; p.hands = [12, -74, 2, -76]; p.up = 7 * Math.abs(Math.sin(u * 9)); out.ball = put(64, mix(-142, -9, h * h), 400 + h * 90); }
        else { h = (u - 5.3) / 1.7; p.hands[0] = mix(12, 20, h); p.hands[1] = mix(-60, -30, h); out.ball = put(mix(64, me + 24, h), -9 - 46 * (1 - h) * Math.abs(Math.sin(h * 2.5 * Math.PI)) - 20 * smooth(0.8, 1, h), 490 - h * 500); }
        return p;
    },
    bask: function (t, age, me, out) {          // flat on a warm rock, in sunglasses
        var p = standing(age), h = smooth(0, 1.2, t), b = Math.sin(age * 1.2);
        p.hip = [mix(-4, -10, h), mix(-25, -37, h)]; p.chest = [mix(2, 13, h), mix(-43, -40 - b, h)]; p.head = [mix(10, 31, h), mix(-61, -50 - b * 0.6, h)];
        p.tail = [mix(-22, -34, h), mix(-15, -35, h), mix(-45, -54, h), mix(-10, -15 + 3 * b, h)];
        p.feet = [mix(-3, -24, h), mix(0, -33, h), mix(5, -19, h), mix(0, -50 + 4 * Math.sin(age * 3), h)]; p.hands = [mix(7, 25, h), mix(-27, -31, h), mix(10, 32, h), mix(-28, -32, h)];
        p.look = -0.12 * h; out.shade = put(me, 0, 0, 1 - h);
        if (h > 0.9) out.shades = put(me + (p.head[0] + 4) * K, (p.head[1] - 4.5) * K, -5);
        return p;
    },
    goal: function (t, age, me, out) {          // three times up with the foot, and then a shot
        var p = standing(age), u = t % 7.5, h, hop;
        p.hands = [-9, -36, 17, -38];
        if (u < 3.6) { hop = u / 0.9; h = hop % 1; p.feet[0] = mix(4, 13, Math.pow(Math.abs(2 * h - 1), 4)); p.feet[1] = -11 * Math.pow(Math.abs(2 * h - 1), 4); p.look = -0.15; out.ball = put(me + 19, -22 - 44 * 4 * h * (1 - h), u * 200); }
        else if (u < 4.3) { h = (u - 3.6) / 0.7; out.ball = put(me + 19 + 3 * h, mix(-22, -9, h * h), 720); p.feet[0] = mix(4, -17, h); p.feet[1] = -7 * h; p.chest[0] -= 2 * h; }
        else if (u < 5) { h = (u - 4.3) / 0.7; p.feet[0] = mix(20, 0, h); p.feet[1] = mix(-16, 0, h); out.ball = put(mix(me + 22, 92, 1 - (1 - h) * (1 - h)), -9 - 44 * Math.sin(h * 2.2), 720 + h * 700); }
        else { h = (u - 5) / 2.5; p.hands = h < 0.6 ? [3, -74, 13, -74] : p.hands; p.up = h < 0.5 ? 9 * Math.abs(Math.sin(h * 4 * Math.PI)) : 0;
               out.ball = put(h < 0.25 ? 92 : mix(92, me + 19, smooth(0.25, 1, h)), h < 0.15 ? mix(-45, -9, h / 0.15) : -9 - 13 * smooth(0.93, 1, h), 1420 - smooth(0.25, 1, h) * 800); }
        return p;
    },
    mushroom: function (t, age, me, out) {      // jumps on it, and every third time it turns over
        var p = standing(age), n = t / 1.25, h = n % 1, high = 4 * h * (1 - h), soft = Math.max(0, 1 - high * 6), third = Math.floor(n) % 3 === 2;
        p.up = 47 + 74 * high - 7 * soft;
        p.hip[1] += 5 * soft; p.chest[1] += 7 * soft; p.head[1] += 8 * soft;
        p.feet = high > 0.15 ? [-6, -7, 9, -6] : [-5, 0, 7, 0]; p.hands = [mix(-11, -9, high), mix(-32, -66, high), mix(19, 23, high), mix(-32, -64, high)];
        if (third) { p.turn = TAU * smooth(0.12, 0.88, h); p.feet = [2, -14, 9, -13]; p.hands = [10, -24, 13, -24]; }
        out.cap = put(0, -27 + 5 * soft, 0); out.shade = put(0, 0, 0, 0);
        return p;
    },
    porch: function (t, age, me, out) {         // banjo on the steps, and the foot beats time
        var p = sitting(age, 21), beat = Math.abs(Math.sin(age * 3.4));
        p.feet[0] = 14; p.feet[2] = 20; p.feet[3] = -4 * beat; p.head[0] += 1.6 * Math.sin(age * 3.4); p.look = -0.1 + 0.09 * Math.sin(age * 3.4); p.up = 0;
        out.shade = put(me, 0, 0, 0);
        p.hands = [5 + 3 * Math.sin(age * 13.6), -32, 24 + 3 * Math.sin(age * 1.7), -45];
        out.banjo = put(me + 14 * K, -39 * K, -24);
        var n = age % 2.4 / 2.4; out.note = put(me + 34 + 20 * n + 5 * Math.sin(n * 9), -72 - 44 * n, 12 * Math.sin(n * 9), Math.sin(n * Math.PI));
        return p;
    },
    shower: function (t, age, me, out) {        // under the rain pipe, with a brush
        var p = standing(age), rub = Math.sin(age * 6);
        p.head[1] -= 1; p.look = -0.35; p.hands = [-10 + 3 * rub, -47 + 8 * rub, 14, -52 - 6 * rub]; p.hip[0] += 1.5 * rub; p.feet[2] = 7;
        out.brush = put(me - 15 * K, (-42 + 8 * rub) * K, 70 + 9 * rub); out.water = put(8, -61, 0);
        var n = age % 3 / 3; out.suds = put(me - 8 + 5 * Math.sin(n * 8), -58 - 46 * n, 60 * n, 0.5 + 0.5 * n); out.foam = put(me + 8 * K, -72 * K, 0);
        return p;
    },
    cocoa: function (t, age, me, out) {         // a hot cup in front of the ice house
        var p = sitting(age, 14), u = t % 8, h = smooth(0, 0.7, u) - smooth(2.2, 3, u);
        p.hands = [mix(17, 19, h), mix(-28, -52, h), mix(20, 21, h), mix(-28, -52, h)]; p.look = -0.22 * h;
        out.mug = put(me + mix(22, 23.5, h) * K, mix(-31, -56, h) * K, -32 * h);
        var n = age % 2.6 / 2.6; out.steam = put(out.mug.x + 4 * Math.sin(n * 6), out.mug.y - 14 - 20 * n, 0, Math.sin(n * Math.PI));
        out.scarf = put(me + 4 * K, -43 * K, 0);
        return p;
    },
    ice: function (t, age, me, out) {           // glides to and fro, and spins at each end
        var p = standing(age), u = t % 10, half = u % 5, there = u < 5 ? 1 : -1, h = smooth(0, 3.4, half), spin = half > 3.4;
        p.side = there * mix(-66, 66, h) * smooth(0, 1.5, t); p.face = there;
        if (spin) { p.face = Math.cos((half - 3.4) / 1.6 * 5 * Math.PI) * there; p.hands = [2, -78, 8, -78]; p.feet = [1, 0, 4, -15]; p.tail = [-16, -12, -27, -24]; }
        else { p.chest[0] += 5; p.head[0] += 9; p.hands = [-13, -47, 23, -44]; p.feet = [2, 0, -24, -14 - 3 * Math.sin(half * 2)]; p.tail[1] = -27; p.tail[3] = -33; }
        return p;
    },
    leaves: function (t, age, me, out) {        // a run, a jump, and it is gone; then it looks out
        var u = t % 9, p, h;
        if (u < 1.5) { p = walking(u * 1.9 % 1, age); p.side = 62 * u / 1.5; }
        else if (u < 2.4) { h = (u - 1.5) / 0.9; p = blend(standing(age), curled(0), smooth(0, 0.5, h)); p.side = mix(62, 126, h); p.up = 62 * 4 * h * (1 - h); p.turn = TAU * smooth(0.1, 0.95, h); }
        else if (u < 7) { p = curled(smooth(3.4, 3.9, u) - smooth(6.3, 6.8, u)); p.side = 126; p.face = u > 5 ? -1 : 1; p.blink = standing(age).blink; }
        else { h = (u - 7) / 2; p = blend(curled(0), walking((1 - h) * 2.4 % 1, age), smooth(0, 0.2, h)); p.side = mix(126, 0, smooth(0.1, 1, h)); p.face = -1; }
        h = u - 2.3; out.burst = put(34, -36 - 34 * smooth(0, 0.5, h) + 46 * smooth(0.4, 1.8, h), 25 * h, h > 0 && h < 1.8 ? 0.5 + 0.5 * smooth(0, 0.5, h) : 0);
        out.pile = put(34, -19 + 3 * (smooth(2.2, 2.4, u) - smooth(2.4, 2.9, u)), 0);
        return p;
    },
    golf: function (t, age, me, out) {          // a putt against the wind: it rolls in, and the wind has it back
        var p = standing(age), u = t % 9, swing, h;
        p.chest[0] += 5; p.head[0] += 7; p.head[1] += 3; p.look = 0.35;
        swing = u < 2 ? 0.25 * Math.sin(u * 5) : u < 2.6 ? -0.9 * smooth(2, 2.6, u) : u < 2.8 ? mix(-0.9, 0.7, (u - 2.6) / 0.2) : 0.7 * (1 - smooth(3.4, 4, u));
        p.hands = [13 + 4 * swing, -27, 15 + 4 * swing, -30];
        out.club = put(me + (14 + 4 * swing) * K - 15 * Math.sin(-swing), -17 * K, -swing * 42);
        if (u < 2.72) out.ball = put(me + 24, -3.5, 0);
        else if (u < 4.6) { h = (u - 2.72) / 1.88; out.ball = put(mix(me + 24, 72, 1 - (1 - h) * (1 - h)), -3.5 + 6 * smooth(0.95, 1, h), 300 * h); p.look = 0; }
        else if (u < 5.8) { out.ball = put(72, 9, 0, 0); p.hands = [4, -74, 13, -74]; p.up = 8 * Math.abs(Math.sin(u * 7)); p.look = -0.1; }
        else { h = (u - 5.8) / 3.2; out.ball = put(mix(72, me + 24, smooth(0, 1, h)), -3.5 - 30 * Math.max(0, 1 - h * 4) * Math.sin(Math.min(1, h * 4) * Math.PI), -900 * h); p.look = 0.1; if (h < 0.6) p.hands = [-8, -40, 4, -62]; }
        return p;
    },
    camp: function (t, age, me, out) {          // at the fire, with a pepper on a stick
        var p = sitting(age, 15), u = t % 12, h = smooth(8, 8.8, u) - smooth(10.6, 11.4, u);
        p.hands = [mix(19, 16, h), mix(-25, -44, h), mix(22, 19, h), mix(-26, -45, h)]; p.look = mix(0.1, -0.05, h);
        out.stick = put(me + mix(39, 30, h) * K, mix(-26, -53, h) * K, mix(2, -24, h) + Math.sin(age * 1.5) * 1.5);
        out.flame = put(4, -20, 3 * Math.sin(age * 5), 0.92 + 0.1 * Math.sin(age * 9) + 0.06 * Math.sin(age * 23)); out.glow = put(4, -24, 0, 1 + 0.05 * Math.sin(age * 7));
        return p;
    },
    sleep: function (t, age, me, out) {         // in the sleeping bag, and only the tail and the head look out
        var p = standing(age), b = Math.sin(age * 1.1);
        p.hip = [-8, -12]; p.chest = [14, -12 - b]; p.head = [36, -15 - b * 0.7]; p.tail = [-34, -9, -56, -11 + 3 * Math.sin(age * 0.7)]; p.feet = [-22, -7, -20, -7]; p.hands = [22, -9, 24, -9];
        p.look = 0.06; p.blink = 0.08;
        out.bag = put(me + 3 * K, (-12 - b * 0.4) * K, 0);
        var n = age % 4 / 4; out.zzz = put(me + 58 + 14 * n, -32 - 34 * n, 10 * Math.sin(n * 7), Math.sin(n * Math.PI));
        return p;
    }
};
var RIDES = {
    skate: function (w, p) { var push = w.v < 140 && w.t > 0.9 ? w.t * 1.5 % 1 : -1; p.hip = [-7, -24]; p.chest = [0, -41]; p.head = [10, -57]; p.hands = [-17, -43, 22, -44]; p.feet = [-10, 0, 11, 0]; p.tail = [-27, -22, -50, -26 + 4 * Math.sin(w.age * 7)];
             if (push >= 0 && w.air < 0.1) { p.feet[0] = mix(4, -26, push); p.feet[1] = push < 0.7 ? 8 : -3; } p.up = 9; },
    unicycle: function (w, p) { var r = w.x / 17, f = Math.sin(w.age * 3); p.hip = [0, -26]; p.chest = [2 + 2 * f, -45]; p.head = [9 + 2 * f, -63]; p.hands = [-16 - 2 * f, -50 + 5 * f, 22 - 2 * f, -50 - 5 * f]; p.tail = [-19, -18, -42, -22 + 4 * f];
             p.feet = [7 * Math.cos(r), 2 + 7 * Math.sin(r), -7 * Math.cos(r), 2 - 7 * Math.sin(r)]; p.up = 19; },
    tub: function (w, p) { p.hip = [-8, -15]; p.chest = [-3, -33]; p.head = [6, -51]; p.hands = [17, -36, 20, -37]; p.feet = [8, -14, 10, -14]; p.tail = [-27, -34, -45, -46 + 4 * Math.sin(w.age * 3)]; },
    sled: function (w, p) { var a = w.air; p.hip = [-12, -13]; p.chest = [-9, -32]; p.head = [0, -49]; p.feet = [17, -10, 20, -10]; p.hands = [mix(12, -3, a), mix(-22, -74, a), mix(14, 9, a), mix(-23, -75, a)]; p.tail = [-34, -17 - 10 * a, -57, -20 - 14 * a + 4 * Math.sin(w.age * 11)]; },
    sail: function (w, p) { p.hip = [-15, -15]; p.chest = [-15, -34]; p.head = [-8, -52]; p.feet = [10, -12, 13, -12]; p.hands = [1, -30, 4, -32]; p.tail = [-36, -17, -58, -22 + 5 * Math.sin(w.age * 8)]; },
    van: function (w, p) { p.hip = [17, -23]; p.chest = [21, -36]; p.head = [27, -49]; p.feet = [24, -20, 26, -20]; p.hands = [33, -36, 34, -36]; p.tail = [4, -22, -12, -22]; }
};

// The figure and all things as they are now, in the world: figure { ..., x, y }, things { name: {x, y, r, s} }.
function look(w) {
    var things = {}, name = "", middle = 0, p, hill = w.plan.hill, id, out = {};
    if (w.phase === 0) { name = w.plan.stops[0]; middle = w.first; }
    else if (w.phase === 3 && w.t > 0) { name = w.plan.stops[1]; middle = w.second; }
    if (name) {
        p = DOES[name](w.t, w.age, STOPS[name][0], out);
        p.x = middle + STOPS[name][0] + p.side; p.y = ground(hill, p.x) - p.up;
        p.x -= 32 * K * Math.sin(p.turn); p.y -= 32 * K * (1 - Math.cos(p.turn));      // it turns over around its middle
        for (id in out) { out[id].x += middle; out[id].y += LINE; things[id] = out[id]; }
    } else if (w.phase === 2) {
        p = standing(w.age); RIDES[w.plan.ride](w, p); p.x = w.x; p.y = w.y; p.turn = w.lean;
        // up: how high the feet are on it
        p.x += p.up * K * Math.sin(w.lean); p.y -= p.up * K * Math.cos(w.lean);
    } else {
        p = w.v > 4 ? walking(w.gone, w.age) : standing(w.age);
        p.x = w.x; p.y = w.y;
    }
    things.car = { x: w.car, y: w.phase === 2 ? w.y : ground(hill, w.car), r: w.phase === 2 ? w.lean * 57.3 : 0, s: 1 };
    if (!things.shade) things.shade = { x: p.x, y: ground(hill, p.x), r: 0, s: Math.max(0.35, 1 - Math.max(0, ground(hill, p.x) - p.y) / 190) };
    return { figure: p, things: things };
}
// What lies at a stop while the lizard is not there: x from the middle, y from the ground.
var REST = {
    hoop: { ball: [-28, -9] }, goal: { ball: [-59, -9] }, mushroom: { cap: [0, -27] }, leaves: { pile: [34, -19] }, golf: { ball: [-38, -3.5] },
    camp: { flame: [4, -20], glow: [4, -24] }, shower: { water: [8, -61] }, sleep: { bag: [-16, -14] }
};
function resting(w, id) {
    var at = stands(w), i, rest;
    for (i = 0; i < 2; i++) { rest = REST[w.plan.stops[i]]; if (rest && rest[id]) return put(at[i] + rest[id][0], LINE + rest[id][1]); }
    return null;
}
