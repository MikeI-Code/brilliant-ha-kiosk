#!/usr/bin/env bash
# Restore the stock Brilliant UI.
# Usage: scripts/uninstall.sh [panel] [--purge]   (--purge also deletes all kiosk files and settings)
set -euo pipefail
PANEL="${1:-${PANEL:-panel1}}"
PURGE="${2:-}"
. "$(dirname "$0")/_remote.sh"
# "Disable firmware updates" outlives the kiosk, and nothing on the panel shows it then: ask
# (as ha-kiosk-setup does), and take no answer for granted. Without a terminal, say so.
UPDATER=update_manager.service UNITS=/etc/systemd/system ANSWER=""
if remote "[ -e $UNITS/$UPDATER ] && [ ! -L $UNITS/multi-user.target.wants/$UPDATER ]" </dev/null; then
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
      case "$ANSWER" in [Yy]|[Yy][Ee][Ss]|[Nn]|[Nn][Oo]) break ;; esac
    done
  else
    echo "Brilliant's firmware updates are off on this panel, and stay off after the kiosk is removed."
  fi
fi
remote "if [ -x /etc/ha-kiosk/install-local.sh ]; then sh /etc/ha-kiosk/install-local.sh --uninstall $PURGE;
        else echo 'Older install: run scripts/install.sh $PANEL once, then uninstall again'; exit 1; fi"
case "$ANSWER" in
  [Yy]*) remote "systemctl enable --now $UPDATER"; echo "Brilliant's firmware updates are on again." ;;
  [Nn]*) echo "Brilliant's firmware updates stay off. To turn them on, on the panel: systemctl enable --now $UPDATER" ;;
esac
