"""Which pictures the photo screensaver is given (``build_photos`` in ha-kiosk-display.sh).

The real shell function runs on folders in a temp directory.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_kiosk_hardware import _sh, _shell_function

NEEDS = ("list_images", "list_stock", "build_photos")


@pytest.mark.parametrize(
    ("stock_art", "with_photos", "without"),
    [
        ("fallback", {"mine"}, {"stock"}),
        ("mix", {"mine", "stock"}, {"stock"}),
        ("only", {"stock"}, {"stock"}),
        ("off", {"mine"}, set()),
        ("color", set(), set()),
    ],
)
def test_what_each_choice_of_stock_art_shows(
    tmp_path: Path, stock_art: str, with_photos: set[str], without: set[str]
) -> None:
    stock = tmp_path / "stock" / "nature"
    stock.mkdir(parents=True)
    own = tmp_path / "own"
    own.mkdir()
    picture = b"\xff\xd8\xff\xe0"  # a JPEG by its first bytes, which is all the script reads
    (stock / "stock.jpg").write_bytes(picture)
    shown = []
    for photos in ("mine.jpg", None):
        for old in own.iterdir():
            old.unlink()
        if photos:
            (own / photos).write_bytes(picture)
        _sh(
            f"STATE_DIR='{tmp_path}' PHOTO_DIRS='' OWN_PHOTO_DIRS='{own}'"
            f" BRILLIANT_PHOTO_DIRS='{tmp_path}/none' STOCK_DIR='{tmp_path}/stock'"
            f" STOCK_LIBS=nature STOCK_ART={stock_art}\n"
            + "\n".join(_shell_function("ha-kiosk-display.sh", name) for name in NEEDS)
            + "\nbuild_photos"
        )
        listed = (tmp_path / "photos.txt").read_text().splitlines()
        shown.append({Path(line).stem for line in listed})
    assert shown == [with_photos, without]


def _listed(tmp_path: Path, **folders: str) -> set[str]:
    settings = {
        "PHOTO_DIRS": "",
        "OWN_PHOTO_DIRS": f"{tmp_path}/own",
        "BRILLIANT_PHOTO_DIRS": f"{tmp_path}/app",
        "STOCK_DIR": f"{tmp_path}/stock",
        "STOCK_LIBS": "nature",
        "STOCK_ART": "fallback",
        **folders,
    }
    _sh(
        f"STATE_DIR='{tmp_path}' "
        + " ".join(f"{key}='{value}'" for key, value in settings.items())
        + "\n"
        + "\n".join(_shell_function("ha-kiosk-display.sh", name) for name in NEEDS)
        + "\nbuild_photos"
    )
    return {Path(line).name for line in (tmp_path / "photos.txt").read_text().splitlines()}


def test_pictures_are_known_by_their_content_and_the_nearest_source_wins(tmp_path: Path) -> None:
    jpeg, png = b"\xff\xd8\xff\xe0", b"\x89PNG"
    for name, content in {
        "own/sub/a.jpg": jpeg,
        "own/no-extension": png,
        "own/notes.jpg": b"text",
        "own/film.mp4": b"\x00\x00\x00 ftyp",
        "app/4f2a": jpeg,
        "stock/nature/s.JPG": jpeg,
        "stock/demo/d.jpg": jpeg,
        "usb/u.jpg": jpeg,
    }.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    assert _listed(tmp_path) == {"a.jpg", "no-extension"}
    assert _listed(tmp_path, OWN_PHOTO_DIRS=f"{tmp_path}/none") == {"4f2a"}  # Brilliant's app's
    nothing = {"OWN_PHOTO_DIRS": f"{tmp_path}/none", "BRILLIANT_PHOTO_DIRS": f"{tmp_path}/none"}
    assert _listed(tmp_path, **nothing) == {"s.JPG"}  # and not its demo pictures
    assert _listed(tmp_path, PHOTO_DIRS=f"{tmp_path}/usb {tmp_path}/app") == {"u.jpg", "4f2a"}
