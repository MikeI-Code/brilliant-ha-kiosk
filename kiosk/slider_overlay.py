"""Tells the kiosk screen which physical strip is being used, so it can show the strip overlay.

Events go to the local bridge (POST /strips), which hands them to the UI. Everything here runs on
its own thread and keeps only the newest event: the strips never wait for the screen, and they work
the same when the bridge or the UI is down.
"""
import json
import os
from threading import Condition, Thread
import time
import urllib.request

MIN_INTERVAL = 0.1    # at most 10 updates a second while sliding
OFF = ("0", "off", "false", "no")


def enabled(settings):
    """SLIDER_OVERLAY (default on)."""
    return str(settings.get("SLIDER_OVERLAY", "")).strip().lower() not in OFF


def describe(settings, strips):
    """What the overlay needs to know about each strip: its HA light, or its wired load's gang."""
    out = []
    for n in strips:
        target = settings["SLIDER_TARGET_{}".format(n)].strip()
        if target.startswith("light."):
            out.append({"strip": n, "label": target, "entity": target})
        else:
            gang = int(settings.get("SLIDER_GANG_{}".format(n), "").strip() or n)
            out.append({"strip": n, "label": target, "gang": gang - 1})
    return out


def post_to_bridge(event):
    url = "http://127.0.0.1:{}/strips".format(os.environ.get("BRIDGE_PORT", "8765"))
    req = urllib.request.Request(url, data=json.dumps(event).encode(),
                                 headers={"Content-Type": "application/json", "X-Kiosk": "1"})
    with urllib.request.urlopen(req, timeout=2):
        pass


class OverlayFeed:
    def __init__(self, strips, post=post_to_bridge, report=print, sleep=time.sleep):
        self.strips, self.post, self.report, self.sleep = strips, post, report, sleep
        self.pending = None
        self.failed = self.closed = False
        self.cv = Condition()
        self.thread = Thread(target=self._run, daemon=True)
        self.thread.start()

    def show(self, strip, kind, level=None):
        """kind: touch, slide (with level 0..1000), tap (already carried out) or error. Never blocks."""
        with self.cv:
            self.pending = {"strip": strip, "kind": kind, "level": level, "strips": self.strips}
            self.cv.notify()

    def close(self):
        with self.cv:
            self.closed = True
            self.cv.notify()
        self.thread.join(timeout=3)

    def _run(self):
        while True:
            with self.cv:
                while self.pending is None and not self.closed:
                    self.cv.wait()
                if self.closed:
                    return
                event, self.pending = self.pending, None
            try:
                self.post(event)
                self.failed = False
            except Exception as err:      # the overlay is a nicety: say so once, keep going
                if not self.failed:
                    self.report("Strip overlay unavailable: {}".format(err))
                self.failed = True
            self.sleep(MIN_INTERVAL)
