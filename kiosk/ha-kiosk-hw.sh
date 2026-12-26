# Hardware probes shared by the kiosk's shell scripts. Not a program: ha-kiosk-display.sh and
# ha-kiosk-ui.sh source it from the folder they are installed in (/etc/ha-kiosk on a panel).
# Functions only: sourcing it runs nothing, reads nothing and sets nothing.

# touchscreen_device <input class dir> <fallback>: prints the touchscreen's /dev/input/eventN.
# That is the lowest-numbered event device (event0..31, in number order; a missing number is
# skipped) with absolute axes that is not the touch sliders: event0 on the i.MX6 panels, event1
# on the i350 (its event0 is the power key). With none found it prints the fallback, or nothing
# when that is empty. The input class dir is /sys/class/input on a panel.
# The services have the same lookup in Python: touch_device in ha-kiosk-common.py.
touchscreen_device() {
    n=0
    while [ "$n" -lt 32 ]; do
        d="$1/event$n/device"
        if [ -r "$d/capabilities/abs" ] && [ "$(cat "$d/name" 2>/dev/null)" != brilliant_captouch ] &&
           [ -n "$(tr -d '0 \n' < "$d/capabilities/abs" 2>/dev/null)" ]; then
            echo "/dev/input/event$n"; return
        fi
        n=$((n + 1))
    done
    [ -z "$2" ] || echo "$2"
}
