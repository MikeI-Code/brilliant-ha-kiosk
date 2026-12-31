"""Draws the moving gradient off screen on this computer (needs PyQt5 5.15). Not part of a release.

  draw.py cost <out>                   each way: drawing commands and time of a picture, at rest and after
  draw.py look <out>                   the screensaver with several gradients, at five times of the movement
  draw.py clip <out> <secs> <speed>    pictures for a clip, 5 a second of the clip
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
from PyQt5.QtQuickWidgets import QQuickWidget  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

GRADIENTS = {
    "default": "#0b1d3a #1f5f8b #6a3d7c 180",
    "two-blues": "#1b2a41 #5b7fa6 180",
    "dark-to-light": "#101820 #f2d9a0 180",
    "light": "#fde2c8 #f7b7a3 #cfe3f5 135",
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
saver = (native / "Screensaver.qml").read_text()
for path in ("/var/lib/ha-kiosk/overrides.env", "/etc/ha-kiosk/kiosk.env", "/run/ha-kiosk-display/photos.txt"):
    assert path in saver
    saver = saver.replace(path, f"{work}/{path.rsplit('/', 1)[1]}")
(native / "Screensaver.qml").write_text(saver)
(native / "shot.qml").write_text("""
import QtQuick 2.15
import "."
Item { width: 720; height: 1280
    property string kind: ""
    property var colors: ["#0b1d3a", "#1f5f8b", "#6a3d7c"]
    Loader { anchors.fill: parent; sourceComponent: ({ still: still, fill: fill, turn: turn, shader: shader, "no noise": plain })[parent.kind] }
    Component { id: still; GradientFill { colors: ["#0b1d3a", "#1f5f8b", "#6a3d7c"] } }
    Component { id: turn; SaverDrift { objectName: "drift"; way: "turn"; rate: 15 } }
    Component { id: shader; SaverDrift { objectName: "drift"; rate: 15 } }
    Component { id: plain; SaverDrift { objectName: "drift"; rate: 15; levels: 0 } }
    Component { id: fill; Item { SaverDrift { id: way; objectName: "drift"; rate: 15; visible: false; anchors.fill: parent }
        GradientFill { anchors.fill: parent; colors: way.colors; angle: way.turned } } }
    Screensaver { objectName: "ss"; anchors.fill: parent; active: false; moving: true; visible: active
        onActiveChanged: { w = { state: "partlycloudy", attributes: { temperature: 71.6 } }; today = { temperature: 75, templow: 58 }; } } }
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
    view.grabFramebuffer().save(str(out / f"{name}.png"))


def drift():
    return next((o for o in root.findChildren(QObject) if o.metaObject().indexOfProperty("slid") >= 0), None)


def screensaver(gradient):
    (work / "overrides.env").write_text(f'SCREENSAVER_BACKGROUND=color\nSCREENSAVER_COLOR="{gradient}"\n')
    ss = root.findChild(QObject, "ss")
    ss.setProperty("active", True)
    spin(0.3)
    return ss


if what == "cost":
    for kind in ("still", "fill", "turn", "shader", "no noise"):
        root.setProperty("kind", kind)
        spin(0.5)
        del lines[:]
        n, spent = spin(3)
        batches = re.findall(r"-> (Opaque|Alpha): (\d+) nodes in (\d+) batches", "\n".join(lines))
        print(f"{kind}: {n / 3:.1f} pictures a second, commands {batches[-2:]}, {1000 * spent / n if n else 0:.2f} ms each to draw")
        if drift():
            drift().setProperty("running", False)
            for t in (0, 60, 200):
                drift().setProperty("t", t)
                spin(0.1)
                grab(f"{kind.replace(' ', '-')}-{t}")
            print("   standing still:", spin(1)[0], "pictures in a second")
        else:
            grab(kind)
    root.setProperty("kind", "")
elif what == "look":
    for name, gradient in GRADIENTS.items():
        ss = screensaver(gradient)
        d = drift()
        d.setProperty("running", False)
        inks = set()
        for t in range(0, 3120, 13):
            d.setProperty("t", t)
            inks.add((ss.property("inkLeft"), ss.property("inkRight")))
        for t in (0, 60, 100, 180, 290):
            d.setProperty("t", t)
            spin(0.1)
            grab(f"{name}-{t}")
        print(json.dumps({"gradient": name, "amount": round(d.property("amount"), 2), "inks": sorted(inks)}))
        ss.setProperty("active", False)
        spin(0.3)
        print("   after it ended: exists", drift() is not None, "| pictures in 1 s:", spin(1)[0])
elif what == "clip":
    screensaver(GRADIENTS[os.environ.get("GRADIENT", "default")])
    d = drift()
    d.setProperty("running", False)
    for frame in range(int(float(sys.argv[3]) * 5)):
        d.setProperty("t", frame / 5 * float(sys.argv[4]))
        spin(0.02)
        grab(f"{frame:04d}")
problems = sorted({x for x in lines if re.search(r"Error|Cannot|Unable|hader|not a type|Binding loop", x)})
print("PROBLEMS:", problems[:6] or "none")
shutil.rmtree(work)
sys.stdout.flush()
os._exit(0)
