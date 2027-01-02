#!/usr/bin/env python3
"""One open camera view: live video, the camera's sound, and talking back, through Home Assistant.

ha-kiosk-bridge.py starts this program when a camera is opened full-screen and ends it with the view, so
nothing of it runs the rest of the time. It uses Brilliant's Python and the panel's own GStreamer.

  Video    Home Assistant sends the camera over WebRTC, as it does to a browser: from the camera's own
           integration, or from its go2rtc. The panel needs no address or password of a camera. H.264 only;
           it is passed on undecoded to the UI's player, on a port of 127.0.0.1.
  Sound    On the speaker (INTERCOM_SPEAKER) while the view has it turned on, never while talking: there is
           no echo cancellation.
  Talking  Only with CAMERA_TALK=1, and never with ALLOW_MIC=0. The microphone (INTERCOM_MIC_DEVICE) is open
           while the button is held, and no longer than MAX_TALK. Over the same connection, or, for a camera
           whose sound Home Assistant can only play as media (UniFi Protect), posted to the Brilliant Kiosk
           integration. A CuboAI camera is talked to through its own integration, as by its dashboard card;
           it takes some seconds to get ready, and the microphone opens only then.

Nothing is recorded. The bridge writes one JSON object a line to stdin: first what to open, then
{"sound": bool}, {"volume": 0-100} or {"talk": bool, "press": int}. Every change of the state is one on stdout.
The program ends with its stdin.
"""
import asyncio
import ctypes
import importlib.util
import json
import os
import queue
import re
import sys
import threading
import time
import urllib.parse

RATE = 16000                      # of the microphone and the speaker, mono, 16 bit
FRAME = 320                       # 20 ms
MAX_TALK = 60.0                   # s, for one press
TAIL = 0.3                        # s the speaker stays silent after talking: the room still has it
CONNECT = 30                      # s until a battery camera must have woken up
CUBO_MAX = 100                    # s of one talk to a CuboAI camera, with the up to 35 s it takes to get ready
SSRC = 0x6B696F73                 # of the microphone's stream; any number does
SEND_RECV, SEND_ONLY, RECV_ONLY = 4, 2, 3          # GstWebRTCRTPTransceiverDirection
AUDIO = (("OPUS", 111, 48000, "opusenc ! rtpopuspay", "rtpopusdepay ! opusdec"),
         ("PCMU", 0, 8000, "mulawenc ! rtppcmupay", "rtppcmudepay ! mulawdec"),
         ("PCMA", 8, 8000, "alawenc ! rtppcmapay", "rtppcmadepay ! alawdec"))
H264 = ((102, "42e01f"), (103, "4d001f"), (104, "640028"))
PCM = f"audio/x-raw,format=S16LE,rate={RATE},channels=1,layout=interleaved"


def _load_common():
    """ha-kiosk-common.py, installed next to this file."""
    spec = importlib.util.spec_from_file_location(
        "ha_kiosk_common", os.path.join(os.path.dirname(os.path.abspath(__file__)), "ha-kiosk-common.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


common = _load_common()


def log(text):
    """Without addresses: that of a camera's stream can be all it takes to watch it."""
    print("camera: " + re.sub(r"(\w+://)\S+", r"\1...", str(text)), file=sys.stderr, flush=True)


def gain(volume):
    """What the sound is multiplied with. 50 leaves it as the camera sends it, 100 is four times that (12 dB)."""
    return (volume / 50) ** 2


# ---------- session descriptions ----------
def with_microphone(offer):
    """The offer with the microphone's stream announced in it: go2rtc drops a stream it was not told of,
    and webrtcbin only tells of one that is already being sent."""
    head, *media = re.split(r"(?m)^(?=m=)", offer)
    for i, part in enumerate(media):
        if part.startswith("m=audio") and re.search(r"(?m)^a=send(only|recv)\s*$", part) and "a=ssrc:" not in part:
            media[i] = part.rstrip("\r\n") + f"\r\na=ssrc:{SSRC} cname:panel\r\na=ssrc:{SSRC} msid:panel microphone\r\n"
    return head + "".join(media)


def answered(answer):
    """What the answer takes up: {"video": bool, "microphone": one of AUDIO or None}."""
    got = {"video": False, "microphone": None}
    for part in re.split(r"(?m)^(?=m=)", answer)[1:]:
        kind, port = part.split(" ", 2)[:2]
        if port == "0" or re.search(r"(?m)^a=inactive\s*$", part):
            continue
        names = {int(pt): name.upper() for pt, name in re.findall(r"(?m)^a=rtpmap:(\d+) ([\w-]+)/", part)}
        order = [int(pt) for pt in part.splitlines()[0].split()[3:]]
        if kind == "m=video":
            got["video"] = got["video"] or "H264" in names.values()
        elif kind == "m=audio" and not re.search(r"(?m)^a=sendonly\s*$", part):
            for pt in order:
                found = next((a for a in AUDIO if a[0] == names.get(pt, {0: "PCMU", 8: "PCMA"}.get(pt))), None)
                if found:
                    got["microphone"] = (found[0], pt, *found[2:])
                    break
    return got


def ice_servers(config):
    """Home Assistant's iceServers as webrtcbin wants them: (the STUN server or None, [TURN servers])."""
    stun, turn = None, []
    for server in (config.get("configuration") or {}).get("iceServers") or []:
        urls = server.get("urls") or []
        for url in [urls] if isinstance(urls, str) else urls:
            kind, _, rest = url.partition(":")
            if kind == "stun":
                stun = stun or f"stun://{rest}"
            elif kind in ("turn", "turns") and server.get("username"):
                who = ":".join(urllib.parse.quote(str(server.get(k) or ""), safe="") for k in ("username", "credential"))
                turn.append(f"{kind}://{who}@{rest}")
    return stun, turn


# ---------- GStreamer ----------
class _Description(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("sdp", ctypes.c_void_p)]


class Sdp:
    """webrtcbin's offers and answers. The panel has no introspection data for GstWebRTC and GstSdp, so
    PyGObject cannot handle them, and the C library is called directly."""

    ANSWER = 3

    def __init__(self):
        ptr, text = ctypes.c_void_p, ctypes.c_char_p
        names = (("glib-2.0", 0), ("gobject-2.0", 0), ("gstreamer-1.0", 0), ("gstsdp-1.0", 0), ("gstwebrtc-1.0", 0))
        self.glib, self.gobject, self.gst, self.sdp, self.rtc = (ctypes.CDLL(f"lib{n}.so.{v}") for n, v in names)
        for lib, name, result, *args in (
                (self.glib, "g_free", None, ptr),
                (self.gobject, "g_value_dup_boxed", ptr, ptr),
                (self.gst, "gst_promise_new", ptr),
                (self.gst, "gst_promise_wait", ctypes.c_int, ptr),
                (self.gst, "gst_promise_get_reply", ptr, ptr),
                (self.gst, "gst_structure_get_value", ptr, ptr, text),
                (self.gst, "gst_mini_object_unref", None, ptr),
                (self.sdp, "gst_sdp_message_as_text", ptr, ptr),
                (self.sdp, "gst_sdp_message_new_from_text", ctypes.c_int, text, ctypes.POINTER(ptr)),
                (self.rtc, "gst_webrtc_session_description_new", ptr, ctypes.c_int, ptr),
                (self.rtc, "gst_webrtc_session_description_free", None, ptr)):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = result, args

    def _ask(self, element, signal, arg):
        """Emits one of webrtcbin's signals that answer with a promise, and waits for it."""
        promise = self.gst.gst_promise_new()
        # A GObject's hash() is its address in PyGObject.
        self.gobject.g_signal_emit_by_name(ctypes.c_void_p(hash(element)), signal, ctypes.c_void_p(arg),
                                           ctypes.c_void_p(promise))
        self.gst.gst_promise_wait(promise)
        return promise

    def offer(self, element):
        """Makes the offer, sets it, and returns its text."""
        promise = self._ask(element, b"create-offer", None)
        reply = self.gst.gst_promise_get_reply(promise)
        value = reply and self.gst.gst_structure_get_value(reply, b"offer")
        made = value and self.gobject.g_value_dup_boxed(value)
        self.gst.gst_mini_object_unref(promise)
        if not made:
            raise RuntimeError("no offer")
        raw = self.sdp.gst_sdp_message_as_text(ctypes.cast(made, ctypes.POINTER(_Description)).contents.sdp)
        text = ctypes.string_at(raw).decode()
        self.glib.g_free(raw)
        self.gst.gst_mini_object_unref(self._ask(element, b"set-local-description", made))
        self.rtc.gst_webrtc_session_description_free(made)
        return text

    def answer(self, element, text):
        message = ctypes.c_void_p()
        if self.sdp.gst_sdp_message_new_from_text(text.encode(), ctypes.byref(message)) != 0:
            raise RuntimeError("the answer cannot be read")
        made = self.rtc.gst_webrtc_session_description_new(self.ANSWER, message)
        self.gst.gst_mini_object_unref(self._ask(element, b"set-remote-description", made))
        self.rtc.gst_webrtc_session_description_free(made)


class Connection:
    """The WebRTC connection to one camera. ``said`` is called, from any thread, with what becomes known:
    port and width and height, heard (the camera has sound), candidate, failed."""

    def __init__(self, video, microphone, native, servers, said, speaker):
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
        Gst.init(None)
        self.Gst, self.sdp, self.said, self.speaker, self.video = Gst, Sdp(), said, speaker, video
        self.microphone = self.mic_pad = self.volume = None
        self.gain = 1.0
        self.pipe = Gst.Pipeline.new(None)
        self.rtc = Gst.ElementFactory.make("webrtcbin")
        self.rtc.set_property("bundle-policy", 3)                      # max-bundle: one port
        stun, turn = servers
        if stun:
            self.rtc.set_property("stun-server", stun)
        self.pipe.add(self.rtc)
        for server in turn:
            self.rtc.emit("add-turn-server", server)
        audio = Gst.Caps.from_string(";".join(
            f"application/x-rtp,media=audio,encoding-name={name},payload={pt},clock-rate={rate}"
            + (",encoding-params=(string)2" if name == "OPUS" else "") for name, pt, rate, _, _ in AUDIO))
        # go2rtc answers one audio section with the formats of the microphone's way only, so it gets one for
        # each direction. A camera's own WebRTC expects one for both, as a browser offers it.
        both = microphone and native
        if not both:
            self.rtc.emit("add-transceiver", RECV_ONLY, audio)
        if microphone:
            self.mic_pad = self.rtc.get_request_pad("sink_%u")
            way = self.mic_pad.get_property("transceiver")
            way.set_property("codec-preferences", audio)
            way.set_property("direction", SEND_RECV if both else SEND_ONLY)
        if video or native:
            self.rtc.emit("add-transceiver", RECV_ONLY, Gst.Caps.from_string(";".join(
                f"application/x-rtp,media=video,encoding-name=H264,payload={pt},clock-rate=90000,"
                f"packetization-mode=(string)1,profile-level-id=(string){profile}" for pt, profile in H264)))
        self.rtc.connect("on-ice-candidate", lambda _e, line, text: said(candidate=(line, text)))
        self.rtc.connect("pad-added", self._pad)
        self.rtc.connect("notify::connection-state", self._state)
        bus = self.pipe.get_bus()
        bus.set_sync_handler(self._message)
        self.pipe.set_state(Gst.State.PLAYING)

    def offer(self):
        return with_microphone(self.sdp.offer(self.rtc))

    def answer(self, text):
        """Takes the answer. Returns what of it can be used, as answered()."""
        got = answered(text)
        self.sdp.answer(self.rtc, text)
        if self.mic_pad and got["microphone"]:
            _, pt, _, chain, _ = got["microphone"]
            self._attach(f"appsrc name=microphone is-live=true do-timestamp=true format=time caps={PCM} "
                         f"! audioconvert ! audioresample ! {chain} pt={pt} ssrc={SSRC}", self.mic_pad)
        return got

    def candidate(self, line, text):
        self.rtc.emit("add-ice-candidate", line, text)

    def speak(self, pcm):
        """One frame from the microphone; None after the last."""
        if self.microphone and pcm:
            self.microphone.emit("push-buffer", self.Gst.Buffer.new_wrapped(pcm))

    def loudness(self, factor):
        self.gain = factor
        if self.volume:
            self.volume.set_property("volume", factor)

    def close(self):
        self.pipe.set_state(self.Gst.State.NULL)

    def _attach(self, chain, pad):
        """Adds the elements of ``chain`` and links them with webrtcbin's ``pad``."""
        part = self.Gst.parse_bin_from_description(chain, True)
        self.pipe.add(part)
        if pad is self.mic_pad:
            part.get_static_pad("src").link(pad)
            self.microphone = part.get_by_name("microphone")
        part.sync_state_with_parent()
        if pad is not self.mic_pad:
            pad.link(part.get_static_pad("sink"))
        return part

    def _pad(self, _element, pad):
        if pad.direction != self.Gst.PadDirection.SRC:
            return
        about = (pad.get_current_caps() or pad.query_caps(None)).get_structure(0)
        name = (about.get_string("encoding-name") or "").upper()
        if about.get_string("media") == "video" and self.video and name == "H264":
            self._show(pad)
            return
        decode = next((a[4] for a in AUDIO if a[0] == name), None)
        if about.get_string("media") != "audio" or not decode:
            self._attach("fakesink sync=false async=false", pad)
            return
        part = self._attach(f"{decode} ! audioconvert ! audioresample ! {PCM} ! volume name=volume "
                            "! appsink name=out sync=false async=false emit-signals=true max-buffers=50 drop=true", pad)
        self.volume = part.get_by_name("volume")
        self.loudness(self.gain)
        part.get_by_name("out").connect("new-sample", self._sound)
        self.said(heard=True)

    def _show(self, pad):
        # A player that connects, also again later, gets everything from the last key frame on.
        part = self._attach("rtph264depay ! h264parse name=parse config-interval=-1 "
                            "! video/x-h264,stream-format=byte-stream,alignment=au "
                            "! tcpserversink name=out host=127.0.0.1 port=0 sync-method=latest-keyframe "
                            "recover-policy=keyframe sync=false async=false", pad)
        out = part.get_by_name("out")

        def sized(source, _spec):
            caps = source.get_current_caps()
            about = caps and caps.get_structure(0)
            width, height = (about.get_int(k) for k in ("width", "height")) if about else ((False, 0), (False, 0))
            if width[0] and height[0]:
                self.said(port=out.get_property("current-port"), width=width[1], height=height[1])
        part.get_by_name("parse").get_static_pad("src").connect("notify::caps", sized)

    def _sound(self, sink):
        sample = sink.emit("pull-sample")
        if sample:
            buffer = sample.get_buffer()
            self.speaker(buffer.extract_dup(0, buffer.get_size()))
        return self.Gst.FlowReturn.OK

    def _state(self, element, _spec):
        state = int(element.get_property("connection-state"))
        if state in (3, 4, 5):                                         # disconnected, failed, closed
            self.said(failed="the connection was lost")

    def _message(self, _bus, message, *_):
        if message.type == self.Gst.MessageType.ERROR:
            self.said(failed=message.parse_error()[0].message)
        return self.Gst.BusSyncReply.DROP


# ---------- microphone and speaker ----------
class Speaker:
    """Plays what the camera hears, while ``on``. The device is open only then."""

    def __init__(self, device):
        self.device, self.on, self.silent_until = device, False, 0.0
        self.frames = queue.Queue(maxsize=25)
        threading.Thread(target=self._run, daemon=True).start()

    def _wanted(self):
        return self.on and time.monotonic() >= self.silent_until

    def play(self, pcm):
        if not self._wanted():
            return
        try:
            self.frames.put_nowait(pcm)
        except queue.Full:                                             # late: the newest counts
            try:
                self.frames.get_nowait()
            except queue.Empty:
                pass

    def close(self):
        self.on = False
        self.frames.put(None)

    def _run(self):
        import alsaaudio
        while (pcm := self.frames.get()) is not None:
            out = None
            if not self._wanted():                                     # left over from before it was silenced
                continue
            try:
                out = alsaaudio.PCM(alsaaudio.PCM_PLAYBACK, device=self.device, rate=RATE, channels=1,
                                    format=alsaaudio.PCM_FORMAT_S16_LE, periodsize=FRAME)
                while pcm and self._wanted():
                    out.write(pcm)
                    pcm = self.frames.get(timeout=1)
                if pcm is None:
                    return
            except queue.Empty:
                pass
            except Exception as e:
                log(f"speaker: {e}")
                time.sleep(1)
            finally:
                if out is not None:
                    out.close()


class Microphone:
    """Open from start() to stop(), or to the end of MAX_TALK; then ``ended`` is called, from any thread, and
    only after that it may be started again."""

    def __init__(self, device, ended):
        self.device, self.ended = device, ended
        self.talking = threading.Event()

    def start(self, take):
        """Hands every 20 ms to ``take``, and None at the end."""
        self.talking.set()
        threading.Thread(target=self._run, args=(take,), daemon=True).start()

    def stop(self):
        self.talking.clear()

    def _run(self, take):
        import alsaaudio
        pcm = None
        try:
            end, kept = time.monotonic() + MAX_TALK, b""
            pcm = alsaaudio.PCM(alsaaudio.PCM_CAPTURE, device=self.device, rate=RATE, channels=1,
                                format=alsaaudio.PCM_FORMAT_S16_LE, periodsize=FRAME)
            while self.talking.is_set() and time.monotonic() < end:
                count, data = pcm.read()
                kept += data if count > 0 else b""
                while len(kept) >= FRAME * 2:
                    take(kept[:FRAME * 2])
                    kept = kept[FRAME * 2:]
        except Exception as e:
            log(f"microphone: {e}")
        finally:
            if pcm is not None:
                pcm.close()
            take(None)
            self.ended()


# ---------- the view ----------
class View:
    """One camera view. ``state`` is what the UI sees."""

    def __init__(self, ask, env, token, tell):
        self.env, self.token, self.tell = env, token, tell
        self.base = (re.match(r"https?://[^/\s]+", env.get("HA_URL", "")) or [""])[0]
        self.camera, self.video = str(ask["camera"]), ask.get("video") is True
        self.native = ask.get("native") is True
        self.media = ask.get("speaker") is True                        # it talks through the integration
        self.cubo = str(ask.get("cubo") or "")                         # the device id of a CuboAI camera
        self.apart = self.media or bool(self.cubo)                     # talking does not need the connection
        two_way = ask.get("two_way") is True or common.talks_anyway(env, self.camera)
        self.may = common.may_talk_to_cameras(env) and (two_way or self.apart)
        self.state = {"state": "connecting", "port": 0, "width": 0, "height": 0, "sound": False, "on": False,
                      "volume": common.camera_volume(env), "talk": False, "opening": False, "talking": False,
                      "error": ""}
        self.connection = None
        self.pressed = self.released = 0                               # the last press that talked; that was let go
        self.waiting = 0                                               # one that waits for the last to be closed
        self.busy = False                                              # from a press until all of it is closed
        self.frames = None                                             # what is said, when it goes apart
        self.speaker = Speaker(env.get("INTERCOM_SPEAKER") or "dmix_filtered")
        self.microphone = Microphone(env.get("INTERCOM_MIC_DEVICE") or "default",
                                     lambda: self._later(self._hushed))
        self.loop = self.ended = None

    def _set(self, **news):
        if any(self.state[k] != v for k, v in news.items()):
            self.state.update(news)
            self.tell(self.state)

    def _later(self, fn, *args):
        """Runs ``fn`` in the loop, from any thread, also while the loop is being closed."""
        try:
            self.loop.call_soon_threadsafe(fn, *args)
        except RuntimeError:
            pass

    # --- orders
    def order(self, what):
        if "sound" in what:
            self._sound(what["sound"] is True)
        if "volume" in what:
            self._set(volume=max(0, min(100, int(what["volume"]))))
            if self.connection:
                self.connection.loudness(gain(self.state["volume"]))
        if "talk" in what:
            self._talk(what["talk"] is True, int(what.get("press") or 0))

    def _sound(self, on):
        self.speaker.on = on and self.state["sound"]
        self._set(on=self.speaker.on)

    def _talk(self, on, press):
        """``press`` counts the presses of the button. The requests of quick ones can overtake each other, and
        none may open the microphone after its own release or that of a later press, or twice."""
        if not on:
            self.released = max(press, self.released)
            if press >= self.pressed:
                self.microphone.stop()
                if self.state["opening"]:                              # the microphone, which ends it, never opened
                    self.frames.put_nowait(None)
            return
        if not self.state["talk"] or press <= max(self.pressed, self.released):
            return
        if self.busy:
            self.waiting = press
            return
        self.pressed, self.waiting, self.busy = press, 0, True
        self._set(error="" if self.state["error"] in ("talk", "busy") else self.state["error"])
        if not self.apart:
            self._speak(self.connection.speak)
            return
        frames = self.frames = asyncio.Queue()
        if self.cubo:
            self._set(opening=True)
            self.loop.create_task(self._send_cubo(frames))
        else:
            self.loop.create_task(self._send(frames))
            self._speak(lambda pcm: self._later(frames.put_nowait, pcm))

    def _speak(self, take):
        self.speaker.silent_until = float("inf")
        self.microphone.start(take)
        self._set(opening=False, talking=True)

    def _hushed(self):
        """The microphone was closed."""
        self.speaker.silent_until = time.monotonic() + TAIL
        self._set(talking=False)
        if not self.cubo:                                              # its talk has an end of its own
            self._free()

    def _free(self):
        self.busy = False
        if self.waiting:
            self._talk(True, self.waiting)

    # --- talking through the integration
    async def _send(self, frames):
        async def body():
            while (pcm := await frames.get()) is not None:
                yield pcm
        try:
            async with self.http.post(f"{self.base}/api/brilliant_kiosk/talk/{self.camera}", data=body(),
                                      headers={"Authorization": f"Bearer {self.token}"}) as r:
                if r.status != 200:
                    raise RuntimeError(f"Home Assistant answered {r.status}")
        except Exception as e:
            log(f"talking: {e}")
            self.microphone.stop()
            self._set(error="talk")

    async def _send_cubo(self, frames):
        """One talk: a subscription to cuboai/talk. What is said goes there as binary messages, each with the
        number that it gave us in front; the number alone is the end."""
        try:
            async with self.http.ws_connect(self._socket(), heartbeat=20) as ws:
                await self._sign_in(ws)
                await ws.send_json({"id": 1, "type": "cuboai/talk", "device_id": self.cubo, "sample_rate": RATE,
                                    "max_secs": CUBO_MAX})
                began = self.loop.create_future()
                listening = asyncio.ensure_future(self._hear_cubo(ws, frames, began))
                try:
                    await asyncio.wait((began, listening), timeout=15, return_when=asyncio.FIRST_COMPLETED)
                    if listening.done() or not began.done():
                        raise RuntimeError("the camera's integration did not answer") from (
                            listening.exception() if listening.done() else None)
                    number, pcm = bytes([began.result()]), b""
                    while pcm is not None and not listening.done():
                        try:
                            pcm = await asyncio.wait_for(frames.get(), 1)
                        except asyncio.TimeoutError:                   # not ready yet: silence, or it gives up
                            pcm = bytes(FRAME * 2)
                        await ws.send_bytes(number + (pcm or b""))
                    await asyncio.wait_for(listening, 15)
                finally:
                    listening.cancel()
                    await asyncio.gather(listening, return_exceptions=True)
        except Exception as e:
            why = str(e.__cause__ or e) or type(e).__name__
            log(f"talking: {why}")
            self.microphone.stop()
            self._set(error="busy" if why in ("speaker_busy", "busy") else "talk")
        finally:
            self._set(opening=False)
            while self.state["talking"]:                               # the microphone's thread is still closing it
                await asyncio.sleep(0.01)
            self._free()

    async def _hear_cubo(self, ws, frames, began):
        """Until the talk has ended; what went wrong is raised."""
        async for message in ws:
            said = json.loads(message.data)
            if said.get("type") == "result" and not said.get("success"):
                raise RuntimeError((said.get("error") or {}).get("code"))
            event = said.get("event") or {}
            kind = event.get("type")
            if kind == "started":
                began.set_result(event["handler_id"])
            elif kind == "live" and self.pressed > self.released:
                self._speak(lambda pcm: self._later(frames.put_nowait, pcm))
            elif kind == "error":
                raise RuntimeError(event.get("code"))
            elif kind == "ended":
                self.microphone.stop()
                return
        raise RuntimeError("Home Assistant closed the connection")

    # --- the connection
    async def run(self):
        import aiohttp
        self.loop, self.ended = asyncio.get_running_loop(), asyncio.Event()
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=10)) as self.http:
            try:
                if self.apart:
                    self._set(talk=self.may)
                await self._connect()
            except Exception as e:
                self._fail(str(e) or type(e).__name__)
            finally:
                self.microphone.stop()
                self.speaker.close()
                if self.connection:
                    await self.loop.run_in_executor(None, self.connection.close)

    def _fail(self, why, error="lost"):
        if self.state["state"] != "failed":
            log(why)
            if not self.apart:
                self.microphone.stop()
            self.speaker.on = False
            self._set(state="failed", port=0, sound=False, on=False, talk=self.apart and self.may, error=error)

    def _said(self, **news):
        self._later(self._heard, news)

    def _heard(self, news):
        if self.state["state"] == "failed":                            # still on its way when it broke off
            return
        if "failed" in news:
            self._fail(news["failed"])
            self.ended.set()
        elif "candidate" in news:
            self.candidates.put_nowait(news["candidate"])
        elif "heard" in news:
            self._set(state="live", sound=True)
        elif "port" in news:
            self._set(state="live", **news)

    def _socket(self):
        return self.base.replace("http", "ws", 1) + "/api/websocket"

    async def _sign_in(self, ws):
        await ws.receive_json()
        await ws.send_json({"type": "auth", "access_token": self.token})
        if (await ws.receive_json()).get("type") != "auth_ok":
            raise RuntimeError("Home Assistant refused the token")

    async def _connect(self):
        number = 0

        async def send(kind, **fields):
            nonlocal number
            number += 1
            await ws.send_json({"id": number, "type": kind, "entity_id": self.camera, **fields})
            return number

        async with self.http.ws_connect(self._socket(), heartbeat=20) as ws:
            await self._sign_in(ws)
            asked = await send("camera/webrtc/get_client_config")
            while (reply := await ws.receive_json()).get("id") != asked:
                pass
            if not reply.get("success"):
                self._fail(f"no WebRTC: {reply.get('error')}", "unsupported")
                return
            self.candidates = asyncio.Queue()
            self.connection = await self.loop.run_in_executor(None, lambda: Connection(
                self.video, self.may and not self.apart, self.native, ice_servers(reply["result"]), self._said,
                self.speaker.play))
            self.connection.loudness(gain(self.state["volume"]))
            offer = await self.loop.run_in_executor(None, self.connection.offer)
            offered = await send("camera/webrtc/offer", offer=offer)
            session = self.loop.create_future()

            async def candidates():
                name = await session
                while True:
                    line, text = await self.candidates.get()
                    await send("camera/webrtc/candidate", session_id=name,
                               candidate={"candidate": text, "sdpMLineIndex": line})

            async def listen():
                async for message in ws:
                    said = json.loads(message.data)
                    if said.get("id") != offered:
                        continue
                    if said.get("type") == "result" and not said.get("success"):
                        raise RuntimeError(f"offer refused: {said.get('error')}")
                    event = said.get("event") or {}
                    await self._event(event, session)
                raise RuntimeError("Home Assistant closed the connection")

            async def deadline():
                await asyncio.sleep(CONNECT)
                if self.state["state"] == "connecting":
                    raise RuntimeError("the camera sends nothing")
                await asyncio.Event().wait()

            tasks = [asyncio.ensure_future(t) for t in (candidates(), listen(), deadline(), self.ended.wait())]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def _event(self, event, session):
        kind = event.get("type")
        if kind == "session" and not session.done():
            session.set_result(event["session_id"])
        elif kind == "answer":
            got = await self.loop.run_in_executor(None, self.connection.answer, event["answer"])
            if not self.apart:
                self._set(talk=self.may and got["microphone"] is not None)
            if self.video and not got["video"]:
                log("the camera has no H.264 video")
                self._set(error="no_h264")
        elif kind == "candidate":
            found = event.get("candidate") or {}
            if found.get("candidate"):
                await self.loop.run_in_executor(None, self.connection.candidate, found.get("sdpMLineIndex") or 0,
                                                found["candidate"])
        elif kind == "error":
            raise RuntimeError(f"{event.get('code')}: {event.get('message')}")


async def serve(view, lines):
    """Runs the view until ``lines`` (stdin) ends."""
    loop = asyncio.get_running_loop()
    closed = asyncio.Event()

    def orders():
        for line in lines:
            try:
                what = json.loads(line)
            except ValueError:
                continue
            loop.call_soon_threadsafe(view.order, what)
        loop.call_soon_threadsafe(closed.set)

    threading.Thread(target=orders, daemon=True).start()
    running = asyncio.ensure_future(view.run())
    await closed.wait()                                                # also after a failure: it is shown
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)


def main():
    ask = json.loads(sys.stdin.readline())
    with open("/etc/ha-kiosk/token", encoding="utf-8") as f:
        token = f.read().strip()
    out = threading.Lock()

    def tell(state):
        with out:
            print(json.dumps(state), flush=True)

    asyncio.run(serve(View(ask, common.read_settings(), token, tell), sys.stdin))


if __name__ == "__main__":
    try:
        main()
    finally:
        sys.stdout.flush()
        os._exit(0)                                                    # no waiting for a sound device's thread
