#!/usr/bin/env python3
"""One picture from a camera's RTSP stream (H.264), as a JPEG on stdout, for the camera's tile.

ha-kiosk-bridge.py runs it for a camera that Home Assistant has no still of (CameraStills), and writes the
address to stdin: on the command line every program could read it, and with it a camera's password. It uses
little else than GStreamer: on the i.MX6, loading Python's larger modules takes longer than the picture does.
"""
import os
import sys

WAIT = 25                         # s until the first picture must have come: the camera can have to wake up
# What follows h264parse, by the panel's decoder (Doorbell.qml has the same for video).
DECODERS = {"imx": "imxvpudec_h264 ! imxipuvideotransform",
            "v4l2": "v4l2h264dec capture-io-mode=dmabuf ! v4l2convert output-io-mode=dmabuf-import"}


def still(address):
    """One picture of an RTSP stream, as a JPEG."""
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
    try:
        with open("/run/ha-kiosk/video-decoder", encoding="utf-8") as f:
            decoder = DECODERS.get(f.read().strip(), DECODERS["imx"])
    except OSError:
        decoder = DECODERS["imx"]
    pipe = Gst.parse_launch("rtspsrc name=camera protocols=tcp latency=0 camera. "
                            "! application/x-rtp,media=video,encoding-name=H264 ! rtph264depay ! h264parse name=parse "
                            f"! {decoder} ! videoconvert ! jpegenc "
                            "! appsink name=out max-buffers=1 drop=true sync=false")
    pipe.get_by_name("camera").set_property("location", address)

    def complete(_pad, info):
        """What comes before the first key frame decodes to plain green."""
        late = info.get_buffer().get_flags() & Gst.BufferFlags.DELTA_UNIT
        return Gst.PadProbeReturn.DROP if late else Gst.PadProbeReturn.REMOVE
    pipe.get_by_name("parse").get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, complete)
    pipe.set_state(Gst.State.PLAYING)
    try:
        sample = pipe.get_by_name("out").emit("try-pull-sample", WAIT * Gst.SECOND)
        if not sample:
            error = pipe.get_bus().pop_filtered(Gst.MessageType.ERROR)
            raise RuntimeError(error.parse_error()[0].message if error else "no picture came")
        buffer = sample.get_buffer()
        return buffer.extract_dup(0, buffer.get_size())
    finally:
        pipe.set_state(Gst.State.NULL)


if __name__ == "__main__":
    try:
        sys.stdout.buffer.write(still(sys.stdin.readline().strip()))
        sys.stdout.flush()
    except Exception as e:                                             # without the address, which GStreamer can name
        print(f"still: {type(e).__name__}: {str(e).split('rtsp')[0]}", file=sys.stderr, flush=True)
    finally:
        os._exit(0)                                                    # no waiting for GStreamer's threads
