// Scene/script button, or an action button (cfg.action). type "alloff" turns off every light (tap twice).
// An action that unlocks, opens or disarms needs a second tap too (needsSecondTap).
import QtQuick 2.15
import "."
import "LovelaceLayout.js" as LovelaceLayout

Tile {
    id: t
    property bool flash: false
    property bool armed: false
    property double armedAt: 0
    readonly property bool allOff: cfg.type === "alloff"
    height: 86 * Theme.u + Theme.grow(13)
    opacity: 1
    color: flash ? Theme.amberSoft : (armed ? "#3a1f1f" : (pressed ? Theme.cardPressed : Theme.card))

    onTapped: {
        if (allOff) {
            if (!armed) { armed = true; disarm.restart(); return; }
            armed = false;
            sent(Ha.callService("light", "turn_off", null, "all"));
        } else if (cfg.action) {          // button card with a perform-action (from an HA dashboard)
            if (Ha.unlockPin && Ha.unlocks(cfg.action.domain, cfg.action.service)) {
                Panel.withPin(t.name, function () {
                    t.sent(Ha.callService(cfg.action.domain, cfg.action.service, cfg.action.data, cfg.action.target));
                    t.flash = true; unflash.restart();
                });
                return;
            }
            if (LovelaceLayout.needsSecondTap(cfg.action, classOf)) {
                var now = Date.now();
                if (!armed) { armed = true; armedAt = now; disarm.restart(); return; }
                if (now - armedAt < 400) return;             // a double-tap is one tap
                armed = false;
            }
            sent(Ha.callService(cfg.action.domain, cfg.action.service, cfg.action.data, cfg.action.target));
        } else {
            var d = entity.split(".")[0];
            if (d === "button" || d === "input_button") sent(Ha.callService(d, "press", null, entity));
            else sent(Ha.callService(d === "script" ? "script" : "scene", "turn_on", null, entity));
        }
        flash = true; unflash.restart();
    }
    function classOf(id) { var e = Ha.get(id); return e && (e.attributes || {}).device_class || null; }
    Timer { id: unflash; interval: 600; onTriggered: t.flash = false }
    Timer { id: disarm; interval: 3000; onTriggered: t.armed = false }

    Column {
        anchors.centerIn: parent
        spacing: 6 * Theme.u
        Icon { anchors.horizontalCenter: parent.horizontalCenter; size: 26; name: t.icon || "palette"
               color: t.armed ? Theme.red : (t.flash ? Theme.amber : Theme.blue) }
        Label { anchors.horizontalCenter: parent.horizontalCenter; size: 13; font.weight: Font.DemiBold
                text: t.armed ? "Tap again" : t.name }
    }
}
