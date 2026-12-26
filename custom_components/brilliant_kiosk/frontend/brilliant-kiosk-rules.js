/* Brilliant kiosk: the settings as the pages show them. One entry for each in SECTIONS: where it
 * stands, what it is called, what is said under it, and when it does nothing and why (`unused`).
 *
 * Shared by the settings page (brilliant-kiosk-settings.js) and the hover texts
 * (brilliant-kiosk-tooltips.js). `v` maps the key of a setting to its state in Home Assistant;
 * a setting the panel does not have is undefined. The rules follow ha-kiosk-display.sh and
 * ha-kiosk-capture.py. What a setting does, in a sentence, the panel says itself (`says` in
 * ha-kiosk-mqtt.py); it is shown where an entry here gives no `hint`. */

const off = (v, key) => v[key] === "off";
const zero = (v, key) => v[key] !== undefined && Number(v[key]) === 0;

/* What the screen does by day and at night: the same settings for each. */
export const DAY = {
  level: "day_level", photo: "photo_level",
  close: "idle_dim_secs", secs: "screensaver_secs", share: "idle_brightness", shows: "motion_shows",
};
export const NIGHT = {
  level: "night_level", photo: "night_photo_level",
  close: "night_wake_secs", secs: "night_screensaver_secs", share: "night_idle_brightness", shows: "night_motion_shows",
};
const atNight = (v) => v.night_mode !== "off";
/** How bright the unused screen is, in percent of the full backlight; 100 is "as it was". */
export const shareOf = (v, hour) => Number(v[hour.share] ?? (hour === DAY ? 100 : 0));
/** A backlight level of the panel, 1 to 15, in percent of the full backlight: what the page shows. */
export const percentOf = (level) => Math.round((level * 100) / 15);
/** The level the unused screen starts from, and the setting it is: that of the screensaver, or of the
 * dimmed screen where there is none. It is never brighter than that. */
export const fullLevel = (v, hour) => {
  const key = off(v, "screensaver") ? "dim_level" : hour.photo;
  return { key, level: Number(v[key]) || (key === "photo_level" ? 12 : 4) };
};
/** The level the unused screen is dimmed to. */
export const idleLevel = (v, hour) => {
  const share = shareOf(v, hour);
  return share > 0 ? Math.min(Math.max(1, Math.round((share * 15) / 100)), fullLevel(v, hour).level) : 0;
};
/** Whether the screensaver stays on for as long as nobody uses the screen. */
export const staysOn = (v, hour) => !off(v, "screensaver") && shareOf(v, hour) >= 100;

/** What movement brings up: motion_shows, or its night's own, and two more settings: motion_wake is off
 * where movement does nothing at all, and with motion_ends_screensaver off, as a panel comes, "kiosk"
 * leaves lit photos alone until a touch: that is "screensaver". */
export const broughtUp = (v, hour = DAY) => {
  if (off(v, "motion_wake")) return "nothing";
  return v[hour.shows] === "kiosk" && off(v, "motion_ends_screensaver") && staysOn(v, hour) ? "screensaver" : v[hour.shows];
};
const anyHour = (v, test) => test(DAY) || (atNight(v) && test(NIGHT));

const noScreensaver = (v) => off(v, "screensaver") && "[The screensaver](screensaver_secs) is off.";
const photosIn = (v, hour) =>
  shareOf(v, hour) > 0 || Number(v[hour.secs]) > 0 || /^screensaver/.test(broughtUp(v, hour) || "");
const noPhotosIn = (hour) => (v) =>
  noScreensaver(v) || (!photosIn(v, hour) && `[The screensaver](${hour.secs}) is not shown ${hour === DAY ? "by day" : "at night"}.`);
const noPhotos = (v) =>
  noScreensaver(v) || (!anyHour(v, (hour) => photosIn(v, hour)) && "[The screensaver](screensaver_secs) is never shown.");
const anyPhotos = (v) => v.stock_art !== "color";
const noNight = (v) => off(v, "night_mode") && "[Night mode](night_mode) is off.";
const noCapture = (v) => off(v, "kiosk_capture") && "[Recording at the panel](kiosk_capture) is off.";
const noCamera = (v) =>
  noCapture(v) || (off(v, "capture_video") && "[The camera](capture_video) is off for recording.");
const noLive = (v) => noCamera(v) || (off(v, "capture_live_view") && "[Camera Live View](capture_live_view) is off.");
const notAllowed = (v) => off(v, "live_view_allowed") && "The [Live View](live_view_allowed) is paused.";
const noStills = (v) =>
  noLive(v) || notAllowed(v) || (zero(v, "capture_live_still_secs") && "[Dashboard pictures](capture_live_still_secs) are off.");
/** The colors and the direction of a screensaver color as the panel keeps it: "#1b2a41", or
 * "#1b2a41 #5b7fa6 180" for a gradient, its direction in degrees as in CSS. */
export function readColors(text) {
  const colors = String(text ?? "").toLowerCase().match(/#[0-9a-f]{6}\b/g) || ["#000000"];
  const angle = colors.length > 1 ? Number(/ (\d+)$/.exec(text)?.[1] ?? 180) : 180;
  return { colors, angle };
}
export const writeColors = ({ colors, angle }) => (colors.length > 1 ? [...colors, angle].join(" ") : colors[0]);

/** What someone typed as a hex value ("abc", "#1B2A41"), as "#1b2a41"; null where it is none. */
export function hexColor(text) {
  const hex = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(text.trim())?.[1].toLowerCase();
  return hex ? `#${hex.length === 3 ? hex.replace(/./g, "$&$&") : hex}` : null;
}

/** Whether the panel can tell strong from slight movement. */
export const measuresStrength = (v) =>
  v.motion_strength !== undefined ? v.motion_strength === "on" : v.panel_generation !== "i.MX6";
/** Whether movement keeps the controls open, as a touch does. */
const moving = (v) => v.motion_keeps_open === "on";
const staged = (v) => anyHour(v, (hour) => broughtUp(v, hour) === "screensaver_then_kiosk");
const notStaged = (v) => !staged(v) && "Only for the [choice](motion_shows) that shows the photos first and then the controls.";
const noStrength = (v) =>
  notStaged(v) ||
  (!measuresStrength(v) && "This panel does not report how strong a movement is: only [the time below](motion_strong_secs) counts.");

const noSmartDim = (v) => off(v, "smart_dim") && "[Smart dimming](smart_dim) is off.";

export const HOLD_SECS = 12; // how long a panel without a motion score reports one movement (MOTION_HOLD_SECS)

/** `s` seconds with their units: "15 sec", "1 min 30 sec", "1 hr" */
export const spelled = (s) =>
  [[Math.floor(s / 3600), "hr"], [Math.floor((s % 3600) / 60), "min"], [s % 60, "sec"]]
    .filter(([n]) => n)
    .map(([n, unit]) => `${n} ${unit}`)
    .join(" ") || "0 sec";

const SLOW = " [slow performance]";
const isOld = (v) => v.panel_generation === "i.MX6";

/** What the row for the photos of one's own says. */
export const photoHint = (v) =>
  "The panel shows the JPEG and PNG photos in the folder of Home Assistant's media library chosen here: one of its " +
  "own, or All photos for everything in the library (Media, My media), the other panels' folders too. Add photos " +
  "puts new ones into that folder. " +
  "If there are no photos, the built-in pictures show as a backup. " +
  "It may take up to half an hour for photo changes to appear on the panels.";

/* The two entries of a setting there is one of for the day and one for the night. They share a row, side
 * by side: `about` is said under its name, `hint` under each. */
const bothHours = (part, { label, hint, unused, about, ...rest }) =>
  [[DAY, "Day Mode"], [NIGHT, "Night Mode"]].map(([hour, column]) => {
    const why = typeof unused === "function" ? unused(hour) : null;
    return {
      ...rest, key: hour[part], hour, column, about, label,
      hint: hint?.(hour),
      ...(hour === NIGHT ? { only: atNight, unused: (v) => noNight(v) || why?.(v) } : why && { unused: why }),
    };
  });

/* One entry per setting. `under` nests it below another one; `kind` replaces the control its
 * entity would get; `hint` replaces the panel's own explanation; `options` names the choices. */
export const SECTIONS = [
  {
    title: "Lights",
    icon: "M12,2A7,7 0 0,0 5,9C5,11.38 6.19,13.47 8,14.74V17A1,1 0 0,0 9,18H15A1,1 0 0,0 16,17V14.74C17.81,13.47 19,11.38 19,9A7,7 0 0,0 12,2M9,21A1,1 0 0,0 10,22H14A1,1 0 0,0 15,21V20H9V21Z",
    items: [
      { key: "gesture_lights", kind: "lights", label: "Two-finger gestures control" },
      { match: /^load_name_(\d+)$/, kind: "load" },
      {
        match: /^slider_target_(\d)$/,
        kind: "strip",
        label: (n) => `Touch Slider #${n} controls:`,
        hint: "Tap the slider to switch the light, slide to dim it.",
      },
      {
        match: /^slider_feed_(\d)$/,
        kind: "feed",
        label: (n) => `Wired light that powers Touch Slider #${n}'s bulbs`,
        under: 1,
        hint: "The slider switches it on when the smart bulbs need power.",
      },
      {
        key: "slider_slide_off",
        label: "Slide all the way down to turn off",
        hint: "Off: sliding down stops at the lowest brightness, and only a tap turns the light off.",
      },
      {
        key: "slider_overlay",
        label: "Show slider names and levels on the screen",
        hint: "While you use a touch slider, a pop-up on the panel shows each slider's light and how bright it is.",
      },
    ],
  },
  {
    title: "Night Mode",
    icon: "M17.75,4.09L15.22,6.03L16.13,9.09L13.5,7.28L10.87,9.09L11.78,6.03L9.25,4.09L12.44,4L13.5,1L14.56,4L17.75,4.09M21.25,11L19.61,12.25L20.2,14.23L18.5,13.06L16.8,14.23L17.39,12.25L15.75,11L17.81,10.95L18.5,9L19.19,10.95L21.25,11M18.97,15.95C19.8,15.87 20.69,17.05 20.16,17.8C19.84,18.25 19.5,18.67 19.08,19.07C15.17,23 8.84,23 4.94,19.07C1.03,15.17 1.03,8.83 4.94,4.93C5.34,4.53 5.76,4.17 6.21,3.85C6.96,3.32 8.14,4.21 8.06,5.04C7.79,7.9 8.75,10.87 10.95,13.06C13.14,15.26 16.1,16.22 18.97,15.95M17.33,17.97C14.5,17.81 11.7,16.64 9.53,14.5C7.36,12.31 6.2,9.5 6.04,6.68C3.23,9.82 3.34,14.64 6.35,17.66C9.37,20.67 14.19,20.78 17.33,17.97Z",
    items: [
      { key: "night_mode",
        hint: "On: Enables separate nighttime options for many settings, including [how long to show controls](idle_dim_secs), [what motion detection does](motion_shows), " +
          "and [how bright the backlight is on the screensaver](photo_level).\nOff: One setting for day and night operation." },
      { key: "night_source", unused: noNight, kind: "night", label: "When is it night?", under: 1 },
      { key: "night_tint", unused: noNight, under: 1 },
      { key: "night_tint_strength", unused: (v) => noNight(v) || (off(v, "night_tint") && "[Night red tint](night_tint) is off."), under: 2,
        hint: "How red the screen gets with [Night red tint](night_tint) on. 100 % = red only, lower keeps some of the other colors." },
    ],
  },
  {
    title: "Motion",
    icon: "M10,0.2C9,0.2 8.2,1 8.2,2C8.2,3 9,3.8 10,3.8C11,3.8 11.8,3 11.8,2C11.8,1 11,0.2 10,0.2M15.67,1A7.33,7.33 0 0,0 23,8.33V7A6,6 0 0,1 17,1H15.67M18.33,1C18.33,3.58 20.42,5.67 23,5.67V4.33C21.16,4.33 19.67,2.84 19.67,1H18.33M21,1A2,2 0 0,0 23,3V1H21M7.92,4.03C7.75,4.03 7.58,4.06 7.42,4.11L2,5.8V11H3.8V7.33L5.91,6.67L2,22H3.8L6.67,13.89L9,17V22H10.8V15.59L8.31,11.05L9.04,8.18L10.12,10H15V8.2H11.38L9.38,4.87C9.08,4.37 8.54,4.03 7.92,4.03Z",
    items: [
      {
        key: "motion_wake_score",
        label: "Movement strength for wake",
        ends: ["Slight", "Strong"],
        hint:
          "Lower notices smaller movements, and wakes the screen sooner as you walk up. If it lights up with nobody " +
          "there, raise it. The panel's Motion sensor in Home Assistant goes by it too.",
      },
      ...bothHours("shows", {
        label: "Movement brings up",
        kind: "motion", // with motion_ends_screensaver and motion_wake, which have no rows of their own
        options: {
          nothing: "Nothing",
          kiosk: "Controls right away",
          screensaver: "Photos until touched",
          screensaver_then_kiosk: "Photos, then controls if motion continues",
        },
        hint: (hour) => (v) => motionStory(v, hour),
      }),
      {
        key: "motion_stay_score", unused: noStrength,
        label: "How strong the movement must be to open the controls",
        ends: ["Slight", "Strong"],
        under: 1,
        only: staged,
        hint: "The panel measures strength, not distance: 0 is nobody moving, walking up to it is about 60 to 100.",
      },
      {
        key: "motion_strong_secs", unused: notStaged,
        label: "How long it must stay that strong",
        name: (v) => (measuresStrength(v) ? "How long it must stay that strong" : "How long the movement must go on"),
        // A panel that only says "movement" says so for up to HOLD_SECS after one: the time counts from there.
        plus: (v) => (measuresStrength(v) ? 0 : HOLD_SECS),
        kind: "duration",
        under: 1,
        only: staged,
        hint: (v) =>
          measuresStrength(v)
            ? "The panel measures about once a second. Raise it if people who only walk past open the controls."
            : `This panel reports one movement for up to ${HOLD_SECS} seconds, so ${HOLD_SECS + 1} seconds is the least that ` +
              "shows someone is still there. Raise it if people who only walk past open the controls.",
      },
      {
        key: "motion_keeps_open",
        label: "Motion detected keeps the controls open",
        hint: stayStory,
      },
      {
        key: "motion_clear_secs",
        kind: "duration",
        label: "Report the room as empty after",
        hint:
          "For Home Assistant's Motion sensor: how long after the last movement it changes to \"no motion\". " +
          "It changes nothing on the panel's screen.",
      },
    ],
  },
  {
    title: "Backlight",
    icon: "M12,18V6A6,6 0 0,1 18,12A6,6 0 0,1 12,18M20,15.31L23.31,12L20,8.69V4H15.31L12,0.69L8.69,4H4V8.69L0.69,12L4,15.31V20H8.69L12,23.31L15.31,20H20V15.31Z",
    items: [
      ...bothHours("level", {
        label: "Maximum backlight for Controls",
        unused: (hour) => hour === NIGHT && ((v) => v.smart_dim === "on" && "[Smart dimming](smart_dim) sets the screen backlight at night."),
        about: (v) =>
          "How bright the screen is while the controls are open." +
          (off(v, "smart_dim") ? "" : " With [Smart dimming](smart_dim) on, this is for a bright room and it goes lower as the room gets darker."),
      }),
      ...bothHours("photo", {
        label: "Maximum backlight for Screensaver",
        unused: noPhotosIn,
        about: "How bright the screensaver is. With [Smart dimming](smart_dim) on, this is for a bright room and it goes lower as the room gets darker.",
      }),
      {
        key: "smart_dim",
        hint:
          "Lowers the screen backlight as the room gets darker, between [Darkest screen backlight](min_level) and [Maximum backlight for Controls](day_level). It goes by the " +
          "[light sensor](light_sensor) chosen below. Without one it estimates how bright the room is from the time of day and from " +
          "whether the room's lights are on.",
      },
      {
        key: "light_sensor", unused: noSmartDim,
        kind: "sensor",
        label: "Light sensor",
        hint: "A lux sensor of Home Assistant in the panel's room, if there is one. It replaces the estimate.",
        under: 1,
      },
      {
        key: "min_level", unused: noSmartDim,
        label: "Darkest screen backlight",
        hint: "The lowest screen backlight [Smart dimming](smart_dim) goes down to in a dark room.",
        under: 1,
      },
      {
        key: "dim_level",
        label: "Dimmed screen backlight",
        only: (v) => off(v, "screensaver"),
        hint: "How bright the screen is where this panel dims it instead of showing the screensaver.",
      },
    ],
  },
  {
    title: "Screensaver",
    icon: "M8.5,13.5L11,16.5L14.5,12L19,18H5M21,19V5C21,3.89 20.1,3 19,3H5A2,2 0 0,0 3,5V19A2,2 0 0,0 5,21H19A2,2 0 0,0 21,19Z",
    items: [
      {
        key: "stock_art", unused: noPhotos,
        label: "Screensaver Background",
        listed: true,
        options: { fallback: "My Photos", only: "Built-in Pictures", mix: "Both", color: "Color" },
        hint: (v) =>
          ({
            only: "The pictures that came with the panel.",
            mix: "Your photos from Home Assistant's media library, mixed with the pictures that came with the panel.",
            color: "The clock and weather on one color or a gradient.",
          })[v.stock_art] || "Your photos from Home Assistant's media library.",
      },
      {
        // The folder of the media library to show, and beside it the buttons that fill it.
        key: "ha_photo_folder", unused: noScreensaver,
        kind: "folder",
        label: "My Photos",
        hint: photoHint,
        under: 1,
        only: (v) => v.stock_art !== "only" && anyPhotos(v),
      },
      {
        key: "photo_secs", unused: noPhotos, kind: "duration", label: "Show each photo for", under: 1,
        only: anyPhotos,
      },
      {
        key: "screensaver_color", unused: noPhotos,
        kind: "color",
        label: "Screensaver Color",
        hint: "Pick a color or type its hex value, such as #1B2A41. Two to four colors make a gradient.",
        under: 1,
        only: (v) => v.stock_art === "color",
      },
      { key: "screensaver_weather", unused: noPhotos },
    ],
  },
  {
    title: "When Nobody Is Using the Screen",
    icon: "M12,20A7,7 0 0,1 5,13A7,7 0 0,1 12,6A7,7 0 0,1 19,13A7,7 0 0,1 12,20M19.03,7.39L20.45,5.97C20,5.46 19.55,5 19.04,4.56L17.62,6C16.07,4.74 14.12,4 12,4A9,9 0 0,0 3,13A9,9 0 0,0 12,22C17,22 21,17.97 21,13C21,10.88 20.26,8.93 19.03,7.39M11,14H13V8H11M15,1H9V3H15V1Z",
    items: [
      ...bothHours("close", {
        label: "Close controls after:",
        kind: "duration",
        about: (v) =>
          moving(v)
            ? "Counted from the last touch or movement, because [movement keeps the controls open](motion_keeps_open)."
            : "Counted from the last touch.",
      }),
      ...bothHours("secs", {
        label: "Then show the screensaver for:",
        kind: "saver",
        about: "Before the screen turns off or gets darker. Where movement brings up the photos, each movement starts the time over.",
      }),
      ...bothHours("share", {
        label: "Then return to the default inactive brightness:",
        kind: "share",
        unused: (hour) => (v) => staysOn(v, hour) && `[The screensaver](${hour.secs}) is always on.`,
        about: "Until someone touches it, or moves if movement brings something up.",
        hint: (hour) => (v) => {
          const { key, level } = fullLevel(v, hour);
          return `[${key === "dim_level" ? "Dimmed screen backlight" : "Maximum backlight for Screensaver"}](${key}) is set to ${percentOf(level)} %.`;
        },
      }),
    ],
  },
  {
    title: "Sound & Voice",
    icon: "M14,3.23V5.29C16.89,6.15 19,8.83 19,12C19,15.17 16.89,17.84 14,18.7V20.77C18,19.86 21,16.28 21,12C21,7.72 18,4.14 14,3.23M16.5,12C16.5,10.23 15.5,8.71 14,7.97V16C15.5,15.29 16.5,13.76 16.5,12M3,9V15H7L12,20V4L7,9H3Z",
    items: [
      { key: "kiosk_voice" },
      { key: "speaker_volume" },
      { key: "kiosk_intercom" },
      { key: "intercom_mic", unused: (v) => off(v, "kiosk_intercom") && "[Intercom](kiosk_intercom) is off.", under: 1 },
    ],
  },
  {
    title: "Camera & Live View",
    icon: "M17,10.5V7A1,1 0 0,0 16,6H4A1,1 0 0,0 3,7V17A1,1 0 0,0 4,18H16A1,1 0 0,0 17,17V13.5L21,17.5V6.5L17,10.5Z",
    items: [
      {
        key: "kiosk_capture",
        label: "Recording at the panel",
        hint:
          "Allows basic recording functionality on the panel. Adds the Capture tab to the panel interface. " +
          "The [camera settings below](capture_video) need it. The [Voice satellite](kiosk_voice) and [Intercom](kiosk_intercom) features do not.",
      },
      {
        key: "capture_video", unused: noCapture,
        label: "Use the camera",
        hint: "The Capture tab then also takes photos and short video clips. Off: it records sound only, and there is no [Live View](capture_live_view).",
        under: 1,
      },
      {
        key: "capture_hide_tab", unused: noCapture,
        label: "Disable Capture Tab in UI",
        hint:
          "Removes the Capture tab from the panel's screen and frees the memory it takes. [Live View](capture_live_view) keeps working, and " +
          "Home Assistant can still record it. Only the panel's own recorder (voice clips, snapshots, short videos) is " +
          "off, for Home Assistant too.",
        under: 2,
      },
      {
        key: "capture_live_view", unused: noCamera,
        label: "Camera Live View",
        hint: "Sets the feature up: with this on, Home Assistant can show this panel's camera. Off removes it altogether.",
        under: 2,
      },
      {
        key: "live_view_allowed", unused: (v) => noLive(v) || (v.live_view === "blocked" && "Someone pressed Stop on the panel. It can be turned on again 30 minutes after that."),
        kind: "live",
        label: "Live View status",
        hint:
          "Not a setting: what the Live View is doing now. The panel pauses it by itself when [the time limit below](capture_live_max_secs) runs " +
          "out, or when someone presses Stop on the panel. Resume lets Home Assistant open the camera again; after a Stop " +
          "the panel allows that 30 minutes later.",
        under: 3,
      },
      {
        key: "capture_live_max_secs", unused: noLive,
        kind: "duration",
        zero: "No limit",
        zeroLast: true,
        max: 3600,
        label: "Automatically turn off Live View after set time",
        under: 3,
        hint:
          "For a picture someone forgot to close. While it is open the camera and its red light stay on, " +
          "the room can be seen, and the panel cannot take other pictures. From 30 seconds to 1 hour; all the " +
          "way to the right is no limit.",
      },
      {
        key: "capture_live_size", unused: noLive,
        label: "Camera resolution",
        hint: "For the [Live View](capture_live_view). 1280 × 720 is sharpest but performs worse on 1st gen models.",
        under: 3,
        options: (v) => ({
          "640x360": "Standard (640 × 360)",
          "1280x720": `Sharp (1280 × 720)${isOld(v) ? SLOW : ""}`,
        }),
      },
      {
        key: "capture_live_fps", unused: noLive,
        label: "Frames Per Second",
        hint: "Higher is smoother but performs worse on 1st gen models.",
        under: 3,
        options: (v) => ({ 15: `15${isOld(v) ? SLOW : ""}`, 30: `30${isOld(v) ? SLOW : ""}` }),
      },
      {
        key: "capture_live_h264", unused: noLive,
        kind: "format",
        label: "Video format",
        hint: (v) =>
          v.capture_live_h264 === "off"
            ? "Every frame is sent as a picture of its own: more network, no sound. Home Assistant's camera for " +
              "this panel must be given the picture-by-picture address."
            : "Normal video: less network, and it can have sound. Home Assistant's camera for this panel must be " +
              "given the compressed address.",
        under: 3,
      },
      {
        key: "capture_live_audio", unused: (v) => noLive(v) || (off(v, "capture_live_h264") && "Only [compressed video](capture_live_h264) can have sound."),
        label: "Sound",
        hint: "Bundle audio from the microphone into the [compressed stream](capture_live_h264).",
        under: 4,
        only: (v) => v.capture_live_h264 !== "off",
      },
      {
        key: "capture_live_quality", unused: noLive,
        label: "JPEG frame quality",
        hint: "Sharpness of each frame, 30 to 85. The [dashboard pictures below](capture_live_still_secs) use it too.",
        under: 4,
        only: (v) => v.capture_live_h264 === "off",
      },
      {
        key: "capture_live_notice", unused: noLive,
        label: "Show a bar on the panel while someone watches",
        hint:
          "Show a red Camera live bar with a Stop button on the panel while someone watches. The red recording " +
          "LED lights up whether this is on or off.",
        under: 3,
      },
      {
        key: "capture_live_still_secs", unused: (v) => noLive(v) || notAllowed(v),
        kind: "duration",
        zero: "Off",
        label: "New dashboard picture every",
        hint: "The red camera light flashes for each picture.",
        under: 3,
      },
      { key: "capture_live_still_motion", unused: noStills, label: "Also when someone moves", hint: "In front of the panel.", under: 4 },
      {
        key: "capture_live_still_always", unused: noStills,
        label: "Keep taking pictures when nobody is looking",
        hint: "Off: only while a Home Assistant dashboard shows this camera. On: all day and night, so a recent picture is ready as soon as you open one.",
        under: 4,
      },
      {
        key: "capture_live_quality", unused: noLive,
        id: "still_quality",
        label: "Dashboard picture quality",
        hint: "Sharpness, 30 to 85. [Compressed video](capture_live_h264) has its own quality.",
        under: 4,
        only: (v) => v.capture_live_h264 !== "off",
      },
    ],
  },
  {
    title: "System",
    icon: "M12,15.5A3.5,3.5 0 0,1 8.5,12A3.5,3.5 0 0,1 12,8.5A3.5,3.5 0 0,1 15.5,12A3.5,3.5 0 0,1 12,15.5M19.43,12.97C19.47,12.65 19.5,12.33 19.5,12C19.5,11.67 19.47,11.34 19.43,11L21.54,9.37C21.73,9.22 21.78,8.95 21.66,8.73L19.66,5.27C19.54,5.05 19.27,4.96 19.05,5.05L16.56,6.05C16.04,5.66 15.5,5.32 14.87,5.07L14.5,2.42C14.46,2.18 14.25,2 14,2H10C9.75,2 9.54,2.18 9.5,2.42L9.13,5.07C8.5,5.32 7.96,5.66 7.44,6.05L4.95,5.05C4.73,4.96 4.46,5.05 4.34,5.27L2.34,8.73C2.21,8.95 2.27,9.22 2.46,9.37L4.57,11C4.53,11.34 4.5,11.67 4.5,12C4.5,12.33 4.53,12.65 4.57,12.97L2.46,14.63C2.27,14.78 2.21,15.05 2.34,15.27L4.34,18.73C4.46,18.95 4.73,19.03 4.95,18.95L7.44,17.94C7.96,18.34 8.5,18.68 9.13,18.93L9.5,21.58C9.54,21.82 9.75,22 10,22H14C14.25,22 14.46,21.82 14.5,21.58L14.87,18.93C15.5,18.67 16.04,18.34 16.56,17.94L19.05,18.95C19.27,19.03 19.54,18.95 19.66,18.73L21.66,15.27C21.78,15.05 21.73,14.78 21.54,14.63L19.43,12.97Z",
    items: [
      {
        key: "security_hide_tab",
        label: "Disable Security Tab in UI",
        hint:
          "Removes the Security tab from the panel's screen: arming, disarming, locks, and its camera pictures. The " +
          "alarm's status on Home and doorbell pop-ups stay. To disarm, use the Ring app or a keypad.",
      },
      { key: "firmware_updates_disabled" },
    ],
  },
];

/* How long the controls stay, and where those times are set. */
export function stayStory(v) {
  const time = (hour, usual) => spelled(Number(v[hour.close]) || usual);
  return (
    `They close ${time(DAY, 300)} after the last touch${moving(v) ? " or movement, however slight" : ", even if someone is still moving"}` +
    `${atNight(v) ? ` (${time(NIGHT, 180)} at night)` : ""}. To change the time, use [Close controls after](idle_dim_secs).`
  );
}

/* What the chosen way of waking does, with the numbers set around it. */
export function motionStory(v, hour = DAY) {
  const shows = broughtUp(v, hour) ?? "kiosk";
  if (shows === "nothing") return "Only a touch opens the controls.";
  if (shows === "kiosk") return "Any movement opens the controls.";
  // Photos that stay up have nothing to be brought up: movement makes the dimmed ones bright again.
  const { key, level } = fullLevel(v, hour);
  const idle = idleLevel(v, hour);
  const lights = v.screensaver === "off" ? "Any movement lights the dimmed screen"
    : idle >= level ? "The photos are always up"
    : idle ? `The photos are already up at ${percentOf(idle)} %. Any movement brightens them to [${percentOf(level)} %](${key})`
    : "Any movement lights the photos";
  if (shows === "screensaver") {
    const secs = Number(v[hour.secs]) || 60; // as ha-kiosk-display.sh: a minute where the time is 0
    return staysOn(v, hour)
      ? "The photos stay until you touch the screen."
      : `${lights} for ${spelled(Math.max(10, secs))}. A touch opens the controls.`;
  }
  if (!measuresStrength(v))
    return (
      `${lights}. This panel does not report how strong a movement is, so it opens the ` +
      `controls after ${spelled(HOLD_SECS + Math.max(1, Number(v.motion_strong_secs) || 1))} of movement without a break.`
    );
  const secs = Number(v.motion_strong_secs);
  const hold = secs ? `stays at strength ${v.motion_stay_score} or more for ${spelled(secs)}` : `reaches strength ${v.motion_stay_score}`;
  return (
    `${lights}. The controls open once the movement ${hold}: [both sliders below](motion_stay_score) ` +
    "count together."
  );
}

/* The settings that have no row of their own: those of "When is it night?" and of "Movement brings up". */
const PARTS = {
  motion_ends_screensaver: (v) => noScreensaver(v) || (off(v, "motion_wake") && "[Movement](motion_shows) brings up nothing.") ||
    (!anyHour(v, (hour) => v[hour.shows] === "kiosk") && "Only for the [choice](motion_shows) that shows the controls right away.") ||
    (!anyHour(v, (hour) => staysOn(v, hour)) && "[The screensaver](screensaver_secs) does not stay on: movement always opens the controls."),
  sleep_start: noNight,
  sleep_end: noNight,
  night_entity: (v) => noNight(v) || (v.night_source === "clock" && "The night goes by set times."),
};
const RULES = Object.fromEntries(
  SECTIONS.flatMap((section) => section.items)
    .filter((item) => item.key && item.unused)
    .map((item) => [item.key, item.unused])
);

/** What the Appearance page sets (brilliant-kiosk-appearance.js), copied to other panels like a section. */
export const APPEARANCE = {
  title: "Appearance",
  items: [
    { key: "custom_theme" },
    {
      key: "theme",
      label: "Theme",
      options: {
        default: "Default", black: "Black", monochrome: "Monochrome", midnight: "Midnight", forest: "Forest", dusk: "Dusk", light: "Light",
        almond: "Almond", custom: "Custom",
      },
    },
    {
      key: "text_scale",
      label: "Text Size",
      options: { "1.0": "Normal", 1.15: "Larger (115 %)", 1.25: "Large (125 %)", 1.5: "Largest (150 %)" },
    },
    { key: "tab_labels", label: "Tab Names", options: { auto: "Automatic", on: "Always", off: "Never" } },
  ],
};

/* Set before the switch it belongs to: a panel with its microphone locked takes recording only
 * once the camera is on. */
export const SET_FIRST = "capture_video";

/* Texts here name another setting as [words](its key): the settings page makes a link of it. */
const LINK = /\[([^\]]+)\]\((\w+)\)/;
/** `text` as its plain parts and its links to other settings: ["Raise ", ["Day brightness", "day_level"], "."] */
export const partsOf = (text) => {
  const cut = text.split(new RegExp(LINK, "g"));
  return cut.flatMap((part, i) => (i % 3 === 2 ? [] : i % 3 ? [[part, cut[i + 1]]] : part ? [part] : []));
};
export const withoutLinks = (text) => partsOf(text).map((part) => (typeof part === "string" ? part : part[0])).join("");

/** Why the setting `key` does nothing now, or "" when it does something. */
export const unusedBecause = (key, v) => withoutLinks(whyUnused(key, v));

/** The same, with links to the settings it names. */
export function whyUnused(key, v) {
  const strip = /^slider_(gang|feed)_(\d)$/.exec(key);
  if (strip) {
    const light = (v[`slider_target_${strip[2]}`] || "").startsWith("light.");
    if (strip[1] === "feed") return light ? "" : "Only for a slider that controls smart bulbs.";
    return light && !v[`slider_feed_${strip[2]}`] ? "The slider controls no wired light." : "";
  }
  return (RULES[key] || PARTS[key])?.(v) || "";
}

/** The key of a panel's entity from its unique id, or "" for any other entity. */
export function keyOf(uniqueId) {
  return /^brilliant_[0-9a-f]{12}_(.+)$/.exec(uniqueId || "")?.[1] || "";
}

/** {device id: {key: entity id}} for every panel in Home Assistant's entity registry. */
export function panelsOf(registry) {
  const panels = {};
  for (const e of registry) {
    const key = e.platform === "mqtt" && e.device_id && !e.disabled_by && keyOf(e.unique_id);
    if (key) (panels[e.device_id] ||= {})[key] = e.entity_id;
  }
  for (const [id, keys] of Object.entries(panels)) if (!keys.screensaver) delete panels[id];
  return panels;
}

/** What a setting is set to. A switch that another switch keeps off says off, and beside it what is
 * stored for when it can work again (the panel's `stored`): the page shows that choice, greyed by
 * the rules here. One that a privacy lock keeps off stays off: no rule here knows of the locks, and
 * the panel names the lock when it refuses to turn it on. */
export function shownOf(id, state) {
  const { stored, blocked_by: by = "" } = state.attributes || {};
  const locked = /^locked_by_|^microphone_locked_and_camera_off$/.test(by);
  return id.startsWith("switch.") && stored && !locked ? stored.toLowerCase() : state.state;
}

/** {key: state} of one panel; what is unavailable or not known yet is left out. */
export function valuesOf(entities, states) {
  const v = {};
  for (const [key, id] of Object.entries(entities)) {
    const state = states[id]?.state;
    // An empty text is "unknown" after a restart of Home Assistant: brokers keep no empty message.
    if (state === "unknown" && id.startsWith("text.")) v[key] = "";
    else if (state !== undefined && state !== "unavailable" && state !== "unknown") {
      v[key] = shownOf(id, states[id]);
    }
  }
  const strength = states[entities.panel_generation]?.attributes?.motion_strength;
  if (strength !== undefined) v.motion_strength = strength ? "on" : "off";
  return v;
}
