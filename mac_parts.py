"""The Mac's own ways to see and hear what Pluto needs (loaded only on a Mac):

  items()         the buttons and boxes of the app in front, by name (the Accessibility tree): clicks land exactly
  secret_state()  is the cursor in a password box?
  read(rect)      the text on a part of the screen (Apple's Vision, on this Mac: nothing is sent)
  mic_users()     which other apps are using the microphone (macOS 14 and newer): Pluto goes quiet during a call
  Mic             the microphone, through the Mac's own sound system
  screen_asleep(), idle_seconds(), on_battery(), brightness()

It uses Apple's frameworks through PyObjC (installed by setup on a Mac). Without it, or without your permission in System
Settings > Privacy & Security, each one says "I can't tell" instead of guessing.
"""
import collections
import ctypes
import os
import queue
import re
import subprocess
import tempfile
import time
import unicodedata

import numpy as np

KINDS = {"AXButton": "Button", "AXMenuButton": "Button", "AXDisclosureTriangle": "Button", "AXPopUpButton": "ComboBox", "AXComboBox": "ComboBox",
         "AXCheckBox": "CheckBox", "AXSwitch": "CheckBox", "AXRadioButton": "RadioButton", "AXTextField": "Edit", "AXTextArea": "Edit",
         "AXSearchField": "Edit", "AXLink": "Hyperlink", "AXMenuItem": "MenuItem", "AXMenuBarItem": "MenuItem", "AXRow": "ListItem",
         "AXCell": "ListItem", "AXOutlineRow": "TreeItem", "AXSlider": "Slider", "AXIncrementor": "Spinner", "AXTab": "TabItem"}
LOOK_FOR = 1.4  # seconds at most to walk a window's tree (a web page in an app can have thousands of parts)


def _frameworks():
    """Apple's frameworks, or None when PyObjC isn't there."""
    try:
        import AppKit
        import ApplicationServices
        import Quartz
        return AppKit, ApplicationServices, Quartz
    except ImportError:
        return None


# ---- the app in front, and what's in its window ----
def front_pid():
    """The app in front (asked of the window list: always right, also in a program without a window of its own)."""
    fw = _frameworks()
    if not fw:
        return 0
    Q = fw[2]
    opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
    for w in Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or []:
        if w.get("kCGWindowLayer") == 0 and w.get("kCGWindowOwnerPID") != os.getpid() and float(w.get("kCGWindowAlpha", 1)) > 0:
            return int(w["kCGWindowOwnerPID"])
    return 0


def trusted(ask=False):
    """May Pluto use the Mac for you? (System Settings > Privacy & Security > Accessibility). ask: let macOS show its question."""
    fw = _frameworks()
    if not fw:
        return False
    A = fw[1]
    try:
        return bool(A.AXIsProcessTrustedWithOptions({A.kAXTrustedCheckOptionPrompt: bool(ask)}))
    except Exception:  # noqa: BLE001
        return False


def may_see(ask=False):
    """May Pluto take pictures of the screen? (System Settings > Privacy & Security > Screen Recording)"""
    fw = _frameworks()
    if not fw:
        return False
    try:
        return bool(fw[2].CGRequestScreenCaptureAccess() if ask else fw[2].CGPreflightScreenCaptureAccess())
    except Exception:  # noqa: BLE001
        return False


# ---- windows: listed and worked through Accessibility (quick: a few thousandths of a second, where AppleScript takes a good part of one) ----
def windows():
    """[(app, index, title, minimised, in front)] of the open app windows, the app in front first. None when this can't be asked
    (no PyObjC, or not allowed yet): mac_desktop then asks with AppleScript."""
    if not trusted():
        return None
    A, Q = _frameworks()[1:]
    front, out, apps = front_pid(), [], {}
    for opts in (Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements, Q.kCGWindowListOptionAll):  # (on screen first: their order; then minimised ones)
        for w in Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or []:
            if w.get("kCGWindowLayer") == 0 and w.get("kCGWindowOwnerPID") not in (None, os.getpid(), os.getppid()):
                apps.setdefault(int(w["kCGWindowOwnerPID"]), str(w.get("kCGWindowOwnerName") or ""))
    _pids.clear()
    for pid, app in apps.items():
        if not app or app.startswith("Pluto"):
            continue
        el = A.AXUIElementCreateApplication(pid)
        A.AXUIElementSetMessagingTimeout(el, 0.3)
        for i, w in enumerate(_get(A, el, "AXWindows") or [], 1):
            if _get(A, w, "AXSubrole") not in ("AXStandardWindow", "AXDialog", None):
                continue
            _pids[(app, i)] = w, pid
            out.append((app, i, str(_get(A, w, "AXTitle") or ""), bool(_get(A, w, "AXMinimized")), pid == front))
    out.sort(key=lambda r: not r[4])
    return out


def wake_window(x, y):
    """A Mac swallows the first click on a window that isn't the active one (it only wakes the window up). So before Pluto clicks
    there, its app is made the active one. True if that was needed."""
    if not trusted():
        return False
    A, Q = _frameworks()[1:]
    opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
    for w in Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or []:
        b = w.get("kCGWindowBounds") or {}
        if w.get("kCGWindowLayer") == 0 and w.get("kCGWindowOwnerPID") not in (None, os.getpid()) and float(w.get("kCGWindowAlpha", 1)) > 0 and \
                b.get("X", 0) <= x <= b.get("X", 0) + b.get("Width", 0) and b.get("Y", 0) <= y <= b.get("Y", 0) + b.get("Height", 0):
            app = A.AXUIElementCreateApplication(int(w["kCGWindowOwnerPID"]))
            A.AXUIElementSetMessagingTimeout(app, 0.4)
            if _get(A, app, "AXFrontmost") is not False:
                return False
            A.AXUIElementSetAttributeValue(app, "AXFrontmost", True)
            end = time.time() + 0.8
            while time.time() < end and not _get(A, app, "AXFrontmost"):
                time.sleep(0.03)
            time.sleep(0.1)
            return True
    return False


_pids = {}  # the windows listed last: (app, index) -> (its Accessibility element, its program)


def _window(h):
    """The window behind a handle, if it was listed here."""
    got = _pids.get(tuple(h)) if isinstance(h, (tuple, list)) else None
    return got if got and trusted() else (None, 0)


def window_rect(h):
    """(left, top, right, bottom), or None when it isn't known here."""
    w, _pid = _window(h)
    b = _box(_frameworks()[1], w) if w is not None else None
    return (int(b[0]), int(b[1]), int(b[0] + b[2]), int(b[1] + b[3])) if b else None


def window_op(op, h):
    """minimize, close, maximize, front (also restores it). True when done, None when it has to be asked another way."""
    w, pid = _window(h)
    if w is None:
        return None
    _AppKit, A, Q = _frameworks()
    if op == "minimize":
        return A.AXUIElementSetAttributeValue(w, "AXMinimized", True) == 0 or None
    if op == "close":
        b = _get(A, w, "AXCloseButton")
        return (b is not None and A.AXUIElementPerformAction(b, "AXPress") == 0) or None
    if op == "maximize":
        d = Q.CGDisplayBounds(Q.CGMainDisplayID())
        A.AXUIElementSetAttributeValue(w, "AXPosition", A.AXValueCreate(A.kAXValueCGPointType, Q.CGPointMake(0, 25)))
        return A.AXUIElementSetAttributeValue(w, "AXSize", A.AXValueCreate(A.kAXValueCGSizeType, Q.CGSizeMake(d.size.width, d.size.height - 25))) == 0 or None
    app = A.AXUIElementCreateApplication(pid)
    if _get(A, w, "AXMinimized"):
        A.AXUIElementSetAttributeValue(w, "AXMinimized", False)
    A.AXUIElementPerformAction(w, "AXRaise")
    return A.AXUIElementSetAttributeValue(app, "AXFrontmost", True) == 0 or None


def type_text(text):
    """Type one line exactly as it is, accents, signs and all (AppleScript turns ₹ into "a"). False when it has to be done another way."""
    fw = _frameworks()
    if not fw or not trusted():
        return False
    Q, i = fw[2], 0
    while i < len(text):
        n = 12
        while i + n < len(text) and n > 1 and (unicodedata.combining(text[i + n]) or text[i + n] in "\u200d\ufe0f" or text[i + n - 1] == "\u200d"):
            n -= 1  # (a letter and its accent, or the parts of one emoji, go together)
        part = text[i:i + n]
        for down in (True, False):
            e = Q.CGEventCreateKeyboardEvent(None, 0, down)
            Q.CGEventSetFlags(e, 0)
            Q.CGEventKeyboardSetUnicodeString(e, len(part.encode("utf-16-le")) // 2, part)
            Q.CGEventPost(Q.kCGHIDEventTap, e)
        time.sleep(0.012)
        i += n
    return True


def press(code, shift=False, ctrl=False, option=False, cmd=False):
    """Press a key by its number (the arrows, Return, Esc...), with what's held. False when it has to be done another way."""
    fw = _frameworks()
    if not fw or not trusted():
        return False
    Q = fw[2]
    flags = (Q.kCGEventFlagMaskShift if shift else 0) | (Q.kCGEventFlagMaskControl if ctrl else 0) | \
            (Q.kCGEventFlagMaskAlternate if option else 0) | (Q.kCGEventFlagMaskCommand if cmd else 0)
    for down in (True, False):
        e = Q.CGEventCreateKeyboardEvent(None, code, down)
        Q.CGEventSetFlags(e, flags)
        Q.CGEventPost(Q.kCGHIDEventTap, e)
        time.sleep(0.02)
    return True


def _get(A, el, name):
    try:
        err, val = A.AXUIElementCopyAttributeValue(el, name, None)
        return val if err == 0 else None
    except Exception:  # noqa: BLE001  (an element that's gone, or an odd value)
        return None


def _box(A, el):
    p, s = _get(A, el, "AXPosition"), _get(A, el, "AXSize")
    if p is None or s is None:
        return None
    try:
        ok1, pt = A.AXValueGetValue(p, A.kAXValueCGPointType, None)
        ok2, sz = A.AXValueGetValue(s, A.kAXValueCGSizeType, None)
        return (pt.x, pt.y, sz.width, sz.height) if ok1 and ok2 else None
    except Exception:  # noqa: BLE001
        return None


def _name(A, el, role):
    for attr in ("AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp"):
        v = _get(A, el, attr)
        if isinstance(v, str) and v.strip():
            return v
    if role in ("AXRow", "AXCell", "AXOutlineRow", "AXLink", "AXButton"):  # what it says is in the text inside it
        todo, words = collections.deque(_get(A, el, "AXChildren") or []), []
        for _ in range(14):
            if not todo or len(words) > 2:
                break
            c = todo.popleft()
            v = _get(A, c, "AXValue") or _get(A, c, "AXTitle")
            if isinstance(v, str) and v.strip():
                words.append(v)
            todo.extend(_get(A, c, "AXChildren") or [])
        return " ".join(words)
    if role == "AXTextField":
        t = _get(A, el, "AXTitleUIElement")
        v = _get(A, t, "AXValue") if t is not None else None
        return v if isinstance(v, str) else ""
    return ""


def items(pid=0, limit=60):
    """What you can click or type into in the window in front, top to bottom, left to right: [{'n': 1, 'kind': 'Button',
    'name': 'Send', 'x', 'y', 'w', 'h', 'state': 'on'|'off'|'', 'secret': False}] in screen points (what clicks use)."""
    fw = _frameworks()
    pid = pid or front_pid()
    if not fw or not pid:
        return []
    AppKit, A, _Q = fw
    app = A.AXUIElementCreateApplication(pid)
    A.AXUIElementSetMessagingTimeout(app, 0.6)
    for flag in ("AXManualAccessibility", "AXEnhancedUserInterface"):  # apps that are web pages inside list their parts only when asked to
        try:
            A.AXUIElementSetAttributeValue(app, flag, True)
        except Exception:  # noqa: BLE001
            pass
    win = _get(A, app, "AXFocusedWindow") or _get(A, app, "AXMainWindow") or next(iter(_get(A, app, "AXWindows") or []), None)
    if win is None:
        return []
    frame = _box(A, win) or (0, 0, 1e9, 1e9)
    out, todo, end = [], collections.deque([win]), time.monotonic() + LOOK_FOR
    while todo and time.monotonic() < end and len(out) < limit * 3:
        el = todo.popleft()
        role = _get(A, el, "AXRole")
        sub = _get(A, el, "AXSubrole")
        kind = KINDS.get("AXSwitch" if sub == "AXSwitch" else "AXTab" if sub == "AXTabButton" else "AXSearchField" if sub == "AXSearchField" else role)
        if kind and _get(A, el, "AXEnabled") is not False and sub not in ("AXCloseButton", "AXMinimizeButton", "AXZoomButton", "AXFullScreenButton"):
            b = _box(A, el)
            if b and b[2] > 3 and b[3] > 3:
                cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
                name = " ".join(_name(A, el, role).split())[:60]
                if frame[0] <= cx <= frame[0] + frame[2] and frame[1] <= cy <= frame[1] + frame[3] and (name or kind == "Edit"):
                    v = _get(A, el, "AXValue") if kind in ("CheckBox", "RadioButton") else None
                    out.append({"kind": kind, "name": name or "text box", "x": int(b[0]), "y": int(b[1]), "w": int(b[2]), "h": int(b[3]),
                                "state": "" if v is None else "on" if v in (1, True) else "off", "secret": sub == "AXSecureTextField"})
        kids = _get(A, el, "AXVisibleRows") or _get(A, el, "AXChildren") or []
        todo.extend(list(kids)[:200])
    keep = []
    for c in sorted(out, key=lambda c: c["w"] * c["h"]):  # a row and the button in it with the same name: the smaller one
        if not any(k["name"] == c["name"] and abs(k["x"] + k["w"] / 2 - c["x"] - c["w"] / 2) < c["w"] / 2 + 1 and
                   abs(k["y"] + k["h"] / 2 - c["y"] - c["h"] / 2) < c["h"] / 2 + 1 for k in keep):
            keep.append(c)
    keep.sort(key=lambda c: (round(c["y"] / 25), c["x"]))
    for i, c in enumerate(keep[:limit], 1):
        c["n"] = i
    return keep[:limit]


def secret_state():
    """True in a password box, False in anything else, None when it can't be told."""
    fw = _frameworks()
    if not fw or not trusted():
        return None
    A = fw[1]
    pid = front_pid()
    if not pid:
        return None
    app = A.AXUIElementCreateApplication(pid)
    A.AXUIElementSetMessagingTimeout(app, 0.5)
    try:
        err, el = A.AXUIElementCopyAttributeValue(app, "AXFocusedUIElement", None)
    except Exception:  # noqa: BLE001
        return None
    if err == -25212:  # nothing has the cursor
        return False
    return _get(A, el, "AXSubrole") == "AXSecureTextField" if err == 0 else None


# ---- reading the screen (Apple's Vision) ----
def read(rect, timeout=8.0):
    """The text lines inside (left, top, right, bottom), like Windows' ocr.read: [{'text', 'x', 'y', 'w', 'h', 'words'}]."""
    try:
        import Quartz
        import Vision
        from Foundation import NSURL
    except ImportError:
        return []
    left, top, right, bottom = (int(v) for v in rect)
    if right - left < 8 or bottom - top < 8:
        return []
    fd, path = tempfile.mkstemp(prefix="pluto_read_", suffix=".png")
    os.close(fd)
    try:
        subprocess.run(["screencapture", "-x", "-R", f"{left},{top},{right - left},{bottom - top}", path], capture_output=True, timeout=timeout)
        src = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(path), None)
        img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None) if src else None
        return read_image(img, left, top, right - left, bottom - top) if img is not None else []
    except (OSError, subprocess.TimeoutExpired):
        return []
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def read_image(img, left, top, w, h):
    import Vision
    from Foundation import NSMakeRange
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(0)  # accurate
    req.setUsesLanguageCorrection_(False)  # (names and codes as they are)
    done, _err = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(img, None).performRequests_error_([req], None)
    if not done:
        return []

    def box(b):  # (Vision counts from the bottom left, 0 to 1)
        return {"x": left + b.origin.x * w, "y": top + (1 - b.origin.y - b.size.height) * h, "w": b.size.width * w, "h": b.size.height * h}
    out = []
    for o in req.results() or []:
        best = next(iter(o.topCandidates_(1)), None)
        if best is None:
            continue
        text, words = str(best.string()), []
        for m in re.finditer(r"\S+", text):
            got = best.boundingBoxForRange_error_(NSMakeRange(m.start(), m.end() - m.start()), None)
            ob = got[0] if isinstance(got, tuple) else got
            words.append({"text": m.group(), **box(ob.boundingBox() if ob is not None else o.boundingBox())})
        out.append({"text": text, **box(o.boundingBox()), "words": words})
    return sorted(out, key=lambda ln: (ln["y"], ln["x"]))


# ---- the microphone ----
NOT_REAL = re.compile(r"iriun|virtual|aggregate|blackhole|soundflower|loopback|zoomaudio|teams audio|\bobs\b", re.I)


class _Addr(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


class _Format(ctypes.Structure):
    _fields_ = [("rate", ctypes.c_double), ("id", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("packet", ctypes.c_uint32), ("frames", ctypes.c_uint32),
                ("bytes", ctypes.c_uint32), ("channels", ctypes.c_uint32), ("bits", ctypes.c_uint32), ("zero", ctypes.c_uint32)]


class _Buffer(ctypes.Structure):
    _fields_ = [("channels", ctypes.c_uint32), ("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


class _Buffers(ctypes.Structure):
    _fields_ = [("count", ctypes.c_uint32), ("first", _Buffer)]


def _four(s):
    return int.from_bytes(s.encode(), "big")


_audio = {}


def _core():
    """The Mac's own sound system (CoreAudio), or None."""
    if "ca" not in _audio:
        try:
            ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
            cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
            cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
            cf.CFRelease.argtypes = [ctypes.c_void_p]
            _audio["proc"] = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(_Buffers), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
            ca.AudioDeviceCreateIOProcID.argtypes = [ctypes.c_uint32, _audio["proc"], ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
            ca.AudioDeviceStart.argtypes = ca.AudioDeviceStop.argtypes = ca.AudioDeviceDestroyIOProcID.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
            _audio.update(ca=ca, cf=cf)
        except (OSError, AttributeError):
            _audio["ca"] = None
    return _audio["ca"]


def _ask(obj, what, kind, scope="glob", many=False):
    """One property of a sound device (or of the whole system, obj 1), or None."""
    ca = _core()
    if ca is None:
        return None
    a, size = _Addr(_four(what), _four(scope), 0), ctypes.c_uint32(0)
    if ca.AudioObjectGetPropertyDataSize(ctypes.c_uint32(obj), ctypes.byref(a), 0, None, ctypes.byref(size)):
        return None
    buf = (kind * max(1, size.value // ctypes.sizeof(kind)))()
    if ca.AudioObjectGetPropertyData(ctypes.c_uint32(obj), ctypes.byref(a), 0, None, ctypes.byref(size), buf):
        return None
    return list(buf)[:size.value // ctypes.sizeof(kind)] if many else buf[0]


def _device_name(dev):
    ref = _ask(dev, "lnam", ctypes.c_void_p)
    if not ref:
        return ""
    out, cf = ctypes.create_string_buffer(512), _audio["cf"]
    ok = cf.CFStringGetCString(ref, out, 512, 0x08000100)  # UTF-8
    cf.CFRelease(ref)
    return out.value.decode("utf-8", "replace") if ok else ""


def _inputs():
    """{name: device} of everything that can listen, the one chosen in System Settings > Sound first. Asked new each time, so a
    microphone plugged in a moment ago is there. None when the sound system can't be asked."""
    devs = _ask(1, "dev#", ctypes.c_uint32, many=True)
    if devs is None:
        return None
    chosen = _ask(1, "dIn ", ctypes.c_uint32)
    out = {}
    for d in sorted(devs, key=lambda d: d != chosen):
        if _ask(d, "stm#", ctypes.c_uint32, "inpt", many=True):
            name = _device_name(d)
            if name:
                out.setdefault(name, d)
    return out


def mics():
    """Every microphone the Mac offers, by name (the one chosen in System Settings first)."""
    got = _inputs()
    if got is not None:
        return list(got)
    try:
        import sounddevice as sd
        return list(dict.fromkeys(d["name"] for d in sd.query_devices() if d["max_input_channels"] > 0))
    except Exception:  # noqa: BLE001  (no sound system at all)
        return []


class Down:
    """A microphone's own rate (48,000 or 44,100 a second, 24,000 for AirPods) -> the 16,000 Pluto listens at, piece by piece
    without a seam: what's too high to fit is filtered out first, so "s" doesn't turn into noise."""

    def __init__(self, rate, to=16000):
        self.step, n = rate / to, 95
        t = np.arange(n) - (n - 1) / 2
        cut = min(0.46, 0.46 * to / rate)  # (of the microphone's rate)
        f = 2 * cut * np.sinc(2 * cut * t) * np.hamming(n)
        self.f, self.tail, self.at, self.last = (f / f.sum()).astype(np.float32), np.zeros(n - 1, np.float32), 0.0, np.float32(0)

    def __call__(self, x):
        if self.step == 1:
            return x
        x = np.concatenate([self.tail, x])
        self.tail = x[-len(self.tail):]
        y = np.concatenate([[self.last], np.convolve(x, self.f, "valid").astype(np.float32)])  # (y[0]: the end of the piece before)
        where = np.arange(self.at, len(y) - 1, self.step)
        out = np.interp(where, np.arange(len(y)), y).astype(np.float32)
        self.at, self.last = (where[-1] + self.step if len(where) else self.at) - (len(y) - 1), y[-1]
        return out


class Mic:
    """Continuous mic audio: 0.1 s pieces at 16 kHz with their time, like voice.MicStream on Windows. Heard through the Mac's own
    sound system at the microphone's own rate, and brought down to 16 kHz here (the usual sound library, PortAudio, gave up on
    some devices with error -10863)."""

    def __init__(self, device, rate=16000, chunk=1600):
        self.device, self.rate, self.chunk = device, rate, chunk
        self.q, self.alive, self.ended = queue.Queue(maxsize=600), False, False
        self.s = self.dev = self.id = None
        self.own, self.looked = 48000, 0.0

    def _take(self, own):
        down, left = Down(own, self.rate), [np.zeros(0, np.float32)]

        def take(x):
            left[0] = np.concatenate([left[0], down(x)])
            while len(left[0]) >= self.chunk:
                piece, left[0] = left[0][:self.chunk], left[0][self.chunk:]
                try:
                    self.q.put_nowait((time.time(), piece))
                except queue.Full:
                    pass
        return take

    def start(self):
        dev, ca = (_inputs() or {}).get(self.device), _core()
        if dev is None:
            return self._start_portaudio() if ca is None else None  # (unplugged just now: the listening loop looks for it again)
        self.own = int(_ask(dev, "nsrt", ctypes.c_double) or 48000)
        take = self._take(self.own)

        def heard(_dev, _now, data, _when, _out, _out_when, _mine):
            try:
                b = data.contents.first
                if data.contents.count and b.data and b.size:
                    x = np.frombuffer(ctypes.string_at(b.data, b.size), np.float32).reshape(-1, max(1, b.channels))
                    take(x.mean(1) if b.channels == 2 else x[:, 0])
            except Exception:  # noqa: BLE001  (never an error back into the Mac's sound system)
                pass
            return 0
        self.cb, ident = _audio["proc"](heard), ctypes.c_void_p()
        if ca.AudioDeviceCreateIOProcID(dev, self.cb, None, ctypes.byref(ident)):
            return None
        if ca.AudioDeviceStart(dev, ident):
            ca.AudioDeviceDestroyIOProcID(dev, ident)
            return None
        self.dev, self.id, self.alive = dev, ident, True
        return None

    def _start_portaudio(self):
        import sounddevice as sd
        try:
            own = int(sd.query_devices(self.device, "input").get("default_samplerate") or 48000)
            take = self._take(own)
            self.s = sd.InputStream(device=self.device, samplerate=own, channels=1, dtype="float32", blocksize=own // 20,
                                    callback=lambda data, _f, _w, _s: take(data[:, 0]), finished_callback=lambda: setattr(self, "alive", False))
            self.s.start()
            self.alive = True
        except Exception:  # noqa: BLE001  (unplugged, or not allowed yet: the listening loop tries again, and says so)
            self.alive = False

    def get(self, timeout=1.0):
        if self.dev is not None and time.time() - self.looked > 2:  # unplugged, or its rate changed (AirPods going into a call)?
            self.looked = time.time()
            if not _ask(self.dev, "livn", ctypes.c_uint32) or int(_ask(self.dev, "nsrt", ctypes.c_double) or 0) != self.own:
                self.alive = False  # (the listening loop opens it again, the right way)
                return None
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop(self):
        self.alive = False
        if self.dev is not None:
            ca, dev, ident, self.dev = _core(), self.dev, self.id, None
            ca.AudioDeviceStop(dev, ident)
            ca.AudioDeviceDestroyIOProcID(dev, ident)
            _old.append(self.cb)  # (the sound system may still be in its last call to it)
            del _old[:-4]
        if self.s is not None:
            try:
                self.s.abort()
                self.s.close()
            except Exception:  # noqa: BLE001
                pass


_old = []
SYSTEM_EARS = {"corespeechd", "Siri", "SiriNCService", "coreaudiod", "audioaccessoryd", "Control Centre", "Control Center", "VoiceOver", "heard",
               "com.apple.CoreSpeech", "universalaccessd"}


def mic_users():
    """Other apps using the microphone right now, by name; None when this Mac can't say (before macOS 14)."""
    procs = _ask(1, "prs#", ctypes.c_uint32, many=True)
    if procs is None:
        return None
    out = []
    for p in procs:
        if not _ask(p, "piri", ctypes.c_uint32):
            continue
        pid = _ask(p, "ppid", ctypes.c_int32) or 0
        if pid in (0, os.getpid(), os.getppid()):
            continue
        name = _app_name(pid)
        if name and name not in SYSTEM_EARS and not name.startswith("Pluto") and name not in out:
            out.append(name)
    return out


def _app_name(pid):
    fw = _frameworks()
    if fw:
        a = fw[0].NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if a is not None and a.localizedName():
            return str(a.localizedName())
    try:
        return os.path.basename(subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True, timeout=3).stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        return ""


# ---- the screen and the battery ----
def screen_asleep():
    fw = _frameworks()
    return bool(fw and fw[2].CGDisplayIsAsleep(fw[2].CGMainDisplayID()))


def idle_seconds():
    fw = _frameworks()
    return float(fw[2].CGEventSourceSecondsSinceLastEventType(0, 0xFFFFFFFF)) if fw else 1e9


def on_battery():
    try:
        return "Battery Power" in subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False


def brightness(to=None):
    """The built-in screen's brightness, 0 to 100 (set to `to` first, if given). None when this screen can't be changed."""
    fw = _frameworks()
    try:
        ds = ctypes.CDLL("/System/Library/PrivateFrameworks/DisplayServices.framework/DisplayServices")
        ds.DisplayServicesGetBrightness.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_float)]
        ds.DisplayServicesSetBrightness.argtypes = [ctypes.c_uint32, ctypes.c_float]
    except (OSError, AttributeError):
        return None
    if not fw:
        return None
    d, v = fw[2].CGMainDisplayID(), ctypes.c_float(0)
    if to is not None and ds.DisplayServicesSetBrightness(d, max(0.0, min(1.0, to / 100))):
        return None
    return None if ds.DisplayServicesGetBrightness(d, ctypes.byref(v)) else round(v.value * 100)


def dark_mode(on=None):
    """Is the Mac dark now (changed first, if `on` is given)? Asked of the Mac directly: no question to you. None when it can't be."""
    try:
        sky = ctypes.CDLL("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight")
        sky.SLSSetAppearanceThemeLegacy.argtypes, sky.SLSGetAppearanceThemeLegacy.restype = [ctypes.c_bool], ctypes.c_bool
        if on is not None:
            sky.SLSSetAppearanceThemeLegacy(bool(on))
            time.sleep(0.2)
        now = bool(sky.SLSGetAppearanceThemeLegacy())
    except (OSError, AttributeError):
        return None
    return now if on is None or now == bool(on) else None


KEYS_HERE = {}  # this keyboard's letters -> key numbers ({"a": 0, ...}); filled by read_keyboard


def read_keyboard():
    """Which key makes which letter on your keyboard (a French one has its A elsewhere). macOS only answers the main thread, so
    mac_ui.run asks, once. Without it, shortcuts go through AppleScript."""
    try:
        hi = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        hi.TISCopyCurrentASCIICapableKeyboardLayoutInputSource.restype = hi.TISGetInputSourceProperty.restype = cf.CFDataGetBytePtr.restype = ctypes.c_void_p
        hi.TISGetInputSourceProperty.argtypes, cf.CFDataGetBytePtr.argtypes = [ctypes.c_void_p, ctypes.c_void_p], [ctypes.c_void_p]
        hi.UCKeyTranslate.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
                                      ctypes.POINTER(ctypes.c_uint32), ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]
        data = hi.TISGetInputSourceProperty(hi.TISCopyCurrentASCIICapableKeyboardLayoutInputSource(), ctypes.c_void_p.in_dll(hi, "kTISPropertyUnicodeKeyLayoutData"))
        layout, kind = cf.CFDataGetBytePtr(data), hi.LMGetKbdType() & 0xFF
        for code in range(51):
            dead, n, out = ctypes.c_uint32(0), ctypes.c_ulong(0), (ctypes.c_uint16 * 4)()
            if hi.UCKeyTranslate(layout, code, 3, 0, kind, 1, ctypes.byref(dead), 4, ctypes.byref(n), out) == 0 and n.value == 1 and 32 < out[0] < 127:
                KEYS_HERE.setdefault(chr(out[0]), code)
    except Exception:  # noqa: BLE001  (a layout without this table)
        KEYS_HERE.clear()
    return KEYS_HERE


def cursor():
    """Where the mouse is, in screen points."""
    fw = _frameworks()
    if not fw:
        return None
    p = fw[2].CGEventGetLocation(fw[2].CGEventCreate(None))
    return int(p.x), int(p.y)


def esc_down():
    fw = _frameworks()
    return bool(fw and fw[2].CGEventSourceKeyState(1, 53))  # 1: the keyboard itself, so Pluto's own Esc isn't counted
