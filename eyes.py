"""Pluto's eyes: while you talk to Pluto, Gemini Live can see your screen and your camera, hear you, and answer out loud.

How it works:
- The eyes are on unless you turn them off ("close your eyes", or the switch in Pluto Control). They only look while
  you talk to Pluto: "Hey Pluto", the talk key or the Talk button starts a live talk with Gemini Live, using your own
  Gemini key. Your voice and one picture a second (the screen, with the camera beside it) go to Gemini Live, and it
  answers in its own voice. You can talk over it. When the talk ends ("bye", or 30 quiet seconds) the connection is
  closed and nothing more is sent.
- Gemini can't click or type: anything that needs doing on the laptop, phone or web it asks Pluto to do (pluto_do),
  so Pluto's own checks and confirmations still apply.

Privacy promises:
- No pictures or sound are saved. What you and Gemini say shows in Pluto Control and goes to Pluto's History like any
  talk (only while the History switch is on). Only short status lines go to Pluto's log, never the key, the address
  it's sent to, what was said, or a picture.
- Nothing is sent outside a talk. The camera opens when a talk starts and closes a few minutes after the last one, at
  once when a call starts, and at once when the eyes are turned off. If Pluto's listening stops checking in, the talk
  ends by itself.
- The screen is never sent while the lock screen, a password box, a password manager, a banking or payment page or a
  private window is on it (in front, or open beside the window you're using): Gemini gets a grey panel and a note
  that the screen is hidden. If Pluto can't check, it hides the screen too. On the lock screen the camera is hidden as
  well.
- On Windows a small sign at the top of the screen says what Pluto can see (the sign is left out of the pictures);
  a Mac shows its own camera and screen-recording lights.
- Gemini Live is Google's service: on Google's free tier, Google may use what's sent to improve its products.
"""
import base64
import collections
import io
import json
import logging
import os
import queue
import re
import shutil
import site
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import zlib

import numpy as np

import onmac
import tongues

try:
    import av  # PyAV: makes the JPEG pictures, and reads PNGs the quick way can't
except ImportError:
    av = None

try:
    from websockets.sync.client import connect as _ws_connect
except ImportError:  # Pluto's voice environment: borrow 'websockets' from the main Python install (as bridge.py does)
    for _p in (os.path.join(sys.base_prefix, "Lib", "site-packages"), site.getusersitepackages()):
        if os.path.isdir(os.path.join(_p, "websockets")) and _p not in sys.path:
            sys.path.append(_p)
    try:
        from websockets.sync.client import connect as _ws_connect
    except ImportError:
        _ws_connect = None  # why_not() says so

MODEL = "models/gemini-4-live"
VOICE = "Kore"
LIVE_URL = ("wss://generativelanguage.googleapis.com/ws/"
            "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")
CAM_W, CAM_H = 384, 288   # the camera's picture, beside the screen
SCREEN_W = 1024           # the screen's picture, this wide
LINGER = 180              # seconds the camera stays open after a talk (so the next talk can see at once)
CONNECT_WAIT = 8.0        # seconds to connect and hear "ready" from Gemini Live
# seconds of your voice kept while connecting, sent the moment it's ready: the longest a start or a reconnect can take
# (two tries and a pause), so a request said early in it isn't cut off, for Gemini or for Pluto if it can't connect
HOLD_S = 2 * CONNECT_WAIT + 3.0
RETRY_AFTER = 60          # seconds before trying Gemini Live again after it didn't answer
# seconds between the first picture and the words you said with "Hey Pluto": sooner, and Gemini answers before it has
# looked (15 Dec, real test, 2 tries each: 0 s -> "bright blue" and no answer; 0.5 s and 1 s -> "red", which was right)
FIRST_LOOK = 1.0
STALL_S = 5.0             # seconds without Pluto's half-second tick() before a talk ends by itself (its listening stalled)
DROPS_MAX = 3             # connections lost in a minute before Pluto stops reconnecting (Google closing each one at once)

RATE = 16000              # your voice, the way Gemini Live wants it
SPEAK_RATE = 24000        # Gemini Live's voice (and Pluto's mouth)
REFUSED_WAIT = 600        # Google refused the model or the key: knocking again every minute won't help
DO_WAIT = 25.0            # seconds Gemini waits for Pluto to do something before hearing "still working"
STILL_WORKING = "Pluto is still working on it and will say when it's done."
# Gemini saying it has passed something on ("I've asked Pluto...", "I'll get right on that"). Now and then it says so without
# having asked at all (15 Dec, real test: 1 time in 8), and then nothing would happen
CLAIM = re.compile(r"\b(?:(?:asked|asking|told|telling|tell|ask|having|have) pluto\b|(?:got|get|getting) (?:that|it|this) (?:started|going)|"
                   r"started (?:that|this|it|the (?:process|task|job))\b|get(?:ting)? (?:right )?on (?:that|it)\b|"
                   r"let you know (?:as soon as|when|once) it)", re.I)
NOT_ASKED = ("(Pluto got no request just now, so nothing has been started. If they asked for something to be done, or corrected "
             "you, call pluto_do with their words now. Otherwise say nothing.)")
TAKE_BACK_S = 20.0        # after a failed start your words go back to Pluto only while fresh (never run a stale request)
OUTBOX = 300              # messages waiting to go out (about 30 s of voice) before some are dropped
CAMERAS_EVERY = 60        # seconds a camera list stays fresh
SEE = ("both", "screen", "camera")
TALKING = ("connecting", "live")
UNSURE = "something Pluto couldn't check"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PNG_SIG = b"\x89PNG\r\n\x1a\n"

# websockets' own debug lines include the address, and the key is in it: they go nowhere
_QUIET = logging.getLogger("pluto.eyes.websocket")
_QUIET.setLevel(logging.CRITICAL + 1)
_QUIET.propagate = False
_QUIET.disabled = True


def _ffmpeg():
    """The ffmpeg Pluto's ears use (voice.py finds it on PATH, or where winget put it)."""
    try:
        import voice
        return voice.FFMPEG
    except Exception:  # (voice.py needs the mic guard: if it can't load, look on PATH ourselves)
        return shutil.which("ffmpeg") or "ffmpeg"


# ---- cameras ----
VIRTUAL_CAM = re.compile(r"virtual|\bobs\b|snap camera|xsplit|manycam|capture screen", re.I)


def cameras():
    """The cameras on this computer, by name. ffmpeg only lists them (none is opened). [] if ffmpeg is missing."""
    mac = onmac.MAC
    args = ["-f", "avfoundation", "-list_devices", "true", "-i", ""] if mac else \
        ["-list_devices", "true", "-f", "dshow", "-i", "dummy"]
    try:  # (device names come in UTF-8, like the mic list in voice.py)
        out = subprocess.run([_ffmpeg(), "-hide_banner", *args], capture_output=True, text=True, encoding="utf-8",
                             errors="replace", stdin=subprocess.DEVNULL, creationflags=NOWIN, timeout=20).stderr
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return parse_cameras(out or "", mac=mac)


def parse_cameras(text, mac=False):
    """Camera names in ffmpeg's device list (on its own, so the tests can feed it canned text)."""
    text = text or ""
    if mac:  # "[AVFoundation indev @ 0x..] [0] FaceTime HD Camera", video devices first, then "audio devices"
        video = re.split(r"audio devices", text, maxsplit=1, flags=re.I)[0]
        names = [m.group(1) for m in re.finditer(r"^\[[^\]]*\]\s*\[\d+\]\s*(.+?)\s*$", video, re.M)]
        names = [n for n in names if not re.match(r"capture screen \d+$", n, re.I)]  # the screen isn't a camera
    else:  # '"Integrated Camera" (video)'; a device that does both says (audio, video)
        names = [n for n, kinds in re.findall(r'"([^"]+)" \(([^)]*)\)', text) if "video" in kinds.split(", ")]
        if not names and "DirectShow video devices" in text:  # older ffmpeg: a section of quoted names
            part = text.split("DirectShow video devices", 1)[1].split("DirectShow audio devices", 1)[0]
            names = [m.group(1) for m in re.finditer(r'^\[[^\]]*\]\s+"([^"]+)"\s*$', part, re.M)]
    return list(dict.fromkeys(names))


def pick_camera(names, prefer=""):
    """The camera you picked while it's plugged in, else the first real one, else ''. Virtual cameras (OBS, Snap
    Camera...) show no one; a phone used as a camera (Iriun Webcam) is real."""
    names = [n for n in (names or []) if n]
    if prefer and prefer in names:
        return prefer
    return next((n for n in names if not VIRTUAL_CAM.search(n)), "")


# ---- what must never be sent ----
PRIVATE = re.compile(r"\b(?:incognito|inprivate|private browsing)\b", re.I)
PASSWORDS = re.compile(r"\b(?:passwords?|password manager|bitwarden|1password|lastpass|keepass(?:xc)?|dashlane)\b", re.I)
MONEY = re.compile(r"\b(?:net ?banking|internet banking|bank(?:s|ing)?|upi|bhim|paytm|phonepe|google pay|gpay|razorpay|"
                   r"paypal|stripe|checkout|payments?|pay now|billing|card details|credit card|debit card|cvv|wallet|"
                   r"zerodha|groww|upstox|angel one|demat|coinbase|binance|wazirx|coindcx|aadhaa?r|digilocker|pan card|"
                   r"income tax)\b", re.I)
HIDE = re.compile(f"{PRIVATE.pattern}|{PASSWORDS.pattern}|{MONEY.pattern}", re.I)  # window titles never sent


def _title_reason(title):
    """Why a window with this title is never sent ('' if it may be)."""
    if PRIVATE.search(title):
        return "a private window"
    if PASSWORDS.search(title):
        return "a password manager"
    if HIDE.search(title):
        return "a banking or payment window"
    return ""


def _other_titles(desktop):
    """Titles of the other windows that may be on the screen, minimised ones left out. The whole screen is sent, so a
    bank page beside the window you're using counts too. Raises if they can't be listed."""
    if onmac.MAC and callable(getattr(desktop, "_windows", None)):  # a Mac: (app, index, title, minimised, in front)
        return [r[2] for r in desktop._windows() if not r[3]]
    wins = getattr(desktop, "app_windows", None)
    if not callable(wins):
        return []
    small = getattr(getattr(desktop, "user32", None), "IsIconic", None)  # Windows: a minimised window isn't seen
    return [t for h, t in wins() if not (small and small(h))]


def _windows_reason(desktop):
    """What's on the screen that's never sent: the window in front, then the others. Raises if Pluto can't tell."""
    title = str(desktop.foreground() or "")
    if not title and onmac.MAC:
        return UNSURE  # a Mac says '' when Pluto isn't allowed to ask which window is in front
    for t in [title] + list(_other_titles(desktop)):
        reason = _title_reason(str(t or ""))
        if reason:
            return reason
    return ""


def hidden_reason(desktop, uia):
    """'' when the screen may be sent, else what's on it that keeps it hidden ('a password box'...). A check that
    fails, or doesn't answer in time, hides the screen too: Pluto only sends what it could check."""
    try:
        if desktop.screen_locked():
            return "the lock screen"
        ask = getattr(uia, "secret_state", None)  # True, False, or None when the password-box check didn't answer
        secret = ask() if callable(ask) else uia.typing_secret()
        if secret is None:
            return UNSURE
        if secret:
            return "a password box"
        return _windows_reason(desktop)
    except Exception:
        return UNSURE


def recheck(desktop):
    """Right after the screen's picture is taken: the lock screen and the windows again, so a window or tab that came
    up between the check and the picture isn't sent. '' if the picture may go."""
    try:
        return "the lock screen" if desktop.screen_locked() else _windows_reason(desktop)
    except Exception:
        return UNSURE


def _locked(desktop):
    try:
        return bool(desktop.screen_locked())
    except Exception:
        return True  # can't tell: treat it as locked, so the camera stays hidden


# ---- pictures ----
def decode_png(data):
    """PNG bytes -> numpy uint8 (h, w, 3). desktop.png() makes plain RGB PNGs with unfiltered rows: those are read
    directly (quick); any other PNG (a Mac's screenshot, say) is decoded by PyAV."""
    data = bytes(data)
    if data[:8] == PNG_SIG:
        try:
            rgb = _plain_png(data)
        except (ValueError, struct.error, zlib.error):
            rgb = None
        if rgb is not None:
            return rgb
    if av is None:
        raise RuntimeError("PyAV is missing")
    with av.open(io.BytesIO(data)) as box:
        for frame in box.decode(video=0):
            return frame.to_ndarray(format="rgb24")
    raise ValueError("no picture in it")


def _plain_png(data):
    """An 8-bit RGB PNG whose rows all use filter 0, read with struct and zlib alone; None for any other kind."""
    pos, size, idat = 8, None, []
    while pos + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if kind == b"IHDR":
            w, h, depth, color, _comp, _filt, interlace = struct.unpack(">IIBBBBB", body[:13])
            if (depth, color, interlace) != (8, 2, 0):
                return None
            size = (h, w)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if size is None or not idat:
        return None
    h, w = size
    raw = np.frombuffer(zlib.decompress(b"".join(idat)), np.uint8)
    if raw.size != h * (w * 3 + 1):
        return None
    raw = raw.reshape(h, w * 3 + 1)
    if raw[:, 0].any():
        return None  # some rows use PNG's filters: PyAV undoes those
    return np.ascontiguousarray(raw[:, 1:]).reshape(h, w, 3)


def picture(screen, cam):
    """One picture for Gemini: the screen on the left, the camera beside it at the top right, black elsewhere. Either
    may be None (then the other alone); both None -> None."""
    if screen is None and cam is None:
        return None
    if cam is None:
        return screen
    if screen is None:
        return cam
    sh, sw = screen.shape[:2]
    ch, cw = cam.shape[:2]
    out = np.zeros((max(sh, ch), sw + cw, 3), np.uint8)
    out[:sh, :sw] = screen[..., :3]
    out[:ch, sw:] = cam[..., :3]
    return out


def jpeg(rgb):
    """numpy uint8 (h, w, 3) -> JPEG bytes (PyAV's encoder at a fixed good quality; odd sizes lose one edge row)."""
    if av is None:
        raise RuntimeError("PyAV is missing")
    rgb = np.asarray(rgb)
    h, w = rgb.shape[0] - rgb.shape[0] % 2, rgb.shape[1] - rgb.shape[1] % 2
    if h < 2 or w < 2:
        raise ValueError("the picture is too small")
    rgb = np.ascontiguousarray(rgb[:h, :w, :3], dtype=np.uint8)
    ctx = av.CodecContext.create("mjpeg", "w")
    ctx.width, ctx.height, ctx.pix_fmt = w, h, "yuvj420p"
    ctx.qmin = ctx.qmax = 4
    frame = av.VideoFrame.from_ndarray(rgb, format="rgb24").reformat(format="yuvj420p")
    return b"".join(bytes(p) for p in list(ctx.encode(frame)) + list(ctx.encode(None)))


# ---- what Gemini Live is told ----
def instructions(name, user, memories="", langs=(), apps=(), hands=""):
    """Gemini Live's rules for a talk (its system instruction): who it is, how it talks, what it sees, and that Pluto
    does the doing. memories: Pluto's 'Things Alex asked you to remember' text, added at the end. apps: the names of the
    apps open now, so their names are heard right (15 Dec: 'Antigravity' was heard as 'Integrately', five times over)."""
    names = ", ".join(str(a) for a in apps or () if a)
    who = str(user or "").strip()
    who = who if who and who.lower() != "friend" else "the user"  # ('friend' is Pluto's word for a name it doesn't know)
    tongue = ["English"] + [tongues.NAMES.get(x, str(x)) for x in (langs or ()) if x and x != "en"]
    speak = tongue[0] if len(tongue) == 1 else ", ".join(tongue[:-1]) + " or " + tongue[-1]
    return (f"You are {name}, a friendly voice assistant on {who}'s laptop, talking with {who} out loud, live. "
            "Answer in one or two short, warm sentences: no lists, no markdown, no emojis. "
            f"Speak the language {who} speaks ({speak}). "
            "About once a second you get a picture: the screen on the left and the camera on the right (or just one "
            "of them). Use it when it helps (\"what's this?\", \"what's on my screen?\"), but don't describe it "
            "unless asked. If a note says the screen is hidden, say you can't see it right now, and never guess "
            "what's on it. "
            "Pluto, the assistant on this laptop, is your hands: it can click, type and open anything here, also when you "
            "can't see the screen. So never say you can't do something, and never tell them to do it themselves: call "
            "pluto_do, without asking first. For anything that needs doing on the laptop, phone or web (open or close an "
            "app or site, send a message or email, a timer, alarm or reminder, play music, search inside an app, "
            f"change a setting, or a longer job), call pluto_do with the request in {who}'s own words, complete. "
            "Then say briefly what pluto_do answered. Never say something is done unless pluto_do said so. An answer "
            "like \"On it\" only means Pluto has started: say that it has started. How far it is, you only know from "
            "what pluto_do answers: never guess that it's logging in, has reached a page or is nearly done. If a step "
            f"didn't work, say so plainly. If {who} says something more about a job that's running, or corrects you, "
            f"call pluto_do again with {who}'s new words. "
            "What they ask next is nearly always about the app they're already in. If they don't say where (\"search for Rahul\", "
            "\"message him\"), never add a place yourself and never use Google Search for it: pass it on as they said it, with the "
            "person's name if you know who they mean. Pluto knows which app they're in, and tells you if it has to be asked. "
            + hands
            + (f"Apps open on the laptop now: {names}. A name you hear is often one of these. " if names else "")
            + f"Names are easy to mishear: if {who} corrects or spells a name, believe the letters they say, drop the name "
            "you had, and say the new one back. If it still isn't clear after one correction, ask which app or website "
            "they mean, or look for it on the screen, instead of going on with your guess. "
            "For facts, news, weather and prices, use Google Search if you have it; if you don't, call pluto_do with "
            "the question (Pluto can look it up). "
            "If what you hear wasn't said to you (a TV, a video, music, or people talking to each other), stay "
            f"silent. When {who} is done (bye, that's all, thanks, stop listening), say a very short goodbye and "
            "call end_conversation. If they ask you to stop looking, to close your eyes or to turn off the camera, "
            "call close_eyes. Never read out passwords, OTPs, or card or account numbers you might see."
            + (memories or ""))


TOOLS = [{"functionDeclarations": [
    {"name": "pluto_do",
     "description": "Ask Pluto, the assistant on this laptop, to do something: open or close an app or website, send "
                    "a message or email, set a timer, alarm or reminder, play music, search inside an app, change a "
                    "setting, or any longer job on the laptop, phone or web; or look something up on the internet "
                    "(news, weather, prices). Returns what Pluto said.",
     "parameters": {"type": "OBJECT",
                    "properties": {"request": {"type": "STRING",
                                               "description": "What the user wants, in their own words and complete, "
                                                              "e.g. 'send Alex a WhatsApp saying I'll be late'."}},
                    "required": ["request"]}},
    {"name": "end_conversation",
     "description": "The user is done talking (bye, that's all, thanks, stop listening). Call it right after a very "
                    "short goodbye."},
    {"name": "close_eyes",
     "description": "The user wants you to stop looking: close your eyes, stop looking at the screen, or turn off the "
                    "camera."}]},
    {"googleSearch": {}}]


# ---- the camera ----
def _read_exact(stream, n):
    """Exactly n bytes from a pipe, or None at its end."""
    buf = bytearray()
    while len(buf) < n:
        got = stream.read(n - len(buf))
        if not got:
            return None
        buf += got
    return bytes(buf)


class Camera:
    """The camera through ffmpeg: two pictures a second, fitted into CAM_W x CAM_H. Only the newest picture is kept,
    in memory; nothing is saved."""

    def __init__(self, name, log=print):
        self.name, self.log = name, log
        self.p, self.alive, self._last = None, False, None

    def start(self):
        if onmac.MAC:
            src = ["-f", "avfoundation", "-framerate", "30", "-i", self.name + ":none"]
        else:
            src = ["-f", "dshow", "-rtbufsize", "16M", "-i", "video=" + self.name]
        fit = (f"fps=2,scale={CAM_W}:{CAM_H}:force_original_aspect_ratio=decrease,"
               f"pad={CAM_W}:{CAM_H}:(ow-iw)/2:(oh-ih)/2")
        self.p = subprocess.Popen([_ffmpeg(), "-hide_banner", "-loglevel", "error", *src, "-vf", fit,
                                   "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  creationflags=NOWIN)
        self.alive = True
        threading.Thread(target=self._read, args=(self.p,), daemon=True, name="eyes-camera-read").start()
        return self

    def _read(self, p):
        size = CAM_W * CAM_H * 3
        try:
            while self.alive:
                buf = _read_exact(p.stdout, size)
                if buf is None:
                    break
                self._last = (time.time(), np.frombuffer(buf, np.uint8).reshape(CAM_H, CAM_W, 3))
        except (OSError, ValueError):
            pass
        if self.alive and self.p is p:  # ffmpeg ended by itself (unplugged, or another app took the camera)
            self.alive = False
            self.log("eyes: the camera stopped sending pictures")

    def latest(self, fresh=3.0):
        """The newest picture, or None if it's older than `fresh` seconds (or the camera is closed)."""
        got = self._last
        if got is None or time.time() - got[0] > fresh:
            return None
        return got[1]

    def stop(self):
        self.alive, self._last = False, None
        p, self.p = self.p, None
        if p is not None:
            try:
                p.kill()
                p.wait(timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass


# ---- small helpers ----
class _Fail(Exception):
    """A failure whose message is already short and safe for the log."""


class _Turn(queue.Queue):
    """The pieces of one spoken turn of Gemini's, for the mouth (None ends it). done: Gemini finished that turn. cut:
    it was stopped, so what's left of it is never played."""
    done = cut = False


def _drop(q):
    """A turn that is cut: what's waiting in it isn't played, and if it hasn't started yet it never starts."""
    q.cut = True
    try:
        while True:
            q.get_nowait()
    except queue.Empty:
        pass
    q.put(None)


def _parse(raw):
    """A server message as a dict (they come as text or as binary frames of UTF-8 JSON); None if it isn't one."""
    if isinstance(raw, (bytes, bytearray, memoryview)):
        raw = bytes(raw).decode("utf-8", "replace")
    try:
        m = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return m if isinstance(m, dict) else None


def _seconds(v, default):
    """'12.5s' (how Google writes a duration) -> 12.5."""
    try:
        return float(str(v).strip().rstrip("s"))
    except (TypeError, ValueError):
        return default


def _rate(mime):
    m = re.search(r"rate=(\d+)", mime or "")
    return int(m.group(1)) if m else SPEAK_RATE


def _voice_msg(x):
    pcm = (np.clip(np.asarray(x, np.float32), -1.0, 1.0) * 32767).astype("<i2").tobytes()
    return {"realtimeInput": {"audio": {"data": base64.b64encode(pcm).decode("ascii"),
                                        "mimeType": "audio/pcm;rate=16000"}}}


def _text_msg(text, reply=True):
    """Words for Gemini Live. reply=False: only a note for context (it doesn't answer, it just knows)."""
    return {"clientContent": {"turns": [{"role": "user", "parts": [{"text": text}]}], "turnComplete": reply}}


def _picture_msg(data):
    return {"realtimeInput": {"video": {"data": base64.b64encode(data).decode("ascii"), "mimeType": "image/jpeg"}}}


def _plain(text):
    """A reply without Pluto's mood tags ('[warm] Done!' -> 'Done!')."""
    return " ".join(re.sub(r"\[\s*[A-Za-z]{2,15}\s*\]", " ", str(text or "")).split())


def _close(ws):
    try:
        ws.close()
    except Exception:
        pass


def _scrub(text, key=""):
    """Text for the log with the key taken out (some messages repeat the address, and the key is in it)."""
    text = str(text or "")
    if key:
        text = text.replace(key, "<key>")
    text = re.sub(r"(?i)(key=)[^&\s]+", r"\1<key>", text)
    return re.sub(r"AIza[0-9A-Za-z_\-]{20,}", "<key>", text)


def _why(e, key=""):
    """A short reason for the log, never the key or the address."""
    if e is None:
        return "no reason given"
    if isinstance(e, _Fail):
        return str(e)
    if hasattr(e, "rcvd"):  # the connection closed
        r = e.rcvd
        if r is None:
            return "the connection dropped"
        reason = _scrub(getattr(r, "reason", ""), key)[:160]
        return f"closed {getattr(r, 'code', '?')}" + (f": {reason}" if reason else "")
    status = getattr(getattr(e, "response", None), "status_code", None)
    if status:
        return f"HTTP {status}"
    if isinstance(e, TimeoutError):
        return "timeout"
    if isinstance(e, OSError):
        return "no connection"
    return type(e).__name__  # (never str(e): an address error would print the address, key and all)


def _search_refused(e):
    """Google closed the connection with 1011 'You exceeded your current quota': on a free key that's what asking for
    Google Search in a live talk gets (the same setup without search works)."""
    r = getattr(e, "rcvd", None)
    return getattr(r, "code", None) == 1011 and "quota" in str(getattr(r, "reason", "")).lower()


def _refused(e):
    """Did Google say no (a wrong model or key), rather than not answer?"""
    code = getattr(getattr(e, "rcvd", None), "code", None)
    status = getattr(getattr(e, "response", None), "status_code", None)
    return code == 1008 or status in (400, 401, 403, 404)


def _voiced(chunks, floor=0.004):
    """Held mic audio from just before you started talking: a quiet start is dropped, so Pluto doesn't take silence
    for the start of a sentence. [] if you didn't speak. (0.004: the quietest voice Pluto's ears count.)"""
    for i, c in enumerate(chunks):
        if len(c) and float(np.sqrt(np.mean(np.square(c)))) > floor:
            return chunks[max(0, i - 3):]
    return []


# ---- the live talk ----
class Eyes:
    """A live talk with Gemini Live that can see. Pluto drives it: begin() when a conversation starts, hear() with each
    0.1 s of mic audio, tell() with words Pluto heard, end() when the conversation is over, tick() twice a second.

    key: a callable giving the Gemini key (read again at each connect). on_text(who, text): a finished line, who is
    'you' or 'pluto'. on_said(): Gemini finished a spoken turn. on_heard(text): what Gemini is saying so far. do(request)
    -> str: Pluto does it. on_bye(), on_close(): the end_conversation and close_eyes tools. on_seeing(text): the
    on-screen sign ('' hides it). calls(): apps on a call right now. connect, url, camera_cls, list_cameras: stand-ins
    for the tests. No callback is ever called while a lock is held, and none can crash the talk.
    """

    def __init__(self, key, log=print, mouth=None, desktop=None, uia=None, settings=dict, rules=lambda: "", on_text=None,
                 on_said=None, on_heard=None, do=None, on_bye=None, on_close=None, on_seeing=None, calls=lambda: [],
                 connect=None, camera_cls=Camera, list_cameras=cameras, url=None, hand=None, hand_decl=None):
        self.hand, self.hand_decl = hand, hand_decl  # the quick hand (hands.py): one small step on the screen, at once
        self.key, self.log, self.mouth, self.desktop, self.uia = key, log, mouth, desktop, uia
        self.settings, self.rules, self.do, self.calls = settings, rules, do, calls
        self.on_text, self.on_said, self.on_heard = on_text, on_said, on_heard
        self.on_bye, self.on_close, self.on_seeing = on_bye, on_close, on_seeing
        self.connect, self.camera_cls, self.list_cameras = connect, camera_cls, list_cameras
        self.url = url or LIVE_URL
        self.lock = threading.RLock()       # everything below
        self.sign_lock = threading.Lock()   # the sign: never shown again once the talk is over
        self.state = "idle"                 # idle, connecting, live or failed
        self.gen = 0                        # which talk: threads of a talk that has ended see it change and stop
        self.conn = 0                       # which connection (a talk moves to a new one about every 10 minutes)
        self.ws = self.outbox = None
        self.ws_lock = None                 # one message at a time on that connection (its own: a stuck old one can't hold up a new one)
        self.voicing = None                 # the turn of Gemini's voice that is with the mouth now
        self.ticked_at, self.drops = None, []  # Pluto's last tick() in this talk; when connections were lost lately
        self.held = collections.deque()     # your voice while connecting
        self.texts, self.notes, self.announces, self.texts_wait = [], [], [], False
        self.handle = None                  # lets the next connection carry on the same talk
        self.failed_at, self.refused, self.back = 0.0, None, None
        self.turn, self.in_turn, self.mute = None, False, False
        self.bye_ending = self.bye_done = False
        self.last_pluto_at = 0.0
        self.you_said = self.it_said = ""   # this turn's words, as Gemini heard and said them
        self.last_you = (0.0, "")           # your last finished line, and when (see your_words)
        self.line_used = False              # this turn's words (or that last line) already went with a request
        self.called = False                 # Gemini used one of its tools in this turn (see CLAIM)
        self.tools, self.cancelled, self.move_at = 0, set(), None
        self.hidden, self.sign, self.shape = "", "", None
        self.cam, self.cam_ticket, self.cam_busy, self.last_talk = None, 0, False, 0.0
        self.cams, self.cams_at, self.cams_busy = [], 0.0, False
        self.secret_ready, self.warmed_at = threading.Event(), 0.0
        self.secret_ready.set()
        self.logged = set()
        self.no_search = False  # Google refused Google Search in live talks with this key (it says "quota"): talk without it

    # ---- what Pluto asks ----
    def on(self):
        """Are the eyes on? (They are, unless you turned them off.)"""
        return self._settings().get("eyes", True) is not False

    def why_not(self):
        """'' when a live talk can start now; else why not, in a few words Pluto can say."""
        if not self.on():
            return "my eyes are closed"
        key = self._key()
        if not key:
            return "there's no Gemini key"
        if self.refused is None:
            wait = RETRY_AFTER
        else:  # Google said no to this key and model: wait longer, unless you've changed one of them
            wait = REFUSED_WAIT if self.refused == hash((key, self._model())) else 0
        if time.time() - self.failed_at < wait:
            return "Gemini Live didn't answer just now"
        if self._calls():
            return "a call is on"
        if av is None:
            return "PyAV is missing"
        if self.connect is None and _ws_connect is None:
            return "websockets is missing"
        if getattr(self.mouth, "sd", None) is None:
            return "there's no sound device"
        return ""

    def talking(self):
        """Is a live talk starting or on?"""
        return self.state in TALKING

    def hearing(self):
        """Should the mic's audio come here? (While a live talk is starting or on.)"""
        return self.state in TALKING

    def begin(self, text=None):
        """Start a live talk. text: what you just said (Gemini answers it once it can see). If a talk is already on,
        the words go to it. Returns True if a talk is on or starting, False if it can't start (see why_not)."""
        text = (text or "").strip()
        started = False
        if not self.talking():
            if self.why_not():
                return False
            with self.lock:
                if self.state not in TALKING:
                    self.gen += 1
                    gen, started = self.gen, True
                    self.state, self.handle, self.back = "connecting", None, None
                    self.held.clear()
                    self.texts, self.notes, self.announces, self.texts_wait = ([text] if text else []), [], [], False
                    self.bye_ending = self.bye_done = False
                    self.last_pluto_at = 0.0
                    self.hidden, self.logged, self.last_talk = "", set(), time.time()
                    self.ticked_at, self.drops = None, []
        if started:
            self._ready_password_check()  # (first: the first picture must not beat it)
            self._camera_for_talk()
            threading.Thread(target=self._start, args=(gen,), daemon=True, name="eyes-connect").start()
        elif text:
            self.tell(text)
        return True

    def hear(self, chunk):
        """0.1 s of your voice (float32, 16 kHz). Live: sent at once. Connecting: kept (the last HOLD_S seconds) and
        sent the moment Gemini Live is ready. Otherwise dropped."""
        if chunk is None:
            return
        with self.lock:
            if self.state == "connecting":
                self.held.append(np.array(chunk, np.float32))
                n = sum(len(c) for c in self.held)
                while len(self.held) > 1 and n - len(self.held[0]) >= HOLD_S * RATE:
                    n -= len(self.held.popleft())
                return
            if self.state != "live":
                return
        self._send(_voice_msg(chunk))

    def tell(self, text):
        """Words you said (heard by Pluto) or typed: Gemini answers them. Kept while connecting; if the start failed
        meanwhile, they go back to Pluto with take_back()."""
        text = (text or "").strip()
        if not text:
            return
        with self.lock:
            if self.state == "connecting" or (self.state == "live" and self.texts_wait):
                self.texts.append(text)
                return
            if self.state == "failed" and self.back is not None:
                self.back[1].append(text)
                return
            if self.state != "live":
                return
        self._say(text)

    def announce(self, text):
        """Deliver a finished Pluto update through Gemini Live's own voice so only one voice speaks.
        Returns True if the live talk will speak it, False if idle/closed."""
        text = (text or "").strip()
        if not text:
            return False
        msg = f"(Pluto finished its task and reports: {text}. Tell the user this once briefly and clearly. Do not call pluto_do again for it.)"
        with self.lock:
            if self.state not in TALKING or self.bye_ending or self.bye_done:
                return False
            if self.state == "connecting" or self.texts_wait or self.in_turn or self.tools:
                self.announces = (self.announces + [msg])[-5:]
                return True
        return self._send(_text_msg(msg, reply=True))

    def note(self, text):
        """A note for Gemini's context (it doesn't answer it). Held while Gemini is talking: a message then would cut
        it off mid-sentence."""
        text = (text or "").strip()
        if not text:
            return
        with self.lock:
            if self.state != "live":
                return
            if self.in_turn:
                self.notes = (self.notes + [text])[-5:]
                return
        self._send(_text_msg(text, reply=False))

    def your_words(self, wait=1.2, recent=12.0):
        """What you just said, word for word as it was written down (Gemini's request to Pluto is its own version of it, and
        a name in that can be wrong). '' if it isn't known. The written words can come a moment after the request, so it
        waits a little for them; a finished line counts once, so an older one is never taken for what you said now."""
        until = time.monotonic() + wait
        while True:
            with self.lock:
                now = " ".join(self.you_said.split())
                if now:
                    self.line_used = True
                    return now
                if time.monotonic() >= until:
                    at, last = self.last_you
                    fresh, self.line_used = not self.line_used and time.time() - at < recent, True
                    return last if fresh else ""
            time.sleep(0.05)

    def cut(self):
        """You talked over Gemini (or pressed the talk key): its voice stops now, and the rest of what it was saying
        isn't played, even a turn still waiting for the mouth."""
        with self.lock:
            q, self.turn = self.turn, None
            vq = self.voicing
            if self.in_turn:
                self.mute = True  # until Gemini notices too (or finishes that turn)
        for x in (q, vq):
            if x is not None and not x.cut:
                _drop(x)
        self._stop_mouth()

    def end(self, hush=False):
        """The talk is over: tell Gemini your voice has ended, close the connection, stop the pictures, hide the sign.
        The camera stays open a while (LINGER), so the next talk can see at once. hush: Gemini's voice stops now too (a
        call started), instead of finishing what it had already said."""
        with self.lock:
            st = self.state
            vq = self.voicing if hush else None
            idle = st == "idle" and not self.sign
            if not idle:
                self.gen += 1
                self.state = "idle"
                ws, wlock = self.ws, self.ws_lock
                self.ws, self.ws_lock, self.outbox = None, None, None
                q, self.turn = self.turn, None
                self.held.clear()
                self.texts, self.notes, self.announces, self.texts_wait = [], [], [], False
                self.in_turn = self.mute = False
                self.bye_ending = self.bye_done = False
                self.move_at = None
                you, it = self._take_lines()
                if st in TALKING:
                    self.last_talk = time.time()
        if vq is not None:  # (hush: even the end of a talk that's already over stops)
            if not vq.cut:
                _drop(vq)
            self._stop_mouth()
        if idle:
            return
        if q is not None and not q.cut:
            _drop(q) if hush else q.put(None)
        if ws is not None:
            threading.Thread(target=self._goodbye, args=(ws, wlock), daemon=True, name="eyes-close").start()
        self._lines(you, it)
        self._set_sign("")
        if st in TALKING:
            self.log("eyes: live talk ended")

    def take_back(self):
        """After a talk failed to start (or was lost): (mic chunks, texts) for Pluto to handle itself, once; else None."""
        with self.lock:
            back, self.back = self.back, None
        if back is None or time.time() - back[2] > TAKE_BACK_S:
            return None
        return back[0], back[1]

    def tick(self):
        """Twice a second: close the camera when it isn't needed (a while after the last talk), and at once when a
        call starts or the eyes are turned off. (Also how the talk knows Pluto is still listening: see STALL_S.)"""
        with self.lock:
            self.ticked_at = time.monotonic()
            cam, talking, since = self.cam, self.state in TALKING, time.time() - self.last_talk
        if cam is None:
            return
        why = ""
        if not self.on():
            why = "eyes closed"
        elif self._see() == "screen":
            why = "not needed"
        elif not talking and since > LINGER:
            why = "no talk for a while"
        elif self._calls():
            why = "a call is on"
        elif not getattr(cam, "alive", True):
            why = "it stopped"
        if why:
            self._close_camera(why)

    def close(self):
        """The eyes were turned off: end the talk and close the camera now."""
        self.end()
        self._close_camera("eyes closed")

    def status(self):
        """For Pluto Control. Never waits: the camera list is refreshed in the background, at most once a minute."""
        with self.lock:
            st, cam, names = self.state, self.cam, list(self.cams)
            refresh = not self.cams_busy and (not self.cams_at or time.time() - self.cams_at > CAMERAS_EVERY)
            if refresh:
                self.cams_busy = True
            hidden = self.hidden if st in TALKING else ""
        if refresh:
            threading.Thread(target=self._refresh_cameras, daemon=True, name="eyes-cameras").start()
        is_open = cam is not None and bool(getattr(cam, "alive", True))
        prefer = str(self._settings().get("eyes_camera") or "")
        return {"on": self.on(), "talking": st in TALKING, "live": st == "live",
                "camera": getattr(cam, "name", "") if is_open else pick_camera(names, prefer),
                "camera_open": is_open, "cameras": names, "see": self._see(), "hidden": hidden,
                "why_not": self.why_not()}

    # ---- connecting ----
    def _start(self, gen):
        try:
            ws = self._open()
        except Exception as e:
            self._failed(gen, e)
            return
        self._go_live(gen, ws, first=True)

    def _open(self):
        """Connect, send the setup, and wait until Gemini Live says it's ready. Returns the connection. If Google closes
        it at once over Google Search (on a free key it says "quota" for gemini-4-live with search, 15 Dec), the talk
        goes on without search: Gemini then asks Pluto to look things up."""
        try:
            return self._open_once()
        except Exception as e:
            if self.no_search or not _search_refused(e):
                raise
            self.no_search = True
            self.log("eyes: Google won't allow Google Search in live talks with this key, so talks go on without it")
            return self._open_once()

    def _open_once(self):
        key = self._key()
        if not key:
            raise _Fail("no key")
        url = self.url + ("&" if "?" in self.url else "?") + "key=" + urllib.parse.quote(key, safe="")
        until = time.monotonic() + CONNECT_WAIT
        ws = self._dial(url)
        try:
            ws.send(json.dumps(self._setup()))
            while True:  # nothing else is sent before Gemini Live says it's ready
                left = until - time.monotonic()
                if left <= 0:
                    raise TimeoutError("Gemini Live didn't say it was ready")
                m = _parse(ws.recv(timeout=left))
                if m and "setupComplete" in m:
                    return ws
                if m:
                    self._resumption(m)
        except BaseException:
            _close(ws)
            raise

    def _dial(self, url):
        opts = {"open_timeout": CONNECT_WAIT, "max_size": 16 * 1024 * 1024, "logger": _QUIET}
        if self.connect is None:
            return _ws_connect(url, **opts)
        try:
            return self.connect(url, **opts)
        except TypeError:  # a stand-in that takes only the address
            return self.connect(url)

    def _setup(self):
        s = self._settings()
        vname = s.get("eyes_voice")
        if not vname and s.get("voice"):
            try:
                import voice as voice_mod
                vname = voice_mod.live_voice_for(s.get("voice"))
            except Exception:
                vname = ""
        voice = str(vname or VOICE)
        try:
            rules = self.rules() or ""
        except Exception:
            rules = ""
        with self.lock:
            handle = self.handle
        return {"setup": {
            "model": self._model(),
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
                                 "mediaResolution": "MEDIA_RESOLUTION_MEDIUM"},
            "systemInstruction": {"parts": [{"text": rules or instructions("Pluto", "")}]},
            "tools": self._tools(),
            "sessionResumption": {"handle": handle} if handle else {},
            "contextWindowCompression": {"slidingWindow": {}},
            "inputAudioTranscription": {},
            "outputAudioTranscription": {}}}

    def _tools(self):
        tools = TOOLS[:1] if self.no_search else TOOLS
        if self.hand is None or not self.hand_decl:
            return tools
        return [{"functionDeclarations": tools[0]["functionDeclarations"] + [self.hand_decl]}, *tools[1:]]

    def _go_live(self, gen, ws, first):
        """Connected and ready: what was held goes first, then sending, receiving and (once a talk) looking start."""
        texts = []
        with self.lock:
            fresh = gen == self.gen and self.state == "connecting"
            if fresh:
                self.conn += 1
                n, box, wlock = self.conn, queue.Queue(maxsize=OUTBOX), threading.Lock()
                self.ws, self.ws_lock, self.outbox, self.state = ws, wlock, box, "live"
                self.in_turn = self.mute = False
                if first:
                    self.bye_ending = self.bye_done = False
                self.tools, self.move_at = 0, None
                for x in self.held:
                    box.put_nowait(json.dumps(_voice_msg(x)))
                self.held.clear()
                if first:
                    self.texts_wait = True  # your words go after the first picture, so Gemini sees what you asked about
                else:
                    texts, self.texts = self.texts, []
        if not fresh:  # the talk ended while connecting
            threading.Thread(target=_close, args=(ws,), daemon=True).start()
            return
        threading.Thread(target=self._sender, args=(ws, box, wlock), daemon=True, name="eyes-send").start()
        threading.Thread(target=self._receiver, args=(ws, n), daemon=True, name="eyes-receive").start()
        self.log("eyes: live talk started" if first else "eyes: back on Gemini Live")
        if first:
            threading.Thread(target=self._pictures, args=(gen,), daemon=True, name="eyes-pictures").start()
        for t in texts:
            self._say(t)

    def _failed(self, gen, err, lost=False):
        """Gemini Live couldn't be reached (or reached again): Pluto takes back your words and carries on itself."""
        key = self._key()
        why = _why(err, key)
        refused = hash((key, self._model())) if _refused(err) else None
        with self.lock:
            if gen != self.gen or self.state not in TALKING:
                return
            self.state, self.refused = "failed", refused
            self.failed_at = self.last_talk = time.time()
            self.back = (_voiced(list(self.held)), list(self.texts), time.time())
            self.held.clear()
            self.texts, self.notes, self.announces, self.texts_wait = [], [], [], False
            ws, self.ws, self.ws_lock, self.outbox = self.ws, None, None, None
            q, self.turn = self.turn, None
            you, it = self._take_lines()
        if q is not None:
            q.put(None)
        if ws is not None:
            threading.Thread(target=_close, args=(ws,), daemon=True).start()
        self._lines(you, it)
        self.log(f"eyes: lost Gemini Live and couldn't get it back ({why})" if lost else
                 f"eyes: couldn't reach Gemini Live ({why})")
        self._set_sign("")

    def _lost(self, n, planned=False, err=None):
        """The connection ended (or Google asked to move): hold your voice and reconnect, carrying on the same talk."""
        with self.lock:
            if self.conn != n or self.state != "live":
                return
            self.state = "connecting"
            ws, self.ws, self.ws_lock, self.outbox = self.ws, None, None, None
            q, self.turn = self.turn, None
            self.in_turn = self.mute = False
            self.move_at, self.tools = None, 0
            you, it = self._take_lines()
            gen = self.gen
            if not planned:
                now = time.monotonic()
                self.drops = [x for x in self.drops if now - x < 60] + [now]
            many = not planned and len(self.drops) > DROPS_MAX
        if q is not None:
            q.put(None)  # what already came still plays
        self._lines(you, it)
        threading.Thread(target=_close, args=(ws,), daemon=True).start()  # (a send stuck on it fails now)
        if not planned and _refused(err):
            self._failed(gen, err, lost=True)
            return
        if many:  # each new connection is closed at once (Google's quota, say): knocking all through the talk won't help
            self._failed(gen, _Fail("it kept dropping"), lost=True)
            return
        self.log("eyes: moving to a new Gemini Live connection" if planned else
                 f"eyes: lost Gemini Live ({_why(err, self._key())})")
        threading.Thread(target=self._reconnect, args=(gen,), daemon=True, name="eyes-reconnect").start()

    def _reconnect(self, gen):
        err = None
        for attempt in range(2):
            with self.lock:
                if gen != self.gen or self.state != "connecting":
                    return
            if attempt:
                time.sleep(1.0)
            try:
                ws = self._open()
            except Exception as e:
                err = e
                if _refused(e):
                    break
                continue
            self._go_live(gen, ws, first=False)
            return
        self._failed(gen, err, lost=True)

    # ---- sending and receiving ----
    def _send(self, msg):
        """Queue a message for Gemini Live. False if there's no live connection (then it's dropped)."""
        with self.lock:
            box = self.outbox if self.state == "live" else None
        if box is None:
            return False
        try:
            box.put_nowait(json.dumps(msg))
            return True
        except queue.Full:
            self._once("slow", "eyes: the connection is slow, so some sound or pictures were dropped")
            return False

    def _say(self, text):
        # Through the live stream, beside the pictures: sent as a separate turn, Gemini answered without looking at them
        # (15 Dec, real test: a red square on screen, and "what colour is the big square?" got "It's light blue.")
        if self._send({"realtimeInput": {"text": text}}):
            with self.lock:
                self.last_you, self.line_used = (time.time(), text), False
            self._call(self.on_text, "you", text)

    def _sender(self, ws, box, lock):
        """Sends queued messages in order, so Pluto's mic loop never waits on a slow connection. lock: this
        connection's own, shared only with its goodbye."""
        while True:
            with self.lock:
                if self.outbox is not box:
                    return
            try:
                data = box.get(timeout=0.5)
            except queue.Empty:
                continue
            with lock:
                with self.lock:
                    if self.outbox is not box:
                        return  # the talk ended or moved on: nothing more on this connection (end's goodbye is last)
                try:
                    ws.send(data)
                except Exception:
                    pass  # closed: the receiver notices and reconnects

    def _goodbye(self, ws, lock):
        with lock:
            try:
                ws.send(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))
            except Exception:
                pass
        _close(ws)

    def _current(self, n):
        with self.lock:
            return self.conn == n and self.state == "live"

    def _receiver(self, ws, n):
        """Reads Gemini Live's messages until the connection ends; then reconnects if the talk is still on."""
        err = None
        try:
            while self._current(n):
                try:
                    raw = ws.recv(timeout=0.5)
                except TimeoutError:
                    raw = None
                m = _parse(raw) if raw is not None else None
                if m:
                    try:
                        self._handle(m, n)
                    except Exception as e:
                        self._once("handle", f"eyes: couldn't follow a message from Gemini Live ({type(e).__name__})")
                if self._move_due(n):
                    self._lost(n, planned=True)
                    return
        except Exception as e:
            err = e
        if self._current(n):
            self._lost(n, err=err)

    def _handle(self, m, n):
        sc = m.get("serverContent")
        if isinstance(sc, dict):
            self._content(sc)
        tc = m.get("toolCall")
        if isinstance(tc, dict):
            with self.lock:  # Gemini waits for the answers: what it said so far plays out, and the mouth is free meanwhile
                q, self.turn = self.turn, None  # (so Pluto can speak or ask, and its words after the answer start afresh)
            if q is not None:
                q.put(None)
            for call in tc.get("functionCalls") or []:
                if isinstance(call, dict):
                    with self.lock:
                        self.tools += 1
                        self.in_turn = self.called = True
                    threading.Thread(target=self._tool, args=(call, n), daemon=True, name="eyes-tool").start()
        cc = m.get("toolCallCancellation")
        if isinstance(cc, dict):
            with self.lock:
                self.cancelled.update(i for i in cc.get("ids") or [] if isinstance(i, str))
        self._resumption(m)
        if "goAway" in m:  # this connection ends soon: move between turns (or when time's nearly up)
            left = _seconds((m.get("goAway") or {}).get("timeLeft"), 10.0)
            with self.lock:
                if self.conn == n and self.move_at is None:
                    self.move_at = time.monotonic() + max(0.0, left - 2.0)

    def _resumption(self, m):
        u = m.get("sessionResumptionUpdate")
        if isinstance(u, dict) and u.get("resumable") and u.get("newHandle"):
            with self.lock:
                self.handle = str(u["newHandle"])

    def _move_due(self, n):
        with self.lock:
            if self.move_at is None or self.conn != n or self.state != "live":
                return False
            return time.monotonic() >= self.move_at or (not self.in_turn and not self.tools)

    def _content(self, sc):
        if sc.get("interrupted"):  # you talked over Gemini and it noticed: its voice stops now
            with self.lock:
                q, self.turn = self.turn, None
                vq = self.voicing
                self.in_turn = self.mute = False
                you, it = self._take_lines()
            for x in (q, vq):
                if x is not None and not x.cut:
                    _drop(x)
            if vq is not None:  # (only Gemini's voice: never Pluto's own, while a turn of Gemini's waits for the mouth)
                self._stop_mouth()
            self._lines(you, it)
        parts = (sc.get("modelTurn") or {}).get("parts") or []
        heard = (sc.get("inputTranscription") or {}).get("text") or ""
        said = (sc.get("outputTranscription") or {}).get("text") or ""
        with self.lock:  # (in a turn before its first sound plays: a cut() from then on mutes the rest of it)
            muted = self.bye_done
            if (parts or said) and not muted:
                self.in_turn = True
            self.you_said += heard
            if not muted:
                self.it_said += said
            so_far = self.it_said
        if not muted:
            for p in parts:
                d = p.get("inlineData") if isinstance(p, dict) else None
                if isinstance(d, dict) and d.get("data") and str(d.get("mimeType") or "audio/pcm").startswith("audio/"):
                    self._sound(d["data"], d.get("mimeType") or "")
            if said:
                self._call(self.on_heard, " ".join(so_far.split()))
        if sc.get("turnComplete"):
            self._turn_done()

    def _sound(self, data, mime):
        """A piece of Gemini's voice: into this turn's queue; the turn's first piece starts the mouth."""
        raw = base64.b64decode(data)
        x = np.frombuffer(raw[:len(raw) // 2 * 2], "<i2").astype(np.float32) / 32768
        rate = _rate(mime)
        if rate != SPEAK_RATE and len(x) > 1:  # (Gemini Live speaks at 24 kHz; anything else is brought to it)
            x = np.interp(np.arange(0, len(x) - 1, rate / SPEAK_RATE), np.arange(len(x)), x).astype(np.float32)
        with self.lock:
            if self.mute or self.bye_done or self.mouth is None or not len(x):
                return
            q, new = self.turn, self.turn is None
            if new:
                q = self.turn = _Turn()
            text = self.it_said
        q.put(x)
        if new:
            threading.Thread(target=self._play, args=(q, " ".join(text.split())), daemon=True, name="eyes-voice").start()

    def _play(self, q, text):
        while not q.cut:  # (a turn cut while it waited for the mouth never starts)
            with self.lock:
                self.voicing = q
            try:
                ok = self.mouth.play_live(q, text)
            except Exception as e:
                self._once("play", f"eyes: couldn't play Gemini Live's voice ({type(e).__name__})")
                ok = False
            with self.lock:  # the mouth gives up after 10 quiet seconds (a long pluto_do): more may have come since
                if self.voicing is q:
                    self.voicing = None
                again = ok and not q.cut and self.turn is q and not q.done and not q.empty()
                if not ok and not q.done and self.in_turn and self.turn in (q, None):
                    self.mute = True  # stopped (the talk key, say): the rest of this turn isn't played either
                if not again and self.turn is q:
                    self.turn = None
            if not again:
                break
        if q.done:  # Gemini finished that turn, and it has been played
            self._call(self.on_said)

    def _turn_done(self):
        """Gemini finished its turn: the lines go to Pluto's conversation, and notes held back meanwhile go out."""
        with self.lock:
            q, self.turn = self.turn, None
            if q is not None:
                q.done = True
            if self.bye_ending:
                self.bye_done = True
            self.in_turn = False
            self.mute = self.bye_done
            you, it = self._take_lines()
            if it:
                self.last_pluto_at = time.monotonic()
            notes, self.notes = self.notes, []
            can_announce = not self.tools and not self.bye_ending and not self.bye_done
            announces = self.announces if can_announce else []
            if can_announce:
                self.announces = []
            called, self.called = self.called, False
        if you and not called and CLAIM.search(it):  # (a turn without words of yours, like the answer to this, never counts)
            self.log("eyes: Gemini said it had asked Pluto, but it hadn't: told to do it")
            self._send({"realtimeInput": {"text": NOT_ASKED}})
        if q is not None:
            q.put(None)
        self._lines(you, it)
        if q is None and it:  # nothing left to play: the turn is over now (else _play says so when the voice ends). A turn
            self._call(self.on_said)  # Gemini stayed silent in (talk that wasn't for it) isn't Gemini speaking
        for t in notes:
            self._send(_text_msg(t, reply=False))
        for t in announces:
            self._send(_text_msg(t, reply=True))

    def _take_lines(self):
        you, it = " ".join(self.you_said.split()), " ".join(self.it_said.split())
        self.you_said = self.it_said = ""
        if you:  # (if a request already went with these words, they don't go with a later one)
            self.last_you = (time.time(), "" if self.line_used else you)
            self.line_used = False
        return you, it

    def _lines(self, you, it):
        if you:
            self._call(self.on_text, "you", you)
        if it:
            self._call(self.on_text, "pluto", it)

    def _tool(self, call, n):
        """One of Gemini's tool calls, on its own thread; answered with the same id."""
        cid, name = call.get("id"), str(call.get("name") or "")
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        after, cancelled = None, False
        try:
            if name == "pluto_do":
                result = self._ask_pluto(str(args.get("request") or "").strip())
            elif name == "hand" and self.hand is not None:
                try:
                    result = _plain(self.hand(**{k: args[k] for k in ("action", "target", "which", "text", "enter") if k in args}))
                except Exception as e:
                    self.log(f"eyes: the quick hand failed ({type(e).__name__})")
                    result = "Not done: something went wrong."
            elif name == "end_conversation":
                with self.lock:
                    already = bool(self.it_said.strip() or self.turn is not None or (time.monotonic() - self.last_pluto_at < 2.0))
                    self.bye_ending = True
                    if already:  # already spoke a goodbye: mute any duplicate follow-up turn after "ok"
                        self.bye_done = self.mute = True
                result, after = "ok", self.on_bye
            elif name == "close_eyes":
                result, after = "ok", self.on_close
            else:
                result = "unknown tool"
            with self.lock:
                cancelled = cid in self.cancelled
                self.cancelled.discard(cid)
                same = self.conn == n
            if not cancelled and same:  # (an answer on a newer connection would answer nothing)
                answer = {"name": name, "response": {"result": result}}
                if cid is not None:
                    answer = {"id": cid, **answer}
                self._send({"toolResponse": {"functionResponses": [answer]}})
        finally:
            pending_announces = []
            with self.lock:
                if self.conn == n:
                    self.tools = max(0, self.tools - 1)
                    if self.tools == 0 and not self.in_turn and not self.texts_wait and not self.bye_ending and not self.bye_done:
                        pending_announces, self.announces = self.announces, []
            for t in pending_announces:
                self._send(_text_msg(t, reply=True))
        if after is not None and not cancelled:
            self._call(after)

    def _ask_pluto(self, request):
        """Have Pluto do it (its own checks apply). Waits at most DO_WAIT seconds for the answer."""
        if not request:
            return "Pluto didn't get a request."
        if self.do is None:
            return "Pluto can't do that right now."
        box = {}

        def run():
            try:
                box["reply"] = self.do(request)
            except Exception as e:
                box["error"] = type(e).__name__
        t = threading.Thread(target=run, daemon=True, name="eyes-pluto-do")
        t.start()
        t.join(DO_WAIT)
        if t.is_alive():
            return STILL_WORKING
        if "error" in box:
            self.log(f"eyes: Pluto couldn't do a request ({box['error']})")
            return "Something went wrong, so Pluto couldn't do that."
        return _plain(box.get("reply")) or "Done."

    # ---- looking ----
    def _pictures(self, gen):
        """While the talk is live: one picture a second. Words from the start of the talk go after the first one."""
        first, last, words_at = True, 0.0, None
        while True:
            with self.lock:
                if gen != self.gen or self.state not in TALKING:
                    return
                live = self.state == "live"
                stalled = self.ticked_at is not None and time.monotonic() - self.ticked_at > STALL_S
            if stalled:  # Pluto's listening stopped checking in (the mic died, say): no talk goes on without it
                self.log("eyes: Pluto stopped checking in, so the live talk ended")
                self.end()
                return
            if live and time.monotonic() - last >= 1.0:
                last = time.monotonic()
                if not self.on():  # turned off mid-talk: stop looking now
                    self.close()
                    return
                if self._calls():  # a call started: nothing more is seen or heard, and Gemini's voice stops
                    self.end(hush=True)
                    return
                try:
                    self._picture(gen, first)
                except Exception as e:
                    self._once("picture", f"eyes: couldn't send a picture ({type(e).__name__})")
                if first:
                    first, words_at = False, time.monotonic() + FIRST_LOOK
            if words_at is not None and time.monotonic() >= words_at:
                words_at = None
                self._flush_texts(gen)
            time.sleep(0.1)

    def _flush_texts(self, gen):
        with self.lock:
            if gen != self.gen:
                return
            self.texts_wait = False
            if self.state != "live":
                return  # (reconnecting: they go when it's back)
            texts, self.texts = self.texts, []
            announces = self.announces if (not self.in_turn and not self.tools and not self.bye_ending and not self.bye_done) else []
            if announces:
                self.announces = []
        for t in texts:
            self._say(t)
        for t in announces:
            self._send(_text_msg(t, reply=True))

    def _picture(self, gen, first):
        see = self._see()
        screen_on, cam_on = see in ("both", "screen"), see in ("both", "camera")
        locked = _locked(self.desktop)  # (on its own, so the camera is never sent from the lock screen, whatever else)
        if locked:
            reason = "the lock screen" if screen_on else ""
        elif screen_on:  # (the very first picture waits for the password-box check to be ready)
            reason = hidden_reason(self.desktop, self.uia) if self._password_check_ready(3.0 if first else 0) else UNSURE
        else:
            reason = ""
        if first and cam_on and not locked:  # a camera still opening: your first question may be about it
            until = time.monotonic() + 2.0
            while time.monotonic() < until:
                c = self.cam
                if not self.cam_busy and (c is None or c.latest() is not None):
                    break
                time.sleep(0.1)
        screen = cam = None
        if screen_on and not reason:
            try:
                shot = self.desktop.capture(SCREEN_W)[0]
                reason = recheck(self.desktop)  # (again once it's taken: a window that came up meanwhile isn't sent)
                locked = locked or reason == "the lock screen"
                if not reason:
                    screen = decode_png(base64.b64decode(shot))
                    self.shape = screen.shape[:2]
            except Exception as e:
                self._once("screen", f"eyes: couldn't take a picture of the screen ({type(e).__name__})")
        if screen_on and reason:
            h, w = self.shape or (576, 1024)
            screen = np.full((h, w, 3), 40, np.uint8)  # a dark grey panel where the screen would be
        c = self.cam
        if cam_on and not locked and c is not None:
            try:
                cam = c.latest()
            except Exception:
                cam = None
        if screen_on and reason != self.hidden:
            if reason:
                self.log(f"eyes: screen hidden ({reason})")
                self.note(f"(Pluto hid the screen: {reason} is in front. Don't guess what's on it.)")
            else:
                self.log("eyes: screen visible again")
                self.note("(The screen is visible again.)")
        self.hidden = reason
        shows_screen, shows_cam = screen is not None and not reason, cam is not None
        if shows_screen:
            sign = "Pluto can see your screen and camera" if shows_cam else "Pluto can see your screen"
        elif shows_cam:
            sign = "Pluto can see your camera · screen hidden" if screen_on and reason else "Pluto can see your camera"
        else:
            sign = "Screen hidden" if screen_on and reason else ""
        self._set_sign(sign, gen)
        pic = picture(screen, cam)
        if pic is not None:
            self._send(_picture_msg(jpeg(pic)))

    def _set_sign(self, text, gen=None):
        """The on-screen sign says what Pluto can see ('' hides it); only when it changes."""
        with self.sign_lock:
            if gen is not None:
                with self.lock:
                    if gen != self.gen or self.state != "live":
                        return
            if text != self.sign:
                self.sign = text
                self._call(self.on_seeing, text)

    def _ready_password_check(self):
        """Windows can tell the cursor is in a password box only once Pluto's UI Automation helper runs (uia.py starts
        it on its first look at a window). Start it now, the way dictation does, so even the first picture is checked."""
        reader = getattr(self.uia, "READER", None)
        if self._see() == "camera" or not self._helper_gone():
            self.secret_ready.set()
            return
        self.secret_ready.clear()
        self.warmed_at = time.time()

        def start():
            try:
                reader.read(0)  # (no window: the helper starts, answers "no such window", and stays running)
            except Exception:
                pass
            finally:
                self.secret_ready.set()
        threading.Thread(target=start, daemon=True, name="eyes-password-check").start()

    def _helper_gone(self):
        """Has Windows' password-box helper stopped (or not started)? uia.py stops it when it's slow to answer, and then
        it can't tell a password box until it runs again. (A Mac asks macOS each time: nothing to start.)"""
        proc = getattr(getattr(self.uia, "READER", None), "proc", False)
        if proc is False:
            return False
        try:
            return proc is None or proc.poll() is not None
        except Exception:
            return True

    def _password_check_ready(self, wait):
        """Can the password-box check be trusted for this picture? If the helper stopped, it's started again (at most
        every 30 s) and the screen stays hidden until it runs."""
        if self.secret_ready.is_set() and self._helper_gone() and time.time() - self.warmed_at > 30:
            self._ready_password_check()
        return self.secret_ready.wait(wait) and not self._helper_gone()

    # ---- the camera ----
    def _camera_for_talk(self):
        """Open the camera for this talk, in the background (opening one takes a second or two)."""
        if self._see() == "screen":
            return
        with self.lock:
            if self.cam_busy:
                return
            self.cam_busy, ticket = True, self.cam_ticket
        threading.Thread(target=self._open_camera, args=(ticket,), daemon=True, name="eyes-camera").start()

    def _open_camera(self, ticket):
        try:
            if not self.on() or self._calls():
                return
            name = pick_camera(self._camera_names(), str(self._settings().get("eyes_camera") or ""))
            with self.lock:
                cur = self.cam
            alive = cur is not None and bool(getattr(cur, "alive", True))
            if alive and getattr(cur, "name", None) == name:
                return  # already open (it stays open a while after a talk)
            if cur is not None:
                self._close_camera("another camera was picked" if alive else "it had stopped", bump=False)
            if not name:
                self._once("no camera", "eyes: no camera found")
                return
            cam = self.camera_cls(name, log=self.log).start()
            with self.lock:
                keep = ticket == self.cam_ticket and self.cam is None
                if keep:
                    self.cam = cam
            if not keep:  # the eyes were closed (or a call started) while it was opening
                cam.stop()
                return
            self.log(f"eyes: camera on ({name})")
        except Exception as e:
            self._once("camera", f"eyes: couldn't open the camera ({type(e).__name__})")
        finally:
            with self.lock:
                self.cam_busy = False

    def _close_camera(self, why="", bump=True):
        with self.lock:
            cam, self.cam = self.cam, None
            if bump:  # (a camera still opening is closed as soon as it's open)
                self.cam_ticket += 1
        if cam is not None:
            try:
                cam.stop()
            except Exception:
                pass
            self.log("eyes: camera off" + (f" ({why})" if why else ""))

    def _camera_names(self):
        with self.lock:
            if self.cams_at and time.time() - self.cams_at <= CAMERAS_EVERY:
                return list(self.cams)
        try:
            names = list(self.list_cameras() or [])
        except Exception:
            names = []
        with self.lock:
            self.cams, self.cams_at = names, time.time()
        return names

    def _refresh_cameras(self):
        try:
            names = list(self.list_cameras() or [])
        except Exception:
            names = None
        with self.lock:
            if names is not None:
                self.cams = names
            self.cams_at, self.cams_busy = time.time(), False

    # ---- small things ----
    def _settings(self):
        try:
            s = self.settings()
        except Exception:
            return {}
        return s if isinstance(s, dict) else {}

    def _see(self):
        see = self._settings().get("eyes_see", "both")
        return see if see in SEE else "both"

    def _key(self):
        try:
            k = self.key() if callable(self.key) else self.key
        except Exception:
            return ""
        return str(k or "").strip()

    def _model(self):
        m = str(self._settings().get("eyes_model") or "").strip()
        if not m:  # the usual one, unless Google retired or renamed it for this key (then its newest live model)
            import modelpick
            m = modelpick.live(MODEL)
        return m if m.startswith("models/") else "models/" + m

    def _calls(self):
        try:
            return list(self.calls() or [])
        except Exception:
            return []

    def _stop_mouth(self):
        try:
            if self.mouth is not None:
                self.mouth.stop()
        except Exception:
            pass

    def _call(self, fn, *args):
        """One of Pluto's callbacks: a failure there is logged once and never stops the talk."""
        if fn is None:
            return None
        try:
            return fn(*args)
        except Exception as e:
            name = getattr(fn, "__name__", "a callback")
            self._once("callback " + name, f"eyes: {name} failed ({type(e).__name__})")
            return None

    def _once(self, kind, line):
        """Log a line once per talk (a failing picture every second would fill the log)."""
        with self.lock:
            if kind in self.logged:
                return
            self.logged.add(kind)
        self.log(line)
