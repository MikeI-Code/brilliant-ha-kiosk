#!/bin/sh
# Install, update or remove the HA kiosk ON THE PANEL, from an unpacked release bundle.
# Non-interactive and idempotent, so other tools (fleet managers, HA integrations) can drive it.
#
#   install-local.sh [--env FILE] [--token FILE] [--layout FILE] [--no-mqtt] [--no-restart]
#   install-local.sh --uninstall [--purge]
#   install-local.sh --version
#
#   --env FILE     kiosk.env to install (default: keep the panel's current /etc/ha-kiosk/kiosk.env)
#   --token FILE   Home Assistant long-lived token (default: keep the current one)
#   --layout FILE  local layout.json fallback (default: keep current, else the bundled example)
#   --no-mqtt      set KIOSK_MQTT=0: don't publish the panel over MQTT (another tool already does)
#   --no-restart   install files and units but don't (re)start anything
#   --uninstall    stop the kiosk and give the screen back to Brilliant's own UI
#   --purge        with --uninstall: also delete all kiosk files, settings, photos and the swap file
#
# Exit status 0 on success. Output is plain log lines.
set -eu

BUNDLE="$(cd "$(dirname "$0")" && pwd)"
DEST=/etc/ha-kiosk
STATE=/var/lib/ha-kiosk
UNITS="ha-kiosk.service ha-kiosk-display.service ha-kiosk-bridge.service ha-kiosk-swap.service ha-kiosk-voice.service ha-kiosk-intercom.service ha-kiosk-capture.service ha-kiosk-sliders.service"
DROPIN=/etc/systemd/system/message_bus.service.d/ha-kiosk-display.conf
TMPFILES=/etc/tmpfiles.d/ha-kiosk.conf

log() { echo "ha-kiosk: $*"; }
die() { echo "ha-kiosk: error: $*" >&2; exit 1; }

ENV_FILE= TOKEN_FILE= LAYOUT_FILE= NO_MQTT=0 RESTART=1 ACTION=install PURGE=0
while [ $# -gt 0 ]; do
    case "$1" in
        --env) ENV_FILE="$2"; shift ;;
        --token) TOKEN_FILE="$2"; shift ;;
        --layout) LAYOUT_FILE="$2"; shift ;;
        --no-mqtt) NO_MQTT=1 ;;
        --no-restart) RESTART=0 ;;
        --uninstall) ACTION=uninstall ;;
        --purge) PURGE=1 ;;
        --version) cat "$BUNDLE/VERSION" 2>/dev/null || echo unknown; exit 0 ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        *) die "unknown option $1" ;;
    esac
    shift
done
[ "$(id -u)" = 0 ] || die "run as root"

uninstall() {
    log "stopping the kiosk"
    systemctl disable --now ha-kiosk.service ha-kiosk-sliders.service ha-kiosk-display.service ha-kiosk-bridge.service ha-kiosk-voice.service ha-kiosk-intercom.service ha-kiosk-capture.service 2>/dev/null || true
    rm -f "$DROPIN.new"
    if [ -f "$DROPIN" ]; then
        rm -f "$DROPIN"; systemctl daemon-reload
        log "restarting Brilliant services (message_bus) to give the screen back"
        systemctl restart message_bus || true
    fi
    if [ "$PURGE" = 1 ]; then
        systemctl disable --now ha-kiosk-swap.service 2>/dev/null || true
        for u in $UNITS; do rm -f "/etc/systemd/system/$u"; done
        rm -rf /etc/systemd/system/ha-kiosk.service.d "$TMPFILES" /run/ha-kiosk-shadow
        rm -rf "$DEST" "$STATE" /var/lib/ha-kiosk-swap
        systemctl daemon-reload
        log "removed all kiosk files"
    fi
    systemctl reset-failed ha-kiosk.service ha-kiosk-display.service ha-kiosk-bridge.service 2>/dev/null || true
    systemctl enable --now switch_ui_app
    log "stock Brilliant UI restored"
}

# The display drop-in for message_bus: the bundle's header, then one bind per display file that
# exists on this panel. The files sit at different sysfs paths on the i.MX6 and the i350 (and the
# i350 has no fb@0), and binding onto a missing path stops message_bus with 226/NAMESPACE.
SYS_BACKLIGHT="${SYS_BACKLIGHT:-/sys/class/backlight/backlight_lcd}"
SYS_FB="${SYS_FB:-/sys/class/graphics/fb0}"
real_dir() {    # the directory behind a sysfs class link, or nothing (plain POSIX: no readlink -f)
    (cd -P "$1" 2>/dev/null && pwd -P) || true
}
render_dropin() {
    cat "$BUNDLE/systemd/message_bus-ha-kiosk.conf"
    backlight=$(real_dir "$SYS_BACKLIGHT")
    fb=$(real_dir "$SYS_FB")
    for bind in "brightness:$backlight/brightness" "bl_power:$backlight/bl_power" "blank:$fb/blank"; do
        target=${bind#*:}
        if [ -e "$target" ]; then echo "BindPaths=-/run/ha-kiosk-shadow/${bind%%:*}:$target"; fi
    done
}
# Put the rendered drop-in in place. DROPIN_CHANGED=1 (message_bus is restarted) only when its
# settings changed: comment lines do not count, and an installed drop-in with the same settings is
# left as it is. So a reworded header restarts nothing on an upgrade, and nothing again on a
# rollback to a release whose installer compares the whole file.
dropin_settings() {
    grep -v '^#' "$1" 2>/dev/null || true
}
install_dropin() {
    DROPIN_CHANGED=0
    render_dropin > "$DROPIN.new"
    log "display drop-in: $(grep -c '^BindPaths=' "$DROPIN.new" || true) of 3 display files bound"
    if [ -f "$DROPIN" ] && [ "$(dropin_settings "$DROPIN.new")" = "$(dropin_settings "$DROPIN")" ]; then
        rm -f "$DROPIN.new"
    else
        mv -f "$DROPIN.new" "$DROPIN"; DROPIN_CHANGED=1
    fi
}

install_files() {
    [ -f "$BUNDLE/ha-kiosk/native/main.qml" ] || die "bundle is incomplete (no ha-kiosk/native/main.qml next to this script)"
    # ha-kiosk-display.sh and ha-kiosk-ui.sh source it and do not start without it
    [ -f "$BUNDLE/ha-kiosk/ha-kiosk-hw.sh" ] || die "bundle is incomplete (no ha-kiosk/ha-kiosk-hw.sh next to this script)"
    if [ -f "$BUNDLE/MANIFEST.sha256" ]; then
        (cd "$BUNDLE" && sha256sum -c MANIFEST.sha256 >/dev/null) || die "bundle checksum mismatch"
    fi
    mkdir -p "$DEST/native" "$STATE" /etc/systemd/system/ha-kiosk.service.d /etc/systemd/system/message_bus.service.d
    # Code: replace what the bundle ships; keep the panel's own files (kiosk.env, token, layout, photos).
    rm -rf "$DEST/native.new"
    cp -r "$BUNDLE/ha-kiosk/native" "$DEST/native.new"
    [ -f "$DEST/native/layout.json" ] && cp "$DEST/native/layout.json" "$DEST/native.new/layout.json"
    rm -rf "$DEST/native.old"; [ -d "$DEST/native" ] && mv "$DEST/native" "$DEST/native.old"
    mv "$DEST/native.new" "$DEST/native"; rm -rf "$DEST/native.old"
    for f in "$BUNDLE"/ha-kiosk/*; do
        [ -f "$f" ] && cp "$f" "$DEST/"
    done
    chmod 755 "$DEST"/*.sh "$DEST"/*.py 2>/dev/null || true
    chmod 644 "$DEST/ha-kiosk-hw.sh"    # sourced by the two scripts above, never run
    cp "$BUNDLE/VERSION" "$DEST/VERSION" 2>/dev/null || true
    cp "$0" "$DEST/install-local.sh" 2>/dev/null || true   # keep the uninstaller on the panel

    # Secrets (kiosk.env may hold the MQTT password; token is the HA token) are written as a 0600
    # temp file under umask 077 and renamed into place, so no copy is ever readable by others.
    put_secret() {  # put_secret SRC DEST
        rm -f "$2.new"
        # A copy that failed (a full disk) never replaces the file: the privacy locks are its last lines.
        if ! { (umask 077; cp "$1" "$2.new") && chmod 600 "$2.new"; }; then
            rm -f "$2.new"; die "could not write $2; the old one is kept"
        fi
        sync "$2.new" 2>/dev/null || true
        mv -f "$2.new" "$2"
    }
    if [ -n "$ENV_FILE" ]; then put_secret "$ENV_FILE" "$DEST/kiosk.env"
    elif [ ! -f "$DEST/kiosk.env" ]; then put_secret "$BUNDLE/kiosk.env.example" "$DEST/kiosk.env"
    else chmod 600 "$DEST/kiosk.env"; fi
    if [ "$NO_MQTT" = 1 ]; then
        rm -f "$DEST/kiosk.env.tmp"
        (umask 077; grep -v '^KIOSK_MQTT=' "$DEST/kiosk.env" > "$DEST/kiosk.env.tmp" || true
         echo "KIOSK_MQTT=0" >> "$DEST/kiosk.env.tmp")
        mv -f "$DEST/kiosk.env.tmp" "$DEST/kiosk.env"
    fi
    if [ -n "$TOKEN_FILE" ]; then put_secret "$TOKEN_FILE" "$DEST/token"
    elif [ -f "$DEST/token" ]; then chmod 600 "$DEST/token"; fi
    if [ -n "$LAYOUT_FILE" ]; then cp "$LAYOUT_FILE" "$DEST/native/layout.json"
    elif [ ! -f "$DEST/native/layout.json" ]; then cp "$DEST/native/layout.example.json" "$DEST/native/layout.json"; fi

    for u in $UNITS; do cp "$BUNDLE/systemd/$u" "/etc/systemd/system/$u"; done
    printf '[Service]\n' > /etc/systemd/system/ha-kiosk.service.d/native.conf   # neutralise an early-testing drop-in
    cp "$BUNDLE/systemd/ha-kiosk-tmpfiles.conf" "$TMPFILES"
    systemd-tmpfiles --create "$TMPFILES"
    install_dropin
    systemctl daemon-reload
    log "installed $(cat "$DEST/VERSION" 2>/dev/null || echo 'unknown version') to $DEST"
}

no_kiosk() {    # the kiosk does not run: the screen goes back to Brilliant's UI before we give up
    log "$1"
    PURGE=0
    uninstall || true
    systemctl is-active --quiet switch_ui_app || die "$1, and Brilliant's UI did not start either (journalctl -u switch_ui_app)"
    die "$1; Brilliant's UI is back"
}

start() {
    # Stop Brilliant's own screen-off logic from fighting the kiosk (see message_bus-ha-kiosk.conf).
    if [ "$DROPIN_CHANGED" = 1 ]; then
        log "restarting Brilliant services (message_bus) to apply the display drop-in"
        # Brilliant's services (lights, sliders, HomeKit) all hang off message_bus. If it does not
        # come back with the drop-in, take the drop-in away again and stop here.
        if ! systemctl restart message_bus; then
            rm -f "$DROPIN"; systemctl daemon-reload; systemctl restart message_bus || true
            die "message_bus did not restart with the display drop-in; drop-in removed (journalctl -u message_bus)"
        fi
    fi
    systemctl disable --now switch_ui_app 2>/dev/null || true
    systemctl enable ha-kiosk-swap.service ha-kiosk-display.service ha-kiosk-bridge.service ha-kiosk.service ||
        no_kiosk "the kiosk's units could not be enabled"
    # The swap file only helps: a disk too full for it is no reason to do without the kiosk.
    systemctl restart ha-kiosk-swap.service || log "swap file not in use (journalctl -u ha-kiosk-swap)"
    systemctl restart ha-kiosk-bridge.service ha-kiosk.service ha-kiosk-display.service ||
        no_kiosk "the kiosk's units did not start"
    # The opt-in services below: one that does not start is said, and the kiosk goes on without it.
    opt_in() { systemctl enable "$1" && systemctl restart "$1" || { log "$1 did not start (journalctl -u $1)"; return 1; }; }
    # Voice satellite / announcements: opt-in (mic + speaker), only with KIOSK_VOICE=1 in kiosk.env.
    # last assignment wins (kiosk.env = shared file + per-panel file), like systemd's EnvironmentFile.
    # What Home Assistant switched (ha-kiosk-mqtt.py writes it to overrides.env) comes after
    # kiosk.env and so wins, as it does for the services themselves (service_env in
    # ha-kiosk-common.py). Not for the locks below: those count from kiosk.env alone.
    OVERRIDES_ENV="${STATE:-/var/lib/ha-kiosk}/overrides.env"
    settings() { cat "$DEST/kiosk.env" 2>/dev/null || true; echo; cat "$OVERRIDES_ENV" 2>/dev/null || true; }
    envflag() { [ "$(settings | sed -n "s/^$1=//p" | tail -n 1 | tr -d '\"\047 ')" = 1 ]; }
    # ALLOW_MIC / ALLOW_CAMERA = 0|off|false|no lock the mic / camera (scripts/install.sh appends deny-wins lines last)
    # Anything else that is not a plain yes locks too, as in denied() in ha-kiosk-common.py.
    envdeny() { case "$(sed -n "s/^$1=//p" "$DEST/kiosk.env" | tail -n 1 | tr -d '\"\047 \r' | tr 'A-Z' 'a-z')" in ''|1|on|true|yes) return 1 ;; esac; return 0; }
    # Physical touch sliders: on when any SLIDER_TARGET_<n> has a value (last assignment wins).
    sliders_set() {
        for n in 1 2 3 4 5 6 7 8 9; do
            [ -n "$(settings | sed -n "s/^SLIDER_TARGET_$n=//p" | tail -n 1 | tr -d '\"\047 \r')" ] && return 0
        done
        return 1
    }
    if sliders_set; then
        if opt_in ha-kiosk-sliders.service; then log "touch sliders enabled (SLIDER_TARGET_<n>)"; fi
    else
        systemctl disable --now ha-kiosk-sliders.service 2>/dev/null || true
    fi
    if envflag KIOSK_VOICE && ! envdeny ALLOW_MIC; then
        if opt_in ha-kiosk-voice.service; then log "voice satellite enabled (KIOSK_VOICE=1)"; fi
    else
        if envflag KIOSK_VOICE; then log "voice satellite not started: microphone locked (ALLOW_MIC=0)"; fi
        systemctl disable --now ha-kiosk-voice.service 2>/dev/null || true
    fi
    # Intercom between panels: opt-in, KIOSK_INTERCOM=1 (receive); the mic also needs INTERCOM_MIC=1.
    if envflag KIOSK_INTERCOM; then
        if opt_in ha-kiosk-intercom.service; then
            log "intercom enabled (KIOSK_INTERCOM=1$(envflag INTERCOM_MIC && echo ', mic on' || echo ', receive only'))"
        fi
    else
        systemctl disable --now ha-kiosk-intercom.service 2>/dev/null || true
    fi
    # Voice/video capture API: opt-in, KIOSK_CAPTURE=1 (camera only with CAPTURE_VIDEO=1 as well).
    if envflag KIOSK_CAPTURE && { ! envdeny ALLOW_MIC || { envflag CAPTURE_VIDEO && ! envdeny ALLOW_CAMERA; }; }; then
        if opt_in ha-kiosk-capture.service; then
            log "capture enabled (KIOSK_CAPTURE=1$(envflag CAPTURE_VIDEO && echo ', video on' || echo ', audio only')$(envflag CAPTURE_LIVE_VIEW && echo ', live view on')$(envdeny ALLOW_MIC && echo ', mic locked')$(envdeny ALLOW_CAMERA && echo ', camera locked'))"
        fi
    else
        if envflag KIOSK_CAPTURE; then log "capture not started: microphone and camera locked or video off"; fi
        systemctl disable --now ha-kiosk-capture.service 2>/dev/null || true
    fi
    sleep 3
    systemctl is-active --quiet ha-kiosk.service || no_kiosk "ha-kiosk.service did not start (journalctl -u ha-kiosk)"
    log "kiosk running"
}

case "$ACTION" in
    uninstall) uninstall ;;
    install)
        install_files
        # Never "start || ...": the shell then goes on after a failed line inside start.
        if [ "$RESTART" = 1 ]; then start; else log "not restarted (--no-restart)"; fi ;;
esac
