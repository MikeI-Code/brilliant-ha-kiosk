"""Paints the lizard's places for the screensaver (``native/SaverLizardTrip.qml``) into ``native/lizard/``.

Run it after a change of ``LizardScenes.js``: ``python tools/paint_lizard_land.py [place ...] [land|things|coat|picture ...]``. It needs Node.js, numpy, scipy,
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
from PyQt5.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF, QTransform
from scipy import ndimage as nd

ROOT = pathlib.Path(__file__).resolve().parent.parent / "native"
S, OUT = 4, 2  # pixels for one unit while painting, and in the picture
LAP, LINE = 720, 452
PLACES = {
    "sunny": {
        "hill": 15, "light": (0.55, -0.56, 0.62), "key": (1.12, 0.98, 0.78), "fill": (0.40, 0.42, 0.50), "haze": (0.96, 0.84, 0.68),
        "rock": ((0.80, 0.45, 0.28), (0.93, 0.67, 0.45), (0.60, 0.30, 0.21)), "sand": ((0.97, 0.76, 0.50), (0.70, 0.42, 0.28)),
        "ground": ((0.86, 0.58, 0.36), (0.34, 0.17, 0.12)), "green": (0.30, 0.47, 0.27),
        "cloud": ((0.74, 0.76, 0.82), (1.0, 0.985, 0.94), 0.96),
    },
    "night": {
        "hill": 7, "light": (-0.52, -0.60, 0.60), "key": (0.50, 0.56, 0.86), "fill": (0.17, 0.17, 0.34), "haze": (0.20, 0.19, 0.38),
        "rock": ((0.62, 0.48, 0.58), (0.78, 0.66, 0.74), (0.42, 0.33, 0.46)), "sand": ((0.66, 0.58, 0.74), (0.36, 0.32, 0.50)),
        "ground": ((0.52, 0.44, 0.58), (0.09, 0.08, 0.16)), "green": (0.30, 0.42, 0.44),
        "cloud": ((0.07, 0.08, 0.17), (0.27, 0.29, 0.47), 0.8),
    },
    "cloudy": {
        "hill": 18, "light": (0.2, -0.75, 0.63), "key": (0.66, 0.68, 0.68), "fill": (0.50, 0.53, 0.56), "haze": (0.71, 0.77, 0.78),
        "rock": ((0.52, 0.52, 0.50), (0.68, 0.68, 0.64), (0.38, 0.38, 0.38)), "ground": ((0.44, 0.58, 0.30), (0.10, 0.20, 0.10)),
        "leaf": ((0.10, 0.20, 0.10), (0.26, 0.42, 0.20), (0.52, 0.66, 0.34)), "bark": (0.42, 0.34, 0.28), "cloud": ((0.66, 0.70, 0.74), (0.93, 0.95, 0.95), 0.62),
        "sky": ((0, 180, 330, 430), ((0.47, 0.57, 0.65), (0.64, 0.71, 0.75), (0.79, 0.83, 0.83), (0.88, 0.89, 0.85))),
    },
    "rainy": {
        "hill": 14, "light": (-0.2, -0.75, 0.63), "key": (0.42, 0.50, 0.56), "fill": (0.30, 0.36, 0.42), "haze": (0.27, 0.35, 0.41),
        "rock": ((0.40, 0.44, 0.46), (0.52, 0.56, 0.58), (0.28, 0.32, 0.35)), "ground": ((0.24, 0.37, 0.27), (0.045, 0.09, 0.075)),
        "leaf": ((0.05, 0.11, 0.09), (0.13, 0.24, 0.17), (0.27, 0.41, 0.29)), "needle": ((0.03, 0.08, 0.08), (0.085, 0.18, 0.16), (0.21, 0.34, 0.29)),
        "bark": (0.40, 0.33, 0.29), "cloud": ((0.13, 0.18, 0.24), (0.32, 0.40, 0.47), 0.55),
        "sky": ((0, 170, 320, 430), ((0.10, 0.14, 0.20), (0.18, 0.25, 0.32), (0.29, 0.37, 0.42), (0.37, 0.45, 0.48))),
    },
    "snowy": {
        "hill": 32, "light": (0.3, -0.72, 0.63), "key": (0.62, 0.62, 0.64), "fill": (0.42, 0.48, 0.60), "haze": (0.72, 0.79, 0.88),
        "rock": ((0.50, 0.53, 0.58), (0.66, 0.69, 0.74), (0.36, 0.39, 0.46)), "ground": ((0.96, 0.98, 1.0), (0.66, 0.75, 0.88)),
        "needle": ((0.06, 0.14, 0.16), (0.14, 0.28, 0.28), (0.28, 0.44, 0.42)), "bark": (0.46, 0.37, 0.32), "cloud": ((0.64, 0.70, 0.79), (0.90, 0.93, 0.97), 0.60),
        "sky": ((0, 180, 320, 430), ((0.46, 0.55, 0.68), (0.62, 0.70, 0.81), (0.77, 0.83, 0.90), (0.88, 0.91, 0.95))),
    },
    "windy": {
        "hill": 16, "light": (0.45, -0.62, 0.64), "key": (0.98, 0.90, 0.70), "fill": (0.40, 0.43, 0.48), "haze": (0.76, 0.82, 0.76),
        "rock": ((0.60, 0.54, 0.44), (0.76, 0.70, 0.56), (0.42, 0.38, 0.32)), "ground": ((0.66, 0.68, 0.30), (0.17, 0.22, 0.08)),
        "leaf": ((0.46, 0.24, 0.07), (0.76, 0.48, 0.14), (0.97, 0.77, 0.31)), "bark": (0.40, 0.31, 0.24), "cloud": ((0.74, 0.79, 0.83), (1.0, 0.99, 0.95), 0.93),
        "sky": ((0, 170, 320, 430), ((0.25, 0.49, 0.66), (0.47, 0.69, 0.78), (0.76, 0.85, 0.80), (0.94, 0.90, 0.75))), "tips": (0.92, 0.80, 0.42),
        "tints": ((1, 1, 1), (1.02, 0.80, 0.75), (0.98, 0.72, 0.62), (0.80, 1.02, 0.95), (0.72, 1.0, 0.9), (1.05, 1.06, 0.9)),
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
    if "sky" in PLACES[place]:
        yield from green_land(place)
        return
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
    if "sky" in PLACES[place]:
        return green_sky(place)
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
    low, top, thickness = PLACES[place]["cloud"]
    s.put(np.array(low) + (np.array(top) - np.array(low)) * lit, smooth(0.30, 0.75, thick) * thickness)
    if thickness < 0.7 and place != "night":  # the sky is closed: only a brighter shred of it
        s.rgb, s.a = (nd.gaussian_filter(v, (2.0 * S, 4.5 * S) + (0,) * (v.ndim - 2)) for v in (s.rgb * s.a[..., None], s.a))
        s.rgb /= np.maximum(s.a, 1e-3)[..., None]
    return s


# ---------------------------------------------------------------- green and white land
def strokes(s, paint):
    """What ``paint`` draws with Qt's painter, in units; for what has thousands of parts, such as leaves."""
    im = QImage(s.w, s.h, QImage.Format_ARGB32_Premultiplied)
    im.fill(0)
    p = QPainter(im)
    p.setRenderHint(QPainter.Antialiasing)
    p.setTransform(QTransform(S, 0, 0, S, -s.left * S, -s.top * S))
    paint(p)
    p.end()
    bits = im.constBits()
    bits.setsize(im.byteCount())
    v = np.frombuffer(bytes(bits), np.uint8).reshape(s.h, s.w, 4) / 255
    s.put(v[..., 2::-1] / np.maximum(v[..., 3:], 1e-3), v[..., 3])


def ink(rgb, a=1.0):
    return QColor.fromRgbF(*(float(np.clip(v, 0, 1)) for v in rgb), a)


def everywhere(s, x, wide):
    """The places of something at x that can be seen: the land is the same again after LAP."""
    return [v for v in (x - LAP, x, x + LAP) if v + wide > s.left and v - wide < s.left + s.w / S]


def shaded(s, rgb, n):
    """One color in the light of the place, for a spot that looks to n."""
    d = max(0.0, float(np.dot(n, s.light)))
    return np.asarray(rgb) * (np.array(s.p["fill"]) * (0.72 - 0.28 * n[1]) + np.array(s.p["key"]) * d)


def cast(s, x, y, w, strong=0.5):
    """The shadow on the ground."""
    lean = -np.sign(s.light[0])
    spot = np.exp(-(((s.x - x - lean * w * 0.25) / w) ** 2 + ((s.y - y) / (w * 0.14)) ** 2))
    s.put(np.array(s.p["ground"][1]) * 0.5, spot * strong * (s.a > 0.5))


def foliage(s, clumps, seed, size, count, greens):
    """Leaves on round clumps (x, y, r): those that look to the light are bright, those below and inside are dark."""
    r = np.random.default_rng(seed)
    weight = np.array([c[2] ** 2 for c in clumps])
    cx, cy = (float(np.average([c[i] for c in clumps], weights=weight)) for i in (0, 1))
    reach = max(np.hypot(c[0] - cx, c[1] - cy) + c[2] for c in clumps)
    low, mid, high = (np.array(g) for g in greens)
    leaves = []
    for i in r.choice(len(clumps), count, p=weight / weight.sum()):
        x, y, big = clumps[i]
        a, q = r.uniform(0, 2 * np.pi), np.sqrt(r.uniform(0, 1.12))
        u, v = q * np.cos(a), q * np.sin(a)
        n = np.array([u + 0.7 * (x + u * big - cx) / reach, v + 0.7 * (y + v * big - cy) / reach, np.sqrt(max(0.05, 1.15 - q * q))])
        lit = float(np.dot(n / np.linalg.norm(n), s.light))
        t = np.clip(0.46 + 0.46 * lit + r.normal(0, 0.09), 0.16, 1)
        rgb = low + (mid - low) * 2 * t if t < 0.5 else mid + (high - mid) * (2 * t - 1)
        leaves.append((t + r.uniform(0, 0.35), x + u * big, y + v * big, r.uniform(0, 180), size * r.uniform(0.7, 1.3), rgb))
    leaves.sort(key=lambda one: one[0])

    def paint(p):
        p.setPen(Qt.NoPen)
        p.setBrush(ink(low * 0.55 + mid * 0.45))
        for x, y, big in clumps:
            p.drawEllipse(QPointF(x, y), big * 0.90, big * 0.88)
        for _, x, y, turn, long, rgb in leaves:
            p.save()
            p.translate(x, y)
            p.rotate(turn)
            p.setBrush(ink(rgb))
            p.drawEllipse(QPointF(0, 0), long, long * 0.55)
            p.restore()

    strokes(s, paint)


def tree(s, x, y, h, seed, bend=0.0, fine=1.0):
    """A broad tree with a trunk, branches, and its leaves."""
    bark = np.array(s.p["bark"])
    for at in everywhere(s, x, h * 0.6 + abs(bend)):
        r = np.random.default_rng(seed)
        cast(s, at, y, h * 0.34)
        top = (at + bend, y - h * 0.66)
        s.tube([(at, y + 1), (at + bend * 0.25, y - h * 0.28), (at + bend * 0.7, y - h * 0.50), top], h * 0.030, bark, seed=seed)
        for side in (-1, 1):
            s.tube([(at + bend * 0.4, y - h * 0.36), (at + bend * 0.7 + side * h * 0.17, y - h * 0.60)], h * 0.017, bark, seed=seed + 1)
        for dx in (-0.045, 0.045):
            s.tube([(at + h * dx, y + 1.5), (at, y - h * 0.07)], h * 0.013, bark, seed=seed + 2)
        clumps = []
        for i in range(24):
            a, q = i * 2.4 + seed, np.sqrt((i + 0.5) / 24)
            up = -np.sin(a) * q
            clumps.append((top[0] + bend * 0.15 + h * (0.27 - 0.05 * up) * q * np.cos(a) + h * r.uniform(-0.03, 0.03), y - h * (0.69 + 0.20 * up), h * r.uniform(0.085, 0.13)))
        foliage(s, clumps, seed, max(0.55, 0.0135 * h) * fine, int((420 + 21 * h) / fine), s.p["leaf"])


def bush(s, x, y, r, seed):
    for at in everywhere(s, x, r * 2):
        cast(s, at, y, r * 1.3)
        clumps = [(at + r * dx, y - r * dy, r * q) for dx, dy, q in ((-0.9, 0.42, 0.52), (0.9, 0.38, 0.48), (-0.35, 0.72, 0.62), (0.4, 0.70, 0.60), (0, 0.45, 0.6))]
        foliage(s, clumps, seed, 0.85, 620, s.p["leaf"])


def fir(s, x, y, h, seed, snow=0.0):
    """A fir: branches in tiers that hang a little, each with needles; on a snowy one, snow lies on them."""
    low, mid, high = (np.array(g) for g in s.p["needle"])
    for at in everywhere(s, x, h * 0.4):
        r = np.random.default_rng(seed)
        cast(s, at, y, h * 0.24)
        s.tube([(at, y + 1), (at, y - h * 0.3)], h * 0.022, np.array(s.p["bark"]), seed=seed)
        tiers = int(np.clip(7 + h / 14, 8, 17))
        needle, width_ = max(1.5, h * 0.030), max(0.38, h * 0.0062)

        def paint(p, at=at, r=r, tiers=tiers, needle=needle, width_=width_):
            p.setPen(Qt.NoPen)
            for k in range(tiers):
                t = k / tiers
                root = y - h * (0.13 + 0.84 * t)
                reach = h * (0.255 * (1 - t) ** 0.88 + 0.012) * r.uniform(0.92, 1.08)
                hang = h * 0.085 * (1 - 0.5 * t)
                p.setPen(Qt.NoPen)
                p.setBrush(ink(shaded(s, low, (0, 0.3, 0.9))))
                p.drawPolygon(QPolygonF([QPointF(at, root - hang * 1.1), QPointF(at + reach * 0.8, root + hang * 0.75), QPointF(at, root + hang * 0.5), QPointF(at - reach * 0.8, root + hang * 0.75)]))
                n = int((26 + 1.5 * reach) * (1.5 if h > 70 else 1))
                marks = []
                for _ in range(n * 4):
                    a = r.uniform(-1, 1)
                    f = r.uniform(0.05, 1) ** 0.8
                    ragged = 1 + 0.13 * np.sin(a * 17 + k * 2.1)
                    px = at + reach * a * f * ragged + r.normal(0, 0.2)
                    py = root + hang * (abs(a) * f * 1.05 - 0.55 * (1 - abs(a)) * (1 - f) + 0.55 * f * (1 - abs(a))) + r.normal(0, h * 0.004)
                    lit = 0.34 + 0.30 * a * np.sign(s.light[0]) + 0.24 * (1 - f) + 0.16 * f + r.normal(0, 0.13)
                    marks.append((f, px, py, a, np.clip(lit, 0, 1)))
                marks.sort(key=lambda one: -one[0] + 0.3 * one[4])
                for f, px, py, a, lit in marks:
                    rgb = low + (mid - low) * 2 * lit if lit < 0.5 else mid + (high - mid) * (2 * lit - 1)
                    p.setPen(QPen(ink(rgb), width_, Qt.SolidLine, Qt.RoundCap))
                    p.drawLine(QPointF(px, py), QPointF(px + needle * (0.75 * a + r.uniform(-0.3, 0.3)), py + needle * r.uniform(0.35, 0.95)))
                if snow:
                    p.setPen(Qt.NoPen)
                    for _ in range(int(n * 1.5 * snow)):
                        a = r.uniform(-1, 1)
                        f = r.uniform(0.15, 0.97)
                        px = at + reach * a * f
                        py = root + hang * (abs(a) * f * 1.05 - 0.55 * (1 - abs(a)) * (1 - f) + 0.45 * f * (1 - abs(a))) - h * 0.004
                        bright = np.clip(0.55 + 0.38 * a * np.sign(s.light[0]) + r.normal(0, 0.12), 0, 1)
                        rgb = np.array([0.60, 0.69, 0.84]) * (1 - bright) + np.array([0.97, 0.98, 1.0]) * bright
                        p.save()
                        p.translate(px, py)
                        p.rotate(np.degrees(np.arctan2(hang * 1.05 * np.sign(a), reach)))
                        p.setBrush(ink(rgb))
                        big = h * r.uniform(0.010, 0.022)
                        p.drawEllipse(QPointF(0, 0), big * 1.5, big * 0.55)
                        p.restore()
            p.setPen(QPen(ink(mid), width_ * 1.4, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(at, y - h * 0.95), QPointF(at, y - h))

        strokes(s, paint)


def hill(s, top, seed, light, dark, depth, rough=0.05):
    """A green or white hill below the line ``top``."""
    d = s.y - top(s.x)
    down = np.maximum(d, 0)
    x = s.x - np.sign(s.light[0]) * down * 1.7 + 5 * noise(s.h, s.w, 60, 14, seed + 2)
    slope = (top(x + 3) - top(x - 3)) / 6 * np.sign(s.light[0])
    t = 0.84 - 0.62 * smooth(0, depth, down) + 0.30 * np.tanh(4 * slope) * np.exp(-down / 22)
    t += rough * (1.3 * noise(s.h, s.w, 46, 12, seed) + 0.8 * noise(s.h, s.w, 9, 3, seed + 1)) + 0.10 * np.exp(-down / 1.6)
    light, dark = np.array(light), np.array(dark)
    s.put(dark + (light - dark) * np.clip(t, 0, 1.15)[..., None], smooth(-0.2, 0.2, d))


def woods(s, top, seed, high, greens, pointed=False):
    """Woods far away, on the hills below ``top``: crown behind crown, each bright on the side of the light."""
    r = np.random.default_rng(seed)
    low, mid, light = (np.array(g) for g in greens)
    side = np.sign(s.light[0])
    s.put(low * 0.5 + mid * 0.5, smooth(-0.2, 0.2, s.y - top(s.x)))

    def paint(p):
        p.setPen(Qt.NoPen)
        for row in range(26):
            down, size = row * high * 0.42, high * (0.50 + 0.008 * row)
            for k in range(int(LAP / (size * 1.25))):
                x = (k + r.uniform(0, 0.9) + 0.5 * (row % 2)) * size * 1.25 % LAP
                y, big, tone = float(top(np.array(x))) + down + r.uniform(-0.3, 0.3) * high, size * r.uniform(0.75, 1.3), r.uniform(-0.12, 0.12)
                tint = np.array(s.p.get("tints", ((1, 1, 1),))[r.integers(0, len(s.p.get("tints", (1,))))]) * (1 + tone)
                marks = [(r.normal(0, 0.45), r.normal(0, 0.40), r.uniform(0.16, 0.34)) for _ in range(0 if pointed else 22)]
                for at in everywhere(s, x, big * 2):
                    if pointed:
                        for q, rgb in ((1.0, low * 0.5 + mid * 0.5), (0.74, mid), (0.42, mid * 0.45 + light * 0.55)):
                            p.setBrush(ink(rgb * tint))
                            lean = side * big * 0.2 * (1 - q)
                            p.drawPolygon(QPolygonF([QPointF(at - big * 0.55 * q + lean, y + big), QPointF(at, y - big * 1.25), QPointF(at + big * 0.55 * q + lean, y + big)]))
                        continue
                    p.setBrush(ink((low * 0.45 + mid * 0.55) * tint))
                    p.drawEllipse(QPointF(at, y + big * 0.1), big * 0.95, big * 0.85)
                    for u, v, q in marks:  # tufts of leaves instead of a smooth ball
                        t = np.clip(0.50 + 0.45 * (u * s.light[0] + v * s.light[1]), 0, 1)
                        p.setBrush(ink((low + (mid - low) * 2 * t if t < 0.5 else mid + (light - mid) * (2 * t - 1)) * tint))
                        p.drawEllipse(QPointF(at + u * big, y + v * big), q * big, q * big * 0.75)

    strokes(s, paint)


def blades(s, top, seed, count, colors, lean=0.12, high=1.0, y0=0.0, y1=188.0, tips=None):
    """Grass, blade by blade: from the edge of the land to its front, where the blades are longer."""
    r = np.random.default_rng(seed)
    low, light = (np.array(c) for c in colors)
    q = np.sort(np.concatenate([r.uniform(0, 0.012, count // 9), r.uniform(0, 1, count - count // 9) ** 1.25]))
    x = r.uniform(0, LAP, count)
    patch = 0.5 + 0.5 * np.sin(x / LAP * 2 * np.pi * 5 + 3 * np.sin(x / LAP * 2 * np.pi * 2 + q * 5)) * np.sin(q * 19 + x / LAP * 2 * np.pi * 3)
    y = top(x) + y0 + (y1 - y0) * q

    def paint(p):
        for i in range(count):
            deep = (y0 + (y1 - y0) * q[i]) / 188
            long = (2.3 + 9.5 * deep) * r.uniform(0.6, 1.25) * high
            tone = np.clip((0.80 - 0.50 * deep) * (0.72 + 0.28 * patch[i]) + r.normal(0, 0.12), 0, 1.1)
            rgb = low + (light - low) * tone
            if tips is not None and r.uniform() < 0.16:
                rgb = rgb * 0.45 + np.array(tips) * 0.55 * (1 - 0.35 * deep)
            bow = (lean + r.normal(0, 0.22)) * long
            p.setPen(QPen(ink(rgb), 0.35 + 0.65 * deep, Qt.SolidLine, Qt.RoundCap))
            for at in everywhere(s, x[i], 15):
                path = QPainterPath(QPointF(at, y[i]))
                path.quadTo(QPointF(at + bow * 0.25, y[i] - long * 0.6), QPointF(at + bow, y[i] - long))
                p.drawPath(path)

    strokes(s, paint)


def flowers(s, top, seed, count, colors):
    r = np.random.default_rng(seed)

    def paint(p):
        p.setPen(Qt.NoPen)
        for _ in range(count):
            x, deep = r.uniform(0, LAP), r.uniform(0.03, 0.95)
            y, size = float(top(np.array(x))) + 188 * deep, 0.55 + 1.5 * deep
            rgb = np.array(colors[r.integers(0, len(colors))]) * (1 - 0.25 * deep)
            for at in everywhere(s, x, 6):
                for k in range(6):
                    a = k * np.pi / 3 + x
                    p.setBrush(ink(rgb * (0.86 + 0.14 * np.sin(a))))
                    p.drawEllipse(QPointF(at + size * 0.72 * np.cos(a), y - 2 - 3 * deep + size * 0.45 * np.sin(a)), size * 0.50, size * 0.36)
                p.setBrush(ink((0.93, 0.72, 0.22)))
                p.drawEllipse(QPointF(at, y - 2 - 3 * deep), size * 0.36, size * 0.28)

    strokes(s, paint)


def peaks(s, base, tops, seed):
    """Mountains: bright snow on one side of each ridge, blue shade on the other, and rock where it is steep."""
    ridge = 1 - np.abs(noise(s.h, s.w, 42, 42, seed, 1.9))
    small = 1 - np.abs(noise(s.h, s.w, 13, 13, seed + 1, 1.8))
    rag = noise(s.h, s.w, 7, 400, seed + 2, 1.5) * 1.8 + noise(s.h, s.w, 30, 400, seed + 3, 1.8) * 3.0
    high, side = np.full(s.a.shape, -1e9), np.zeros(s.a.shape)
    tops = [(x + q * h * k, h * m) for x, h in tops for q, k, m in ((0, 0, 1), (-1, 0.42, 0.70), (1, 0.36, 0.76), (1, 0.75, 0.42))]
    for i, (x, h) in enumerate(tops):
        dx = np.mod(s.x - x + LAP / 2, LAP) - LAP / 2
        wander = 7 * np.sin((base - s.y) / 11 + i) + 5 * noise(s.h, s.w, 60, 16, seed + 5 + i, 1.8)
        one = h * (1 - np.abs(dx) / (h * 1.05)) + rag * np.clip(np.abs(dx) / 25, 0, 1)
        nearer = one + 7 * noise(s.h, s.w, 16, 12, seed + 20 + i, 1.8) * (s.y > base - np.maximum(high, one) + 6) > high
        high, side = np.where(nearer, one, high), np.where(nearer, dx + wander * np.clip((h - base + s.y) / 30, 0, 1), side)
    d = s.y - (base - high)
    height = 9 * ridge + 3.5 * small + 0.5 * noise(s.h, s.w, 2, 2, seed + 4, 1.0)
    gy, gx = np.gradient(nd.gaussian_filter(height, 0.3 * S), 1 / S)
    lit = np.clip(0.46 + 0.42 * np.tanh(side / 4) * np.sign(s.light[0]) - 0.30 * (gx * s.light[0] + 0.6 * gy * s.light[1]), 0, 1)[..., None]
    snow = np.array([0.56, 0.66, 0.84]) * (1 - lit) + np.array([0.98, 0.985, 1.0]) * lit
    stone = np.array([0.27, 0.32, 0.43]) * (1 - lit) + np.array([0.52, 0.55, 0.63]) * lit
    bare = smooth(0.25, 1.0, noise(s.h, s.w, 10, 15, seed + 7, 1.5) + 1.1 * np.hypot(gx, gy) - 1.0 + 1.5 * smooth(20, 100, d))[..., None]
    s.put(snow * (1 - bare) + stone * bare, smooth(-0.3, 0.3, d))


def mound(s, x, y, w, seed):
    """A stone under deep snow."""
    for at in everywhere(s, x, w * 2):
        boulder(s, at, y, w, seed)
        bent = 1.0 * noise(s.h, s.w, 9, 200, seed + 9)
        snowy(s, circle(s, at, y - w * 0.34, w * 1.08, w * 0.60) * smooth(0.5, -0.5, s.y - (y - w * 0.10) - bent), w * 0.6)


def snowy(s, mask, round_):
    """Snow: blue in the shade, white in the light."""
    high = np.minimum(nd.distance_transform_edt(mask > 0.5) / S / round_, 1)
    high = nd.gaussian_filter(round_ * np.sqrt(1 - (1 - high) ** 2) + 0.35 * noise(s.h, s.w, 5, 4, 311), 0.6 * S)
    gy, gx = np.gradient(high, 1 / S)
    t = np.clip(0.70 - 0.42 * (gx * s.light[0] + gy * s.light[1]), 0, 1)[..., None]
    s.put(np.array([0.60, 0.70, 0.87]) * (1 - t) + np.array([0.98, 0.99, 1.0]) * t, mask)


def igloo(s):
    """Blocks of snow in rows around a dome, with light from inside."""
    def blocks(u, v, rows, wide, lean):
        nz = np.sqrt(np.clip(1 - u * u - v * v, 0.0, 1))
        up, turn = np.arcsin(np.clip(-v, 0, 1)) / (np.pi / 2) * rows, np.arctan2(u, nz + 1e-3)
        row = np.floor(up)
        around = np.maximum(np.round(wide * np.cos((row + 0.5) / rows * np.pi / 2)), 3)
        along = turn / np.pi * around + 0.5 * (row % 2) + 0.13 * row
        seam = np.minimum(np.minimum(up % 1, 1 - up % 1) * 1.5708 / rows, np.minimum(along % 1, 1 - along % 1) * np.pi / around * np.cos(np.clip(up / rows, 0, 0.97) * np.pi / 2) * np.maximum(nz, 0.25))
        tone = np.sin(row * 12.9 + np.floor(along) * 78.2) * 43.7 % 1
        rough = nd.gaussian_filter(noise(s.h, s.w, 3, 2.5, 320), 0.4 * S)
        gy, gx = np.gradient(rough * 0.35, 1 / S)
        t = np.clip(0.48 + 0.50 * (u * s.light[0] + v * s.light[1] * 0.8 + 0.35 * nz) - lean - 0.25 * (gx * s.light[0] + gy * s.light[1]) + 0.10 * (tone - 0.5), 0, 1)[..., None]
        rgb = np.array([0.55, 0.66, 0.85]) * (1 - t) + np.array([0.98, 0.99, 1.0]) * t
        return rgb * (1 - np.array([0.30, 0.24, 0.13]) * smooth(0.024, 0.004, seam)[..., None])

    s.put((0.25, 0.33, 0.50), 0.55 * np.exp(-(((s.x - 20) / 66) ** 2 + ((s.y - 2) / 5) ** 2)))
    floor = smooth(0.4, -0.4, s.y - 0.5)
    s.put(blocks((s.x - 28) / 56.5, s.y / 56.5, 7, 17, 0.0), circle(s, 28, 0, 56) * floor)
    s.put((0.30, 0.40, 0.60), 0.45 * nd.gaussian_filter(circle(s, 28, 1, 26) * floor, 1.5 * S) * (circle(s, 28, 0, 56) > 0.5))
    far = np.hypot(s.x - 28, s.y)
    arch = np.arctan2(-s.y, s.x - 28) / np.pi * 9
    t = np.clip(0.60 - 0.30 * (s.y / 24) + 0.25 * (s.x - 28) / 24 - 0.35 * smooth(20, 16.5, far), 0, 1)[..., None]
    rgb = (np.array([0.58, 0.68, 0.86]) * (1 - t) + np.array([0.98, 0.99, 1.0]) * t) * (1 - 0.30 * smooth(0.07, 0.01, np.minimum(arch % 1, 1 - arch % 1)))[..., None]
    s.put(rgb, circle(s, 28, 0, 24) * floor)
    inside = np.clip(1 - np.hypot(s.x - 28, s.y + 3) / 18, 0, 1)[..., None]
    s.put(np.array([0.72, 0.36, 0.14]) * (1 - inside) + np.array([1.0, 0.86, 0.52]) * inside, circle(s, 28, 0, 17) * floor)
    s.rgb += np.array([0.34, 0.17, 0.02]) * np.exp(-np.maximum(far - 17, 0) / 5)[..., None] * (far > 16.5)[..., None]


def bubbles(s, mask, seed):
    """Foam: many small bubbles."""
    r = np.random.default_rng(seed)
    ys, xs = np.nonzero(mask > 0.6)
    spots = []
    for i in r.integers(0, len(ys), int(len(ys) / 55)):
        x, y = s.left + xs[i] / S, s.top + ys[i] / S
        spots.append((x, y, r.uniform(0.7, 2.3)))
    cy = (ys.min() / S + s.top, ys.max() / S + s.top)

    def paint(p):
        p.setPen(Qt.NoPen)
        for x, y, big in spots:
            t = 1 - 0.30 * (y - cy[0]) / max(cy[1] - cy[0], 1) - 0.25 * r.uniform(0, 0.5)
            p.setBrush(ink(np.array([0.72, 0.82, 0.90]) * t))
            p.drawEllipse(QPointF(x, y), big, big)
            p.setBrush(ink(np.array([0.95, 0.98, 1.0]) * (0.25 + 0.75 * t)))
            p.drawEllipse(QPointF(x - big * 0.12, y - big * 0.18), big * 0.78, big * 0.74)
            p.setBrush(ink((1, 1, 1), 0.9))
            p.drawEllipse(QPointF(x - big * 0.3, y - big * 0.42), big * 0.22, big * 0.18)

    s.put((0.84, 0.91, 0.96), mask)
    strokes(s, paint)


def mushroom(s, part):
    """Its stalk, with a skirt, or its cap with white flakes, which gives way under the lizard."""
    if part == "stalk":
        s.put(np.array(s.p["ground"][1]) * 0.4, 0.6 * np.exp(-((s.x / 26) ** 2 + ((s.y - 1) / 3.5) ** 2)))
        for x, y, r, h in ((0, 2, 10.5, 36), (-23, 3, 2.0, 8)):
            t = np.clip((y - s.y) / h, 0, 1)
            wide = r * (1.35 - 0.50 * smooth(0, 0.55, t) + 0.05 * np.sin(t * 9))
            u = np.clip((s.x - x) / wide, -1, 1)
            threads = noise(s.h, s.w, 1.2, 22, 330)
            rgb = s.lit(u + 0.10 * threads, np.full_like(u, 0.1), np.sqrt(1.02 - u * u), np.array([0.96, 0.91, 0.80]) * (1 + 0.05 * threads)[..., None], 0.03)
            s.put(rgb * (1 - 0.35 * smooth(0.55, 1.0, t))[..., None], smooth(0.4, -0.4, np.abs(s.x - x) - wide) * smooth(0.4, -0.4, s.y - y - 1.3 * np.sqrt(1 - u * u)) * smooth(-0.4, 0.4, s.y - y + h))
        small = circle(s, -23, -4, 5.4, 4.6) * smooth(0.4, -0.4, s.y + 3)
        s.solid(small, (0.86, 0.26, 0.19), 4, 0.03, 0.2, 331)
        return
    under = circle(s, 0, 2, 57, 6.5) * smooth(-0.4, 0.4, s.y - 1)
    gills = 0.5 + 0.5 * np.sin(np.arctan2((s.y + 2) * 6, s.x) * 95)
    s.put(np.array([0.80, 0.72, 0.58]) * (0.50 + 0.30 * gills * np.clip(s.y / 8, 0, 1))[..., None], under)
    dome = circle(s, 0, 2, 58, 25) * smooth(0.4, -0.4, s.y - 2 - 3.2 * np.sqrt(np.clip(1 - (s.x / 58) ** 2, 0, 1)))
    u, v = s.x / 58, (s.y - 6) / 29
    nz = np.sqrt(np.clip(1 - u * u - v * v, 0.05, 1))
    grain = noise(s.h, s.w, 7, 5, 332)
    s.put(np.clip(s.lit(u, v, nz * 0.8, np.array([0.90, 0.24, 0.17]) * (1 + 0.05 * grain)[..., None], 0.16), 0, 1.1), dome)
    for x, y, a, b in ((-26, -10, 8.5, 4.2), (9, -15, 10, 4), (37, -6, 6.5, 3.8), (-46, -2, 4.5, 3), (-8, -5, 5, 2.6), (24, -1, 4.5, 2.4), (-32, 0.5, 4, 2), (48, 0, 3, 2.2), (-10, -19.5, 4.5, 1.7)):
        edge = 1 + 0.10 * noise(s.h, s.w, 4, 3, 333)
        far = np.sqrt(((s.x - x) / a) ** 2 + ((s.y - y) / b) ** 2) / edge
        s.solid(smooth(1.06, 0.94, far) * dome, (0.98, 0.95, 0.88), 1.6, 0.16, 0.0, 334)


def cloth(s, mask, rgb, across):
    """A piece of cloth in the wind: soft folds, and the weave."""
    fold = np.sin(across) * 0.5 + 0.35 * np.sin(across * 2.3 + 1.1) + 0.25 * noise(s.h, s.w, 24, 16, 340, 2.0)
    light = np.array(s.p["fill"]) * 0.75 + np.array(s.p["key"]) * np.clip(0.66 + 0.22 * fold, 0, 1)[..., None]
    s.put(np.clip(rgb * light * (1 + 0.025 * noise(s.h, s.w, 0.6, 0.6, 341, 0.5))[..., None], 0, 1.1), mask)


def turbine(s, x, y, h, turn):
    for at in everywhere(s, x, h * 0.4):
        white = np.array([0.95, 0.96, 0.95])
        s.tube([(at, y), (at, y - h)], h * 0.013, white)
        for i in range(3):
            a = turn + i * 2 * np.pi / 3
            s.tube([(at, y - h), (at + h * 0.20 * np.sin(a), y - h - h * 0.20 * np.cos(a)), (at + h * 0.36 * np.sin(a), y - h - h * 0.36 * np.cos(a))], h * 0.008, white)
        s.solid(circle(s, at, y - h, h * 0.022), white, 2)


def green_land(place):
    """The strips of the four places that are no desert."""
    p = PLACES[place]
    rows = [(i, i * 60 + (i * 37) % 31) for i in range(12)]
    close = [(i, 185 + i * 68 + (i * 29) % 23) for i in range(6)]
    light, dark = p["ground"]

    s = Sheet(LAP, 245, 0, 235, place)
    top = waves(372, 17, 4.2)
    if place == "snowy":
        peaks(s, 404, ((60, 128), (190, 92), (330, 148), (470, 100), (640, 134)), 200)
        s.haze(0.10 + 0.46 * smooth(320, 410, s.y))
        top = waves(380, 11, 4.2)
        hill(s, top, 210, (0.86, 0.91, 0.97), (0.62, 0.71, 0.84), 70, 0.03)
        for i in range(34):
            x = i * 21.2 + (i * 13) % 9
            fir(s, x, float(top(np.array(x))) + 3, 13 + (i * 7) % 9, 220 + i, 0.8)
        s.haze(0.34)
    elif place == "rainy":
        back = waves(338, 24, 1.1, (2, 3, 7))
        woods(s, back, 200, 9, p["needle"], True)
        s.haze(0.66)
        woods(s, top, 210, 8, p["needle"], True)
        for i in range(44):
            x = i * 16.4 + (i * 13) % 9
            fir(s, x, float(top(np.array(x))) + 7, 22 + (i * 11) % 15, 220 + i)
        s.haze(0.44 + 0.22 * smooth(370, 440, s.y))
    else:
        woods(s, waves(346, 20, 1.1, (2, 3, 7)), 200, 7, p["leaf"])
        s.haze(0.64)
        if place == "windy":
            for x, h, turn in ((150, 92, 0.3), (400, 68, 1.3), (620, 84, 2.2)):
                turbine(s, x, float(top(np.array(x))) + 4, h, turn)
            s.haze(0.12)
        hill(s, top, 205, light, np.array(light) * 0.75, 80)
        woods(s, lambda x: top(x) + 12 + 9 * np.sin(x * 2 * np.pi * 4 / LAP), 210, 8, p["leaf"])
        s.haze(0.42 + 0.12 * smooth(370, 440, s.y))
    yield "far", s

    s = Sheet(LAP, 260, 0, 285, place)
    top = waves(414, 15, 1.3)
    if place == "snowy":
        hill(s, top, 230, (0.95, 0.97, 1.0), (0.66, 0.75, 0.88), 90, 0.03)
    else:
        hill(s, top, 230, np.array(light) * 1.04, np.array(dark) * 1.3, 120)
        blades(s, top, 231, 5200, (np.array(dark) * 1.5, np.array(light) * 1.12), 0.5 if place == "windy" else 0.1, 0.8, 0, 95)
    for i, x in rows:
        y = float(top(np.array(x)))
        if place == "cloudy":
            tree(s, x, y + 4, 46 + (i * 13) % 26, 240 + i)
        elif place == "rainy":
            fir(s, x, y + 5, 60 + (i * 17) % 36, 240 + i)
        elif place == "snowy":
            fir(s, x, y + 5, 54 + (i * 17) % 34, 240 + i, 1.0)
        elif i % 2:
            tree(s, x, y + 4, 48 + (i * 13) % 24, 240 + i, 9)
        else:
            bush(s, x, y + 4, 8, 240 + i)
    s.haze({"rainy": 0.20, "snowy": 0.14}.get(place, 0.13))
    yield "mid", s

    s = Sheet(LAP, 390, 0, 250, place)

    def line(x):
        return ground(p["hill"], x)

    hill(s, line, 250, light, dark, 185, 0.03 if place == "snowy" else 0.05)
    down = s.y - line(s.x)
    if place == "snowy":  # the wind has made low waves, and the snow glitters
        drift = nd.gaussian_filter(noise(s.h, s.w, 70, 26, 251, 2.2), 1.2 * S)
        gy = np.gradient(drift, 1 / S, axis=0)
        s.rgb += np.array([0.35, 0.28, 0.16]) * np.clip(-gy * 1.1, -0.20, 0.14)[..., None] * smooth(2, 30, down)[..., None]
        glitter = np.random.default_rng(252).uniform(0, 1, s.a.shape) > 0.9985
        s.rgb += nd.gaussian_filter(glitter * 1.0, 0.5)[..., None] * 1.3
    else:
        lean = 0.75 if place == "windy" else 0.1
        blades(s, line, 251, 15000, (np.array(dark) * 1.05, np.array(light) * 1.22), lean, 1.25 if place == "windy" else 1.0, tips=p.get("tips"))
        if place == "cloudy":
            flowers(s, line, 252, 95, ((0.97, 0.96, 0.90), (0.97, 0.96, 0.90), (0.95, 0.80, 0.36), (0.80, 0.70, 0.90)))
    for i, x in close:
        y = float(line(np.array(x)))
        if place == "cloudy":
            tree(s, x, y + 6, 122, 260 + i) if i % 3 == 0 else bush(s, x, y + 5, 12, 260 + i)
        elif place == "rainy":
            fir(s, x, y + 6, 114 + (i * 13) % 30, 260 + i) if i % 2 == 0 else bush(s, x, y + 5, 11, 260 + i)
        elif place == "snowy":
            fir(s, x, y + 7, 110 + (i * 13) % 40, 260 + i, 1.0) if i % 2 == 0 else mound(s, x, y + 5, 12, 260 + i)
        elif i % 3 == 1:
            tree(s, x, y + 5, 110, 260 + i, 24)
    yield "near", s


def green_sky(place):
    s = Sheet(360, 640, 0, 0, place)
    y = np.broadcast_to(s.y, s.a.shape)
    stops, colors = PLACES[place]["sky"]
    s.put(np.dstack([np.interp(y, stops, [c[i] for c in colors]) for i in range(3)]), np.ones_like(s.a))
    if place == "windy":
        veil = np.clip(noise(s.h, s.w, 190, 9, 3) + 0.5 * noise(s.h, s.w, 50, 4, 4) - 0.2, 0, 3) * smooth(430, 60, y)
        s.rgb += 0.085 * veil[..., None]
        return s
    # a closed cover of clouds: lumps that are larger above than far away at the horizon
    strong = {"cloudy": 0.10, "rainy": 0.085, "snowy": 0.055}[place]
    near, far = noise(s.h, s.w, 105, 40, 3, 1.9), noise(s.h, s.w, 70, 15, 4, 1.8)
    lump = near * smooth(330, 120, y) + 0.5 * far * smooth(120, 330, y)
    lump = lump + 0.35 * noise(s.h, s.w, 22, 11, 5, 1.7)
    gy = np.gradient(nd.gaussian_filter(lump, 2.0 * S), 1 / S, axis=0)
    s.rgb += ((lump * 0.7 + np.clip(gy * 8, -1.2, 1.8)) * strong * (1 - 0.55 * smooth(200, 380, y)))[..., None]
    return s


def leaves(s, spots, seed):
    """Fallen leaves at (x, y), each (size, turn, tone); the later ones lie on top."""
    r = np.random.default_rng(seed)
    colors = np.array([[0.71, 0.29, 0.13], [0.86, 0.52, 0.16], [0.92, 0.70, 0.24], [0.76, 0.38, 0.14], [0.60, 0.22, 0.13], [0.66, 0.50, 0.20]])

    def paint(p):
        for x, y, size, tone in spots:
            p.save()
            p.translate(x, y)
            p.rotate(r.uniform(0, 360))
            p.scale(size, size * r.uniform(0.45, 1.0))
            path = QPainterPath(QPointF(-1, 0))
            for px, py in ((-0.55, -0.34), (-0.42, -0.30), (-0.16, -0.62), (0.02, -0.40), (0.40, -0.46), (0.48, -0.22), (1, 0), (0.48, 0.22), (0.40, 0.46), (0.02, 0.40), (-0.16, 0.62), (-0.42, 0.30), (-0.55, 0.34)):
                path.lineTo(px, py)
            path.closeSubpath()
            rgb = colors[r.integers(0, len(colors))] * tone * r.uniform(0.85, 1.12)
            p.translate(0.10, 0.16)
            p.fillPath(path, ink((0.15, 0.06, 0.03), 0.45))
            p.translate(-0.10, -0.16)
            p.fillPath(path, ink(rgb))
            p.setPen(QPen(ink(rgb * 0.68), 0.09))
            for a, b in (((-1.25, 0), (0.9, 0)), ((-0.35, 0), (-0.1, -0.45)), ((-0.35, 0), (-0.1, 0.45)), ((0.1, 0), (0.38, -0.32)), ((0.1, 0), (0.38, 0.32))):
                p.drawLine(QPointF(*a), QPointF(*b))
            p.restore()

    strokes(s, paint)


def special(name, s):
    """Things that are more than round parts. Returns whether it was one."""
    r = np.random.default_rng(77)
    if name in ("stalk", "cap"):
        mushroom(s, name)
    elif name == "pile":
        s.put((0.10, 0.05, 0.02), 0.55 * np.exp(-((s.x / 66) ** 2 + ((s.y - 17) / 6) ** 2)))
        spots = []
        for _ in range(900):
            x = r.uniform(-64, 64)
            high = r.uniform(0, 1) ** 0.8 * 46 * (1 - x * x / 4300)
            spots.append((x, 17 - high, r.uniform(3.6, 5.6), 0.62 + 0.45 * np.clip(high / 42, 0, 1) + 0.12 * x / 64))
        spots.sort(key=lambda one: one[3] + r.uniform(0, 0.25))
        leaves(s, spots, 78)
    elif name == "burst":
        leaves(s, [(56 * np.sin(i * 12.99 + 1), 36 * np.sin(i * 78.23), r.uniform(4.2, 6.2), r.uniform(0.85, 1.1)) for i in range(30)], 79)
    elif name == "pond":
        far = np.sqrt((s.x / 118) ** 2 + ((s.y - 4) / 15) ** 2) + 0.012 * noise(s.h, s.w, 12, 5, 80)
        s.put(np.array([0.95, 0.97, 1.0]) - 0.16 * smooth(0, 20, s.y)[..., None] * np.array([1.0, 0.7, 0.3]), smooth(1.0, 0.96, far))
        t = np.clip((s.y + 8) / 25, 0, 1)[..., None]
        cloudy = noise(s.h, s.w, 50, 3, 81)[..., None]
        ice = np.array([0.80, 0.90, 0.96]) * (1 - t) + np.array([0.50, 0.69, 0.84]) * t + 0.035 * cloudy
        s.put(ice * (1 - 0.30 * np.exp(-(((0.945 - far) / 0.03) ** 2)))[..., None], smooth(0.95, 0.93, far))

        def scratches(p):
            for _ in range(34):
                x, y, long = r.uniform(-80, 70), r.uniform(-4, 12), r.uniform(8, 36)
                path = QPainterPath(QPointF(x, y))
                path.quadTo(QPointF(x + long / 2, y + r.uniform(-3, 3)), QPointF(x + long, y + r.uniform(-1.5, 1.5)))
                p.setPen(QPen(ink((0.97, 0.99, 1.0), r.uniform(0.25, 0.75)), 0.35))
                p.drawPath(path)

        inside = far < 0.92
        kept = s.rgb.copy()
        strokes(s, scratches)
        s.rgb = np.where(inside[..., None], s.rgb, kept)
    else:
        return False
    return True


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
    "goal": (0.10, 0.10, 4), "football": (0.0, 0.25, 9), "unicycle": (0.0, 0.5, 3),
    "porch": (0.06, 0.06, 3), "banjo": (0.0, 0.35, 3), "pipe": (0.05, 0.25, 5), "brush": (0.04, 0.2, 3), "tub": (0.0, 0.30, 13),
    "igloo": (0.10, 0.04, 7), "mug": (0.0, 0.5, 6), "scarf": (0.16, 0.03, 4), "sled": (0.02, 0.45, 3), "flag": (0.10, 0.06, 6), "club": (0.0, 0.6, 2),
    "small": (0.0, 0.3, 4), "sail": (0.06, 0.05, 9),
}

GLOWS = {"#ffd98a", "#fff3c4", "#cfc9f2", "#ffcf7a", "#ffcf87", "#ffdf9a"}
FLAT = {"#b9cddd", "#463530", "#553e34", "#8a7a60"}  # thin lines: seams between boards or blocks of snow, and strings
CLOTH = {"#f5efe0", "#e2603c", "#3f8fa8", "#d9483a", "#b5372d"}
FOAM = {"#ffffff", "#e8f4f8", "#f4fafc", "#eef6f9"}
WET = {"#47697a", "#6b93a5", "#a7bd5c", "#22301a"}  # lies on the ground
WOOD = {"#8a6242", "#54403a", "#382a2a", "#6b5148", "#6a4f42", "#8d6b58", "#7c5a44", "#7a5a40", "#9a6b45", "#8a6248", "#c99a5f", "#2b2729", "#c99a72"}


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
    if special(name, s):
        return s
    if name == "igloo":
        igloo(s)
    for i, op in enumerate(one["ops"]):
        if name == "igloo" and (op["t"] == "shadow" or op["style"] not in ("#8a6248", "#c99a72", "#ffffff")):
            continue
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
        elif op["style"] in CLOTH:
            cloth(s, mask, rgb, (s.x + 0.35 * s.y) / (11 if name == "sail" else 7))
        elif op["style"] in FOAM and name in ("tub", "foam") and op["t"] == "fill":
            bubbles(s, mask, 350 + i)
        elif op["style"] in FOAM and name == "igloo":
            snowy(s, mask, 3)
        elif op["style"] in WET:
            s.put(rgb * (np.array(s.p["fill"]) + np.array(s.p["key"])) * (1 + 0.10 * noise(s.h, s.w, 16, 1, 345))[..., None], nd.gaussian_filter(mask, 0.5 * S) * 0.85)
        elif op["style"] in FLAT:
            s.put(rgb * (0.75 if name == "igloo" else 0.55), mask * 0.7)
        elif op["style"] in GLOWS:  # it gives light
            s.put(rgb, mask)
            s.put(np.array([1.0, 0.95, 0.80]), nd.gaussian_filter(mask, 1.2 * S) * mask * 0.55)
        else:
            wood = op["style"] in WOOD or name in ("fire", "stick") and op["t"] == "stroke"
            s.solid(mask, rgb, round_, rough * (2 if wood else 1), shine, 50 + i, 0.16 if wood else 0.05, (14, 1.2) if wood else (3, 3))
    if name == "fire":  # the fire shines on what lies around it
        warm = np.exp(-np.hypot(s.x - 4, (s.y + 8) * 1.2) / 24)
        s.rgb += (s.rgb * 2.6 + 0.10) * np.array([1.0, 0.52, 0.20]) * warm[..., None]
    if name == "porch":  # the window and the lamp light the wall
        warm = 0.55 * np.exp(-np.hypot(np.maximum(np.abs(s.x + 47) - 16, 0), np.maximum(np.abs(s.y + 67) - 14, 0)) / 9) + 0.9 * np.exp(-np.hypot(s.x - 12, s.y + 86) / 17)
        s.rgb += (s.rgb * 1.6 + 0.05) * np.array([1.0, 0.66, 0.30]) * warm[..., None] * (s.rgb.max(-1) < 0.75)[..., None]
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
        for name, s in land(place) if not only or "land" in only else ():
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
        for name in sorted(names - {""} if not only or "things" in only else names & set(only)):
            thing(name, told["things"][name], place).save(to / name)


if __name__ == "__main__":
    main()
