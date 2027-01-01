// Music: room picker, big now-playing, transport, volume, source, grouping, favorites/library.
// Works with any HA media_player (Sonos, WiiM/LinkPlay, Music Assistant, Bluesound, HEOS, Cast, ...).
import QtQuick 2.15
import "."

Flickable {
    id: page
    readonly property real scrolled: Theme.step(contentY, height)     // for Theme.inView
    property var speakers: []            // [{entity, name}]
    property int sel: 0
    // Open on this room's speaker (ROOM_SPEAKERS), not the first in the list; back to it when the
    // panel returns Home after being idle. A speaker picked by hand stays until then.
    function roomIndex() {
        for (var i = 0; i < speakers.length; i++) if (Panel.speakers.indexOf(speakers[i].entity) >= 0) return i;
        return -1;
    }
    function selectRoom() { var i = roomIndex(); if (i >= 0) sel = i; else if (sel >= speakers.length) sel = 0; }
    onSpeakersChanged: selectRoom()
    Component.onCompleted: selectRoom()
    Connections { target: Panel; function onGoHome() { page.selectRoom(); } }
    property var st: null
    property var favorites: []
    property bool favLoading: false
    property string playingId: ""           // favourite just tapped: highlighted until the title changes
    property string titleAtTap: ""
    property int playCall: -1               // the call that plays it
    Timer { id: playingClear; interval: 8000; onTriggered: page.playingId = "" }
    property string favError: ""
    property real nowSecs: Date.now() / 1000

    readonly property string entity: speakers.length ? speakers[sel].entity : ""
    readonly property var a: st ? st.attributes : ({})
    readonly property bool playing: st && st.state === "playing"
    readonly property var members: a.group_members || []
    readonly property bool grouped: members.length > 1

    // Group volume is handled here, not by the speaker integration: the group bar moves every
    // member and keeps their balance. The balance (each speaker's share of the loudest one) is
    // remembered, so going to 0 and back up restores the mix instead of setting all to one level.
    property var balance: ({})
    property int volTick: 0                 // bumped when a member's state changes (re-evaluates bars)
    Timer { id: balanceHold; interval: 4000 }   // ignore our own updates while they arrive one by one
    function volOf(e) {
        var s = Ha.get(e);
        return s && s.attributes.volume_level !== undefined && s.attributes.volume_level !== null
            ? s.attributes.volume_level : 0;
    }
    function groupVol() {
        var v = 0;
        for (var i = 0; i < members.length; i++) v = Math.max(v, volOf(members[i]));
        return v;
    }
    function captureBalance() {
        if (balanceHold.running || !grouped) return;
        var mx = groupVol();
        if (mx < 0.02) return;                  // all silent: keep the last known mix
        var b = {};
        for (var i = 0; i < members.length; i++) b[members[i]] = volOf(members[i]) / mx;
        balance = b;
    }
    function setVol(e, v) {
        Ha.callService("media_player", "volume_set", { volume_level: Math.round(Math.max(0, Math.min(1, v)) * 100) / 100 }, e);
    }
    function setGroup(v) {
        captureBalance();
        balanceHold.restart();
        for (var i = 0; i < members.length; i++) {
            var share = balance[members[i]] !== undefined ? balance[members[i]] : 1;
            setVol(members[i], v * share);
        }
    }
    function setOne(e, v) {
        setVol(e, v);
        // The mix changed on purpose: re-learn it once the new level arrives.
        balanceHold.stop();
    }

    contentWidth: width
    contentHeight: body.height + 24 * Theme.u
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    interactive: !Panel.multi            // two-finger gestures must not scroll the page
    flickDeceleration: 4000

    function refresh() { st = entity ? Ha.get(entity) : null; }
    function nameOf(e) { for (var i = 0; i < speakers.length; i++) if (speakers[i].entity === e) return speakers[i].name; return e; }
    function pic(p) { return !p ? "" : (p.indexOf("http") === 0 ? p : Ha.baseUrl + p); }
    function position() {
        if (a.media_position === undefined || !a.media_duration) return 0;
        var p = a.media_position;
        if (playing && a.media_position_updated_at) p += nowSecs - Date.parse(a.media_position_updated_at) / 1000;
        return Math.max(0, Math.min(1, p / a.media_duration));
    }
    // HA media_player feature bits
    readonly property int features: a.supported_features || 0
    readonly property bool canGroup: (features & 524288) !== 0      // GROUPING
    readonly property bool canBrowse: (features & 131072) !== 0     // BROWSE_MEDIA
    readonly property var sources: (features & 2048) && a.source_list ? a.source_list : []   // SELECT_SOURCE

    // Tiles: [{ title: "Stations", items: [browse items] }, ...], from whatever the player's HA
    // integration offers. Players with a "favorites" folder (Sonos, HEOS, ...) show those; every other
    // provider (WiiM/LinkPlay, Music Assistant, Bluesound, Spotify, Cast, ...) shows the top level of
    // its own media browser: playable items, plus one level of each folder.
    // Only while the page is on screen: the artwork is full-size pictures, often from the internet, and
    // many hidden pages fetching it at every reconnect can fill the Wi-Fi until panels disconnect again.
    property int browseGen: 0
    property bool favStale: true
    function wantFavorites() { favStale = true; if (visible) loadFavorites(); }
    // The favorites that have come are put on the page once the pages stand still: making their cards
    // takes the i.MX6 some tenths of a second, in which a swipe would not move.
    property var favWaiting: null
    function showFavorites(list) {
        if (Panel.sliding) { favWaiting = list; return; }
        favWaiting = null;
        favorites = list;
    }
    Connections { target: Panel; function onSlidingChanged() { if (!Panel.sliding && page.favWaiting) page.showFavorites(page.favWaiting); } }
    onVisibleChanged: if (visible && favStale) loadFavorites()
    function loadFavorites() {
        if (!entity || !Ha.connected) return;
        favStale = false;
        var gen = ++browseGen, ent = entity;
        if (!canBrowse && st) { favorites = []; favError = ""; favLoading = false; return; }
        favLoading = true;
        function stale() { return !page || gen !== page.browseGen; }
        function expand(kids, looseTitle, emptyMsg) {
            var loose = kids.filter(function (k) { return k.can_play; });
            var folders = kids.filter(function (k) { return !k.can_play && k.can_expand; }).slice(0, 8);
            var groups = new Array(folders.length);
            function done() {
                if (stale()) return;
                var out = groups.filter(function (g) { return g && g.items.length; });
                if (loose.length) out.unshift({ title: looseTitle, items: loose.slice(0, 30) });
                page.favLoading = false;
                page.favError = out.length ? "" : emptyMsg;
                page.showFavorites(out);
            }
            if (folders.length === 0) { done(); return; }
            var left = folders.length;
            folders.forEach(function (f, i) {
                Ha.send({ type: "media_player/browse_media", entity_id: ent, media_content_type: f.media_content_type, media_content_id: f.media_content_id }, function (r2) {
                    groups[i] = { title: f.title, items: r2.success ? (r2.result.children || []).filter(function (k) { return k.can_play; }).slice(0, 30) : [] };
                    if (--left === 0) done();
                });
            });
        }
        function browseRoot() {
            Ha.send({ type: "media_player/browse_media", entity_id: ent }, function (r) {
                if (stale()) return;
                if (!r.success) { page.favorites = []; page.favLoading = false; page.favError = "This player has nothing to browse"; console.log("music: browse " + JSON.stringify(r.error)); return; }
                expand(r.result.children || [], "Library", "Nothing to browse on this player yet");
            });
        }
        Ha.send({ type: "media_player/browse_media", entity_id: ent, media_content_type: "favorites", media_content_id: "" }, function (r) {
            if (stale()) return;
            var kids = r.success ? (r.result.children || []) : [];
            if (kids.length) expand(kids, "Favorites", "No favorites yet — add some in the player's own app");
            else browseRoot();
        });
    }
    function play(item) {
        playingId = item.media_content_id || ""; titleAtTap = a.media_title || ""; playingClear.restart();
        playCall = Ha.callService("media_player", "play_media",
            { media_content_id: item.media_content_id, media_content_type: item.media_content_type }, entity, null,
            "Couldn't play " + item.title + " on " + nameOf(entity)
            + ". If it doesn't play in the speaker's own app either, remove it from the favorites there and add it again.");
        if (playCall < 0) playingId = "";
    }
    // Grouping feedback: a speaker HA can't reach can't be told to leave, so say so instead of
    // failing silently; and if a removed speaker is still in the group a few seconds later, say that.
    property int roomTick: 0                // bumped when any listed speaker's state changes
    property string groupNote: ""
    property string leaving: ""
    function isOffline(e) { var s = Ha.get(e); return !s || s.state === "unavailable"; }
    Timer { id: noteClear; interval: 8000; onTriggered: page.groupNote = "" }
    Timer {
        id: leaveCheck; interval: 6000
        onTriggered: {
            if (page.leaving && page.members.indexOf(page.leaving) >= 0)
                page.showNote(page.nameOf(page.leaving) + (page.isOffline(page.leaving)
                    ? " went offline and didn't leave the group. Try again once it's back."
                    : " didn't leave the group. Tap it again to retry."));
            page.leaving = "";
        }
    }
    function showNote(t) { groupNote = t; noteClear.restart(); }
    function toggleMember(e) {
        if (e === entity) return;
        if (members.indexOf(e) >= 0) {
            if (isOffline(e)) { showNote(nameOf(e) + " is offline, so it can't be removed until it's back."); return; }
            Ha.callService("media_player", "unjoin", null, e);
            leaving = e; leaveCheck.restart();
        } else {
            if (isOffline(e)) { showNote(nameOf(e) + " is offline."); return; }
            Ha.callService("media_player", "join", { group_members: [e] }, entity);
        }
    }

    onEntityChanged: { refresh(); favWaiting = null; favorites = []; wantFavorites(); }
    Connections {
        target: Ha
        function onCallFailed(id) { if (id >= 0 && id === page.playCall) page.playingId = ""; }
        function onEntityUpdated(id) {
            if (page.members.indexOf(id) >= 0) { page.volTick++; page.captureBalance(); }
            if (id.indexOf("media_player.") === 0) page.roomTick++;
            if (id !== page.entity) return;
            page.refresh();
            if (page.playingId && (page.a.media_title || "") !== page.titleAtTap) page.playingId = "";
        }
        function onStatesLoaded() { page.refresh(); page.wantFavorites(); }
        // The player may not have been ready yet when Home Assistant had just started.
        function onAllLoaded() { if (!page.favorites.length) page.wantFavorites(); }
    }
    Timer { interval: 1000; running: page.playing && page.visible && Ha.connected; repeat: true; onTriggered: page.nowSecs = Date.now() / 1000 }

    Column {
        id: body
        x: Theme.gap; width: parent.width - 2 * Theme.gap
        y: Theme.gap
        spacing: 14 * Theme.u

        // Room picker
        Flickable {
            width: parent.width; height: 40 * Theme.u
            contentWidth: chips.width; clip: true
            flickableDirection: Flickable.HorizontalFlick; boundsBehavior: Flickable.StopAtBounds
            Row {
                id: chips; spacing: 8 * Theme.u
                Repeater {
                    model: page.speakers
                    Rectangle {
                        readonly property bool isSel: index === page.sel
                        height: 36 * Theme.u; width: chipLabel.width + 28 * Theme.u; radius: height / 2
                        color: isSel ? Theme.blue : Theme.card
                        border.color: isSel ? Theme.blue : Theme.border
                        Row {
                            anchors.centerIn: parent; spacing: 5 * Theme.u
                            Rectangle { width: 7 * Theme.u; height: width; radius: width / 2; anchors.verticalCenter: parent.verticalCenter
                                        color: parent.parent.isSel ? Theme.bg : Theme.green
                                        visible: chipState.playing }
                            Label { id: chipLabel; size: 13; font.weight: Font.DemiBold; text: modelData.name
                                    color: parent.parent.isSel ? Theme.bg : Theme.text }
                        }
                        QtObject { id: chipState; property bool playing: false }
                        Connections { target: Ha
                            function onEntityUpdated(id) { if (id === modelData.entity) chipState.playing = (Ha.get(id) || {}).state === "playing"; }
                            function onStatesLoaded() { chipState.playing = (Ha.get(modelData.entity) || {}).state === "playing"; } }
                        Component.onCompleted: chipState.playing = (Ha.get(modelData.entity) || {}).state === "playing"
                        MouseArea { anchors.fill: parent; onClicked: if (!Panel.multi) page.sel = index }
                    }
                }
            }
        }

        // Now playing
        Rectangle {
            width: parent.width; height: np.height + 2 * Theme.pad; radius: Theme.radius
            color: Theme.card; border.color: Theme.border; border.width: Math.max(1, Theme.u * 0.5)
            Column {
                id: np
                x: Theme.pad; y: Theme.pad; width: parent.width - 2 * Theme.pad
                spacing: 12 * Theme.u
                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: Math.min(parent.width, 220 * Theme.u); height: width; radius: 14 * Theme.u
                    color: Theme.track; clip: true
                    Picture { anchors.fill: parent; keep: true; from: page.pic(page.a.entity_picture) }
                    Icon { anchors.centerIn: parent; size: 72; name: "music"; visible: !page.a.entity_picture }
                }
                Column {
                    width: parent.width; spacing: 2 * Theme.u
                    Label { width: parent.width; horizontalAlignment: Text.AlignHCenter; size: 19; font.weight: Font.DemiBold
                            text: page.a.media_title || (page.st ? (page.st.state === "unavailable" ? "Unavailable" : "Nothing playing") : "") }
                    Label { width: parent.width; horizontalAlignment: Text.AlignHCenter; size: 14; color: Theme.textDim
                            text: [page.a.media_artist, page.a.media_album_name].filter(function (x) { return x; }).join(" · ") }
                    Label { width: parent.width; horizontalAlignment: Text.AlignHCenter; size: 12; color: Theme.blue
                            text: page.members.length > 1 ? "Grouped: " + page.members.map(page.nameOf).join(", ") : (page.a.source || "") }
                }
                Rectangle {
                    width: parent.width; height: 4 * Theme.u; radius: height / 2; color: Theme.track
                    visible: !!page.a.media_duration
                    Rectangle { height: parent.height; radius: parent.radius; color: Theme.blue; width: parent.width * page.position() }
                }
                Row {
                    anchors.horizontalCenter: parent.horizontalCenter
                    spacing: 6 * Theme.u
                    Repeater {
                        model: [
                            { i: page.a.shuffle ? "shuffle" : "shuffle-disabled", act: "shuffle", big: false, on: !!page.a.shuffle, f: 32768 },
                            { i: "skip-previous", act: "media_previous_track", big: false, f: 16 },
                            { i: page.playing ? "pause-circle" : "play-circle", act: "media_play_pause", big: true, f: 1 | 16384 },
                            { i: "skip-next", act: "media_next_track", big: false, f: 32 },
                            { i: page.a.repeat === "one" ? "repeat-once" : (page.a.repeat === "all" ? "repeat" : "repeat-off"), act: "repeat", big: false, on: page.a.repeat && page.a.repeat !== "off", f: 262144 }
                        ].filter(function (b) { return (page.features & b.f) !== 0; })   // only what this player supports
                        Item {
                            width: (modelData.big ? 72 : 52) * Theme.u; height: 72 * Theme.u
                            Icon { anchors.centerIn: parent; size: modelData.big ? 64 : 28; name: modelData.i
                                   color: tb.pressed ? Theme.blue : (modelData.on ? Theme.blue : Theme.text) }
                            MouseArea {
                                id: tb; anchors.fill: parent
                                onClicked: if (!Panel.multi) {
                                    if (modelData.act === "shuffle")
                                        Ha.callService("media_player", "shuffle_set", { shuffle: !page.a.shuffle }, page.entity);
                                    else if (modelData.act === "repeat")
                                        Ha.callService("media_player", "repeat_set",
                                            { repeat: page.a.repeat === "off" || !page.a.repeat ? "all" : (page.a.repeat === "all" ? "one" : "off") }, page.entity);
                                    else Ha.callService("media_player", modelData.act, null, page.entity);
                                }
                            }
                        }
                    }
                }
                Row {
                    width: parent.width; spacing: 10 * Theme.u
                    visible: (page.features & 4) !== 0                    // VOLUME_SET
                    Item {
                        width: 30 * Theme.u; height: 40 * Theme.u
                        visible: (page.features & 8) !== 0                // VOLUME_MUTE
                        Icon { anchors.centerIn: parent; size: 24; name: page.a.is_volume_muted ? "volume-off" : "volume-high"
                               color: page.a.is_volume_muted ? Theme.red : Theme.text }
                        MouseArea { anchors.fill: parent; onClicked: if (!Panel.multi) Ha.callService("media_player", "volume_mute", { is_volume_muted: !page.a.is_volume_muted }, page.entity) }
                    }
                    Bar {
                        width: parent.width - 40 * Theme.u; fill: Theme.blue
                        value: page.grouped ? (page.volTick, page.groupVol()) : (page.a.volume_level || 0)
                        onCommitted: function (v) {
                            if (page.grouped) page.setGroup(v);
                            else page.setVol(page.entity, v);
                        }
                    }
                }
                // Grouped: one bar per speaker under the group bar.
                Column {
                    width: parent.width; spacing: 8 * Theme.u
                    visible: page.grouped && (page.features & 4) !== 0
                    Repeater {
                        model: page.grouped ? page.members : []
                        Column {
                            width: parent.width; spacing: 4 * Theme.u
                            Label { size: 13; color: Theme.textDim; text: page.nameOf(modelData) }
                            Bar {
                                width: parent.width; fill: Theme.blue
                                value: (page.volTick, page.volOf(modelData))
                                onCommitted: function (v) { page.setOne(modelData, v); }
                            }
                        }
                    }
                }
            }
        }

        // Source / input (WiiM inputs, Spotify Connect, line-in, TV, ...), when the player has them
        Label { size: 13; color: Theme.textDim; font.weight: Font.DemiBold; text: "SOURCE"; visible: page.sources.length > 1 }
        Flickable {
            visible: page.sources.length > 1
            width: parent.width; height: 40 * Theme.u
            contentWidth: srcRow.width; clip: true
            flickableDirection: Flickable.HorizontalFlick; boundsBehavior: Flickable.StopAtBounds
            Row {
                id: srcRow; spacing: 8 * Theme.u
                Repeater {
                    model: page.sources
                    Rectangle {
                        readonly property bool isSel: modelData === page.a.source
                        height: 36 * Theme.u; width: srcLabel.width + 28 * Theme.u; radius: height / 2
                        color: isSel ? Theme.blue : Theme.card
                        border.color: isSel ? Theme.blue : Theme.border
                        Label { id: srcLabel; anchors.centerIn: parent; size: 13; font.weight: Font.DemiBold; text: modelData
                                color: parent.isSel ? Theme.bg : Theme.text }
                        MouseArea { anchors.fill: parent; onClicked: if (!Panel.multi) Ha.callService("media_player", "select_source", { source: modelData }, page.entity) }
                    }
                }
            }
        }

        // Grouping (only for players whose integration supports it; HA groups players of the same kind)
        Label { size: 13; color: Theme.textDim; font.weight: Font.DemiBold; text: "PLAY IN THESE ROOMS TOO"
                visible: page.canGroup && page.speakers.length > 1 }
        Flow {
            visible: page.canGroup && page.speakers.length > 1
            width: parent.width; spacing: 8 * Theme.u
            Repeater {
                model: page.speakers
                Rectangle {
                    visible: modelData.entity !== page.entity
                    readonly property bool inGroup: page.members.indexOf(modelData.entity) >= 0
                    readonly property bool offline: (page.roomTick, page.isOffline(modelData.entity))
                    height: 40 * Theme.u; width: (parent.width - 8 * Theme.u) / 2; radius: 12 * Theme.u
                    color: inGroup ? Theme.blueSoft : Theme.card; border.color: inGroup ? Theme.blue : Theme.border
                    Row {
                        anchors { left: parent.left; leftMargin: 12 * Theme.u; verticalCenter: parent.verticalCenter }
                        spacing: 8 * Theme.u
                        Icon { size: 20; name: parent.parent.inGroup ? "checkbox-marked-circle" : "checkbox-blank-circle-outline"
                               color: parent.parent.inGroup ? Theme.blue : Theme.textDim; anchors.verticalCenter: parent.verticalCenter }
                        Label { size: 13; text: modelData.name + (parent.parent.offline ? " · offline" : "")
                                color: parent.parent.offline ? Theme.textDim : Theme.text; anchors.verticalCenter: parent.verticalCenter }
                    }
                    MouseArea { anchors.fill: parent; onClicked: if (!Panel.multi) page.toggleMember(modelData.entity) }
                }
            }
        }
        Label { size: 13; color: Theme.amber; width: parent.width; wrapMode: Text.WordWrap
                text: page.groupNote; visible: page.groupNote !== "" }

        // Favorites (grouped: Stations, Playlists, ...)
        Label { size: 13; color: Theme.textDim; text: page.favError; visible: page.favError !== "" && page.favorites.length === 0 && !page.favLoading; width: parent.width; wrapMode: Text.WordWrap }
        Label { size: 13; color: Theme.textDim; text: "Loading favorites…"; visible: page.favLoading && page.favorites.length === 0 }
        Repeater {
            model: page.favorites
            Column {
              id: group
              width: body.width; spacing: 8 * Theme.u
              // Its favorites know where they are on the page once this group has its place in the
              // page and they have theirs in it. Until then all of them are at the top.
              property bool placed: false
              Connections { target: body; function onPositioningComplete() { group.placed = true; } }
              Label { size: 13; color: Theme.textDim; font.weight: Font.DemiBold; text: modelData.title.toUpperCase() }
              Flow {
                id: grid
                width: parent.width; spacing: 8 * Theme.u
                property bool placed: false
                onPositioningComplete: placed = true
                Repeater {
                model: modelData.items
                Rectangle {
                    id: fav
                    width: (parent.width - 16 * Theme.u) / 3; height: width + 34 * Theme.u; radius: 12 * Theme.u
                    readonly property bool picked: page.playingId !== "" && modelData.media_content_id === page.playingId
                    color: fm.pressed ? Theme.cardPressed : (picked ? Theme.onTint : Theme.card)
                    border.color: picked ? Theme.amber : Theme.border; border.width: picked ? 2 * Theme.u : 1
                    // Every favorite is a card, a thumbnail, a picture and a title. Qt made and drew
                    // all of that for a hundred of them at once, also for what is far below the window:
                    // a second or two in which nothing moved on an i.MX6, a hundred pictures fetched,
                    // and half a second for every picture of this page. So a favorite is only its card
                    // (the cards are one drawing command together) until it first comes near the
                    // window with the pages standing still; then the rest is made and its picture
                    // fetched. Out of sight again, only the card is drawn. None is a clip of its own.
                    readonly property real fromTop: y + grid.y + group.y + body.y
                    readonly property bool near: grid.placed && group.placed
                        && Theme.inView(fromTop, height, page.scrolled, page.height)
                    property bool made: false
                    readonly property bool makeNow: near && !Panel.sliding
                    onMakeNowChanged: if (makeNow) made = true
                    Loader {
                        anchors.fill: parent
                        active: fav.made
                        visible: fav.near
                        sourceComponent: Item {
                            Rectangle {
                                id: thumb; x: 6 * Theme.u; y: 6 * Theme.u; width: parent.width - 12 * Theme.u; height: width
                                radius: 8 * Theme.u; color: Theme.track; clip: true
                                Picture { anchors.fill: parent; keep: true; from: page.pic(modelData.thumbnail) }
                                Icon { anchors.centerIn: parent; size: 30; name: modelData.can_play ? "star" : "folder"; visible: !modelData.thumbnail }
                            }
                            Label { anchors { top: thumb.bottom; topMargin: 6 * Theme.u; left: parent.left; right: parent.right; margins: 6 * Theme.u }
                                    size: 11; text: modelData.title; horizontalAlignment: Text.AlignHCenter }
                        }
                    }
                    MouseArea { id: fm; anchors.fill: parent; onClicked: if (!Panel.multi) page.play(modelData) }
                }
                }
              }
            }
        }
    }
}
