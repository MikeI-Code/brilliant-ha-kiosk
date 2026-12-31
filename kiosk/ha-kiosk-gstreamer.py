"""Make corrected copies of two i350 GStreamer plugins, for the kiosk only (ha-kiosk-ui.sh).

    ha-kiosk-gstreamer.py <the panel's plugin folder> <folder for the copies>

Exit 0: the folder holds a corrected copy of each plugin that this firmware has as expected, and
nothing out of date. Exit 1: use only the panel's own. The panel's own files are never changed.

Each correction takes the place of debug messages, so nothing else in the plugin moves.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from typing import NamedTuple


class Fix(NamedTuple):
    original: str  # sha256 of the panel's plugin
    fixed: str  # and of the corrected one
    without: str  # what happens with the panel's own
    changes: dict[int, str]  # place in the file: machine code (AArch64)


FIXES = {
    # The panel's 1.20.7 has a wait in the decoder's frame loop (gst_v4l2_video_dec_loop) that the
    # official source does not have. For every frame it takes a reference to the pool of decoded
    # pictures (x23) and never gives it back. So each live view that closed left its pool behind:
    # about 15 MB and an open /dev/video file, until the screen restarted.
    "libgstvideo4linux2.so": Fix(
        "bd72c049bcac2588c3a2add5a8483623ed24369eae287c3b09446e3cbdae8d61",
        "2a3023c79d22fe0401509912fddc252e42ba33e389d8bfdaa567de6ef344367c",
        "each live view keeps some memory",
        {
            0x304A0: "e00317aa 5f62ff97 1e000014",  # mov x0, x23; bl gst_object_unref; b 0x30520
            0x304DC: "f1ffff17",  # b 0x304a0
            0x308A0: "e00317aa 5f61ff97 44ffff17",  # mov x0, x23; bl gst_object_unref; b 0x305b8
        },
    ),
    # When a stream ends, the jitter buffer waits until its timers are gone. Before GStreamer 1.22
    # nothing ended that wait when the player closed, and the screen froze. This is GStreamer's own
    # fix, 30886fa9ea ("Unlock timer waits on flushing"): flushing wakes the wait, and the wait
    # stops when flushing. It wakes twice, because the timer thread can wait on the same condition.
    "libgstrtpmanager.so": Fix(
        "cdf36755c6797a52fc6e1906ff89a4aa1a68b006dac71342df997bb5a30ac1ca",
        "c0b7b0893c5fa1f4fa73db83c3d3fa64893c64b4e2caff8da0e469b9a0ca68d8",
        "the screen can freeze when a camera's stream breaks off",
        {
            # flush_start: twice add x0, x19, #0x48 (jbuf_timer); bl g_cond_signal. Then b 0x16ddc
            0x16D8C: "60220191 44d4ff97 60220191 42d4ff97 10000014",
            # pop_and_push_next: ldr w0, [x28, #0x1e0] (srcresult); cbnz w0, 0x251e4; b 0x25e60
            0x25E2C: "80e341b9 a09dff35 0b000014",
        },
    ),
}


def _sha256(data: bytes | bytearray) -> str:
    return hashlib.sha256(data).hexdigest()


def corrected(data: bytes, fix: Fix) -> bytearray:
    """The corrected plugin. Raises ValueError for any file but the one the changes are for."""
    if _sha256(data) != fix.original:
        raise ValueError("this firmware's file is not the one the fix is for")
    new = bytearray(data)
    for place, text in fix.changes.items():
        code = bytes.fromhex(text)
        new[place : place + len(code)] = code
    if _sha256(new) != fix.fixed:
        raise ValueError("the corrected file is not as expected")
    return new


def make_copy(original: Path, copy: Path, fix: Fix) -> None:
    """Write the corrected ``copy``, unless it is already there and whole."""
    data = corrected(original.read_bytes(), fix)
    if copy.is_file() and _sha256(copy.read_bytes()) == fix.fixed:
        return
    copy.parent.mkdir(parents=True, exist_ok=True)
    new = copy.with_suffix(".new")  # not .so: GStreamer must never load a half-written one
    with new.open("wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    new.replace(copy)


def main(plugins: str, folder: str) -> int:
    made = 0
    for name, fix in FIXES.items():
        copy = Path(folder, name)
        try:
            make_copy(Path(plugins, name), copy, fix)
        except (OSError, ValueError) as err:
            print(f"gstreamer: {name}: {err}. Using the panel's own: {fix.without}")
            try:
                copy.unlink(missing_ok=True)  # one for other firmware must not load
            except OSError as left:
                print(f"gstreamer: {left}. Using only the panel's own")
                return 1
        else:
            print(f"gstreamer: using the corrected {name}")
            made += 1
    return 0 if made else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
