// Tells whether an item shows a real picture yet: not empty, and not the plain green of a video texture
// or decoder that has no picture. Looks at a 16x16 copy, which stays in memory.
import QtQuick 2.15

Item {
    id: pc
    width: 16; height: 16
    property var cb: null
    property var grab: null              // keeps the copy alive until it has been read

    // cb(ready) is called once; false when the item can't be copied.
    function check(item, done) {
        cb = done;
        if (!canvas.available || !item || !item.grabToImage(function (r) { pc.grab = r; canvas.loadImage(r.url); if (canvas.isImageLoaded(r.url)) pc.read(); }, Qt.size(16, 16)))
            finish(false);
    }
    function finish(ready) { var f = cb; cb = null; if (f) f(ready); }
    function read() {
        if (!cb || !grab) return;
        var c = canvas.getContext("2d"), url = grab.url;
        c.clearRect(0, 0, 16, 16);
        c.drawImage(url, 0, 0, 16, 16);
        var ready = isPicture(c.getImageData(0, 6, 16, 4).data);      // the middle: no letterbox bars
        canvas.unloadImage(url); grab = null;
        finish(ready);
    }
    function isPicture(d) {
        var bad = 0, n = d.length / 4;
        for (var i = 0; i < d.length; i += 4)
            if (d[i + 3] < 128 || (d[i + 1] > d[i] + 60 && d[i + 1] > d[i + 2] + 60)) bad++;
        return bad < n * 0.4;
    }
    Canvas {
        id: canvas
        anchors.fill: parent
        renderTarget: Canvas.Image; renderStrategy: Canvas.Immediate
        onImageLoaded: pc.read()
    }
}
