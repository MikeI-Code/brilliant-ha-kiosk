# Changelog

All notable changes to brilliant-ha-kiosk. There are two channels (see the README's
[Releases](README.md#releases) section):

- **Stable:** tagged `vX.Y.Z` releases. The newest is marked *Latest* on GitHub.
- **Nightly:** the `nightly` branch, built each night into a `nightly-YYYYMMDD` prerelease when it
  changed. New work, including integrations with other services, lands here first.

## Unreleased (nightly)

### Added
- **Talk through doorbells, baby monitors, and security cameras.** The full-screen view of a camera with two-way audio has a **Hold to talk** button. The microphone is on only while you hold it. It works with the cameras that Home Assistant can talk through (Reolink, Ring, and Matter: turn on **Two-way audio** under **Settings → System → Labs** in Home Assistant 2026.11 or later) and, with the Brilliant Kiosk integration, with UniFi Protect cameras that have a speaker. CuboAI baby cameras work through their own integration; they take some seconds to get ready. It is off until you set `CAMERA_TALK=1`, or turn on **Talk through cameras** in Home Assistant, which needs `ALLOW_MIC=1`. Name other cameras in `CAMERA_TALK_CAMERAS`.
- **Cameras have sound.** A speaker button on the full-screen view turns it on. It is off each time a camera is opened. A slider sets how loud it is; the panel remembers it, and **Camera volume** in Home Assistant sets it too (`CAMERA_VOLUME`).
- **Every camera that Home Assistant can show live in H.264 now plays live on the panel**, without an address in `CAMERA_LIVE`. The video comes from Home Assistant over an encrypted connection, so the panel needs no camera address or password. Cameras that showed refreshed stills before can now play live; a battery camera uses more of its battery meanwhile. `CAMERA_LIVE_ON=0` shows stills only, as before.
- **Camera tiles are no longer blank when Home Assistant has no still**, as with a CuboAI camera that nobody is watching. If the panel has the address of the camera's stream, it takes a picture from that, once a minute while the tile is on screen. The first one takes 10 to 15 seconds. The pictures are only kept in memory.
- **UniFi doorbells open their camera.** The camera and the doorbell have different names in Home Assistant, so the panel did not find it. The Brilliant Kiosk integration now tells the panel which camera is on the same device.
- **A list to choose from on select tiles.** A tile for a setting with more than four options, such as **Screensaver
  background**, opens a list when you tap it. Before, each tap only went on to the next option.
- **A color or gradient as the screensaver background**, in place of photos. With MQTT, the panel's device in Home Assistant has two new settings: choose **Still Color/Gradient** instead of **Still Photos** for **Screensaver background**, and type the color into **Screensaver color**, such as `#1b2a41`, or a gradient of two to four colors and its direction in degrees, such as `#1b2a41 #5b7fa6 180`. Type `theme` to use the background of the panel's own screens. In `kiosk.env` these are `SCREENSAVER_BACKGROUND=color` and `SCREENSAVER_COLOR`. The widgets look the same on it as over photos. What is not a color shows as black, and the panel's log says so.
- **A moving gradient as the screensaver background** (**Moving Color/Gradient**, or `SCREENSAVER_BACKGROUND=moving_gradient` in `kiosk.env`): colors that flow into each other all the time. Choose between three looks (`bands`, `waves`, and `areas`), your own two to four colors or the theme's, the speed (1 to 6), and the frame rate (10, 15, or 30 pictures a second; more looks smoother, and makes the panel work harder and get warmer). With MQTT, each is a setting of the panel's device in Home Assistant and is there within a few seconds. The default is blue and purple waves at speed 3. Unless you choose a frame rate, this and the other moving backgrounds draw 15 pictures a second on a 1st generation panel, and 30 on a 2nd generation one.
- **A starfield as the screensaver background** (`SCREENSAVER_BACKGROUND=starfield`): stars that fly toward you on a black screen. Choose trails (off unless you turn them on), the speed, the number of stars, their color, and the frame rate (10, 15, 20, or 30 pictures a second; more looks smoother, and makes the panel work harder and get warmer). With MQTT, each is a setting of the panel's device in Home Assistant and is there within a few seconds.
- **Rain and snow as the screensaver background** (`SCREENSAVER_BACKGROUND=rain` or `snow`): rain with splashes and, now and then, soft lightning, and snow that slowly settles at the bottom of the screen. Choose the wind (calm, or light or strong to the left or right), the speed, the number of drops or flakes, their color, and the frame rate, for each of the two. With MQTT, each is a setting of the panel's device in Home Assistant and is there within a few seconds.
- **The screensaver has widgets, and they can stand anywhere on it.** The clock, the date, and the weather are the first three. There are three rows at the top and three at the bottom, each with a left, a center, and a right place (`SCREENSAVER_CLOCK_POSITION`, `SCREENSAVER_DATE_POSITION`, `SCREENSAVER_WEATHER_POSITION`). The clock and the date can each be hidden (`SCREENSAVER_CLOCK=0`, `SCREENSAVER_DATE=0`), as the weather could before, or all widgets (`SCREENSAVER_FOREGROUND=off`). `SCREENSAVER_SHADE` chooses what helps to read them: a darker background behind them (`gradient`), a large, soft shadow (`shadow`), or `nothing`, and `SCREENSAVER_SHADE_GRADIENT_LEVEL` and `SCREENSAVER_SHADE_SHADOW_LEVEL` how dark each of the two is. `SCREENSAVER_TINT` covers the whole background with a color (`SCREENSAVER_TINT_COLOR`), as strong as you like. With MQTT, each is a setting of the panel's device in Home Assistant and is there within a few seconds. Unless you change them, the screensaver looks as before with photos.
- **The clock, the date, and the weather each have several forms** (**Screensaver clock form** and so on, or `SCREENSAVER_CLOCK_FORM`, `SCREENSAVER_DATE_FORM`, and `SCREENSAVER_WEATHER_FORM` in `kiosk.env`). The clock can be large, small, giant, stacked, analog, or tiny, the date long, short, with a large weekday, or tiny, and the weather large, small, text only, the next five hours, or five days. The first of each is how it looked before.
- **`SCREENSAVER_PHOTOS` chooses which photos the screensaver shows**, and replaces `STOCK_ART`: `fallback` (your photos, or the built-in pictures if you have none), `only_mine`, `mix`, or `only_stock`, which is new. `only_mine` is what `STOCK_ART=off` was, a name that sounded as if no photos were shown. In Home Assistant it is **Screensaver photos**. `STOCK_ART` still works as before while `SCREENSAVER_PHOTOS` is not set, so nothing changes on a panel that has it. An older version of the kiosk does not know `SCREENSAVER_PHOTOS`: after a rollback, a choice made under the new name is not used, and `STOCK_ART` counts again.
- **A Home Assistant entity can decide when it is night.** Set **Night source** to `entity` and **Night entity** to a switch, a helper, or another entity that is on at night, and every panel with the same entity follows it. The panel changes within seconds. When Home Assistant gives no answer for 10 minutes, the panel goes by **Night start** and **Night end**. The sensor **Night decided by** says which of the two counts and why. The settings are `NIGHT_SOURCE` and `NIGHT_ENTITY`, and nothing changes until you set them.

### Changed
- **Create default dashboard can no longer be pressed by mistake.** The button is unavailable while the
  panels' dashboard has cards on it. It never changed such a dashboard, but its message suggested deleting
  it. In integration 0.5.13.

### Fixed
- **Each live view that closed kept about 15 MB of memory on i350 panels**, until the screen restarted. The video decoder in Brilliant's software never releases the memory of its pictures. The kiosk now uses its own corrected copy of the decoder and does not change Brilliant's. If a firmware update changes the decoder, the kiosk uses the panel's own again and writes that to its log.
- **The screen could freeze when a camera's stream ended while its live view was opening or closing on i350 panels.** The panel's GStreamer waited without a limit for the stream's timers. The kiosk now uses its own corrected copy of that plugin too, with the fix from GStreamer 1.22.
- **Live video sometimes did not start, or left errors in the log when it closed.** When a camera's video and audio were set up at the same time, GStreamer could connect the video twice, or not at all. The kiosk no longer uses the filter that caused this.
- **The last Smart Dimmer or Smart Plug you removed in the Brilliant app could stay in Home Assistant.** It now
  leaves by itself after about 10 minutes.
- **A panel could show old states for many minutes after it lost Home Assistant.** If Home Assistant's computer lost power or the network failed, the panel did not detect it: there was no banner, and taps had no effect. The panel now checks the connection when a tap gets no reply, when the screen wakes, and after 1 minute without a message. It first shows **Waiting for Home Assistant to respond**, and if there is still no reply, it shows that it is disconnected and reconnects.
- **A panel could stay on "Reconnecting to Home Assistant" until it was restarted.** If the network failed while the panel was signing in, for example after a power cut, the panel waited for a reply without a time limit and did not try again. It now starts a new attempt after 75 seconds.
- **After a Home Assistant restart, a panel could close and reopen a working connection every 5 seconds** until the kiosk was restarted, and was slow all that time. It happened when something in front of Home Assistant, such as a reverse proxy, answered with an error while Home Assistant was down. Thanks to @gentoo9ball, who found the cause and tested a fix on four panels ([#58](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/58), [#59](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/59)).
- **On the screensaver, a long date and a long weather line were drawn over each other**, such as "Wednesday, December 30" and "Partly cloudy · 75° / 58°". The two stand side by side, and nothing checked whether both fit. Now the panel measures them. When they don't fit, the weather is written in two lines, with the day's high and low below its word. With a larger **Text size** the date uses two lines as well.

## [v1.8.0](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.8.0) — 2027-01-01 — Smoother screens, steadier live video, and many more settings in Home Assistant

Updating is recommended for everyone. Thanks to @jamescobalt, who wrote much of this
([#41](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/41),
[#44](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/44),
[#47](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/47),
[#48](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/48),
[#49](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/49),
[#50](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/50)), and to @eddiekloesel-lang and @reuter
for their ideas and reports.

**Good to know:**
- A Smart Plug has not been tried on a real one yet. The last Smart Dimmer or Smart Plug you remove in
  the Brilliant app can stay in Home Assistant.
- On 2nd generation (i350) panels, each live view keeps about 15 MB of memory until the screen restarts,
  and a camera stream that breaks off can freeze the screen. Both were there before, and a fix is being
  reviewed ([#55](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/55)).
- The new screensaver backgrounds and widgets are not in this release. They are on the nightly channel,
  and their settings can still change.

### Added
- **Reduce Bluetooth scanning**, a setting for the 1st generation (i.MX6) panels. It is off by default. Brilliant's software has every Bluetooth packet of every device in range reported, 58 a second in our kitchen, and handling them took 11 to 13 % of one of the panel's two processor cores. With the setting on, the panel listens a tenth of the time instead of half, and that falls to under 4 %. Every device is still heard, a fifth as often, so Bluetooth switches and sensors can react a little later. Turn it on with the panel's switch in Home Assistant, or with `BLUETOOTH_SCAN_LESS=1`.
- **Brilliant locks**, a switch for homes without Schlage locks in the Brilliant app (`BRILLIANT_LOCKS`, on by default). Switched off, the panel never asks Brilliant's software for locks and shows none of them on the Security tab. Locks from Home Assistant are not affected.
- **`LOAD_POLL_SECS`**, a setting for how often a wired load's power is read while nothing is switched or dimmed. The default is every 10 seconds; it was every second. A light that is switched or dimmed is still reported at once. Lower it, down to 1, if you use the power sensor for monitoring.
- **Brilliant's Smart Dimmers and Smart Plugs in Home Assistant.** They have no Wi-Fi, so a panel passes your commands on over Brilliant's Bluetooth mesh network. This needs MQTT.
  - Nothing is added by itself. Home Assistant gets a new device, **Brilliant Smart Switches**, with one **Add …** switch for each device the panels find, all off at first. Turn one on to add that Smart Dimmer as a light, or that Smart Plug as a switch (outlet). Turn it off to take it out again.
  - One panel serves all of them, and another takes over by itself when that panel goes offline. `MESH_LIGHTS=off` in a panel's settings file keeps that panel out of it.
  - Tested with a Smart Dimmer. A Smart Plug has not been tried on a real one yet.
- **Prioritize Wi-Fi during live video**, a setting for the i350 panels. It is off by default. Wi-Fi and
  Bluetooth share an antenna there, and Brilliant's software listens for Bluetooth devices half of the
  time. On our test panel that left Wi-Fi less than a quarter of its speed. With the setting on, the
  panel listens a tenth of the time while live video is open. Bluetooth sensors and switches still
  work, but can react a little later meanwhile. Turn it on with the panel's switch in Home Assistant,
  or with `CAMERA_WIFI_FIRST=1`.
- **Tap the open tab to go back to the top of its page**
  ([#42](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/42)).
- **Locks from Home Assistant on the camera pop-up**, one or more for each camera (`CAMERA_LOCKS`).
  Unlocking takes two taps, and view-only panels don't show them
  ([#36](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/36)).
- **The integration creates the dashboard for the panels' screens** when there is none yet, with your
  weather, climate, lights by room and speakers. A **Create default dashboard** button does the same
  later, or fills an empty one. In integration 0.5.12 and later
  ([#45](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/45)).
- **A sensor can open a camera**, such as the person detection of a gate camera (`CAMERA_POPUP`,
  `CAMERA_POPUP_PAUSE`).
- **More panel settings in Home Assistant.** With MQTT, the panel's device has entities for settings that were only in `kiosk.env`: **Night start**, **Night end**, **Close controls after**, **Night wake time**, **Dimmed brightness**, **Screensaver brightness**, **Darkest brightness**, **Seconds per photo**, **Screensaver weather**, **Photo folder**, **Light sensor**, **Motion clear time**, **Capture**, **Capture camera**, **Voice satellite**, **Intercom**, and **Intercom microphone**. The panel checks every value, and each entity has an `explanation` attribute that says what it does. Changes that come within a few seconds restart a service once together, so a run of them cannot trip systemd's start limit.
- **Touch sliders can be set up from Home Assistant over MQTT.** A panel with touch sliders gets **Slider *n* controls**, **Slider *n* gang**, and **Slider *n* feed** for each of them, and a **Slider pop-up** switch. A wired load is chosen by the name Brilliant shows for it, and an always-on load is refused, because the slider service stops on one.
- **The new switches respect the privacy locks.** With `ALLOW_MIC=0`, **Voice satellite** and **Intercom microphone** can't be turned on and show off, and so does **Capture camera** with `ALLOW_CAMERA=0`. **Capture** shows off while it has nothing to record with. Their attributes `stored` and `blocked_by` say what is kept and why.
- **Last settings change**, a sensor that says whether the last change was applied, unchanged, or refused, and why.
- **Permissions in `kiosk.env` for what Home Assistant may turn on.** Turning on the microphone (**Voice satellite**, **Intercom microphone**, and **Capture**) needs `ALLOW_MIC=1` in the panel's own `kiosk.env`, the camera (**Capture camera**) needs `ALLOW_CAMERA=1`, and a **Photo folder** outside the `HA_PHOTO_FOLDER` there needs `ALLOW_ANY_PHOTO_FOLDER=1`. What `kiosk.env` turns on itself keeps working without one, turning something off never needs one, and nothing sent over MQTT can give a permission. The permission counts for what a change turns on: **Intercom** needs `ALLOW_MIC=1` too where `kiosk.env` gives the intercom a microphone, and **Capture** needs `ALLOW_CAMERA=1` too where it gives Capture the camera. These switches ignore retained commands.
- **Block Brilliant's firmware updates** (experimental), with the new entity **Firmware updates**. There are two ways, and both are off by default. The **lighter block** uses Brilliant's own setting, and the kiosk applies it again after each restart. The **stronger block** also keeps the update service off, even while the kiosk is not running. While a block is on, the panel gets no security fixes from Brilliant. Choosing **allowed** puts everything back. A block needs `ALLOW_FIRMWARE_BLOCK=1` in the panel's own `kiosk.env`, and uninstalling the kiosk asks whether to turn updates on again.
- **An optional PIN for unlocking** (`UNLOCK_SECRET_PIN`, off by default). The panel then asks for it
  before it unlocks any lock, on the camera pop-up, the Security tab and the dashboard. Three wrong PINs
  pause unlocking for 5 minutes. Locking never needs it.

### Changed
- **The settings switches refuse what they do not know.** A switch took any payload but `ON` as `OFF`, and a bad number or option was dropped without a word. Such a command is now refused, the old value stays, and **Last settings change** says why. A command for the value the panel already has restarts nothing.
- **Motion wake** keeps `MOTION_WAKE=always` when it is switched on. It used to write `day`.
- **Voice, intercom, and capture follow their switches in Home Assistant.** Those services, the installer, the screensaver, and the intercom button now also read `overrides.env`, where the switches are stored. The privacy locks still count from `kiosk.env` alone.
- **A photo folder chosen in Home Assistant is used at once.** The photo sync read `HA_PHOTO_FOLDER` only when the kiosk started. The MQTT service now tells it when the folder changes, so nothing has to keep checking.

### Fixed
- **The screen was slow and jerky on 1st generation panels**: a swipe to the next tab showed about 10 pictures a second and began to move a fifth of a second after the touch, and a page with many favorites or cards showed one or two. Every text on every card is a drawing command of its own, and the graphics driver of those panels needs about half a millisecond for each. A page was 50 to 400 commands, because what had scrolled out of sight was drawn too, and two pages were drawn anew for every step of a swipe. Now what is out of sight is not drawn, and each page shows as a picture that stays as it is while the pages are swiped. So a page that is swiped in shows as it last stood on the screen, and as it is now once the swipe is over.
- **Going to a tab with cameras or music was jerky, and sometimes the tab just appeared without sliding in.** Its pictures began to load the moment the swipe began, and fetching and decoding them took the processor that the animation needed. The Music tab also made the cards, thumbnails, and titles of all its favorites at once, which stopped everything for a second or two. Now pictures load once the pages stand still, from the top down, and fade in; a favorite is made when it comes into sight; and a camera's last still stays until the next one has arrived.
- **A finger on the screen kept the display service busy.** It started waiting for the next touch anew after every touch event, which was 10 to 20 new processes a second, just while the screen had the most to draw. It now rests for a second after a touch.
- **Smart Dimming started a new Python program every minute**, which took about 3 % of a processor core on a 1st generation panel, all day. One program now stays and reports every minute.
- **The kiosk looked every second for changes that seldom come**: it asked Brilliant's message bus for the wired lights, for movement (twice), and for the whole Ring device, and the screen read the display's state three times a second and the settings every five seconds, day and night. Brilliant's bus now tells the bridge when a light, a movement, a doorbell, or the alarm changes, the kernel tells it when the display's state or a settings file is written, and the bridge tells the screen and the MQTT service. Behind each of these a slower look remains (2 to 10 seconds), and whoever is not told, or finds a change that nobody told of, goes on looking as before.
- **A wrong number for `DIAG_SECS` or `MOTION_CLEAR_SECS` stopped most updates to Home Assistant over MQTT**, such as movement and
  the display's state. The default, 60 seconds, is now used instead.
- **The screen's log had errors when its pages were made anew**, such as at each start: `Property 'arm' of object [null] is not a function`, or `Value is null`. Pictures and forecasts for a page that is gone are now dropped.
- **The clocks were set anew every second**, though they show minutes. They are now set at each full minute.
- **A dark screen took up to three seconds to light when someone walked up, and was deaf for a second after it lit.** The display service waited for a touch two seconds at a time and only then looked whether somebody had moved, and it paused a second between turning the backlight on and telling the screen that it was awake. Now the bridge ends that wait the moment Brilliant's bus tells of a movement, and also for the doorbell and the Wake button, and the pause is gone.
- **Panels lost their connection after Home Assistant restarted**, sometimes several times. Each panel
  asked for every change of every entity in the home at once. While Home Assistant starts, that can be
  more than a panel can keep up with, and Home Assistant then disconnects it ("Client unable to keep
  up with pending messages" in its log). A panel now asks first for what its screens show, and for the
  rest in small groups once Home Assistant has started. After that it only receives what changed.
- **Live video froze soon after it started on i350 panels.** The panel's video chip stops when a camera
  changes the size of its picture, and Ring cameras can do that in the first seconds. Now the video
  plays on.
- **Live video that stopped sending stayed on its last picture, still marked LIVE.** That picture now
  gets its age after 4 seconds, and the panel opens the stream again after 10. It stays up until the
  video is back, because the still can be hours old.
- **Live video never started when a camera was slow to wake up**, such as one that runs on a battery,
  and did not come back when the stream ended. The panel now tries again every few seconds while the
  view is open.
- **Live video showed as an empty picture on a slow network.** The panel switched to live after
  6 seconds even when no complete picture had arrived. The still now stays up until there is one.
- **Camera pictures slowed down live video.** The camera tiles behind the full-screen view kept
  loading new ones, and the view loaded the same Ring still every 3 seconds. Now the tiles wait, and
  the view loads a Ring still only when there is a new one.
- **A favorite that would not play only showed a technical error**, for 3 seconds. The panel now names
  the favorite and the speaker and says what to try. Every failure message stays for 6 seconds, and the
  log says which command failed.
- **Ring cameras streamed with nobody watching.** One without a still was made to stream live, over and
  over. That helps some other cameras get a still, but not Ring's, and it drains their batteries.
- **`PHOTO_SECS` did nothing on a panel installed from Home Assistant.** The setup tool writes every setting in quotes, and the screensaver only read the number without them, so each photo stayed 15 seconds. It now reads both. Where `kiosk.env` has the setting twice, the last line now counts, as for the other settings.
- **A setting from the integration could do nothing after the same setting was changed over MQTT.** The library only knew five of the settings that MQTT stores in `overrides.env`, so it left the others there, such as **Text size**, **Tab names**, and **Motion ends screensaver**, and the stored value kept winning over the new one. It now treats every setting in that file as stored, and hides a password among them in diagnostics. This part needs integration 0.5.13 or later.

## [v1.7.8](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.7.8) — 2026-12-28 — Steady memory, faster scrolling, safer settings

Updating is recommended for everyone. Thanks to @jamescobalt, who found and fixed most of this
([#38](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/38),
[#39](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/39)).

**Check your settings:** if `ALLOW_MIC` or `ALLOW_CAMERA` is set to anything but a clear yes (such as
`1`, `on`, `true` or `yes`), it now locks.

### Fixed
- **The screen no longer uses more and more of the panel's memory.** Qt keeps some memory for every
  request that fails, and the screen kept making requests that could not work. A plug-in panel, which
  has no wired load, asked for one every 3 seconds and lost 30 to 40 MB an hour. All panels also kept
  looking for files that were not there. The screen now asks only for what the panel has, and clears
  any other request that fails.
- **Scrolling was very slow on some panels.** Brilliant's app slows the graphics chip down while its
  screen is idle. If the kiosk took over then, nothing sped it up again. The kiosk now
  runs it at full speed for the controls, and at half speed or more for the screensaver or a dark
  screen. A chip that already ran faster is not slowed down.
- **The screen could turn off a second after waking** when the touchscreen could not be read, for
  example right after a restart. The kiosk now waits the normal time, and keeps looking for it.
- **A swap file could fill the storage.** At least 200 MB now stay free. When there is no room for a
  new size, the old file stays in use.
- **A typo could leave the microphone, camera, alarm or locks open.** Only `0`, `off`, `false` and `no`
  locked, so `ALLOW_MIC=locked` did not. Now anything but a clear yes locks. A typo in
  `SECURITY_ACCESS` means view only.
- **One damaged character in a settings file made the services ignore the whole file.** Most now skip
  only its line. The intercom, voice and capture stay off until the file is fixed.
- **A load changed from always-on to switchable** could stay without a light in Home Assistant until
  MQTT reconnected. It is now noticed within a minute (`DIAG_SECS`).
- **A first load changed to always-on** stopped the panel's motion and other readings in Home Assistant
  until MQTT reconnected.
- **A problem with MQTT also stopped the Ring doorbell pop-up, the alarm and the locks.**
- **The panel could show the wrong Ring alarm** when the account lists two base stations. It now shows
  the one that reports a state.
- **An alarm code entered while the alarm was already off** counted as right, whatever it was. It is
  now refused.
- **The intercom could stay on after a very short press**, when letting go arrived before the press.
- **Smart dimming did nothing without Home Assistant's sun entity.** It now goes by the room's lights
  or the light sensor.
- **Some photos never appeared.** Different photos could get the same file name on the panel, for
  example all names in Japanese. Each now has its own.
- **A replaced photo kept showing the old picture.** The panel now checks 20 photos at each sync.
- **Dashboard buttons ignored areas, floors, devices and labels**, and only acted on entities. One that
  unlocks, disarms the alarm, or can open a garage door, gate or door now needs a second tap, and so
  does one with `confirmation` in the dashboard.
- **The Music page loaded its pictures even when nobody looked at it**, on every panel at every
  reconnect.
- **The weather page could not be opened with `WEATHER_FX=off`.**
- **Canceling a video clip was reported as an error.**
- **A failed update kept the new settings** when it went back to the old version. The old settings
  now come back too.
- **Uninstalling said it worked even if Brilliant's screen did not come back.** It now says so, and
  how to start it.
- **A panel took another panel's "Ring doorbell" event for a second doorbell.** It now ignores those,
  unless `DOORBELL_CAMERAS` pairs one with a camera.

## [v1.7.7](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.7.7) — 2026-12-27 — i350 panels, a lock button for the doorbell, safer local services

Updating is recommended for everyone: it includes security fixes. The Brilliant Kiosk
integration v0.5.10 installs it.

### Added
- **Support for the i350 panels** ([#33](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/33)):
  the newer, 64-bit MediaTek ones. The kiosk's screen, backlight levels, screen wake, touch sliders,
  and live doorbell video now work there. Not yet on an i350: camera snapshots and video clips, and
  the SSH guard's optional `dropbear` fallback. Nothing changes on the i.MX6 panels. Thanks to
  @jamescobalt, who wrote and tested it
  ([#37](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/37)).
- **Lock and unlock from the doorbell pop-up.** When a lock linked in the Brilliant app has the
  doorbell's name, the pop-up shows its state and a button: one tap locks, two taps unlock.
  `DOORBELL_LOCKS` pairs names that do not match.

### Fixed
- **No green flash when live video starts.** The still picture stays up until the video shows a real
  picture, for 6 seconds at most.

### Changed
- **The panel's own local services check who is asking.** Commands to the bridge, capture and intercom
  on `127.0.0.1` are POSTs with the header `X-Kiosk: 1`. Own scripts that call them need both.
- Home Assistant's sign-in is only given to Home Assistant's own pages in web mode.
- Live video addresses with spaces, quotes, `!` or round brackets are not played: write them %-encoded.
- Alarm codes sent from the panel count towards the limit of three as soon as they are sent.
- Retained MQTT messages no longer start talking, recording, an announcement, a test tone, a light
  change or a wake: those are old commands, repeated at every reconnect.
- **The installer checks that Brilliant's message bus stays up** after it restarted it, before it
  switches off Brilliant's own UI. If it doesn't, the installer undoes its change and stops.
- **The installer refuses a panel it does not know**, one with none of the display files the kiosk
  needs, before it changes anything.

## [v1.7.6](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.7.6) — 2026-12-26 — Doorbells and Wake light the screen

The Brilliant Kiosk integration v0.5.9 installs it.

### Fixed
- **A doorbell press and the Wake screen button now wake the screen.** They sent the touchscreen
  an empty event, which the kernel drops, so a dark panel stayed dark and the photo screensaver
  stayed on. Touch and motion were not affected. The screen lights up within about 3 seconds. Thanks to
  @jamescobalt for finding it and for testing the fix
  ([#37](https://github.com/MikeI-Code/brilliant-ha-kiosk/pull/37)).

## [v1.7.5](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.7.5) — 2026-12-26 — i350 safety, sliders from Home Assistant

The Brilliant Kiosk integration v0.5.8 installs it.

### Added
- **Integration 0.5.7: Check for updates button** on each panel's device in Home Assistant. It looks for
  new kiosk releases now instead of within 6 hours, and has the Marketplace look for a new version
  of the integration too. It installs nothing.
- **`CLOCK_WEIGHT`:** thickness of the time and temperature on the screensaver, `light` (as before),
  `normal`, `demibold` or `bold` ([#35](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/35)).
- **The slider service** is in the integration's list of logs, with its own (disabled by default)
  sensor. Needs integration v0.5.8 ([#31](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/31)).

### Changed
- **The touchscreen is found by its name** instead of always being `/dev/input/event0`, and
  `TOUCH_DEVICE` now also applies to waking the screen for motion, doorbells and Home Assistant.
  Touches are also read correctly on a 64-bit panel. First step towards the i350
  ([#33](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/33)), which is not supported yet.
- **The fourth slider strip is confirmed** on a real four-gang panel
  ([#31](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/31)).

### Fixed
- **An i350 panel is refused before anything changes.** Earlier releases could stop Brilliant's own
  services there, the wall switches included. Do not install v1.7.4 or older on an i350
  ([#33](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/33)). On any panel, the installer now
  also undoes its display change and stops if Brilliant's `message_bus` does not start with it.
- **Setting `SLIDER_TARGET_<n>` from Home Assistant starts the slider service**, and clearing the last
  one stops it. Needs integration v0.5.8 ([#31](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/31)).
- **Dimming on loads that use a 0–100 scale:** a load without `max_intensity_value` was treated as
  0–1000. Not seen on a real panel yet.
- The log line for an always-on or unwired first gang says that other gangs are not affected.

## [v1.7.4](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases/tag/v1.7.4) — 2026-12-26 — Multi-gang panels

The Brilliant Kiosk integration v0.5.6 installs it.

### Added
- **Motion can end the photo screensaver** (#28). Set `MOTION_ENDS_SCREENSAVER=1` and walking up
  ends the screensaver as well as waking a dark screen. Motion in the first
  `MOTION_SCREENSAVER_GRACE` seconds (default 60) of the screensaver is ignored, so it still gets
  to show. Off by default: normally only a touch ends the screensaver. The panel's device in Home
  Assistant has a **Motion ends screensaver** switch for it.
- **A Home Assistant light for every wired load on multi-gang panels.** Only the first load had one.
  The others now appear as **Wired light 2**, **3** and **4**, with brightness if the load is a
  dimmer. A load set to always-on gets no light, so Home Assistant can't cut a smart bulb's power.
  Not with `KIOSK_MQTT=kiosk`, where brilliant-mqtt publishes the loads.
- **On-screen overlay for the physical strips**
  ([#32](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/32)). Touching a strip briefly shows
  every strip's name and level, up to four, with the one in use highlighted and following your
  finger. On/off lights show On or Off. On by default when strips are set up; `SLIDER_OVERLAY=0`
  turns it off.
- **Fourth slider strip.** `SLIDER_TARGET_4` works without setting `SLIDER_SLOTS`. Not tested on a
  real four-gang panel yet.
- **Bug reports with everything in them.** **Download diagnostics** on a panel's device in Home
  Assistant now also has the panel's logs (with the slider service), its wired loads, and what the
  last failed install saw, which is saved before the panel goes back to the previous version or to
  Brilliant's own screen. Passwords, tokens, addresses, entity names and lock, alarm and doorbell
  events are removed, and nothing is sent anywhere: you check the file and attach it to the new bug
  report form on GitHub. From the command line, `scripts/report.sh panel1` saves the same. The Home
  Assistant part needs integration v0.5.6.

### Fixed
- **Installs no longer fail with "UI never reported in" when the first switch is on/off only**
  ([#31](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/31)). Such a load has `on` but no
  `intensity` variable, and the bridge kept retrying to read it instead of starting its local
  server. It is now controlled as an on/off load, and Home Assistant gets a **Wired light**
  without brightness. Any other load the bridge can't make sense of no longer holds up the start.
- **Light tiles for on/off lights no longer show a brightness bar or percentage** (#31).
- **The full-screen weather page loads its forecast again** (#31). It asked for the forecast before
  its weather entity was set, so it stayed empty and Home Assistant logged "Entity ID is an invalid
  entity ID". The kiosk also never sends a forecast request without an entity now.
- **Sliding a physical strip all the way down turns the light off** (#31). It stopped at 1%, for
  Home Assistant lights and wired loads alike; an on/off wired load could not be slid off at all.
- **The Motion sensor in Home Assistant works when the first load is always-on.** It was offered but
  never updated on such a panel.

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
