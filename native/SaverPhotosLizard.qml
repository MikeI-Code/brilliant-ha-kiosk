// Background of the screensaver: the panel's photos (SaverPhotos.qml), and the lizard runs over them (SaverLizard.qml).
// What a background is: see Screensaver.qml.
import QtQuick 2.15
import "."

Item {
    readonly property bool moving: true
    property string weatherEntity: ""       // set by Screensaver.qml
    function read(settings) { photos.read(settings); lizard.read(settings); }

    SaverPhotos { id: photos; anchors.fill: parent }
    SaverLizard { id: lizard; anchors.fill: parent; bare: true; weatherEntity: parent.weatherEntity }
}
