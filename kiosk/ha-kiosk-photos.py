"""Screensaver photos from Home Assistant's media library (loaded by ha-kiosk-bridge).

Upload photos in Home Assistant (Media -> My media, from the app or browser), optionally into a
folder named by HA_PHOTO_FOLDER, and every panel mirrors them into /var/lib/ha-kiosk/ha-photos
every PHOTO_SYNC_MINS minutes. Photos removed in HA are removed from the panels too, and one
replaced under the same name is fetched again (RECHECK of them are looked at in each sync).

Uses HA's websocket API (media_source/browse_media + resolve_media) with the panel's token, and
aiohttp from Brilliant's Python. Subfolders are included.
"""
import asyncio
import email.utils
import hashlib
import os
import re
import threading
import time

import aiohttp

DEST = "/var/lib/ha-kiosk/ha-photos"
IMAGE_EXT = (".jpg", ".jpeg", ".png")
# Clips the panels upload themselves (ha-kiosk-capture, CAPTURE_UPLOAD=1) are not screensaver photos:
# <panel>-YYYYmmdd-HHMMSS-<audio|snapshot|video>-<id6>.<ext>
CAPTURE_NAME = re.compile(r"-\d{8}-\d{6}-(audio|snapshot|video)-[0-9a-f]{6}\.(jpe?g|png|mp4|wav)$", re.I)


RECHECK = 20


def _safe(name):
    """The file name here for one in Home Assistant's media folder. What it cannot hold becomes "_",
    so a short hash of the whole name keeps two photos apart ("a b.jpg", "a_b.jpg", Japanese names)."""
    stem, ext = os.path.splitext(name)
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("_")[-100:] or "photo"
    ext = re.sub(r"[^A-Za-z0-9.]+", "", ext)
    return f"{stem}-{hashlib.sha256(name.encode()).hexdigest()[:8]}{ext}"


def _safe_before(name):
    """The file name older versions gave it."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_") or "photo"


def folder_root(env):
    """The media folder to mirror: HA_PHOTO_FOLDER inside "My media", or all of it."""
    folder = env.get("HA_PHOTO_FOLDER", "").strip().strip("/")
    return "media-source://media_source/local/" + (folder if folder else ".")


class PhotoSync:
    def __init__(self, env, read=None):
        m = re.match(r"(https?://[^/\s]+)", env.get("HA_URL", ""))
        self.base = m.group(1) if m else ""
        self.token = open("/etc/ha-kiosk/token", encoding="utf-8").read().strip()
        self.read = read                    # the settings as they are now: the folder can be changed from HA
        self.chosen = threading.Event()     # set by look(): another folder was chosen there
        self.root = folder_root(env)
        up = env.get("CAPTURE_UPLOAD_DIR", "").strip().strip("/")      # a dedicated capture folder
        self.skip_dir = "media-source://media_source/local/" + up if up else ""
        self.every = max(5, int(env.get("PHOTO_SYNC_MINS", "30"))) * 60
        self.last_note = ""
        self.looked = {}                    # file name -> when it was last compared with HA's

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        time.sleep(20)                       # let the panel finish booting first
        while True:
            try:
                note = asyncio.run(self.sync())
            except Exception as e:
                note = f"photos: sync failed: {e}"
            if note != self.last_note:      # log changes only
                print(note, flush=True)
                self.last_note = note
            self._wait()

    def look(self):
        """Home Assistant chose another folder (the bridge says so): sync now, not at the next turn."""
        self.chosen.set()

    def _wait(self):
        """Until the next sync is due, or until look() is called. Nothing is checked in between:
        the folder is read again once, before the sync that follows."""
        self.chosen.wait(self.every)
        self.chosen.clear()
        if self.read:
            try:
                self.root = folder_root(self.read())
            except Exception:               # the files are being written: the folder stays for this turn
                pass

    async def sync(self):
        os.makedirs(DEST, exist_ok=True)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as http:
            async with http.ws_connect(self.base.replace("http", "ws", 1) + "/api/websocket", max_msg_size=0) as ws:
                await ws.receive_json()
                await ws.send_json({"type": "auth", "access_token": self.token})
                if (await ws.receive_json()).get("type") != "auth_ok":
                    return "photos: HA auth failed"
                seq = 0

                async def call(msg):
                    nonlocal seq
                    seq += 1
                    await ws.send_json({"id": seq, **msg})
                    while True:
                        r = await ws.receive_json()
                        if r.get("id") == seq:
                            return r

                # Walk the folder (and subfolders) for images.
                images, before, todo = {}, {}, [self.root]
                while todo:
                    r = await call({"type": "media_source/browse_media", "media_content_id": todo.pop()})
                    if not r.get("success"):
                        return f"photos: no HA media folder {self.root} ({r.get('error', {}).get('message', '')})"
                    for c in r["result"].get("children") or []:
                        cid = c["media_content_id"]
                        if c.get("can_expand"):
                            if cid.rstrip("/") != self.skip_dir:
                                todo.append(cid)
                        elif CAPTURE_NAME.search(cid):
                            continue
                        elif c.get("media_class") == "image" or cid.lower().endswith(IMAGE_EXT):
                            rel = cid.split("/local/", 1)[-1]
                            images[_safe(rel)] = cid
                            before.setdefault(_safe_before(rel), []).append(_safe(rel))

                have = {f for f in os.listdir(DEST) if not f.endswith(".part")}
                # Photos an older version fetched keep their file, under its new name. (Not one that
                # several photos shared: nobody knows whose it is.)
                for old, new in before.items():
                    if old in have and old not in images and len(new) == 1 and new[0] not in have:
                        os.rename(os.path.join(DEST, old), os.path.join(DEST, new[0]))
                        have = have - {old} | {new[0]}
                def drop():     # what HA no longer has. A file that several photos shared waits for them.
                    here = set(os.listdir(DEST))
                    old = {f for f in here - set(images) if not f.endswith(".part") and here.issuperset(before.get(f, ()))}
                    for name in old:
                        os.remove(os.path.join(DEST, name))
                    return len(old)
                removed = drop()                # first, to make room for the new ones
                have &= set(images)
                known = sorted(have, key=lambda n: self.looked.get(n, 0))[:RECHECK]
                added = 0
                for name, cid in images.items():
                    if name in have and name not in known:
                        continue
                    ask = {}
                    if name in have:        # only if it was replaced since it was written here
                        self.looked[name] = time.time()
                        ask["If-Modified-Since"] = email.utils.formatdate(
                            os.path.getmtime(os.path.join(DEST, name)), usegmt=True)
                    r = await call({"type": "media_source/resolve_media", "media_content_id": cid, "expires": 600})
                    if not r.get("success"):
                        continue
                    async with http.get(self.base + r["result"]["url"], headers=ask) as resp:
                        if resp.status != 200:      # 304: still the same photo
                            continue
                        data = await resp.read()
                    with open(os.path.join(DEST, name + ".part"), "wb") as f:
                        f.write(data)
                    os.replace(os.path.join(DEST, name + ".part"), os.path.join(DEST, name))
                    added += 1
                removed += drop()
                return f"photos: {len(images)} from HA ({self.root.split('/local/')[-1]}), +{added} -{removed}"
