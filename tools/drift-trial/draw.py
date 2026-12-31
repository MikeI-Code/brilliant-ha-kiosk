"""Draws the moving gradient off screen on this computer (needs PyQt5 5.15). Not part of a release.

  draw.py cost <out>                   each look: drawing commands and time of a picture, at rest and after
  draw.py look <out>                   each look with several gradients: contrast of the texts over the whole way,
                                       and the largest change from one picture to the next at speed 3 and 15 a second
  draw.py saver <out>                  the screensaver with its settings, and what is left when it ends
  GRADIENT=<name> draw.py shade <out>  drawing commands with each SCREENSAVER_SHADE
  LOOK=<look> GRADIENT=<name> draw.py clip <out> <secs> <speed>    pictures for a clip, RATE (5) a second of the clip
"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

if "-NSTreatUnknownArgumentsAsOpen" not in sys.argv:     # else macOS may crash, trying to open the arguments as files
    os.execv(sys.executable, [sys.executable, "-B", *sys.argv, "-NSTreatUnknownArgumentsAsOpen", "NO"])
os.environ.update(QML_XHR_ALLOW_FILE_READ="1", QSG_RENDERER_DEBUG="render", QML_DISABLE_DISK_CACHE="1",
                  QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM="1")
from PyQt5.QtCore import QCoreApplication, QEvent, QObject, Qt, QUrl, qInstallMessageHandler  # noqa: E402
from PyQt5.QtGui import QImage  # noqa: E402
from PyQt5.QtQuickWidgets import QQuickWidget  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

GRADIENTS = {
    "default": "#0b1d3a #1f5f8b #6a3d7c 180",
    "two-blues": "#1b2a41 #5b7fa6 180",
    "dark-to-light": "#101820 #f2d9a0 180",
    "light": "#fde2c8 #f7b7a3 #cfe3f5 135",
    "evening": "#1b1147 #7a1f5c #b8432f #14506b 160",
    "four": "#0f2027 #203a43 #2c5364 #7b4397 150",
}
lines = []
qInstallMessageHandler(lambda kind, where, text: lines.append(text))
app = QApplication(sys.argv[:1])
what, out = sys.argv[1], Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
work = Path(tempfile.mkdtemp())
native = work / "native"
shutil.copytree(Path(__file__).parent.parent.parent / "native", native)
panel = (native / "Panel.qml").read_text()
assert panel.count("        listen();\n") == 1
(native / "Panel.qml").write_text(panel.replace("        listen();\n", ""))
# The settings files are this trial's own.
for name in ("Ha.qml", "SaverPhotos.qml"):
    text = (native / name).read_text()
    for path in ("/var/lib/ha-kiosk/overrides.env", "/etc/ha-kiosk/kiosk.env", "/run/ha-kiosk-display/photos.txt"):
        text = text.replace(path, f"{work}/{path.rsplit('/', 1)[1]}")
    (native / name).write_text(text)
assert str(work) in (native / "Ha.qml").read_text()
(native / "shot.qml").write_text("""
import QtQuick 2.15
import "."
Item { width: 720; height: 1280
    property string kind: ""
    property var colors: ["#0b1d3a", "#1f5f8b", "#6a3d7c"]
    property string look: "areas"
    Loader { anchors.fill: parent; sourceComponent: ({ still: still, drift: moving })[parent.kind] }
    Component { id: still; GradientFill { colors: ["#0b1d3a", "#1f5f8b", "#6a3d7c"] } }
    Component { id: moving; SaverDrift { objectName: "drift"; look: parent.parent.look; rate: 15 } }
    Screensaver { objectName: "ss"; anchors.fill: parent; active: false; visible: active } }
""")
view = QQuickWidget()
view.setAttribute(Qt.WA_DontShowOnScreen)       # drawn as usual, but no window appears
view.resize(720, 1280)
view.setSource(QUrl.fromLocalFile(str(native / "shot.qml")))
root = view.rootObject()
if root is None:
    sys.exit("does not load: " + "; ".join(e.toString() for e in view.errors()))
drawn = {"n": 0, "secs": 0, "from": 0}


def begin():
    drawn["from"] = time.perf_counter()


def end():
    drawn["n"] += 1
    drawn["secs"] += time.perf_counter() - drawn["from"]


view.quickWindow().beforeSynchronizing.connect(begin, Qt.DirectConnection)
view.quickWindow().afterRendering.connect(end, Qt.DirectConnection)
view.show()


def spin(secs):
    drawn.update(n=0, secs=0)
    until = time.time() + secs
    while time.time() < until:
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        time.sleep(0.001)
    return drawn["n"], drawn["secs"]


def grab(name):
    view.grabFramebuffer().save(str(out / f"{name}.png"), "PNG", 90)      # little packing: faster


def drift():
    return next((o for o in root.findChildren(QObject) if o.metaObject().indexOfProperty("levels") >= 0), None)


def screensaver(gradient, more=""):
    (work / "overrides.env").write_text(
        f'SCREENSAVER_BACKGROUND=moving_gradient\nSCREENSAVER_GRADIENT_COLOR="{gradient}"\n{more}')
    ss = root.findChild(QObject, "ss")
    ss.setProperty("active", True)
    spin(0.3)
    return ss


LOOKS = ("bands", "waves", "areas")


def pixels():
    image = view.grabFramebuffer().convertToFormat(QImage.Format_RGB888)
    data = image.constBits().asstring(image.byteCount())
    rows = [data[y * image.bytesPerLine():][:3 * image.width()] for y in range(0, image.height(), 16)]
    return [[tuple(row[3 * x:3 * x + 3]) for x in range(0, image.width(), 16)] for row in rows]


def light(color):
    one, two, three = (c / 255 / 12.92 if c <= 10 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in color)
    return 0.2126 * one + 0.7152 * two + 0.0722 * three


if what == "cost":
    for kind in ("still", *LOOKS):
        root.setProperty("kind", "")
        root.setProperty("look", kind)
        root.setProperty("kind", "still" if kind == "still" else "drift")
        spin(1)
        del lines[:]
        n, spent = spin(3)
        batches = re.findall(r"-> (Opaque|Alpha): (\d+) nodes in (\d+) batches", "\n".join(lines))
        print(f"{kind}: {n / 3:.1f} pictures a second, commands {batches[-2:]}, {1000 * spent / n if n else 0:.2f} ms each to draw")
        if drift():
            drift().setProperty("running", False)
            spin(0.2)
            print("   standing still:", spin(1)[0], "pictures in a second")
    root.setProperty("kind", "")
elif what == "look":
    root.setProperty("kind", "drift")
    for look in LOOKS:
        root.setProperty("look", look)
        for name, gradient in GRADIENTS.items():
            *colors, angle = gradient.split()
            d = drift()
            d.setProperty("running", False)
            d.setProperty("levels", 0)
            d.setProperty("colors", colors)
            d.setProperty("angle", float(angle))
            ink = d.property("best")
            least, most = 99, 0
            for t in range(0, 3120, 78):
                d.setProperty("t", t)
                spin(0.02)
                one = pixels()
                for row in one:
                    for color in row:
                        own = light(color)
                        least = min(least, 1.05 / (own + 0.05) if ink == "#ffffff" else (own + 0.05) / 0.05)
                d.setProperty("t", t + 3 / 15)
                spin(0.02)
                two = pixels()
                most = max(most, *(abs(a - b) for r, s in zip(one, two) for p, q in zip(r, s) for a, b in zip(p, q)))
            print(f"{look}, {name}: ink {ink}, least contrast {least:.2f} (without the foreground's shade), "
                  f"largest step {most} of 255")
    root.setProperty("kind", "")
elif what == "saver":
    # The settings, as the screensaver reads them, and what is left afterwards.
    for more, shown in (("", ["waves", 15, 3]), ("SCREENSAVER_GRADIENT_LOOK=areas\nSCREENSAVER_GRADIENT_RATE=30\nSCREENSAVER_GRADIENT_SPEED=6", ["areas", 30, 6]),
                        ("SCREENSAVER_GRADIENT_LOOK=bands\nSCREENSAVER_GRADIENT_RATE=10", ["bands", 10, 3])):
        ss = screensaver(GRADIENTS["default"], more)
        spin(1)     # a new window draws at the full rate at first
        d = drift()
        start = d.property("t")
        n = spin(3)[0] / 3
        print([d.property(k) for k in ("look", "rate", "speed")], "expected", shown, "| covers", ss.property("covers"),
              f"| {n:.1f} pictures a second | {(d.property('t') - start) / 3:.1f} seconds of the way each second")
        grab(f"saver-{shown[0]}")
        ss.setProperty("active", False)
        spin(0.3)
        print("   after it ended: exists", drift() is not None, "| covers", ss.property("covers"), "| pictures in 1 s:", spin(1)[0])
elif what == "shade":
    # What the foreground adds to each picture. A text changes at most once a minute.
    for shade in ("gradient", "shadow", "nothing"):
        ss = screensaver(GRADIENTS[os.environ.get("GRADIENT", "default")], f"SCREENSAVER_SHADE={shade}")
        spin(1.5)
        del lines[:]
        n = spin(3)[0]
        found = re.findall(r"-> (?:Opaque|Alpha): \d+ nodes in (\d+) batches", "\n".join(lines))
        print(f"{shade}: {n / 3:.1f} pictures a second, {sum(map(int, found)) / n:.2f} commands and "
              f"{len(found) / 2 / n:.2f} passes for each picture")
        grab(f"shade-{shade}")
        ss.setProperty("active", False)
        spin(0.3)
        print("   after it ended: pictures in 1 s:", spin(1)[0])
elif what == "clip":
    screensaver(GRADIENTS[os.environ.get("GRADIENT", "default")])
    d = drift()
    d.setProperty("running", False)
    d.setProperty("look", os.environ.get("LOOK", "areas"))
    rate = int(os.environ.get("RATE", "5"))
    for frame in range(int(float(sys.argv[3]) * rate)):
        d.setProperty("t", frame / rate * float(sys.argv[4]))
        spin(0.02)
        grab(f"{frame:04d}")
problems = sorted({x for x in lines if re.search(r"Error|Cannot|Unable|hader|not a type|Binding loop", x)})
print("PROBLEMS:", problems[:6] or "none")
shutil.rmtree(work)
sys.stdout.flush()
os._exit(0)
