// The places behind the lizard, painted once when the weather changes (SaverLizard.qml) and then only shown.
// All in units of 1/360 of the screen's width; the screen is about 640 high. Plain canvas calls that Qt and a browser both have.
var TAU = 6.28319;
// Which place is shown in each weather of Home Assistant. At night a dry sky is the night, whatever its clouds.
var WEATHER = {
    "sunny": "sunny", "clear-night": "night", "partlycloudy": "cloudy", "cloudy": "cloudy", "fog": "cloudy", "exceptional": "cloudy",
    "rainy": "rainy", "pouring": "rainy", "lightning": "rainy", "lightning-rainy": "rainy", "hail": "rainy",
    "snowy": "snowy", "snowy-rainy": "snowy", "windy": "windy", "windy-variant": "windy"
};
function scene(weather, sun) {
    var name = WEATHER.hasOwnProperty(weather) ? WEATHER[weather] : "cloudy";       // not known: nothing that says much
    return sun === "below_horizon" && name !== "rainy" && name !== "snowy" ? "night" : name;
}
var SCENES = {
    sunny:  { sky: ["#3f9fc4", "#9fd3cf", "#f3dfae"], cloud: "#fdf6e6", clouds: 3,  cloudy: [95, 215], sun: true },
    cloudy: { sky: ["#6f8fa6", "#a3b9c2", "#d5dad0"], cloud: "#eef1f0", clouds: 6,  cloudy: [70, 165] },
    rainy:  { sky: ["#1d2a38", "#2f4353", "#4b6168"], cloud: "#46586a", clouds: 8,  cloudy: [40, 105], field: "rain" },
    snowy:  { sky: ["#6f86a6", "#a9bbd0", "#dbe4ec"], cloud: "#cfd9e4", clouds: 3,  cloudy: [60, 130], field: "snow" },
    windy:  { sky: ["#4d8fb0", "#8fc0c8", "#e6e3c4"], cloud: "#f4f6f2", clouds: 34, cloudy: [60, 150], field: "leaves", mills: true },
    night:  { sky: ["#070b20", "#141b3f", "#33305c"], cloud: "#232a52", clouds: 2,  cloudy: [200, 250], field: "stars" }
};

function fall(c, y0, y1, colors) {
    var g = c.createLinearGradient(0, y0, 0, y1);
    for (var i = 0; i < colors.length; i++) g.addColorStop(i / (colors.length - 1), colors[i]);
    return g;
}
function disc(c, x, y, r, color) { c.fillStyle = color; c.beginPath(); c.arc(x, y, r, 0, TAU, false); c.closePath(); c.fill(); }
function line(c, points, wide, color) {
    c.strokeStyle = color; c.lineWidth = wide; c.lineCap = "round"; c.lineJoin = "round"; c.beginPath(); c.moveTo(points[0], points[1]);
    for (var i = 2; i < points.length; i += 2) c.lineTo(points[i], points[i + 1]);
    c.stroke();
}
function shape(c, points, color) {
    c.fillStyle = color; c.beginPath(); c.moveTo(points[0], points[1]);
    for (var i = 2; i < points.length; i += 2) c.lineTo(points[i], points[i + 1]);
    c.closePath(); c.fill();
}
// A row of hills: where its top is at x, and all below it filled.
function ridge(y, high, seed) { return function (x) { return y - high * (0.6 * Math.sin(x / 61 + seed) + 0.3 * Math.sin(x / 27 + seed * 2.7) + 0.1 * Math.sin(x / 11 + seed * 5)); }; }
function hills(c, top, colors, from, to) {
    c.fillStyle = fall(c, from, to, colors); c.beginPath(); c.moveTo(-5, 720);
    for (var x = -5; x <= 366; x += 3) c.lineTo(x, top(x));
    c.lineTo(366, 720); c.closePath(); c.fill();
}
function shadow(c, x, y, w, color) { c.save(); c.translate(x, y); c.scale(1, 0.18); disc(c, 0, 0, w, color); c.restore(); }

function cactus(c, x, y, h, color, light, flower) {
    var w = h * 0.17, a = w * 0.72;
    shadow(c, x + h * 0.12, y, h * 0.34, "rgba(40,20,30,0.25)");
    line(c, [x, y, x, y - h], w, color);
    line(c, [x, y - h * 0.38, x - h * 0.27, y - h * 0.38, x - h * 0.27, y - h * 0.68], a, color);
    line(c, [x, y - h * 0.26, x + h * 0.25, y - h * 0.26, x + h * 0.25, y - h * 0.52], a, color);
    line(c, [x - w * 0.2, y - h * 0.05, x - w * 0.2, y - h * 0.98], w * 0.12, light);
    line(c, [x + w * 0.16, y - h * 0.05, x + w * 0.16, y - h * 0.98], w * 0.1, light);
    line(c, [x - h * 0.29, y - h * 0.42, x - h * 0.29, y - h * 0.67], w * 0.1, light);
    line(c, [x + h * 0.235, y - h * 0.3, x + h * 0.235, y - h * 0.51], w * 0.1, light);
    if (flower) { disc(c, x - w * 0.22, y - h - w * 0.45, w * 0.24, flower); disc(c, x + w * 0.22, y - h - w * 0.45, w * 0.24, flower);
                  disc(c, x, y - h - w * 0.68, w * 0.24, flower); disc(c, x, y - h - w * 0.45, w * 0.15, "#ffe08a"); }
}
function mesa(c, x, y, w, h, color, light, dark) {
    shape(c, [x - w * 0.62, y, x - w * 0.46, y - h * 0.55, x - w * 0.4, y - h, x + w * 0.36, y - h, x + w * 0.44, y - h * 0.5, x + w * 0.62, y], color);
    shape(c, [x + w * 0.1, y - h, x + w * 0.36, y - h, x + w * 0.44, y - h * 0.5, x + w * 0.62, y, x + w * 0.2, y], dark);
    for (var i = 1; i < 4; i++) line(c, [x - w * [0.41, 0.435, 0.475][i - 1], y - h * (1 - 0.2 * i), x + w * [0.375, 0.405, 0.45][i - 1], y - h * (1 - 0.2 * i)], h * 0.03, light);
}
function rock(c, x, y, w, color, light) {
    shape(c, [x - w, y, x - w * 0.8, y - w * 0.5, x - w * 0.25, y - w * 0.8, x + w * 0.5, y - w * 0.62, x + w, y - w * 0.1, x + w * 0.9, y + 1], color);
    shape(c, [x - w * 0.8, y - w * 0.5, x - w * 0.25, y - w * 0.8, x + w * 0.5, y - w * 0.62, x + w * 0.05, y - w * 0.45], light);
}
function tree(c, x, y, h, dark, color, light, bend) {
    line(c, [x, y, x + bend * 0.3, y - h * 0.3, x + bend, y - h * 0.62], h * 0.07, "#5a4136");
    var t = x + bend;
    disc(c, t - h * 0.2, y - h * 0.58, h * 0.19, dark); disc(c, t + h * 0.2, y - h * 0.57, h * 0.19, dark); disc(c, t + bend * 0.3, y - h * 0.72, h * 0.27, color);
    disc(c, t - h * 0.07 + bend * 0.3, y - h * 0.8, h * 0.13, light);
}
function pine(c, x, y, h, color, side, snow) {
    c.fillStyle = "#4a3a38"; c.fillRect(x - h * 0.035, y - h * 0.14, h * 0.07, h * 0.15);
    for (var i = 0; i < 3; i++) {
        var low = y - h * (0.1 + 0.25 * i), top = low - h * 0.42, w = h * (0.29 - 0.065 * i);
        shape(c, [x - w, low, x, top, x + w, low], color);
        shape(c, [x, top, x + w, low, x + w * 0.15, low], side);
        if (snow) shape(c, [x, top, x - w * 0.55, top + h * 0.231, x - w * 0.25, top + h * 0.19, x - w * 0.05, top + h * 0.24, x + w * 0.2, top + h * 0.185, x + w * 0.52, top + h * 0.22], snow);
    }
}
function cabin(c, x, y, w, wall, roof, glow, door) {
    var h = w * 0.55;
    c.fillStyle = wall; c.fillRect(x - w / 2, y - h, w, h);
    c.fillStyle = roof; c.fillRect(x + w * 0.2, y - h - w * 0.5, w * 0.12, w * 0.35);
    shape(c, [x - w * 0.64, y - h, x, y - h - w * 0.45, x + w * 0.64, y - h], roof);
    for (var i = 4; i > 0; i--) disc(c, x - w * 0.18, y - h * 0.5, w * 0.16 * i, "rgba(255,196,96,0.10)");
    c.fillStyle = glow; c.fillRect(x - w * 0.3, y - h * 0.72, w * 0.24, w * 0.24);
    c.fillStyle = wall; c.fillRect(x - w * 0.19, y - h * 0.72, w * 0.02, w * 0.24); c.fillRect(x - w * 0.3, y - h * 0.72 + w * 0.11, w * 0.24, w * 0.02);
    c.fillStyle = door || roof; c.fillRect(x + w * 0.1, y - h * 0.72, w * 0.2, h * 0.72);
}
function grass(c, top, color, step, high, lean) {
    for (var x = -2, i = 0; x < 364; x += step, i++) { var h = high * (0.6 + 0.4 * Math.sin(i * 2.4)), y = top(x) + 2; line(c, [x, y, x + lean * h * 0.5, y - h * 0.6, x + lean * h, y - h], 1.3, color); }
}
function mill(c, x, y, h) { shape(c, [x - h * 0.022, y, x - h * 0.01, y - h, x + h * 0.01, y - h, x + h * 0.022, y], "#eef0ea"); shape(c, [x, y, x, y - h, x + h * 0.01, y - h, x + h * 0.022, y], "#c3cccb"); }
// Where the wings turn: [x, y, how long they are].
var MILLS = [[92, 268, 50], [262, 312, 34]];

function paint(c, name, w, h) {
    var u = w / 360, high = h / u, s = SCENES[name], a, b, d, i;
    c.save(); c.scale(u, u); c.translate(0, high - 640);      // the ground stands at the lower edge, whatever the height
    c.fillStyle = fall(c, 640 - high, 450, s.sky); c.fillRect(0, 640 - high, 360, high);
    if (name === "sunny") {
        for (i = 5; i > 0; i--) disc(c, 262, 165, 34 + 13 * i, "rgba(255,240,180,0.13)");
        mesa(c, 84, 424, 150, 92, "#d08a62", "#e0a47a", "#b06f55"); mesa(c, 222, 420, 78, 54, "#d99a72", "#e8b48c", "#bd8064");
        a = ridge(414, 9, 1.0); hills(c, a, ["#ecca8c", "#dba565"], 400, 480);
        b = ridge(456, 15, 3.4); hills(c, b, ["#dda662", "#b8743f"], 440, 540);
        cactus(c, 300, b(300) + 4, 92, "#3f7d5c", "#6fa87c", "#e8607a"); cactus(c, 176, b(176) + 3, 40, "#4f8a68", "#7fb58a", "");
        d = ridge(528, 13, 5.2); hills(c, d, ["#b26a3c", "#5e3226"], 515, 640);
        cactus(c, 52, d(52) + 6, 138, "#2f684d", "#5f9a72", "#f0708a");
        rock(c, 246, d(246) + 6, 26, "#8c5138", "#b9785a"); rock(c, 282, d(282) + 9, 15, "#7c4530", "#a86a4e");
        for (i = 0; i < 26; i++) disc(c, (i * 97) % 360, 560 + (i * 53) % 70, 0.8 + (i % 3) * 0.5, "rgba(255,210,160,0.22)");
    } else if (name === "cloudy") {
        hills(c, ridge(372, 26, 2.2), ["#93aab0", "#a9bcb6"], 340, 440);
        a = ridge(420, 18, 4.1); hills(c, a, ["#86a587", "#6d9170"], 400, 500);
        for (i = 0; i < 7; i++) tree(c, 24 + i * 52 + (i % 2) * 9, a(24 + i * 52) + 3, 26 + (i * 7) % 12, "#54785c", "#638a66", "#7a9f78", 0);
        b = ridge(474, 17, 0.4); hills(c, b, ["#6b9a5f", "#4a7a4d"], 455, 550);
        c.fillStyle = "#cdbb8e"; c.beginPath(); c.moveTo(212, b(212)); c.bezierCurveTo(250, 505, 120, 535, 150, 600); c.lineTo(196, 600); c.bezierCurveTo(160, 545, 268, 510, 221, b(221)); c.closePath(); c.fill();
        tree(c, 306, b(306) + 5, 98, "#3c6a45", "#4b7f50", "#6c9f64", 0); tree(c, 128, b(128) + 4, 52, "#416f49", "#528755", "#74a66a", 0);
        d = ridge(560, 11, 2.9); hills(c, d, ["#3f6c42", "#1f3a2a"], 545, 640); tree(c, 42, d(42) + 8, 150, "#2c5638", "#3a6a43", "#568a56", 0);
        grass(c, d, "#57864f", 9, 11, 0.15);
        for (i = 0; i < 14; i++) disc(c, 100 + (i * 67) % 250, 572 + (i * 31) % 50, 2, i % 3 ? "#f3efd9" : "#f0b95a");
    } else if (name === "rainy") {
        hills(c, ridge(352, 34, 0.7), ["#3b505d", "#435a62"], 310, 430);
        a = ridge(414, 22, 2.6); hills(c, a, ["#2f4a4c", "#28403f"], 390, 480);
        for (i = 0; i < 11; i++) pine(c, 8 + i * 35, a(8 + i * 35) + 4, 34 + (i * 11) % 20, "#233c3e", "#1d3336", "");
        b = ridge(474, 13, 4.9); hills(c, b, ["#2b4a3f", "#1e352f"], 460, 560);
        cabin(c, 238, b(238) + 5, 62, "#4a3a36", "#2a2426", "#ffcf7a"); pine(c, 300, b(300) + 6, 104, "#1c3634", "#162b2b", ""); pine(c, 332, b(332) + 8, 78, "#1f3a37", "#182f2e", "");
        // a pond, with the light of the window in it
        c.save(); c.translate(150, 548); c.scale(1, 0.24); disc(c, 0, 0, 112, "#3c5a68"); disc(c, 6, 10, 98, "#2f4a59"); c.restore();
        for (i = 0; i < 4; i++) line(c, [196 - i * 4, 538 + i * 6, 222 - i * 7, 538 + i * 6], 1.6, "rgba(255,200,110,0.45)");
        d = ridge(590, 9, 1.7); hills(c, d, ["#1c322b", "#0d1917"], 575, 640); grass(c, d, "#2d4d3e", 8, 15, 0.25);
        for (i = 0; i < 6; i++) { line(c, [28 + i * 9, 592, 31 + i * 10, 532 - (i * 17) % 26], 1.8, "#34574a"); line(c, [31 + i * 10, 532 - (i * 17) % 26, 31.6 + i * 10, 518 - (i * 17) % 26], 5, "#6b4a35"); }
    } else if (name === "snowy") {
        shape(c, [-10, 430, 60, 288, 96, 338, 150, 262, 236, 400, 270, 352, 380, 450], "#8fa4bf");
        shape(c, [60, 288, 42, 325, 58, 318, 68, 332, 80, 316], "#f2f6fa"); shape(c, [150, 262, 124, 299, 142, 296, 152, 312, 166, 298, 177, 306], "#f2f6fa");
        a = ridge(414, 14, 3.3); hills(c, a, ["#dfe8f0", "#c3d1e0"], 400, 480);
        for (i = 0; i < 10; i++) pine(c, 12 + i * 38, a(12 + i * 38) + 4, 36 + (i * 13) % 20, "#5d7d8a", "#4f6d7c", "#f4f8fb");
        b = ridge(470, 15, 5.6); hills(c, b, ["#eaf0f6", "#b9c9db"], 455, 560);
        pine(c, 306, b(306) + 7, 128, "#3c6468", "#305357", "#f7fafc"); pine(c, 258, b(258) + 6, 78, "#456f72", "#375d61", "#f7fafc"); cabin(c, 150, b(150) + 5, 50, "#6b4d42", "#f7fafc", "#ffd98a", "#46312c");
        d = ridge(562, 12, 0.9); hills(c, d, ["#d3dfeb", "#7f95b0"], 548, 640); pine(c, 46, d(46) + 9, 172, "#2f5559", "#25464a", "#f7fafc");
        for (i = 0; i < 9; i++) { shadow(c, 150 + i * 19, 585 + (i % 2) * 7 + i * 2, 4.5, "rgba(90,115,150,0.45)"); }
    } else if (name === "windy") {
        hills(c, ridge(392, 20, 1.5), ["#8fb3a4", "#9fbf9c"], 370, 450);
        a = ridge(436, 17, 3.9); hills(c, a, ["#a9b86a", "#8aa457"], 418, 520); mill(c, MILLS[1][0], a(262) + 3, a(262) + 3 - MILLS[1][1]);
        for (i = 0; i < 5; i++) tree(c, 20 + i * 40, a(20 + i * 40) + 3, 24 + (i * 7) % 9, "#66874a", "#789a55", "#93b168", 7);
        b = ridge(488, 15, 0.2); hills(c, b, ["#93a94d", "#66833c"], 470, 570); mill(c, MILLS[0][0], b(92) + 4, b(92) + 4 - MILLS[0][1]);
        tree(c, 288, b(288) + 5, 104, "#8a6a2c", "#b8862f", "#dba945", 26); grass(c, b, "#b3c263", 7, 10, 1.1);
        d = ridge(568, 10, 4.4); hills(c, d, ["#5f7a36", "#2b3c20"], 553, 640); grass(c, d, "#8fa64c", 5, 24, 1.2);
    } else {
        for (i = 6; i > 0; i--) disc(c, 92, 150, 32 + 12 * i, "rgba(200,205,255,0.045)");
        disc(c, 92, 150, 32, "#e9e6d2"); disc(c, 80, 142, 6, "#d3cfbb"); disc(c, 102, 160, 8.5, "#d6d2bd"); disc(c, 100, 136, 3.5, "#d3cfbb"); disc(c, 84, 165, 3.5, "#d6d2bd");
        mesa(c, 262, 424, 150, 104, "#2b2850", "#37335f", "#221f42"); mesa(c, 120, 422, 84, 50, "#302c56", "#3a3664", "#272349");
        a = ridge(416, 9, 1.0); hills(c, a, ["#3b3766", "#2a2750"], 402, 480);
        b = ridge(462, 14, 2.1); hills(c, b, ["#2b2954", "#1b1a3a"], 446, 550);
        cactus(c, 86, b(86) + 4, 88, "#1f2f4a", "#3d5272", ""); cactus(c, 206, b(206) + 3, 42, "#22324e", "#3d5272", "");
        d = ridge(540, 13, 4.0); hills(c, d, ["#1a1938", "#090916"], 526, 640); cactus(c, 304, d(304) + 6, 142, "#14223a", "#33496a", "#8f86d8"); rock(c, 120, d(120) + 6, 24, "#15152e", "#2c2b52");
    }
    c.restore();
}
// The sun, with rays all around; it is turned slowly.
function sun(c, w) {
    var u = w / 150, i; c.save(); c.scale(u, u); c.translate(75, 75);
    for (i = 0; i < 12; i++) { c.save(); c.rotate(i * TAU / 12); shape(c, i % 2 ? [-5, -41, 0, -58, 5, -41] : [-6, -41, 0, -70, 6, -41], "#ffd766"); c.restore(); }
    disc(c, 0, 0, 36, "#ffd766"); disc(c, 0, 0, 31, "#ffe593"); c.restore();
}
function cloud(c, w, color) {
    var u = w / 150, all = [[38, 40, 20], [62, 28, 24], [90, 32, 21], [112, 42, 17], [24, 47, 12], [128, 48, 10]], i;
    c.save(); c.scale(u, u); c.fillStyle = color; for (i = 0; i < all.length; i++) disc(c, all[i][0], all[i][1], all[i][2], color);
    c.fillRect(24, 42, 104, 17); disc(c, 24, 50, 9, color); disc(c, 128, 51, 8, color); c.restore();
}
// The three wings of a windmill, around the middle.
function wings(c, w) {
    var u = w / 100, i; c.save(); c.scale(u, u); c.translate(50, 50);
    for (i = 0; i < 3; i++) { c.save(); c.rotate(i * TAU / 3); shape(c, [-1.2, 0, -4.2, -12, -0.6, -49, 1.4, 0], "#f6f7f2"); shape(c, [0, 0, -0.9, -14, -0.6, -49, 1.4, 0], "#cfd6d4"); c.restore(); }
    disc(c, 0, 0, 3.4, "#dfe4e1"); c.restore();
}

// ---------------------------------------------------------------- the lizard's trips (SaverLizardTrip.qml, LizardTrip.js)
// Three strips of land that go by at different speeds. Each repeats every 720 units and is painted in two halves of 360,
// so nothing is painted while they move. From the top of each strip's picture to its lower edge, in units of the place above.
var STRIPS = { far: [235, 480], mid: [285, 545], near: [250, 640] };
// Like ridge(), but the same again after 720 units.
function range(y, high, seed) { return function (x) { var a = x * TAU / 720; return y - high * (0.5 * Math.sin(2 * a + seed) + 0.35 * Math.sin(5 * a + seed * 2.7) + 0.15 * Math.sin(11 * a + seed * 5)); }; }
var LAND = {
    sunny:  { far: ["#dba07c", "#e9bf92"], mid: ["#dda662", "#c98750"], near: ["#c07a48", "#6a3a2a"], edge: "#d89a62" },
    cloudy: { far: ["#9ab2ae", "#a9bfae"], mid: ["#7fa377", "#658c62"], near: ["#5d8e55", "#24432e"], edge: "#7fae6c" },
    rainy:  { far: ["#3b505d", "#40575f"], mid: ["#2f4a4c", "#263d3c"], near: ["#2d4c41", "#0f1d1a"], edge: "#45695a" },
    snowy:  { far: ["#a3b6cf", "#c9d6e4"], mid: ["#dbe5ee", "#c0cfdf"], near: ["#f0f5f9", "#8ea3bd"], edge: "#ffffff" },
    windy:  { far: ["#9fbfae", "#b0c9a4"], mid: ["#a9b86a", "#8fa858"], near: ["#8fa44b", "#34471f"], edge: "#b9c96a" },
    night:  { far: ["#2f2c58", "#38346a"], mid: ["#2a2750", "#232047"], near: ["#232148", "#0b0b1c"], edge: "#3f3b70" }
};
// The sky of a trip: that of the place, without its land.
function sky(c, name, w, h) {
    var u = w / 360, high = h / u, s = SCENES[name], i;
    c.save(); c.scale(u, u); c.translate(0, high - 640);
    c.fillStyle = fall(c, 640 - high, 450, s.sky); c.fillRect(0, 640 - high, 360, high);
    if (s.sun) for (i = 5; i > 0; i--) disc(c, 262, 165, 34 + 13 * i, "rgba(255,240,180,0.13)");
    if (name === "night") {
        for (i = 6; i > 0; i--) disc(c, 92, 150, 32 + 12 * i, "rgba(200,205,255,0.045)");
        disc(c, 92, 150, 32, "#e9e6d2"); disc(c, 80, 142, 6, "#d3cfbb"); disc(c, 102, 160, 8.5, "#d6d2bd"); disc(c, 100, 136, 3.5, "#d3cfbb"); disc(c, 84, 165, 3.5, "#d6d2bd");
    }
    c.restore();
}
function bush(c, x, y, r, dark, light) { disc(c, x - r * 0.8, y - r * 0.5, r * 0.7, dark); disc(c, x + r * 0.8, y - r * 0.45, r * 0.65, dark); disc(c, x, y - r * 0.8, r, dark); disc(c, x - r * 0.25, y - r * 1.1, r * 0.5, light); }
function decor(c, name, strip, top) {
    var i, x;
    if (strip === "far") {
        if (name === "sunny") { mesa(c, 120, top(120) + 14, 130, 92, "#cf8d68", "#e0a47a", "#b87659"); mesa(c, 330, top(330) + 12, 74, 56, "#d6977a", "#e6b08f", "#c08268"); mesa(c, 560, top(560) + 14, 170, 74, "#cb8763", "#dd9f78", "#b27054"); }
        if (name === "night") { mesa(c, 300, top(300) + 14, 140, 96, "#2b2850", "#37335f", "#221f42"); mesa(c, 590, top(590) + 12, 84, 54, "#302c56", "#3a3664", "#272349"); }
        if (name === "snowy") for (i = 0; i < 5; i++) { x = [60, 190, 330, 470, 640][i]; var h = [120, 86, 140, 96, 128][i], y = top(x) + 24; shape(c, [x - h * 0.9, y, x, y - h, x + h * 0.95, y], "#8fa4bf"); shape(c, [x, y - h, x - h * 0.27, y - h * 0.7, x - h * 0.1, y - h * 0.74, x + h * 0.03, y - h * 0.62, x + h * 0.14, y - h * 0.73, x + h * 0.28, y - h * 0.7], "#f2f6fa"); }
        if (name === "windy") for (i = 0; i < 3; i++) { x = [150, 400, 620][i]; mill(c, x, top(x) + 4, [84, 62, 76][i]); c.save(); c.translate(x, top(x) + 4 - [84, 62, 76][i]); c.rotate(i); c.scale(0.36, 0.36); c.translate(-50, -50); wings(c, 100); c.restore(); }
        if (name === "rainy" || name === "cloudy") for (i = 0; i < 20; i++) { x = i * 36 + 7; if (name === "rainy") pine(c, x, top(x) + 4, 24 + (i * 11) % 15, "#30474f", "#2a4048", ""); else disc(c, x, top(x), 7 + (i * 5) % 6, "#8ba79a"); }
    } else if (strip === "mid") {
        for (i = 0; i < 12; i++) {
            x = i * 60 + (i * 37) % 31;
            if (name === "sunny") { if (i % 3 === 0) cactus(c, x, top(x) + 3, 38 + (i * 7) % 20, "#5c9168", "#86b38c", i % 2 ? "#e8607a" : ""); else if (i % 3 === 1) rock(c, x, top(x) + 4, 10, "#b97a50", "#d99c6c"); }
            if (name === "night" && i % 2 === 0) cactus(c, x, top(x) + 3, 36 + (i * 7) % 22, "#1d2742", "#33436a", "");
            if (name === "cloudy") tree(c, x, top(x) + 4, 44 + (i * 13) % 26, "#4a7a50", "#588a59", "#78a870", 0);
            if (name === "rainy") pine(c, x, top(x) + 5, 56 + (i * 17) % 36, "#223c3c", "#1b3232", "");
            if (name === "snowy") pine(c, x, top(x) + 5, 52 + (i * 17) % 34, "#557a82", "#486a74", "#f7fafc");
            if (name === "windy") { if (i % 2) tree(c, x, top(x) + 4, 46 + (i * 13) % 24, "#96722f", "#c08d35", "#dfae4c", 11); else bush(c, x, top(x) + 4, 8, "#7f9648", "#9fb562"); }
        }
    } else {
        // only on the hills: the stops need the flat part, 135 units to both sides of 0
        for (i = 0; i < 6; i++) {
            x = 185 + i * 68 + (i * 29) % 23;
            if (name === "sunny") { if (i % 2 === 0) cactus(c, x, top(x) + 4, 74 + (i * 19) % 40, "#2f6f50", "#64a57a", "#f0708a"); else rock(c, x, top(x) + 6, 17, "#94573c", "#bd7f60"); }
            if (name === "night") { if (i % 2 === 0) cactus(c, x, top(x) + 4, 72 + (i * 19) % 36, "#14203a", "#2f4264", "#8f86d8"); else rock(c, x, top(x) + 6, 16, "#1b1a38", "#34315e"); }
            if (name === "cloudy") { if (i % 3 === 0) tree(c, x, top(x) + 6, 120, "#376841", "#467b4c", "#689c60", 0); else bush(c, x, top(x) + 4, 11, "#477a49", "#6fa062"); }
            if (name === "rainy") { if (i % 2 === 0) pine(c, x, top(x) + 6, 112 + (i * 13) % 30, "#1c3836", "#152c2b", ""); else bush(c, x, top(x) + 4, 10, "#254339", "#3a6152"); }
            if (name === "snowy") { if (i % 2 === 0) pine(c, x, top(x) + 7, 108 + (i * 13) % 40, "#35605f", "#2a4d4d", "#f9fcfd"); else disc(c, x, top(x) + 5, 11, "#f4f8fb"); }
            if (name === "windy") { if (i % 3 === 1) tree(c, x, top(x) + 5, 108, "#8a6a2c", "#b8862f", "#dba945", 28); }
        }
    }
}
// `part` 0 or 1: which half. ground(x) is the line of the near strip, on which the lizard goes.
function strip(c, name, which, part, w, ground) {
    var u = w / 360, l = LAND[name], box = STRIPS[which], x, i, pass, y;
    var top = which === "near" ? ground : which === "mid" ? range(415, name === "snowy" ? 20 : 15, 1.3) : range(372, name === "snowy" ? 12 : 20, 4.2);
    c.save(); c.scale(u, u); c.translate(-360 * part, -box[0]);
    if (which !== "near") for (pass = 0; pass < 2; pass++) { c.save(); c.translate(pass ? (part ? 720 : -720) : 0, 0); decor(c, name, which, top); c.restore(); }
    c.fillStyle = fall(c, which === "near" ? 440 : top(0) - 15, box[1], which === "near" ? l.near : l[which]);
    c.beginPath(); c.moveTo(360 * part - 2, 660);
    for (x = 360 * part - 2; x <= 360 * part + 364; x += 3) c.lineTo(x, top(x));
    c.lineTo(360 * part + 364, 660); c.closePath(); c.fill();
    if (which === "near") {
        var edge = []; for (x = 360 * part - 3; x <= 360 * part + 366; x += 3) edge.push(x, top(x) + 1.4);
        line(c, edge, 3, l.edge);
        decor(c, name, which, top);
        for (i = 0; i < 64; i++) {          // what lies on the ground, and the closer the larger
            x = (i * 137.5) % 720; y = 466 + (i * 61) % 165; var near = (y - 440) / 200;
            if (x < 360 * part - 12 || x > 360 * part + 372) continue;
            y += top(x) - 452;
            if (name === "snowy") shadow(c, x, y, 5 + 9 * near, "rgba(140,165,195,0.28)");
            else if (name === "sunny" || name === "night") shadow(c, x, y, 2 + 5 * near, name === "sunny" ? "rgba(255,214,160,0.28)" : "rgba(120,115,190,0.20)");
            else { var g = 4 + 9 * near, lean = name === "windy" ? 0.8 : 0.15; for (var k = -1; k < 2; k++) line(c, [x + k * 2.4, y, x + k * 3 + lean * g, y - g * (1 - 0.2 * Math.abs(k))], 1.3, l.edge); if (i % 5 === 0 && name === "cloudy") disc(c, x + 7, y - 3, 1.5 + near, i % 2 ? "#f3efd9" : "#f0b95a"); }
        }
    }
    c.restore();
}

// Things. Each: [width, height, where its anchor is in it, whether it is in front of the lizard, how it is painted from the anchor].
function oval(c, x, y, rx, ry, color) { c.save(); c.translate(x, y); c.scale(1, ry / rx); disc(c, 0, 0, rx, color); c.restore(); }
function box(c, x, y, w, h, color) { c.fillStyle = color; c.fillRect(x, y, w, h); }
function plump(c, x, y, w, h, r, color) { c.fillStyle = color; c.beginPath(); c.moveTo(x + r, y); c.lineTo(x + w - r, y); c.quadraticCurveTo(x + w, y, x + w, y + r); c.lineTo(x + w, y + h - r); c.quadraticCurveTo(x + w, y + h, x + w - r, y + h); c.lineTo(x + r, y + h); c.quadraticCurveTo(x, y + h, x, y + h - r); c.lineTo(x, y + r); c.quadraticCurveTo(x, y, x + r, y); c.closePath(); c.fill(); }
function wheel(c, x, y, r, tyre, rim) { disc(c, x, y, r, tyre); disc(c, x, y, r * 0.62, rim); disc(c, x, y, r * 0.2, tyre); }
function bow(c, x, y, r, from, to, wide, color) { c.strokeStyle = color; c.lineWidth = wide; c.lineCap = "round"; c.beginPath(); c.arc(x, y, r, from, to, false); c.stroke(); }
var THINGS = {
    shade: [64, 14, 32, 7, false, function (c) { oval(c, 0, 0, 29, 5, "rgba(10,10,25,0.20)"); }],
    hoop: [150, 190, -38, 180, false, function (c) {
        shadow(c, 104, 1, 34, "rgba(60,25,20,0.22)"); cactus(c, 100, 3, 128, "#3b7d5a", "#74b48a", "#f0708a");
        line(c, [85, -138, 100, -126], 4, "#8a5a3c"); box(c, 82, -178, 5, 44, "#f7ead2"); box(c, 82, -178, 5, 3, "#d9573f"); box(c, 82, -137, 5, 3, "#d9573f"); }],
    net: [44, 40, 22, 10, true, function (c) { for (var i = -2; i < 3; i++) line(c, [i * 7, 0, i * 4.4, 25], 1, "rgba(255,255,255,0.85)"); line(c, [-13, 9, 13, 9], 1, "rgba(255,255,255,0.7)"); line(c, [-11, 17, 11, 17], 1, "rgba(255,255,255,0.7)"); line(c, [-16, 0, 19, 0], 3, "#e2603c"); }],
    basket: [22, 22, 11, 11, true, function (c) { disc(c, 0, 0, 9, "#8c3f1f"); disc(c, 0, 0, 8.2, "#ee8434"); line(c, [-8, 0, 8, 0], 1, "#8c3f1f"); line(c, [0, -8, 0, 8], 1, "#8c3f1f"); bow(c, -10, 0, 6, -1, 1, 1, "#8c3f1f"); bow(c, 10, 0, 6, 2.1, 4.2, 1, "#8c3f1f"); }],
    rock: [170, 70, 85, 60, false, function (c) { shadow(c, 4, 2, 76, "rgba(60,25,20,0.25)"); shape(c, [-72, 4, -66, -22, -44, -36, 30, -37, 58, -28, 74, 4], "#a9694a"); shape(c, [-66, -22, -44, -36, 30, -37, 58, -28, 20, -25, -30, -24], "#d2946c"); line(c, [-20, -22, -12, -8, -18, 3], 1.5, "#87503a"); line(c, [34, -23, 30, -10], 1.5, "#87503a"); }],
    shades: [30, 14, 15, 7, true, function (c) { oval(c, 3, 0, 6.5, 5, "#17151f"); oval(c, -8, 0, 3.5, 4, "#17151f"); line(c, [-8, -2.5, 4, -3.5], 1.8, "#17151f"); line(c, [1, -2.5, 4.5, -1], 1.2, "#7fb5d8"); }],
    skate: [60, 20, 30, 18, false, function (c) { line(c, [-25, -11, -19, -8, 19, -8, 25, -11], 3.6, "#3d6fb0"); line(c, [-18, -9.6, 18, -9.6], 1, "#9cc3ee"); wheel(c, -14, -3.5, 3.7, "#f2efe4", "#e2603c"); wheel(c, 14, -3.5, 3.7, "#f2efe4", "#e2603c"); }],
    goal: [100, 84, 50, 78, false, function (c) { var i; for (i = 0; i < 8; i++) line(c, [-28 + i * 9, -62, -28 + i * 10.5, 0], 0.9, "rgba(255,255,255,0.55)"); for (i = 1; i < 7; i++) line(c, [-30, -i * 9, 40 - i, -i * 9], 0.9, "rgba(255,255,255,0.55)"); line(c, [-32, 2, -30, -65, 34, -61, 44, 2], 4.4, "#8a6242"); line(c, [-31, 0, -29.5, -62], 1.3, "#b98b62"); disc(c, -30, -65, 4, "#6fa062"); disc(c, 34, -62, 4.5, "#6fa062"); }],
    football: [22, 22, 11, 11, true, function (c) { disc(c, 0, 0, 9, "#3a3f46"); disc(c, 0, 0, 8.2, "#f6f4ec"); disc(c, 0, 0, 3, "#3a3f46"); for (var i = 0; i < 5; i++) disc(c, 7.2 * Math.cos(i * 1.2566), 7.2 * Math.sin(i * 1.2566), 1.9, "#3a3f46"); }],
    stalk: [60, 44, 30, 40, false, function (c) { shadow(c, 0, 1, 27, "rgba(20,45,25,0.3)"); shape(c, [-15, 2, -10, -34, 10, -34, 15, 2], "#efe3cb"); shape(c, [3, 2, 4, -34, 10, -34, 15, 2], "#d8c8aa"); disc(c, -23, -4, 5, "#d8503f"); box(c, -25, -4, 4, 7, "#efe3cb"); }],
    cap: [130, 44, 65, 30, false, function (c) { c.save(); c.translate(0, 2); c.scale(1, 0.42); c.fillStyle = "#d8503f"; c.beginPath(); c.arc(0, 0, 58, Math.PI, TAU, false); c.closePath(); c.fill(); c.restore(); oval(c, 0, 2, 58, 6, "#b53c30"); oval(c, -26, -12, 9, 4, "#fbeee0"); oval(c, 9, -16, 11, 4, "#fbeee0"); oval(c, 37, -6, 7, 3.6, "#fbeee0"); oval(c, -46, -2, 5, 2.6, "#fbeee0"); }],
    unicycle: [44, 64, 22, 60, false, function (c) { bow(c, 0, -17, 15.5, 0, TAU, 3.4, "#2c3138"); for (var i = 0; i < 4; i++) { var a = i * 0.785; line(c, [-15 * Math.cos(a), -17 - 15 * Math.sin(a), 15 * Math.cos(a), -17 + 15 * Math.sin(a)], 0.8, "#cfd5d8"); } disc(c, 0, -17, 3, "#e9b93c"); line(c, [0, -17, 0, -46], 3.4, "#e9b93c"); line(c, [-9, -48, 9, -48], 5, "#4b3550"); }],
    porch: [230, 168, 115, 158, false, function (c) {
        for (var i = 4; i > 0; i--) disc(c, -46, -66, 15 * i, "rgba(255,196,96,0.08)");
        box(c, -84, -104, 168, 84, "#54403a"); for (i = 0; i < 7; i++) line(c, [-84, -98 + i * 12, 84, -98 + i * 12], 1, "#463530");
        box(c, -66, -84, 38, 34, "#2c2223"); box(c, -63, -81, 32, 28, "#ffcf7a"); box(c, -48.5, -81, 3, 28, "#54403a"); box(c, -63, -69, 32, 3, "#54403a");
        box(c, 42, -88, 30, 68, "#382a2a"); disc(c, 48, -52, 1.8, "#e0b060"); shape(c, [-106, -100, -84, -138, 84, -138, 106, -100], "#2b2729"); line(c, [-106, -100, 106, -100], 4, "#40383a");
        box(c, -98, -100, 5, 80, "#6b5148"); box(c, 92, -100, 5, 80, "#6b5148"); box(c, -106, -21, 212, 23, "#6a4f42"); line(c, [-106, -20, 106, -20], 3, "#8d6b58"); for (i = 0; i < 10; i++) line(c, [-95 + i * 21, -16, -95 + i * 21, 1], 1, "#553e34");
        line(c, [12, -98, 12, -90], 1, "#d8b070"); disc(c, 12, -86, 9, "rgba(255,190,90,0.3)"); disc(c, 12, -86, 4, "#ffd98a"); }],
    banjo: [68, 34, 24, 17, true, function (c) { line(c, [4, 0, 38, 0], 3.4, "#6b452f"); box(c, 35, -3, 8, 6, "#4a2f22"); disc(c, -6, 0, 13, "#b9803f"); disc(c, -6, 0, 10.5, "#f6ead0"); line(c, [-13, -1, 36, -1], 0.6, "#8a7a60"); line(c, [-13, 1, 36, 1], 0.6, "#8a7a60"); }],
    note: [20, 24, 10, 16, true, function (c) { oval(c, -3, 3, 4, 3, "#ffdf9a"); line(c, [0.5, 2, 0.5, -11, 6, -8], 1.6, "#ffdf9a"); }],
    pipe: [120, 150, 48, 142, false, function (c) { shadow(c, 0, 2, 36, "rgba(5,20,20,0.35)"); oval(c, 6, 1, 42, 5, "#47697a"); oval(c, 4, 0, 30, 3.4, "#6b93a5"); line(c, [56, 2, 56, -128, 22, -128, 12, -124], 9, "#7c5a44"); line(c, [54, 0, 54, -126, 22, -130], 2, "#a67d60"); box(c, 48, -60, 16, 4, "#4f382c"); box(c, 48, -20, 16, 4, "#4f382c"); line(c, [12, -126, 8, -121], 11, "#8d6a52"); }],
    water: [30, 130, 15, 60, false, function (c) { for (var i = 0; i < 6; i++) line(c, [-9 + i * 3.6, -56, -11 + i * 4.4, 62], 1.7, i % 2 ? "rgba(190,226,240,0.55)" : "rgba(150,200,222,0.5)"); }],
    brush: [40, 14, 20, 7, true, function (c) { line(c, [-16, -1, 4, -1], 3, "#c99a5f"); box(c, 2, -3.5, 15, 4, "#c99a5f"); box(c, 3, 0.5, 13, 4, "#f4efe2"); }],
    suds: [34, 34, 17, 17, true, function (c) { var at = [[-7, 3, 6], [6, -4, 7], [3, 9, 4], [-5, -9, 3.4]]; for (var i = 0; i < 4; i++) { disc(c, at[i][0], at[i][1], at[i][2], "rgba(214,238,248,0.45)"); bow(c, at[i][0], at[i][1], at[i][2], 0, TAU, 0.8, "rgba(255,255,255,0.8)"); } }],
    foam: [36, 20, 18, 13, true, function (c) { disc(c, -8, 0, 6, "#f4fafc"); disc(c, 0, -4, 7.5, "#ffffff"); disc(c, 8, 0, 5.5, "#eef6f9"); }],
    tub: [110, 62, 52, 58, true, function (c) { wheel(c, -24, -5, 6, "#33363d", "#e9b93c"); wheel(c, 26, -5, 6, "#33363d", "#e9b93c"); c.fillStyle = "#f5f1e6"; c.beginPath(); c.moveTo(-42, -38); c.lineTo(44, -38); c.quadraticCurveTo(40, -8, 24, -8); c.lineTo(-22, -8); c.quadraticCurveTo(-38, -8, -42, -38); c.closePath(); c.fill(); shape(c, [-22, -8, 24, -8, 31, -12, -29, -12], "#d5cfc0"); line(c, [-45, -38, 47, -38], 4.5, "#ffffff"); line(c, [40, -40, 40, -50, 32, -50], 3, "#d8a93c"); var at = [-34, -23, -10, 4, 17, 29]; for (var i = 0; i < 6; i++) disc(c, at[i], -41, 6 + (i * 5) % 4, i % 2 ? "#ffffff" : "#e8f4f8"); }],
    igloo: [210, 116, 85, 92, false, function (c) { shadow(c, 20, 2, 74, "rgba(80,105,140,0.3)"); c.fillStyle = "#eaf2f8"; c.beginPath(); c.arc(28, 0, 56, Math.PI, TAU, false); c.closePath(); c.fill(); var i; for (i = 1; i < 4; i++) bow(c, 28, 26 - i * 14, 58 - i * 6, Math.PI + 0.35 + i * 0.05, TAU - 0.35 - i * 0.05, 1.3, "#b9cddd"); line(c, [28, -56, 28, -38], 1.3, "#b9cddd"); line(c, [4, -41, 8, -25], 1.3, "#b9cddd"); line(c, [52, -41, 48, -25], 1.3, "#b9cddd"); line(c, [62, -20, 60, -2], 1.3, "#b9cddd"); disc(c, 28, 0, 0.1, "#fff"); c.fillStyle = "#cfdfea"; c.beginPath(); c.arc(28, 0, 24, Math.PI, TAU, false); c.closePath(); c.fill(); c.fillStyle = "#ffcf87"; c.beginPath(); c.arc(28, 0, 17, Math.PI, TAU, false); c.closePath(); c.fill(); line(c, [-59, -9, -27, -9], 15, "#8a6248"); oval(c, -59, -9, 4, 7.5, "#c99a72"); oval(c, -42, -17, 20, 3, "#ffffff"); }],
    mug: [20, 18, 9, 9, true, function (c) { plump(c, -6, -6, 11, 12, 2, "#d9573f"); bow(c, 6, 0, 3.4, -1.3, 1.3, 1.8, "#d9573f"); oval(c, -0.5, -5.6, 5.4, 1.7, "#5a3427"); disc(c, -2, -6.4, 1.7, "#fff6ec"); disc(c, 1.5, -6.3, 1.5, "#fff6ec"); }],
    steam: [20, 30, 10, 15, true, function (c) { c.strokeStyle = "rgba(255,255,255,0.75)"; c.lineWidth = 2; c.lineCap = "round"; c.beginPath(); c.moveTo(-3, 11); c.bezierCurveTo(-9, 3, 3, -2, -3, -11); c.moveTo(4, 11); c.bezierCurveTo(-1, 4, 10, 0, 4, -8); c.stroke(); }],
    scarf: [40, 34, 18, 10, true, function (c) { line(c, [-7, 0, 1, 3, 9, 0], 7, "#e9b93c"); line(c, [-7, 2, -12, 18], 6.5, "#e9b93c"); line(c, [-10, 9, -5, 10], 1.6, "#c2473a"); line(c, [-11.5, 14, -7, 15], 1.6, "#c2473a"); line(c, [0, -1, 1, 6], 1.6, "#c2473a"); }],
    pond: [250, 36, 125, 14, false, function (c) { oval(c, 0, 4, 118, 15, "#ffffff"); oval(c, 0, 4, 111, 12.5, "#9cc4dd"); oval(c, -6, 3, 98, 9.5, "#b6d8ea"); line(c, [-62, 2, -18, 6, 30, 1], 1, "#e9f5fb"); line(c, [10, 9, 52, 5, 76, 6], 1, "#e9f5fb"); line(c, [-84, 5, -58, 8], 1, "#e9f5fb"); }],
    sled: [90, 34, 42, 30, false, function (c) { line(c, [-31, -1, 30, -1, 39, -5, 40, -15, 34, -18], 2.6, "#4a3a3a"); line(c, [-20, -2, -20, -10], 2.4, "#4a3a3a"); line(c, [18, -2, 18, -10], 2.4, "#4a3a3a"); line(c, [-33, -11.5, 29, -11.5], 5.4, "#c8423a"); line(c, [-32, -13, 28, -13], 1.3, "#f0897a"); }],
    pile: [150, 62, 75, 44, true, function (c) { var colors = ["#b5532a", "#d98a2e", "#e6b23c", "#c76a2a", "#a8452a"], i, x, y; oval(c, 0, 12, 64, 12, "#8a4a26"); for (i = 0; i < 150; i++) { x = ((i * 47.3) % 130) - 65; y = 17 - Math.pow((i * 0.618) % 1, 0.9) * 46 * (1 - x * x / 4700); c.save(); c.translate(x, y); c.rotate(i * 1.9); oval(c, 0, 0, 7.5, 3.6, colors[i % 5]); c.restore(); } }],
    burst: [130, 90, 65, 45, true, function (c) { var colors = ["#b5532a", "#d98a2e", "#e6b23c", "#c76a2a"]; for (var i = 0; i < 26; i++) { c.save(); c.translate(56 * Math.sin(i * 12.99 + 1), 36 * Math.sin(i * 78.23)); c.rotate(i * 2.3); oval(c, 0, 0, 7, 3.3, colors[i % 4]); c.restore(); } }],
    flag: [120, 140, 50, 130, false, function (c) { oval(c, 12, 1, 40, 5, "#a7bd5c"); oval(c, 0, 1, 7, 2.2, "#22301a"); line(c, [0, 0, 7, -60, 20, -116], 2.6, "#f4f1e6"); shape(c, [20, -116, 62, -112, 44, -101, 58, -90, 13.5, -92], "#d9483a"); shape(c, [13.5, -92, 58, -90, 44, -101, 16, -100], "#b5372d"); }],
    club: [20, 50, 10, 23, true, function (c) { line(c, [0, -19, 0, 17], 1.8, "#d8dcdc"); line(c, [0, -19, 0, -10], 3, "#33363d"); line(c, [0, 18, 7, 18], 4, "#8f979b"); }],
    small: [10, 10, 5, 5, true, function (c) { disc(c, 0, 0, 3.6, "#ffffff"); disc(c, 1, 1, 1, "#d5d8d8"); }],
    sail: [120, 150, 56, 144, false, function (c) { line(c, [14, -14, 8, -134], 3.2, "#7a5a40"); shape(c, [9, -132, 12, -30, 60, -34, 46, -84], "#f5efe0"); shape(c, [9.8, -108, 10.6, -84, 46, -84, 30, -108], "#e2603c"); shape(c, [11.4, -56, 12, -32, 60, -34, 55, -57], "#3f8fa8"); line(c, [-40, -12, 34, -12], 6, "#9a6b45"); line(c, [-40, -14.5, 34, -14.5], 1.3, "#c99468"); line(c, [4, -40, -8, -30], 1, "#e9e2d0"); wheel(c, -28, -5.5, 6.5, "#33363d", "#e9b93c"); wheel(c, 24, -5.5, 6.5, "#33363d", "#e9b93c"); }],
    fire: [160, 46, 85, 36, false, function (c) { var i; line(c, [-79 + 8, -9, -79 + 52, -9], 16, "#4b3540"); oval(c, -27, -9, 4, 8, "#8d6a66"); for (i = 0; i < 7; i++) disc(c, -16 + i * 7, 3 + (i % 2) * 2, 4.6, i % 2 ? "#4a4770" : "#5b5784"); line(c, [-8, 0, 17, -8], 5, "#5d3f34"); line(c, [17, 0, -8, -8], 5, "#6e4c3c"); }],
    flame: [36, 46, 18, 34, false, function (c) { c.fillStyle = "#f0762c"; c.beginPath(); c.moveTo(-12, 9); c.bezierCurveTo(-17, -8, -4, -12, -3, -30); c.bezierCurveTo(7, -20, 6, -12, 9, -14); c.bezierCurveTo(15, -4, 14, 4, 11, 9); c.closePath(); c.fill(); c.fillStyle = "#ffd25a"; c.beginPath(); c.moveTo(-7, 9); c.bezierCurveTo(-9, -2, -1, -6, 0, -16); c.bezierCurveTo(6, -6, 8, 0, 6, 9); c.closePath(); c.fill(); }],
    glow: [200, 200, 100, 100, false, function (c) { for (var i = 8; i > 0; i--) disc(c, 0, 0, 12 * i, "rgba(255,160,70,0.045)"); }],
    stick: [64, 22, 26, 11, true, function (c) { line(c, [-24, 0, 24, 0], 1.8, "#8a6248"); c.fillStyle = "#e0402f"; c.beginPath(); c.moveTo(13, -4); c.bezierCurveTo(24, -7, 33, -3, 36, 4); c.bezierCurveTo(28, 3, 20, 6, 13, 3.5); c.closePath(); c.fill(); line(c, [13, 0, 10, -3], 2.4, "#4f9a55"); }],
    bag: [110, 40, 50, 22, true, function (c) { plump(c, -38, -11, 66, 24, 11, "#3f7fa0"); plump(c, -38, 3, 66, 10, 5, "#33698a"); line(c, [-24, -9, -24, 10], 1.3, "#7fb7d0"); line(c, [-6, -10, -6, 11], 1.3, "#7fb7d0"); line(c, [12, -10, 12, 11], 1.3, "#7fb7d0"); plump(c, 20, -11, 10, 24, 5, "#e9b93c"); }],
    pillow: [120, 30, 30, 24, false, function (c) { oval(c, 0, 1, 26, 4, "rgba(5,5,20,0.3)"); plump(c, -12, -9, 46, 12, 6, "#d8d4ea"); line(c, [64, 2, 64, -14], 2, "#55506f"); disc(c, 64, -19, 13, "rgba(255,205,110,0.18)"); plump(c, 58, -26, 12, 14, 3, "#ffd98a"); box(c, 57, -27, 14, 2.6, "#55506f"); box(c, 57, -13, 14, 2.6, "#55506f"); }],
    zzz: [34, 34, 17, 17, true, function (c) { line(c, [-10, 2, -2, 2, -10, 11, -2, 11], 2, "#cfc9f2"); line(c, [3, -10, 9, -10, 3, -3, 9, -3], 1.7, "#cfc9f2"); }],
    van: [200, 100, 75, 94, true, function (c) {
        for (var i = 4; i > 0; i--) oval(c, 72, -20, 5 * i, 3 * i, "rgba(255,226,150,0.14)");
        // one outline with the window left open: the lizard is seen in it
        c.fillStyle = "#2f8f93"; c.beginPath(); c.moveTo(-60, -10); c.lineTo(-60, -66); c.quadraticCurveTo(-60, -84, -42, -84); c.lineTo(30, -84); c.quadraticCurveTo(50, -84, 56, -60); c.lineTo(60, -40); c.quadraticCurveTo(66, -38, 66, -28); c.lineTo(66, -10); c.closePath(); c.fill();
        c.fillStyle = "#f4ead2"; c.beginPath(); c.moveTo(-60, -44); c.lineTo(-60, -66); c.quadraticCurveTo(-60, -84, -42, -84); c.lineTo(30, -84); c.quadraticCurveTo(50, -84, 56, -60); c.lineTo(59.5, -44); c.closePath(); c.fill();
        c.save(); c.globalCompositeOperation = "destination-out"; shape(c, [10, -77, 29, -77, 43, -74, 50, -50, 10, -50], "#000"); c.restore();
        box(c, -50, -75, 24, 23, "#ffd98a"); box(c, -22, -75, 24, 23, "#ffd98a"); line(c, [-50, -74, -26, -74], 3, "#d9573f"); line(c, [-22, -74, 2, -74], 3, "#d9573f"); line(c, [-60, -44, 59, -44], 2.4, "#ffffff");
        box(c, -56, -90, 62, 4, "#7a5a40"); plump(c, -48, -98, 20, 9, 2, "#b5532a"); plump(c, -24, -97, 22, 8, 3, "#3f7fa0"); line(c, [-62, -11, 68, -11], 4.5, "#d9dde0"); disc(c, 62, -26, 4.4, "#fff3c4");
        wheel(c, -36, -9, 10.5, "#20222b", "#e4e7e8"); wheel(c, 38, -9, 10.5, "#20222b", "#e4e7e8"); }]
};
// Which picture each thing of LizardTrip.js has: what stands at the two stops, and what moves.
var SETS = {
    sunny:  { stand: [["hoop"], ["rock"]],            ride: "skate",    move: { ball: "basket", shades: "shades" }, lie: [["net", 64, -142]] },
    cloudy: { stand: [["goal", 82], ["stalk"]],       ride: "unicycle", move: { cap: "cap", ball: "football" } },
    rainy:  { stand: [["porch", 10], ["pipe"]],       ride: "tub",      move: { water: "water", banjo: "banjo", note: "note", brush: "brush", suds: "suds", foam: "foam" } },
    snowy:  { stand: [["igloo"], ["pond"]],           ride: "sled",     move: { scarf: "scarf", mug: "mug", steam: "steam" } },
    windy:  { stand: [["", 0], ["flag", 72]],         ride: "sail",     move: { pile: "pile", burst: "burst", ball: "small", club: "club" } },
    night:  { stand: [["fire"], ["pillow"]],          ride: "van",      move: { glow: "glow", flame: "flame", stick: "stick", bag: "bag", zzz: "zzz" } }
};
function thing(c, name, w) {
    var t = THINGS[name]; if (!t) return;
    var u = w / t[0]; c.save(); c.scale(u, u); c.translate(t[2], t[3]); t[5](c); c.restore();
}
// The places that have pictures in lizard/ (tools/paint_lizard_land.py); the others are painted here.
var PICTURES = { sunny: true, night: true };
// The picture of a thing, or "". While the place changes, the things of the last one are still there for a moment.
function pictureOf(place, name) {
    var set = SETS[place];
    var here = ["shade", set.ride].concat(Object.keys(set.move).map(function (k) { return set.move[k]; }),
        set.stand.concat(set.lie || []).map(function (line) { return line[0]; }));
    return PICTURES[place] && name && here.indexOf(name) >= 0 ? "lizard/" + place + "/" + name + ".png" : "";
}
// The light on the lizard: where it comes from (right, down, to us), its color, and the color of the shade.
var LIGHT = {
    sunny:  [[0.55, -0.56, 0.62], [1.02, 0.92, 0.74], [0.46, 0.45, 0.50]],   cloudy: [[0.2, -0.75, 0.63], [0.62, 0.64, 0.66], [0.56, 0.58, 0.60]],
    rainy:  [[-0.2, -0.75, 0.63], [0.42, 0.50, 0.58], [0.46, 0.52, 0.58]],   snowy:  [[0.3, -0.72, 0.63], [0.66, 0.70, 0.78], [0.56, 0.60, 0.68]],
    windy:  [[0.45, -0.62, 0.64], [0.86, 0.82, 0.70], [0.50, 0.51, 0.52]],   night:  [[-0.52, -0.60, 0.60], [0.50, 0.55, 0.84], [0.25, 0.25, 0.42]]
};
