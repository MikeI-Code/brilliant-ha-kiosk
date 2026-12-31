"""Make a corrected copy of the i350's video decoder plugin, for the kiosk only (ha-kiosk-ui.sh).

    ha-kiosk-decoder.py <the panel's libgstvideo4linux2.so> <folder for the copy>

Exit 0: the folder holds the corrected copy. Exit 1: use the panel's own plugin. The panel's own
file is never changed.

The i350's GStreamer 1.20.7 has a wait in the decoder's frame loop (gst_v4l2_video_dec_loop) that
the official source does not have. For every frame it takes a reference to the pool of decoded
pictures and never gives it back. So each live view that closed left its pool behind: about 15 MB
and an open /dev/video file, until the screen restarted. The code after that wait only writes debug
messages; in their place the copy has the missing gst_object_unref().
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

ORIGINAL = "bd72c049bcac2588c3a2add5a8483623ed24369eae287c3b09446e3cbdae8d61"
FIXED = "2a3023c79d22fe0401509912fddc252e42ba33e389d8bfdaa567de6ef344367c"
CHANGES = {  # place in the file: machine code (AArch64). x23 holds the pool.
    0x304A0: "e00317aa 5f62ff97 1e000014",  # mov x0, x23; bl gst_object_unref; b 0x30520
    0x304DC: "f1ffff17",  # b 0x304a0
    0x308A0: "e00317aa 5f61ff97 44ffff17",  # mov x0, x23; bl gst_object_unref; b 0x305b8
}


def _sha256(data: bytes | bytearray) -> str:
    return hashlib.sha256(data).hexdigest()


def fix(data: bytes) -> bytearray:
    """The corrected plugin. Raises ValueError for any file but the one the changes are for."""
    if _sha256(data) != ORIGINAL:
        raise ValueError("this firmware's video decoder is not the one the fix is for")
    fixed = bytearray(data)
    for place, text in CHANGES.items():
        code = bytes.fromhex(text)
        fixed[place : place + len(code)] = code
    if _sha256(fixed) != FIXED:
        raise ValueError("the corrected video decoder is not as expected")
    return fixed


def make_copy(original: Path, folder: Path) -> None:
    """Put the corrected copy in ``folder``, unless it is already there and whole."""
    fixed = fix(original.read_bytes())
    copy = folder / original.name
    if copy.is_file() and _sha256(copy.read_bytes()) == FIXED:
        return
    folder.mkdir(parents=True, exist_ok=True)
    new = copy.with_suffix(".new")  # not .so: GStreamer must never load a half-written one
    with new.open("wb") as file:
        file.write(fixed)
        file.flush()
        os.fsync(file.fileno())
    new.replace(copy)


def main(original: str, folder: str) -> int:
    try:
        make_copy(Path(original), Path(folder))
    except (OSError, ValueError) as err:
        print(f"decoder: {err}. Using the panel's own: each live view then keeps some memory")
        return 1
    print("decoder: using the corrected copy")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
