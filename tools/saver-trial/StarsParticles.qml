// For comparison only: a starfield with QtQuick.Particles. ImageParticle draws all stars with one command.
// A ParticleSystem has no rate of its own: it always asks for as many pictures as the screen shows.
import QtQuick 2.15
import QtQuick.Particles 2.15

Item {
    id: stars
    property bool running: true
    property int count: 120
    ParticleSystem { id: system; running: stars.running }
    ImageParticle { system: system; anchors.fill: parent; source: "star.png"; entryEffect: ImageParticle.Fade }
    Emitter {
        system: system
        anchors.centerIn: parent
        width: parent.width * 0.4; height: parent.height * 0.4
        lifeSpan: 6000; emitRate: stars.count / 6; maximumEmitted: stars.count; startTime: 6000
        size: 4; endSize: 16
        velocity: TargetDirection { targetX: stars.width * 0.2; targetY: stars.height * 0.2
                                    proportionalMagnitude: true; magnitude: -0.1 }
        acceleration: TargetDirection { targetX: stars.width * 0.2; targetY: stars.height * 0.2
                                        proportionalMagnitude: true; magnitude: -0.12 }
    }
}
