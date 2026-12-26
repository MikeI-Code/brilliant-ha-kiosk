#!/bin/sh
# Backlight manager for the Brilliant HA kiosk.
#  Day:   full brightness while touched; after IDLE_DIM_SECS without a touch it shows the photo
#         screensaver (SCREENSAVER=1, at PHOTO_LEVEL) or dims to DIM_LEVEL (SCREENSAVER=0).
#  Night: screen fully off (SLEEP_START..SLEEP_END); a touch wakes it for NIGHT_WAKE_SECS.
#         NIGHT_SOURCE=entity takes the night from a Home Assistant entity instead (is_night).
#  IDLE_BRIGHTNESS and MOTION_SHOWS (below) can keep the idle screen off or dimmed until
#         someone walks up, and have motion show the screensaver before, or instead of, the UI.
# Writes the current state to /run/ha-kiosk-display/state so the kiosk can swallow the waking touch
# and show the screensaver. Settings come from /etc/ha-kiosk/kiosk.env.

# The touchscreen probe shared with ha-kiosk-ui.sh, installed next to this script.
case "$0" in */*) HW="${0%/*}/ha-kiosk-hw.sh" ;; *) HW=./ha-kiosk-hw.sh ;; esac
[ -r "$HW" ] || { echo "display: $HW is missing, so the display is not managed: install the kiosk again" >&2; exit 1; }
. "$HW"

[ -f /etc/ha-kiosk/kiosk.env ] && . /etc/ha-kiosk/kiosk.env
# Runtime overrides from Home Assistant (MQTT switches), written by ha-kiosk-bridge
[ -f /var/lib/ha-kiosk/overrides.env ] && . /var/lib/ha-kiosk/overrides.env
SLEEP_START=${SLEEP_START:-21:00}
SLEEP_END=${SLEEP_END:-06:30}
# The two as the numbers is_night compares (21:00 is 2100), worked out once: they change only
# with a restart of this service, kiosk.env and overrides.env being read at its start alone.
hhmm() { hm=$1; while :; do case "$hm" in *:*) hm=${hm%%:*}${hm#*:} ;; *) return 0 ;; esac; done; }
hhmm "$SLEEP_START"; SLEEP_FROM=$hm
hhmm "$SLEEP_END"; SLEEP_TO=$hm
DAY_LEVEL=${DAY_LEVEL:-15}
DIM_LEVEL=${DIM_LEVEL:-4}
IDLE_DIM_SECS=${IDLE_DIM_SECS:-300}
NIGHT_WAKE_SECS=${NIGHT_WAKE_SECS:-180}
# NIGHT_SOURCE: what says that it is night. clock (default) = SLEEP_START..SLEEP_END;
# entity = the Home Assistant entity NIGHT_ENTITY: night while its state is "on", day while it
# is "off" (a switch such as Adaptive Lighting's sleep mode, an input_boolean, a schedule).
# ha-kiosk-bridge asks Home Assistant for it every 15 s and writes what it said to
# $SHADOW/night; while that is missing, older than NIGHT_ENTITY_STALE seconds or anything but
# on or off (unavailable, unknown), the clock decides as with NIGHT_SOURCE=clock (night_entity).
NIGHT_SOURCE=${NIGHT_SOURCE:-clock}
NIGHT_ENTITY=${NIGHT_ENTITY:-}
NIGHT_ENTITY_STALE=120
# NIGHT_TINT=1: the native UI shifts its colours to red while it is night (main.qml). It cannot
# tell the night by itself, so night_loop keeps $STATE_DIR/night for it. 0 (default): no such file.
NIGHT_TINT=${NIGHT_TINT:-0}
SCREENSAVER=${SCREENSAVER:-1}
PHOTO_LEVEL=${PHOTO_LEVEL:-12}
# Screensaver photos, in order of preference:
#   1. your own: /etc/ha-kiosk/photos (from .private/photos via install.sh) and
#      /var/lib/ha-kiosk/ha-photos (synced from Home Assistant's media library by the bridge)
#   2. otherwise the Brilliant app's photos, 3. otherwise Brilliant's stock art.
# Setting PHOTO_DIRS explicitly overrides all of this.
# STOCK_ART: fallback (default) = stock art only when there are no photos; mix = always add it;
# off = never, your own photos alone; only = nothing else; color = no photos at all, neither yours nor
# these: the clock and weather on the color or gradient of SCREENSAVER_COLOR (Screensaver.qml draws it). Only Brilliant's real art libraries are used (not the demo/retail albums), read in
# place from the firmware's preload folder; nothing is copied.
OWN_PHOTO_DIRS="/etc/ha-kiosk/photos /var/lib/ha-kiosk/ha-photos"
BRILLIANT_PHOTO_DIRS="/var/brilliant/object_store/disk_cache /var/brilliant/object_store/upload_queue"
STOCK_DIR=/etc/brilliant/content_preload/art_library
STOCK_LIBS="featured nature still_art animals"
STOCK_ART=${STOCK_ART:-fallback}
# CPU governor: full speed while someone is using the screen, frugal otherwise.
CPU_AWAKE_GOV=${CPU_AWAKE_GOV:-performance}
CPU_IDLE_GOV=${CPU_IDLE_GOV:-schedutil}
CPU_SLEEP_GOV=${CPU_SLEEP_GOV:-powersave}
# Wake when someone walks up (faceplate motion sensor): day (default), always, or off
MOTION_WAKE=${MOTION_WAKE:-day}
# MOTION_ENDS_SCREENSAVER=1: motion also ends the photo screensaver (off by default, see
# motion_wake_allowed).
MOTION_ENDS_SCREENSAVER=${MOTION_ENDS_SCREENSAVER:-0}
MOTION_SCREENSAVER_GRACE=${MOTION_SCREENSAVER_GRACE:-60}
# IDLE_BRIGHTNESS: how bright the idle screen (the screensaver, or the dimmed screen with
# SCREENSAVER=0) is while nobody is around, outside the night hours, in percent of its usual
# brightness. 100 (default) = lit as always, 0 = off until someone walks up or touches it,
# 1-99 = dimmed until then (to the nearest of the 15 levels, never quite off).
# MOTION_SHOWS: what motion brings up, when MOTION_WAKE lets it. kiosk (default) = the kiosk UI;
# screensaver = the screensaver at its usual brightness (at night no brighter than DIM_LEVEL),
# and only a touch opens the UI; screensaver_then_kiosk = the same, then the UI for whoever
# comes up to the panel (motion_continues: MOTION_STAY_SCORE and MOTION_STRONG_SECS, or
# MOTION_STAY_SECS and MOTION_HOLD_SECS where the faceplate records no motion score).
# A screensaver that motion lit goes back to the idle screen MOTION_CLEAR_SECS after the last
# movement. The kiosk UI, whatever opened it, stays for IDLE_DIM_SECS (NIGHT_WAKE_SECS at night);
# where movement may open it, that time starts again with every movement (movement_is_use).
whole() {  # whole <value> <default>: a plain whole number (08 is eight), else the default
    case "$1" in ''|*[!0-9]*|??????*) echo "$2"; return ;; esac
    wn=${1#"${1%%[!0]*}"}; echo "${wn:-0}"
}
IDLE_BRIGHTNESS=$(whole "$IDLE_BRIGHTNESS" 100)
[ "$IDLE_BRIGHTNESS" -gt 100 ] && IDLE_BRIGHTNESS=100
MOTION_SHOWS=${MOTION_SHOWS:-kiosk}
MOTION_STAY_SCORE=$(whole "$MOTION_STAY_SCORE" 60)    # 15-100: at rest the score is 0-12
[ "$MOTION_STAY_SCORE" -lt 15 ] && MOTION_STAY_SCORE=15
[ "$MOTION_STAY_SCORE" -gt 100 ] && MOTION_STAY_SCORE=100
# Home Assistant's "Kiosk motion strength" writes it to overrides.env without restarting this
# service (a restart shows the kiosk UI for IDLE_DIM_SECS first, so a new value could not be
# tried by walking up for minutes). So the value there is read again each time it is needed;
# with none there, the one this service started with stands.
# stay_score sets $stay to it. The file is read by the shell itself, a line at a time, so a
# look costs no process: the last line that is MOTION_STAY_SCORE=<1-5 digits>, quoted or not
# (as sed's ^MOTION_STAY_SCORE="\{0,1\}\([0-9]\{1,5\}\)"\{0,1\}$ picked it), counts.
OVERRIDES=/var/lib/ha-kiosk/overrides.env
stay_score() {
    stay=$MOTION_STAY_SCORE
    { while IFS= read -r so || [ -n "$so" ]; do
        case "$so" in MOTION_STAY_SCORE=*) ;; *) continue ;; esac
        so=${so#MOTION_STAY_SCORE=}; so=${so#\"}; so=${so%\"}
        case "$so" in ''|*[!0-9]*|??????*) continue ;; esac
        so=${so#"${so%%[!0]*}"}; stay=${so:-0}            # 08 is eight
    done < "$OVERRIDES"; } 2>/dev/null
    [ "$stay" -lt 15 ] && stay=15
    [ "$stay" -gt 100 ] && stay=100
    return 0
}
MOTION_STRONG_SECS=$(whole "$MOTION_STRONG_SECS" 1)
[ "$MOTION_STRONG_SECS" -gt 30 ] && MOTION_STRONG_SECS=30    # what the presence signal carries
# Only where the faceplate records no motion score: the seconds of unbroken movement, counted
# beyond the sensor's own hold (how long it reports one movement by itself). MOTION_STRONG_SECS
# there too, and 1 at least, unless MOTION_STAY_SECS says otherwise.
stay_secs=$MOTION_STRONG_SECS; [ "$stay_secs" -lt 1 ] && stay_secs=1
MOTION_STAY_SECS=$(whole "$MOTION_STAY_SECS" "$stay_secs")
MOTION_HOLD_SECS=$(whole "$MOTION_HOLD_SECS" 12)
MOTION_CLEAR_SECS=$(whole "$MOTION_CLEAR_SECS" 60)
[ "$MOTION_CLEAR_SECS" -lt 10 ] && MOTION_CLEAR_SECS=10   # the least a screen that motion lit stays lit
# SAVER: what motion shows first (the screensaver, or the dimmed screen with SCREENSAVER=0);
# empty when motion goes straight to the kiosk UI. STAGED: one of the two settings is in use.
SAVER=""
case "$MOTION_SHOWS" in
    screensaver|screensaver_then_kiosk) if [ "$SCREENSAVER" = 1 ]; then SAVER=photos; else SAVER=dim; fi ;;
esac
# CONTROLS_STAY: what keeps the kiosk UI up. movement (default) = a touch or movement, where
# movement may open it (movement_is_use); timer = a touch only. With timer it can close in front
# of someone who is moving, so movement in the first MOTION_SCREENSAVER_GRACE seconds after that
# opens nothing (just_closed). Where movement never opens the kiosk UI there is nothing to choose.
CONTROLS_STAY=${CONTROLS_STAY:-movement}
[ "$MOTION_SHOWS" = screensaver ] && CONTROLS_STAY=movement
MOTION_SCREENSAVER_GRACE=$(whole "$MOTION_SCREENSAVER_GRACE" 60)
STAGED=$SAVER; [ "$IDLE_BRIGHTNESS" != 100 ] && STAGED=1
# Smart dimming: scale DAY_LEVEL/PHOTO_LEVEL down to MIN_LEVEL as the room gets darker (estimated
# from the sun and ROOM_LIGHTS in HA, see ha-kiosk-ambient.py). Re-evaluated every AMBIENT_SECS.
SMART_DIM=${SMART_DIM:-1}
AMBIENT_SECS=${AMBIENT_SECS:-60}
export TZ=${TZ_LOCAL:-EST5EDT,M3.2.0,M11.1.0}

BL=/sys/class/backlight/backlight_lcd
# The touchscreen: the lowest-numbered input device with absolute axes that is not the slider
# strips. event0 on the i.MX6 panels, event1 on the i350 (its event0 is the power key).
# As touch_device in ha-kiosk-ui.sh and in ha-kiosk-common.py; without one, the i.MX6's event0.
find_touch() {
    touchscreen_device /sys/class/input /dev/input/event0
}
TOUCH=${TOUCH_DEVICE:-$(find_touch)}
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
# read_file <file> <default>: sets $got to what is in the file, as $(cat file) gave it (without
# the line ends at its end), or to the default when it cannot be opened. The shell reads it
# itself: the small files the idle loop looks at every pass cost no process this way. (`read`
# fails on a last line without a line end, and has read it all the same.)
read_file() {
    got=$2; rf_nl='
'
    { { got=""
        while IFS= read -r rf; do got=$got$rf$rf_nl; done
        got=$got$rf
        while :; do case "$got" in *"$rf_nl") got=${got%"$rf_nl"} ;; *) break ;; esac; done
    } < "$1"; } 2>/dev/null
    return 0
}
# The time (epoch seconds) of the idle loop's pass under way, or empty: then whoever needs the
# time asks for it. Set by saver_stage alone, which takes the time once for all that the pass
# looks at; the idle loop empties it with every pass and when it ends.
PASS_T=""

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
    if [ -n "$PHOTO_DIRS" ]; then list_images $PHOTO_DIRS > "$out.tmp"; src="PHOTO_DIRS"
    else
        list_images $OWN_PHOTO_DIRS > "$out.tmp"; src="your photos"
        [ -s "$out.tmp" ] || { list_images $BRILLIANT_PHOTO_DIRS > "$out.tmp"; src="Brilliant app photos"; }
    fi
    case "$STOCK_ART" in
        off) ;;
        color) : > "$out.tmp"; src="a color instead" ;;
        mix) list_stock >> "$out.tmp"; src="$src + Brilliant stock art" ;;
        only) list_stock > "$out.tmp"; src="Brilliant stock art" ;;
        *) [ -s "$out.tmp" ] || { list_stock > "$out.tmp"; src="Brilliant stock art"; } ;;
    esac
    mv "$out.tmp" "$out"
    echo "display: $(wc -l < "$out") screensaver photos ($src)"
}

set_gov() {
    for g in /sys/devices/system/cpu/cpufreq/policy*/scaling_governor; do echo "$1" > "$g" 2>/dev/null; done
}

# set_gpu <1-64>: the i.MX6's graphics speed, in 64ths. Brilliant's own app lowers it to 4 (33 MHz)
# while its screen is idle and raises it on use. The kiosk takes that app's place, often while it is
# idle: left at 4, a scroll on the kiosk is drawn at 7 frames a second (at 16 and up: 30-50). An
# i350 has no such file and sets its graphics speed by itself. Where the chip gets too hot, the
# kernel's own protection still applies.
GPU_SCALE=/sys/bus/platform/drivers/galcore/gpu3DClockScale
set_gpu() { [ ! -w "$GPU_SCALE" ] || echo "$1" > "$GPU_SCALE" 2>/dev/null || :; }

# Current smart-dim levels ("<awake> <photos>"), or the fixed ones.
levels() {
    if [ "$SMART_DIM" = 1 ] && [ -s "$STATE_DIR/levels" ]; then cat "$STATE_DIR/levels"
    else echo "$DAY_LEVEL $PHOTO_LEVEL"; fi
}

# idle_level <photos|dim> <its usual level>: the level it is shown at with IDLE_BRIGHTNESS or
# MOTION_SHOWS in use. While nobody is seen ($STATE_DIR/dimmed, see set_state): IDLE_BRIGHTNESS
# percent of the usual level, to the nearest level but never off. At night, when only motion can
# have lit the screensaver: no brighter than DIM_LEVEL.
idle_level() {
    case "$2" in ''|*[!0-9]*) echo "$2"; return ;; esac
    lv=${2#"${2%%[!0]*}"}; lv=${lv:-0}
    if [ -e "$STATE_DIR/dimmed" ] && [ "$lv" -gt 0 ]; then
        lv=$(( (lv * IDLE_BRIGHTNESS + 50) / 100 ))
        if [ "$lv" -lt 1 ]; then lv=1; fi
    fi
    if [ "$1" = photos ] && [ -n "$SAVER" ] && [ "$lv" -gt "$DIM_LEVEL" ] 2>/dev/null && is_night; then
        lv=$DIM_LEVEL; [ "$lv" -ge 1 ] 2>/dev/null || lv=1
    fi
    echo "$lv"
}

ambient_loop() {
    last=""
    while :; do
        if out=$(python3 /etc/ha-kiosk/ha-kiosk-ambient.py 2>/dev/null); then
            set -- $out
            echo "$1 $2" > "$STATE_DIR/levels.tmp" && mv "$STATE_DIR/levels.tmp" "$STATE_DIR/levels"
            case "$(cat "$STATE_DIR/state" 2>/dev/null)" in
                awake) lvl=$1 ;; photos) lvl=$2; [ -n "$STAGED" ] && lvl=$(idle_level photos "$lvl") ;; *) lvl="" ;;
            esac
            [ -n "$lvl" ] && [ "$(cat "$BL/brightness")" != "$(raw_level "$lvl")" ] && raw_level "$lvl" > "$BL/brightness"
            [ "$1 $2" != "$last" ] && echo "display: smart dim -> awake $1, screensaver $2 ($3 $4 $5)"
            last="$1 $2"
        fi
        sleep "$AMBIENT_SECS"
    done
}

set_state() {  # set_state <awake|dim|photos|dimmed|asleep>
    # dimmed: the idle screen (photos, or dim with SCREENSAVER=0) at IDLE_BRIGHTNESS percent. To
    # the UI and to smart dimming it is that state, with a mark that keeps it low (idle_level).
    shown=$1
    if [ "$1" = dimmed ]; then
        shown=photos; [ "$SCREENSAVER" = 1 ] || shown=dim
        : > "$STATE_DIR/dimmed"
    else rm -f "$STATE_DIR/dimmed"; fi
    case "$shown" in
        awake)  lvl=$(levels | cut -d' ' -f1); gov=$CPU_AWAKE_GOV ;;
        photos) lvl=$(levels | cut -d' ' -f2); gov=$CPU_IDLE_GOV ;;
        dim)    lvl=$DIM_LEVEL;   gov=$CPU_IDLE_GOV ;;
        asleep) lvl=0;            gov=$CPU_SLEEP_GOV ;;
    esac
    [ -n "$STAGED" ] && case "$shown" in photos|dim) lvl=$(idle_level "$shown" "$lvl") ;; esac
    set_gov "$gov"
    if [ "$shown" = asleep ]; then set_gpu 4; else set_gpu 32; fi
    # State file first when going dark (so touches are swallowed), last when waking.
    [ "$1" != awake ] && echo "$shown" > "$STATE_DIR/state"
    if [ "$lvl" -eq 0 ]; then
        echo 0 > "$BL/brightness"; echo 4 > "$BL/bl_power"
    else
        echo 0 > /sys/class/graphics/fb0/blank 2>/dev/null   # undo any blanking (Brilliant's own screen-off)
        echo 0 > "$BL/bl_power"; raw_level "$lvl" > "$BL/brightness"
    fi
    # The second swallows the tap that woke the screen. Movement that opens the kiosk UI over a
    # screensaver that is already lit ($LIT) brings no such tap, so there it opens at once.
    [ "$1" = awake ] && { [ -n "$LIT" ] || sleep 1; echo awake > "$STATE_DIR/state"; }
    echo "display: $1 (level $lvl, cpu $gov)"
}

# night_entity: "on" or "off" as Home Assistant last reported NIGHT_ENTITY, from the bridge's
# "<epoch seconds> <on|off|unknown> <entity>" (watch_night in ha-kiosk-bridge.py). Nothing, and
# a failure, when that line is missing, damaged, about another entity, older than
# NIGHT_ENTITY_STALE seconds or from the future (the clock was set back), or says "unknown".
# The word is left in $night_word, not printed: is_night then takes it without a subshell.
night_entity() {
    read_file "$SHADOW/night" ""; set -- $got
    [ $# -eq 3 ] && [ "$3" = "$NIGHT_ENTITY" ] || return 1
    case "$1" in ''|*[!0-9]*|0*|???????????*) return 1 ;; esac    # $(( )) on 08 would end the shell
    ne_age=$(( ${PASS_T:-$(date +%s)} - $1 ))
    [ "$ne_age" -ge 0 ] && [ "$ne_age" -le "$NIGHT_ENTITY_STALE" ] || return 1
    case "$2" in on|off) night_word=$2 ;; *) return 1 ;; esac
}

is_night() {
    [ "${NIGHT_MODE:-1}" = 1 ] || return 1
    # NIGHT_SOURCE=entity: Home Assistant's word while there is a fresh one, else the clock below.
    if [ "$NIGHT_SOURCE" = entity ] && night_entity; then
        case "$night_word" in on) return 0 ;; off) return 1 ;; esac
    fi
    now=$(date +%H%M); s=$SLEEP_FROM; e=$SLEEP_TO
    if [ "$s" -gt "$e" ]; then [ "$now" -ge "$s" ] || [ "$now" -lt "$e" ]
    else [ "$now" -ge "$s" ] && [ "$now" -lt "$e" ]; fi
}

# NIGHT_TINT=1: "1" in $STATE_DIR/night while it is night, else "0", for the native UI's red
# tint. Looked at every 15 s (the main loop waits for a touch for minutes at a time) and
# replaced whole when it changes.
night_loop() {
    was=""
    while :; do
        if is_night; then nn=1; else nn=0; fi
        if [ "$nn" != "$was" ]; then
            echo "$nn" > "$STATE_DIR/night.tmp" && mv "$STATE_DIR/night.tmp" "$STATE_DIR/night"
            was=$nn
        fi
        sleep 15
    done
}

# Returns 0 if the touchscreen produced an event within $1 seconds. One read of up to 96 bytes:
# the kernel hands out whole events only (16 bytes each on the 32-bit i.MX6, 24 on the 64-bit
# i350) and refuses a read shorter than one event, so asking for 16 never sees a touch on the i350.
# This read is also the main loop's only pause, so a touchscreen that cannot be read (missing at
# boot, a wrong TOUCH_DEVICE) must not end it early: the time is slept, and the device looked for
# again on the way. A wait of less than a second ("0.5") is one read, or slept where there is none.
touch_said=
touched_within() {
    tw_left=$1
    while :; do
        timeout "$tw_left" dd if="$TOUCH" of=/dev/null bs=96 count=1 2>/dev/null
        case $? in
            0) touch_said=; return 0 ;;
            124|137|143) touch_said=; return 1 ;;       # the time is up (coreutils, busybox)
        esac
        [ -n "$touch_said" ] || echo "display: cannot read the touchscreen ($TOUCH): looking for it again"
        touch_said=1
        case "$tw_left" in 0.*) sleep "$tw_left"; return 1 ;; esac    # $(( )) knows no fractions
        tw_nap=$tw_left; [ "$tw_nap" -le 10 ] || tw_nap=10
        sleep "$tw_nap"
        TOUCH=${TOUCH_DEVICE:-$(find_touch)}
        tw_left=$((tw_left - tw_nap)); [ "$tw_left" -gt 0 ] || return 1
    done
}

idle_state() {
    if is_night || [ "$IDLE_BRIGHTNESS" = 0 ]; then echo asleep
    elif [ "${IDLE_BRIGHTNESS:-100}" != 100 ]; then echo dimmed
    elif [ "$SCREENSAVER" = 1 ]; then echo photos
    else echo dim; fi
}

# Motion wake. ha-kiosk-mqtt reads the faceplate's motion detector (movement_detected) from the
# bus and bumps $SHADOW/motion (epoch ms) whenever it sees someone (issue #16). We wake when that
# value changes. As a fallback we also watch Brilliant's own screen-on signal (redirected into the
# dummy $SHADOW files by message_bus-ha-kiosk.conf): an off->on there also means someone walked up.
# motion_signal, presence_signal and wake_signal leave what they read in $got (read_file).
SHADOW=/run/ha-kiosk-shadow
motion_signal() { read_file "$SHADOW/motion" 0; }
# The motion file only marks the start of a movement. While the faceplate goes on reporting it,
# the bridge also rewrites $SHADOW/presence with every reading (one a second):
# "<stamp> <seconds it has reported movement without a break> <motion scores, newest first>",
# the scores being "-" where the faceplate records none. While that keeps changing, someone is
# moving. Read with MOTION_SHOWS in use, and while the kiosk UI is up.
presence_signal() { read_file "$SHADOW/presence" 0; }
# Wake requests from the other services (the Wake button, a doorbell pop-up): they change this
# file. Unlike motion it always wakes. It is what wakes an i350: the empty touch event those
# services also send never gets here. Linux passes a sync event on only together with other
# events (input_handle_event), so the same may hold on an i.MX6 (kernel 5.15.71); not checked
# there. See request_wake in ha-kiosk-common.py.
wake_signal() { read_file "$STATE_DIR/wake" 0; }
brilliant_screen_on() {
    read_file "$SHADOW/blank" "" && [ "$got" != 1 ] && read_file "$SHADOW/brightness" 0 && [ "$got" -gt 0 ] &&
        read_file "$SHADOW/bl_power" 0 && [ "$got" = 0 ]
}
# Motion only wakes a dark or dimmed screen. The photo screensaver is itself the idle display, and
# Brilliant's screen motion detection fires every few seconds near a lit panel, so letting motion
# end the screensaver meant it never showed (v1.7.1). A touch still ends it.
# MOTION_ENDS_SCREENSAVER=1 lets motion end it too. The motion of whoever just walked away cannot
# end it at once (#28): the kiosk UI stays until they are gone, or see just_closed.
# Neither applies where MOTION_SHOWS has motion show the screensaver first ($SAVER), nor to an
# idle screen that IDLE_BRIGHTNESS keeps dimmed: that one motion wakes like a dark one.
PHOTOS_SINCE=0
# $wake_ok keeps the answer for the rest of the pass (the idle loop's step).
motion_wake_allowed() {  # motion_wake_allowed <idle state>
    wake_ok=""
    if [ "$1" = photos ] && [ -z "$SAVER" ]; then
        [ "$MOTION_ENDS_SCREENSAVER" = 1 ] || return 1
    fi
    case "$MOTION_WAKE" in always) ;; off|0) return 1 ;; *) is_night && return 1 ;; esac
    wake_ok=1
}
# CONTROLS_STAY=timer: did the kiosk UI close less than MOTION_SCREENSAVER_GRACE seconds ago?
CLOSED_AT=""
just_closed() {
    [ -n "$CLOSED_AT" ] || return 1
    jc=$(( ${PASS_T:-$(date +%s)} - CLOSED_AT ))            # (below 0: the clock was set back)
    [ "$jc" -ge 0 ] && [ "$jc" -lt "$MOTION_SCREENSAVER_GRACE" ] && return 0
    CLOSED_AT=""; return 1
}
# MOTION_SHOWS=screensaver_then_kiosk: is whoever lit the screensaver coming up to the panel? The
# faceplate has no distance reading. Its motion score says how much someone moves, wherever they
# are: walking read 56-100 within a second or two, a small movement 20-41, and someone standing
# still nothing at all, even a foot away (measured on one i350). So the kiosk UI opens on strong
# movement: the score at MOTION_STAY_SCORE or more in MOTION_STRONG_SECS + 1 readings in a row
# (the bridge reads about once a second). Walking away reads like walking up.
# Where the faceplate records no score: movement still reported MOTION_STAY_SECS after the
# faceplate's own hold (MOTION_HOLD_SECS) would have run out.
motion_continues() {  # motion_continues <readings since the last look> <the presence signal's fields>
    [ $# -ge 3 ] || return 1
    fresh=$1; held=$3; shift 3
    case "$1" in
        ''|*[!0-9]*)                    # no live score: the time alone
            [ "$held" -ge $((MOTION_STAY_SECS + MOTION_HOLD_SECS)) ] 2>/dev/null || return 1
            echo "display: motion continues ($held s)" ;;
        *)  # A run counts if it ends in a reading that came since the last look, however many
            # those are (a look can come late: the screen was being lit, the panel was busy).
            # So it is looked for in them and the MOTION_STRONG_SECS readings before them, and
            # no further back: what was strong before the last look has had its turn.
            stay_score; need=$stay; strong=0; best=0; k=0
            for sc in "$@"; do
                [ "$k" -lt $((MOTION_STRONG_SECS + fresh)) ] || break
                k=$((k + 1))
                if [ "$sc" -ge "$need" ] 2>/dev/null; then
                    strong=$((strong + 1)); [ "$strong" -gt "$best" ] && best=$strong
                else strong=0; fi
            done
            [ "$best" -gt "$MOTION_STRONG_SECS" ] || return 1
            echo "display: motion continues (score $need or more in $best readings)" ;;
    esac
}
# new_readings <the presence signal's fields>: sets fresh, how many of its readings came since the
# line last looked at (pres_held is that line's seconds, and the bridge takes at most one reading
# a second). All of them where another movement has begun since: the motion file changed, or
# the seconds did not go up.
held_of() { whole "$2" 0; }
new_readings() {
    h=$(held_of "$@")
    if [ "$now_motion" != "$pres_motion" ] || [ "$h" -le "$pres_held" ]; then fresh=$((h + 1))
    else fresh=$((h - pres_held)); fi
    pres_held=$h; pres_motion=$now_motion
}
# One pass of the idle loop with MOTION_SHOWS=screensaver*. Movement lights the screensaver
# ($SAVER) from the idle display ($rest); MOTION_CLEAR_SECS after the last movement the idle
# display is back. Returns 1 when the kiosk UI is due (screensaver_then_kiosk, or a tap while
# the screensaver was being lit); a touch or a wake request opens that as always.
# With screensaver_then_kiosk the next look comes after 1 s instead of 2 ($step) while the
# faceplate reports movement (a new reading in the last 3 s: the bridge takes a little over a
# second for each), so that the kiosk UI opens within a second of the strong readings.
# The time is taken once, here, for the whole pass (PASS_T): what else looks at it in this pass
# (night_entity, motion_continues, the idle loop's look at the hour) comes a fraction of a
# second later and compares it against a minute or more.
saver_stage() {
    t=$(date +%s); PASS_T=$t; presence_signal; p=$got; step=2
    early=""; just_closed && early=1
    if [ -n "$early" ] && [ "$cur" != "$SAVER" ]; then
        # A screen that is off or dimmed stays so, and these readings have had their turn.
        [ "$p" = "$pres_at" ] || new_readings $p
    elif motion_wake_allowed "$SAVER" && { [ "$p" != "$pres_at" ] || [ "$now_motion" != "$motion_at" ] ||
            { [ "$cur" != photos ] && [ $was_on = 0 ] && [ $now_on = 1 ]; }; }; then
        seen_at=$t
        if [ "$cur" != "$SAVER" ]; then
            echo "display: motion"
            # From a dark screen the UI is told first and given half a second (it reads the state every
            # 300 ms) to cover the Home screen, which would otherwise light up before the photos.
            # That time is spent waiting for a touch: a tap in it opens the kiosk UI like any
            # other, where a plain pause would have lost it.
            if [ "$cur" = asleep ] && [ "$SAVER" = photos ]; then
                set_gov "$CPU_IDLE_GOV"; echo photos > "$STATE_DIR/state"
                touched_within 0.5 && return 1
                PASS_T=""               # a moment on: the time is asked for again from here
                presence_signal; p=$got
            fi
            cur=$SAVER; set_state "$cur"; PHOTOS_SINCE=0
        fi
        # The readings are judged on the pass that lit the screensaver too: by the next one a
        # short strong movement may be several readings back.
        if [ "$MOTION_SHOWS" = screensaver_then_kiosk ] && [ "$p" != "$pres_at" ]; then
            moved_at=$t; new_readings $p
            if [ -z "$early" ] && motion_continues "$fresh" $p; then pres_at=$p; LIT=1; return 1; fi
        fi
    fi
    pres_at=$p
    age=$((t - moved_at))               # (below 0: the clock was set back)
    [ "$age" -ge 0 ] && [ "$age" -lt 3 ] && step=1
    quiet=$((t - seen_at))              # (below 0: the clock was set back)
    if [ "$cur" != "$rest" ] && { [ "$quiet" -ge "$MOTION_CLEAR_SECS" ] || [ "$quiet" -lt 0 ]; }; then
        cur=$rest; set_state "$cur"; PHOTOS_SINCE=$t
    fi
    return 0
}
# Does movement keep the kiosk UI up? Where it may open it too: not where MOTION_SHOWS has it light
# only the screensaver (by day; at night the time is NIGHT_WAKE_SECS whatever it shows), nor where
# it leaves the photo screensaver alone, which would then never get its turn in a busy room.
movement_is_use() {
    [ "$CONTROLS_STAY" != timer ] || return 1
    if [ -n "$SAVER" ]; then [ "$MOTION_SHOWS" = screensaver_then_kiosk ] || is_night || return 1
    elif [ "$MOTION_ENDS_SCREENSAVER" != 1 ] && [ "$(idle_state)" = photos ]; then return 1; fi
    motion_wake_allowed ""
}
# Waits until the kiosk UI has gone unused for the hold. A touch, a wake request (where no touch
# event comes with it, the i350) and movement that counts start the hold again. It is looked at
# every HOLD_LOOK seconds, so the UI can stay that much longer.
HOLD_LOOK=5
stay_while_used() {
    presence_signal; used=$got; left=$hold
    while [ "$left" -gt 0 ]; do
        look=$HOLD_LOOK; [ "$look" -le "$left" ] || look=$left
        if touched_within "$look"; then left=$hold; else left=$((left - look)); fi
        wake_signal; [ "$got" = "$wake_at" ] || { wake_at=$got; left=$hold; }
        movement_is_use || continue
        presence_signal; [ "$got" = "$used" ] || { used=$got; left=$hold; }
    done
}

trap '[ -n "$AMB_PID" ] && kill "$AMB_PID" 2>/dev/null; [ -n "$NIGHT_PID" ] && { kill "$NIGHT_PID" 2>/dev/null; rm -f "$STATE_DIR/night"; }; set_state awake; set_gov schedutil; exit 0' INT TERM
build_photos
AMB_PID=""
if [ "$SMART_DIM" = 1 ]; then ambient_loop & AMB_PID=$!; fi
NIGHT_PID=""
if [ "$NIGHT_TINT" = 1 ]; then night_loop & NIGHT_PID=$!; fi

LIT=""      # 1: movement opens the kiosk UI over a lit screensaver (set_state)
wake_signal; wake_at=$got
while true; do
    set_state awake; LIT=""
    # This wake serves every request made so far, whatever ended the idle wait. The services send
    # a touch event with each request: where it arrives (the i.MX6) the touch wakes the screen and
    # the request behind it must not start a second hold when this one runs out. Nor must one
    # made while the screen was waking (set_state takes a second, and nothing reads touches then).
    wake_signal; wake_at=$got
    if is_night; then hold=$NIGHT_WAKE_SECS; else hold=$IDLE_DIM_SECS; fi
    stay_while_used
    rest=$(idle_state); cur=$rest
    # Where motion shows the screensaver, that also follows the kiosk UI until nobody is
    # around: motion is not read while the UI is up, and whoever is still there must not see the
    # screen go dark and light up again. At night the screen goes off after
    # NIGHT_WAKE_SECS instead, as that setting says; stay_while_used has seen to the rest.
    [ -n "$SAVER" ] && ! is_night && motion_wake_allowed "$SAVER" && cur=$SAVER
    # With IDLE_BRIGHTNESS or MOTION_SHOWS in use, movement counts from here on: one that starts
    # while the screen is going idle (the photo list can take seconds to build) wakes it on the
    # first pass below, instead of being missed until the next one starts.
    if [ -n "$STAGED" ]; then was_on=0; brilliant_screen_on && was_on=1; motion_signal; motion_at=$got; fi
    # pick up newly synced photos, wherever the screensaver shows now or motion may light it
    case "$cur:$SCREENSAVER:$SAVER" in photos:*|dimmed:1:*|*:photos) build_photos ;; esac
    set_state "$cur"
    PHOTOS_SINCE=$(date +%s)
    CLOSED_AT=""; [ "$CONTROLS_STAY" = timer ] && CLOSED_AT=$PHOTOS_SINCE
    # Idle: wake on touch or (if allowed) motion; re-check the schedule every ~30 s.
    # wake_at is not read again here: a request made while the screen was going idle still
    # wakes it on the first pass below.
    if [ -z "$STAGED" ]; then was_on=0; brilliant_screen_on && was_on=1; motion_signal; motion_at=$got; fi
    n=0; step=2
    if [ -n "$SAVER" ]; then
        seen_at=$PHOTOS_SINCE; presence_signal; pres_at=$got
        pres_held=$(held_of $pres_at); pres_motion=$motion_at; moved_at=0
        night=0; is_night && night=1
    fi
    while ! touched_within "$step"; do
        PASS_T=""; n=$((n + step))
        wake_signal
        if [ "$got" != "$wake_at" ]; then
            wake_signal; wake_at=$got; echo "display: wake requested"; break
        fi
        now_on=0; brilliant_screen_on && now_on=1
        motion_signal; now_motion=$got
        if [ -z "$SAVER" ] && motion_wake_allowed "$cur" && ! just_closed && { [ "$now_motion" != "$motion_at" ] ||
                { [ "$cur" != photos ] && [ $was_on = 0 ] && [ $now_on = 1 ]; }; }; then
            echo "display: motion"; break
        fi
        [ -n "$SAVER" ] && { saver_stage || break; }
        motion_at=$now_motion; was_on=$now_on
        # A screen that is off or dimmed looks every second where movement may wake it.
        case "$cur:$wake_ok" in
            asleep:1|dimmed:1) step=1 ;;
            *) [ -n "$SAVER" ] || step=2 ;;      # (saver_stage has set it)
        esac
        [ $n -lt 30 ] && continue; n=0
        nxt=$(idle_state)
        # A screensaver that motion lit is shown at the hour's brightness (idle_level). Where the
        # idle screen is the same by day and by night (IDLE_BRIGHTNESS=0: off) the hour changes
        # nothing below, so it is set again here when the night begins or ends.
        relit=""
        if [ -n "$SAVER" ]; then
            was_night=$night; night=0; is_night && night=1
            [ "$night" != "$was_night" ] && [ "$cur" != "$rest" ] && relit=1
        fi
        if [ "$nxt" = "$rest" ]; then
            [ -n "$relit" ] && set_state "$cur"
            continue
        fi
        # The hour changed the idle display. A screensaver that motion lit stays, at the new hour's
        # brightness, and goes to the new idle display when its time is up (saver_stage). So does
        # a lit idle screensaver at nightfall while someone is around: it must not go dark and be
        # lit again by their next movement.
        if [ "$cur" = "$rest" ] && ! { [ "$cur" = "$SAVER" ] && [ "$nxt" = asleep ] &&
                motion_wake_allowed "$SAVER" && [ $(( ${PASS_T:-$(date +%s)} - seen_at )) -lt "$MOTION_CLEAR_SECS" ]; }; then
            cur=$nxt
        fi
        rest=$nxt; set_state "$cur"; PHOTOS_SINCE=$(date +%s)
    done
    PASS_T=""
done
