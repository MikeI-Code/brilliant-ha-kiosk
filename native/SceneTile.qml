// Scene/script button, or an action button (cfg.action). type "alloff" turns off every light (tap twice),
// as does a button with a confirmation in HA's dashboard, and one that unlocks or opens a way in.
import QtQuick 2.15
import "."
import "LovelaceLayout.mjs" as LovelaceLayout

Tile {
    id: t
    property bool flash: false
    property bool armed: false
    readonly property bool allOff: cfg.type === "alloff"
    function twice() {
        return allOff || !!cfg.confirm || LovelaceLayout.guarded(cfg.action, function (e) {
            var s = Ha.get(e); return s ? s.attributes.device_class : ""; });
    }
    height: 86 * Theme.u + Theme.grow(13)
    opacity: 1
    color: flash ? Theme.amberSoft : (armed ? Theme.redSoft : (pressed ? Theme.cardPressed : Theme.card))

    onTapped: {
        if (!armed && twice()) { armed = true; disarm.restart(); return; }
        armed = false;
        if (allOff) {
            sent(Ha.callService("light", "turn_off", null, "all"));
        } else if (cfg.action) {          // button card with a perform-action (from an HA dashboard)
            sent(Ha.callService(cfg.action.domain, cfg.action.service, cfg.action.data, cfg.action.target));
        } else {
            var d = entity.split(".")[0];
            if (d === "button" || d === "input_button") sent(Ha.callService(d, "press", null, entity));
            else sent(Ha.callService(d === "script" ? "script" : "scene", "turn_on", null, entity));
        }
        flash = true; unflash.restart();
    }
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
