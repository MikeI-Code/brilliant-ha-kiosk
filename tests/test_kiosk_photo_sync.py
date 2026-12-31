"""Screensaver photos from Home Assistant's media library: what a panel fetches, keeps and removes.

Plain pytest: the real ``PhotoSync.sync`` against a stand-in for Home Assistant's websocket and
download addresses.
"""

from __future__ import annotations

import asyncio
import email.utils
import importlib.util
import os
import sys
import types
from pathlib import Path
from typing import Any

import pytest

KIOSK = Path(__file__).resolve().parent.parent / "kiosk"

LOCAL = "media-source://media_source/local/"


def _load() -> Any:
    """The module, with a stand-in for aiohttp (Brilliant's Python has it on the panels)."""
    spec = importlib.util.spec_from_file_location("photos_under_test", KIOSK / "ha-kiosk-photos.py")
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    before = sys.modules.get("aiohttp")
    sys.modules["aiohttp"] = types.ModuleType("aiohttp")
    try:
        spec.loader.exec_module(module)
    finally:
        if before is None:
            del sys.modules["aiohttp"]
        else:
            sys.modules["aiohttp"] = before
    return module


photos = _load()


class HomeAssistant:
    """The media library: ``files`` is path -> (content, when it was changed)."""

    def __init__(self) -> None:
        self.files: dict[str, tuple[bytes, float]] = {}
        self.token = "secret"
        self.refuses: set[str] = set()  # folders it will not list
        self.status: dict[str, int] = {}  # downloads that fail
        self.downloads: list[str] = []
        self.asked: list[dict[str, Any]] = []
        self.answers: list[dict[str, Any]] = [{"type": "auth_required"}]

    # aiohttp
    def ClientTimeout(self, **_: Any) -> None:
        return None

    def ClientSession(self, **_: Any) -> HomeAssistant:
        self.answers = [{"type": "auth_required"}]
        return self

    async def __aenter__(self) -> HomeAssistant:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def ws_connect(self, url: str, **_: Any) -> HomeAssistant:
        assert url == "ws://ha.local:8123/api/websocket"
        return self

    async def receive_json(self) -> dict[str, Any]:
        return self.answers.pop(0)

    async def send_json(self, message: dict[str, Any]) -> None:
        self.asked.append(message)
        if message["type"] == "auth":
            ok = message["access_token"] == self.token
            self.answers.append({"type": "auth_ok" if ok else "auth_invalid"})
            return
        self.answers.append({"type": "event", "id": 0})  # something else in between
        answer = self._browse if message["type"].endswith("browse_media") else self._resolve
        self.answers.append({"id": message["id"], **answer(message["media_content_id"])})

    def _browse(self, folder: str) -> dict[str, Any]:
        inside = folder.removeprefix(LOCAL).strip("./")
        if inside in self.refuses:
            return {"success": False, "error": {"message": "unknown folder"}}
        children: dict[str, dict[str, Any]] = {}
        for path in self.files:
            if inside and not path.startswith(inside + "/"):
                continue
            rest = path[len(inside) + 1 if inside else 0 :]
            name, _, deeper = rest.partition("/")
            here = f"{inside}/{name}" if inside else name
            children[here] = {
                "media_content_id": LOCAL + here,
                "can_expand": bool(deeper),
                "media_class": "directory" if deeper else "",
            }
        return {"success": True, "result": {"children": list(children.values())}}

    def _resolve(self, media: str) -> dict[str, Any]:
        return {"success": True, "result": {"url": "/media/" + media.removeprefix(LOCAL)}}

    def get(self, url: str, headers: dict[str, str] | None = None) -> Any:
        path = url.removeprefix("http://ha.local:8123/media/")
        content, changed = self.files[path]
        since = (headers or {}).get("If-Modified-Since")
        status = self.status.get(path, 200)
        if since and changed <= email.utils.parsedate_to_datetime(since).timestamp():
            status = 304
        if status == 200:
            self.downloads.append(path)

        async def read() -> bytes:
            return content

        session = HomeAssistant()
        session.status, session.read = status, read  # type: ignore[assignment,attr-defined]
        return session


@pytest.fixture
def ha(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> HomeAssistant:
    made = HomeAssistant()
    token = tmp_path / "token"
    token.write_text("secret\n")
    monkeypatch.setattr(photos, "aiohttp", made)
    monkeypatch.setattr(photos, "DEST", str(tmp_path / "photos"))
    monkeypatch.setattr(photos, "open", _open(token), raising=False)
    return made


def _open(token: Path) -> Any:
    real = open

    def opened(path: Any, *mode: Any, **options: Any) -> Any:
        return real(token if path == "/etc/ha-kiosk/token" else path, *mode, **options)

    return opened


def _sync(**env: str) -> Any:
    return photos.PhotoSync({"HA_URL": "http://ha.local:8123/lovelace/0", **env})


def _here() -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in Path(photos.DEST).iterdir()}


def _run(sync: Any) -> str:
    return str(asyncio.run(sync.sync()))


OLD = 1_600_000_000.0  # long before anything this test writes


def test_a_panel_gets_the_photos_of_the_folder_and_its_subfolders(ha: HomeAssistant) -> None:
    ha.files = {
        "panel/a.jpg": (b"a", OLD),
        "panel/2025/b.PNG": (b"b", OLD),
        "panel/film.mp4": (b"no", OLD),
        "other/c.jpg": (b"no", OLD),
    }
    assert _run(_sync(HA_PHOTO_FOLDER="/panel/")) == "photos: 2 from HA (panel), +2 -0"
    assert sorted(_here().values()) == [b"a", b"b"]
    assert {Path(name).suffix.lower() for name in _here()} == {".jpg", ".png"}


def test_what_the_panels_recorded_is_not_a_photo(ha: HomeAssistant) -> None:
    ha.files = {
        "a.jpg": (b"a", OLD),
        "kitchen-20261225-120000-snapshot-0a1b2c.jpg": (b"no", OLD),
        "captures/b.jpg": (b"no", OLD),
    }
    _run(_sync(CAPTURE_UPLOAD_DIR="captures"))
    assert list(_here().values()) == [b"a"]


def test_different_photos_never_share_a_file(ha: HomeAssistant) -> None:
    names = [
        "a b.jpg",
        "a_b.jpg",
        "a/b.jpg",
        "写真.jpg",
        "絵.jpg",
        "x" * 120 + "1.jpg",
        "x" * 120 + "2.jpg",
    ]
    ha.files = {name: (name.encode(), OLD) for name in names}
    _run(_sync())
    assert sorted(_here().values()) == sorted(name.encode() for name in names)


def test_a_second_sync_fetches_nothing_again(ha: HomeAssistant) -> None:
    ha.files = {"a.jpg": (b"a", OLD), "b.jpg": (b"b", OLD)}
    sync = _sync()
    _run(sync)
    assert _run(sync) == "photos: 2 from HA (.), +0 -0"
    assert sorted(ha.downloads) == ["a.jpg", "b.jpg"]


def test_the_photos_an_older_version_fetched_are_kept_under_their_new_names(
    ha: HomeAssistant,
) -> None:
    """Without that the first sync after an update fetches the whole library beside the old one."""
    ha.files = {"sea side.jpg": (b"sea", OLD), "a b.jpg": (b"1", OLD), "a_b.jpg": (b"2", OLD)}
    here = Path(photos.DEST)
    here.mkdir()
    (here / "sea_side.jpg").write_bytes(b"sea")
    (here / "a_b.jpg").write_bytes(b"2")  # two photos had this name: whose it is, nobody knows
    assert _run(_sync()) == "photos: 3 from HA (.), +2 -1"
    assert sorted(ha.downloads) == ["a b.jpg", "a_b.jpg"]
    assert sorted(_here().values()) == [b"1", b"2", b"sea"]


def test_a_photo_of_an_older_version_stays_until_the_new_ones_are_there(ha: HomeAssistant) -> None:
    ha.files = {"a b.jpg": (b"1", OLD), "a_b.jpg": (b"2", OLD)}
    ha.status = {"a b.jpg": 503, "a_b.jpg": 503}
    here = Path(photos.DEST)
    here.mkdir()
    (here / "a_b.jpg").write_bytes(b"2")
    sync = _sync()
    for _ in range(3):  # Home Assistant can't send them
        assert _run(sync) == "photos: 2 from HA (.), +0 -0"
        assert _here() == {"a_b.jpg": b"2"}
    ha.status = {"a b.jpg": 503}
    assert _run(sync) == "photos: 2 from HA (.), +1 -0"
    ha.status = {}
    assert _run(sync) == "photos: 2 from HA (.), +1 -1"
    assert sorted(_here().values()) == [b"1", b"2"]


def test_room_is_made_before_new_photos_are_fetched(ha: HomeAssistant) -> None:
    ha.files = {"old.jpg": (b"old", OLD)}
    _run(_sync())
    ha.files = {"new.jpg": (b"new", OLD)}
    ha.status = {"new.jpg": 503}
    assert _run(_sync()) == "photos: 1 from HA (.), +0 -1"
    assert _here() == {}


def test_a_photo_that_was_removed_goes_and_one_that_was_replaced_is_fetched_again(
    ha: HomeAssistant,
) -> None:
    ha.files = {"a.jpg": (b"a", OLD), "b.jpg": (b"b", OLD)}
    sync = _sync()
    _run(sync)
    for photo in Path(photos.DEST).iterdir():
        os.utime(photo, (OLD + 10, OLD + 10))
    ha.files = {"a.jpg": (b"new", OLD + 100)}
    assert _run(sync) == "photos: 1 from HA (.), +1 -1"
    assert list(_here().values()) == [b"new"]


def test_every_photo_gets_its_turn_to_be_looked_at(
    ha: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(photos, "RECHECK", 2)
    clock = iter(range(1, 100))
    monkeypatch.setattr(photos.time, "time", lambda: next(clock))
    ha.files = {f"{n}.jpg": (b"old", OLD) for n in range(5)}
    sync = _sync()
    _run(sync)
    for photo in Path(photos.DEST).iterdir():
        os.utime(photo, (OLD + 10, OLD + 10))
    ha.files = {name: (b"new", OLD + 100) for name in ha.files}
    ha.downloads.clear()
    counts = []
    for _ in range(3):
        _run(sync)
        counts.append(len(ha.downloads))
    assert counts == [2, 4, 5]
    assert set(_here().values()) == {b"new"}


@pytest.mark.parametrize("trouble", ["no folder", "no subfolder", "wrong token"])
def test_a_failed_look_at_the_library_removes_no_photo(ha: HomeAssistant, trouble: str) -> None:
    ha.files = {"panel/a.jpg": (b"a", OLD), "panel/sub/b.jpg": (b"b", OLD)}
    sync = _sync(HA_PHOTO_FOLDER="panel")
    _run(sync)
    if trouble == "wrong token":
        ha.token = "changed"
    else:
        ha.refuses = {"panel" if trouble == "no folder" else "panel/sub"}
    said = _run(sync)
    assert said.startswith(
        "photos: HA auth failed" if trouble == "wrong token" else "photos: no HA media"
    )
    assert sorted(_here().values()) == [b"a", b"b"]


def test_a_failed_download_leaves_no_half_photo_and_is_tried_again(ha: HomeAssistant) -> None:
    ha.files = {"a.jpg": (b"a", OLD)}
    ha.status = {"a.jpg": 500}
    sync = _sync()
    _run(sync)
    assert _here() == {}
    ha.status = {}
    _run(sync)
    assert list(_here().values()) == [b"a"]


def test_another_folder_chosen_in_home_assistant_ends_the_wait(ha: HomeAssistant) -> None:
    """The bridge says so (look): the sync neither waits half an hour nor keeps checking."""
    settings = {"HA_PHOTO_FOLDER": "one"}
    env = {"HA_URL": "http://ha.local:8123", "HA_PHOTO_FOLDER": "one", "PHOTO_SYNC_MINS": "30"}
    sync = photos.PhotoSync(env, lambda: settings)
    waits: list[float] = []
    real = sync.chosen.wait
    sync.chosen.wait = lambda timeout: waits.append(timeout) or real(0)  # type: ignore[method-assign]
    settings["HA_PHOTO_FOLDER"] = "two"
    sync.look()
    sync._wait()
    assert (waits, sync.root) == ([1800], LOCAL + "two")
    assert not sync.chosen.is_set()  # said once, taken once
    sync._wait()  # and with nothing said, the whole time: one wait, no looks in between
    assert waits == [1800, 1800]


def test_a_folder_chosen_while_a_sync_runs_is_not_missed(ha: HomeAssistant) -> None:
    settings = {"HA_PHOTO_FOLDER": "one"}
    env = {"HA_URL": "http://ha.local:8123", "HA_PHOTO_FOLDER": "one"}
    sync = photos.PhotoSync(env, lambda: settings)
    sync.look()  # before the wait begins
    settings["HA_PHOTO_FOLDER"] = "two"
    sync.chosen.wait = lambda timeout: sync.chosen.is_set() or pytest.fail("it waited")  # type: ignore[method-assign]
    sync._wait()
    assert sync.root == LOCAL + "two"


def test_settings_that_cannot_be_read_just_now_keep_the_folder(ha: HomeAssistant) -> None:
    def unreadable() -> dict[str, str]:
        raise OSError("being written")

    env = {"HA_URL": "http://ha.local:8123", "HA_PHOTO_FOLDER": "one", "PHOTO_SYNC_MINS": "30"}
    sync = photos.PhotoSync(env, unreadable)
    sync.look()
    sync._wait()
    assert sync.root == LOCAL + "one"
    without = photos.PhotoSync(env)  # as before: no reader, the folder of the start
    without.look()
    without._wait()
    assert without.root == LOCAL + "one"
    assert photos.folder_root({}) == LOCAL + "."
