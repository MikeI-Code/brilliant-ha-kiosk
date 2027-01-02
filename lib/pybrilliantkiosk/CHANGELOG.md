# Changelog

## Unreleased

- `SCREENSAVER_BACKGROUND` is accepted: the screensaver background, `photos`, `color`, `moving_gradient`, `starfield`, `rain`, or `snow`.
- `SCREENSAVER_PHOTOS` is accepted: which photos. It replaces `STOCK_ART`, which stays accepted and counts on
  the panel while `SCREENSAVER_PHOTOS` is not set.
- `SCREENSAVER_COLOR` is accepted: the color or gradient of the screensaver background with `SCREENSAVER_BACKGROUND=color`, or `theme`.
- `SCREENSAVER_GRADIENT_LOOK`, `SCREENSAVER_GRADIENT_COLOR`, `SCREENSAVER_GRADIENT_SPEED`, and `SCREENSAVER_GRADIENT_RATE` are accepted: the look, colors, speed, and frame rate of the moving gradient.
- `SCREENSAVER_STARS_TRAILS`, `SCREENSAVER_STARS_SPEED`, `SCREENSAVER_STARS_COUNT`, `SCREENSAVER_STARS_COLOR`, and `SCREENSAVER_STARS_RATE` are accepted: the trails, speed, number, color, and frame rate of the starfield.
- The same for the rain and the snow, with `WIND` in place of `TRAILS`: `SCREENSAVER_RAIN_SPEED`, `SCREENSAVER_RAIN_WIND`, `SCREENSAVER_RAIN_COUNT`, `SCREENSAVER_RAIN_COLOR`, `SCREENSAVER_RAIN_RATE`, `SCREENSAVER_SNOW_SPEED`, `SCREENSAVER_SNOW_WIND`, `SCREENSAVER_SNOW_COUNT`, `SCREENSAVER_SNOW_COLOR`, and `SCREENSAVER_SNOW_RATE`.
- `SCREENSAVER_CLOCK`, `SCREENSAVER_DATE`, `SCREENSAVER_SHADE`, and `SCREENSAVER_FOREGROUND` are accepted: whether the screensaver shows the clock and the date, what helps to read the widgets, and whether it shows any.
- `SCREENSAVER_SHADE_GRADIENT_LEVEL`, `SCREENSAVER_SHADE_SHADOW_LEVEL`, `SCREENSAVER_TINT`, and `SCREENSAVER_TINT_COLOR` are accepted: how dark the gradient and the shadow are, and the level and color of a tint over the whole background.
- `SCREENSAVER_CLOCK_POSITION`, `SCREENSAVER_CLOCK_FORM`, `SCREENSAVER_DATE_POSITION`, `SCREENSAVER_DATE_FORM`, `SCREENSAVER_WEATHER_POSITION`, and `SCREENSAVER_WEATHER_FORM` are accepted: where each widget of the screensaver stands, and how it looks.
- `NIGHT_SOURCE` and `NIGHT_ENTITY` are known settings: a Home Assistant entity says when it is night.
- `CAPTURE_APP` and every `<NAME>_PAGE` are known settings: `0` hides the Capture app or that dashboard page on a panel, as `SECURITY_TAB=0` does for the Security tab.
- `NAV_ORDER` is a known setting: the order of pages and apps on a panel.
- `NAV_START` is a known setting: the page or app that opens when a panel wakes.

## 0.1.12

- `MESH_LIGHTS` is a known setting: whether a panel takes part in serving Brilliant's Smart Dimmers
  and Smart Plugs.
- `CAMERA_LOCKS`, `CAMERA_POPUP` and `CAMERA_POPUP_PAUSE` are known settings: Home Assistant locks on the
  camera pop-up, and sensors that open it.
- `CAMERA_WIFI_FIRST` is a known setting: Bluetooth makes room for Wi-Fi during live video on an i350 panel.
- Every key in the panel's `overrides.env` is now treated as a runtime override: `get_settings`
  and `poll` show it, and `set_env` purges it when that key is set. Before, only the keys
  listed in `OVERRIDE_KEYS` were, so a setting changed from Home Assistant over MQTT, such as
  `TEXT_SCALE`, `TAB_LABELS` or `MOTION_ENDS_SCREENSAVER`, kept winning over the value `set_env`
  wrote. `OVERRIDE_KEYS` is deprecated and no longer used.
- `get_settings()` and `poll()` mask a secret that is set in `overrides.env` too.
- `ALLOW_ANY_PHOTO_FOLDER` is accepted: lets Home Assistant choose a photo folder outside the one
  in `kiosk.env`.
- `ALLOW_FIRMWARE_BLOCK` is accepted: lets Home Assistant block Brilliant's firmware updates.
- `UNLOCK_SECRET_PIN` is a known setting: a PIN for every unlock on the panel. It is masked like a password.
- `BLUETOOTH_SCAN_LESS` is a known setting: an i.MX6 panel listens for Bluetooth devices less.
- `LOAD_POLL_SECS` is a known setting: seconds between fallback polls of the wired loads.
- `BRILLIANT_LOCKS` is a known setting: `0` turns the check for Brilliant's lock integration off.

## 0.1.11

- `DOORBELL_LOCKS` is a known setting (kiosk v1.7.7).

## 0.1.10

- `Panel.set_env()` with a `SLIDER_*` setting starts, restarts or stops the slider service to match.
- `UNITS` has `ha-kiosk-sliders.service`, so its state and logs can be read.
- The setting new in kiosk v1.7.5 is accepted: `CLOCK_WEIGHT`.

## 0.1.9

- The settings new in kiosk v1.7.4 are accepted: `MOTION_ENDS_SCREENSAVER`,
  `MOTION_SCREENSAVER_GRACE` and `SLIDER_OVERLAY`.
- `Panel.setup_diagnostics()` also works after a failed install: it runs the copy of
  `ha-kiosk-setup` the failure left behind when that is newer than the installed one or the only
  one. A panel without the tool returns `{"state": "not_installed"}` instead of raising.

## 0.1.8

- The kiosk's text size settings are accepted (kiosk v1.7.0): `TEXT_SCALE` and `TAB_LABELS`.

## 0.1.6

- The kiosk's physical slider strip settings are accepted (kiosk v1.6.0): `SLIDER_TARGET_1`..`9`,
  `SLIDER_GANG_1`..`9`, `SLIDER_FEED_1`..`9` and `SLIDER_SLOTS`. `SLIDER_DEBUG` is still accepted
  but no longer used by the kiosk.

## 0.1.5

- Documentation and source links point at the `main` branch again, which now has the library
  and its docs (kiosk v1.5.0).

## 0.1.4

- Documentation links (README, PyPI project URLs) point at files that exist; they pointed at the
  `main` branch, where the library is not published yet.

## 0.1.3

- `Panel.identity()` (new) returns `PanelIdentity(device_id, room)`: the device id and Brilliant's
  room name (`display_name` of `art_config_peripheral`), read by the same Python run on the stock
  message bus. The room is stripped of control characters, cut to 64 characters and `None` when
  empty or unreadable; a failure to read it never fails the device id. `Panel.device_id()` is
  unchanged (it delegates).

## 0.1.2

- **Fix:** a command that times out no longer leaves its process running on the panel. `Panel`
  used asyncssh's `conn.run`, which on a timeout abandons the remote process and its channel; for
  a `set_env` / `reconcile_env` write that meant the `ha-kiosk-setup` flock stayed held. The
  process is now created with `create_process`; on a timeout it is sent SIGKILL and its channel
  is closed, and when the channel does not finish closing within 5 seconds the connection is
  dropped (the next command opens a new one). The command still raises `CannotConnect`
  ("command timed out").

## 0.1.1

Security and correctness fixes found in review; one removal.

- **Security:** a password-only `Panel` no longer offers the host's own `~/.ssh/id_*` keys to the
  panel. asyncssh reads `client_keys=[]` as "load the default keypairs"; `None` is passed now
  (also by `fetch_host_key`). Only a configured key is ever offered.
- **Security:** `set_env` refuses to write when the final text holds a line that is not inert when
  a root shell sources it (an unsafe line already in the saved copy, a bare `A=1;cmd`, junk), and
  names the keys (`InvalidArgument`). `EnvFile.set` drops shadowed earlier assignments of a key,
  and `EnvFile.unsafe_lines()` is new.
- **Security:** host key pins accept `SHA256:...` only, compared case-sensitively. MD5 pins are
  never accepted (`is_md5_fingerprint()` lets a caller say why). **Removed:** `HostKeyInfo.md5`
  (the constructor is now `HostKeyInfo(sha256, algorithm="")`).
- `kiosk_env_from_bundle` validates against the `KEYS` of the `ha-kiosk-setup` inside the bundle
  and never drops a setting silently: an unknown key or a value the tool would refuse raises
  `InvalidArgument` naming it. `KNOWN_KEYS` gained `WEATHER_FX` and is tested to equal the tool's.
- `Panel.device_id()` (new) reads Brilliant's device id from the stock message bus, needing no file
  of the kiosk; `DeviceIdUnavailable` (new) when it cannot.
- `Panel.poll()` no longer starts `ha-kiosk-setup`'s Python interpreter: the setup state is built
  from the files its `status` reads (`status_from_files()`). The `unknown` state is gone from polls.
  The heartbeat's `connected` is read as `ha_connected=True`.
- The section markers of the combined read carry a random per-command nonce, so file content cannot
  forge one.
- `install()` waits for the worst case of a failed install, rollback and stock UI restore
  (`WAIT_ROUNDS` 15, was 8) and does not delete its working directory while the detached job may
  still be running.

## 0.1.0

First release: async SSH client for Brilliant panels running the ha-kiosk (health, `kiosk.env`
read and write with reconciliation of the two copies, units, logs, Brilliant message bus, install
and update through `ha-kiosk-setup`, GitHub releases, version ordering), host key pinning and a
credential-less host key scan.
