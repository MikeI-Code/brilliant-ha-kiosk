#!/bin/sh
# Start the kiosk UI with the Qt display backend of this panel's hardware.
#  i.MX6 panels: the Vivante backend (eglfs_viv), straight to /dev/fb0.
#  i350 panels (MediaTek, Mali GPU): no Vivante backend; Qt draws through DRM/KMS (eglfs_kms), as
#  Brilliant's own UI does there. The i350 has two DRM devices and only one drives the screen,
#  so Qt is pointed at the one with a connected display.
# KIOSK_MODE (kiosk.env): native = Qt Quick UI talking to HA's API (fast, default)
#                         web    = HA's web dashboard in QtWebEngine (slow on the i.MX6)
# qmlscene (not qml) sets AA_ShareOpenGLContexts, which QtWebEngine needs for GPU compositing.
PLUGINS=${QT_PLUGIN_DIR:-/usr/lib/plugins}
DRM=${DRM_CLASS_DIR:-/sys/class/drm}
GALCORE=${GALCORE_DEV:-/dev/galcore}
QMLSCENE=${QMLSCENE:-/usr/bin/qmlscene}
PYTHON=${KIOSK_PYTHON:-/data/switch-embedded/env/bin/python}
GST_PLUGINS=${GST_PLUGIN_DIR:-/usr/lib/gstreamer-1.0}

# eglfs_viv unless this panel clearly is not a Vivante one: no Vivante Qt backend, no Vivante GPU
# driver (/dev/galcore) and Qt's KMS backend installed. So a plugin folder that is not where this
# script looks still means eglfs_viv, never a backend an i.MX6 panel cannot start.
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

RUN=${XDG_RUNTIME_DIR:-/run/ha-kiosk}
decoder=imx     # which hardware H.264 decoder native/Doorbell.qml builds live video for
# A backend set from outside (a drop-in for ha-kiosk.service) wins over the detection.
export QT_QPA_EGLFS_INTEGRATION="${QT_QPA_EGLFS_INTEGRATION:-$(pick_backend)}"
if [ "$QT_QPA_EGLFS_INTEGRATION" = eglfs_kms ]; then
    card=$(kms_card)
    if [ -n "$card" ]; then
        printf '{ "device": "%s", "hwcursor": false }\n' "$card" > "$RUN/eglfs-kms.json"
        export QT_QPA_EGLFS_KMS_CONFIG="$RUN/eglfs-kms.json"
    fi
    decoder=v4l2
    # With two of the i350's own GStreamer plugins, live video loses memory and can freeze the screen.
    # The kiosk loads corrected copies instead, when there are any for this firmware. Its own registry,
    # so that GStreamer programs without the copies and the kiosk do not keep rewriting the shared one.
    gst=${STATE_DIRECTORY:-/var/lib/ha-kiosk}/gstreamer
    if "$PYTHON" -I "${0%/*}/ha-kiosk-gstreamer.py" "$GST_PLUGINS" "$gst/plugins"; then
        export GST_PLUGIN_PATH="$gst/plugins" GST_REGISTRY="$gst/registry.bin"
    fi
    echo "ui: eglfs_kms on ${card:-the default DRM device}"
fi
echo "$decoder" > "$RUN/video-decoder"

if [ "${KIOSK_MODE:-native}" = web ]; then exec "$QMLSCENE" /etc/ha-kiosk/kiosk.qml; fi
exec "$QMLSCENE" /etc/ha-kiosk/native/main.qml
