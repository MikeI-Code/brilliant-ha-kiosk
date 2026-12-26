#!/usr/bin/env bash
# Save what a bug report needs from a panel: status, recent logs, wired loads and the last failed
# install. Usage: scripts/report.sh [panel] [file]. Nothing is sent anywhere.
set -euo pipefail
PANEL="${1:-${PANEL:-panel1}}"
. "$(dirname "$0")/_remote.sh"
OUT="${2:-kiosk-report-$PANEL.json}"
# A failed install leaves its own copy of the tool; use it when it is newer or the only one.
# shellcheck disable=SC2016
remote 't=/var/lib/ha-kiosk/ha-kiosk-setup; s=/var/lib/ha-kiosk/diagnostics/ha-kiosk-setup
if [ -f "$s" ] && { [ ! -f "$t" ] || [ "$s" -nt "$t" ]; }; then t="$s"; fi
if [ ! -f "$t" ]; then echo "ha-kiosk-setup is not on this panel" >&2; exit 1; fi
/data/switch-embedded/env/bin/python "$t" diagnostics' > "$OUT.tmp" || { rm -f "$OUT.tmp"; exit 1; }
mv "$OUT.tmp" "$OUT"
echo "Saved $OUT. Issues are public: read it before you attach it to"
echo "https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/new?template=bug_report.yml"
