"""Draws the trial's cases off screen on this computer (needs PyQt5 5.15): counts the drawing commands of a
picture, times the work for one, counts the pictures and saves a picture of each.

  draw.py <native folder> <out folder>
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
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import measure  # noqa: E402

lines = []
qInstallMessageHandler(lambda kind, where, text: lines.append(text))
app = QApplication(sys.argv[:1])
native, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
work = Path(tempfile.mkdtemp())
shutil.copytree(native, work / "native")
(work / "files").mkdir()
for path in [*(ROOT / "native").glob("Saver*.qml"), ROOT / "native/Screensaver.qml", HERE / "SaverProbe.qml"]:
    shutil.copy(path, work / "files")
shutil.copy(ROOT / "native/Ha.qml", work / "Ha-new.qml")
probe = work / "files/SaverProbe.qml"
probe.write_text(probe.read_text().replace(measure.RUN, str(work)))
measure.RUN = str(work)
measure.graft(str(work / "native"))
for name, old, new in (
    ("Panel.qml", "        listen();\n", ""),
    ("Ha.qml", "    function get(entityId) {\n", "    function get(entityId) {\n        if (entityId === 'weather.made_up') return "
     "{ state: 'partlycloudy', attributes: { temperature: 71.6 } };\n"),
    ("Ha.qml", "    function getForecast(entityId, type, cb) {\n", "    function getForecast(entityId, type, cb) {\n"
     "        if (entityId === 'weather.made_up') return cb([{ temperature: 75, templow: 58 }]);\n")):
    text = (work / "native" / name).read_text()
    assert old in text, (name, old)
    (work / "native" / name).write_text(text.replace(old, new))
(work / "native/shot.qml").write_text("""
import QtQuick 2.15
import "."
Item { width: 720; height: 1280
    Rectangle { anchors.fill: parent; color: "#ff00ff" }
    Screensaver { objectName: "ss"; anchors.fill: parent; active: false; visible: active; weatherEntity: "weather.made_up" } }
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


saver = root.findChild(QObject, "ss")
for case in json.loads((HERE / "cases.json").read_text())["quick"]:
    if len(sys.argv) > 3 and not re.search(sys.argv[3], case["name"]):
        continue
    measure.show(case)
    saver.setProperty("active", True)
    spin(1)
    del lines[:]
    n, spent = spin(2)
    kinds = re.findall(r"-> (Opaque|Alpha): (\d+) nodes in (\d+) batches", "\n".join(lines))
    last = kinds[-2:] if kinds else "no picture"
    print(f"{case['name']}: {n / 2:.1f} pictures a second, commands {last}, "
          f"{1000 * spent / n if n else 0:.2f} ms each to draw")
    view.grabFramebuffer().save(str(out / (re.sub(r"\W+", "-", case["name"]) + ".png")))
    saver.setProperty("active", False)
    spin(0.3)
    left = [o.metaObject().className() for o in saver.findChildren(QObject) if re.match("Saver(Stars|Rain|Snow|Drift|Photos|Color)", o.metaObject().className())]
    idle, _ = spin(0.5)
    print(f"   after the screensaver ended: {len(left)} of its objects left, {idle} pictures drawn")
    problems = sorted({x for x in lines if re.search(r"Error|Cannot|Unable|hader|not a type|Binding loop", x)})
    if problems:
        print("   PROBLEMS:", problems[:5])
shutil.rmtree(work)
sys.stdout.flush()
os._exit(0)
