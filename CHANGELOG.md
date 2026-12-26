# Changelog

All notable changes to brilliant-ha-kiosk. There are two channels (see the README's
[Releases](README.md#releases) section):

- **Stable:** tagged `vX.Y.Z` releases. The newest is marked *Latest* on GitHub.
- **Nightly:** the `nightly` branch, built each night into a `nightly-YYYYMMDD` prerelease when it
  changed. New work, including integrations with other services, lands here first.

## Unreleased (nightly)

Available in the newest [nightly prerelease](https://github.com/MikeI-Code/brilliant-ha-kiosk/releases?q=nightly&expanded=true). These changes will be part of the next stable release.

### New features at a glance
- **Support for all 2nd generation hardware.** The kiosk now runs on Brilliant's newer panels (i350) and takes full advantage of the new hardware.
- **Support for all 1st generation hardware.** Including the plug-in panel, as well as Brilliant smart plugs & dimmers through the Brilliant mesh network.
- **Performance improvements** for 1st gen panels, with many interactions and updates running 2x to 4x faster.
- **Brilliant Panels dashboard.** See and control all your panels on one page in Home Assistant, drawn as they look on your wall.
- **Change almost any setting from Home Assistant**, and copy settings from one panel to others.
- **Choose a UI theme** or make your own, with accurate previews before you save it. Save themes to multiple panels at once.
- **Watch a panel's camera live** in Home Assistant, not just a recording. Enable in Settings.
- **Better camera brightness and colors.** Pictures no longer turn yellow under warm lights, and darker rooms are easier to see.
- **Gesture to control groups of lights** by swiping two fingers on the screen; even a mix of hardwired and smart lights.
- **Enhanced Night Mode.** Optional red tint at night, and integration with Adaptive Lighting or other night switches.
- **Enhanced Backlight Control.** More control over backlight states in multiple scenarios, like time of day or length & intensity of motion detected.
- **Enhanced Photo Slideshow Management.** Choose a photo folder for every panel, or use all your photos, Brilliant's built-in photos, or a mix of both.
- **Set a color or gradient as the screensaver background** instead of a photo slideshow.
- **Choose what appears when you walk up:** the controls, your photos, or photos first and then the controls.
- **Hide the Capture or Security tabs** if you don't use them.
- **Disable firmware updates** (experimental).

### Added
- **Integration 0.5.7: Check for updates button** on each panel's device in Home Assistant. It looks for new kiosk releases now instead of within 6 hours, and has the Marketplace look for a new version of the integration too. It installs nothing.
- **Support for 2nd generation panels (i350).** Before, the kiosk could not run on these panels and installing it stopped Brilliant's own software, which runs the light switches and the Brilliant app. Now the same download works on both generations.
  - **Installing:** the screen's system files are in different places on these panels. The installer now looks them up, so Brilliant's services, which also run the light switches, keep working.
  - **Screen:** these panels have a different graphics chip, so the kiosk draws to the screen in a different way.
  - **Touch:** the kiosk finds the touchscreen and the touch sliders by itself, and can read the sliders there.
  - **Brightness:** these panels have 1,024 steps instead of 16. For simplicity, currently the settings are aligned to act more like the 1st Gen's panels.
  - **Live video:** doorbell and camera video uses the new panels' own video chip.
  - **Camera:** photos, video clips, and the live view start the camera in a different way.
  - **Motion:** motion sensors run even if Brilliant's setting was to disable motion; whether motion is used or not is determined by the kiosk's own motion settings, overriding Brilliant's.
  - **Microphone:** it makes a thump each time it switches on. The kiosk waits for that to pass.
- **Support for Brilliant accessories.** Smart Plugs appear in Home Assistant as a switch/outlet and Smart Dimmers as lights.
  - They have no Wi-Fi connection to Home Assistant. A panel passes your commands over Brilliant's Bluetooth mesh network. If that panel goes offline, another one takes over by itself.
  - The Brilliant Panels page draws them too, and you can control them there.
  - If you don't want them in Home Assistant, set `MESH_LIGHTS=off` on every panel.
- **More settings in Home Assistant.** You can now change most of a panel's settings there, such as brightness, the screensaver, motion, the camera, the intercom, and the touch sliders. This needs MQTT.
  - The panel checks each change before using it. If it can't use a value, it keeps the old one, and the **Last settings change** sensor shows why.
  - If you locked the microphone or camera in the panel's settings file (`ALLOW_MIC=0` or `ALLOW_CAMERA=0`), nobody can turn it on from Home Assistant.
  - The panel's logins, and the addresses it connects to, can't be changed with these controls.
- **Copy settings from one panel to others.** Choose the panels and the settings, and a progress bar shows how far along it is. Each panel gets all its new settings at once, so it only restarts its screen or camera once. You find it at the top of every panel's settings page.
- **Brilliant Panels, a page in Home Assistant's sidebar.** It shows every panel as it looks on the wall, with working light buttons and touch sliders. From there you can open a page with all of a panel's settings, and an **Appearance** page to change its look. The list at the top of a panel's page takes you to your other panels.
  - The Brilliant Kiosk integration adds the page by itself when Home Assistant finds a Brilliant panel. If you haven't set up a panel yet, the page has a button that takes you there. It needs MQTT, and only administrators see it.
  - Don't want it? Turn off **Show Brilliant Panels in the sidebar** in the options of any panel.
- **Themes.** Choose Default (the look you know), Black, Monochrome, Midnight, Forest, Dusk, Light, or Almond, or make your own. The panel changes within seconds. (`UI_THEME`, `UI_STYLE`)
- **Live view of a panel's camera in Home Assistant.** It is off until you turn it on (`CAPTURE_LIVE_VIEW`).
  - The live view runs the camera only when someone intentionally starts the feed. It stops when the user closes the feed, a user presses Stop on the screen, or after a time limit, whichever comes first.
  - Meanwhile the panel shows a red bar with a **Stop** button. You can turn the bar off (`CAPTURE_LIVE_NOTICE=0`) but you cannot turn off the red LED that informs people the camera is on.
  - Dashboards can also show a still picture that refreshes (`CAPTURE_LIVE_STILL_SECS`). This is off by default. The camera then runs for a few seconds for each picture, without the red bar.
  - Sound is optional and off by default. Only the devices you list can connect.
  - The video is not encrypted on your home network. Please read section 2.11 of the manual before you turn it on.
- **Better camera colors.** Both 1st and 2nd gen cameras adjust to the light in the room and brighten dark pictures. This applies to the live view, snapshots, and video clips.
- **Name the lights wired to a panel.** Give the "Wired light" entities your own names (`LOAD_NAMES`).
- **Two-finger gestures for the lights you choose.** Tap with two fingers to turn them on or off, or slide to dim them together. They can be any lights in Home Assistant (`GESTURE_LIGHTS`), or all the lights wired to the panel (`LOAD_ENTITIES`). Before, the gestures only worked for one wired light.
- **Red tint at night.** An optional red tint over the screen after waking is easier on the eyes during night hours. Enable it and set the level of tint in Settings. (`NIGHT_TINT`)
- **Let Home Assistant decide when it is night.** Choose a switch (like one from Adaptive Lighting), and the panel enters Night Mode while that switch is on. If the panel can't read it, the panel uses its own start and end times like before. (`NIGHT_SOURCE`, `NIGHT_ENTITY`)
- **A darker screen when nobody is around.** The screensaver can dim or turn off until someone moves or touches the screen. (`IDLE_BRIGHTNESS`)
  - On the Brilliant Panels page, this and all other brightness settings are percentages of the full backlight.
  - **Keep screensaver on for** (`SCREENSAVER_SECS`) sets how long the screensaver stays on after the controls close, before the screen dims or turns off. Choose 0 to skip the screensaver.
- **Choose what happens when you walk up to a panel.** There are three settings now, two of them new:
  - **Motion shows** (`MOTION_SHOWS`, called **Movement brings up** on the Brilliant Panels page) picks what appears on an idle screen: nothing, the controls, your photos, or, on 2nd gen panels, photos first and then the controls if the motion continues.
  - **Motion ends screensaver** (`MOTION_ENDS_SCREENSAVER=1`, from v1.7.4) is only used when **Motion shows** is set to the controls; on the Brilliant Panels page, choosing "Controls right away" turns it on. Works best on 2nd gen panels as they have more precise motion reporting.
  - **Motion keeps controls open** (`MOTION_KEEPS_OPEN=1`) lets movement restart the timer that closes the controls, just as a touch does. It is off by default: only a touch restarts it.
- **Separate settings for day and night.** Before, the screen was always off at night. Now you can choose how bright the screen is, how long the controls and the screensaver stay on, whether the screen then turns off or only dims, and what movement brings up, for the night as well as for the day. If you change nothing, nights stay as they were. (`NIGHT_LEVEL`, `NIGHT_SCREENSAVER_SECS`, `NIGHT_IDLE_BRIGHTNESS`, `NIGHT_MOTION_SHOWS`, `NIGHT_PHOTO_LEVEL`)
  - On the Brilliant Panels page they are side by side, as **Day Mode** and **Night Mode**.
  - With smart dimming on, the screen backlight goes by how bright the room is, at night too. Its own night setting is only used with smart dimming off.
  - The screensaver has its own night brightness either way, so it can be darker than smart dimming would make it.
- **Choose how easily movement wakes the screen.** The new **Motion wake strength** slider (`MOTION_WAKE_SCORE`, called **Movement strength for wake** on the Brilliant Panels page) sets how strong a movement must be before the panel notices it. A lower setting reacts to smaller movements, and usually sooner as you walk up. If you don't change it, the panel keeps the level Brilliant set for it.
- **A color or gradient as the screensaver** instead of photos (`STOCK_ART=color`, `SCREENSAVER_COLOR`). This replaces the old "off" choice for Brilliant's stock photos. If you used "off", you will still see your own photos, or a black screen if you have none.
- **Choose whether sliding down turns a light off.** Turn off **Slide down to turn off** (`SLIDER_SLIDE_OFF=0`) and a touch slider stops at the lowest brightness, so only a tap turns the light off.
- **Turn the slider pop-up on or off in Home Assistant.** The **Slider pop-up** switch is on by default. The pop-up from v1.7.4 (#32) shows each slider's name and level while you use one.
- **Hide the Capture or Security tab.** The live view, the alarm status on the Home screen, and the doorbell pop-up keep working. (`CAPTURE_HIDE_TAB`, `SECURITY_HIDE_TAB`)
- **A switch that turns off Brilliant's firmware updates** (experimental). They stay off even if you remove the kiosk, so the uninstaller asks whether to turn them on again.
- **A sensor that shows which kind of panel you have**, with its model and number of light switches.

### Changed
- **The touchscreen is found automatically** instead of always being `/dev/input/event0` ([#33](https://github.com/MikeI-Code/brilliant-ha-kiosk/issues/33)). `TOUCH_DEVICE` now also applies to waking the screen for motion, doorbells, and Home Assistant.
- **Motion ends the screensaver at once.** With **Motion ends screensaver** on, the panel no longer waits for the screensaver's first 60 seconds. `MOTION_SCREENSAVER_GRACE` is still accepted but does nothing.
- **Settings check what you send them.** If a value isn't allowed, the panel keeps the old one, and the **Last settings change** sensor shows why. Before, some settings ignored a wrong value without saying so, and a wrong value for an on/off setting turned it off.
- **Some dashboard buttons ask for a second tap.** To prevent accidents, they now say "Tap again" and do nothing unless you tap a second time within 3 seconds. These are buttons that unlock a door, buttons that open or close a garage door or gate, and buttons with confirmation turned on in your Home Assistant dashboard. Before, they worked on the first tap.
- **Panels ignore saved (retained) MQTT commands.** Lights wired to a panel still accept saved commands. If an automation or tool sends a different kind of command with MQTT's "retain" option, the broker saves it and sends it again each time a panel connects, which could undo a setting you changed, or start the microphone or camera in unwanted situations. Panels now act only on new commands, lights exempted.
- **Movement wakes a dark or dimmed screen sooner.** The screen now comes on as soon as the motion sensor reports movement. Before, it could take up to about two and a half seconds longer.

### Fixed
**All panels**
- **Panels losing their connection after Home Assistant restarted.** Each panel asked for every change of every entity in your home, all at once. While Home Assistant starts, that is sometimes more than a panel can keep up with. Home Assistant then disconnects it ("Client unable to keep up with pending messages"), the panel connects again 5 seconds later, and it starts over. Now a panel first asks for what its own screens show, and for the rest in small groups once Home Assistant has started. It also receives only what changed, not everything about an entity each time.
- **The Music page loaded pictures even if nobody looked at them.** Every panel loaded the pictures of all your music favorites each time it connected to Home Assistant, even while asleep. With many favorites and many panels in a house, it could cause temporary performance and network issues. Now it loads them when you open the page.
- **Dashboard buttons ignored rooms.** If a button in your Home Assistant dashboard controls a room, floor, device, or label, the panel left that part out, so only lights and other entities you had picked one by one reacted. The panel now sends everything you set.
- **A typo could leave the microphone, camera, alarm, or locks open.** With a mistake such as `ALLOW_MIC=locked`, the microphone was not locked, because only `0`, `off`, `false`, and `no` counted. Now anything other than a clear yes locks the microphone or camera. With a typo in `SECURITY_ACCESS`, you can see the alarm and locks but not use them.
- **Smart dimming did nothing without Home Assistant's sun entity.** The panel asked for the sun entity first and gave up if there was none. Now it goes by the room's lights or a light sensor, if you have set one.
- **The screen could turn off a second after waking.** The screen should stay on until nobody has touched it for a while (5 minutes by default). But if the panel couldn't find its touchscreen, for example right after a restart, it acted as if that time was already up. Now the screen stays on for the normal time, and the panel keeps looking for the touchscreen.
- **One damaged character in a settings file made the panel ignore the whole file.** Now it skips only the line with the damaged character.
- **The panel's storage could fill up.** The kiosk creates a 256 MB swap file (extra memory) without checking for free space, and left an unfinished file behind if there wasn't enough. Now it creates one only if at least 200 MB stays free.
- **You couldn't open the weather page with the animated sky turned off.** Turning off the sky also turned off the spot you tap. Now you can tap beside the clock either way.
- **The screen could wake up for no reason when an automation sent a setting.** If the value was already in the panel's settings file, the panel still treated it as a change the first time and restarted its display. Now it checks that file too.

**1st generation panels**
- **Scrolling was very slow on some panels.** Brilliant's own app slows down the graphics chip while its screen is idle, and speeds it up again when you touch it. If the kiosk took over while the chip was slow, nothing sped it up again. The kiosk now sets the speed itself: faster while the screen is on, slower while it is off.

**Photos and video**
- **Some photos never appeared.** The panel saves photos under simplified names, and different photos could end up with the same one. For example, all names written only in Japanese became the same name, so only one of those photos was shown. Each photo now gets a name of its own.
- **A replaced photo kept showing the old picture.** The panel only compared names. It now also asks Home Assistant whether a photo has changed. It checks 20 photos every 30 minutes, so a large collection takes a few hours.
- **Canceling a video clip from Home Assistant showed an error.** The panel treated it as a failed recording.

**Alarm, doorbell, and intercom**
- **A problem with MQTT also stopped the Ring doorbell pop-up, alarm, and locks.** If MQTT couldn't start, for example because the port was left empty, the panel skipped everything that came after it. They now start separately.
- **The panel could show the wrong Ring alarm.** If your Ring account lists two base stations, for example because you replaced one, the panel showed whichever came last, often as "Unknown". It now shows the one that reports a state.
- **You could try more than 3 wrong alarm codes.** The panel blocks new codes for 5 minutes after 3 wrong ones, but it only counted a code 20 seconds after you entered it. Codes entered quickly slipped through. Each one now counts right away.
- **The intercom could stay on after a very short press.** The panel sometimes handled letting go before the press, and then the microphone stayed on for up to 30 seconds. It now knows that you already let go.

**Installing and updating**
- **A failed update kept the new settings.** The kiosk went back to the old version but had already replaced your old settings, so a wrong setting could break the old version too. Your old settings now come back with it.
- **The install continued when Brilliant's own software didn't restart.** You only saw an unclear error a minute later. Now the install stops right away, undoes its change, and tells you why.
- **Uninstalling said it worked even if Brilliant's screen didn't come back.** The uninstaller never checked. Now it tells you, and shows the command that starts Brilliant's screen.
- **"Install SSH guard" could leave out your key.** If your key had no line break at its end, it was skipped without a message, and you couldn't log in with it. If you already use the guard, run **Install SSH guard** again to get this fix.
- **Some private details could be read in the integration's logs and diagnostics.** The filter missed passwords written as `MQTT_PASSWORD=...` or inside a web address, and the names of some lights. It now hides them.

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
