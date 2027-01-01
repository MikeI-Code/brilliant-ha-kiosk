#!/usr/bin/env bash
# Restore the stock Brilliant UI.
# Usage: scripts/uninstall.sh [panel] [--purge]   (--purge also deletes all kiosk files and settings)
set -euo pipefail
PANEL="${1:-${PANEL:-panel1}}"
PURGE="${2:-}"
. "$(dirname "$0")/_remote.sh"
# A firmware update block outlives the kiosk, and nothing on the panel shows it then: ask
# (as ha-kiosk-setup does), and take no answer for granted. Without a terminal, say so.
UPDATER=update_manager.service UNITS=/etc/systemd/system KEPT_OFF=/var/lib/ha-kiosk/firmware-updates-off VERB=""
WANTED=$UNITS/multi-user.target.wants/$UPDATER
if remote "[ -e $UNITS/$UPDATER ] && { [ -e $KEPT_OFF ] || [ ! -L $WANTED ]; }" </dev/null; then
  if [ -t 0 ]; then
    cat <<'EOF'

Brilliant's firmware updates are turned off on this panel. They will stay off after the kiosk is removed.

Turn Brilliant's firmware updates back on?
  Yes: the panel installs Brilliant's future updates, including security fixes. An update could also remove features.
  No:  the panel stays on its current firmware. You can turn updates on later.

EOF
    while :; do
      read -r -p "Type y to re-enable firmware updates, or type n to keep them disabled: " ANSWER ||
        { echo; echo "No answer about firmware updates: nothing was removed." >&2; exit 1; }
      case "$ANSWER" in [Yy]|[Yy][Ee][Ss]) VERB=enable; break ;; [Nn]|[Nn][Oo]) VERB=disable; break ;; esac
    done
  elif remote "[ -L $WANTED ] && ! grep -qx stronger $KEPT_OFF" </dev/null; then
    # The lighter block needs the kiosk, so it ends with it: the updater is still enabled.
    remote "rm -f $KEPT_OFF" </dev/null
    echo "Brilliant's firmware updates come back when the panel restarts without the kiosk."
  else
    echo "Brilliant's firmware updates are off on this panel, and stay off after the kiosk is removed."
    VERB=disable
  fi
fi
# Before Brilliant's software restarts, which then sees how it is. The kiosk kept them off itself
# (the lighter block): without it, only a disabled updater stays off.
if [ -n "$VERB" ]; then remote "rm -f $KEPT_OFF; systemctl $VERB --now $UPDATER" </dev/null; fi
remote "if [ -x /etc/ha-kiosk/install-local.sh ]; then sh /etc/ha-kiosk/install-local.sh --uninstall $PURGE;
        else echo 'Older install: run scripts/install.sh $PANEL once, then uninstall again'; exit 1; fi"
case "$VERB" in
  enable) echo "Brilliant's firmware updates are on again." ;;
  disable) echo "Brilliant's firmware updates stay off. To turn them on, on the panel: systemctl enable --now $UPDATER" ;;
esac
