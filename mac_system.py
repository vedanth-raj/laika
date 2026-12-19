"""Pluto on a Mac: the Mac's versions of four Windows-only parts. onmac.py puts this module in place of each of them:

  micguard  (is another app using the mic? a call: Pluto goes quiet)   -> asked of macOS (14 and newer), else Zoom and FaceTime
  overlay   (the glowing screen edge and the "Ask Pluto" bar)          -> mac_ui.py
  uia       (the controls inside an app's window)                      -> the Accessibility tree (mac_parts.py)
  ocr       (reading text on the screen)                               -> Apple's Vision, on this Mac (mac_parts.py)

Without PyObjC (setup installs it) they do nothing, or say they can't tell: Pluto still talks and works in the browser.
"""
import re
import subprocess

import mac_parts

# ---- micguard ----
SCREEN_OFF = ("plugged", "always", "never")
CALL_PROCESSES = {"CptHost": "Zoom", "FaceTimeNotificationCenterService": ""}  # Zoom runs CptHost only while in a meeting


def _running():
    try:
        out = subprocess.run(["ps", "-axco", "comm"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return set()
    return {line.strip() for line in out.splitlines() if line.strip()}


def users():
    """Apps using the mic right now (a call, a meeting). macOS says which from 14 on; before that, the ones that show it."""
    told = mac_parts.mic_users()
    if told is not None:
        return told
    running = _running()
    out = [name for proc, name in CALL_PROCESSES.items() if name and proc in running]
    if "FaceTime" in running and _facetime_call():
        out.append("FaceTime")
    return out


def _facetime_call():
    try:
        r = subprocess.run(["osascript", "-e", 'tell application "System Events" to tell process "FaceTime" to count (windows whose name contains "with")'],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() not in ("", "0")
    except (OSError, subprocess.TimeoutExpired):
        return False


def watch_power():
    """(Windows tells Pluto when the screen goes off; a Mac is asked when it matters.)"""


def screen_is_off():
    return mac_parts.screen_asleep()


def resting(choice="plugged"):
    """Should the mic be closed now because the screen is off? (choice: one of SCREEN_OFF)"""
    if choice == "always" or not screen_is_off() or mac_parts.idle_seconds() < 5:
        return False
    return choice == "never" or mac_parts.on_battery()


# ---- overlay ----
class _NoOverlay:
    """Nothing drawn (PyObjC is missing): Pluto still talks, and shows what it's doing in Pluto Control."""
    def __init__(self):
        self.mic_level, self.frames, self.light = 0.0, 0, False

    def start(self):
        pass

    def show(self, state, text=""):
        pass

    def hide(self, after=0.0):
        pass

    def level(self, rms):
        self.mic_level = max(self.mic_level, min(1.0, rms * 12))

    def eyes(self, text=""):
        pass  # (a Mac also shows its own lights while the camera is on or the screen is being recorded)

    def point(self, x, y, label="", seconds=4.0):
        pass

    def close(self):
        pass


try:
    from mac_ui import Overlay
except Exception:  # noqa: BLE001  (no PyObjC, or no screen to draw on)
    Overlay = _NoOverlay


# ---- uia ----
def _osa(script):
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=6)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def window_rect(h):
    """(left, top, right, bottom) of a window ((app, index) on a Mac)."""
    told = mac_parts.window_rect(h)
    if told:
        return told
    try:
        app, idx = h
    except (TypeError, ValueError):
        return 0, 0, 0, 0
    name = '"' + str(app).replace("\\", "\\\\").replace('"', '\\"') + '"'
    got = _osa(f"tell application \"System Events\" to tell process {name} to get (position of window {int(idx)}) & (size of window {int(idx)})")
    nums = [int(float(n)) for n in re.findall(r"-?\d+(?:\.\d+)?", got)]
    if len(nums) < 4:
        return 0, 0, 0, 0
    x, y, w, hgt = nums[:4]
    return x, y, x + w, y + hgt


def controls(h, limit=90):
    """What you can click or type into in the window in front (the same list as on Windows)."""
    return mac_parts.items(limit=limit)


def window_items(h, limit=60):
    return controls(h, limit)


def at(items, x, y):
    """The smallest control under this point of the screen, or None."""
    under = [c for c in items if c["x"] <= x <= c["x"] + c["w"] and c["y"] <= y <= c["y"] + c["h"]]
    return min(under, key=lambda c: c["w"] * c["h"]) if under else None


def typing_secret():
    """Is the cursor in a password box? (macOS calls those secure text fields.)"""
    told = mac_parts.secret_state()
    if told is not None:
        return told
    got = _osa('tell application "System Events" to get subrole of (value of attribute "AXFocusedUIElement" of '
               '(first application process whose frontmost is true))')
    return got == "AXSecureTextField"


def secret_state():
    """Like typing_secret(), but None when macOS didn't answer (Pluto isn't allowed to ask System Events): Pluto's eyes
    then keep the screen hidden rather than guess."""
    told = mac_parts.secret_state()
    if told is not None:
        return told
    got = _osa('tell application "System Events" to get subrole of (value of attribute "AXFocusedUIElement" of '
               '(first application process whose frontmost is true))')
    return got == "AXSecureTextField" if got else None


def describe(items):
    """The list as the AI reads it: one line each, '[12] Button "Send"'."""
    kinds = {"Edit": "Box", "ListItem": "Item", "TabItem": "Tab", "Hyperlink": "Link", "CheckBox": "Checkbox"}
    return "\n".join(f'[{c["n"]}] {kinds.get(c["kind"], c["kind"])} "{c["name"]}"' + (f' ({c["state"]})' if c["state"] else "") for c in items)


def centre(c):
    """Where to click it. (A checkbox's own place can be much wider than the box and its words, and a click beside them does
    nothing on a Mac: so on the box itself.)"""
    if c["kind"] in ("CheckBox", "RadioButton"):
        return c["x"] + min(10, c["w"] / 2), c["y"] + c["h"] / 2
    return _middle(c)


def _middle(c):
    if isinstance(c, dict) and {"x", "y", "w", "h"} <= set(c):
        return c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
    return None


def find(items, words, kinds=None):
    return None


class _Reader:
    """(On Windows a helper program answers this; a Mac is asked directly.)"""
    def read(self, *a, **k):
        return {"ok": True, "items": []}

    def focus(self):
        return {"secret": typing_secret()}


READER = _Reader()


# ---- ocr ----
def read(rect, timeout=8.0):
    """The text lines in this part of the screen, with boxes in screen points (what clicks use)."""
    return mac_parts.read(rect, timeout)
