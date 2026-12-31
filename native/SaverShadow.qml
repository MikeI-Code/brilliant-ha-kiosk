// The drop shadow of the screensaver's foreground, for SCREENSAVER_SHADE=shadow: one large, soft shadow behind all
// that `of` draws, black behind white texts and white behind black ones. `of` is drawn into a small picture, that is
// blurred across and then down, and the result lies behind it. The pictures are made anew only when something
// in `of` changes, so over a moving background the shadow is one drawing command for all texts together.
import QtQuick 2.15
import QtQuick.Window 2.15
import "."

Item {
    id: shadow
    property Item of
    property real blur: 11 * Theme.u     // the standard deviation: it can be seen about twice as far
    property real drop: 3 * Theme.u      // to the right and down
    property real gain: 7                // blurred, the thin lines of a text would be hardly darker than what is behind
    property real most: 0.85             // how dark it can be

    readonly property int part: 4        // the pictures are this much smaller, which blurs as well
    // A picture is as large as what it shows, times the display's own scale (1 on a panel): its textureSize had no
    // effect here. So the texts are drawn at their size once, and Small makes that smaller.
    readonly property size small: Qt.size(Math.ceil(width / part), Math.ceil(height / part))

    component Picture: ShaderEffectSource { width: shadow.small.width / Screen.devicePixelRatio; height: shadow.small.height / Screen.devicePixelRatio; smooth: true; hideSource: true; visible: false }
    component Small: ShaderEffect {
        property var source
        property point way: Qt.point(1 / shadow.width, 1 / shadow.height)
        width: shadow.small.width / Screen.devicePixelRatio; height: shadow.small.height / Screen.devicePixelRatio
        // Four looks between four points each: the mean of all 16, so that no thin line is missed.
        fragmentShader: "
            varying highp vec2 qt_TexCoord0;
            uniform sampler2D source;
            uniform highp vec2 way;
            uniform lowp float qt_Opacity;
            void main() {
                gl_FragColor = (texture2D(source, qt_TexCoord0 + way) + texture2D(source, qt_TexCoord0 - way)
                    + texture2D(source, qt_TexCoord0 + vec2(way.x, -way.y)) + texture2D(source, qt_TexCoord0 + vec2(-way.x, way.y))) * 0.25 * qt_Opacity;
            }"
    }
    component Blur: ShaderEffect {
        property var source
        property point way                               // from one point of the picture to the next
        property real wide: shadow.blur / shadow.part
        width: shadow.small.width / Screen.devicePixelRatio; height: shadow.small.height / Screen.devicePixelRatio
        // Weighted as a normal distribution, 16 points of the picture to each side. Each look between two points
        // reads both, so none is left out: gaps would show as stripes behind the thin lines of a text.
        fragmentShader: "
            varying highp vec2 qt_TexCoord0;
            uniform sampler2D source;
            uniform highp vec2 way;
            uniform mediump float wide;
            uniform lowp float qt_Opacity;
            void main() {
                highp vec4 sum = texture2D(source, qt_TexCoord0);
                highp float all = 1.0;
                for (int i = 0; i < 8; i++) {
                    highp float far = 1.5 + 2.0 * float(i);
                    highp float share = 2.0 * exp(-far * far / (2.0 * wide * wide));
                    sum += share * (texture2D(source, qt_TexCoord0 + far * way) + texture2D(source, qt_TexCoord0 - far * way));
                    all += 2.0 * share;
                }
                gl_FragColor = sum / all * qt_Opacity;
            }"
    }
    Picture { id: texts; sourceItem: shadow.of; hideSource: false }
    Small { id: smaller; source: texts }
    Picture { id: little; sourceItem: smaller }
    Blur { id: across; source: little; way: Qt.point(1 / shadow.small.width, 0) }
    Picture { id: half; sourceItem: across }
    Blur { id: down; source: half; way: Qt.point(0, 1 / shadow.small.height) }
    Picture { id: soft; sourceItem: down }
    ShaderEffect {
        property var source: soft
        property real gain: shadow.gain
        property real most: shadow.most
        x: shadow.drop; y: shadow.drop
        width: parent.width; height: parent.height
        fragmentShader: "
            varying highp vec2 qt_TexCoord0;
            uniform sampler2D source;
            uniform mediump float gain;
            uniform mediump float most;
            uniform lowp float qt_Opacity;
            void main() {
                highp vec4 text = texture2D(source, qt_TexCoord0);
                highp float dark = most * (1.0 - exp(-text.a * gain));
                highp vec3 other = 1.0 - text.rgb / max(text.a, 0.004);
                gl_FragColor = vec4(clamp(other, 0.0, 1.0) * dark, dark) * qt_Opacity;
            }"
    }
}
