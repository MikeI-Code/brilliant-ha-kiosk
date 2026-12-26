/* Brilliant kiosk: the icon of the Brilliant Panels page, a panel with three touch strips.
 *
 * Home Assistant's sidebar takes icons by name only, so this gives it one: "brilliant:panel".
 * Copy the file to /config/www/ and name it in configuration.yaml, under `frontend:` →
 * `extra_module_url:`, as /local/brilliant-kiosk-icon.js?v=1; then `sidebar_icon: brilliant:panel`
 * for the page. Drawn like Home Assistant's own (Material Design, 24 × 24, one filled shape):
 * the faceplate, with the screen, the three strips and the motion sensor's window cut out. */
export const PANEL_ICON =
  "M4 3H20A2 2 0 0 1 22 5V19A2 2 0 0 1 20 21H4A2 2 0 0 1 2 19V5A2 2 0 0 1 4 3Z" + // the faceplate
  "M4 5V19H10.5V5Z" + // the screen
  "M15.4 5A.8 .8 0 0 0 15.4 6.6H17.2A.8 .8 0 0 0 17.2 5Z" + // the sensor's window
  [12.6, 15.5, 18.4].map((x) => `M${x} 9.3V18.2A.8 .8 0 0 0 ${x + 1.6} 18.2V9.3A.8 .8 0 0 0 ${x} 9.3Z`).join(""); // the strips

const icons = { panel: { path: PANEL_ICON, viewBox: "0 0 24 24" } };
if (typeof window !== "undefined") {
  (window.customIcons ||= {}).brilliant = {
    getIcon: async (name) => icons[name],
    getIconList: async () => Object.keys(icons).map((name) => ({ name })),
  };
  (window.customIconsets ||= {}).brilliant = async (name) => icons[name]; // as older versions ask
}
