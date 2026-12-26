# Changelog

All notable changes to brilliant-ha-kiosk. There are two channels (see the README's
[Releases](README.md#releases) section):

- **Stable:** tagged `vX.Y.Z` releases. The newest is marked *Latest* on GitHub.
- **Nightly:** the `nightly` branch, built each night into a `nightly-YYYYMMDD` prerelease when it
  changed. New work, including integrations with other services, lands here first.

## Unreleased (nightly)

Available in the newest [nightly prerelease](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases?q=nightly&expanded=true).
These changes will be part of the next stable release.

### Added
- **Support for the i350 panels** (MediaTek, 64-bit, hostname `brilliant-i350`), next to the i.MX6 ones. The kiosk
  finds each panel's screen, touchscreen, backlight, camera and video decoder instead of assuming the i.MX6 layout;
  an i.MX6 panel keeps the paths and pipelines it had. `*_LEVEL` settings stay 0–15 on both. In use on seven i350
  panels with two and three gangs (Brilliant OS v26.12.02.1). Not tried there: speech through the voice satellite and
  the intercom, and web mode (`KIOSK_MODE=web`).
- **The rest of the panel's settings as Home Assistant entities** (with MQTT): screensaver and brightness times and
  levels, motion wake mode, stock art, capture, live view, voice satellite, intercom, the slider strips, the light
  sensor, the photo folder and more. Each change is checked on the panel and restarts only the service that reads it;
  **Last settings change** says what became of it. `ALLOW_MIC` and `ALLOW_CAMERA` still win, and the connection
  settings cannot be set this way. With nothing set, a panel behaves as before.
- **A page for all panels in Home Assistant** (`homeassistant/brilliant-kiosk-manager.js`, optional): every panel
  drawn as the switch on the wall, with its state, its lights and strips, and a camera picture that opens the live
  view. From there, a **settings page** for each panel, with a copy to other panels, and an **Appearance page** with a
  preview of the Home screen and **Save to…** for one or more panels.
- **Themes for the panel's screens** (`UI_THEME`): Default, which looks as before, Black, Monochrome, Midnight,
  Forest, Dusk, Light and Almond, or one of your own (`UI_STYLE`). Applies within seconds.
- **Live view of the panel's own camera in Home Assistant** (native UI, off by default: `CAPTURE_LIVE_VIEW=1` with
  `KIOSK_CAPTURE=1` and `CAPTURE_VIDEO=1`): MJPEG, or H.264 with the panel's microphone if wanted
  (`CAPTURE_LIVE_H264`, `CAPTURE_LIVE_AUDIO`), for the hosts in `CAPTURE_ALLOW` only and with a secret in the address.
  The camera is on only while someone watches, up to a time limit, and the panel shows a red bar with a **Stop**
  button for as long as it is (unless `CAPTURE_LIVE_NOTICE=0`). Pictures of the room for dashboards are a setting of
  their own (`CAPTURE_LIVE_STILL_SECS`). Plain HTTP on your network: see the manual, 2.11.
- **The panel camera adapts its colors to the light** (automatic white balance), and lifts the dark tones where the
  sensor's highest gain is not enough: live view, snapshots and clips. Under warm lamps they were yellow.
- **A light in Home Assistant for every wired load of a panel**, not only the first (**Wired light 2**, …, or your
  names from `LOAD_NAMES`), and local control for tiles of any of them (`LOAD_ENTITIES`). The existing "Wired light"
  keeps its entity, topics and name. A load that Brilliant runs always-on still gets no light.
- **A light in Home Assistant for each of Brilliant's switches without a screen.** The panels settle among themselves
  which of them serves it. `MESH_LIGHTS=off` keeps a panel out of it.
- **Gestures for a list of lights** (`GESTURE_LIGHTS`): the two-finger tap and dim act on wired loads and any Home
  Assistant light, dimmed together.
- **Night from a Home Assistant entity, and a red screen at night** (`NIGHT_SOURCE`, `NIGHT_ENTITY`, `NIGHT_TINT`).
  While the entity cannot be read, a panel goes by its own two times.
- **The idle screen can stay off or dimmed until someone moves** (`IDLE_BRIGHTNESS`), and motion can show the
  screensaver before, or instead of, the kiosk UI (`MOTION_SHOWS`, `MOTION_STAY_SCORE`, `MOTION_STRONG_SECS`).
- **Motion can end the photo screensaver** (#28). Set `MOTION_ENDS_SCREENSAVER=1` and walking up
  ends the screensaver as well as waking a dark screen. Motion in the first
  `MOTION_SCREENSAVER_GRACE` seconds (default 60) of the screensaver is ignored, so it still gets
  to show. Off by default: normally only a touch ends the screensaver. The panel's device in Home
  Assistant has a **Motion ends screensaver** switch for it.
- **The screensaver can show a color or a gradient instead of photos** (`STOCK_ART=color`, `SCREENSAVER_COLOR`). It
  takes the place of `STOCK_ART=off`: a panel set to that goes on showing your own photos, or black while it has none,
  and is changed to `fallback` once it has some.
- **The Capture and Security tabs can be taken off the screen** (`CAPTURE_HIDE_TAB`, `SECURITY_HIDE_TAB`) while the
  live view, the alarm's status on Home and the doorbell pop-up stay.
- **Disable firmware updates (experimental)** switch in Home Assistant for Brilliant's own updater. The choice outlives
  the kiosk: uninstalling asks whether to turn updates on again (`--firmware-updates on|keep`).
- **Panel generation** sensor (`i350` or `i.MX6`), with the panel's model, gangs and dashboard as attributes.

### Changed
- **The older settings entities answer like the new ones.** Entities, names, topics and values are unchanged. A value
  they cannot use is refused instead of dropped without a word, a command for the value the panel has already restarts
  nothing, and a **retained** MQTT command is ignored, where it used to be applied at every reconnect. The wired
  lights still take a retained command.
- **Privacy and security settings with a slip in them lock instead of opening.** `ALLOW_MIC=locked` or
  `SECURITY_ACCESS=veiw` used to count as open. The install now refuses such a value; a panel that has one already
  keeps the microphone or camera locked, and shows the alarm and locks without controls.
- **Dashboard buttons keep all their targets** (areas, devices, several entities) and ask for a second tap where the
  card has a confirmation, unlocks a lock or moves a garage door or gate.
- The two-finger tap switches all loads in `LOAD_ENTITIES`, where that new setting is used. With one load it is as before.
- A tap beside the clock opens the weather page also with `WEATHER_FX=off`.
- The **Motion** sensor also reports on a panel whose first load is always-on.

### Fixed
- **Panels no longer drop their connection again and again after a restart of Home Assistant** ("Client unable to
  keep up with pending messages"). A panel now follows entities with `subscribe_entities`: what its screens show
  first, the rest in groups.
- **Music page: hidden pages no longer fetch artwork** at each reconnect.
- i.MX6 panels: scrolling and taps were slow (about 7 frames a second) where Brilliant's app had left the graphics
  chip at 1/16 of its speed. The display service now sets the speed with the screen's state.
- **Motion wake `always` could not be chosen from Home Assistant**, and the **Motion wake** switch replaced an
  `always` from the settings file with `day`. **Motion wake mode** has all three choices, and the switch keeps `always`.
- **An install no longer carries on when Brilliant's `message_bus` fails to restart** with the display drop-in. The
  drop-in is removed again and the install stops with that error.
- **A failed update gives the old settings back**, not only the old version, also when the installer hangs or the disk
  is full. An uninstall after which Brilliant's screen does not start says so and keeps the tool.
- **A home with more than one Ring alarm base station shows one alarm**: the one that reports a mode, not whichever
  was read last.
- **The doorbell pop-up, alarm and locks work without MQTT**: they waited for it to start.
- **The pause after wrong alarm codes counts a code when it is sent**, not 20 s later.
- **A retained MQTT command no longer starts a microphone or the camera** at every reconnect. Letting go of the
  intercom's button always ends it, and the button is there with another `INTERCOM_PORT`.
- A cancelled video clip is discarded; it was reported as an error.
- A panel whose touchscreen cannot be read stays awake as set, looks for it again and says so in the log.
- One damaged character in the settings from Home Assistant no longer makes all of them count for nothing.
- Photos whose names differ only in characters a file name cannot have (Japanese names, for example) no longer
  replace each other, and a photo replaced under the same name is fetched again. Photos already on a panel are kept.
- A touch strip falls back to the wired circuit when its bulbs drop off the network.
- Smart dimming works without the sun entity. No swap file is made where it would fill the panel's storage.
- **SSH guard: a key given without a line end is installed too.** A panel that has the guard gets this when
  **Install SSH guard** runs again.
- **Integration: the `logs` action and the diagnostics download hide more secrets** (quoted values, `Basic` logins,
  the login in an address, and settings that name rooms or entities).
- **Integration: a new address, password or host key no longer depends on a reload that Home Assistant is about to
  drop.**
- Docs: port 8554 on a panel is Brilliant's audio intercom, not a camera server.
- **Installs no longer fail with "UI never reported in" when the first switch is on/off only**
  ([#31](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/31)). Such a load has `on` but no
  `intensity` variable, and the bridge kept retrying to read it instead of starting its local
  server. It is now controlled as an on/off load, and Home Assistant gets a **Wired light**
  without brightness. Any other load the bridge can't make sense of no longer holds up the start.
- **Light tiles for on/off lights no longer show a brightness bar or percentage** (#31).
- **The full-screen weather page loads its forecast again** (#31). It asked for the forecast before
  its weather entity was set, so it stayed empty and Home Assistant logged "Entity ID is an invalid
  entity ID". The kiosk also never sends a forecast request without an entity now.

## [v1.7.3](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.7.3) — 2026-12-19 — Motion wake fix

The Brilliant Kiosk integration v0.5.5 installs it.

### Fixed
- **Motion wake works again without the kiosk's own MQTT**
  ([#28](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/28)). Since v1.7.1 the screen woke
  on motion only when `ha-kiosk-mqtt` was publishing the full panel; with `KIOSK_MQTT=kiosk`
  (alongside brilliant-mqtt), `KIOSK_MQTT=0`, no `MQTT_HOST`, a panel without a switchable load, or
  the broker down, nothing read the faceplate's motion detector and `MOTION_WAKE` almost never
  fired. The bridge now watches the detector itself on every panel.

### Added
- **Integration 0.5.4: MQTT broker port on the install form.** Installing the kiosk from Home
  Assistant now asks for the broker's port (default 1883) and writes it as `MQTT_PORT`
  ([#1](https://github.com/MikeI-Code/ha-brilliant-kiosk/issues/1)). On a panel that is already
  installed, set it with the `brilliant_kiosk.set_env` action.

## [v1.7.2](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.7.2) — 2026-12-06 — Screensaver fix

The Brilliant Kiosk integration v0.5.3 installs it.

### Fixed
- **The photo screensaver showed again.** Since v1.7.1 motion ended the screensaver, and
  Brilliant's screen motion detection fires every few seconds near a lit panel, so the screensaver
  was replaced by the dashboard within seconds. Motion now only wakes a dark or dimmed screen; a
  touch still ends the screensaver. Motion is also signalled when it starts, not on every poll.

## [v1.7.1](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.7.1) — 2026-12-03 — Motion wake, slider fixes, Ring suggestion

Bug fixes. The Brilliant Kiosk integration v0.5.1 ships alongside it with the Ring fix below.
Integration v0.5.2 (2026-12-03) only fixes Home Assistant's manifest and translation validation
(hassfest); it behaves the same as v0.5.1.

### Fixed
- **Ring live video is only suggested for working cameras, and can be dismissed
  ([#23](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/23)).** Integration v0.5.1 no
  longer counts Ring cameras that are set up but unavailable (common when only Ring chimes or the
  alarm are in use), and the repair now offers *Don't suggest this again*, which is remembered.
- **Slider strips keep toggling while Home Assistant reads a light as unknown
  ([#24](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/24)).** brilliant-mqtt holds a
  BLE-mesh light at `unknown` for 80 s after each command; a strip bound to one now trusts its own
  last command for up to 120 s instead of ignoring every tap after the first. Thanks @TeeHutchens.
- **Tapping a light or fan card's slider toggles it,** like the rest of the card. A tap on the
  slider used to do nothing (only a drag counted), so the panel's own light seemed not to turn on.
  Dragging still sets the level.
- **Motion wake and the Motion sensor now follow the faceplate directly ([#16](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/16)).**
  Both used to infer motion from Brilliant's own screen turning on. Once the kiosk owns the
  backlight, Brilliant writes its screen state into dummy files and decouples from reality, so that
  signal fired only rarely (about once an hour) — walking up to a panel often failed to wake it, and
  the Motion binary sensor stayed off. The bridge/MQTT now reads the faceplate's `movement_detected`
  from the message bus and `ha-kiosk-display` wakes on it, so motion wake and the Motion sensor are
  responsive again. Tested on Brilliant OS v26.11.18.1.
- **Screensaver photos from phones are no longer shown sideways.** The slideshow now applies the
  EXIF orientation stored in the photo, so portrait pictures (uploaded to Home Assistant or copied
  from `.private/photos`) are rotated the right way up. Photos without orientation metadata are
  unchanged.

## [v1.7.0](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.7.0) — 2026-12-02 — Ring live video, larger text

Ring cameras get fresh pictures and live video through the ring-mqtt add-on, which the Brilliant
Kiosk integration (v0.5.0) offers to install and sign in. Text can be made larger for reading
from across the room. Needs pybrilliantkiosk 0.1.8 for the integration's new settings.

### Added
- **Larger text option** (`TEXT_SCALE`, #19): `1.0` (default), `1.15`, `1.25` or `1.5` (anything
  0.8 to 1.6) enlarges tile names and states, section headings, button labels and the tab bar.
  The clock, header temperature and screensaver keep their size. Set it in `kiosk.env` or from the
  panel's new **Text size** select in Home Assistant (MQTT), which applies within a few seconds. Tiles and the tab bar grow with the text so it is not clipped.
- **Icon-only tabs** (`TAB_LABELS=auto|on|off`): at text size 1.25 and up the tab bar shows icons
  only by default (`auto`); `on` keeps the names. Also the panel's **Tab names** select in HA.
- At text size 1.25 and up the Security tab and alarm keypad use shorter wording ("Home"/"Away"
  buttons, no tap hints or repeated alarm name) so they are not crowded.
- **Optional SSH guard: keeps a panel reachable over SSH across Brilliant firmware updates.**
  Brilliant's updates can reset the panel's "Root SSH Login" state and lock out an administrator;
  the guard re-asserts it on every boot from assets kept in `/var/lib/ha-ssh-guard`, which updates
  do not touch. It is opt-in and separate from the kiosk UI, installs its own fail-safe systemd
  unit and timer, and does nothing until you enable it. Install it from Home Assistant with the new
  admin actions **Install SSH guard** / **Remove SSH guard** (`brilliant_kiosk.install_ssh_guard`,
  `brilliant_kiosk.remove_ssh_guard`), optionally supplying a public key for key-based root login,
  or with `scripts/install-ssh-guard.sh` from a checkout. See `docs/ssh-guard.md`.

### Changed
- **A kiosk release the integration cannot install is no longer offered.** A new stable release
  used to show up as an update on every panel and then fail to install, because each version of the
  Home Assistant integration only installs releases it has verified. The panel's update entity now
  offers only releases the installed integration can install. When a newer stable release exists
  that it cannot verify yet, Home Assistant shows one repair notice ("needs a newer version of this
  integration"); its fix updates the Brilliant Kiosk integration through the Marketplace (restart
  Home Assistant afterwards), or says that no integration update is available yet.

### Security
- The HA token and `kiosk.env` are now written to `/etc/ha-kiosk` atomically with mode 600 from the
  start (previously copied, then `chmod`ed). The saved copies never reuse a leftover temp file.
- The manual recommends a dedicated **non-administrator**, local-only Home Assistant user for the
  panels, and documents token rotation and revocation. `publish_layout.py` creates the Panel Layout
  dashboard readable by non-admins (`--require-admin` keeps the old behaviour).

- **Ring cameras: fresh pictures and live video.** With the ring-mqtt add-on (the Brilliant
  Kiosk integration offers to install and sign it in), camera tiles and the doorbell screen use its
  fresh stills and the doorbell screen plays its live stream. Without it, an old Ring picture now
  shows its age ("From yesterday 4:31 PM") instead of passing for live.

### Fixed
- Sensor tiles no longer round text states that start with a number: "10:09 PM Today" showed
  as "10" (#22). Only a state that is wholly a number is rounded.

## [v1.6.0](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.6.0) — 2026-11-22 — Physical slider strips, Home Assistant 2026.10

Two- and three-gang panels get their physical slider strips back, each driving a wired load or a
Home Assistant light. The Home Assistant integration now needs Home Assistant 2026.10.4 or newer
(library pybrilliantkiosk 0.1.6).

### Added
- **Physical slider strips on two- and three-gang panels** (thanks @KD-DC and @mjn138). Tap to
  toggle, slide to dim. Each strip can drive one of the panel's wired loads (works with Home
  Assistant offline) or a Home Assistant light: `SLIDER_TARGET_<n>` in `kiosk.env`, plus optional
  `SLIDER_GANG_<n>`, `SLIDER_FEED_<n>` and `SLIDER_SLOTS`. See the manual's dimming section. This
  replaces the earlier bridge-based slider experiment; `SLIDER_TARGET_<n>=light.*` settings keep
  working, and `SLIDER_DEBUG` is no longer used (`journalctl -u ha-kiosk-sliders` instead).

### Changed
- **Home Assistant integration: requires Home Assistant 2026.10.4 or newer.** Home Assistant 2026.10
  replaced voluptuous with its own validation library for config flows and services, renamed
  the device link `via_device` to `via_device_id`, and deprecated the old device lookups. The
  integration was moved to these APIs and its tests now run on 2026.10.4; older versions are no
  longer supported. Behaviour is unchanged: the panel's device is still linked to its MQTT device.
- Music grouping: a room Home Assistant can't reach shows "· offline", and tapping it explains
  that it can't be removed until it's back. If a removed room is still in the group six seconds
  later, the panel says so instead of leaving it ticked with no explanation.
- A load running always-on is no longer offered to HA as a "Wired light", and the bridge no
  longer waits for a dimmer that isn't there.

### Fixed
- **The bridge no longer drops its message-bus connection when the bus answers with an error**
  (Brilliant OS v26.11.18.1 answers `get_device` for a device that doesn't exist, such as
  `schlage` when no Schlage lock is linked, with an error instead of an empty result). The bridge
  treated that as a dead connection and reconnected every 5 s under the same name, which the bus
  refused (`NameInUseError: Cannot rebind name ...ha_kiosk_bridge`) and which could leave the
  wired load uncontrollable (#10).
- **Installs no longer fail with "UI never reported in" when the first switch is always-on.**
  On some panels an always-on (smart bulb) load keeps its `gangbox_peripheral_N` peripheral but
  loses the `on` and `intensity` variables. The bridge kept retrying to read that load for 150 s
  before it started its local server, so the screen's heartbeat never arrived and
  `ha-kiosk-setup` restored Brilliant's UI. Such a load is now treated like a missing one: local
  load control is off, no "Wired light" is offered to HA, and the bridge starts at once.

## [v1.5.0](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.5.0) — 2026-11-10 — Home Assistant integration, animated sky, weather page

Manage panels from Home Assistant with the new **Brilliant Kiosk** integration (install it from
the Marketplace: [MikeI-Code/ha-brilliant-kiosk](https://github.com/MikeI-Code/ha-brilliant-kiosk)).

### New

- **Home Assistant: panels are named after their room.** The integration named each panel
  "Brilliant panel <IP>", so panels could not be told apart. A panel is now "<room> Brilliant
  kiosk" (Brilliant's own room name, read from the stock message bus), or "Brilliant kiosk <IP>"
  when no room is set. Existing entries are renamed once at setup unless you named them yourself;
  entity ids stay. Discovery from MQTT now fills in the panel's address: the kiosk publishes
  retained `<base>/discovery` (state, LAN address, device id, room) next to `kiosk_state`, which
  is unchanged. The kiosk side reaches a panel with the next nightly install. Library
  `pybrilliantkiosk` 0.1.3 (`Panel.identity()`).
- **Home Assistant integration `brilliant_kiosk`** (custom integration, nightly; library
  `pybrilliantkiosk` 0.1.3). Health and install state, settings, logs, bus variables and kiosk
  updates of each panel over SSH, with host key pinning. A panel is identified by Brilliant's own
  device id, read from the stock firmware; a first install from Home Assistant keeps every
  setting of the bundle (including `WEATHER_FX`). See
  [docs/home-assistant-integration.md](docs/home-assistant-integration.md).
- **Admin helper, phase 1** (in progress). `lib/pybrilliantkiosk`, a typed async library for panel
  health, kiosk.env, services, logs, Brilliant bus variables, version installs and GitHub releases.
  The Home Assistant integration builds on it (spec: docs/admin-helper-spec.md).
- **Animated sky on Home** (beta). The clock and weather sit on a sky that follows the condition
  and the sun (dawn, day, dusk, night), with rain, snow, drifting clouds, fog, wind-blown leaves,
  stars, the sun or the moon, and lightning flashes. Drag a finger across it to blow the rain
  or snow aside; waking the screen gives a short flourish. `WEATHER_FX=off|sky|full` in
  `kiosk.env` (default `sky`, which keeps the colours without motion; `full` is opt-in).
- **Tap a day in the weather forecast** to expand its day and night detail in place: condition,
  high/low, rain chance and amount, wind, humidity, UV, and the written forecast where the
  integration provides one (NWS does). Tap again to collapse.
- **Full-screen weather page.** Tap the sky: wind (speed and direction), humidity, pressure,
  visibility, sunrise and sunset, day length, moon phase, a 24-hour temperature and rain-chance
  chart (drag along it to preview each hour's sky), and a 7-day forecast with highs, lows and
  rain chances.
- **Weather note** under the temperature, worked out on the panel from the hourly forecast:
  "Rain until about 3 PM", "Snow from 1 PM".
- Works with weather integrations that have no daily forecast (such as the National Weather
  Service): the daily view is built from the day/night forecast.

### Changed

- `WEATHER_FX` now defaults to `sky` when `kiosk.env` does not set it (it was `full`, which costs
  about one CPU core in bad weather and heats the panel). `full` stays available: set
  `WEATHER_FX=full`.

### Fixed

- Disabling, uninstalling or purging the kiosk now withdraws the retained Home Assistant MQTT
  discovery configs it published, so its entities no longer linger as unavailable. The services
  (bridge, voice, intercom, capture) record each config topic in
  `/var/lib/ha-kiosk/mqtt-discovery-topics`; `ha-kiosk-setup` clears exactly those, whatever the
  mode, features or `MQTT_DISCOVERY_PREFIX`, and never entities of another integration in
  `KIOSK_MQTT=kiosk` mode.
- Every Python reader of `kiosk.env` and `overrides.env` now uses the rules of `ha-kiosk-setup`
  (new shared `ha-kiosk-common.py`). The bridge's security settings and photo sync and the ambient
  script used simpler parsers that cut values at `#` or kept unsafe lines; a value like
  `SECURITY_DEVICES` or an `HA_URL` with a `#` is now read as written.
- **Home Assistant integration, review round 5** (library `pybrilliantkiosk` 0.1.2): a timed-out SSH
  command no longer leaves its process (and the setup lock) running on the panel; updates and
  `install_version` refuse a panel without the kiosk; the actions are for administrators only and
  `set_env` refuses `KIOSK_MQTT` and `MQTT_DEVICE_ID`; the `logs` output is redacted; MQTT discovery
  offers running kiosks only; the SSH port is configurable; the MQTT provider option is compared
  with the panel on every poll; an unfixable settings-drift repair says how to fix it on the panel;
  every workflow action is pinned to a commit SHA, with Dependabot updates.
- `ha-kiosk-setup` now accepts `WEATHER_FX` (it rejected the animated-sky setting the UI reads); the setting is documented in `config/kiosk.env.example`.
- Restarting the kiosk (for example after an install) no longer fills the screen with
  `ioctl ...: Bad file descriptor` text from Brilliant's boot splash.
- Forecast lookups that fail in the background no longer show a "Couldn't do that" message.
- `ha-kiosk-mqtt.py` wrote `overrides.env` unquoted, and `ha-kiosk-display.sh` sources that file as root. It now writes `KEY="value"` like `ha-kiosk-setup` does and refuses (and logs) keys and values with a quote, backslash, `$`, backtick or control character; unsafe lines already in the file are dropped on the next write.

### Project

- Nightly channel: `nightly` branch and nightly prerelease bundles (`.github/workflows/nightly.yml`).

## [v1.4.0](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.4.0) — 2026-11-07 — live camera video, zoom, safer installs

### New

- **Live camera video.** The full-screen camera view plays H.264 video on the panel's hardware video decoder, the same way Brilliant's own UI played Ring video. It starts in about 4 s and shows a LIVE badge. CuboAI cameras with the integration's *H.264 transcode* turned on are found automatically; add other H.264 RTSP cameras with `CAMERA_LIVE`. The panel cannot decode H.265.
- **Pinch to zoom.** Pinch or double-tap to zoom (up to 4×), drag to pan, double-tap to reset. Works on live video and on stills.
- **Safer installs with `ha-kiosk-setup`.** Every install checks the bundle's SHA-256, keeps the previous version, and waits for the screen to come up and connect to Home Assistant. If it doesn't, the panel rolls back by itself. Also: `reapply` after firmware updates, `disable`/`enable`, `rollback`, `uninstall`/`purge`, `status`, `diagnostics`, and `--detach` + `wait` for tools with SSH time limits.
- **Matching Home Assistant theme** (`ha/themes/brilliant-kiosk.yaml`) so HA's web UI and phone app share the panel's look.
- **`KIOSK_MQTT=kiosk`** mode for running alongside other panel integrations, with a retained `kiosk_state` topic.
- Reproducible release bundles with `release.json` (name, version, SHA-256, size).

### Fixed

- CuboAI camera tiles stayed blank: their stills only work while the stream runs, so the panel now keeps it awake while the tile is on screen.
- Clips uploaded by the Capture tab (`CAPTURE_UPLOAD=1`) no longer show up in the photo screensaver.

### Upgrading

`git pull`, then `scripts/install.sh all`. See docs/MANUAL.md (Cameras, section 8 Maintenance) and docs/INTEGRATION.md section 0.

## [v1.3.2](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.3.2) — 2026-11-06 — docs

Documentation only: no change to the software on the panels.

- **Clearer setup files.** The README and manual now describe each file in `.private/` by its job, using the same names everywhere:
  - `kiosk.env`: the settings for every panel.
  - `panelN.env`: only how to reach that panel (IP, password).
  - `panelN.kiosk.env` (optional): only what differs for that panel. Without it, the panel uses `kiosk.env` as is.
  - `<group>.group.env` (optional): settings for a group of panels.
- **New `config/panel.kiosk.env.example`:** a template for the optional per-panel file.
- **What an install does with your settings:** `install.sh` never changes your files in `.private/`. It replaces each panel's settings with a fresh combination of your files, keeping per-panel features. Choices made from Home Assistant switches, photos synced from HA, and the Security and capture state are kept. `install.sh all` both upgrades and re-applies settings.

Panels on v1.3.1 don't need reinstalling.

## [v1.3.1](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.3.1) — 2026-11-06

Multi-unit groundwork, privacy locks, and a few fixes.

### Multi-unit and rental properties ("lite groups")
- **Settings in three layers:** the whole property (`.private/kiosk.env`), a group such as a unit (`.private/<group>.group.env`, joined with `PANEL_GROUP=`), and the panel itself.
- **Intercom stays within a group:** panels only see and accept panels in their own group.
- **Security access per panel or group:** `SECURITY_ACCESS=control|view|off` and `SECURITY_DEVICES=` limit what the Security tab shows and allows. Requests are refused in the panel service too, not just hidden on screen. A doorbell press only wakes panels allowed to see that doorbell.
- **Microphone and camera locks:** `ALLOW_MIC=0` / `ALLOW_CAMERA=0`. A lock at any layer wins over the layers below it. The panel then never enables voice, the intercom microphone or capture for that device, and each service checks again at runtime. A new **Privacy** sensor in Home Assistant shows each panel's policy.
- The manual's new section **2.13** explains what this does and doesn't isolate. Shared Home Assistant has no per-entity permissions, so real tenant isolation still needs a Brilliant home, Home Assistant and network per unit.

### Easier with many panels
- `scripts/install.sh all` installs or updates every panel in `.private/` in one go.
- README: one shared setup for any number of panels, a clearer quick start (design the screens in HA; the starter-layout script is optional), and the Music tab described as what it is: one screen for any Home Assistant music player.

### Fixes
- The Music tab opens on this room's speaker (`ROOM_SPEAKERS`) instead of the first in the list, and returns to it after the panel goes back Home.

Nothing changes for single-home setups that don't use the new settings; each panel just gains the Privacy sensor showing `open`.

### Upgrading
Run `scripts/install.sh all` from an updated checkout, or unpack the bundle below on each panel and run `sh install-local.sh`. Your settings, token, layout and photos are kept.

## [v1.3.0](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.3.0) — 2026-11-06

The biggest release yet: a faster UI, voice and video capture for your own automations, a Security tab built on Brilliant's own Ring and Schlage integrations, and a new license.

### Faster
- **Smoother swiping and scrolling.** Only the pages on screen are drawn, there are no file reads mid-swipe, and sliders draw in fewer steps.

### Security tab (Ring Alarm, Schlage locks, Ring doorbells and cameras)
Uses Brilliant's own Ring and Schlage integrations, linked in the Brilliant app. Home Assistant's Ring integration has no Ring Alarm support; on a Brilliant panel you get it.
- **Alarm:** status, **Arm home / Arm away**, and **Disarm** with your code (encrypted for the alarm, never stored).
- **Locks:** lock with one tap, unlock with two.
- **Doorbells & cameras:** each Ring device as a camera tile; a doorbell press wakes the panel and shows that door full-screen.
- **Safety:** each control is checked against the firmware without touching the devices. If a Brilliant update changes something, only that control is switched off, with the reason on the panel and in a new **Security controls** sensor in Home Assistant. Disarms are confirmed, and repeated failures pause panel disarm.
- Home Assistant gets read-only status: alarm sensor, lock sensors and a doorbell event.
- See *How the alarm and lock control works* in the manual.

### Voice and video capture API (opt-in, off by default)
- `KIOSK_CAPTURE=1` adds a **Capture** screen; `CAPTURE_VIDEO=1` adds snapshots and short clips. Nothing listens all the time.
- Every clip fires a **Capture** event in Home Assistant with a short-lived link. `CAPTURE_UPLOAD=1` also puts it in **Media > My media**. HA can start recordings and send text replies to the screen.
- Build your own automations on it, for example sending a clip to an AI task. Manual section 2.11 has the full API.

### More
- **House thermostat controller** (`CLIMATE_CONTROLLER`): for setups where one entity, such as a Flair structure, drives the thermostats. Thermostat tiles then send mode and setpoint to the controller and the fan to the thermostat.
- **Camera tiles** for camera cards on your dashboards.
- **Why Brilliant hardware:** a new README section on what Brilliant's engineering, services and integrations add.

### License
From this release the project is licensed under the **Apache License 2.0** (see `LICENSE` and `NOTICE`). Releases before v1.3.0 were published under the MIT License, and copies of them keep those terms.

### Upgrading
Run `scripts/install.sh <panel>` for each panel from an updated checkout, or unpack the bundle below on the panel and run `sh install-local.sh`. Your settings, token, layout and photos are kept.

## [v1.2.1](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.2.1) — 2026-11-06

### Fixes

- **Group volume keeps your mix.** On the Music tab, the volume bar for a speaker group now moves every speaker together and keeps their balance. The panel remembers each speaker's share, so turning the group down to zero and back up restores the mix instead of setting every speaker to the same level.
- **A volume bar for each speaker in a group.** When speakers are grouped, each one gets its own bar under the group bar, so you can set them individually.
- **No "Bad file descriptor" text when the kiosk restarts.** Restarting the UI (for example after an update) no longer flashes error text on the screen. The kiosk is back within a couple of seconds, and uninstalling still hands the screen to Brilliant's own UI.

### Upgrading
Run `scripts/install.sh <panel>` for each panel from an updated checkout, or unpack the bundle below on the panel and run `sh install-local.sh`. Your settings, token, layout and photos are kept.

---
*Released under the MIT License. From v1.3.0 the project is licensed under Apache-2.0 (see NOTICE).*

## [v1.2.0](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.2.0) — 2026-11-06

A big step for the panel UI, plus groundwork for installing and managing the kiosk from other tools.

### A more dependable UI
- **Taps you can trust.** Brightness and volume bars change only on a real drag, so brushing a tile can't change a light; after you let go the bar stays where you left it until the device confirms. Taps work straight away while the screen is dimmed.
- **Feedback for every command.** A tile shows an amber outline while a command is on its way, and a short message explains when Home Assistant rejects one.
- **Clear connection status.** The banner says whether the panel is connecting, reconnecting (and for how long), or has a rejected token; pages fade while data is stale. The panel's own wired light keeps working offline.
- **No blank screens.** A missing or empty dashboard now says why and what to do.

### Easier to read
- Brighter secondary text, larger status text, sensor values and section titles.
- Tiles that are on get a warm tint across the whole card; unavailable devices say so.
- Plain thermostat modes ("Heat/Cool", "Heating") and bigger −/+ buttons.
- After 2 minutes idle the panel returns to Home and scrolls pages to the top; a soft fade hints when a page scrolls.

### More devices you can control
- **Covers and valves:** open, stop, close and position. Garage doors and gates need two taps.
- **Locks:** lock with one tap, unlock with two.
- **Fans and humidifiers:** on/off with a speed or humidity bar.
- **Numbers, dropdowns and buttons:** sliders or −/+, option chips, and tap-to-press.
- **Media:** only the buttons a player supports are shown; favourites show a loading state and highlight what you just started.

### Groundwork for other installers
- `docs/INTEGRATION.md`: a draft contract for tools that install and manage the kiosk (installer commands, rollback, configuration, MQTT and display control).
- Published release bundles are never replaced, so their checksums can be pinned.
- Load power is now reported in watts (the panel reports tenths of a watt).
- The voice service sends the Home Assistant token only to the exact configured address.

### Upgrading
Run `scripts/install.sh <panel>` for each panel from an updated checkout, or unpack the bundle below on the panel and run `sh install-local.sh`. Your settings, token, layout and photos are kept.

---
*Released under the MIT License. From v1.3.0 the project is licensed under Apache-2.0 (see NOTICE).*

## [v1.1.5](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.1.5) — 2026-11-05

### What's new

- **Weather on the screensaver**: the photo slideshow now shows the current condition, temperature and today's high/low in the corner opposite the clock. It uses the same weather entity as the Home tab. Set `SCREENSAVER_WEATHER=0` in kiosk.env to hide it.

### Upgrading

Run `scripts/install.sh panelN` from an updated checkout, or unpack the bundle below on the panel and run `sh install-local.sh`. Your settings, token, layout and photos are kept.

---
*Released under the MIT License. From v1.3.0 the project is licensed under Apache-2.0 (see NOTICE).*

## [v1.1.0](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.1.0) — 2026-11-05

### New
- **Music tab works with any Home Assistant media player**: Sonos, WiiM/LinkPlay, Music Assistant, Bluesound, HEOS, Cast and more. Players without a favorites folder show their own library; new source/input picker; grouping only where the player supports it.
- **Installable release bundle**: every release now has `brilliant-ha-kiosk-<version>.tar.gz` with a `.sha256`, so other tools can install a pinned version.
- **On-panel installer** `install-local.sh`: non-interactive and safe to re-run, with `--env`, `--token`, `--layout`, `--no-mqtt`, `--no-restart`, `--uninstall` and `--purge`.
- **`KIOSK_MQTT=0`** turns the kiosk's MQTT publishing off when another tool already publishes the panel to Home Assistant.
- `scripts/uninstall.sh <panel> --purge` removes everything.

### Docs
- Manual: Universal Devices eisy / Polisy / ISY section, release-bundle install guide, `KIOSK_MQTT` setting.

### Upgrading
`git pull`, then `scripts/install.sh <panel>` for each panel. A view with the URL `sonos` keeps working; new layouts use `music`.

---
*Released under the MIT License. From v1.3.0 the project is licensed under Apache-2.0 (see NOTICE).*

## [v1.0.0](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.0.0) — 2026-11-04

First public release: a fast, native Home Assistant interface for Brilliant Control panels that keeps the panel working as a light switch.

### Highlights
- Native Qt Quick UI talking to Home Assistant over its websocket API: Home, Lights, Climate, Music and House tabs; swipe or tap between them
- Edit the screens in Home Assistant's own dashboard editor; panels update within a second of saving
- Music tab works with any Home Assistant media player (Sonos, WiiM/LinkPlay, Music Assistant, Bluesound, HEOS, Cast, ...): favorites or library tiles, source picker, grouping
- Local control of the wired light over Brilliant's message bus, even when Home Assistant is down
- Multi-touch gestures: two fingers dim or toggle the room light, three fingers set the room's speaker volume, plus custom gestures
- Photo screensaver from your own folder or Home Assistant's media library, night mode, motion wake
- Smart dimming from an HA light sensor, or the sun and the room's lights
- Optional MQTT discovery: each panel appears in Home Assistant as a device with its light, power, motion, display controls and gesture events
- CPU governor and swap tuning for the i.MX6

### Install
Turn on Root SSH Login on the panel, then follow the Quick start in the README or the full [Manual](docs/MANUAL.md). `scripts/uninstall.sh` restores the stock Brilliant interface.

Tested on Brilliant Control (Brilliant OS v26.10.21.1) with Home Assistant 2026.10.

---
*Released under the MIT License. From v1.3.0 the project is licensed under Apache-2.0 (see NOTICE).*
