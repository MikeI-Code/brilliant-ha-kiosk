"""Serialize local load I/O while the input reader continues draining events."""

from collections import deque
from threading import Condition, Thread
from time import monotonic

from strips import BusLost


class GestureOutput:
    def __init__(self, loads, show=None, slide_off=True):
        self.loads = loads
        self.slide_off = slide_off  # SLIDER_SLIDE_OFF
        # The on-screen strip overlay (slider_overlay.py), if any.
        self.show = show if show is not None else (lambda strip, kind, level=None: None)
        self.anchors = {}

    def apply(self, command):
        slot, contact_id, delta = command
        if delta is None:
            self.loads.toggle(slot)
            self.anchors.pop(slot, None)
            self.show(slot, "tap")
            return
        anchor = self.anchors.get(slot)
        if anchor is None or anchor[0] != contact_id:
            start, maximum = self.loads.level(slot)
            self.anchors[slot] = (contact_id, start, maximum, None)
        _, start, maximum, last = self.anchors[slot]
        if start == 0 and delta <= 0 and last is None:
            return  # sliding down on a light that is off must not turn it on
        value = int(round(start + delta * maximum / 1000.0))
        # Below 1% is the bottom of the strip: off, or the lowest level if only a tap may switch off.
        lowest = max(1, maximum // 100)
        value = min(maximum, value) if value >= lowest else 0 if self.slide_off else lowest
        if value != last:
            self.show(slot, "slide", int(round(value * 1000.0 / maximum)))
            self.loads.set_level(slot, value)
            self.anchors[slot] = (contact_id, start, maximum, value)


class LiveOutput:
    def __init__(self, loads, report=print, fatal=None, show=None, slide_off=True):
        self.output = GestureOutput(loads, show, slide_off)
        self.report = report
        self.fatal = fatal  # called when output cannot continue; the service exits and restarts
        self.pending = deque()
        self.cv = Condition()
        self.closed = False
        self.generation = 0
        self.thread = Thread(target=self._run, daemon=True)
        self.thread.start()

    def submit(self, command):
        with self.cv:
            if self.closed:
                return
            # Keep the newest displacement for this contact; never merge taps.
            if (
                self.pending
                and command[2] is not None
                and self.pending[-1][2][:2] == command[:2]
            ):
                self.pending.pop()
            if len(self.pending) >= 16:
                self.pending.clear()
                self.generation += 1
                self.report("Overloaded output: dropped backlog")
                return
            self.pending.append((self.generation, monotonic(), command))
            self.cv.notify()

    def cancel(self):
        with self.cv:
            self.generation += 1
            self.pending.clear()

    def close(self):
        with self.cv:
            self.closed = True
            self.pending.clear()
            self.cv.notify()
        self.thread.join(timeout=2)

    def _run(self):
        previous = -1
        while True:
            with self.cv:
                while not self.pending and not self.closed:
                    self.cv.wait()
                if self.closed:
                    return
                generation, queued, command = self.pending.popleft()
            if generation != previous:
                self.output.anchors.clear()
                previous = generation
            if monotonic() - queued > 0.5 and (command[2] is None or self._superseded(command)):
                # Old taps are never applied late. An old slide is skipped only when a newer
                # position for the same contact is queued, so the final position still lands.
                self.report("Skipped expired slider command")
                continue
            try:
                self.output.apply(command)
            except BusLost as err:
                self._die("Panel message bus lost: " + str(err))
                return
            except RuntimeError as err:
                # A failed toggle is deliberately never resent. Subsequent touches remain usable.
                self.report("Local load request rejected: " + str(err))
                self.output.show(command[0], "error")
            except (OSError, ValueError, KeyError) as err:
                self.report("Local load unavailable: " + str(err))
                self.output.show(command[0], "error")
                self.cancel()
            except Exception as err:  # never leave the reader running with no output thread
                self._die("Slider output failed: {!r}".format(err))
                return

    def _superseded(self, command):
        with self.cv:
            return any(p[2][:2] == command[:2] for p in self.pending)

    def _die(self, text):
        self.report(text)
        with self.cv:
            self.closed = True
            self.pending.clear()
        if self.fatal is not None:
            self.fatal()
