# Resource Utilization & Optimization Analysis

Hardware headroom, background services and media capabilities of the Brilliant Control
(i.MX6 DualLite, 2× Cortex-A9 at up to 996 MHz, 1 GB RAM, Vivante GC880 GPU). First written
2026-11-04; **updated 2026-11-07 for v1.4.0**, with every figure re-measured on panel 1 while
the kiosk was running all of its optional services (voice, intercom, capture). Updated
2026-11-09 with the animated-sky cost (section 4 E) and the Home Assistant integration's polling
cost (section 7).

---

## 1. Summary

* **Memory:** about **260 MB available** of 997 MB, with 13 MB of the 256 MB swap file in use.
  Measured as PSS (shared pages counted once):

  | | PSS |
  |---|---|
  | Brilliant's services (26 uWSGI processes) | ~392 MB |
  | This kiosk, all services | ~126 MB |
  | `ha-kiosk` (the Qt UI) | 77 MB |
  | `ha-kiosk-bridge` | 18 MB |
  | `ha-kiosk-capture`, `-intercom`, `-voice` | 9–10 MB each |

* **CPU:** load average about 0.5 with the screen awake (governor `performance`), 56 °C. The
  kiosk itself sits near 0–15% except while scrolling or animating, **with one exception: the
  animated sky at `WEATHER_FX=full` can take a whole core in bad weather** (section 4 E).
* **Live video** (new in v1.4.0) uses the hardware H.264 decoder: about 10% CPU for decoding and
  about 33% for the whole UI while a 720p stream plays, leaving about 60% of the CPU free (section 3).
* **Management from Home Assistant** costs the panel one short SSH command per minute (section 7).
* The camera, microphones and speaker, unused in the first version of this doc, now back optional
  features: Capture, the Assist voice satellite and the intercom.

---

## 2. Hardware

| Hardware | Node | Used by the kiosk | Notes |
|---|---|---|---|
| Camera | OV9732, `/dev/video0` | Capture tab: snapshots and video clips (`CAPTURE_VIDEO=1`) | Lights the red privacy LED while on, so it is never used for light metering. `ALLOW_CAMERA=0` locks it |
| Microphones | ALSA card 2, shared through `dsnoop` | Assist voice satellite (Wyoming, `KIOSK_VOICE=1`), intercom (`INTERCOM_MIC=1`), Capture | Shared with Brilliant's Alexa `voice` service, which keeps running. `ALLOW_MIC=0` locks them |
| Speaker | ALSA card 1, `dmix_filtered` | Assist replies, intercom, chimes | Shared with Brilliant |
| Video decoder | i.MX6 VPU (CODA960), `/dev/mxc_vpu` | Live camera video | **H.264 only.** No H.265/HEVC in hardware, in GStreamer or in the panel's `ffmpeg` (section 3) |
| Light sensor | Faceplate `lux` | No | Reads **0** even when enabled over the bus; smart dimming uses HA or the sun instead |
| Motion sensor | Faceplate PIR | Motion wake (`MOTION_WAKE`); published to HA over MQTT as `binary_sensor.motion` | Read indirectly, through Brilliant's screen-on decisions |
| Slider | `brilliant_captouch`, faceplate UART | No, owned by `faceplate_peripheral`; these panels have no physical slider (`num_cap_touch_sliders = 0`) | Do **not** open `/dev/ttymxc0` from QML: a second reader on the UART conflicts with Brilliant |

---

## 3. Video

What the panel can play, from tests on panel 1 (2026-11-07) and from the stock UI binary
(`/data/switch-ui/switch-ui`), which played Ring and Nest video with the same parts:

| Path | Result |
|---|---|
| H.264 RTSP → `rtph264depay ! h264parse ! imxvpudec_h264` → Qt `VideoOutput` | **Works.** 1280×720 at the source's 15 fps, ~4 s to first frame, ~10% CPU to decode |
| H.265 in hardware | Not available. The CODA960 VPU has no HEVC decoder |
| H.265 in software (FFmpeg 7.0.2, ARM NEON build, both cores) | **8 fps** for a 2560×1440 stream, 0.55× real time, at 100% CPU. Not usable |
| Brilliant's stock UI | H.264 only (`rtspsrc`/`webrtcbin` → `imxvpudec_h264` → `qmlglsink`), one stream at a time |

So H.265 cameras need an H.264 stream from Home Assistant. CuboAI's per-camera **H.264
transcode** at 720p took about **60% of a Raspberry Pi 4** for one camera, only while it is being
watched. The kiosk plays one camera at a time.

Two details that matter in QML: `MediaPlayer.hasVideo` stays `false` for a `gst-pipeline:` source
(the kiosk waits for `VideoOutput.sourceRect` instead), and `qtvideosink sync=false` avoids
dropping late frames on a live stream.

---

## 4. System Tuning

### A. Memory: swap ✅ done
* The kernel has **no zram** (`CONFIG_ZRAM`/`ZSMALLOC` not built).
* `ha-kiosk-swap.service` adds a 256 MB swap file (`/var/lib/ha-kiosk-swap/swapfile`) with
  `vm.swappiness=10`, so it only absorbs spikes (web mode, big photos) and spares the eMMC.
  `SWAP_MB` in `kiosk.env` (0 disables), `SWAPPINESS`.

### B. CPU governor ✅ done
* `ha-kiosk-display.sh` uses `performance` while the screen is awake, `schedutil` for the
  screensaver/dim and `powersave` at night (`CPU_*_GOV`). Steps: 396 / 792 / 996 MHz. CPU runs
  48–57 °C, far below the 95 °C trip point.

### C. GPU budget
* The GC880 is the real limit for the UI: no translucent overlays over scrolling content, and the
  original slider feel was kept. Video overlays (title bar, LIVE badge) are solid for the same reason. The animated sky (section 4 E)
  is the one place where this budget is knowingly spent.
* **Drawing commands, measured 2026-12-30 on an i.MX6 panel:** the frame time follows the number of
  drawing commands, at about 0.45 ms each in the Vivante driver (172 commands: 65 to 105 ms; 88: 37 ms;
  no text at all: 9 ms). The graphics clock makes no difference. Qt groups items into one command only
  when nothing drawn between them overlaps, and each card draws its background before its text, so
  every text on every card is a command of its own. Every clip is drawn apart from the rest too, and Qt
  draws what has scrolled out of a page's window as well: a page of light cards was about 85 commands,
  and the Music page with a hundred favorites 429. An i350 draws 128 commands in 2 ms. Two things keep
  the number down:
  * A tile or favorite outside the page's window is not drawn (`Theme.inView`, in `Page.qml` and
    `MusicPage.qml`). A page is then 30 to 55 commands, whatever its length, and a camera tile that
    is out of sight loads no pictures.
  * What is seen of a page is a picture of it (the `ShaderEffectSource` in `main.qml`). It follows the
    page while that stands on the screen, and stays as it is while the pages are swiped: a frame of a
    swipe is then 6 commands. A page that is swiped in shows as it last stood there until the pages
    pause for 0.1 s (a finger that rests halfway, or the end of the slide) or the swipe is over. While a page itself scrolls it is drawn directly: its picture would change with every
    step, and the picture and then the screen are two drawing passes for each. Qt 5.15 cannot keep the picture of a page that is not visible up to date (what changes
    in such a page does not reach it), so none is taken off screen.

  Pictures are the other cost of a swipe: fetching and decoding them takes both processors, and
  what began to load while the pages moved made the swipe jerky or kept it from showing at all. So a
  picture (`Picture.qml`: camera stills, album art, favorites) begins to load only while the pages
  stand still (`Panel.sliding`), top of the screen first, and the favorites of the Music page are
  made as they come into sight, not a hundred at once.

  To count the commands of a frame, start the UI with `QSG_RENDERER_DEBUG=render`;
  `QSG_RENDER_TIMING=1` logs the time of each.

### D. Framebuffer buffering (unverified)
* The framebuffer has room for three buffers (720×3840). Nothing in the kiosk sets
  `FB_MULTI_BUFFER`. Worth an A/B test (`Environment=FB_MULTI_BUFFER=3`) if tearing is visible.

### E. Animated sky (`WEATHER_FX`), measured 2026-11-09
The Home tab's sky (`native/Sky.qml`, beta) follows the weather condition and the sun. Its cost
depends on the weather, because rain, snow, wind-blown leaves and lightning are particle and
shader work on a GPU that is already the UI's bottleneck:

| `WEATHER_FX` | What is drawn | CPU cost in bad weather (rain or snow) | Fair weather |
|---|---|---|---|
| `full` | Gradient, sun or moon, stars, clouds, precipitation, fog, leaves, lightning, touch interaction | **about one full core** (load average near 1 above the baseline) | a few percent |
| `sky` | The same gradient and sun/moon colours, no motion | **about 4%** | about 4% |
| `off` | Flat background | 0 | 0 |

The code's default when the key is absent is `sky` (`Sky.qml`; it was `full` until 2026-11-09) and
`config/kiosk.env.example` ships `WEATHER_FX=sky` too. `full` is opt-in, for panels where the look
matters more than headroom; it also raises the CPU temperature and, with
`CPU_AWAKE_GOV=performance`, keeps the cores at 996 MHz for as long as the screen is awake. The
screensaver and sleep states are unaffected (the Home tab is not drawn).

`WEATHER_FX` is read by the UI directly from `/etc/ha-kiosk/kiosk.env` (regular expression in
`Sky.qml`), so a change needs `systemctl restart ha-kiosk`; `ha-kiosk-setup` accepts the key.

---

## 5. Brilliant Background Services

26 uWSGI processes run under the emperor. The largest (PSS, 2026-11-07):

| Service | PSS | Notes |
|---|---|---|
| `message_bus` | 41 MB | Essential |
| `hardware` | 29 MB | Essential |
| `execution` | 20 MB | Essential |
| `wifi` | 19 MB | Essential |
| `analytics` | 18 MB | Brilliant telemetry |
| `discovery_peripheral`, `qolsys_peripherals`, `voice` (Alexa), `object_store_peripheral`, `gangbox_peripherals` | 15–17 MB each | `gangbox_peripherals` is essential |
| `wemo`, `homekit`, `somfy`, `hue_bridge`, `lifx`, `hunter_douglas`, `shelly`, `bluesound` and others | 11–14 MB each | |

**Essential** (do not touch): `message_bus`, `hardware`, `faceplate_peripheral`,
`gangbox_peripherals`, `execution`, `config_peripherals`, `wifi`, `homekit` (if you use HomeKit).

**Careful with "redundant"**: HA also talks to Sonos/Shelly/Hue, but the *physical* Brilliant wall
controls and the panel's security tab (Ring, Schlage) can be bound to those devices through
Brilliant's own integrations. Disabling an
integration service can silently break a wall control. Disable one at a time and test the switch.
With ~260 MB available there is currently no memory pressure that needs trimming.

**Where to change it**: `/data/switch-embedded` is part of the OSTree OS image and is replaced by
updates. Make changes with systemd drop-ins or files in `/etc` (as the display drop-in does), not by
editing `/data`.

**Bluetooth listening** is the largest single cost of Brilliant's software on an idle i.MX6 panel
after its message bus. The kernel scans 11.25 of every 22.5 ms, passively and without filtering
repeats, and starts that scan anew every 10 seconds; `bluetoothd` passes every report on over D-Bus.
Measured in a kitchen with 58 devices in range (2026-12-30, screen off, 396 MHz): 57 to 59 reports a
second, `bluetoothd` 7 to 8 % and `dbus-daemon` 4 to 5 % of a core. With `BLUETOOTH_SCAN_LESS=1`
(10 of every 100 ms): 12 reports a second from the same 58 devices, and 2.2 % and 1.4 %. The setting
changes only the kernel's two scan values (Bluetooth management), which the kernel uses at its next
scan; the bridge gives them back when it stops. Whether a screenless switch reacts more slowly has
not been measured, which is why it is off by default.

### Polling replaced by change notifications (2026-12-30)

What the kiosk used to do every second on an idle panel, and what it does now:

| Who | Before | Now |
|---|---|---|
| MQTT service | each second: the wired loads and the faceplate from the bus, two settings files, three state files | when the bridge notifies of a change; fallback poll every 10 s |
| Bridge, movement | the faceplate from the bus each second | on the bus's movement notification; fallback poll every 2 s |
| Bridge, Ring | the whole Ring device (33,000 characters) each second | on the bus's notification of a press or a new alarm mode; fallback poll every 5 s |
| Bridge, locks | every 5 s, also in a home without a lock integration | there every 60 s |
| Screen | the display's state every 300 ms, the settings every 5 s, `/ring` every 1.5 s, `/load` every 3 s | one long poll to the bridge (`GET /changes`), answered when one of them changes |
| Clocks | every second | at the full minute |

**Waking.** The display service waits for a touch two seconds at a time (`touched_within`), and
checks the motion file and the wake request between two waits. The idle screen's wait is marked
(`KIOSK_WAIT=idle` in the environment of its `timeout`), and `nudge_display` in `ha-kiosk-common.py`
interrupts it with SIGALRM, the signal `timeout` gets when its time is up. It does so when a movement
begins (`watch_motion`), when a wake is requested (`wake_screen`), and when the entity that decides
the night changes (`Night`, which also marks "night" for the MQTT service's sensor). The lit screen's wait is not
marked, because it measures how long the screen has gone unused. Only a `timeout` of GNU coreutils is
interrupted, because BusyBox's would leave the wait without a time limit. For 0.4 s after a touch has
woken the screen, further touches are ignored, so a double tap presses nothing. `set_state awake` sets the awake CPU
governor first and writes "awake" without a pause.

**Fallback polling.** Each notification source keeps a slower poll as a fallback, because the
notifications have not yet been checked against real doorbell presses and light switches over a longer
time. If a poll finds a change that no notification announced, the bridge logs
`missed notification for <kind>` and polls that kind every second for the next hour. A change found
while the source is disconnected does not count as missed. Without the bus
subscription, or without inotify, everything polls as it did before.

---

## 6. Roadmap

1. ✅ **Display**: Brilliant screen-off fenced off, motion wake, photo screensaver, CPU governor, swap.
2. ✅ **Smart dimming**: from an HA light sensor (`LIGHT_SENSOR`), or estimated from the sun and the
   room's lights (`ROOM_LIGHTS`).
3. ✅ **Voice**: Assist voice satellite over Wyoming, sharing the microphones with Brilliant.
4. ✅ **Presence in HA**: faceplate motion and the wired load published over MQTT.
5. ✅ **Message-bus client**: `tools/brilliant_bus.py`; the wired load dims locally in ~0.1 s.
6. ✅ **Live camera video** on the H.264 hardware decoder, with pinch, pan and reset (v1.4.0).
7. **Service trimming**: only if memory gets tight, one service at a time, testing the wall switch
   after each.
8. **Two live streams at once** (e.g. picture-in-picture): the VPU could likely decode two 720p
   streams, but Brilliant's own UI never did, and the transcode load on the HA host doubles. Untested.
9. ✅ **Management from Home Assistant** over SSH with one cheap poll per minute (nightly,
   2026-11-09; section 7).
10. **Cheaper animated sky**: cap particle counts or frame rate so `full` stays well under a core
    (section 4 E). Open.

---

## 7. Cost of management from Home Assistant (measured 2026-11-09)

The `brilliant_kiosk` integration ([home-assistant-integration.md](home-assistant-integration.md))
polls each panel every **60 s** over one persistent SSH connection:

| What | Cost on the panel |
|---|---|
| One poll | **One `exec` of a POSIX shell script**, about **0.8–1.1 s** wall time including the SSH round trip. It reads `/proc/uptime`, `/proc/loadavg`, `/proc/meminfo`, `systemctl is-active` for seven units, `sha256sum` and `cat` of both `kiosk.env` copies, `overrides.env`, and the small files `ha-kiosk-setup status` reads. **No Python interpreter is started**: the status object is rebuilt on the Home Assistant side (`pybrilliantkiosk.setup.status_from_files`) |
| Memory | Nothing resident: `sshd` forks a session shell for the command and it exits. The connection itself is one `sshd` child (a few MB) |
| Setup commands (`status` after an install, `reapply`, `rollback`, ...) | Start Brilliant's Python (`/data/switch-embedded/env/bin/python`) once per command; a changing command then runs `install-local.sh`, which is dominated by the 60–90 s `message_bus` restart when the display drop-in changes |
| Reading the device id or room (`Panel.identity`) | One Python run with Brilliant's libraries; done at setup, not on every poll |
| Releases | None on the panel: GitHub is polled from Home Assistant every 6 h, once for all panels |

Earlier versions used four SSH commands per poll and started the setup tool's interpreter each
time (`Panel.poll` and `setup.status_from_files` replaced that).
