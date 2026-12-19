"""What Pluto draws on a Mac, and its talk key: the glowing screen edge, the "Ask Pluto" bar, the sign that says what Pluto can
see, the pointer, and Control+Option+R. The same as overlay.py draws on Windows, with the Mac's own windows.

Everything here is see-through to the mouse and left out of screenshots (the pictures Pluto takes don't show it). A Mac only
lets a program's main thread draw, so assistant.py gives it the main thread (run), and the rest of Pluto asks from any thread.
"""
import ctypes
import os
import threading
import time

import AppKit
import Quartz
from Foundation import NSObject, NSMakeRect, NSTimer
from PyObjCTools import AppHelper

COLOURS = [(0.357, 0.549, 1.0), (0.608, 0.482, 0.918), (0.878, 0.478, 0.573), (0.957, 0.663, 0.361), (0.424, 0.776, 0.941), (0.357, 0.549, 1.0)]
SHOWN = os.environ.get("PLUTO_GLOW_IN_PICTURES") == "1"  # (only to check or film the glow itself)
EDGE = 110     # how far the glow reaches into the screen
LABELS = {"listening": "Ask Pluto", "thinking": "Thinking…", "hello": "Pluto is on", "speaking": ""}


def _cg(r, g, b, a=1.0):
    return Quartz.CGColorCreateGenericRGB(r, g, b, a)


def _panel(rect, level=None):
    p = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        rect, AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel, AppKit.NSBackingStoreBuffered, False)
    p.setLevel_(AppKit.NSScreenSaverWindowLevel if level is None else level)
    p.setOpaque_(False)
    p.setBackgroundColor_(AppKit.NSColor.clearColor())
    p.setIgnoresMouseEvents_(True)
    p.setHasShadow_(False)
    p.setHidesOnDeactivate_(False)
    p.setReleasedWhenClosed_(False)
    p.setSharingType_(AppKit.NSWindowSharingReadOnly if SHOWN else AppKit.NSWindowSharingNone)  # never in a screenshot or a screen share
    p.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces | AppKit.NSWindowCollectionBehaviorStationary |
                             AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary | AppKit.NSWindowCollectionBehaviorIgnoresCycle)
    p.contentView().setWantsLayer_(True)
    return p


def _text(words, size, colour, weight=0.23):
    t = AppKit.NSTextField.labelWithString_(words)
    t.setFont_(AppKit.NSFont.systemFontOfSize_weight_(size, weight))
    t.setTextColor_(colour)
    t.setLineBreakMode_(AppKit.NSLineBreakByTruncatingTail)
    return t


class Overlay:
    """The same calls as overlay.Overlay on Windows, from any thread."""

    def __init__(self):
        self.mic_level, self.frames, self.light, self.eyes_text = 0.0, 0, False, ""
        self._smooth, self._hide_at, self._shown, self._state = 0.0, None, False, "hidden"
        self._edges = self._pill = self._sign = self._ring = None
        self._words = self._pill_glow = None

    # ---- asked from any thread ----
    def start(self):
        AppHelper.callAfter(self._build)

    def show(self, state, text=""):
        AppHelper.callAfter(self._show, state, text)

    def hide(self, after=0.0):
        AppHelper.callAfter(self._hide_soon, after)

    def level(self, rms):
        self.mic_level = max(self.mic_level, min(1.0, rms * 12))

    def eyes(self, text=""):
        self.eyes_text = text or ""
        AppHelper.callAfter(self._draw_sign)

    def point(self, x, y, label="", seconds=4.0):
        """A ring around a place on the screen, to show you where something is."""
        AppHelper.callAfter(self._point, float(x), float(y), str(label or "")[:60], float(seconds))

    def close(self):
        AppHelper.callAfter(self._close)

    # ---- on the main thread ----
    def _build(self):
        f = AppKit.NSScreen.mainScreen().frame()
        W, H = f.size.width, f.size.height
        self._size = (W, H)
        self._edges = []
        for bottom in (False, True):
            p = _panel(NSMakeRect(f.origin.x, f.origin.y + (0 if bottom else H - EDGE), W, EDGE))
            colour = Quartz.CAGradientLayer.layer()
            colour.setFrame_(((0, 0), (W, EDGE)))
            colour.setColors_([_cg(*c) for c in COLOURS])
            colour.setStartPoint_((0, 0.5))
            colour.setEndPoint_((1, 0.5))
            fade = Quartz.CAGradientLayer.layer()
            fade.setFrame_(((0, 0), (W, EDGE)))
            soft = [_cg(0, 0, 0, a) for a in (1.0, 0.62, 0.36, 0.2, 0.1, 0.04, 0.0)]  # (bright at the rim, gone before the end)
            fade.setColors_(soft if bottom else soft[::-1])
            fade.setStartPoint_((0.5, 0))
            fade.setEndPoint_((0.5, 1))
            colour.setMask_(fade)
            flow = Quartz.CABasicAnimation.animationWithKeyPath_("colors")
            flow.setFromValue_([_cg(*c) for c in COLOURS])
            flow.setToValue_([_cg(*c) for c in COLOURS[2:] + COLOURS[1:3]])
            flow.setDuration_(3.2)
            flow.setAutoreverses_(True)
            flow.setRepeatCount_(1e9)
            colour.addAnimation_forKey_(flow, "flow")
            p.contentView().layer().addSublayer_(colour)
            p.setAlphaValue_(0.0)
            self._edges.append(p)
        PW, PH = 480, 56
        self._pill = _panel(NSMakeRect(f.origin.x + (W - PW) / 2, f.origin.y + H - PH - 44, PW, PH))
        lay = self._pill.contentView().layer()
        lay.setCornerRadius_(PH / 2)
        lay.setBackgroundColor_(_cg(0.985, 0.985, 0.99, 0.97) if self.light else _cg(0.11, 0.115, 0.13, 0.94))
        lay.setBorderWidth_(1.5)
        lay.setBorderColor_(_cg(*COLOURS[1], 0.9))
        orb = Quartz.CAGradientLayer.layer()
        orb.setFrame_(((15, 13), (30, 30)))
        orb.setCornerRadius_(15)
        orb.setColors_([_cg(*c) for c in COLOURS[:4]])
        spin = Quartz.CABasicAnimation.animationWithKeyPath_("transform.rotation.z")
        spin.setToValue_(6.283)
        spin.setDuration_(4.0)
        spin.setRepeatCount_(1e9)
        orb.addAnimation_forKey_(spin, "spin")
        lay.addSublayer_(orb)
        self._words = _text("", 17, AppKit.NSColor.blackColor() if self.light else AppKit.NSColor.whiteColor())
        self._words.setFrame_(NSMakeRect(60, 16, PW - 86, 23))
        self._pill.contentView().addSubview_(self._words)
        self._pill.setAlphaValue_(0.0)
        self._timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(1 / 30, True, lambda _t: self._tick())
        self._draw_sign()

    def _show(self, state, text):
        if self._pill is None:
            self._build()
        self._state, self._hide_at = state, None
        self._words.setStringValue_(text or LABELS.get(state, ""))
        if not self._shown:
            self._shown = True
            for p in self._edges + [self._pill]:
                p.orderFrontRegardless()
        self._pill.animator().setAlphaValue_(1.0)

    def _hide_soon(self, after):
        self._hide_at = time.time() + after

    def _tick(self):
        self.frames += 1
        if self._hide_at and time.time() >= self._hide_at:
            self._hide_at, self._state = None, "hidden"
            self._pill.animator().setAlphaValue_(0.0)
        lvl, self.mic_level = self.mic_level, self.mic_level * 0.85
        self._smooth += (lvl - self._smooth) * (0.45 if lvl > self._smooth else 0.12)
        goal = 0.0 if self._state == "hidden" else min(1.0, 0.55 + 0.6 * self._smooth)
        for p in self._edges:
            a = p.alphaValue()
            p.setAlphaValue_(a + (goal - a) * 0.2)
        if self._shown and self._state == "hidden" and self._edges[0].alphaValue() < 0.01:
            self._shown = False
            for p in self._edges + [self._pill]:
                p.orderOut_(None)

    def _draw_sign(self):
        if self._sign is not None:
            self._sign.orderOut_(None)
            self._sign = None
        if not self.eyes_text:
            return
        f = AppKit.NSScreen.mainScreen().visibleFrame()
        t = _text(self.eyes_text, 13, AppKit.NSColor.whiteColor())
        t.sizeToFit()
        w = t.frame().size.width + 46
        self._sign = _panel(NSMakeRect(f.origin.x + f.size.width - w - 14, f.origin.y + f.size.height - 46, w, 32))
        lay = self._sign.contentView().layer()
        lay.setCornerRadius_(16)
        lay.setBackgroundColor_(_cg(0.11, 0.115, 0.13, 0.88))
        dot = Quartz.CALayer.layer()
        dot.setFrame_(((14, 12), (8, 8)))
        dot.setCornerRadius_(4)
        dot.setBackgroundColor_(_cg(0.94, 0.28, 0.24))
        lay.addSublayer_(dot)
        t.setFrame_(NSMakeRect(30, 7, w - 40, 18))
        self._sign.contentView().addSubview_(t)
        self._sign.orderFrontRegardless()

    def _point(self, x, y, label, seconds):
        if self._ring is not None:
            self._ring.orderOut_(None)
        S, H = 220, AppKit.NSScreen.mainScreen().frame().size.height
        self._ring = p = _panel(NSMakeRect(x - S / 2, H - y - S / 2, S, S))
        lay = p.contentView().layer()
        for size, width, alpha in ((64, 5, 1.0), (104, 2, 0.55)):
            r = Quartz.CALayer.layer()
            r.setFrame_((((S - size) / 2, (S - size) / 2), (size, size)))
            r.setCornerRadius_(size / 2)
            r.setBorderWidth_(width)
            r.setBorderColor_(_cg(*COLOURS[0], alpha))
            r.setShadowColor_(_cg(*COLOURS[1]))
            r.setShadowOpacity_(1.0)
            r.setShadowRadius_(14)
            r.setShadowOffset_((0, 0))
            beat = Quartz.CABasicAnimation.animationWithKeyPath_("transform.scale")
            beat.setFromValue_(0.86)
            beat.setToValue_(1.12)
            beat.setDuration_(0.7)
            beat.setAutoreverses_(True)
            beat.setRepeatCount_(1e9)
            r.addAnimation_forKey_(beat, "beat")
            lay.addSublayer_(r)
        if label:
            t = _text(label, 14, AppKit.NSColor.whiteColor(), 0.4)
            t.sizeToFit()
            w, h = min(S - 24, t.frame().size.width + 2), t.frame().size.height
            tag = Quartz.CALayer.layer()
            tag.setFrame_((((S - w) / 2 - 12, 6), (w + 24, 28)))
            tag.setCornerRadius_(14)
            tag.setBackgroundColor_(_cg(0.11, 0.115, 0.13, 0.94))
            lay.addSublayer_(tag)
            t.setFrame_(NSMakeRect((S - w) / 2, 6 + (28 - h) / 2, w, h))
            p.contentView().addSubview_(t)
        p.orderFrontRegardless()
        mine = p

        def gone():
            mine.orderOut_(None)
        AppHelper.callLater(seconds, gone)

    def _close(self):
        for p in (self._edges or []) + [self._pill, self._sign, self._ring]:
            if p is not None:
                p.orderOut_(None)


# ---- the talk key: Control+Option+R (no permission needed for this one) ----
class _KeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class _Kind(ctypes.Structure):
    _fields_ = [("cls", ctypes.c_uint32), ("kind", ctypes.c_uint32)]


_keep = []  # (macOS calls these later: they must not be thrown away)


def talk_key(pressed):
    """Ask macOS for Control+Option+R (Control+Option+J if another app has it). Its name, or '' if neither is free."""
    c = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    c.GetApplicationEventTarget.restype = ctypes.c_void_p
    Handler = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)

    def hit(_next, _event, _data):
        threading.Thread(target=pressed, daemon=True).start()
        return 0
    cb, kind, ref = Handler(hit), _Kind(int.from_bytes(b"keyb", "big"), 5), ctypes.c_void_p()
    _keep.extend((cb, kind, ref))
    target = ctypes.c_void_p(c.GetApplicationEventTarget())
    if c.InstallEventHandler(target, cb, 1, ctypes.byref(kind), None, ctypes.byref(ref)):
        return ""
    for name, code in (("Control+Option+R", 15), ("Control+Option+J", 38)):
        key = ctypes.c_void_p()
        _keep.append(key)
        if c.RegisterEventHotKey(code, 0x1000 | 0x0800, _KeyID(int.from_bytes(b"PLUT", "big"), 1), target, 0, ctypes.byref(key)) == 0:
            return name
    return ""


class _Quiet(NSObject):
    def applicationShouldTerminateAfterLastWindowClosed_(self, _app):
        return False


def run(stop, pressed, named=lambda name: None):
    """Give the Mac its main thread until `stop` (an Event) is set. pressed(): the talk key. named(name): which key it is."""
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)  # no icon in the Dock, no menu
    helper = _Quiet.alloc().init()
    app.setDelegate_(helper)
    _keep.append(helper)
    named(talk_key(pressed))
    import mac_parts
    mac_parts.read_keyboard()

    def look(_timer):
        if stop.is_set():
            app.stop_(None)
            e = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                AppKit.NSEventTypeApplicationDefined, (0, 0), 0, 0, 0, None, 0, 0, 0)
            app.postEvent_atStart_(e, True)  # (stop only counts at the next event)
    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.2, True, look)
    app.run()
