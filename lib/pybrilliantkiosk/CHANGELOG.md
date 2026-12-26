# Changelog

## Unreleased

- `install_ssh_guard()` installs a key given without a newline at its end. Before, the guard skipped
  that last line, so with a single key none was installed. The guard also no longer glues a new key
  to an `authorized_keys` whose last line has no newline. A panel that already has the guard gets
  this when `install_ssh_guard()` is run again.
- `get_settings()` and `poll()` mask a secret that is set in `overrides.env` too.
- `kiosk_env_from_bundle()` raises `ReleaseError` for a bundle that is cut short or damaged.
- A command whose call is cancelled is stopped on the panel and its channel closed, as after a
  timeout. Before, it went on unseen and could keep the setup tool's lock.
- `SLIDER_SLIDE_OFF` is accepted: whether sliding a touch slider all the way down turns the light off.
- `CAPTURE_HIDE_TAB` is accepted: no Capture tab on the panel's screen.
- `SECURITY_HIDE_TAB` is accepted: no Security tab on the panel's screen.
- `SCREENSAVER_COLOR` is accepted: the color or gradient the screensaver shows with `STOCK_ART=color`.
- `SCREENSAVER_SECS` is accepted: how long the screensaver stays on after the controls close. So are
  the night's own `NIGHT_LEVEL`, `NIGHT_SCREENSAVER_SECS`, `NIGHT_IDLE_BRIGHTNESS`, `NIGHT_MOTION_SHOWS` and
  `NIGHT_PHOTO_LEVEL`.
- `UI_THEME` and `UI_STYLE` are accepted: the theme of the panel's screens, and a custom one.
- `FACEPLATE_COLOR` is accepted: the colour of the panel's faceplate, read only by the page in Home
  Assistant.
- An env value may not hold a C1 control character (U+007F-009F), U+2028 or U+2029, as on the
  panel, and `EnvFile.parse` ends a line at a newline (or CR LF) only, as the shell that sources
  the file does. `str.splitlines()` also ended one at U+0085, U+2028 and U+2029, so a value
  holding one of them was read as several lines, the middle one as a setting of its own.
- Every key in the panel's `overrides.env` is now treated as a runtime override: `get_env` /
  `get_settings` show it and `set_env` purges it when that key is set. Before, only the keys
  listed in `OVERRIDE_KEYS` were, so `TEXT_SCALE`, `TAB_LABELS` and `MOTION_ENDS_SCREENSAVER`
  set from Home Assistant kept winning after a `set_env`. `OVERRIDE_KEYS` is deprecated and frozen.
- `OVERRIDE_KEYS` has the settings the kiosk's new Home Assistant entities write as runtime
  overrides: the screen timing and brightness keys, `STOCK_ART`, `KIOSK_CAPTURE`, `CAPTURE_VIDEO`,
  `CAPTURE_LIVE_*`, `KIOSK_VOICE`, `KIOSK_INTERCOM`, `INTERCOM_MIC`, `LOAD_NAMES` and
  `SLIDER_TARGET/GANG/FEED_1`..`9`. `get_settings()` shows such a value and `set_env()` for the
  same key removes it. No new setting name.
- `LOAD_NAMES` is accepted: the names of a panel's wired lights in Home Assistant, comma-separated
  in gang order (the kiosk now publishes one light per wired load).
- The kiosk's night settings are accepted: `NIGHT_SOURCE`, `NIGHT_ENTITY`, `NIGHT_TINT` and
  `NIGHT_TINT_STRENGTH`. They and `SLEEP_START` / `SLEEP_END` are in `OVERRIDE_KEYS`: the kiosk's
  Night start, Night end, Night source, Night entity, Night red tint and Night red tint strength
  entities write them as runtime overrides, so `get_settings()` shows such a value and
  `set_env()` for the same key removes it.
- The kiosk's live view settings are accepted: `CAPTURE_LIVE_VIEW`, `CAPTURE_LIVE_MAX_SECS`,
  `CAPTURE_LIVE_FPS` and `CAPTURE_LIVE_QUALITY`. `secrets_present` of the status read without
  the setup tool also reports the live view's secret file (`/var/lib/ha-kiosk/capture-live-secret`),
  as the tool does.
- `Panel.install()` refuses a kiosk bundle from before the i350 port on a panel that is not an
  i.MX6 (`UnsupportedPanel`, new; nothing on the panel is changed). Such a bundle's display
  drop-in stopped Brilliant's `message_bus` there until the installer's rollback removed it.
  Installs on i.MX6 panels are unchanged.
- The kiosk's idle display and motion settings are accepted: `IDLE_BRIGHTNESS`, `MOTION_SHOWS`,
  `MOTION_KEEPS_OPEN`, `MOTION_STAY_SCORE`, `MOTION_STRONG_SECS`, `MOTION_STAY_SECS`, `MOTION_HOLD_SECS` and
  `MOTION_WAKE_SCORE`.
- `IDLE_BRIGHTNESS`, `MOTION_SHOWS` and `MOTION_STAY_SCORE` are in `OVERRIDE_KEYS`: the kiosk's
  Idle brightness, Motion shows and Kiosk motion strength entities write them as runtime
  overrides, so `get_settings()` now shows such a value and `set_env()` for the same key removes
  it. Before, a value set from one of those entities stayed in force after `set_env()`.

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
