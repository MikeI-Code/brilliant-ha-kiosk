"""Draws star.png, the one picture of StarsImages.qml and StarsParticles.qml (needs Pillow)."""
from pathlib import Path

from PIL import Image

star = Image.new("RGBA", (16, 16))
for x in range(16):
    for y in range(16):
        far = ((x - 7.5) ** 2 + (y - 7.5) ** 2) / 64
        star.putpixel((x, y), (235, 240, 255, round(255 * max(0, min(1, 1.6 - 1.6 * far)))))
star.save(Path(__file__).with_name("star.png"))
