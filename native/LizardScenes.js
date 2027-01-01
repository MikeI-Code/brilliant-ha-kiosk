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
