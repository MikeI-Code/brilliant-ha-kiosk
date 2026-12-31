"""Draws the trial's cases off screen on this computer (needs PyQt5 5.15): counts the drawing commands of a
picture, times the work for one, counts the pictures, and saves pictures for a look or a clip.

  draw.py <native folder> <out folder> [clip <case name> <seconds>]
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
    os.execv(sys.executable, [sys.executable, *sys.argv, "-NSTreatUnknownArgumentsAsOpen", "NO"])
os.environ.update(QML_XHR_ALLOW_FILE_READ="1", QSG_RENDERER_DEBUG="render", QML_DISABLE_DISK_CACHE="1",
                  QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM="1")
from PyQt5.QtCore import QCoreApplication, QEvent, QMetaObject, QObject, Qt, QUrl, qInstallMessageHandler
from PyQt5.QtQuickWidgets import QQuickWidget
from PyQt5.QtWidgets import QApplication

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import measure  # noqa: E402

lines = []
qInstallMessageHandler(lambda kind, where, text: lines.append(text))
app = QApplication(sys.argv[:1])
native, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
work = Path(tempfile.mkdtemp())
shutil.copytree(native, work / "native")
for path in [*HERE.glob("*.qml"), HERE / "star.png", HERE.parent.parent / "native/SaverStars.qml"]:
    shutil.copy(path, work / "native")
drift = os.environ.get("DRIFT")
if drift:
    shutil.copy(drift, work / "native")
measure.change(work / "native/Screensaver.qml", measure.patch_screensaver)
for name, old, new in (("SaverTrial.qml", measure.RUN, str(work)), ("Panel.qml", "        listen();\n", "")):
    text = (work / "native" / name).read_text()
    assert old in text or name == "Panel.qml", name        # older ones do not listen to the bridge
    (work / "native" / name).write_text(text.replace(old, new))
(work / "native/shot.qml").write_text("""
import QtQuick 2.15
import "."
Item { width: 720; height: 1280
    Rectangle { anchors.fill: parent; color: "#ff00ff" }
    Screensaver { objectName: "ss"; anchors.fill: parent; active: false
        onActiveChanged: { w = { state: "partlycloudy", attributes: { temperature: 71.6 } }; today = { temperature: 75, templow: 58 }; } } }
""")

view = QQuickWidget()
view.setAttribute(Qt.WA_DontShowOnScreen)       # drawn as usual, but no window appears
view.resize(720, 1280)
view.setSource(QUrl.fromLocalFile(str(work / "native/shot.qml")))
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
    """Runs the scene. Returns how many pictures it drew, and the seconds spent on them."""
    drawn.update(n=0, secs=0)
    until = time.time() + secs
    while time.time() < until:
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)     # exec() would do this
        time.sleep(0.001)
    return drawn["n"], drawn["secs"]


def show(case):
    (work / "case.json").write_text(json.dumps(case))


saver = root.findChild(QObject, "ss")
cases = [c for c in json.loads((HERE / "cases.json").read_text())["quick"]
         if not c["file"] or (work / "native" / c["file"]).exists()]
clip = sys.argv[4] if sys.argv[3] == "clip" else None
for case in cases:
    if clip and case["name"] != clip:
        continue
    show(case)
    saver.setProperty("active", True)
    spin(1)
    if clip:
        stars = next(o for o in saver.findChildren(QObject) if o.property("quietHeight") and o.property("rate"))
        rate = stars.property("rate")
        stars.setProperty("running", False)
        for frame in range(int(float(sys.argv[5]) * rate)):
            stars.setProperty("t", (3 + frame / rate * stars.property("speed")) % 64)
            view.grabFramebuffer().save(str(out / f"{frame:04d}.png"))
        break
    del lines[:]
    n, spent = spin(2)
    kinds = re.findall(r"-> (Opaque|Alpha): (\d+) nodes in (\d+) batches", "\n".join(lines))
    last = kinds[-2:] if kinds else "no picture"
    print(f"{case['name']}: {n / 2:.1f} pictures a second, commands {last}, "
          f"{1000 * spent / n if n else 0:.2f} ms each to draw")
    view.grabFramebuffer().save(str(out / (re.sub(r"\W+", "-", case["name"]) + ".png")))
    mover = next((o for o in saver.findChildren(QObject) if o.metaObject().indexOfMethod("step()") >= 0), None)
    if mover:
        begun = time.perf_counter()
        for _ in range(300):
            QMetaObject.invokeMethod(mover, "step")
        print(f"   moving the stars: {(time.perf_counter() - begun) / 300 * 1e6:.0f} microseconds a picture in JavaScript")
    saver.setProperty("active", False)
    spin(0.3)
    left = [o.metaObject().className() for o in saver.findChildren(QObject) if re.match("SaverStars|SaverDrift|Stars", o.metaObject().className())]
    idle, _ = spin(0.5)
    print(f"   after the screensaver ended: {len(left)} of its objects left, {idle} pictures drawn")
    problems = sorted({x for x in lines if re.search(r"Error|Cannot|Unable|hader|not a type|Binding loop", x)})
    if problems:
        print("   PROBLEMS:", problems[:5])
shutil.rmtree(work)
sys.stdout.flush()
os._exit(0)
