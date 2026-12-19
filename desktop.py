"""Pluto's eyes and hands for the WHOLE laptop (any app, not just the browser).

Eyes: a screenshot of the entire screen (Pluto's own glow is hidden from it).
Hands: real mouse and keyboard input through Windows (SendInput), so it works in Settings, File Explorer,
WhatsApp Desktop, anything.
Brain: Gemini looks at the screenshot and points at what to click (coordinates 0-1000 across the screenshot).
It can also run PowerShell (anything that changes something needs your spoken yes; risky things are refused) and open
files, folders, websites and Settings pages directly.
"""
import base64
import contextlib
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

import numpy as np

import agent as browser_agent
import checks
import uia

user32, gdi32, kernel32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass
user32.GetDC.restype = wt.HDC
user32.GetDC.argtypes = [wt.HWND]
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateDIBSection.restype = wt.HBITMAP
gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.BitBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD]
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wt.HWND]


class BMIH(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


def screen_size():
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def capture(max_w=1280):
    """Whole screen -> (png_base64, width, height), scaled down to max_w wide."""
    W, H = screen_size()
    sdc = user32.GetDC(None)
    mdc = gdi32.CreateCompatibleDC(sdc)
    bmp = None
    try:  # always handed back: Pluto runs for days, and Windows gives each program only so many of these
        bits = ctypes.c_void_p()
        bmi = BMIH(biSize=ctypes.sizeof(BMIH), biWidth=W, biHeight=-H, biPlanes=1, biBitCount=32)
        bmp = gdi32.CreateDIBSection(mdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not bmp or not bits.value:
            raise OSError("Windows couldn't take a screenshot just now")
        gdi32.SelectObject(mdc, bmp)
        gdi32.BitBlt(mdc, 0, 0, W, H, sdc, 0, 0, 0x00CC0020)  # SRCCOPY; windows excluded from capture stay hidden
        img = np.ctypeslib.as_array((ctypes.c_ubyte * (W * H * 4)).from_address(bits.value)).reshape(H, W, 4)
        nw = min(max_w, W)
        nh = int(H * nw / W)
        ys, xs = (np.arange(nh) * H / nh).astype(int), (np.arange(nw) * W / nw).astype(int)
        if W > nw * 1.2:  # each dot is the average of four: taking one in three or so left small text full of holes
            ys2, xs2 = np.minimum(ys + 1, H - 1), np.minimum(xs + 1, W - 1)
            four = sum(img[a][:, b].astype(np.uint16) for a in (ys, ys2) for b in (xs, xs2)) // 4
            rgb = four.astype(np.uint8)[..., [2, 1, 0]].copy()
        else:
            rgb = img[ys][:, xs][..., [2, 1, 0]].copy()
    finally:
        if bmp:
            gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(None, sdc)
    return base64.b64encode(png(rgb)).decode(), nw, nh


def png(rgb):
    h, w, _ = rgb.shape
    raw = np.zeros((h, w * 3 + 1), np.uint8)
    raw[:, 1:] = rgb.reshape(h, w * 3)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw.tobytes(), 2)) + chunk(b"IEND", b""))  # fast to make: every step waits on it


def foreground():
    buf = ctypes.create_unicode_buffer(300)
    user32.GetWindowTextW(user32.GetForegroundWindow(), buf, 300)
    return buf.value


_u32 = ctypes.WinDLL("user32")  # own copies, so these argtypes don't change the shared user32/kernel32 objects
_k32 = ctypes.WinDLL("kernel32")
_u32.OpenInputDesktop.restype = wt.HANDLE
_u32.OpenInputDesktop.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_u32.CloseDesktop.argtypes = [wt.HANDLE]
_u32.GetUserObjectInformationW.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]
_u32.GetForegroundWindow.restype = wt.HWND
_u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
_k32.OpenProcess.restype = wt.HANDLE
_k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
_k32.CloseHandle.argtypes = [wt.HANDLE]


def _front_process():
    """File name of the program that owns the window in front ('' if unknown)."""
    return _process_of(_u32.GetForegroundWindow())


def _process_of(h):
    """File name of the program that owns this window ('' if unknown)."""
    pid = wt.DWORD(0)
    _u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    hp = _k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not hp:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(400), wt.DWORD(400)
        return os.path.basename(buf.value).lower() if _k32.QueryFullProcessImageNameW(hp, 0, buf, ctypes.byref(n)) else ""
    finally:
        _k32.CloseHandle(hp)


def screen_locked():
    """True while Windows shows the lock or sign-in screen: clicks and typing can't reach your apps then."""
    d = _u32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
    if not d:
        return True  # the secure sign-in desktop
    try:
        name = ctypes.create_unicode_buffer(64)
        _u32.GetUserObjectInformationW(d, 2, name, ctypes.sizeof(name), None)  # UOI_NAME
        if name.value and name.value.lower() != "default":
            return True
    finally:
        _u32.CloseDesktop(d)
    return _front_process() == "lockapp.exe"  # the lock screen picture (any language)


def _cloaked(h):
    """Hidden-but-'visible' windows (suspended Store apps, other desktops) are cloaked by Windows."""
    v = ctypes.c_int(0)
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wt.HWND(h), 14, ctypes.byref(v), ctypes.sizeof(v))  # DWMWA_CLOAKED
    except Exception:
        return False
    return v.value != 0


NOT_APPS = {"Program Manager", "Pluto", "NVIDIA GeForce Overlay", "Windows Input Experience", "Task Switching"}


def app_windows():
    """(window, title) of the open app windows, front to back (Pluto's own windows and overlays left out)."""
    out = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h, _):
        ex = user32.GetWindowLongW(h, -20)  # GWL_EXSTYLE: tool windows and click-through overlays aren't apps
        if user32.IsWindowVisible(h) and not _cloaked(h) and not ex & 0x80 and not ex & 0x08000000 and \
                not ex & 0x20 and not user32.GetWindow(h, 4):  # GW_OWNER: pop-ups belong to another window
            b = ctypes.create_unicode_buffer(200)
            user32.GetWindowTextW(h, b, 200)
            if b.value and b.value not in NOT_APPS and not b.value.startswith("Pluto"):
                out.append((h, b.value))
        return True
    user32.EnumWindows(cb, 0)
    return out


def open_windows():
    """Titles of the open windows, front to back (Pluto's own windows left out)."""
    return [t for _, t in app_windows()][:20]


def front_window():
    """(window, title) of the app you're looking at: the one in front if it's an app, else the topmost app window
    that isn't minimised. Never Pluto's own glow, bar or panel. (None, '') if there is none."""
    wins = app_windows()
    fg = user32.GetForegroundWindow()
    for h, t in wins:
        if h == fg and not user32.IsIconic(h):
            return h, t
    for h, t in wins:
        if not user32.IsIconic(h):
            return h, t
    return None, ""


def window_list():
    """[(title, program file, in front)] of the open app windows, front to back: for knowing which app you're in (place.py)."""
    here = front_window()[0]
    return [(t, _process_of(h), h == here) for h, t in app_windows()[:20]]


def app_of(title):
    """'Inbox - Gmail - Google Chrome' -> 'Google Chrome' (the app's name, not the page or chat)."""
    return (title or "").rsplit(" - ", 1)[-1].strip()[:40] or "that window"


def app_names():
    """The apps you have open, the one in front first: app names only (never the page, chat or document titles)."""
    out = []
    try:
        import apps
        known = {re.sub(r"[^a-z0-9 ]", "", a["name"].lower()).strip() for a in apps.load()}
    except Exception:  # (no list of apps yet)
        known = set()
    for t in open_windows():
        # a window whose title doesn't end in an app's name (a note, a folder, a web page) is left out
        name = re.sub(r"[​-‏]", "", re.split(r"\s[-–—|]\s", re.sub(r"^\(\d+\)\s*", "", t))[-1]).strip()[:40]
        n = re.sub(r"[^a-z0-9 ]", "", name.lower()).strip()
        if len(n) < 3 or not (BROWSER_APP.search(n) and len(n) < 20 or any(k and (k == n or n.startswith(k + " ") or k.startswith(n + " ") or k.endswith(" " + n)) for k in known)):
            continue
        if name and name not in out and name not in ("Settings", "Windows Input Experience", "Task Switching"):
            out.append(name)
    return out


# ---- hands: SendInput ----
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags, dx=0, dy=0, data=0):
    return INPUT(0, _U(mi=MOUSEINPUT(dx, dy, data, flags, 0, 0)))


def _key(vk=0, up=False, scan=0, unicode=False):
    return INPUT(1, _U(ki=KEYBDINPUT(vk, scan, (0x2 if up else 0) | (0x4 if unicode else 0), 0, 0)))


def virtual_screen():
    """All monitors together: (left, top, width, height). The main screen's top-left is (0, 0); another monitor can be
    to its left or above it (negative), or to its right / below."""
    w, h = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)  # SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN
    if w <= 0 or h <= 0:
        W, H = screen_size()
        return 0, 0, W, H
    return user32.GetSystemMetrics(76), user32.GetSystemMetrics(77), w, h  # SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN


def move(x, y):
    # MOVE|ABSOLUTE|VIRTUALDESK: 0..65535 spans every monitor, so the point is scaled against all of them. Scaled by the
    # main screen alone, every click landed in the wrong place once a second monitor was plugged in.
    left, top, w, h = virtual_screen()
    nx = min(65535, max(0, int(round((x - left) * 65535 / max(1, w - 1)))))
    ny = min(65535, max(0, int(round((y - top) * 65535 / max(1, h - 1)))))
    _send(_mouse(0x8001 | 0x4000, nx, ny))


def click(x, y, button="left", double=False):
    move(x, y)
    time.sleep(0.05)
    down, up = {"left": (0x2, 0x4), "right": (0x8, 0x10)}[button]
    for _ in range(2 if double else 1):
        _send(_mouse(down), _mouse(up))
        time.sleep(0.08)


def scroll(amount):
    _send(_mouse(0x0800, data=ctypes.c_uint32(int(amount) * 120).value))


VK = {"ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "windows": 0x5B, "enter": 0x0D, "return": 0x0D,
      "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "space": 0x20, "up": 0x26,
      "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22}
VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})
VK.update({"prtsc": 0x2C, "printscreen": 0x2C, "insert": 0x2D, "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD,
           "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1, "mediastop": 0xB2})
# Punctuation keys have their own codes: ord('-') is 45, the Insert key, so "ctrl+-" (zoom out) pressed ctrl+Insert (copy)
VK.update({"=": 0xBB, "plus": 0xBB, "-": 0xBD, "minus": 0xBD, ",": 0xBC, "comma": 0xBC, ".": 0xBE, "period": 0xBE,
           "/": 0xBF, "slash": 0xBF, ";": 0xBA, "'": 0xDE, "[": 0xDB, "]": 0xDD, "\\": 0xDC, "`": 0xC0})


def press(combo):
    """'ctrl+s', 'win', 'alt+tab', 'enter'"""
    if "esc" in str(combo).lower():
        own_esc[0] = time.time() + 0.6
    keys = [k.strip().lower() for k in combo.split("+") if k.strip()]
    vks = [VK.get(k) or (ord(k.upper()) if len(k) == 1 else None) for k in keys]
    if not vks or None in vks:
        raise ValueError(f"unknown key in {combo}")
    _send(*[_key(v) for v in vks])
    time.sleep(0.03)
    _send(*[_key(v, up=True) for v in reversed(vks)])


def type_text(text, delay=0.004, newline="enter"):
    for ch in text:
        if ch == "\n":
            press(newline)
            continue
        units = ch.encode("utf-16-le")  # an emoji is two UTF-16 halves: each goes as its own key (one key cut it short)
        keys = []
        for i in range(0, len(units), 2):
            code = int.from_bytes(units[i:i + 2], "little")
            keys += [_key(scan=code, unicode=True), _key(scan=code, unicode=True, up=True)]
        _send(*keys)
        time.sleep(delay)


# ---- windows: find one and bring it to the front, like clicking it in the taskbar ----
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.BringWindowToTop.argtypes = [wt.HWND]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.IsIconic.argtypes = [wt.HWND]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.c_void_p]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetWindow.restype = wt.HWND
GENERIC = {"microsoft", "google", "desktop", "app", "the", "for", "windows", "studio", "and"}


def title_words(name):
    """Words from an app's name that its window title will show ('Telegram Desktop' -> telegram)."""
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) >= 3 and w not in GENERIC]
    return words or [name.lower()]


def _names(words, title, any_of=False):
    """Is this window the app with these words in its name? Whole words ('word' isn't in 'Password manager'), all of them,
    and not a web page that only mentions it (LeetCode in Chrome isn't VS Code)."""
    t = title.lower()
    if any_of:
        return any(has_word(w, t) for w in words)
    app = app_of(t)
    return all(has_word(w, t) for w in words) and not (BROWSER_APP.search(app) and not all(has_word(w, app) for w in words))


def find_window(words, any_of=False):
    """A visible top-level window of the app with these words in its name (not Pluto's own)."""
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h, _):
        if user32.IsWindowVisible(h):
            b = ctypes.create_unicode_buffer(300)
            user32.GetWindowTextW(h, b, 300)
            t = b.value.lower()
            if t and "pluto" not in t and _names(words, t, any_of):
                found.append(h)
                return False
        return True
    user32.EnumWindows(cb, 0)
    return found[0] if found else None


def bring_to_front(words, wait=0.0, any_of=False):
    """Wait (up to `wait` s) for the window of the app with these words in its name, restore it and put it in front."""
    end = time.time() + wait
    while True:
        h = find_window(words, any_of)
        if h or time.time() >= end:
            break
        time.sleep(0.25)
    if not h:
        return False
    to_front(h)
    return _names(words, foreground(), any_of)


def to_front(h):
    """Restore a window if it's minimised and put it in front, like clicking it in the taskbar."""
    if user32.IsIconic(h):
        user32.ShowWindow(h, 9)  # SW_RESTORE
    fg = user32.GetForegroundWindow()
    me, them = kernel32.GetCurrentThreadId(), user32.GetWindowThreadProcessId(fg, None)
    user32.AttachThreadInput(me, them, True)  # Windows only lets the active app hand over the front: borrow its turn
    user32.SetForegroundWindow(h)
    user32.BringWindowToTop(h)
    user32.AttachThreadInput(me, them, False)
    time.sleep(0.15)


def close_window(name):
    """Close an app's window, as clicking its X does (it may still ask to save your work). True if one was found.
    Whole words only, and never a whole browser window because one of its pages mentions the name (8 Dec: 'close it'
    closed 'Monect - Remote connectivity'; 'close word' would have closed a 'Password manager' page's window)."""
    h, _t = find_app(name, strict=True)
    if not h:
        return False
    user32.PostMessageW(h, 0x0010, 0, 0)  # WM_CLOSE
    return True


BROWSER_APP = re.compile(r"chrome|edge|firefox|brave|opera|vivaldi|\barc\b|browser", re.I)


def has_word(w, text):
    """'word' is in 'Document1 - Word' but not in 'Password manager'; 'note' is in 'Notes' but not in 'Notepad'."""
    return re.search(rf"(?<![a-z0-9]){re.escape(w)}(?:s|es)?(?![a-z0-9])", text) is not None


def find_app(name, strict=False):
    """(window, title) of an open app by its spoken name: every word of the name must be a whole word in the window's
    title, and a match in the app part ('... - WhatsApp') wins over one in a page or document name. strict (closing):
    a page in a browser that merely mentions the name doesn't count. (None, '') if it isn't open."""
    try:
        import apps
        name = apps.MISHEARD.get(apps._n(name), name)  # "cloud" -> claude
    except Exception:
        pass
    words = title_words(name)
    best = (None, "", -1)
    for h, t in app_windows():
        tl = t.lower()
        if all(has_word(w, tl) for w in words):
            score = 2 if all(has_word(w, app_of(t).lower()) for w in words) else 1
            if score == 1 and strict and BROWSER_APP.search(app_of(t)):
                continue  # 'close YouTube' must not close all of Chrome: that's a tab (the brain or the tab commands)
            if score > best[2]:
                best = (h, t, score)
    return best[0], best[1]


def window_op(op, name=""):
    """minimize / maximize / restore / close / front, for an app by name, or (no name) the window you're looking at.
    Returns the app's name, or None when there's no such window. Closing works like its X (it may ask to save)."""
    h, title = find_app(name, strict=op == "close") if name else front_window()
    if not h:
        return None
    if op == "minimize":
        user32.ShowWindow(h, 6)  # SW_MINIMIZE
    elif op == "maximize":
        user32.ShowWindow(h, 3)  # SW_MAXIMIZE
        to_front(h)
    elif op == "restore":
        user32.ShowWindow(h, 9)  # SW_RESTORE
        to_front(h)
    elif op == "close":
        user32.PostMessageW(h, 0x0010, 0, 0)  # WM_CLOSE
    elif op == "front":
        to_front(h)
    else:
        raise ValueError(f"unknown window action {op}")
    return app_of(title)


class _POWER(ctypes.Structure):
    _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte), ("saver", ctypes.c_ubyte),
                ("life", wt.DWORD), ("full", wt.DWORD)]


def battery():
    """{'percent', 'charging', 'minutes_left'} from Windows (instant, offline), or None on a PC without a battery."""
    s = _POWER()
    if not kernel32.GetSystemPowerStatus(ctypes.byref(s)) or s.percent == 255 or s.flag & 128:
        return None
    return {"percent": s.percent, "charging": s.ac == 1, "minutes_left": None if s.life == 0xFFFFFFFF else s.life // 60}


# The programs that show Windows' Start menu and its search box (Windows 11, and 10 from 1903). Not
# ShellExperienceHost: on Windows 11 that's the notifications and quick settings, where typing doesn't belong.
START_HOSTS = {"startmenuexperiencehost.exe", "searchhost.exe", "searchapp.exe", "searchui.exe"}


def start_in_front(wait=1.5):
    """Is Windows' Start menu / search box in front (waiting up to `wait` seconds for it)?"""
    end = time.time() + wait
    while True:
        if _front_process() in START_HOSTS:
            return True
        if time.time() >= end:
            return False
        time.sleep(0.08)


# Asked for again, these start something new (a blank page); the others are simply brought to the front
NEW_EACH_TIME = re.compile(r"\b(?:notepad|word|excel|powerpoint|paint|wordpad|sticky notes)\b", re.I)


def open_visibly(name, app=None, log=lambda *a: None):
    """Open an app the way a person does, on screen: Windows key, type its name, Enter, and it comes to the front.
    app = the Start-menu entry (apps.find). If search doesn't open it in a few seconds, it is launched directly."""
    words = title_words(app["name"] if app else name)
    already = find_window(words)
    if already and not NEW_EACH_TIME.search(app["name"] if app else name):  # it's open: that one, as you left it, not a second one
        to_front(already)
        if user32.GetForegroundWindow() == already:
            return True
    # Type only into Start / Search. If the Windows key didn't open it (Start was open already, so the key closed it, or
    # a full-screen game kept the key), the name would go into the window you're in (a chat), and Enter would send it.
    opened = False
    for _ in range(2):
        press("win")
        if start_in_front(1.5):
            opened = True
            break
    if opened:
        type_text(app["name"] if app else name, delay=0.03)
        time.sleep(0.9)  # let Windows search find it
        if start_in_front(0.1):
            press("enter")
            if bring_to_front(words, wait=5.0 if not already else 1.5):
                return True
        log("open: Windows search didn't open it; starting it directly")
    else:
        log("open: the Start menu didn't come up; starting it directly")
    if start_in_front(0.1):
        press("esc")  # close Start / search (only them: Esc in your own window could cancel what you're doing)
    if app:  # search didn't do it: start it directly, then bring it forward
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app['id']}"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return bring_to_front(words, wait=6.0)
    return False


# The first real video in YouTube's results: not an ad, a Short or a playlist
FIRST_VIDEO = """(() => { for (const r of document.querySelectorAll('ytd-video-renderer')) {
  if (r.closest('ytd-reel-shelf-renderer, ytd-ad-slot-renderer, ytd-promoted-video-renderer, ytd-shelf-renderer[is-shorts]')) continue;
  const a = r.querySelector('a#video-title'); if (a && /\\/watch\\?v=/.test(a.href || '')) return {url: a.href, title: (a.getAttribute('title') || a.textContent || '').trim()}; }
  return null; })()"""
PLAYER = """(() => { const v = document.querySelector('video'); if (!v) return null; const p = document.querySelector('#movie_player') || v;
  const r = p.getBoundingClientRect(); return {paused: v.paused, x: r.left + r.width / 2, y: r.top + r.height / 2}; })()"""


VIDEO = re.compile(r'"videoRenderer":\{"videoId":"([\w-]{11})".{0,6000}?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"')


def first_video(query, timeout=6):
    """The first real video YouTube finds for this ({'url', 'title'}), read from YouTube's own results page as any browser
    gets it (no sign-in, no extension; ads and Shorts are other kinds of entry). None if it can't tell."""
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                                             "(KHTML, like Gecko) Chrome/131.0 Safari/537.36", "Accept-Language": "en"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            html = r.read(4_000_000).decode("utf-8", "replace")
        m = VIDEO.search(html)
        return {"url": "https://www.youtube.com/watch?v=" + m.group(1), "title": json.loads('"' + m.group(2) + '"')} if m else None
    except (OSError, ValueError):
        return None


def _youtube_on_screen(query, log):
    """No Chrome extension: the first video, in your own browser. A YouTube page already in front of you is used (its address
    typed, as you would), so two videos don't play over each other; else a new tab. Its title, or None."""
    v = first_video(query)
    if not v:
        return None
    h = find_window(["youtube"], any_of=True)  # (a page, so "any of": the app's own name is the browser's)
    if h is not None:
        b = ctypes.create_unicode_buffer(300)
        user32.GetWindowTextW(h, b, 300)
        if BROWSER_APP.search(app_of(b.value)):
            to_front(h)
            if type_address(v["url"], b.value):
                log("youtube: playing in your YouTube tab", v["url"][-20:])
                return v["title"]
    os.startfile(v["url"])
    bring_to_front(["chrome", "edge", "brave", "firefox"], wait=4, any_of=True)
    log("youtube: playing in your browser", v["url"][-20:])
    return v["title"]


def play_youtube(query, log=lambda *a: None, page=None):
    """'Play lofi music on YouTube': YouTube's search for it, then its first real video, playing in a tab of your Chrome
    (Pluto's own tab: your others aren't touched). The video's title, or None (then the search results are shown instead)."""
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    own = page is None
    if own:
        b = browser_agent.BRIDGE
        if browser_agent.EXTENSION and b is not None and not b.connected() and browser_agent.launch_chrome():
            for _ in range(16):
                if b.connected():
                    break
                time.sleep(0.5)
        if b is None:  # (no bridge at all: the search results are shown, as before)
            return None
        if not b.connected():  # Chrome not linked: the video itself, in your own browser
            return _youtube_on_screen(query, log)
        page = browser_agent.kept_page("youtube.com")  # the last one Pluto opened: two videos never play over each other
        if page is not None:
            page.call("Page.bringToFront")
            page.goto(url)
        else:
            page = browser_agent.open_tab_in_chrome(url)
        bring_to_front(["chrome"], wait=3)
    else:
        page.goto(url)
    try:
        video = None
        for _ in range(60):  # the results arrive (about 2 s)
            video = page.eval(FIRST_VIDEO)
            if video:
                break
            time.sleep(0.15)
        if not video:
            return None
        page.call("Page.navigate", url=video["url"])
        for _ in range(40):  # it usually starts by itself; if it waits for a click, one click on the video
            time.sleep(0.25)
            p = page.eval(PLAYER)
            if p and not p["paused"]:
                break
            if p and _ > 12:
                for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
                    page.call("Input.dispatchMouseEvent", type=kind, x=p["x"], y=p["y"], button="left", clickCount=1)
                break
        log("youtube: playing", video["url"][-20:])
        return video["title"]
    finally:
        if own:
            browser_agent.keep_page(page)  # Pluto lets go of the tab; it plays on in front of you


FIRST_RESULT = "https://duckduckgo.com/?q=%5C"  # '\\words' opens the first result itself (no results page to click through)


def open_site(name, log=lambda *a: None):
    """Not an installed app: Chrome to the front, search Google for it, click the top result (what a person does).
    Returns what was opened, or None (then Google's results are shown)."""
    b = browser_agent.BRIDGE
    if browser_agent.EXTENSION and b is not None and not b.connected() and browser_agent.launch_chrome():
        for _ in range(16):
            if b.connected():
                break
            time.sleep(0.5)
    if b is not None and not browser_agent.EXTENSION:  # no extension: straight to the top result (DuckDuckGo's "first result" jump)
        os.startfile(FIRST_RESULT + urllib.parse.quote(name))
        bring_to_front(["chrome", "edge", "brave", "firefox"], wait=4, any_of=True)
        return name
    if b is None or not b.connected():
        os.startfile("https://www.google.com/search?q=" + urllib.parse.quote(name))
        bring_to_front(["chrome", "edge", "brave", "firefox"], wait=4, any_of=True)
        return None
    page = browser_agent.open_tab_in_chrome("https://www.google.com")  # Chrome with no window open: opens one first
    bring_to_front(["chrome"], wait=3)
    try:
        for _ in range(30):  # page loaded and the search box is there
            if page.eval("!!document.querySelector('textarea[name=q],input[name=q]') && document.readyState !== 'loading'"):
                break
            time.sleep(0.15)
        page.eval("(document.querySelector('textarea[name=q]') || document.querySelector('input[name=q]')).focus()")
        for ch in name:  # typed letter by letter, so you see it being searched
            page.call("Input.insertText", text=ch)
            time.sleep(0.04)
        time.sleep(0.2)
        page.call("Input.dispatchKeyEvent", type="keyDown", key="Enter", windowsVirtualKeyCode=13, text="\r")
        page.call("Input.dispatchKeyEvent", type="keyUp", key="Enter", windowsVirtualKeyCode=13)
        top = None
        for _ in range(40):  # the first real result (not an ad)
            time.sleep(0.15)
            top = page.eval("""(() => { const h = [...document.querySelectorAll('#search a h3, #rso a h3')][0];
                if (!h) return null; const a = h.closest('a'); a.scrollIntoView({block: 'center'});
                const r = a.getBoundingClientRect(); return {x: r.left + Math.min(r.width / 2, 120), y: r.top + r.height / 2,
                title: h.innerText, url: a.href}; })()""")
            if top:
                break
        if not top:
            return None
        time.sleep(0.4)  # a moment on the results, like a person reading them
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            page.call("Input.dispatchMouseEvent", type=kind, x=top["x"], y=top["y"], button="left", clickCount=1)
            time.sleep(0.05)
        log("opened via Google", top.get("url", "")[:100])
        for _ in range(24):  # on its way there: the address it lands on is how Pluto finds this tab again ("now search for ...")
            time.sleep(0.15)
            try:
                if not page.eval("/(^|\\.)google\\.[a-z.]+$/.test(location.hostname) && location.pathname === '/search'"):
                    break
            except Exception:  # noqa: BLE001  (between two pages)
                pass
        return top.get("title") or name
    finally:
        browser_agent.keep_page(page)  # Pluto lets go of the tab; it stays open in front of you


def show_page(url, host):
    """Show this address where that site is open already: the tab Pluto opened for it; else, with the site's page in front of
    you, that page itself (its address is typed, as you would); else a new tab. True when it's shown."""
    page = browser_agent.kept_page(host)
    if page is not None:
        try:
            page.call("Page.bringToFront")
            page.goto(url)
            bring_to_front(["chrome"], wait=2)
            return True
        finally:
            browser_agent.keep_page(page)
    return False


def type_address(url, title):
    """The page in front is the site you asked about: its address bar, the address, Enter. False if you've since turned to
    something else, so nothing is ever typed into another window."""
    h, now = front_window()
    if h is None or now != title or not BROWSER_APP.search(app_of(now)) or user32.GetForegroundWindow() != h:
        return False
    press("ctrl+l")
    time.sleep(0.25)
    if user32.GetForegroundWindow() != h:
        return False
    type_text(url)
    press("enter")
    return True


# ---- "what's on my screen?" ----
LOOK_PROMPT = ("This is a screenshot of the user's Windows laptop screen right now (active window: {title}). You are Pluto, their "
               "voice assistant, looking at it for them. They say: '{question}'. Answer what they asked about what is on the "
               "screen, like a friend looking over their shoulder: two or three short spoken sentences, natural and warm, "
               "with your honest reaction if they ask what you think. Start with one mood tag in square brackets "
               "(warm, happy, excited, playful, curious, calm, serious, sympathetic, surprised). No markdown.")


def describe(question="What is on my screen?"):
    """Pluto looks at the screen and answers about it (Gemini). None if Gemini can't be reached right now."""
    key = browser_agent.gemini_key()
    if not key:
        return None
    shot, w, h = capture(1280)
    body = {"contents": [{"parts": [{"text": LOOK_PROMPT.format(title=(foreground() or "unknown")[:80], question=question[:300])},
                                    {"inlineData": {"mimeType": "image/png", "data": shot}}]}],
            "generationConfig": {"maxOutputTokens": 300, "temperature": 0.4}}
    for attempt in range(2):  # busy (429/503)? wait a moment and go round again
        for model in browser_agent.quickest_first(browser_agent.MODELS):  # (the quickest lately first: agent.py)
            req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                         data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": key})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    parts = json.load(r)["candidates"][0]["content"]["parts"]
                    # joined as they come: a space in between split words ("[cur ious]", "sur prised") and read them out
                    text = re.sub(r"[*#_`]", "", "".join(p.get("text", "") for p in parts if not p.get("thought"))).strip()
                    if text:
                        return text
            except urllib.error.HTTPError as e:
                if browser_agent.bad_key(e):
                    return None
            except (OSError, KeyError, IndexError, TypeError, ValueError):  # no answer in it (e.g. blocked): next model
                pass
        if attempt == 0:
            time.sleep(3)  # busy: once more after a moment (not again after the last try)
    return None


# ---- the desktop agent ----
NO = {"error": "the user said NO. Do not try this action again; continue without it or call done."}

# ---- PowerShell safety (checked in code, not left to the model) ----
# Never run: security/system internals, passwords and keys, hidden or downloaded code.
CMD_BLOCK = re.compile(
    r"""(^|[\s'"])-e(c|n(c(o(d(e(d(c(o(m(m(a(n(d)?)?)?)?)?)?)?)?)?)?)?)?)?[\s:'"]|"""  # -EncodedCommand, any short form
    r"frombase64|invoke-expression|\biex\b|downloadstring|downloadfile|invoke-webrequest|\biwr\b|"
    r"invoke-restmethod|\birm\b|start-bitstransfer|\bcurl\b|\bwget\b|certutil|bitsadmin|mppreference|defender|firewall|"
    r"advfirewall|bcdedit|vssadmin|wbadmin|diskpart|cipher\s+/w|format-volume|\bformat\s+[a-z]:|clear-disk|initialize-disk|"
    r"remove-partition|set-executionpolicy|\breg(\.exe)?\s+(add|delete|import)|-itemproperty|\bnet(\.exe)?\s+(user|localgroup)|"
    r"takeown|icacls|cmdkey|get-credential|securestring|lsass|mimikatz|schtasks|register-scheduledtask|new-service|"
    r"\bsc(\.exe)?\s+(create|config|delete)|set-service|uac|enablelua|"
    r"login data|cookies|local state|\.ssh|id_rsa|\.pem\b|\.env\b|credential|wallet|gemini_key|control_token|config\.js|"
    r"passwords?\b|passwd|\bsecrets?\b|\.kdbx|\.pfx|\.ppk|id_ed25519|\.aws\b|\.npmrc|consolehost_history|historysavepath|"
    r"private_words|user data[\\/]|"  # (an app's 'User Data' folder is a browser's saved logins and history)
    r"\bhklm:|hkey_local_machine", re.I)
# Looks like reading, but it can send something out of the laptop (and your Windows sign-in with it): another computer's
# shared folder, or a command aimed at another computer. Slashes after a letter or ':' are ordinary paths and web links.
NET_PATH = re.compile(r"(?<![:\w\\/])(\\\\|//)(?=['\"\w.$\[?])")
OTHER_PC = re.compile(r"-(computer(name)?|cn|cimsession)\b|\b(systeminfo|tasklist)(\.exe)?\b.*\s/s\s", re.I)
# Environment variables and the clipboard can hold keys and passwords (but $env:USERPROFILE in a path is fine)
HOLDS_KEYS = re.compile(r"(?<!\$)\benv:|\$\{?env:\w*(key|token|secret|pass|pwd|auth)\w*|get-clipboard|\bgcb\b", re.I)
ASKS_HOST = re.compile(r"^(ping|nslookup|test-(net)?connection|resolve-dnsname)(\.exe)?\b", re.I)
KNOWN_HOST = re.compile(r"(www\.)?(google|bing|microsoft|cloudflare|github)\.com|localhost|8\.8\.[48]\.[48]|1\.1\.1\.1|1\.0\.0\.1|"
                        r"(127|10|192\.168)(\.\d{1,3}){2,3}", re.I)
# '... | % Delete' runs Delete on every file: only these plain details are just reading
PLAIN_DETAIL = re.compile(r"(full)?name|basename|extension|length|path|id|processname|displayname|status|count|value|key|"
                          r"directory(name)?|(lastwrite|creation)time|(mainwindow)?title", re.I)
READ_VERBS = re.compile(r"^(get|test|select|where|sort|measure|format|compare|resolve|split|join|group|convertto|convertfrom|"
                        r"foreach|write-output|out-string)\b", re.I)
READ_WORDS = {"ls", "dir", "gci", "cat", "gc", "type", "pwd", "echo", "whoami", "hostname", "ipconfig", "systeminfo",
              "tasklist", "findstr", "netstat", "ping", "nslookup", "where.exe", "%", "?", "select", "sort", "measure", "gps",
              "gsv", "gwmi", "gcim", "write-host", "true", "false", "null", "if", "else", "foreach",
              "cd", "set-location", "sl", "push-location", "pushd", "pop-location", "popd", "chdir"}  # only moves the shell
SAFE_METHODS = re.compile(r"\.(tostring|trim|trimend|trimstart|split|replace|substring|tolower|toupper|contains|startswith|"
                          r"endswith|indexof|padleft|padright|getvalue|count|length)\s*\(", re.I)
# .NET that only computes or looks (19 Dec: '[math]::Round' made "how much space is on C?" wait for a yes)
SAFE_STATIC = re.compile(r"\[(?:system\.)?math\]::(?:round|floor|ceiling|truncate|abs|min|max|pow|sqrt)\s*\(|"
                         r"\[(?:system\.)?environment\]::(?:getfolderpath\s*\(|machinename\b|username\b|osversion\b|processorcount\b)", re.I)


def _reads(seg):
    w = re.match(r"[\w.%?-]+", seg)
    return bool(w) and ((READ_VERBS.match(w.group(0)) is not None and "." not in w.group(0)) or w.group(0).lower() in READ_WORDS)  # ('format.com' isn't Format-Table)


# Changes that are fine without a second yes when the task plainly asks for them: (command names, task words or None)
EASY_CHANGES = [
    (r"start-process|start|saps", None),  # opening an app, a file or a page: as harmless as open_item
    (r"new-item|ni|mkdir|md", r"\b(create|make|new|add)\b"),
    (r"copy-item|copy|cp|cpi", r"\bcop(y|ies)\b|\bduplicate\b"),
    (r"move-item|move|mv|mi", r"\b(move|put)\b"),
    (r"rename-item|ren|rni", r"\brename\b"),
    (r"stop-process|kill|spps", r"\b(close|quit|exit|kill|stop|end|shut)\b"),
]
SCRIPTS = re.compile(r"\.(ps1|bat|cmd|vbs|js|msi|scr|reg)\b|-verb\s+runas|runas", re.I)
# 'start powershell -c ...' or 'start setup.exe' runs whatever comes with it: not "just opening", so a person decides
LAUNCHES_CODE = re.compile(r"\.(exe|com|lnk|hta|msix|appx|vbe|jse|wsf|py|pyw)\b|\b(powershell|pwsh|cmd|wscript|cscript|"
                           r"mshta|rundll32|regsvr32|msiexec|bash|wsl|python[w\d.]*|py|node|wmic|forfiles|conhost)\b", re.I)


def asked_change(cmd, task):
    """A command that changes something, but only what the task plainly asked for: open something, create, copy, move or
    rename, or close an app the task names. Deleting, settings, installs, scripts and anything else still ask."""
    c = cmd.strip()
    if not c or CMD_BLOCK.search(c) or SCRIPTS.search(c) or re.search(r"[{}()>]|::|`|\$\w+\s*=|\$\(", c):
        return False  # anything clever (script blocks, variables, .NET, redirects) is judged by a person
    if NET_PATH.search(c) or re.search(r"https?://\S*\$", c) or re.search(r"\s-force\b", c, re.I):  # (-Force writes over a file that's there)
        return False  # another computer's folder, or a web link with something from this laptop put into it
    changed = False
    for seg in re.split(r"\|\||&&|[|;\n]", c):
        seg = seg.strip()
        if not seg or _reads(seg):
            continue
        verb = re.match(r"[\w.-]+", seg)
        verb = verb.group(0).lower() if verb else ""
        rule = next((words for names, words in EASY_CHANGES if re.fullmatch(names, verb)), "no")
        if rule == "no" or (rule and not re.search(rule, task, re.I)):
            return False
        if verb in ("start-process", "start", "saps") and LAUNCHES_CODE.search(re.sub(r"https?://\S+", "", seg)):
            return False  # a web link is fine; a shell, a script host or a program file is not
        if verb in ("start-process", "start", "saps") and (re.search(r"-(?:args|argumentlist|a)\w*\b", seg, re.I) or re.search(
                r"\b(?:shutdown|winget|robocopy|netsh|reg|sc|net|taskkill|format|diskpart|logoff|del|rmdir|schtasks|msedge|chrome)\b(?!\.\w)\s+\S", seg, re.I)):
            return False  # a program with instructions ('Start-Process shutdown /s') does more than open
        if verb in ("stop-process", "kill", "spps"):  # only apps the task names ("close Chrome completely")
            names = re.findall(r"(?:-name\s+|get-process\s+|gps\s+)['\"]?([\w .-]+?)['\"]?(?:\s|$|,)", c, re.I)
            if not names or not all(n.lower().strip() in task.lower() for n in names):
                return False
        changed = True
    return changed


def command_risk(cmd):
    """'block' (never run), 'ask' (may change something: the user must say yes) or 'read' (only looks).

    Every command in it (after | ; && ( { ...) must be a known read-only one, or the user is asked."""
    c = cmd.strip()
    if not c or CMD_BLOCK.search(c):
        return "block"
    c2 = re.sub(r"\d?>\s*\$null", "", c, flags=re.I)  # '2>$null' only hides errors
    c3 = SAFE_STATIC.sub("(", c2)  # (pure maths and folder look-ups read as plain brackets)
    if re.search(r"(?<![-<>=!])>|::|\$env:\w+\s*=", c3, re.I):
        return "ask"  # writes a file, calls .NET directly, or changes an environment variable
    if re.search(r"\.\w+\s*\(", SAFE_METHODS.sub("", c2)) or re.search(r"""\.\s*(['"][^'"]*['"]|\$\w+)\s*\(""", c2):
        return "ask"  # .NET method calls can change things (e.g. .Delete(), also written .'Delete'() or .$name())
    if NET_PATH.search(c2) or OTHER_PC.search(c2) or HOLDS_KEYS.search(c2):
        return "ask"  # it could reach another computer, or read keys: 10 Dec, these all counted as "only looking"
    for seg in re.split(r"\|\||&&|[|;\n{}()]", c3):
        seg = seg.strip()
        if not seg or seg[0] in "'\"-" or seg[0].isdigit() or re.match(r"\.[A-Za-z]", seg):
            continue  # a value, a parameter, or a property like ).Count  (but '.\script.ps1' still asks)
        if seg.startswith("$"):  # $x = <command>, or an expression like $_.Length -gt 1MB
            m = re.match(r"^\$[\w:]+\s*=\s*(.*)$", seg)
            rhs = m.group(1).strip() if m else ""
            if rhs and rhs[0] not in "$'\"@[" and not rhs[0].isdigit() and not _reads(rhs):
                return "ask"
            continue
        if not _reads(seg) or _acts(seg):
            return "ask"
    return "read"


def _acts(seg):
    """A command on the reading list, used in a way that isn't reading: '| % Delete' / '| ForEach-Object Kill' does that
    to every item, and looking up a made-up web address can carry something from this laptop out with it."""
    m = re.match(r"(?:foreach-object|foreach|%)(?:\s+(.*))?$", seg, re.I | re.S)
    if m:
        rest = re.sub(r"-(process|begin|end|parallel|throttlelimit\s+\d+)\b", "", m.group(1) or "", flags=re.I).strip()
        return bool(rest) and not PLAIN_DETAIL.fullmatch(rest)
    if ASKS_HOST.match(seg):
        hosts = [w.strip("'\"") for w in seg.split()[1:] if not w.startswith("-") and not w.isdigit()]
        return not all(KNOWN_HOST.fullmatch(h) for h in hosts)
    return False


WARM_SHELL = False  # Pluto sets it: commands go to a PowerShell that stays started (instant.Warm)


def run_powershell(cmd, timeout=60, cancel=None, cwd=None, env=None):
    """Run it hidden; returns its output (last 4000 characters) for the agent. cancel: you said stop. What it prints goes to
    files, not pipes: a program it starts keeps a pipe open, and Pluto waited for that program to be closed (11 Dec).
    With WARM_SHELL (Pluto turns it on), a PowerShell kept running does it: 0.37 s quicker each time (19 Dec)."""
    if WARM_SHELL and cwd is None and env is None:
        import instant
        r = instant.WARM.run(cmd, timeout=timeout, cancel=cancel)
        if r is not None:
            return r
    nowin = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
        p = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + cmd],
                             stdout=out_f, stderr=err_f, stdin=subprocess.DEVNULL, creationflags=nowin, cwd=cwd, env=env)
        end = time.time() + timeout
        while p.poll() is None and time.time() < end and not (cancel is not None and cancel.is_set()):
            time.sleep(0.05)
        if p.poll() is None:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=nowin)  # it, and what it started
            stopped = cancel is not None and cancel.is_set()
            return {"error": "you stopped it" if stopped else f"the command took longer than {timeout} s and was stopped"}

        def text(f):
            f.seek(0)
            return f.read()[-40000:].decode("utf-8", "replace").strip()
        out, err = text(out_f), text(err_f)
    if err:
        out += "\nERRORS:\n" + err
    return {"exit_code": p.returncode, "output": out[-4000:] or "(no output)"}


RUNS_CODE = re.compile(r"\.(exe|bat|cmd|ps1|vbs|vbe|js|jse|wsf|msi|msix|appx|scr|com|lnk|hta|reg|py|pyw|jar|url|cpl|msc)$", re.I)


def runs_commands():
    """Is the window in front one where Enter runs what was typed (a terminal, the Run box)?"""
    return _front_process() in ("windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe", "conhost.exe", "openconsole.exe") or foreground().strip() == "Run"




SCREEN = threading.RLock()  # the mouse and keyboard: one job at a time


def cursor():
    """Where the mouse is now, in screen pixels."""
    p = wt.POINT()
    return (p.x, p.y) if user32.GetCursorPos(ctypes.byref(p)) else None


own_esc = [0.0]  # until when an Esc is Pluto's own (it presses the key itself sometimes)


def esc_down():
    """Is Esc held down by you right now?"""
    return bool(user32.GetAsyncKeyState(0x1B) & 0x8000) and time.time() > own_esc[0]


def open_path(target):
    """Open a file, folder, website or Settings page the way a double-click does."""
    os.startfile(target)


import deskagent  # noqa: E402  (the agent itself, its rules and its actions: the same on Windows and on a Mac)
from deskagent import DESK_DECLS, DESK_RULES, PRESSED, SECURITY, TEXT_BOXES  # noqa: E402,F401
DesktopAgent = deskagent.make(sys.modules[__name__])
