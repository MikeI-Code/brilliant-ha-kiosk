import QtQuick 2.15
import "."

// Light tile. If the entity is one of this panel's own wired loads (LOAD_ENTITY, LOAD_ENTITIES), it
// is controlled locally through the bridge (instant, works without HA) and shows a "This switch" marker.
Tile {
    id: t
    readonly property int loadN: Panel.loadOf(entity)
    readonly property var load: loadN > -2 ? Panel.states[loadN] : undefined
    readonly property bool local: !!load && load.available
    readonly property bool on: local ? load.on : stateText === "on"
    readonly property real level: local ? load.level
        : (on && attrs.brightness !== undefined && attrs.brightness !== null ? attrs.brightness / 255 : (on ? 1 : 0))
    // An on/off light has no level to show or set: no bar, no percentage (#31).
    readonly property bool dims: {
        if (local) return load.dims;
        var m = attrs.supported_color_modes;
        return !(m && m.length === 1 && m[0] === "onoff");
    }
    unavailable: local ? false : (!st || st.state === "unavailable" || st.state === "unknown")
    height: 118 * Theme.u + Theme.grow(29)
    color: pressed ? Theme.cardPressed : (on && !unavailable ? Theme.onTint : Theme.card)
    onTapped: {
        if (local) Panel.toggle(loadN);
        else if (!unavailable) sent(Ha.callService("light", "toggle", null, entity));
    }

    Rectangle {
        id: badge
        x: Theme.pad; y: Theme.pad
        width: 38 * Theme.u; height: width; radius: width / 2
        color: t.on ? Theme.amberSoft : Theme.track
        Icon { anchors.centerIn: parent; size: 22; name: t.icon || (t.on ? "lightbulb" : "lightbulb-outline"); color: t.on ? Theme.amber : Theme.textDim }
    }
    Column {
        anchors { left: badge.right; leftMargin: 10 * Theme.u; right: parent.right; rightMargin: Theme.pad; verticalCenter: badge.verticalCenter }
        Label { width: parent.width; text: t.name; size: 15; font.weight: Font.DemiBold; elide: Text.ElideRight }
        Label { width: parent.width; size: 14; color: t.on ? Theme.amber : Theme.textDim
                text: (t.unavailable ? "Unavailable" : (t.on ? (t.dims ? "On · " + Math.round(t.level * 100) + "%" : "On") : "Off"))
                      + (t.local ? " · this switch" : "") }
    }
    Bar {
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: Theme.pad }
        value: t.level
        visible: !t.unavailable && t.dims
        onTapped: t.tapped()
        onCommitted: function (v) {
            if (t.local) Panel.setLevel(v, t.loadN);
            else if (v < 0.02) t.sent(Ha.callService("light", "turn_off", null, t.entity));
            else t.sent(Ha.callService("light", "turn_on", { brightness_pct: Math.round(v * 100) }, t.entity));
        }
    }
}
