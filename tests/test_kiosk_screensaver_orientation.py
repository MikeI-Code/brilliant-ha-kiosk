"""Screensaver photos must honour EXIF orientation (portrait phone photos).

Qt's Image item ignores EXIF orientation unless ``autoTransform`` is enabled, so photos stored
sideways with Orientation=6/8 were shown 90 degrees off on the panel while browsers showed them
upright.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _photo_images() -> list[str]:
    src = (ROOT / "native" / "Screensaver.qml").read_text(encoding="utf-8")
    images = re.findall(r"    Image \{(.*?)\n    \}", src, re.S)
    return [block for block in images if "PreserveAspectCrop" in block]


def test_both_screensaver_photo_layers_apply_exif_orientation() -> None:
    images = _photo_images()
    assert len(images) == 2, "expected the two crossfading photo layers"
    for block in images:
        assert re.search(r"^\s*autoTransform:\s*true\b", block, re.MULTILINE), block
