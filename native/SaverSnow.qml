// Screensaver background: snow on a black screen, and a layer of it that grows at the bottom (SaverField.qml).
import QtQuick 2.15

SaverField {
    id: snow
    prefix: "SCREENSAVER_SNOW_"
    pace: 0.08
    property real wind: 0               // as in SaverRain.qml
    extra: wind
    function readOwn(settings) {
        wind = pick(settings, "WIND", { calm: 0, light_left: -0.25, light_right: 0.25, strong_left: -0.8, strong_right: 0.8 }, "calm");
    }

    // Near flakes are faster, larger, and brighter, and each sways on its way.
    fly: "
            void fly(highp float light) {
                highp float near = random(light, 0.9);
                near = 0.2 + 0.8 * near * near;
                highp float way;
                highp float fall = begin(light, 40.0 + floor(56.0 * near), way);
                highp float reach = extra * 1.06 * area.y;
                place.x = random(light, fall) * (area.x + abs(reach)) - max(reach, 0.0) + reach * way
                          + (6.0 + 16.0 * near) * sin(6.2832 * (2.0 * way + random(light, 0.3)));
                place.y = (1.06 * way - 0.03) * area.y;
                along = vec2(0.0, 1.0);
                radius = 2.5 + 8.0 * near;
                glow = 0.3 + 0.6 * near;
            }"

    // The layer is as high as t says: it grows until t is near 64, melts, and starts again. In the normal speed
    // that takes about 13 minutes. Not where something else is behind the snow: that has its own ground.
    ShaderEffect {
        visible: !snow.bare
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: parent.height * 0.12
        z: 2
        property real level: Math.min(snow.t / 60, (64 - snow.t) / 4)
        property size area: Qt.size(width, height)
        property color color: snow.color
        mesh: GridMesh { resolution: Qt.size(48, 1) }
        vertexShader: "
            uniform highp mat4 qt_Matrix;
            attribute highp vec4 qt_Vertex;
            attribute highp vec2 qt_MultiTexCoord0;
            uniform highp float level;
            uniform highp vec2 area;
            varying highp float deep;       // pixels under the top of the layer
            void main() {
                highp float x = qt_MultiTexCoord0.x;
                highp float high = area.y * level * (0.72 + 0.16 * sin(5.1 * x + 0.6) + 0.08 * sin(13.7 * x + 2.0));
                deep = high * qt_MultiTexCoord0.y;
                gl_Position = qt_Matrix * vec4(qt_Vertex.x, area.y - high + deep, 0.0, 1.0);
            }"
        fragmentShader: "
            varying highp float deep;
            uniform lowp vec4 color;
            uniform lowp float qt_Opacity;
            void main() {
                gl_FragColor = vec4(color.rgb * vec3(0.75, 0.80, 0.90), 1.0) * (clamp(deep / 3.0, 0.0, 1.0) * qt_Opacity);
            }"
    }
}
