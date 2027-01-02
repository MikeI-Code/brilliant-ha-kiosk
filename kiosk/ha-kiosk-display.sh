#!/bin/sh
# Backlight manager for the Brilliant HA kiosk.
#  Day:   full brightness while touched; after IDLE_DIM_SECS without a touch it shows the photo
#         screensaver (SCREENSAVER=1, at PHOTO_LEVEL) or dims to DIM_LEVEL (SCREENSAVER=0).
#  Night: screen fully off (SLEEP_START..SLEEP_END, or as a Home Assistant entity says: is_night);
#         a touch wakes it for NIGHT_WAKE_SECS.
# Writes the current state to /run/ha-kiosk-display/state so the kiosk can swallow the waking touch
# and show the screensaver. Settings come from /etc/ha-kiosk/kiosk.env.

# SIGUSR1 = wake the screen, like a touch (wake_screen in ha-kiosk-common.py: doorbell pop-up, Wake
# button). First thing here, because without the trap the signal would end this service.
WAKE=0
trap 'WAKE=1' USR1

[ -f /etc/ha-kiosk/kiosk.env ] && . /etc/ha-kiosk/kiosk.env
# Runtime overrides from Home Assistant (MQTT switches), written by ha-kiosk-bridge
[ -f /var/lib/ha-kiosk/overrides.env ] && . /var/lib/ha-kiosk/overrides.env
SLEEP_START=${SLEEP_START:-21:00}
SLEEP_END=${SLEEP_END:-06:30}
DAY_LEVEL=${DAY_LEVEL:-15}
DIM_LEVEL=${DIM_LEVEL:-4}
IDLE_DIM_SECS=${IDLE_DIM_SECS:-300}
NIGHT_WAKE_SECS=${NIGHT_WAKE_SECS:-180}
SCREENSAVER=${SCREENSAVER:-1}
PHOTO_LEVEL=${PHOTO_LEVEL:-12}
# Screensaver photos, in order of preference:
#   1. your own: /etc/ha-kiosk/photos (from .private/photos via install.sh) and
#      /var/lib/ha-kiosk/ha-photos (synced from Home Assistant's media library by the bridge)
#   2. otherwise the Brilliant app's photos, 3. otherwise Brilliant's stock art.
# Setting PHOTO_DIRS explicitly overrides all of this.
# SCREENSAVER_PHOTOS, which of them:
#   fallback (default) = these photos, and stock art when there are none; only_mine = never stock art;
#   mix = always both; only_stock = nothing but stock art.
# STOCK_ART is its old name, read where the new one is not set: fallback, mix, and off (= only_mine).
# The list is written whatever SCREENSAVER_BACKGROUND is: Screensaver.qml reads that, and shows a color
# instead where it says so.
# Only Brilliant's real art libraries are used (not the demo/retail albums), read in place from the
# firmware's preload folder; nothing is copied.
OWN_PHOTO_DIRS="/etc/ha-kiosk/photos /var/lib/ha-kiosk/ha-photos"
BRILLIANT_PHOTO_DIRS="/var/brilliant/object_store/disk_cache /var/brilliant/object_store/upload_queue"
STOCK_DIR=/etc/brilliant/content_preload/art_library
STOCK_LIBS="featured nature still_art animals"
if [ -z "$SCREENSAVER_PHOTOS" ]; then
    case "$STOCK_ART" in
        ''|fallback) SCREENSAVER_PHOTOS=fallback ;;
        mix) SCREENSAVER_PHOTOS=mix ;;
        off) SCREENSAVER_PHOTOS=only_mine ;;
        *) echo "display: STOCK_ART=$STOCK_ART is not fallback, mix, or off: using fallback"; SCREENSAVER_PHOTOS=fallback ;;
    esac
elif [ -n "$STOCK_ART" ]; then
    echo "display: STOCK_ART=$STOCK_ART is not used, because SCREENSAVER_PHOTOS is set"
fi
case "$SCREENSAVER_PHOTOS" in
    fallback|only_mine|mix|only_stock) ;;
    *) echo "display: SCREENSAVER_PHOTOS=$SCREENSAVER_PHOTOS is not fallback, only_mine, mix, or only_stock: using fallback"
       SCREENSAVER_PHOTOS=fallback ;;
esac
# CPU governor: full speed while someone is using the screen, frugal otherwise.
CPU_AWAKE_GOV=${CPU_AWAKE_GOV:-performance}
CPU_IDLE_GOV=${CPU_IDLE_GOV:-schedutil}
CPU_SLEEP_GOV=${CPU_SLEEP_GOV:-powersave}
# Wake when someone walks up (faceplate motion sensor): day (default), always, or off
MOTION_WAKE=${MOTION_WAKE:-day}
# MOTION_ENDS_SCREENSAVER=1: motion also ends the photo screensaver (off by default, see
# motion_wake_allowed). Motion in the first MOTION_SCREENSAVER_GRACE seconds of it is ignored.
MOTION_ENDS_SCREENSAVER=${MOTION_ENDS_SCREENSAVER:-0}
MOTION_SCREENSAVER_GRACE=${MOTION_SCREENSAVER_GRACE:-60}
# Smart dimming: scale DAY_LEVEL/PHOTO_LEVEL down to MIN_LEVEL as the room gets darker (estimated
# from the sun and ROOM_LIGHTS in HA, see ha-kiosk-ambient.py). Re-evaluated every AMBIENT_SECS.
SMART_DIM=${SMART_DIM:-1}
AMBIENT_SECS=${AMBIENT_SECS:-60}
export TZ=${TZ_LOCAL:-EST5EDT,M3.2.0,M11.1.0}

BL=/sys/class/backlight/backlight_lcd
# The touchscreen, found by its name (event0 is the power key on the i350). Same rules as
# touchscreen() in ha-kiosk-common.py.
find_touchscreen() {
    for n in /sys/class/input/event*/device/name; do
        case "$(tr 'A-Z' 'a-z' 2>/dev/null < "$n")" in
            *synaptics*|*touchscreen*) n=${n%/device/name}; echo "/dev/input/${n##*/}"; return ;;
        esac
    done 2>/dev/null
    echo /dev/input/event0
}
TOUCH=${TOUCH_DEVICE:-$(find_touchscreen)}
# One input event: 16 bytes on a 32-bit panel, 24 on a 64-bit one. The kernel refuses smaller reads.
case "$(uname -m)" in aarch64) EVENT_BYTES=24 ;; *) EVENT_BYTES=16 ;; esac
# Levels are 0-15 everywhere (the i.MX6 backlight's own range); the i350 backlight goes to 1023.
BL_MAX=$(cat "$BL/max_brightness" 2>/dev/null)
case "$BL_MAX" in ''|*[!0-9]*) BL_MAX=15 ;; esac
raw_level() {   # raw_level <0-15>: this panel's raw backlight value; any level above 0 stays lit
    # On a 0-15 backlight (the i.MX6) a level is the raw value: written exactly as before. So is
    # anything that is not a plain number (the kernel refuses it, as it always did).
    case "$BL_MAX:$1" in 15:*|*:|*:*[!0-9]*) echo "$1"; return ;; esac
    lv=${1#"${1%%[!0]*}"}; lv=${lv:-0}      # 08 is eight, not a bad octal number
    r=$(( (lv * BL_MAX + 7) / 15 ))
    if [ "$lv" -gt 0 ] && [ "$r" -lt 1 ]; then r=1; fi
    echo "$r"
}
STATE_DIR=/run/ha-kiosk-display
mkdir -p "$STATE_DIR"
# The UI keeps reading these, and Qt loses a little memory each time a file is not there.
# "true", because a failed redirection on ":" would end this script.
for f in "$STATE_DIR/page" /var/lib/ha-kiosk/overrides.env; do [ -e "$f" ] || true > "$f"; done 2>/dev/null

# Screensaver playlist (see the photo sources above). The Brilliant cache has no file extensions.
list_images() {   # list_images <dir>... : JPEG/PNG files, detected by content
    find "$@" -type f 2>/dev/null | while read -r f; do
        case "$(head -c 4 "$f" | od -An -tx1 | tr -d ' \n')" in
            ffd8ff*|89504e47) echo "$f" ;;
        esac
    done
}
list_stock() {    # Brilliant's preloaded art libraries, referenced in place
    for lib in $STOCK_LIBS; do
        find "$STOCK_DIR/$lib" -type f \( -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' \) 2>/dev/null
    done
}
build_photos() {
    out="$STATE_DIR/photos.txt"
    if [ "$SCREENSAVER_PHOTOS" = only_stock ]; then list_stock > "$out.tmp"; src="Brilliant stock art"
    elif [ -n "$PHOTO_DIRS" ]; then list_images $PHOTO_DIRS > "$out.tmp"; src="PHOTO_DIRS"
    else
        list_images $OWN_PHOTO_DIRS > "$out.tmp"; src="your photos"
        [ -s "$out.tmp" ] || { list_images $BRILLIANT_PHOTO_DIRS > "$out.tmp"; src="Brilliant app photos"; }
    fi
    case "$SCREENSAVER_PHOTOS" in
        only_mine|only_stock) ;;
        mix) list_stock >> "$out.tmp"; src="$src + Brilliant stock art" ;;
        *) [ -s "$out.tmp" ] || { list_stock > "$out.tmp"; src="Brilliant stock art"; } ;;
    esac
    mv "$out.tmp" "$out"
    echo "display: $(wc -l < "$out") screensaver photos ($src)"
}

set_gov() {
    for g in /sys/devices/system/cpu/cpufreq/policy*/scaling_governor; do echo "$1" > "$g" 2>/dev/null; done
}

# set_gpu <state>: the i.MX6's graphics speed, in 64ths. Brilliant's own app lowers it to 4 (33 MHz)
# while its screen is idle and raises it on use. The kiosk takes that app's place, often while it is
# idle: left at 4, a scroll on the kiosk is drawn at 7 frames a second (at 16 and up: 30-50). So it is
# full speed for the controls, and at least half for the screensaver and a dark screen: those go back
# to the speed the chip had without the kiosk, found at the start or set by somebody since, unless that
# is less than half. $STATE_DIR/gpu has the speed set here last, and that other one.
# An i350 has no such file and sets its graphics speed by itself. Where the chip gets too hot, the
# kernel's own protection still applies.
GPU_SCALE=/sys/bus/platform/drivers/galcore/gpu3DClockScale
set_gpu() {
    [ -w "$GPU_SCALE" ] || return 0
    gpu_now=$(tr -cd 0-9 < "$GPU_SCALE")
    gpu_ours=; gpu_least=
    [ -s "$STATE_DIR/gpu" ] && read -r gpu_ours gpu_least < "$STATE_DIR/gpu"
    case "$gpu_now" in ''|*[!0-9]*) return 0 ;; esac
    case "$gpu_ours:$gpu_least" in
        "$gpu_now":|"$gpu_now":*[!0-9]*) gpu_least=$gpu_now ;;      # a damaged record
        "$gpu_now":*) ;;
        *) gpu_least=$gpu_now ;;                                    # not set here
    esac
    case "$1" in awake) gpu=64 ;; *) gpu=32 ;; esac
    [ "$gpu" -ge "$gpu_least" ] || gpu=$gpu_least
    [ "$gpu" = "$gpu_now" ] || echo "$gpu" > "$GPU_SCALE" 2>/dev/null || :
    echo "$gpu $gpu_least" > "$STATE_DIR/gpu"
}

# Current smart-dim levels ("<awake> <photos>"), or the fixed ones.
levels() {
    if [ "$SMART_DIM" = 1 ] && [ -s "$STATE_DIR/levels" ]; then cat "$STATE_DIR/levels"
    else echo "$DAY_LEVEL $PHOTO_LEVEL"; fi
}

# ha-kiosk-ambient.py stays and prints a line every AMBIENT_SECS ("<awake> <screensaver> <ambient>
# <what it went by>"), and none while Home Assistant cannot be asked: the levels then stay as they
# are. Starting a new Python for each reading took about 3 % of a processor core on an i.MX6 panel,
# all day. Should it ever end, it is started again after AMBIENT_SECS.
ambient_loop() {
    while :; do
        python3 /etc/ha-kiosk/ha-kiosk-ambient.py --every "$AMBIENT_SECS" 2>/dev/null | {
            last=""
            while read -r awake saver why; do
                # Written only when it has changed: every write makes the bridge notify the UI and the
                # MQTT service.
                if [ "$awake $saver" != "$last" ] || [ ! -s "$STATE_DIR/levels" ]; then
                    echo "$awake $saver" > "$STATE_DIR/levels.tmp" && mv "$STATE_DIR/levels.tmp" "$STATE_DIR/levels"
                fi
                case "$(cat "$STATE_DIR/state" 2>/dev/null)" in
                    awake) lvl=$awake ;; photos) lvl=$saver ;; *) lvl="" ;;
                esac
                [ -n "$lvl" ] && [ "$(cat "$BL/brightness")" != "$(raw_level "$lvl")" ] && raw_level "$lvl" > "$BL/brightness"
                [ "$awake $saver" != "$last" ] && echo "display: smart dim -> awake $awake, screensaver $saver ($why)"
                last="$awake $saver"
            done
        }
        sleep "$AMBIENT_SECS"
    done
}

set_state() {  # set_state <awake|dim|photos|asleep>
    # Waking: set the awake CPU governor first. The steps below are slow at the idle speed, and they
    # delay the screen lighting after a touch or a movement.
    [ "$1" = awake ] && set_gov "$CPU_AWAKE_GOV"
    set_gpu "$1"
    case "$1" in
        awake)  lvl=$(levels | cut -d' ' -f1); gov=$CPU_AWAKE_GOV ;;
        photos) lvl=$(levels | cut -d' ' -f2); gov=$CPU_IDLE_GOV ;;
        dim)    lvl=$DIM_LEVEL;   gov=$CPU_IDLE_GOV ;;
        asleep) lvl=0;            gov=$CPU_SLEEP_GOV ;;
    esac
    set_gov "$gov"
    # State file first when going dark (so touches are swallowed), last when waking. There is no pause
    # before "awake": the tap that woke the screen was the UI's while the state still said dark, so it
    # presses nothing. A pause only made the lit screen ignore touches for a second, and a screen
    # that movement woke has no such tap at all.
    [ "$1" != awake ] && echo "$1" > "$STATE_DIR/state"
    if [ "$lvl" -eq 0 ]; then
        echo 0 > "$BL/brightness"; echo 4 > "$BL/bl_power"
    else
        echo 0 > /sys/class/graphics/fb0/blank 2>/dev/null   # undo any blanking (Brilliant's own screen-off)
        echo 0 > "$BL/bl_power"; raw_level "$lvl" > "$BL/brightness"
    fi
    [ "$1" = awake ] && echo awake > "$STATE_DIR/state"
    echo "display: $1 (level $lvl, cpu $gov)"
}

# The answer of NIGHT_ENTITY, "<epoch seconds> <on|off> <entity>", from ha-kiosk-bridge (Night there). It
# counts for NIGHT_STALE seconds; then, and without one, the clock decides. read_night starts no
# process: the idle loop calls it every 2 s, and the bridge ends that wait when the answer is new.
NIGHT_STALE=600
read_night() {
    night_at=; night_word=
    [ -r "$SHADOW/night" ] && read -r night_at night_word night_rest < "$SHADOW/night"
}
night_entity() {   # true when the answer counts; it is in $night_word
    read_night
    case "$night_word" in on|off) ;; *) return 1 ;; esac
    case "$night_at" in 0*|*[!0-9]*|???????????*) return 1 ;; esac
    night_age=$(( $(date +%s) - night_at ))
    [ "$night_age" -ge 0 ] && [ "$night_age" -le "$NIGHT_STALE" ]
}

is_night() {
    [ "${NIGHT_MODE:-1}" = 1 ] || return 1
    if night_entity; then [ "$night_word" = on ]; return; fi
    now=$(date +%H%M); s=$(echo "$SLEEP_START" | tr -d :); e=$(echo "$SLEEP_END" | tr -d :)
    if [ "$s" -gt "$e" ]; then [ "$now" -ge "$s" ] || [ "$now" -lt "$e" ]
    else [ "$now" -ge "$s" ] && [ "$now" -lt "$e" ]; fi
}

# Returns 0 if the touchscreen produced an event within $1 seconds. A wake request that is already
# there skips the wait (not 0; see wake_requested); one that comes during it counts when it ends.
# $2 names the wait to others in KIOSK_WAIT. "idle" is the wait of a dark or idle screen: whoever knows
# that a movement has begun or the night's entity has changed, or has asked for a wake, ends that wait
# at once (nudge_display in ha-kiosk-common.py), so the screen need not wait until the two seconds are over.
# Never put the reader in the background and "wait" for it: the bash on the panels leaves a signal that
# interrupts "wait" blocked, so only the first wake request would ever arrive. Other builds of the same
# version (5.1.16) do not, so this only shows on a panel.
# This read is also the main loop's only pause, so a touchscreen that cannot be read (missing at boot,
# a wrong TOUCH_DEVICE) must not end it early: the time is slept, and the device looked for again on
# the way.
touch_said=
touched_within() {
    tw_left=$1
    while [ "$WAKE" = 0 ]; do
        KIOSK_WAIT=$2 timeout "$tw_left" head -c "$EVENT_BYTES" "$TOUCH" >/dev/null 2>&1
        case $? in
            0) touch_said=; return 0 ;;
            124|137|143) touch_said=; return 1 ;;      # the time is up (coreutils, busybox)
        esac
        [ -n "$touch_said" ] || echo "display: cannot read the touchscreen ($TOUCH): looking for it again"
        touch_said=1
        tw_nap=$tw_left; [ "$tw_nap" -le 10 ] || tw_nap=10
        sleep "$tw_nap"
        TOUCH=${TOUCH_DEVICE:-$(find_touchscreen)}
        tw_left=$((tw_left - tw_nap)); [ "$tw_left" -gt 0 ] || return 1
    done
    return 1
}

# True once after a wake request. One that came while the screen was changing state is kept until here.
wake_requested() { [ "$WAKE" = 1 ] && WAKE=0; }

# Returns once the screen has gone unused for $1 seconds. After a touch it rests for TOUCH_REST seconds
# before it waits for the next one. A finger on the screen sends about a hundred events a second, and
# each wait is two new processes (timeout and head): restarting the wait after every event started 10 to 20
# processes a second, just while the screen has the most to draw.
TOUCH_REST=1
stay_while_used() {
    while touched_within "$1" || wake_requested; do sleep "$TOUCH_REST"; done
}

idle_state() {
    if is_night; then echo asleep
    elif [ "$SCREENSAVER" = 1 ]; then echo photos
    else echo dim; fi
}

# Motion wake. ha-kiosk-mqtt reads the faceplate's motion detector (movement_detected) from the
# bus and bumps $SHADOW/motion (epoch ms) whenever it sees someone (issue #16). We wake when that
# value changes. As a fallback we also watch Brilliant's own screen-on signal (redirected into the
# dummy $SHADOW files by message_bus-ha-kiosk.conf): an off->on there also means someone walked up.
SHADOW=/run/ha-kiosk-shadow
motion_signal() { cat "$SHADOW/motion" 2>/dev/null || echo 0; }
brilliant_screen_on() {
    [ "$(cat "$SHADOW/blank" 2>/dev/null)" != 1 ] && [ "$(cat "$SHADOW/brightness" 2>/dev/null || echo 0)" -gt 0 ] &&
        [ "$(cat "$SHADOW/bl_power" 2>/dev/null || echo 0)" = 0 ]
}
# Motion only wakes a dark or dimmed screen. The photo screensaver is itself the idle display, and
# Brilliant's screen motion detection fires every few seconds near a lit panel, so letting motion
# end the screensaver meant it never showed (v1.7.1). A touch still ends it.
# MOTION_ENDS_SCREENSAVER=1 lets motion end it too, but only after MOTION_SCREENSAVER_GRACE seconds,
# so the motion of whoever just walked away cannot end it at once (#28).
PHOTOS_SINCE=0
motion_wake_allowed() {  # motion_wake_allowed <idle state>
    if [ "$1" = photos ]; then
        [ "$MOTION_ENDS_SCREENSAVER" = 1 ] || return 1
        [ $(( $(date +%s) - PHOTOS_SINCE )) -ge "$MOTION_SCREENSAVER_GRACE" ] || return 1
    fi
    case "$MOTION_WAKE" in always) return 0 ;; off|0) return 1 ;; *) ! is_night ;; esac
}

trap '[ -n "$AMB_PID" ] && kill "$AMB_PID" 2>/dev/null; set_state awake; set_gov schedutil; exit 0' INT TERM
build_photos
AMB_PID=""
if [ "$SMART_DIM" = 1 ]; then ambient_loop & AMB_PID=$!; fi

while true; do
    set_state awake
    if is_night; then hold=$NIGHT_WAKE_SECS; else hold=$IDLE_DIM_SECS; fi
    stay_while_used "$hold"
    read_night; night_was=$night_word
    cur=$(idle_state)
    [ "$cur" = photos ] && build_photos             # pick up newly synced photos
    set_state "$cur"
    PHOTOS_SINCE=$(date +%s)
    # Idle: wake on touch or (if allowed) motion; re-check the schedule every ~30 s, and at once when
    # the night's entity says something new.
    was_on=0; brilliant_screen_on && was_on=1
    motion_at=$(motion_signal); n=0
    while ! touched_within 2 idle && ! wake_requested; do
        now_on=0; brilliant_screen_on && now_on=1
        now_motion=$(motion_signal)
        if motion_wake_allowed "$cur" && { [ "$now_motion" != "$motion_at" ] ||
                { [ "$cur" != photos ] && [ $was_on = 0 ] && [ $now_on = 1 ]; }; }; then
            echo "display: motion"; break
        fi
        motion_at=$now_motion; was_on=$now_on
        read_night; [ "$night_word" = "$night_was" ] || n=15
        night_was=$night_word
        n=$((n + 1)); [ $n -lt 15 ] && continue; n=0
        nxt=$(idle_state)
        [ "$nxt" != "$cur" ] && { cur=$nxt; set_state "$cur"; PHOTOS_SINCE=$(date +%s); }
    done
done
