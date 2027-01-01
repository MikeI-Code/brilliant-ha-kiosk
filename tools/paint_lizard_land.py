"""Paints the lizard's places for the screensaver (``native/SaverLizardTrip.qml``) into ``native/lizard/``.

Run it after a change of ``LizardScenes.js``: ``python tools/paint_lizard_land.py [place ...] [picture ...]``. It needs Node.js, numpy, scipy,
Pillow, and PyQt5. The things keep the outlines they have in ``LizardScenes.js``: each part is made round, and lit from
where the light of its place comes from. All lengths are in units of 1/360 of the screen's width, as there.
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

import numpy as np
from PIL import Image
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QTransform
from scipy import ndimage as nd

ROOT = pathlib.Path(__file__).resolve().parent.parent / "native"
S, OUT = 4, 2  # pixels for one unit while painting, and in the picture
LAP, LINE = 720, 452
PLACES = {
    "sunny": {
        "hill": 15, "light": (0.55, -0.56, 0.62), "key": (1.12, 0.98, 0.78), "fill": (0.40, 0.42, 0.50), "haze": (0.96, 0.84, 0.68),
        "rock": ((0.80, 0.45, 0.28), (0.93, 0.67, 0.45), (0.60, 0.30, 0.21)), "sand": ((0.97, 0.76, 0.50), (0.70, 0.42, 0.28)),
        "ground": ((0.86, 0.58, 0.36), (0.34, 0.17, 0.12)), "green": (0.30, 0.47, 0.27),
    },
    "night": {
        "hill": 7, "light": (-0.52, -0.60, 0.60), "key": (0.50, 0.56, 0.86), "fill": (0.17, 0.17, 0.34), "haze": (0.20, 0.19, 0.38),
        "rock": ((0.62, 0.48, 0.58), (0.78, 0.66, 0.74), (0.42, 0.33, 0.46)), "sand": ((0.66, 0.58, 0.74), (0.36, 0.32, 0.50)),
        "ground": ((0.52, 0.44, 0.58), (0.09, 0.08, 0.16)), "green": (0.30, 0.42, 0.44),
    },
}


def smooth(a, b, v):
    v = np.clip((v - a) / (b - a), 0, 1)
    return v * v * (3 - 2 * v)


def noise(h, w, long, high, seed, rough=1.6):
    """Repeats at its edges; about ``long`` by ``high`` units large, more even the larger ``rough`` is; 0 on average, 1 strong."""
    f = np.fft.rfft2(np.random.default_rng(seed).standard_normal((h, w)))
    y, x = np.fft.fftfreq(h)[:, None] * S * high, np.fft.rfftfreq(w)[None] * S * long
    f *= (1 + (6.28 * x) ** 2 + (6.28 * y) ** 2) ** (-rough / 2 - 0.25)
    f[0, 0] = 0
    n = np.fft.irfft2(f, (h, w))
    return n / n.std()


class Sheet:
    """A picture in the making: color and how much of it covers what is behind."""

    def __init__(self, width, height, left, top, place):
        self.w, self.h, self.left, self.top, self.p = int(width * S), int(height * S), left, top, PLACES[place]
        self.rgb, self.a = np.zeros((self.h, self.w, 3)), np.zeros((self.h, self.w))
        self.x = (np.arange(self.w) + 0.5)[None] / S + left
        self.y = (np.arange(self.h) + 0.5)[:, None] / S + top
        self.light = np.array(self.p["light"]) / np.linalg.norm(self.p["light"])

    def put(self, rgb, a, at=(slice(None), slice(None))):
        a = np.clip(a, 0, 1)
        under = self.a[at] * (1 - a)
        total = a + under
        rgb = np.broadcast_to(np.asarray(rgb, float), (*a.shape, 3))
        self.rgb[at] = (rgb * a[..., None] + self.rgb[at] * under[..., None]) / np.maximum(total, 1e-6)[..., None]
        self.a[at] = total

    def lit(self, nx, ny, nz, rgb, shine=0.0):
        """The color of a surface that looks to nx, ny (down), nz (to us)."""
        long = np.sqrt(nx * nx + ny * ny + nz * nz)
        lx, ly, lz = self.light
        d = np.clip((nx * lx + ny * ly + nz * lz) / long, 0, 1)[..., None]
        sky = (0.72 + 0.28 * np.clip(-ny / long, -1, 1))[..., None]
        half = np.array([lx, ly, lz + 1]) / np.linalg.norm([lx, ly, lz + 1])
        s = np.clip((nx * half[0] + ny * half[1] + nz * half[2]) / long, 0, 1)[..., None] ** 40 * shine
        return np.asarray(rgb) * (np.array(self.p["fill"]) * sky + np.array(self.p["key"]) * d) + np.array(self.p["key"]) * s

    def soft(self, mask, rgb, strong, blur):
        self.put(rgb, nd.gaussian_filter(mask, blur * S) * strong)

    def solid(self, mask, rgb, round_=9.0, rough=0.0, shine=0.12, seed=1, grain=0.05, streak=(3, 3)):
        """A part with the outline ``mask``, as if it were blown up: round at its edges, flat in a wide middle."""
        ys, xs = np.nonzero(mask > 0.02)
        if not len(ys):
            return
        m = int(4 * S)
        at = (slice(max(0, ys.min() - m), ys.max() + m), slice(max(0, xs.min() - m), xs.max() + m))
        mask = mask[at]
        d = nd.distance_transform_edt(np.pad(mask > 0.5, 1))[1:-1, 1:-1] / S
        r = max(min(d.max(), round_), 0.3)
        q = np.minimum(d / r, 1)
        high = r * np.sqrt(np.clip(1 - (1 - q) ** 2, 0, 1))
        h, w = mask.shape
        texture = noise(h, w, *streak, seed)
        high = nd.gaussian_filter(high + rough * texture * q + rough * 2.0 * noise(h, w, 14, 9, seed + 1) * q, 0.35 * S)
        gy, gx = np.gradient(high, 1 / S)
        # what it stands in front of gets a little shade
        behind = nd.shift(nd.gaussian_filter(mask, 1.1 * S), (0.9 * S, -np.sign(self.light[0]) * 0.7 * S), order=1)
        self.rgb[at] *= 1 - 0.42 * np.clip(behind, 0, 1)[..., None]
        color = self.lit(-gx, -gy, np.ones_like(gx), np.asarray(rgb) * (1 + grain * texture)[..., None], shine)
        self.put(np.clip(color, 0, 1.2), mask, at)

    def tube(self, points, r, rgb, ribs=0, spines=False, seed=3, floor=None):
        """A round thing along a line; with ``ribs``, a cactus."""
        pts = np.array(points, float)
        lo, hi = pts.min(0) - r - 2, pts.max(0) + r + 2
        x0, x1 = (np.clip(int((v - self.left) * S), 0, self.w) for v in (lo[0], hi[0]))
        y0, y1 = (np.clip(int((v - self.top) * S), 0, self.h) for v in (lo[1], hi[1]))
        if x1 <= x0 or y1 <= y0:
            return
        at = (slice(y0, y1), slice(x0, x1))
        x, y = np.broadcast_arrays(self.x[:, x0:x1], self.y[y0:y1])
        best = np.full(x.shape, 1e9)
        nx, ny, across, along = (np.zeros(x.shape) for _ in range(4))
        gone = 0.0
        for (ax, ay), (bx, by) in zip(pts[:-1], pts[1:], strict=True):
            long = np.hypot(bx - ax, by - ay)
            ux, uy = (bx - ax) / long, (by - ay) / long
            t = np.clip((x - ax) * ux + (y - ay) * uy, 0, long)
            dx, dy = x - ax - ux * t, y - ay - uy * t
            d = np.hypot(dx, dy)
            near = d < best
            best[near] = d[near]
            nx[near], ny[near] = dx[near] / r, dy[near] / r
            across[near] = (dx * -uy + dy * ux)[near] / r
            along[near] = (t + gone)[near]
            gone += long
        mask = smooth(r + 0.15, r - 0.15, best)
        if floor is not None:  # it stands in the ground
            mask = mask * smooth(0.3, -0.3, y - floor - 0.28 * np.sqrt(np.maximum(r * r - (x - pts[0][0]) ** 2, 0)))
        nz = np.sqrt(np.clip(1 - nx * nx - ny * ny, 0.02, 1))
        color = np.ones((*x.shape, 3)) * np.asarray(rgb)
        color *= (1 + 0.07 * noise(*x.shape, 5, 9, seed))[..., None]
        if ribs:
            angle = np.arcsin(np.clip(across, -0.999, 0.999))
            wave = np.cos(angle * ribs)
            tilt = 0.75 * np.sin(angle * ribs) * nz
            side = np.sign(across) * np.where(np.abs(across) > 1e-6, 1, 0)
            long = np.maximum(np.hypot(nx, ny), 1e-6)
            nx, ny = nx + nx / long * side * tilt, ny + ny / long * side * tilt
            color *= (0.72 + 0.28 * smooth(-1, 0.6, wave))[..., None]
            if spines:
                dot = (wave > 0.82) & (np.mod(along, 3.4) < 0.9)
                color = np.where(dot[..., None], np.asarray(rgb) * 0.35 + 0.62, color)
        behind = nd.gaussian_filter(mask, 1.3 * S)
        self.rgb[at] *= 1 - 0.4 * behind[..., None]
        self.put(np.clip(self.lit(nx, ny, nz, color, 0.05), 0, 1.2), mask, at)

    def haze(self, strong):
        self.rgb += (np.array(self.p["haze"]) - self.rgb) * np.broadcast_to(strong, self.a.shape)[..., None]

    def save(self, file, colors=True):
        k = S // OUT
        a = self.a.reshape(self.h // k, k, self.w // k, k).mean((1, 3))
        rgb = (self.rgb * self.a[..., None]).reshape(self.h // k, k, self.w // k, k, 3).mean((1, 3)) / np.maximum(a, 1e-6)[..., None]
        rgb += np.random.default_rng(5).uniform(-0.5, 0.5, (*a.shape, 1)) / 255
        out = (np.clip(np.dstack([rgb, a]), 0, 1) * 255 + 0.5).astype(np.uint8)
        file.parent.mkdir(parents=True, exist_ok=True)
        if a.min() > 0.999:
            Image.fromarray(out[..., :3]).save(file.with_suffix(".jpg"), quality=90)
        else:
            Image.fromarray(out).save(file.with_suffix(".png"), optimize=True)


# ---------------------------------------------------------------- the land
def ground(hill, x):
    u = np.mod(x, LAP)
    far, a = np.minimum(u, LAP - u), 2 * np.pi * x / LAP
    return LINE - hill * smooth(135, 260, far) * (0.55 * np.sin(2 * a + 1.6) + 0.45 * np.sin(5 * a + 0.5))


def waves(y, high, seed, parts=(2, 5, 11)):
    return lambda x: y - high * sum(k * np.sin(n * 2 * np.pi * x / LAP + seed * q) for k, n, q in zip((0.5, 0.35, 0.15), parts, (1, 2.7, 5), strict=True))


def dune(s, top, seed, ripple, depth):
    """Sand below the line ``top``: each wave has a bright and a dark side, and the wind has left ripples."""
    d = s.y - top(s.x)
    mask = smooth(-0.15, 0.15, d)
    down = np.maximum(d, 0)
    x = s.x - np.sign(s.light[0]) * down * 1.5 + 2.5 * noise(s.h, s.w, 40, 9, seed)
    slope = (top(x + 2) - top(x - 2)) / 4
    side = np.tanh(7 * slope * np.sign(s.light[0]))
    light, dark = (np.array(c) for c in s.p["sand"])
    t = np.clip(0.62 + 0.38 * side * np.exp(-down / 34) - 0.25 * smooth(0, depth, down), 0, 1)
    t = t + ripple * np.sin(down * 1.9 + 3.2 * noise(s.h, s.w, 50, 7, seed + 1)) * smooth(2, 12, down) * (0.4 + 0.6 * (side > 0))
    t += 0.025 * noise(s.h, s.w, 1, 1, seed + 2, 0.6) + 0.16 * np.exp(-down / 1.3) * (side > -0.2)
    night = s.p["key"][0] < 0.8
    s.put((dark + (light - dark) * np.clip(t, 0, 1.15)[..., None]) * (0.62 if night else 1), mask)


def mesa(s, xc, base, w, h, seed):
    """A table mountain: a steep wall with cracks and layers, and rubble at its foot."""
    for off in (0, LAP, -LAP):
        x, y = s.x - xc - off, s.y
        t = (base - y) / h
        rag = noise(s.h, s.w, 9, 5, seed)
        half = w * np.where(t < 0.36, 0.44 + 0.26 * np.clip((0.36 - t) / 0.36, 0, 1) ** 1.25, 0.44 - 0.05 * smooth(0.36, 1, t)) + 0.016 * w * rag
        step = 0.13 * smooth(0.17, 0.21, np.abs(x / w - 0.05)) + 0.022 * noise(s.h, s.w, 14, 400, seed + 1)
        mask = smooth(0.5, -0.5, np.abs(x) - half) * smooth(-0.006, 0.006, 1 - step * (1 + 0.3 * np.sign(x)) - t)
        if mask.max() < 0.01:
            continue
        v = np.clip(x / half, -1, 1)
        cracks = noise(s.h, s.w, 7, 70, seed + 2, 1.9) + 0.5 * noise(s.h, s.w, 2.5, 30, seed + 3)
        wall = smooth(0.30, 0.42, t)
        gx = np.gradient(nd.gaussian_filter(cracks, 0.4 * S), 1 / S, axis=1)
        nx = 0.85 * np.sign(v) * np.abs(v) ** 2.2 - 1.5 * gx * (0.35 + 0.65 * wall)
        rubble = noise(s.h, s.w, 4, 3, seed + 4)
        ny = -0.1 - 0.55 * (1 - wall) + 0.25 * np.gradient(rubble, 1 / S, axis=0) * (1 - wall)
        layer = noise(s.h, 4, 1, 5, seed + 5, 1.5)[:, :1] + 0.28 * noise(s.h, s.w, 60, 6, seed + 6)
        mid, light, dark = (np.array(c) for c in s.p["rock"])
        q = np.clip(0.5 + 0.36 * layer, 0, 1)[..., None]
        rgb = np.where(q > 0.5, mid + (light - mid) * (2 * q - 1), dark + (mid - dark) * 2 * q)
        rgb = rgb * (1 - 0.34 * smooth(0.5, 2.2, -cracks) * wall)[..., None] * (1 + 0.05 * rubble)[..., None]
        s.put(np.clip(s.lit(nx, ny, np.full_like(nx, 0.75), rgb), 0, 1.1), mask)


def saguaro(s, x, y, h, flower=None):
    if x + h < s.left or x - h > s.left + s.w / S:
        return
    lean, rgb, r = -np.sign(s.light[0]), np.array(s.p["green"]), h * 0.082
    spread = np.exp(-(((s.x - x - lean * h * 0.22) / (h * 0.36)) ** 2 + ((s.y - y - 1) / (h * 0.045)) ** 2))
    s.put((0.06, 0.03, 0.05), spread * 0.5 * (s.a > 0.5))

    def arm(side, low, out, top):
        a = np.linspace(0, np.pi / 2, 9)
        b = h * 0.1
        bend = [(x + side * (out - b + b * np.sin(q)) * 1.0, y - low - b + b * np.cos(q)) for q in a]
        return [(x, y - low), *bend, (x + side * out, y - top)]

    s.tube(arm(-1, h * 0.36, h * 0.27, h * 0.70), r * 0.72, rgb * 0.96, 9, True, 11)
    s.tube(arm(1, h * 0.25, h * 0.25, h * 0.54), r * 0.72, rgb * 0.96, 9, True, 12)
    s.tube([(x, y + 1), (x, y - h + r)], r, rgb, 13, True, 13, y - 0.2 * r)
    if flower is not None:
        for dx, dy in ((-0.5, -0.1), (0.5, -0.1), (-0.25, -0.55), (0.28, -0.55), (0, -0.25)):
            s.solid(circle(s, x + dx * r, y - h + dy * r, r * 0.42), flower, 2, shine=0.05)


def circle(s, x, y, rx, ry=None):
    ry = ry or rx
    return np.clip(0.5 + S * min(rx, ry) * (1 - np.sqrt(((s.x - x) / rx) ** 2 + ((s.y - y) / ry) ** 2)), 0, 1)


def boulder(s, x, y, w, seed, tall=0.75):
    if x + 2 * w < s.left or x - 2 * w > s.left + s.w / S:
        return
    lean = -np.sign(s.light[0])
    s.put((0.06, 0.03, 0.05), np.exp(-(((s.x - x - lean * w * 0.35) / (w * 1.15)) ** 2 + ((s.y - y) / (w * 0.13)) ** 2)) * 0.55 * (s.a > 0.5))
    angle = np.arctan2(s.y - y, s.x - x)
    edge = 1 + 0.10 * np.sin(3 * angle + seed) + 0.06 * np.sin(7 * angle + seed * 2)
    far = np.sqrt(((s.x - x) / w) ** 2 + ((s.y - y) / (w * tall)) ** 2) / edge
    mask = np.clip(0.5 + S * w * 0.5 * (1 - far), 0, 1) * smooth(1.0, 0.0, s.y - y - w * 0.06)
    s.solid(mask, np.array(s.p["rock"][0]) * 1.02, w * 0.7, 0.42, 0.02, seed, 0.10)


def pebbles(s, top, seed, count):
    r = np.random.default_rng(seed)
    lean = -np.sign(s.light[0])
    for _ in range(count):
        x, q = r.uniform(0, LAP), r.uniform(0.02, 1) ** 1.3
        size = 0.5 + 2.6 * q * r.uniform(0.3, 1)
        y = float(top(np.array(x))) + 5 + 180 * q
        tone = np.array(s.p["rock"][r.integers(0, 3)]) * r.uniform(0.8, 1.1) * (1 - 0.45 * q)
        for at in (x, x + LAP, x - LAP):
            x0, x1 = int((at - size * 3 - s.left) * S), int((at + size * 3 - s.left) * S)
            y0, y1 = int((y - size * 2 - s.top) * S), int((y + size * 2 - s.top) * S)
            if x0 < 0 or x1 >= s.w or y1 >= s.h:
                continue
            w = (slice(y0, y1), slice(x0, x1))
            dx, dy = (s.x[:, x0:x1] - at) / size, (s.y[y0:y1] - y) / (size * 0.62)
            s.put((0.05, 0.03, 0.05), 0.5 * np.exp(-(((dx - lean * 0.7) / 1.2) ** 2 + ((dy - 0.7) / 0.5) ** 2) * 1.6), w)
            d = dx * dx + dy * dy
            nz = np.sqrt(np.clip(1 - d, 0.02, 1))
            s.put(np.clip(s.lit(*np.broadcast_arrays(dx, dy, nz), np.ones((*d.shape, 3)) * tone), 0, 1), smooth(1.12, 0.88, d), w)


def brush(s, x, y, size, seed):
    """A dry bush: thin twigs that fan out."""
    r = np.random.default_rng(seed)
    for _ in range(26):
        a = r.uniform(-1.25, 1.25)
        long = size * r.uniform(0.6, 1.1)
        bend = r.uniform(-0.3, 0.3)
        pts = [(x + long * t * np.sin(a + bend * t) + r.uniform(-0.2, 0.2), y - long * t * np.cos(a + bend * t)) for t in np.linspace(0, 1, 5)]
        tone = np.array([0.74, 0.62, 0.38]) * r.uniform(0.6, 1.1)
        s.tube(pts, 0.34, tone * (1, 1, 1.05), seed=seed)


def land(place):
    p = PLACES[place]
    night = place == "night"
    boxes = {"far": (235, 480), "mid": (285, 545), "near": (250, 640)}

    s = Sheet(LAP, 245, 0, 235, place)
    dune(s, waves(352, 12, 7.1, (3, 7, 13)), 20, 0.0, 60)
    s.haze(0.62)
    for i, (x, w, h) in enumerate(((120, 134, 98), (330, 78, 60), (560, 176, 82)) if not night else ((300, 146, 102), (590, 90, 62), (70, 70, 46))):
        mesa(s, x, 392, w, h, 30 + 10 * i)
    s.haze((0.30 if night else 0.24) + 0.30 * smooth(300, 400, s.y))
    dune(s, waves(374, 16, 4.2), 60, 0.02, 60)
    s.haze(0.16 + 0.18 * smooth(360, 440, s.y))
    yield "far", s

    s = Sheet(LAP, 260, 0, 285, place)
    top = waves(408, 13, 2.4)
    dune(s, top, 70, 0.05, 60)
    for i in range(0, 12, 3):
        x = i * 60 + (i * 37) % 31
        saguaro(s, x, float(top(np.array(x))) + 4, 36 + (i * 7) % 20)
    s.haze(0.22)
    top = waves(424, 12, 1.3, (2, 3, 7))
    dune(s, top, 80, 0.07, 70)
    for i in range(1, 12):
        x = i * 60 + (i * 37) % 31
        if i % 3 == 1:
            boulder(s, x, float(top(np.array(x))) + 4, 9 + i % 4, i)
        elif i % 3 == 2:
            brush(s, x, float(top(np.array(x))) + 3, 9, i)
    s.haze(0.08)
    yield "mid", s

    s = Sheet(LAP, 390, 0, 250, place)

    def line(x):
        return ground(p["hill"], x)

    d = s.y - line(s.x)
    down = np.maximum(d, 0)
    light, dark = (np.array(c) for c in p["ground"])
    slope = (line(s.x + 2) - line(s.x - 2)) / 4 * np.sign(s.light[0])
    t = 1 - 0.92 * smooth(0, 190, down) ** 0.8 + 0.5 * slope * np.exp(-down / 26)
    close = smooth(0, 150, down)
    t += (0.055 * noise(s.h, s.w, 90, 7, 90) + 0.05 * noise(s.h, s.w, 16, 2.5, 91)) * (1 - 0.5 * close)
    t += 0.05 * noise(s.h, s.w, 34, 9, 92) * close + 0.035 * noise(s.h, s.w, 1, 0.7, 93, 0.5)
    t += 0.12 * np.exp(-down / 1.2)
    cracks = np.abs(noise(s.h, s.w, 30, 8, 94, 1.3))
    t -= 0.11 * smooth(0.05, 0.0, cracks) * smooth(10, 50, down)
    s.put((dark + (light - dark) * np.clip(t, 0, 1.2)[..., None]) * (0.56 if night else 1), smooth(-0.15, 0.15, d))
    pebbles(s, line, 95, 330)
    for i in range(6):
        x = 185 + i * 68 + (i * 29) % 23
        y = float(line(np.array(x)))
        if i % 2 == 0:
            saguaro(s, x, y + 4, 74 + (i * 19) % 40, (0.62, 0.55, 0.85) if night else (0.93, 0.42, 0.50))
        else:
            boulder(s, x, y + 5, 17, 100 + i)
            brush(s, x + 24, y + 3, 11, i)
    yield "near", s
    assert all(box[1] - box[0] == size for box, size in zip(boxes.values(), (245, 260, 390), strict=True))


def sky(place):
    s = Sheet(360, 640, 0, 0, place)
    y = np.broadcast_to(s.y, s.a.shape)
    if place == "sunny":
        stops, colors = (0, 150, 300, 400), ((0.17, 0.43, 0.66), (0.38, 0.65, 0.79), (0.80, 0.84, 0.76), (0.98, 0.86, 0.66))
    else:
        stops, colors = (0, 170, 320, 420), ((0.015, 0.02, 0.07), (0.05, 0.065, 0.17), (0.13, 0.13, 0.29), (0.26, 0.21, 0.38))
    s.put(np.dstack([np.interp(y, stops, [c[i] for c in colors]) for i in range(3)]), np.ones_like(s.a))
    if place == "sunny":
        far = np.hypot(s.x - 262, s.y - 165)
        veil = np.clip(noise(s.h, s.w, 130, 12, 3) + 0.4 * noise(s.h, s.w, 30, 4, 4) - 0.3, 0, 3) * smooth(420, 40, y)
        s.rgb += 0.07 * veil[..., None]
        glow = (0.80 * np.exp(-np.maximum(far - 20, 0) / 24) + 0.42 * np.exp(-far / 100)).clip(0, 0.92)[..., None]
        s.rgb += (np.array([1.0, 0.93, 0.74]) - s.rgb) * glow
        s.put((1.0, 0.985, 0.90), smooth(23, 20.5, far))
    else:
        across = (s.x - 200) * 0.80 + (s.y - 170) * 0.60
        cloud = noise(s.h, s.w, 50, 50, 6)
        way = np.exp(-(((across + 14 * cloud) / 58) ** 2)) * (0.6 + 0.4 * np.clip(noise(s.h, s.w, 22, 22, 7), -1, 2)) * smooth(400, 250, y)
        s.rgb += np.array([0.30, 0.27, 0.42])[None, None] * (0.42 * np.clip(way, 0, 2))[..., None]
        r = np.random.default_rng(8)
        for _ in range(900):
            x, q, bright = r.uniform(2, 357), r.uniform(2, 380), r.uniform(0.1, 0.55) ** 1.5
            i, j = int(q * S), int(x * S)
            s.rgb[i : i + 3, j : j + 3] += bright * np.array([0.9, 0.92, 1.0])
        x, yy = (s.x - 92) / 30, (s.y - 150) / 30
        d = np.hypot(x, yy)
        s.rgb += np.array([0.55, 0.60, 0.85]) * (0.30 * np.exp(-np.maximum(d - 1, 0) * 1.5) + 0.10 * np.exp(-np.maximum(d - 1, 0) / 3))[..., None]
        nz = np.sqrt(np.clip(1 - d * d, 0, 1))
        seas = smooth(0.0, 1.3, noise(s.h, s.w, 16, 15, 12))
        height = 0.25 * noise(s.h, s.w, 3, 3, 13)
        rng = np.random.default_rng(14)
        for _ in range(38):
            cx, cy, cr = rng.uniform(-0.9, 0.9), rng.uniform(-0.9, 0.9), 0.02 + 0.13 * rng.uniform(0, 1) ** 3
            e = np.hypot(x - cx, yy - cy) / cr
            height += 4 * cr * (np.exp(-((e - 1) ** 2) * 9) - 0.9 * np.exp(-(e**4)))
        gy, gx = np.gradient(nd.gaussian_filter(height, 0.3 * S), 1 / S)
        face = (0.80 + 0.20 * nz - 0.30 * seas + 0.20 * np.clip(gx + gy, -1, 1))[..., None] * np.array([0.97, 0.95, 0.87])
        s.put(face, smooth(1.01, 0.985, d))
    return s


def cloud(place):
    """One soft cloud, 150 by 66 units, lit from where the light is."""
    s = Sheet(150, 66, 0, 0, place)
    full = np.zeros_like(s.a)
    for x, y, r in ((30, 46, 13), (48, 36, 18), (70, 27, 22), (94, 33, 19), (114, 43, 14), (75, 46, 20), (128, 50, 7), (18, 51, 7)):
        full += np.exp(-(((s.x - x) / r) ** 2 + ((s.y - y) / (r * 0.86)) ** 2) * 1.5)
    full *= smooth(63, 50, s.y)
    puff = noise(s.h, s.w, 9, 8, 21, 1.5)
    thick = full * (1 + 0.20 * puff) + 0.06 * puff
    lump = nd.gaussian_filter(thick * 14 + 1.3 * noise(s.h, s.w, 7, 6, 22, 2.0), 0.9 * S)
    gy, gx = np.gradient(lump, 1 / S)
    lx, ly, _ = s.light
    lit = np.clip(0.60 - 0.34 * (gx * lx + gy * ly) - 0.25 * smooth(25, 60, s.y), 0, 1)[..., None]
    low, top = ((np.array((0.74, 0.76, 0.82)), np.array((1.0, 0.985, 0.94))) if place == "sunny" else (np.array((0.07, 0.08, 0.17)), np.array((0.27, 0.29, 0.47))))
    s.put(low + (top - low) * lit, smooth(0.30, 0.75, thick) * (0.96 if place == "sunny" else 0.8))
    return s


# ---------------------------------------------------------------- the things
RECORD = """
var ops, m, stack, path, c;
function now(x, y) { return [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]]; }
function mul(a, b, d, e, f, g) { m = [m[0]*a + m[2]*b, m[1]*a + m[3]*b, m[0]*d + m[2]*e, m[1]*d + m[3]*e, m[0]*f + m[2]*g + m[4], m[1]*f + m[3]*g + m[5]]; }
function fresh() { ops = []; m = [1, 0, 0, 1, 0, 0]; stack = []; path = [];
  c = { lineWidth: 1, lineCap: "butt", fillStyle: "#000", strokeStyle: "#000", globalCompositeOperation: "source-over",
    save: function () { stack.push([m, this.globalCompositeOperation]); }, restore: function () { var s = stack.pop(); m = s[0]; this.globalCompositeOperation = s[1]; },
    translate: function (x, y) { mul(1, 0, 0, 1, x, y); }, scale: function (x, y) { mul(x, 0, 0, y, 0, 0); },
    rotate: function (a) { mul(Math.cos(a), Math.sin(a), -Math.sin(a), Math.cos(a), 0, 0); },
    beginPath: function () { path = []; }, moveTo: function (x, y) { path.push(["M", x, y]); }, lineTo: function (x, y) { path.push(["L", x, y]); },
    quadraticCurveTo: function (a, b, x, y) { path.push(["Q", a, b, x, y]); }, bezierCurveTo: function (a, b, d, e, x, y) { path.push(["C", a, b, d, e, x, y]); },
    arc: function (x, y, r, a, b) { path.push(["A", x, y, r, a, b]); }, closePath: function () { path.push(["Z"]); },
    fill: function () { ops.push({ t: "fill", d: path, m: m, style: this.fillStyle, cut: this.globalCompositeOperation === "destination-out" }); },
    stroke: function () { ops.push({ t: "stroke", d: path, m: m, style: this.strokeStyle, w: this.lineWidth }); },
    fillRect: function (x, y, w, h) { ops.push({ t: "fill", d: [["M", x, y], ["L", x + w, y], ["L", x + w, y + h], ["L", x, y + h], ["Z"]], m: m, style: this.fillStyle }); } }; }
cactus = function (c, x, y, h, a, b, flower) { ops.push({ t: "cactus", x: x, y: y, h: h, flower: !!flower }); };
shadow = function (c, x, y, w) { ops.push({ t: "shadow", x: x, y: y, w: w }); };
var all = {}; for (var name in THINGS) { fresh(); var t = THINGS[name]; t[5](c); all[name] = { box: t.slice(0, 4), ops: ops }; }
console.log(JSON.stringify({ things: all, sets: SETS, light: LIGHT }));
"""
# How a thing feels where it is not plain: how uneven, how much it shines, how round
FEEL = {
    "rock": (0.55, 0.02, 16), "van": (0.0, 0.5, 5), "basket": (0.05, 0.25, 9), "skate": (0.0, 0.3, 3), "fire": (0.22, 0.03, 9),
    "bag": (0.10, 0.08, 7), "pillow": (0.05, 0.05, 6), "shades": (0.0, 0.9, 4), "stick": (0.03, 0.5, 4),
}

GLOWS = {"#ffd98a", "#fff3c4", "#cfc9f2"}


def rgba(style):
    if style.startswith("rgba"):
        r, g, b, a = style[5:-1].split(",")
        return np.array([float(r), float(g), float(b)]) / 255, float(a)
    q = QColor(style)
    return np.array([q.redF(), q.greenF(), q.blueF()]), 1.0


def outline(s, op):
    path = QPainterPath()
    for one in op["d"]:
        kind, v = one[0], one[1:]
        if kind == "M":
            path.moveTo(*v)
        elif kind == "L":
            path.lineTo(*v)
        elif kind == "Q":
            path.quadTo(*v)
        elif kind == "C":
            path.cubicTo(*v)
        elif kind == "Z":
            path.closeSubpath()
        else:
            x, y, r, a, b = v
            box, turn = QRectF(x - r, y - r, 2 * r, 2 * r), -np.degrees(b - a)
            if abs(turn) > 359.9:
                path.addEllipse(QPointF(x, y), r, r)
            else:
                path.arcMoveTo(box, -np.degrees(a))
                path.arcTo(box, -np.degrees(a), turn)
    im = QImage(s.w, s.h, QImage.Format_ARGB32_Premultiplied)
    im.fill(0)
    p = QPainter(im)
    p.setRenderHint(QPainter.Antialiasing)
    p.setTransform(QTransform(*op["m"]) * QTransform(S, 0, 0, S, -s.left * S, -s.top * S))
    if op["t"] == "fill":
        p.fillPath(path, QColor("white"))
    else:
        p.strokePath(path, QPen(QColor("white"), op["w"], Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.end()
    bits = im.constBits()
    bits.setsize(im.byteCount())
    return np.frombuffer(bytes(bits), np.uint8).reshape(s.h, s.w, 4)[..., 3] / 255


def flame(s):
    """A flame from its hot, bright inside to its red, thin edge."""
    wind = 2.2 * noise(s.h, s.w, 9, 11, 41, 2) * smooth(6, -24, s.y)
    x, up = s.x + wind, 9 - s.y
    wide = 12.5 * np.sin(np.pi / 2 * np.clip((up + 1) / 15, 0, 1)) * np.clip(1 - up / 42, 0, 1) ** 0.8
    heat = np.clip(1 - np.abs(x) / np.maximum(wide, 0.01), 0, 1) * smooth(-0.5, 2, up)
    heat = np.maximum(heat, 0.75 * np.clip(1 - np.hypot((x - 7) / 4, (up - 15) / 11), 0, 1))
    tone = np.clip(heat * 1.25 + 0.22 - up / 90, 0, 1)
    stops = (0, 0.35, 0.65, 1)
    rgb = np.dstack([np.interp(tone, stops, v) for v in ((0.75, 0.96, 1.0, 1.0), (0.14, 0.42, 0.76, 0.97), (0.05, 0.08, 0.22, 0.78))])
    s.put(rgb, smooth(0.0, 0.32, heat) * 0.97)


def ledge(s):
    """A flat, warm rock to lie on."""
    bent = 2.6 * noise(s.h, s.w, 17, 12, 61) + 0.8 * noise(s.h, s.w, 5, 4, 62)
    up = -s.y / 38
    wide = 76 - 9 * np.clip(up, 0, 1) ** 2 + bent
    top = 37.3 - 0.05 * bent - 4 * smooth(50, 68, np.abs(s.x + 2))
    mask = smooth(0.4, -0.4, np.abs(s.x) - wide) * smooth(0.3, -0.3, -s.y - top) * smooth(0.4, -0.4, s.y - 2 - 1.2 * np.sqrt(np.clip(1 - (s.x / 75) ** 2, 0, 1)))
    s.solid(mask, np.array(s.p["rock"][0]) * 1.04, 15, 0.55, 0.02, 64, 0.12, (9, 2.2))
    light = smooth(-27, -36, s.y + 0.8 * bent) * mask  # the top is in the sun
    s.rgb += (np.array(s.p["rock"][1]) * np.array(s.p["key"]) - s.rgb) * (0.55 * light)[..., None]


def thing(name, one, place):
    w, h, left, top = one["box"]
    s = Sheet(w, h, -left, -top, place)
    rough, shine, round_ = FEEL.get(name, (0.04, 0.12, 7))
    if name == "flame":
        flame(s)
        return s
    if name == "glow":
        d = np.hypot(s.x, s.y * 1.25)
        s.put((1.0, 0.56, 0.22), 0.40 * np.clip(1 - d / 92, 0, 1) ** 2.4)
        pool = np.hypot(s.x / 90, (s.y - 27) / 17)  # on the ground around it
        s.put((1.0, 0.58, 0.26), 0.42 * np.clip(1 - pool, 0, 1) ** 1.4)
        return s
    if name == "shade":
        s.put((0.03, 0.02, 0.05), 0.62 * np.exp(-(((s.x / 15) ** 2 + (s.y / 2.7) ** 2) ** 1.0)))
        return s
    for i, op in enumerate(one["ops"]):
        if op["t"] == "cactus":
            saguaro(s, op["x"], op["y"], op["h"], (0.93, 0.42, 0.50) if op["flower"] else None)
            continue
        if op["t"] == "shadow":
            s.put((0.03, 0.02, 0.04), 0.6 * np.exp(-(((s.x - op["x"]) / (op["w"] * 0.62)) ** 2 + ((s.y - op["y"]) / (op["w"] * 0.07)) ** 2)))
            continue
        mask = outline(s, op)
        if name == "rock":
            if i == 1:
                ledge(s)
            continue
        if op.get("cut"):
            s.a *= 1 - mask
            continue
        rgb, a = rgba(op["style"])
        if a < 0.45:
            s.put(rgb, nd.gaussian_filter(mask, 1.6 * S) * a)
        elif a < 1:
            s.put(rgb, mask * a)
        elif op["style"] in GLOWS:  # it gives light
            s.put(rgb, mask)
            s.put(np.array([1.0, 0.95, 0.80]), nd.gaussian_filter(mask, 1.2 * S) * mask * 0.55)
        else:
            wood = name in ("fire", "stick") and op["t"] == "stroke"
            s.solid(mask, rgb, round_, rough * (2 if wood else 1), shine, 50 + i, 0.16 if wood else 0.05, (14, 1.2) if wood else (3, 3))
    if name == "fire":  # the fire shines on what lies around it
        warm = np.exp(-np.hypot(s.x - 4, (s.y + 8) * 1.2) / 24)
        s.rgb += (s.rgb * 2.6 + 0.10) * np.array([1.0, 0.52, 0.20]) * warm[..., None]
    if name == "van":  # light in the windows
        for x in (-50, -22):
            box = smooth(0, 2, s.x - x) * smooth(24, 22, s.x - x) * smooth(-75, -73, s.y) * smooth(-52, -54, s.y)
            s.rgb += np.array([1.0, 0.72, 0.34]) * (box * (0.55 + 0.25 * smooth(-50, -76, s.y)))[..., None]
    return s


def mix(a, b, t):
    """Two colors, or two pictures of colors."""
    t = np.asarray(t, float)[..., None]
    return a * (1 - t) + b * t


def width(part, way):
    """Half the width of a part of the lizard along its way, as in the shader of SaverLizardTrip.qml."""
    halfway = np.sqrt(np.clip(1 - (2 * way - 1) ** 2, 0, 1))
    if part == "body":
        s = -0.2 + 4.3 * way
        return 0.5 + 9.3 * smooth(-0.1, 2.25, s) * smooth(-0.9, 1.6, s) + smooth(1.9, 2.5, s) - 3.3 * smooth(2.7, 3.8, s)
    if part == "head":
        back = np.minimum(0, (way - 0.36) / 0.36)
        wide = np.where(way < 0.36, 9.4 * np.sqrt(np.clip(1 + back**3, 0, 1)), 9.4 - 4.7 * smooth(0.36, 0.84, way))
        return wide * np.sqrt(np.clip((1 - way) * 7, 0, 1))
    if part == "leg":
        return 7.4 - 5.2 * smooth(0.05, 0.75, way)
    if part == "arm":
        return 4.0 - 2.0 * smooth(0.1, 0.7, way) + 1.5 * smooth(0.80, 0.93, way)
    return {"foot": 2.5 - 0.6 * way, "jaw": 4.6 * halfway}[part]


def scales(part, way, v, skin, band):
    """The colors of a part, how much of it there is (gaps between the fingers), and where each spot looks to: across, along, to us."""
    long, size = {"body": (90.3, 2.1), "head": (38, 1.7), "jaw": (33, 1.7), "leg": (28, 1.6), "arm": (28, 1.6), "foot": (17, 1.6)}[part]
    qx, qy = way * long / size, np.arcsin(v * 0.98) * width(part, way) / size
    qx = qx + 0.5 * (np.floor(qy) % 2)  # rows that are shifted against each other, each a little round
    chance = np.sin(np.floor(qx) * 12.99 + np.floor(qy) * 78.23) * 437.6 % 1
    qx, qy = qx % 1 - 0.5, qy % 1 - 0.5
    pale, dark = skin * 0.34 + np.array([1.0, 0.93, 0.80]) * 0.66, skin * 0.275 + band * 0.45
    c = mix(skin * 0.72, skin, smooth(-1.0, -0.2, v))
    a = np.ones_like(v)
    if part == "body":
        s = -0.2 + 4.3 * way
        c = mix(c, pale, smooth(0.25, 0.80, v) * smooth(0.2, 1.8, s))
        wave = np.sin(s * 9.6 + 0.9 * np.sin(v * 3.0 + s * 4.0)) + 0.35 * np.sin(s * 23.0 + v * 5.0)  # bands, broken toward the neck
        bands = smooth(0.15, 0.65, wave) * (1 - smooth(0.0, 0.55 + 0.4 * (1 - smooth(1.0, 2.0, s)), v))
        c = mix(c, dark, bands * (0.90 - 0.35 * smooth(1.5, 3.2, s)))
    elif part == "jaw":
        c = mix(pale * 0.95, pale * 0.95, np.zeros_like(v))
    elif part == "head":
        c = mix(c, pale, smooth(0.30, 0.85, v))
        stripe = smooth(0.22, 0.05, np.abs(v + 0.05 - 0.35 * (0.45 - way))) * (1 - smooth(0.34, 0.42, way))  # from the eye to the neck
        c = mix(c, dark, 0.75 * stripe)
        c = mix(c, dark, 0.35 * (chance > 0.72) * (1 - smooth(-0.1, 0.3, v)))
    else:
        c = mix(c, dark, 0.45 * (chance > 0.78) * (1 - smooth(0.55, 0.8, way)))
        toes = {"foot": smooth(0.66, 0.72, way), "arm": smooth(0.90, 0.94, way)}.get(part, np.zeros_like(v))
        gap = np.abs(v * 1.5 % 1 - 0.5) * 2
        if part == "arm":
            a = 1 - toes * smooth(0.62, 0.95, gap)
        c = c * (1 - 0.30 * toes * smooth(0.65, 0.95, gap))[..., None]
    c = c * ((1.07 - 0.42 * (qx * qx + qy * qy)) * (0.95 + 0.10 * chance))[..., None]
    return c, a, np.stack([v + 0.34 * qy, 0.34 * qx, np.sqrt(1.02 - v * v)], -1)


def eye(way, v, skin, band, wide_open, right):
    """Lids, a golden iris, an upright pupil, and the light in it, which comes from the ``right`` (1) or the left (-1)."""
    x = 2 * way - 1
    y = v * np.sqrt(np.clip(1 - x * x, 0, 1))
    r = np.hypot(x, y)
    pale = skin * 0.34 + np.array([1.0, 0.93, 0.80]) * 0.66
    lid = np.maximum(smooth(0.72, 0.80, r), smooth(0.74 * wide_open - 0.05, 0.74 * wide_open + 0.05, np.abs(y + 0.05)))
    iris = mix(np.array([1.0, 0.80, 0.30]), np.array([0.62, 0.30, 0.06]), smooth(0.15, 0.75, r))
    iris = iris * (0.9 + 0.16 * np.sin(np.arctan2(y, x) * 22))[..., None]
    iris = mix(iris, np.array([0.03, 0.02, 0.03]), smooth(1.12, 0.90, np.hypot((x - 0.06) / 0.27, y / 0.58)))
    iris = iris * (0.55 + 0.45 * smooth(-0.75, -0.15, y))[..., None]  # the upper lid shades it
    c = mix(iris, mix(skin * 0.62, pale, 0.25 * smooth(0.8, 1.0, r)), lid)
    if wide_open > 0.3:
        c = mix(c, np.array([0.05, 0.03, 0.05]), 0.7 * smooth(0.10, 0.0, np.abs(r - 0.76)))
    else:
        c = mix(c, band * 0.6, smooth(0.09, 0.03, np.abs(y + 0.02)) * (r < 0.8))
    spot = 1.1 * smooth(0.17, 0.10, np.hypot(x - 0.27 * right, y + 0.30)) + 0.25 * smooth(0.55, 0.0, np.hypot(x + 0.2, y - 0.35))
    return c + ((1 - lid) * spot)[..., None], np.ones_like(v), np.stack([y, x, np.sqrt(np.clip(1 - r * r, 0.05, 1))], -1)


def coat(place, mood):
    """The lizard laid out flat: its colors at one place, and where each spot looks to."""
    fine, side = 4, 512
    source = (ROOT / "SaverLizardTrip.qml").read_text(encoding="utf-8")
    number = r"(\d+\.0)(?: \+ 72\.0[^,]*)?"
    rects = {}
    for line in source.splitlines():
        found, names = re.findall(rf"vec4\({number}, {number}, {number}, {number}\)", line), line.split("//")[-1].split(":")[0].split(",")
        if "rect = " in line:
            rects.update({name.strip(): [float(n) for n in one] for name, one in zip(names, found, strict=True)})
    for frame in (1, 2, 3):
        rects[f"eye{frame}"] = [rects["eye"][0] + 72 * frame, *rects["eye"][1:]]
    skin, band = (np.array([int(mood[name][i : i + 2], 16) for i in (1, 3, 5)]) / 255 for name in ("skin", "band"))
    right = 1 if mood["right"] else -1
    out, known = np.zeros((side, side, 7)), np.zeros((side, side), bool)
    for name, (left, long, middle, half) in rects.items():
        x0, x1, y0, y1 = int(left), int(left + long), int(middle - half), int(middle + half)
        way = np.broadcast_to(((np.arange((x1 - x0) * fine) + 0.5) / fine / long)[None], ((y1 - y0) * fine, (x1 - x0) * fine))
        v = np.broadcast_to((((np.arange((y1 - y0) * fine) + 0.5) / fine - half) / half)[:, None], way.shape)
        if name == "dark":
            c, a, n = mix(band * 0.55, band * 0.55, np.zeros_like(v)), np.ones_like(v), np.stack([v, 0 * v, np.sqrt(1.02 - v * v)], -1)
        elif name.startswith("eye"):
            c, a, n = eye(way, v, skin, band, 1 - int(name[3:] or 0) / 3, right)
        else:
            c, a, n = scales(name, way, v, skin, band)
        n = n / np.linalg.norm(n, axis=-1, keepdims=True)
        whole = np.concatenate([np.clip(c, 0, 1), a[..., None], n * 0.5 + 0.5], -1)
        out[y0:y1, x0:x1] = whole.reshape(y1 - y0, fine, x1 - x0, fine, 7).mean((1, 3))
        known[y0:y1, x0:x1] = True
    near = nd.distance_transform_edt(~known, return_distances=False, return_indices=True)
    out = (out[near[0], near[1]] * 255 + 0.5).astype(np.uint8)  # no gaps: from far away, neighbors run into each other
    return Image.fromarray(out[..., :4], "RGBA"), Image.fromarray(out[..., 4:], "RGB")


def main():
    source = (ROOT / "LizardScenes.js").read_text(encoding="utf-8") + RECORD
    told = json.loads(subprocess.run(["node", "-"], input=source, capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    only = [name for name in sys.argv[1:] if name not in PLACES]
    if not only or "coat" in only:
        walk = (ROOT / "LizardWalk.js").read_text(encoding="utf-8").replace(".pragma library", "")
        moods = json.loads(subprocess.run(["node", "-"], input=walk + "\nconsole.log(JSON.stringify(MOODS));", capture_output=True, text=True, check=True).stdout)
        (ROOT / "lizard" / "coat").mkdir(parents=True, exist_ok=True)
        for place, mood in moods.items():
            mood["right"] = told["light"][place][0][0] > 0
            colors, shape = coat(place, mood)
            colors.save(ROOT / "lizard" / "coat" / f"{place}.png", optimize=True)
        shape.save(ROOT / "lizard" / "coat" / "shape.png", optimize=True)
    for place in [name for name in sys.argv[1:] if name in PLACES] or PLACES:
        to = ROOT / "lizard" / place
        for name, s in land(place) if not only else ():
            for part in (0, 1):
                half = Sheet(360, s.h / S, 360 * part, s.top, place)
                cut = slice(360 * S * part, 360 * S * (part + 1))
                half.rgb, half.a = s.rgb[:, cut], s.a[:, cut]
                half.save(to / f"{name}-{part}")
        for name, paint in (("sky", sky), ("cloud", cloud)):
            if not only or name in only:
                paint(place).save(to / name)
        one = told["sets"][place]
        names = {"shade", one["ride"], *one["move"].values(), *(line[0] for line in one["stand"] + one.get("lie", []))}
        for name in sorted(names - {""} if not only else names & set(only)):
            thing(name, told["things"][name], place).save(to / name)


if __name__ == "__main__":
    main()
