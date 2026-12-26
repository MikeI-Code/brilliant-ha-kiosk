# Brilliant Panel Hardware & Service Architecture

*First written 2026-11-04; updated 2026-11-07 (video decoding, shared audio, bus client) and
2026-11-09 (bus API checked against `tools/brilliant_bus.py`, `kiosk/ha-kiosk-bridge.py` and
`lib/pybrilliantkiosk/src/pybrilliantkiosk/bus.py`; load power unit corrected).*

Hardware devices, kernel interfaces, daemon architecture and sensors on the Brilliant Control (NXP i.MX6 DualLite), as found on two panels running Brilliant OS v26.10.21.1. Items marked *unverified* were read from code or configs but not exercised.

The original survey is in [device-survey.md](device-survey.md); measurements are in
[resource-utilization-and-optimizations.md](resource-utilization-and-optimizations.md).

**i350 panels.** The newer panels (MediaTek MT8365, 4 × Cortex-A53, aarch64, 2 GB RAM, Mali GPU,
hostname `brilliant-i350`) run the same Brilliant services and message bus, but the hardware below
them differs. As read from one two-gang i350 on Brilliant OS v26.12.02.1 (kernel 5.15.42-mtk):

| | i.MX6 | i350 |
|---|---|---|
| Qt backend | `eglfs_viv`, `/dev/fb0` | `eglfs_kms` (GBM) on `/dev/dri/card1` (`mediatek-drm`, connector `DSI-1`); `card0` is `apu_drm` and has no display |
| Touchscreen | Synaptics DSX, `event0` | Goodix, `event1` (`event0` is `mtk-pmic-keys`); the touch sliders are `brilliant_captouch` on `event2` |
| Qt input | (not recorded) | libinput (seat0): the power key and the touchscreen. Brilliant's udev rule `99-captouch-seat.rules` puts the touch sliders on `seat1`, so Qt never opens them. `/dev/input/touchscreen0` points at the **touch sliders** (`event2`), `/dev/input/brilliant_captouch` too |
| `input_event` | 16 bytes | 24 bytes |
| Backlight | `backlight_lcd`, 0–15 | `backlight_lcd` (`pwm-backlight`), 0–1023 |
| `fb0` sysfs | `/sys/devices/platform/fb@0/graphics/fb0` | `/sys/devices/platform/soc/14000000.syscon/mediatek-drm.1.auto/graphics/fb0` |
| Video | `imxvpu*` elements, `/dev/mxc_vpu` | V4L2 codecs behind `vpud`: `v4l2h264dec` and `v4l2h265dec` (`/dev/video1`), `v4l2h264enc` (`/dev/video2`), `v4l2convert` (`/dev/video3`, `mtk-mdp`); no `imx*` elements and no software decoders |
| Camera | OV9732 on `/dev/video0` (`mxc_v4l2`: input 1 is the sensor; `frame_rate` and `gain` are controls of the node) | OV9732 (`/dev/v4l-subdev2`) → `seninf` → `camsv` → `/dev/video0`, one media-controller pipeline (`/dev/media0`); `frame_frequency`, `gain`, and `exposure` are controls of the sensor sub-device |
| Faceplate UART | `/dev/ttymxc0` | `/dev/faceplate_uart` → `/dev/ttyS1`, 57600 baud (motion, temperature, LED; see section 2) |
| CPU governors | `performance`, `schedutil`, `powersave` used by the display service | the same three exist (one policy, `policy0`); also `ondemand`, `userspace` |
| Memory, swap | 1 GB; no zram, so the kiosk's 256 MB swap file | 2 GB; no zram either, the same swap file is created |
| Sound cards | `soundplayback` (card 1), `soundcapture` (card 2), `Loopback` (card 0) | one card, `mtsndcard` (`mt-snd-card`): playback devices 0 and 1, capture devices 2 and 3. Brilliant's `/etc/asound.conf` plays on `hw:mtsndcard,0,0` and records the microphones from `hw:mtsndcard,2,0` |
| ALSA names the kiosk uses | `default`, `dmix_filtered` (also `dsnoop_filtered`, `plug_dsnoop_48000`) | the same names, at 16 kHz; Brilliant's configuration runs the hardware as 32-bit stereo, and reads come in 40 ms blocks |
| Microphones | 24-bit, shared with Brilliant's listener | powered only while a capture stream is open (nothing holds one open with Alexa off). Each open starts with a thump: through `default`, about 0.3 s clipped at full scale; the level is within a quarter of full scale of the centre after about 0.5 s and still drifting back at 1 s |
| Firewall | `inet firewall`, chain `filter-input` | the same table and chain |
| Firmware version | (not recorded) | `hardware_peripheral.current_release_tag`, `/etc/release_info.json`; there is no `/etc/brilliant_release`, so `ha-kiosk-setup status` reports the first line of `/etc/os-release` (`ID=brilliant`) |

**Live video on the i350** (read and measured 2026-12-23):

| | |
|---|---|
| Decoder output | `v4l2h264dec` offers one format, `NV12_16L32S` (MediaTek's tiled `MM21`). Qt's video sink does not take it: without a converter the pipeline fails with `could not link v4l2h264dec0 to qgstvideorenderersink` |
| Converter | `v4l2convert` (the MDP) turns it into NV12, I420, BGRx, and others, and scales. Its output matched a software reference exactly on colour bars |
| Kiosk pipeline | `rtph264depay ! h264parse ! v4l2h264dec capture-io-mode=dmabuf ! v4l2convert output-io-mode=dmabuf-import ! video/x-raw,format=NV12 ! qtvideosink` (`native/Doorbell.qml`). `ha-kiosk-ui.sh` finds the decoder with `gst-inspect-1.0 --exists` and leaves `imx` or `v4l2` in `/run/ha-kiosk/video-decoder` |
| Frame copies | Reading the decoder's and the converter's buffers back is slow: copying a 1280×720 NV12 frame out of them costs about 12 ms of CPU, and a BGRx frame (2.7 times the bytes) about 70 ms. The dmabuf hand-over between the two avoids one such copy; NV12 keeps the one on the way to Qt small, and GStreamer makes it on its own thread |
| Speed | 1280×720 decodes and converts at about 55 fps, 1920×1080 at about 48 fps when scaled to 1280×720 |
| CPU, 720p 15 fps 2 Mbit/s over RTSP | drawn on the screen: about 46% of one of the four cores in the UI process, 6% in `vpud`, 1% in `mdpd`, with the UI still drawing 60 frames a second. Without drawing (Qt's off-screen mode): about 30%, 8%, and 1–2% |
| Picture | A screenshot of the drawn test stream (seven 100% colour bars, BT.601) matched the expected colours to within 2 of 255 |
| H.265 | `v4l2h265dec` decodes it in hardware (tried with `v4l2h265enc`). The kiosk still plays H.264 only |
| Stock `switch-ui` | Going by the strings in the binary, its intercom receive pipeline is `rtph264depay ! h264parse ! v4l2h264dec ! v4l2convert` to BGRx, drawn with `glupload` and `qmlglsink`; its camera pipeline was not observed |
| Kernel log | The codec driver logs every frame (`/sys/module/mtk_vcodec_*/parameters/mtk_vcodec_dbg_v1` reads `Y`), about 12 `[MTK_VCODEC]` lines per frame: video pushes everything else out of `dmesg` and the volatile journal within minutes |

**The i350 camera** gives the same raw 8-bit BGGR frames (1280×720 at up to 30 fps; the sensor
also lists 640×360, untested), but `/dev/video0` refuses to stream (`VIDIOC_STREAMON`: invalid
argument) until every pad between the sensor and the capture node carries the sensor's format;
after boot they hold a driver default (`SGRBG10_1X10/1920x1080`). libcamera sets them (its `cam`
tool captured frames this way), and Brilliant's own UI names `libcamerasrc`, `bayer2yuv`,
`v4l2convert`, and `v4l2h264enc` (read from the `switch-ui` binary; its pipeline was not
observed). The kiosk's Capture service sets the pads with `media-ctl -V` and then reads frames
with `v4l2-ctl`, as on the i.MX6. Neither libcamera nor the kiosk puts the pads back. `bayer2yuv`
is Brilliant's CPU debayer there (`libgstbrlbayer.so`); `gst-inspect-1.0 --exists bayer2yuv`
returns 1 although the element loads (the plugin reports version 1.0.0). The first two frames
after every stream start are black (all zero); an earlier note here put that down to the gain and
frame-rate change before the start, but changes made while the camera streams were followed by no
black frame (7 of 7). `v4l2h264enc` defaults to 20 Mbit/s and marks its stream level 1 unless the
caps name a level; nothing on the panel decodes H.264 in software.

On the i.MX6, `v4l2-ctl --set-input=1` answers with a line on its standard output (43 bytes: "Video input
set to 1 (CSI MEM: Camera, ok)"). In one command with `--stream-to=-` that line comes before the first frame and
shifts all of them, which makes the picture purple with a strip on its left edge; the live view therefore
selects the input in a command of its own. It stays selected.

**The i350 camera as a continuous stream** (measured 2026-12-24 for the Capture service's live
view: seven camera runs of 6 to 10 s, 52.6 s in all, **in a dark room**):

* `v4l2-ctl --stream-mmap --stream-to=-` without `--stream-count` streams until it is signalled.
  It handles neither SIGINT nor SIGTERM: it dies, and the kernel turns the stream off 15 to 50 ms
  later (`/sys/class/video4linux/video0/stream` reads `stream on` / `stream off`). A reader that
  closes the pipe also ends it, at the next frame (171 ms at 10 fps). GStreamer reading the frames
  from a pipe saw end of stream and exited 0 by itself every time. The sensor's controls and the
  pad formats were identical before and after, 7 of 7. (The live view still passes
  `--stream-count`, as a limit that holds when the service's own timers fail while it still reads
  the frames. It does not hold for a frozen service: the pipe fills after one frame and `v4l2-ctl`
  waits in its write with the stream on. Not measured.)
* The sensor's `frame_frequency` control is kept exactly: 30.02, 15.00 and 10.00 frames a second.
  Other values were not run.
* `gain` and `exposure` of the sensor sub-device can be set while it streams; the change shows 2
  to 3 frames later. The sensor's `auto_exposure` control does nothing by itself. A lower frame rate
  gives no longer exposure (checked from 30 down to 5 frames per second), so a room too dark for the
  highest gain is brightened by a tone curve in `ha-kiosk-capture.py`.
* The sensor has no automatic white balance. Its gains for red, green, and blue are the controls `red_balance`,
  `green_balance` (called `gamma` by the i350's driver) and `blue_balance`, 1023, 562, and 994 by default, on both models.
  With those a room under 2700 K lamps comes out (i.MX6; the i350 measured alike in a dim room) with 1.5 times as much red as green and 0.75 times as much blue.
  `ha-kiosk-capture.py` measures the raw frames and sets them (about 500, 430, 1023 there); they can be set while
  the camera streams, and are kept for the next stream. The balance properties of `bayer2yuv` (`r-balance`, `wb-mode`)
  do nothing, and its `saturation` wraps around on strong colors.
* Through a pipe, `v4l2-ctl` hands over each 921600-byte frame in one write only when started
  under `stdbuf -o0`; without it a Python relay cost 23 % of a core at 15 fps instead of 4 to 6 %.
* CPU for 640x360 JPEG (`bayer2yuv downsample=1 ! jpegenc`): about 0.3 of one core in total at
  10 fps and 0.45 at 15 fps, of which `v4l2-ctl` is 15.7 ms of kernel time per frame. A lit
  scene costs more in the encoder; expect 0.3 to 0.45 of a core at 10 fps (not measured).
  JPEG sizes are known for a dark room only (4.5 to 5.8 kB per frame).
* Brilliant's `hardware_peripheral.camera_on` follows the stream (1 within 0.11 s of the start, 0
  within 0.07 s of the end). `faceplate_peripheral.led_on` stayed 0, but the
  red LED does light up while the camera is on (seen on both generations): do not go by `led_on`.

**Audio on that i350**, measured in a quiet room during the first second after the microphones
switch on (statistics only, nothing was kept; longer recordings have not been made): the raw
microphones (`plug_dsnoop_48000`) idle around -48 dBFS above 100 Hz with a DC offset near 9 % of
full scale, the two channels nearly identical; through `default` (DC removal and the 30 dB
amplifier) the same room is around -19 dBFS, and through `dsnoop_filtered` around -21 dBFS.
The intercom works between an i350 and an i.MX6 in both directions. Speech to the voice satellite
has not been tried yet. What it, the intercom and
Capture's voice clips rely on is there, as on the i.MX6: `alsaaudio` in Brilliant's Python,
`ffmpeg` (MP3 and WAV, files and pipes only), `nft` with Brilliant's `inet firewall` table, and
`hardware_peripheral.output_volume` (50 on that panel, with `dmix_filtered`'s `Speaker-Gain`
control at 128 of 255). Nothing in the UI plays a sound of its own.

The rest of this page describes the i.MX6 panels.

---

## 1. Camera Subsystem

| Parameter | Specification |
|---|---|
| **Sensor** | OmniVision OV9732 (720p HD CMOS image sensor, MIPI CSI-2) |
| **Driver** | `ov9732_mipi` attached to `ipu0:/csi0` (`mxc_v4l2_cap0`) |
| **V4L2 Nodes** | Primary capture: `/dev/video0`<br>Overlay / IPU post-proc: `/dev/video16`, `/dev/video17` (`DISP3 BG`) |
| **I2C Control Bus** | `/sys/bus/i2c/devices/1-0036` (I2C Bus 1, address `0x36`) |
| **Direct Access** | Standard Linux V4L2 API (`v4l2src`, `imxv4l2videosrc` in GStreamer, `ffmpeg`, or OpenCV). Stock `switch-ui` links `gst_rtsp_server`, but not for the camera: the strings of the i350 build show an audio-only server (`rtsps://…/broadcast`, Opus from the microphone, TLS client certificates), which is Brilliant's intercom broadcast. Port 8554 is open in Brilliant's firewall for it, and nothing listens there while the kiosk runs (an earlier note here guessed it served the camera). `hardware_peripheral` reports `camera_on = 0` while idle. The kiosk's Capture tab (`CAPTURE_VIDEO=1`) uses it for snapshots and clips; the red privacy LED lights while it is on. |

### 1.1 Video decoding (verified 2026-11-07)

| Path | Status |
|---|---|
| **VPU** (CODA960, `/dev/mxc_vpu`, GStreamer `imxvpu` plugin) | H.264, MPEG-2/4, H.263, VC-1, VP8, JPEG decode; H.264/MPEG-4/JPEG encode. **No H.265/HEVC** |
| **Display paths** | `qmlglsink` (Qt), `imxeglvivsink`, `imxg2dvideosink`, `imxipuvideosink`; Qt Multimedia's GStreamer backend (`gst-pipeline:` sources with `qtvideosink`) |
| **Network sources** | `rtspsrc`, `webrtcbin`, `hlsdemux` |
| **Software decode** | GStreamer has no `avdec_*`; `/usr/bin/ffmpeg` is built with `--disable-decoders` (audio only). A static FFmpeg 7.0.2 (NEON) decoded 2560×1440 H.265 at 8 fps on both cores |
| **Stock `switch-ui`** | `RTSP Receiver`, `WebRTCReceiver` and `SkybellReceiver`: `rtph264depay ! h264parse ! imxvpudec_h264 ! glupload ! qmlglsink`, one pipeline shared behind a semaphore |

The kiosk plays live H.264 RTSP the same way (see `native/Doorbell.qml`): 720p at ~10% CPU.

---

## 2. Motion & Light Sensing

The faceplate has its own sensors, reported over the faceplate UART (`/dev/ttymxc0`, owned by
`faceplate_peripheral`; the Brilliant configs also name `/dev/faceplate_uart`, presumably the
same port, *unverified*). Variables seen in the panel's variable store
(`/var/brilliant/<device>.history/…`, base64 Thrift):

| Variable (`faceplate_peripheral`) | Notes |
|---|---|
| `movement_detected`, `pir_motion_score` | Motion; thresholds `pir_motion_detection_low_threshold` (14) and `pir_motion_detection_high_threshold` (25), both settable. Brilliant calibrates them for each panel: 45 and 18, and 22 and 22, were seen too. Tried on an i350 and an i.MX6: with both below the score of an empty room `movement_detected` turned 1, back at 14 and 25 it turned 0, and Brilliant did not undo a change of the high one (watched for 42 s). `MOTION_WAKE_SCORE` sets the high one |
| `enable_pir_motion_score`, `enable_screen_motion_detection`, `enable_light_motion_detection` | Which detectors are on |
| `lux`, `enable_lux` | Ambient light. `enable_lux` is 0; turning it on (section 6) makes the faceplate report `glux` = **0** even in a lit room, so there is no usable light sensor |
| `coldest/hottest_internal_temperature` | Faceplate temperatures (~34–36 °C). The kiosk publishes the hottest one over MQTT |

`motion_detection_config_peripheral` holds `trigger_screen`, `trigger_screen_off` and
`trigger_screen_off_timeout_sec` (60–600 s seen): the "motion turns the display on / off" choices
of Brilliant's own settings. The hardware service polls the faceplate (`gmot`, `gdim`, `gpwr`…
commands) and acts on these. On an i350 it is the faceplate service that was seen polling over
the UART (`gmot` twice a second, answered with `<motion score> <raw PIR value>`; `gtmp` and `gled`
less often), whether or not anything uses the answer, and the execution service that acts on the
settings (below).

**`movement_detected` follows the sensor only while a detector is switched on.** Read on an i350
with Brilliant OS v26.12.02.1 (not re-checked on an i.MX6):

| Switch (`faceplate_peripheral`) | Who sets it |
|---|---|
| `enable_screen_motion_detection` | Brilliant's execution service, from `trigger_screen` (and, going by its code, `trigger_screen_off`; only the first was tried). It followed a change of that setting within a second, and undid a direct write after 10 s. It is the PIR, not the camera: `hardware_peripheral.camera_on` stayed 0 |
| `enable_light_motion_detection` | The same service, from Brilliant's light motion rules. A direct write was undone after 2 s |
| `enable_pir_motion_score` | Nothing while the stock UI is stopped (the stock UI has a motion calibration screen that uses it). It records the live score in `pir_motion_score`. Brilliant clears it 300 s after the last write; writing `1` again restarts the 300 s |

With all three at 0, `movement_detected` stayed 0 while the faceplate answered scores of 31–94,
far above `pir_motion_detection_high_threshold` (25). With `enable_pir_motion_score` on it turned
1 at a score of 46. A resting faceplate scored 0–12 (raw value about 278).

So a panel on which motion detection is off in Brilliant's settings (`trigger_screen` and
`trigger_screen_off` 0, as on that i350) reports no motion at all. On an i350
(`hardware_peripheral.soc` = 2; 1 is the i.MX6 in Brilliant's `SoC` enum, not read on one, and
such a panel is left as it was until this has been checked there) `ha-kiosk-bridge` therefore
holds `enable_pir_motion_score` on, writing it again every two minutes (`MotionDetection` in
`ha-kiosk-bridge.py`). It does so too where
Brilliant has a detector on: movement is reported there, but not how strong it is, which
`MOTION_SHOWS=screensaver_then_kiosk` goes by. It changes none of Brilliant's settings; once the bridge stops, Brilliant clears the switch itself.
Brilliant's own services (motion-triggered scenes, its intrusion alert) see the movement too, as
on any panel with its motion detection on. The bridge (motion wake) and `ha-kiosk-mqtt` (the `motion` sensor) read
`movement_detected`; Brilliant's own screen-on decision, visible in the shadow backlight files
(section 3), is only a fallback for motion wake.

`pir_motion_score` and `movement_detected` over time, recorded on that i350 in a room 6 feet
wide (bus change notifications, about one a second while the value changes):

| Movement | `pir_motion_score` | `movement_detected` |
|---|---|---|
| A small movement about 4 feet away | 22 | 1 for 4 s |
| Walking in to stand 3 feet away | 56, then 100 for 4 s, 76, 51, 23 | 1 for 9 s |
| Standing still there | no change | 0 |
| The step from 3 feet to 1 foot | 23, then 41 for 4 s, 20 | 1 for 8 s |
| Standing still 1 foot away | no change | 0 |
| Walking away | 42, 66, then 81 for 3 s, 27 | 1 for 6 s |
| Two movements nobody noted | 77, then 100 for 5 s, 80, 52, 35, 19; and 76, then 97 for 3 s, 81, 24 | 1 for 12 s each |

So the score says how much someone moves, not how close they are. Someone standing still is
not seen at any distance; walking reads 56–100 within a second or two and falls back over
about 5 s; small movements read 20–41; one movement keeps `movement_detected` at 1 for 4–12 s.
There is no proximity or distance variable. While `movement_detected` is 1, `ha-kiosk-bridge`
passes both on about once a second in `/run/ha-kiosk-shadow/presence` (`<stamp> <seconds of
unbroken movement> <scores, newest first>`, `-` where the score is not being recorded) for
`IDLE_BRIGHTNESS` and `MOTION_SHOWS`. These are recordings of the sensor only: the display
service has not been run with them on a panel. Not measured on an i.MX6, where the score is
recorded only if something else has `enable_pir_motion_score` on.

* **Touch**: Synaptics DSX (`dsx-i2c`, I2C bus 0 `0-0020`), events on `/dev/input/event0` (the kiosk reads it for wake-on-touch; to wake the screen from
  software it writes one sync event to it and rewrites `/run/ha-kiosk-display/wake`, which the display service checks every 1 to 2 s).
* **No physical slider on single-gang panels** (two- and three-gang panels expose their sliders
  as `brilliant_captouch` input slots; see the manual's dimming section): `brilliant_captouch` (I2C bus 1, `1-000a`) has no driver
  bound ("waiting for supplier") and `hardware_peripheral` reports `num_cap_touch_sliders = 0`.
  Dimming is done on the touchscreen (Synaptics DSX, 720×1280, **10 touch points**).
* **Wired load** (`gangbox_peripheral_0`; more gangboxes appear as `gangbox_peripheral_N`): `on`,
  `intensity` (0–1000; 0 to `max_intensity_value`, 1000 when absent; missing on some on/off loads, #31), `power` (**deciwatts**,
  read-only: a 24 W load read 134 at about 60 % and 172 higher up, i.e. 13.4 W and 17.2 W;
  Brilliant pushes changes only above a threshold), `temperature`, `dimmable`,
  `minimum_dim_level`, `maximum_dim_level`, `dimming_edge`, `min_dim_level_calibration_status`
  (0 idle, 1 running, 2 success), `brightness_curve`, `display_name`. Writing `on`/`intensity` over
  the bus switches/dims it immediately (verified); `ha-kiosk-bridge.py` exposes this to the UI and
  MQTT.

---

## 3. Screen Behavior & Power Management

* **Kernel controls**: `/sys/class/backlight/backlight_lcd/brightness` (0–15),
  `bl_power` (0 on, 4 off), `/sys/class/graphics/fb0/blank` (write-only here).
* **Two owners, by design**: Brilliant's `hardware_peripheral` (in `message_bus.service`) still runs
  its own screen logic: `screen_on`, `screen_brightness`, and motion/idle screen-off. Left alone, it
  blanked `fb0` and zeroed the backlight behind the kiosk, so the screen stayed black after a touch.
  A `message_bus` drop-in (the header in `systemd/message_bus-ha-kiosk.conf`, plus one `BindPaths` line that
  `install-local.sh` writes for each of those files the panel has, at its real sysfs path) bind-mounts dummy files from
  `/run/ha-kiosk-shadow/` (created by `systemd/ha-kiosk-tmpfiles.conf`) over those three sysfs files **for the Brilliant services only**.
  `ha-kiosk-display.sh` owns the real ones, and reads the dummies as a motion signal: Brilliant
  turning *its* screen on means someone walked up (`MOTION_WAKE`).
* **Rendering**: Qt `eglfs` + `eglfs_viv` on the Vivante GC880, straight to `/dev/fb0`
  (no X11/Wayland). Framebuffer is 720×1280, virtual 720×3840 (three buffers).
* **Display states** (`/run/ha-kiosk-display/state`):
  * `awake`: `DAY_LEVEL` (15), CPU governor `performance`.
  * `photos`: screensaver at `PHOTO_LEVEL` (12) after `IDLE_DIM_SECS` (300 s), CPU `schedutil`.
  * `dim`: `DIM_LEVEL` (4) when `SCREENSAVER=0`.
  * `asleep`: backlight off from `SLEEP_START` to `SLEEP_END` (21:00–06:30; unless
    `NIGHT_IDLE_BRIGHTNESS` is above 0), CPU `powersave`;
    a touch wakes it for `NIGHT_WAKE_SECS` (180 s). Also the idle screen by day with
    `IDLE_BRIGHTNESS=0`. With `NIGHT_SOURCE=entity` the night is a Home Assistant entity
    instead (`NIGHT_ENTITY`: `on` = night, `off` = day): the bridge asks Home Assistant for it
    every 15 s and writes `/run/ha-kiosk-shadow/night`, and the display service goes back to
    the two times whenever that is older than 120 s or neither `on` nor `off`.
  * `NIGHT_TINT=1`: while it is night the display service keeps `/run/ha-kiosk-display/night`
    at `1`, and the native UI then draws everything through a layer with one colour matrix
    (`native/main.qml`, the `scene` item): red = (1 − s) × red + s × brightness, green and
    blue × (1 − s), with s = `NIGHT_TINT_STRENGTH` / 100. Without the tint there is no layer.
  * Motion wakes the screen from `photos`/`dim` (`MOTION_WAKE=day`, or `always` / `off`). What
    it brings up is `MOTION_SHOWS`: the kiosk UI (`awake`, for `IDLE_DIM_SECS`), or first the
    screensaver (`photos`), which goes back
    `SCREENSAVER_SECS` after the last movement. By day it also follows the kiosk UI for that time. `IDLE_BRIGHTNESS` below 100 shows the idle `photos`/`dim` at that share of the
    backlight, never above its own level (mark file `/run/ha-kiosk-display/dimmed`), and 0 makes it `asleep`. The night has its own
    of these: `NIGHT_LEVEL` (as by day), `NIGHT_WAKE_SECS`, `NIGHT_SCREENSAVER_SECS` (0), `NIGHT_IDLE_BRIGHTNESS` (0),
    `NIGHT_MOTION_SHOWS`, and `NIGHT_PHOTO_LEVEL` (`take_hour` in `ha-kiosk-display.sh`).
  * What puts the screen in each state, and its CPU governor (`CPU_AWAKE_GOV`, `CPU_IDLE_GOV`,
    `CPU_SLEEP_GOV`; defaults from `ha-kiosk-display.sh`):

    | State | Backlight | CPU governor | When |
    |---|---|---|---|
    | `awake` | `DAY_LEVEL` (15) or the smart-dim level | `CPU_AWAKE_GOV` (`performance`) | Touched within `IDLE_DIM_SECS` (300 s), or `NIGHT_WAKE_SECS` (180 s) at night |
    | `photos` | `PHOTO_LEVEL` (12) or the smart-dim level | `CPU_IDLE_GOV` (`schedutil`) | Idle by day with `SCREENSAVER=1` |
    | `dim` | `DIM_LEVEL` (4) | `CPU_IDLE_GOV` | Idle by day with `SCREENSAVER=0` |
    | `asleep` | 0, `bl_power` 4 | `CPU_SLEEP_GOV` (`powersave`) | `SLEEP_START`–`SLEEP_END` (21:00–06:30) with `NIGHT_MODE=1`; idle by day with `IDLE_BRIGHTNESS=0` |

    The schedule is re-checked about every 30 s while idle.

---

## 4. Microphone & Audio System

* **ALSA Sound Cards** (`/proc/asound/cards`):
  * **Card 1 (`soundplayback`)**: `simple-card - sound-playback` (internal amplifier / speaker).
  * **Card 2 (`soundcapture`)**: `simple-card - sound-capture` (onboard microphone array).
  * **Card 0 (`Loopback`)**: ALSA virtual loopback device.
* **Audio Processing & Voice Stack**:
  * Voice daemon (`voice.ini`) runs in Python via uWSGI vassal with Alexa Voice Service & Pryon Lite wake word engine (`pryon_lite-2.14.0`).
  * DSnoop device: `dsnoop_48000` (48 kHz capture).
  * Acoustic Echo Cancellation (AEC): Input delay `-100ms`, recommended capture latency `0.12s`, playback latency `0.16s`.
* **Shared use** (verified): Brilliant's Alexa `voice` daemon keeps running; the kiosk's voice
  satellite, intercom and Capture open the ALSA `default` capture device (`dsnoop`) and play
  through `dmix_filtered`, alongside it. Opening `hw:2,0` directly would conflict with the daemon.

---

## 5. Core Services & IPC Architecture

Brilliant's daemons talk **Apache Thrift over Unix domain sockets** (and to Brilliant's cloud over a websocket). The schemas (`ttypes.py`) are readable Python; the bus client itself (`bus/message_bus*.so`, `lib/…`) is compiled, so this project wrote its own client, `tools/brilliant_bus.py` (section 6):

* **Socket Hub**: `/var/run/brilliant/server_socket` (message bus server socket).
* **Zygote Fork Server**: `/var/run/brilliant/fork_server.socket` (uWSGI Emperor manages vassals under `/var/run/brilliant/processes/`).
* **Hardware UART Bridges**:
  * Faceplate Slider: `/dev/faceplate_uart` (`faceplate_peripheral.ini`).
  * Gangbox Relay & Dimmer: `/dev/gangbox_uart0`, `/dev/gangbox_uart1` (`gangbox_peripherals.ini`).
* **Data Models & RPC Definitions**:
  * Python Thrift schemas in `/data/switch-embedded/env/lib/python3.10/site-packages/thrift_types/`.
    Besides the modules below there are `protocol` (the bus envelope), `message_bus`
    (`MessageBusService`), `shelly` (BLE readings), `crypto` (`PublicKey`, `EncryptedMessage`, used
    for alarm disarm) and `security_system` (`SystemMode`).
  * Key modules:
    * `hardware/ttypes.py`: Relays, gangbox state, firmware update statuses.
    * `device_metrics/ttypes.py`: Telemetry, uptime, health metrics.
    * `peripheral_interfaces/`: Protocol specifications for lights, motion, and switches.

* **Variable store**: `/var/brilliant/<device-id>.history/<n>/20200923` is a base64 Thrift log of
  every peripheral's variables (`screen_on`, `lux`, `movement_detected`, temperatures, volumes…).
  It is a convenient read-only view of the bus. Treat it as sensitive: it also holds pairing data.
* **Serialisation**: `lib.serialization` (`serialize`/`deserialize`, default
  `SerializationProtocol.BASE64_THRIFT_BINARY`), importable from `/data/switch-embedded` with
  Brilliant's Python `env/bin/python` (verified; all kiosk bus code imports it this way).

`/data/switch-embedded` is part of the OSTree image and is replaced by updates: change behaviour
with systemd drop-ins and files under `/etc` and `/var` (as the display drop-in does), never by
editing `/data`.

---

## 6. Message Bus API (worked out from the Thrift definitions; verified on the panel)

Everything below comes from the readable `thrift_types` definitions and public class signatures,
and was confirmed with live read calls. `tools/brilliant_bus.py` implements it
(CLI: `list`, `get`, `watch`, `set`; class `Bus`), and is used by `kiosk/ha-kiosk-bridge.py` and
`kiosk/ha-kiosk-mqtt.py` on the panel. It is reproduced in `pybrilliantkiosk.bus` (an identity
script run over SSH, and command/parse helpers for the CLI).

**Transport**: Unix socket `/var/run/brilliant/server_socket`. One message per line: base64 of a
Thrift-binary `thrift_types.protocol.ttypes.Message` (Brilliant's `lib.serialization` default,
`SerializationProtocol.BASE64_THRIFT_BINARY`), newline terminated. The clients use a 10 s socket
timeout.

**Message**: `Message(message_type, sequence_number, body_union)`, with `MessageType`
`REQUEST=0`, `RESPONSE=1`, `HELLO=2`, and `body_union` one of `request`, `response`, `hello`. Sequence numbers are per client and increasing.

**Handshake**: the client speaks first with `Hello(name=<your peer name>, aliases=[])`. The bus answers
`Hello(name='message_bus', domain=<this panel's device id>)`. The `domain` is how every kiosk
component learns the device id; the Home Assistant integration identifies a panel by it
(`brilliant_<first 12 characters>`), using only Brilliant's Python and libraries, so it works on a
stock panel without any kiosk file.

**Calls**: `Request(command=<method>, args_serialized=serialize(<method>_args), is_oneway=False)`.
The `Response` has `status` (`StatusResponse`, `StatusCode` 0 = ok) and
`result_serialized` (`<method>_result`, value in `.success`; `status_code` 0 = ok, else `error_msg`). `<method>_args`
and `<method>_result` are the generated classes on `thrift_types.message_bus.MessageBusService`.
Other message types may arrive before the response and are skipped.

`MessageBusService` methods:

| Method | Use |
|---|---|
| `get_all()`, `get_device(device_id)` | Every peripheral and variable |
| `get_peripheral(device_id, peripheral_name)` | One peripheral's variables (`name`, `value` as string, `timestamp`, `externally_settable`) |
| `set_variables_request(device_id, peripheral_name, variables, last_set_timestamps)` | Change variables. **Check-and-set**: pass each variable's current `timestamp`, or it fails with "timestamp stale". Only `externally_settable` variables. |
| `subscribe(subscription_request)` | Change notifications (`SubscriptionRequest(device_id, peripheral_type, peripheral_id_glob)`) |
| `register_peripheral`, `update_peripheral_status`, `set_updated_variables`, `delete_peripheral`, `register_virtual_device`, `set_home_id`, `handle_notification` | Used by peripherals themselves; don't call these |

Besides the panel's own id, the bridge reads `ring_virtual_device`, `schlage` and
`configuration_virtual_device` with `get_device`. `set_variables_request` returns
`modified_variables` (`variable_name`, `variable.value`) and is used for the wired load on this
panel and, cross-device, for Schlage locks and the Ring alarm. The kiosk does not use `get_all()`
(`watch` re-reads every second). `ha-kiosk-bridge` uses `subscribe` for one thing, movement (`Bus.changes`, on a connection
of its own): the bus then sends `handle_notification` requests (one-way, no answer is due) with only the variables that
changed. On both generations one arrived about 10 ms after the change. Everything else it polls.

**Peripheral types** seen in `peripheral_type` (from the Thrift enum, used by the bridge): 1 lock,
2 doorbell, 59 camera, 89 security system.

**Peripherals on a panel** (24): `hardware_peripheral`, `faceplate_peripheral`,
`gangbox_peripheral_0` (the wired load), `motion_detection_config_peripheral`, `switch_ui`,
`voice_peripheral`, `homekit_peripheral`, `wifi_peripheral`, `art_config_peripheral` (`display_name` holds the
room name, e.g. "Kitchen"), `ble_peripheral` (Shelly BLE readings, `shelly_sensor_readings` as
base64 Thrift `ShellySensorReadings`), and others (`gangbox_peripheral_N` for more gangboxes).
Variables the kiosk reads for MQTT: `hardware_peripheral.cpu_temperature`,
`current_release_tag` (firmware), `homekit_peripheral.paired`, `adk_enabled`.

**Integration ownership.** `configuration_virtual_device` has peripherals such as
`ring_configuration` and `schlage_configuration` whose `owner` variable is the device id of the
panel hosting that integration; the bridge publishes Ring and lock state to MQTT only from that
panel (verified in use).

**Findings from live calls**

* With the stock UI gone, `faceplate_peripheral` has `enable_lux`, `enable_pir_motion_score` and
  `enable_screen_motion_detection` all at 0. The faceplate is still polled for motion (`gmot`).
* Setting `enable_lux=1` works (the faceplate service then polls `glux`), but the faceplate answers
  **0 lux** even with the room lit. These faceplates have no usable light sensor, so it was set back
  to 0. Smart dimming therefore uses HA (see README).
* `hardware_peripheral.camera_on` is read-only. Turning the camera on also lights its red privacy
  LED, so it isn't used for light metering.
* `motion_detection_config_peripheral`: `trigger_screen=1`, `trigger_screen_off=1`,
  `trigger_screen_off_timeout_sec=600`. This is Brilliant's own screen-off logic, now fenced off by
  the display drop-in.
* A malformed client is logged and dropped by the bus ("Exception in triage process"), with no effect
  on the other peripherals.
* The bus restarts (and is unreachable for one to two minutes) whenever the kiosk is switched on
  or off, because `install-local.sh` restarts `message_bus` when the display drop-in changes.

Writes (`set`) change Brilliant's own settings; the same bus drives the wall switch. Use with care.
