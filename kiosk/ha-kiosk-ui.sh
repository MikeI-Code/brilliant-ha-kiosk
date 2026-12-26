#!/bin/sh
# Start the kiosk UI with the Qt display backend of this panel's hardware.
#  i.MX6 panels: the Vivante backend (eglfs_viv), straight to /dev/fb0.
#  i350 panels (MediaTek, Mali GPU): no Vivante backend; Qt draws through DRM/KMS (eglfs_kms), as
#  Brilliant's own UI does there. The i350 has two DRM devices and only one drives the screen,
#  so Qt is pointed at the one with a connected display.
# It also notes which hardware H.264 decoder GStreamer has (the i.MX6 VPU or the i350's V4L2
# decoder) in the UI's runtime directory: the UI cannot ask GStreamer itself.
# KIOSK_MODE (kiosk.env): native = Qt Quick UI talking to HA's API (fast, default)
#                         web    = HA's web dashboard in QtWebEngine (slow on the i.MX6)
# qmlscene (not qml) sets AA_ShareOpenGLContexts, which QtWebEngine needs for GPU compositing.
PLUGINS=${QT_PLUGIN_DIR:-/usr/lib/plugins}
DRM=${DRM_CLASS_DIR:-/sys/class/drm}
INPUT=${INPUT_CLASS_DIR:-/sys/class/input}
GALCORE=${GALCORE_DEV:-/dev/galcore}
GST_INSPECT=${GST_INSPECT:-gst-inspect-1.0}
# The touchscreen probe shared with ha-kiosk-display.sh, installed next to this script.
case "$0" in */*) HW="${0%/*}/ha-kiosk-hw.sh" ;; *) HW=./ha-kiosk-hw.sh ;; esac
[ -r "$HW" ] || { echo "ui: $HW is missing, so the UI is not started: install the kiosk again" >&2; exit 1; }
. "$HW"

# eglfs_viv was the unit's fixed backend until the i350, so it stays the answer unless this panel
# clearly is not a Vivante one: no Vivante Qt backend, no Vivante GPU driver (/dev/galcore) and
# Qt's KMS backend installed. A plugin folder that is not where this script looks (so nothing is
# found) therefore still means eglfs_viv, never a backend an i.MX6 panel cannot start.
pick_backend() {
    egl="$PLUGINS/egldeviceintegrations"
    if [ -e "$egl/libqeglfs-viv-integration.so" ] || [ -e "$GALCORE" ] ||
       [ ! -e "$egl/libqeglfs-kms-integration.so" ]; then
        echo eglfs_viv
    else
        echo eglfs_kms
    fi
}

kms_card() {    # the /dev/dri/cardN that has a connected display, or nothing
    for status in "$DRM"/card*-*/status; do
        [ "$(cat "$status" 2>/dev/null)" = connected ] || continue
        connector=${status%/status}; connector=${connector##*/}
        echo "/dev/dri/${connector%%-*}"; return
    done
}

# As find_touch in ha-kiosk-display.sh and touch_device in ha-kiosk-common.py, but nothing when none is found.
touch_device() {
    touchscreen_device "$INPUT" ""
}

video_decoder() {    # the hardware H.264 decoder GStreamer has on this panel, for live camera video
    if ! "$GST_INSPECT" --exists imxvpudec_h264 >/dev/null 2>&1 &&
       "$GST_INSPECT" --exists v4l2h264dec >/dev/null 2>&1 &&
       "$GST_INSPECT" --exists v4l2convert >/dev/null 2>&1; then
        echo v4l2    # i350: the V4L2 decoder, and the converter that makes its tiled frames drawable
    else
        echo imx     # i.MX6: the VPU. Also the answer when GStreamer cannot be asked.
    fi
}

# A backend set from outside (a drop-in for ha-kiosk.service) wins over the detection.
export QT_QPA_EGLFS_INTEGRATION="${QT_QPA_EGLFS_INTEGRATION:-$(pick_backend)}"
if [ "$QT_QPA_EGLFS_INTEGRATION" = eglfs_kms ]; then
    card=$(kms_card)
    if [ -n "$card" ]; then
        conf="${XDG_RUNTIME_DIR:-/run/ha-kiosk}/eglfs-kms.json"
        printf '{ "device": "%s", "hwcursor": false }\n' "$card" > "$conf"
        export QT_QPA_EGLFS_KMS_CONFIG="$conf"
    fi
    # For Qt's evdev touch handler, only the screen is a pointer: the slider strips are a
    # multi-touch device too, and ha-kiosk-sliders reads them itself. Where Qt uses libinput
    # instead (the i350 on Brilliant OS v26.12.02.1 does) this setting is ignored; there Brilliant's
    # own udev rule (99-captouch-seat.rules) keeps the strips on another seat, out of Qt's reach.
    touch=${TOUCH_DEVICE:-$(touch_device)}
    [ -n "$touch" ] && export QT_QPA_EVDEV_TOUCHSCREEN_PARAMETERS="$touch"
    echo "ui: $QT_QPA_EGLFS_INTEGRATION on ${card:-the default DRM device}, touch ${touch:-auto}"
fi

# native/Doorbell.qml builds its live-video pipeline for the decoder named here.
video_decoder > "${XDG_RUNTIME_DIR:-/run/ha-kiosk}/video-decoder"

if [ "${HA_KIOSK_UI_DRY_RUN:-0}" = 1 ]; then env | grep '^QT_QPA_' | sort; exit 0; fi
if [ "${KIOSK_MODE:-native}" = web ]; then exec /usr/bin/qmlscene /etc/ha-kiosk/kiosk.qml; fi
exec /usr/bin/qmlscene /etc/ha-kiosk/native/main.qml
