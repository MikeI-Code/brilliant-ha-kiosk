#!/bin/bash
# run.sh <panel number> quick | long [secs] | wake [times] | look [secs] | log | stop | restore
# Sends the trial to a panel's memory disk and starts it there as a unit of its own (saver-trial), so that a lost
# connection does not stop it. "log" shows what it wrote. "stop" ends it, and it puts the panel back.
# AT_NIGHT=1: also in the panel's night hours; the screen is then lit until the trial ends.
# DRIFT=<file>: the moving gradient (default: the last one that works alone, abfe9b8).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/../.." && pwd)"
P="$ROOT/../work/tools/p-ip"; PANEL="${1:?panel number}"; WHAT="${2:?what to measure}"; shift 2
case "$PANEL" in 77|69|87|91) ;; *) echo "only Kitchen (77), Foyer (69), Living Room (87), and Office (91, the user's word of 2026-12-31)"; exit 1 ;; esac
PY=/data/switch-embedded/env/bin/python
case "$WHAT" in
log) exec "$P" "$PANEL" 'cat /run/saver-trial/log; systemctl is-active saver-trial' ;;
stop) exec "$P" "$PANEL" 'systemctl stop saver-trial; tail -3 /run/saver-trial/log' ;;
restore) exec "$P" "$PANEL" "systemctl stop saver-trial 2>/dev/null; $PY /run/saver-trial/measure.py restore" ;;
quick|long|wake|look) ;;
*) echo "unknown: $WHAT"; exit 1 ;;
esac
case "$*" in *[!0-9]*) echo "not a number: $*"; exit 1 ;; esac
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; mkdir "$T/files"
cp "$ROOT/native/SaverStars.qml" "$HERE"/*.qml "$HERE/star.png" "$T/files/"
if [ -n "$DRIFT" ]; then cp "$DRIFT" "$T/files/SaverDrift.qml"; else git -C "$ROOT" show abfe9b8:native/SaverDrift.qml > "$T/files/SaverDrift.qml"; fi
cp "$HERE/measure.py" "$HERE/cases.json" "$T/"
"$P" "$PANEL" 'systemctl is-active -q saver-trial' && { echo "a trial is running on this panel already"; exit 1; }
(cd "$T"; COPYFILE_DISABLE=1 tar cf - .) | "$P" "$PANEL" 'rm -rf /run/saver-trial; umask 077; mkdir /run/saver-trial; tar xf - -C /run/saver-trial 2>/dev/null'
"$P" "$PANEL" "systemd-run --unit=saver-trial --collect -E AT_NIGHT=${AT_NIGHT:-0} -p TimeoutStopSec=90 -p KillMode=mixed \
  -p StandardOutput=file:/run/saver-trial/log -p StandardError=file:/run/saver-trial/log \
  $PY /run/saver-trial/measure.py $WHAT $*"
