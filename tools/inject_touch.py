#!/usr/bin/env python3
"""Inject synthetic touches into the panel's touchscreen, to test gestures without touching it.
Run on the panel:  python3 inject_touch.py swipe2down | swipe3down | swipe3up | tap2 | tap3 | tap1 X Y
Writing to the touchscreen's input device delivers the events to every reader, exactly like real
fingers. Coordinates are screen pixels (720x1280), which is also the range both touchscreens report.
"""
import struct, sys, time
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
SLOT, TRK, MX, MY, BTN_TOUCH, ABS_X, ABS_Y = 0x2f, 0x39, 0x35, 0x36, 330, 0, 1
def touchscreen():
    """The touchscreen's device, found as the kiosk's services find it (touch_device in
    ha-kiosk-common.py: next to this file on a panel, in ../kiosk in the repository): event0 on the
    i.MX6 panels, event1 on the i350, or TOUCH_DEVICE. Without that file, event0."""
    import importlib.util, os
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(here, "ha-kiosk-common.py"), os.path.join(here, "..", "kiosk", "ha-kiosk-common.py")):
        if os.path.isfile(path):
            spec = importlib.util.spec_from_file_location("ha_kiosk_common", path)
            common = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(common)
            return common.touch_device()
    return "/dev/input/event0"
f = open(touchscreen(), "wb", buffering=0)
def ev(t, c, v): f.write(struct.pack("llHHi", 0, 0, t, c, v))
def syn(): ev(EV_SYN, 0, 0)
def gesture(paths, steps=12, dt=0.025, hold=0.0):
    for i, (x0, y0, x1, y1) in enumerate(paths):
        ev(EV_ABS, SLOT, i); ev(EV_ABS, TRK, 100 + i); ev(EV_ABS, MX, x0); ev(EV_ABS, MY, y0)
    ev(EV_KEY, BTN_TOUCH, 1); ev(EV_ABS, ABS_X, paths[0][0]); ev(EV_ABS, ABS_Y, paths[0][1]); syn(); time.sleep(0.04)
    for s in range(1, steps + 1):
        for i, (x0, y0, x1, y1) in enumerate(paths):
            ev(EV_ABS, SLOT, i); ev(EV_ABS, MX, x0 + (x1 - x0) * s // steps); ev(EV_ABS, MY, y0 + (y1 - y0) * s // steps)
        syn(); time.sleep(dt)
    time.sleep(hold)
    for i in range(len(paths)):
        ev(EV_ABS, SLOT, i); ev(EV_ABS, TRK, -1)
    ev(EV_KEY, BTN_TOUCH, 0); syn()
kind = sys.argv[1]
if kind == "swipe2down":
    gesture([(300, 300, 300, 700), (420, 300, 420, 700)], steps=20)
elif kind == "tap2":
    gesture([(330, 56, 330, 56), (490, 56, 490, 56)], steps=2, dt=0.03)
elif kind == "tap3":
    gesture([(250, 600, 250, 600), (360, 600, 360, 600), (470, 600, 470, 600)], steps=2, dt=0.03)
elif kind == "swipe3down":
    gesture([(250, 400, 250, 540), (360, 400, 360, 540), (470, 400, 470, 540)], steps=14)
elif kind == "swipe3up":
    gesture([(250, 540, 250, 400), (360, 540, 360, 400), (470, 540, 470, 400)], steps=14)
elif kind == "swipe2hold":     # two fingers move up and stay down for 4 s (for screenshots)
    gesture([(300, 700, 300, 520), (420, 700, 420, 520)], steps=14, hold=4)
elif kind == "tap1":
    x, y = int(sys.argv[2]), int(sys.argv[3])
    gesture([(x, y, x, y)], steps=2, dt=0.03)
