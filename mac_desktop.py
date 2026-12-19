"""Pluto on a Mac: what desktop.py does on Windows (windows, keys, typing, clicks, screenshots), done the Mac's own way.

onmac.py puts this in place of desktop.py on a Mac, so every "import desktop" gets it. It uses only what every Mac has:
System Events (AppleScript, for windows, keys and typing), CoreGraphics (for the mouse) and screencapture / sips (for
screenshots). The first time, macOS asks you to allow Pluto to control your computer (Accessibility) and to record the
screen (Screen Recording): Pluto can't do these things until you say yes in System Settings > Privacy & Security.

The agent that works inside other apps step by step is the same one as on Windows (deskagent.py); the buttons and boxes of
a window come from the Mac's Accessibility tree (mac_parts.py). Commands run in zsh, and only ones that just look run
without asking (command_risk below).
"""
import base64
import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

import agent as browser_agent
import deskagent
import mac_parts
import uia

NO = {"error": "the user said NO. Do not try this action again; continue without it or call done."}
BROWSER_APP = re.compile(r"chrome|edge|firefox|brave|opera|vivaldi|\barc\b|safari|browser", re.I)
GENERIC = {"microsoft", "google", "desktop", "app", "the", "for", "windows", "studio", "and", "apple"}
NOT_APPS = {"Pluto", "Python", "Dock", "SystemUIServer", "Control Centre", "Control Center", "Notification Centre", "Notification Center"}
SCREEN = threading.RLock()


# ---- AppleScript ----
def _q(s):
    """A string for AppleScript, safely quoted (a quote or backslash in a name can't end it early)."""
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def osa(script, timeout=8):
    """Run AppleScript; its result as text, or '' (not allowed yet, or it failed)."""
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


WINDOWS_SCRIPT = """set out to ""
tell application "System Events"
  set fp to ""
  try
    set fp to name of first application process whose frontmost is true
  end try
  repeat with p in (application processes whose visible is true)
    set pn to name of p
    try
      set i to 0
      repeat with w in windows of p
        set i to i + 1
        set mini to false
        try
          set mini to value of attribute "AXMinimized" of w
        end try
        set wn to ""
        try
          set wn to name of w as text
        end try
        set out to out & pn & tab & i & tab & wn & tab & mini & tab & (pn is fp) & linefeed
      end repeat
    end try
  end repeat
end tell
return out"""


def _windows():
    """[(app, index, title shown, minimised, in front)], the app in front first."""
    told = mac_parts.windows()
    if told is not None:
        return [(a, i, f"{t} - {a}" if t and t != a else a, mini, front) for a, i, t, mini, front in told]
    rows = []
    for line in osa(WINDOWS_SCRIPT).splitlines():
        parts = line.split("\t")
        if len(parts) < 5 or parts[0] in NOT_APPS or parts[0].startswith("Pluto"):
            continue
        app, idx, name = parts[0], int(parts[1]) if parts[1].isdigit() else 1, parts[2]
        name = "" if name == "missing value" else name
        title = f"{name} - {app}" if name and name != app else app
        rows.append((app, idx, title, parts[3] == "true", parts[4] == "true"))
    rows.sort(key=lambda r: not r[4])
    return rows


def not_allowed():
    """What to say while your Mac doesn't let Pluto click, type and work windows yet ('' when it does). Opens the right page too."""
    if mac_parts._frameworks() is None or mac_parts.trusted():
        return ""
    subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"], capture_output=True)
    return "[sympathetic] Your Mac doesn't let me do that yet. I've opened the right page in System Settings: switch Pluto on there, then ask me again."


def app_windows():
    """((app, index), title) of the open app windows, the app in front first (Pluto's own left out)."""
    return [((a, i), t) for a, i, t, _m, _f in _windows()]


def open_windows():
    return [t for _h, t in app_windows()][:20]


def front_window():
    """(window, title) of the app you're looking at, or (None, '')."""
    rows = _windows()
    for a, i, t, mini, front in rows:
        if front and not mini:
            return (a, i), t
    for a, i, t, mini, _front in rows:
        if not mini:
            return (a, i), t
    return None, ""


def foreground():
    return front_window()[1]


def window_list():
    """[(title, program, in front)] of the open app windows: for knowing which app you're in (place.py)."""
    here, rows = front_window()[0], _windows()
    return [(t, "", (a, i) == here) for a, i, t, _m, _f in rows[:20]]


class _User32:
    """What other parts of Pluto ask Windows' user32 for (agent.py: which window is in front)."""
    @staticmethod
    def GetForegroundWindow():  # noqa: N802
        return front_window()[0]


user32 = _User32()


def app_of(title):
    """'Inbox - Gmail - Google Chrome' -> 'Google Chrome'."""
    return (title or "").rsplit(" - ", 1)[-1].strip()[:40] or "that window"


def app_names():
    """The apps you have open, the one in front first (never page, chat or document titles)."""
    out = []
    for a, _i, _t, _m, _f in _windows():
        if a not in out:
            out.append(a)
    return out[:12]


def title_words(name):
    words = [w for w in re.findall(r"[a-z0-9]+", (name or "").lower()) if len(w) >= 3 and w not in GENERIC]
    return words or [(name or "").lower()]


def has_word(w, text):
    return re.search(rf"(?<![a-z0-9]){re.escape(w)}(?:s|es)?(?![a-z0-9])", text) is not None


def _names(words, title, any_of=False):
    t = title.lower()
    if any_of:
        return any(has_word(w, t) for w in words)
    app = app_of(t)
    return all(has_word(w, t) for w in words) and not (BROWSER_APP.search(app) and not all(has_word(w, app) for w in words))


def find_window(words, any_of=False):
    for h, t in app_windows():
        if _names(words, t, any_of):
            return h
    return None


def find_app(name, strict=False):
    """(window, title) of an open app by its spoken name, or (None, '') if it isn't open."""
    try:
        import apps
        name = apps.MISHEARD.get(apps._n(name), name)
    except Exception:
        pass
    words = title_words(name)
    best = (None, "", -1)
    for h, t in app_windows():
        tl = t.lower()
        if all(has_word(w, tl) for w in words):
            score = 2 if all(has_word(w, app_of(t).lower()) for w in words) else 1
            if score == 1 and strict and BROWSER_APP.search(app_of(t)):
                continue
            if score > best[2]:
                best = (h, t, score)
    return best[0], best[1]


def to_front(h):
    """Restore the window if it's minimised and bring its app to the front."""
    if not h:
        return
    app, idx = h
    if mac_parts.window_op("front", h):
        time.sleep(0.15)
        return
    osa(f"""tell application "System Events" to tell process {_q(app)}
  set frontmost to true
  try
    set value of attribute "AXMinimized" of window {int(idx)} to false
  end try
  try
    perform action "AXRaise" of window {int(idx)}
  end try
end tell""")
    time.sleep(0.15)


def bring_to_front(words, wait=0.0, any_of=False):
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


def _button(h, subrole):
    app, idx = h
    if subrole == "AXCloseButton" and mac_parts.window_op("close", h):
        return True
    return osa(f"""tell application "System Events" to tell process {_q(app)}
  click (first button of window {int(idx)} whose subrole is "{subrole}")
end tell""") is not None


def close_window(name):
    h, _t = find_app(name, strict=True)
    if not h:
        return False
    _button(h, "AXCloseButton")
    return True


def window_op(op, name=""):
    """minimize / maximize / restore / close / front, for an app by name or the window in front. Its app's name, or None."""
    h, title = find_app(name, strict=op == "close") if name else front_window()
    if not h:
        return None
    app, idx = h
    if op in ("minimize", "maximize") and mac_parts.window_op(op, h):
        pass
    elif op == "minimize":
        osa(f'tell application "System Events" to tell process {_q(app)} to set value of attribute "AXMinimized" of window {int(idx)} to true')
    elif op == "maximize":
        w, hgt = screen_size()
        osa(f"""tell application "System Events" to tell process {_q(app)}
  set position of window {int(idx)} to {{0, 25}}
  set size of window {int(idx)} to {{{w}, {hgt - 25}}}
end tell""")
    elif op == "close":
        _button(h, "AXCloseButton")
    else:  # restore, front
        to_front(h)
    return app_of(title)


# ---- keys and typing (System Events) ----
KEY_CODES = {"enter": 36, "return": 36, "tab": 48, "space": 49, "backspace": 51, "delete": 117, "del": 117, "escape": 53, "esc": 53,
             "left": 123, "right": 124, "down": 125, "up": 126, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
             "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111}
# Windows shortcuts the rest of Pluto uses, as a Mac does them (Ctrl is Cmd for app shortcuts; Chrome's back is Cmd+[)
SAME_AS = {"alt+left": "cmd+[", "alt+right": "cmd+]", "f5": "cmd+r", "ctrl+f5": "cmd+shift+r", "alt+f4": "cmd+w", "win+d": "f11",
           "ctrl+tab": "ctrl+tab", "ctrl+shift+tab": "ctrl+shift+tab", "win+up": "", "win+down": "cmd+m"}
MEDIA = {"volumeup", "volumedown", "volumemute", "playpause", "nexttrack", "prevtrack"}


def press(combo):
    """Press keys like 'ctrl+w', 'enter', 'ctrl+shift+t' (Windows names; the Mac's own shortcut is pressed)."""
    combo = SAME_AS.get(combo.lower().replace(" ", ""), combo.lower().replace(" ", ""))
    if not combo:
        return
    if combo in MEDIA:
        return media(combo)
    parts = combo.split("+")
    key, mods = parts[-1], parts[:-1]
    tab_switch = key == "tab" and "ctrl" in mods  # (Ctrl+Tab is the same on a Mac; Cmd+Tab would switch apps)
    names = {"ctrl": "control down" if tab_switch else "command down", "cmd": "command down", "win": "command down",
             "shift": "shift down", "alt": "option down", "option": "option down"}
    using = ", ".join(dict.fromkeys(names[m] for m in mods if m in names))
    using = f" using {{{using}}}" if using else ""
    if key in KEY_CODES and mac_parts.press(KEY_CODES[key], shift="shift" in mods, ctrl=tab_switch, option="alt" in mods or "option" in mods,
                                            cmd=any(m in mods for m in ("ctrl", "cmd", "win")) and not tab_switch):
        pass
    elif key in KEY_CODES:
        osa(f'tell application "System Events" to key code {KEY_CODES[key]}{using}')
    elif len(key) == 1 and key in mac_parts.KEYS_HERE and mac_parts.press(mac_parts.KEYS_HERE[key], shift="shift" in mods, option="alt" in mods or "option" in mods,
                                                                         cmd=any(m in mods for m in ("ctrl", "cmd", "win"))):
        pass
    elif len(key) == 1 or key in ("[", "]"):
        osa(f'tell application "System Events" to keystroke {_q(key)}{using}')


def type_text(text, delay=0.004, newline="enter"):
    """Type it into what's in front. A new line is Return (or Shift+Return in a chat, where Return sends)."""
    lines = str(text).split("\n")
    for n, line in enumerate(lines):
        done = mac_parts.type_text(line)
        for i in range(0, 0 if done else len(line), 200):
            osa(f'tell application "System Events" to keystroke {_q(line[i:i + 200])}', timeout=30)
        if n < len(lines) - 1:
            press("shift+enter" if newline == "shift+enter" else "enter")


# ---- the mouse (CoreGraphics) ----
_CG = {}


def _cg():
    if not _CG:
        lib = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")

        class Point(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]
        lib.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        lib.CGEventCreateMouseEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32, Point, ctypes.c_uint32]
        lib.CGEventCreateScrollWheelEvent.restype = ctypes.c_void_p
        lib.CGEventCreateScrollWheelEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_int32]
        lib.CGEventSetIntegerValueField.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int64]
        lib.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        lib.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        lib.CFRelease.argtypes = [ctypes.c_void_p]
        lib.CGMainDisplayID.restype = ctypes.c_uint32
        lib.CGDisplayPixelsWide.restype = lib.CGDisplayPixelsHigh.restype = ctypes.c_size_t
        lib.CGDisplayPixelsWide.argtypes = lib.CGDisplayPixelsHigh.argtypes = [ctypes.c_uint32]
        _CG.update(lib=lib, Point=Point)
    return _CG["lib"], _CG["Point"]


def _post(kind, x, y, button=0, clicks=1):
    lib, Point = _cg()
    e = lib.CGEventCreateMouseEvent(None, kind, Point(float(x), float(y)), button)
    if clicks > 1:
        lib.CGEventSetIntegerValueField(e, 1, clicks)  # kCGMouseEventClickState
    lib.CGEventSetFlags(e, 0)  # (you may still be holding the talk key: a click with Control held is a right click on a Mac)
    lib.CGEventPost(0, e)  # kCGHIDEventTap
    lib.CFRelease(e)


def screen_size():
    """The main screen's size in points (what clicks are measured in)."""
    lib, _ = _cg()
    d = lib.CGMainDisplayID()
    return int(lib.CGDisplayPixelsWide(d)), int(lib.CGDisplayPixelsHigh(d))


def move(x, y):
    _post(5, x, y)  # kCGEventMouseMoved


def click(x, y, button="left", double=False):
    down, up, b = (3, 4, 1) if button == "right" else (1, 2, 0)
    mac_parts.wake_window(x, y)
    move(x, y)
    time.sleep(0.03)
    for n in ((1, 2) if double else (1,)):
        _post(down, x, y, b, n)
        _post(up, x, y, b, n)
        time.sleep(0.05)


def scroll(amount):
    lib, _ = _cg()
    e = lib.CGEventCreateScrollWheelEvent(None, 1, 1, int(amount))  # kCGScrollEventUnitLine
    lib.CGEventPost(0, e)
    lib.CFRelease(e)


# ---- the screen ----
def capture(max_w=1280):
    """The whole screen -> (png_base64, width, height), scaled to at most max_w wide (screencapture, then sips)."""
    w, h = screen_size()
    nw = min(max_w, w)
    nh = int(h * nw / w)
    path = os.path.join(tempfile.gettempdir(), f"pluto_screen_{os.getpid()}.png")
    try:
        subprocess.run(["screencapture", "-x", "-t", "png", path], capture_output=True, timeout=15)
        subprocess.run(["sips", "-z", str(nh), str(nw), path], capture_output=True, timeout=15)
        with open(path, "rb") as f:
            data = f.read()
    except (OSError, subprocess.TimeoutExpired) as e:
        raise OSError("the Mac didn't let Pluto take a screenshot (allow it in System Settings > Privacy & Security > Screen Recording)") from e
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if not data:
        raise OSError("the Mac didn't let Pluto take a screenshot (allow it in System Settings > Privacy & Security > Screen Recording)")
    return base64.b64encode(data).decode(), nw, nh


def screen_locked():
    """True while the Mac shows its lock screen."""
    try:
        out = subprocess.run(["ioreg", "-n", "Root", "-d1"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return bool(re.search(r'"CGSSessionScreenIsLocked"\s*=\s*Yes', out))


def battery():
    """{'percent', 'charging', 'minutes_left'}, or None on a Mac without a battery (pmset)."""
    try:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"(\d+)%;\s*([^;]+);\s*(?:(\d+):(\d+) remaining)?", out)
    if not m:
        return None
    left = int(m.group(3)) * 60 + int(m.group(4)) if m.group(3) else None
    return {"percent": int(m.group(1)), "charging": "AC Power" in out or m.group(2).strip() in ("charging", "charged", "finishing charge"),
            "minutes_left": left}


LOOK_PROMPT = ("This is a screenshot of the user's Mac screen right now (active window: {title}). You are Pluto, their "
               "voice assistant, looking at it for them. They say: '{question}'. Answer what they asked about what is on the "
               "screen, like a friend looking over their shoulder: two or three short spoken sentences, natural and warm, "
               "with your honest reaction if they ask what you think. Start with one mood tag in square brackets "
               "(warm, happy, excited, playful, curious, calm, serious, sympathetic, surprised). No markdown.")


def describe(question="What is on my screen?"):
    """Pluto looks at the screen and answers about it (Gemini). None if it can't right now."""
    key = browser_agent.gemini_key()
    if not key:
        return None
    try:
        shot, _w, _h = capture(1280)
    except OSError:
        return None
    body = {"contents": [{"parts": [{"text": LOOK_PROMPT.format(title=(foreground() or "unknown")[:80], question=question[:300])},
                                    {"inlineData": {"mimeType": "image/png", "data": shot}}]}],
            "generationConfig": {"maxOutputTokens": 300, "temperature": 0.4}}
    for attempt in range(2):
        for model in browser_agent.quickest_first(browser_agent.MODELS):  # (the quickest lately first: agent.py)
            req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                         data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": key})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    parts = json.load(r)["candidates"][0]["content"]["parts"]
                    text = re.sub(r"[*#_`]", "", "".join(p.get("text", "") for p in parts if not p.get("thought"))).strip()
                    if text:
                        return text
            except urllib.error.HTTPError as e:
                if browser_agent.bad_key(e):
                    return None
            except (OSError, KeyError, IndexError, TypeError, ValueError):
                pass
        if attempt == 0:
            time.sleep(3)
    return None


# ---- websites (the same as on Windows: your Chrome, through Pluto Bridge) ----
FIRST_VIDEO = """(() => { for (const r of document.querySelectorAll('ytd-video-renderer')) {
  if (r.closest('ytd-reel-shelf-renderer, ytd-ad-slot-renderer, ytd-promoted-video-renderer, ytd-shelf-renderer[is-shorts]')) continue;
  const a = r.querySelector('a#video-title'); if (a && /\\/watch\\?v=/.test(a.href || '')) return {url: a.href, title: (a.getAttribute('title') || a.textContent || '').trim()}; }
  return null; })()"""
PLAYER = """(() => { const v = document.querySelector('video'); if (!v) return null; const p = document.querySelector('#movie_player') || v;
  const r = p.getBoundingClientRect(); return {paused: v.paused, x: r.left + r.width / 2, y: r.top + r.height / 2}; })()"""


def _chrome_ready():
    b = browser_agent.BRIDGE
    if browser_agent.EXTENSION and b is not None and not b.connected() and browser_agent.launch_chrome():
        for _ in range(16):
            if b.connected():
                break
            time.sleep(0.5)
    return b is not None and b.connected()


def play_youtube(query, log=lambda *a: None, page=None):
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    own = page is None
    if own:
        if not _chrome_ready():
            return None
        page = browser_agent.open_tab_in_chrome(url)
        bring_to_front(["chrome"], wait=3)
    else:
        page.goto(url)
    try:
        video = None
        for _ in range(60):
            video = page.eval(FIRST_VIDEO)
            if video:
                break
            time.sleep(0.15)
        if not video:
            return None
        page.call("Page.navigate", url=video["url"])
        for i in range(40):
            time.sleep(0.25)
            p = page.eval(PLAYER)
            if p and not p["paused"]:
                break
            if p and i > 12:
                for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
                    page.call("Input.dispatchMouseEvent", type=kind, x=p["x"], y=p["y"], button="left", clickCount=1)
                break
        log("youtube: playing", video["url"][-20:])
        return video["title"]
    finally:
        if own:
            page.release()


def open_site(name, log=lambda *a: None):
    """Not an installed app: Google it in Chrome and open the top result. Its title, or None (Google's results shown)."""
    if not _chrome_ready():
        webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(name))
        return None
    page = browser_agent.open_tab_in_chrome("https://www.google.com/search?q=" + urllib.parse.quote(name))
    bring_to_front(["chrome"], wait=3)
    try:
        top = None
        for _ in range(40):
            time.sleep(0.15)
            top = page.eval("""(() => { const h = [...document.querySelectorAll('#search a h3, #rso a h3')][0];
                if (!h) return null; const a = h.closest('a'); return {title: h.innerText, url: a.href}; })()""")
            if top:
                break
        if not top:
            return None
        page.call("Page.navigate", url=top["url"])
        log("opened via Google", top.get("url", "")[:100])
        return top.get("title") or name
    finally:
        page.release()


def run_powershell(cmd, timeout=60, cancel=None, cwd=None, env=None):
    """On a Mac there's no PowerShell: the command runs in zsh (the Mac's own shell), with the same kind of answer."""
    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
        p = subprocess.Popen(["/bin/zsh", "-c", cmd], stdout=out_f, stderr=err_f, stdin=subprocess.DEVNULL, cwd=cwd, env=env,
                             start_new_session=True)
        end = time.time() + timeout
        while p.poll() is None and time.time() < end and not (cancel is not None and cancel.is_set()):
            time.sleep(0.05)
        if p.poll() is None:
            import signal
            try:
                os.killpg(p.pid, signal.SIGKILL)  # it, and what it started
            except OSError:
                p.kill()
            stopped = cancel is not None and cancel.is_set()
            return {"error": "you stopped it" if stopped else f"the command took longer than {timeout} s and was stopped"}

        def text(f):
            f.seek(0)
            return f.read()[-40000:].decode("utf-8", "replace").strip()
        out, err = text(out_f), text(err_f)
    if err:
        out += "\nERRORS:\n" + err
    return {"exit_code": p.returncode, "output": out[-4000:] or "(no output)"}


def runs_commands():
    return app_of(foreground()) in ("Terminal", "iTerm2", "iTerm", "Warp")


# ---- which commands may run (checked in code, not left to the model) ----
# Never: the Mac's security and system parts, passwords and keys, hidden or downloaded code.
START = r"(?:^|[|;&\n(`]|\b(?:xargs|env|command|nohup|time|builtin|then|do|else)\s(?:\s*-\S+)*)\s*(?:/[\w./]*/)?"  # where a command's name stands
CMD_BLOCK = re.compile(
    START + r"(?:sudo|su|doas|csrutil|spctl|tccutil|dscl|diskutil|fdesetup|nvram|kextload|launchctl|profiles|systemsetup|bless|osascript|osacompile|"
    r"security|codesign|curl|wget|nc|ncat|ssh|scp|sftp|rsync|telnet|ftp|eval|exec|source|chmod|chown|chflags|xattr|crontab|at|shutdown|reboot|halt|"
    r"(?:python[\d.]*|perl|ruby|node|php|bash|sh|zsh)\s+-+[a-z]*[ce]|(?:ba|z|da|k)?sh|defaults\s+(?:write|delete|import))(?![\w./-])|"
    r"base64\s+-+d|keychain|login data|cookies|local state|\.ssh\b|id_rsa|id_ed25519|\.pem\b|\.env\b|credential|wallet|gemini_key|control_token|config\.js|"
    r"passwords?\b|passwd|\bsecrets?\b|\.kdbx|\.aws\b|\.npmrc|_history\b|private_words|application\\? support/(?:google|firefox|microsoft\\? edge)|"
    r":\s*\(\)\s*\{|>\s*/dev/(?!null)", re.I)
NET_PATH = re.compile(r"(?<![:\w/])//(?=\w)|\b(?:smb|afp|nfs)://", re.I)  # (another computer's folder)
RUNS_CODE = re.compile(r"\.(?:app|command|sh|zsh|bash|py|pl|rb|js|jar|pkg|mpkg|dmg|scpt|applescript|workflow|action|terminal|tool|webloc|inetloc|fileloc)/?$", re.I)
READS = re.compile(
    r"(?:ls|cat|head|tail|wc|sort|uniq|cut|tr|grep|egrep|fgrep|stat|file|du|df|date|cal|uptime|whoami|id|hostname|sw_vers|system_profiler|ps|echo|printf|pwd|which|"
    r"type|basename|dirname|mdfind|mdls|uname|arch|md5|shasum|cmp|diff|nl|column|true|sleep|sysctl\s+-n|defaults\s+read|pmset\s+-g|sips\s+-g|plutil\s+-p|"
    r"networksetup\s+-(?:get|list)\w*|ipconfig\s+get\w+|find|jq|tree|lsappinfo|vm_stat)(?=\s|$)", re.I)
FIND_ACTS = re.compile(r"\s-(?:delete|exec(?:dir)?|ok(?:dir)?|fprintf?|fls)\b", re.I)
EASY_CHANGES = [(r"open", r"\b(?:open|launch|start|show|play|go to|bring up|run|check|look)\b"), (r"mkdir", r"\b(?:make|create|new|folder|organi[sz]e|sort)\b"),
                (r"touch", r"\b(?:make|create|new)\b"), (r"cp", r"\b(?:copy|copies|duplicate|back ?up)\b"), (r"mv", r"\b(?:move|rename|organi[sz]e|sort|tidy|put)\b")]


def _steps(cmd):
    """The single commands in a line (after | ; && || and new lines), or None for anything clever: a person looks at those."""
    c = re.sub(r"2>\s*(?:/dev/null|&1)", " ", cmd.strip())
    if re.search(r"`|\$\(|\$\{|<\(|>|<<|&(?!&)\s*$|(?<!&)&(?!&)", c):
        return None
    quotes = re.sub(r"'[^']*'|\"[^\"]*\"", lambda m: "Q" * len(m.group()), c)  # (a ; inside quotes isn't a new command)
    out, at = [], 0
    for m in re.finditer(r"\|\||&&|[|;\n]", quotes):
        out.append(c[at:m.start()].strip())
        at = m.end()
    return [s for s in out + [c[at:].strip()] if s]


def command_risk(cmd):
    """'block' (never run), 'ask' (may change something: you must say yes) or 'read' (only looks)."""
    if not cmd.strip() or CMD_BLOCK.search(cmd):
        return "block"
    steps = _steps(cmd)
    if not steps or NET_PATH.search(cmd):
        return "ask"
    return "read" if all(READS.match(s) and not FIND_ACTS.search(s) and not re.search(r"\bsort\b.*\s-o\b", s) for s in steps) else "ask"


def asked_change(cmd, task):
    """A command that changes something, but only what the task plainly asked for: open something, or create, copy, move or
    rename without writing over what's there (cp -n, mv -n). Deleting, installs, settings and scripts still ask."""
    steps = None if CMD_BLOCK.search(cmd) or NET_PATH.search(cmd) else _steps(cmd)
    changed = False
    for s in steps or []:
        if READS.match(s) and not FIND_ACTS.search(s):
            continue
        verb = re.match(r"[\w.-]+", s)
        rule = next((words for name, words in EASY_CHANGES if verb and verb.group(0) == name), None)
        if not rule or not re.search(rule, task, re.I):
            return False
        if verb.group(0) in ("cp", "mv") and not re.search(r"\s-\w*n\w*\b", s):
            return False  # (-n: never over a file that's there)
        if verb.group(0) == "open" and (re.search(r"\s--args\b|https?://\S*[$`]", s) or (RUNS_CODE.search(s.strip("'\" ")) and not re.search(r"\.app/?['\"]?$", s))):
            return False
        changed = True
    return changed


# ---- the agent that works on the screen ----
DESK_RULES = deskagent.DESK_RULES
for _win, _mac in (
        ("the user's Windows laptop", "the user's Mac"),
        ("Never use PowerShell or keyboard shortcuts for windows.", "Never use a command or keyboard shortcuts for windows."),
        ("never click taskbar icons or desktop icons and shortcuts", "never click icons in the Dock or on the desktop"),
        ("- run_command (PowerShell) to find files", "- run_command (the Mac's shell, zsh; use cp -n and mv -n, so nothing is written over) to find files"),
        ("Settings pages (e.g. ms-settings:bluetooth, ms-settings:display)", "System Settings (x-apple.systempreferences:)"),
        ("- open_app; Windows search (press 'win', then type); keyboard shortcuts; then mouse clicks.",
         "- open_app; keyboard shortcuts ('ctrl' is pressed as the Mac's Command key: 'ctrl+s' saves); then mouse clicks."),
        ("Don't use alt+tab.", "Don't use cmd+tab.")):
    assert _win in DESK_RULES, _win
    DESK_RULES = DESK_RULES.replace(_win, _mac)
DESK_DECLS = json.loads(json.dumps(deskagent.DESK_DECLS).replace("Open a Windows app by name (Settings, WhatsApp, Telegram, Notepad, File Explorer...)",
                                                                "Open an app by name (System Settings, WhatsApp, Telegram, Notes, Finder...)")
                        .replace("Run a Windows PowerShell command", "Run a command in the Mac's shell (zsh)")
                        .replace("'enter', 'ctrl+s', 'win', 'alt+tab', 'esc'", "'enter', 'ctrl+s' (pressed as Command+S), 'esc'")
                        .replace("Settings page (e.g. ms-settings:bluetooth)", "System Settings page"))


def _front_process():
    """(Windows: is a Delete key pressed in File Explorer? Here: in the Finder.)"""
    return "explorer.exe" if app_of(foreground()) == "Finder" else app_of(foreground())


def open_path(target):
    """Open a file, folder, website or Settings page the way a double-click does."""
    target = os.path.expanduser(target)
    if not re.match(r"[a-z][a-z0-9+.-]+:", target, re.I) and not os.path.exists(target):
        raise OSError("there's no file or folder like that")
    r = subprocess.run(["open", target], capture_output=True, text=True, timeout=15)
    if r.returncode:
        raise OSError((r.stderr or "").strip()[:120] or "the Mac couldn't open it")


cursor, esc_down = mac_parts.cursor, mac_parts.esc_down


def virtual_screen():
    w, h = screen_size()
    return 0, 0, w, h


DesktopAgent = deskagent.make(sys.modules[__name__])


# ---- the Mac's own switches, for quick commands (quick.run asks here first on a Mac) ----
def _volume():
    got = osa("set s to get volume settings\nreturn (output volume of s as text) & \",\" & (output muted of s as text) & \",\" & (input volume of s as text)")
    try:
        out, muted, mic = got.split(",")
        return int(float(out)), muted == "true", int(float(mic))
    except ValueError:
        return None


def speaker_level():
    v = _volume()
    return v[0] if v else None


def mic_name():
    try:
        import sounddevice as sd
        return sd.query_devices(kind="input")["name"]
    except Exception:
        return ""


def mic_muted(name=""):
    v = _volume()
    return bool(v and v[2] == 0)


def media(key):
    """Play / pause, next, previous (Music or Spotify, whichever is open), or the volume keys."""
    if key.startswith("volume"):
        v = _volume() or (50, False, 50)
        if key == "volumemute":
            osa(f"set volume output muted {'false' if v[1] else 'true'}")
        else:
            osa(f"set volume output volume {max(0, min(100, v[0] + (10 if key == 'volumeup' else -10)))}")
        return
    verb = {"playpause": "playpause", "nexttrack": "next track", "prevtrack": "previous track"}[key]
    for app in ("Spotify", "Music"):
        if osa(f'tell application "System Events" to (name of processes) contains {_q(app)}') == "true":
            osa(f"tell application {_q(app)} to {verb}")
            return


def quick(what, arg):
    """A quick command the Mac does its own way. The spoken reply, or NotImplemented (then quick.run's own way)."""
    if what == "volume":
        action, amount = arg
        v = _volume()
        if v is None:
            return "[sympathetic] I can't reach the volume right now."
        level, muted, _mic = v
        if action == "set":
            osa(f"set volume output volume {max(0, min(100, int(amount)))}")
        elif action in ("up", "down"):
            osa(f"set volume output volume {max(0, min(100, level + (amount or 10) * (1 if action == 'up' else -1)))}")
        elif action in ("mute", "unmute"):
            osa(f"set volume output muted {'true' if action == 'mute' else 'false'}")
        level, muted, _mic = _volume() or (level, muted, _mic)
        if action == "get":
            return f"[calm] The volume is at {level} percent" + (", but it's muted." if muted else ".")
        if action == "mute":
            return "[calm] Muted."
        if action == "unmute":
            return f"[happy] Sound's back on, at {level} percent."
        return f"[calm] Volume {level} percent." + (" It's still muted." if muted else "")
    if what == "mic":
        if arg in ("mute", "unmute"):
            osa(f"set volume input volume {0 if arg == 'mute' else 75}")
        if mic_muted():
            return ("[calm] Okay, your mic is muted. I can't hear you until you unmute it: type \"unmute my mic\" to me in Pluto Control."
                    if arg == "mute" else "[sympathetic] Your mic is muted, so I can't hear you. Type \"unmute my mic\" to me in Pluto Control.")
        return "[happy] Your mic's on. I can hear you."
    if what == "brightness":
        now = mac_parts.brightness()
        if now is None:
            return "[calm] I can't change this screen's brightness. Its own buttons can."
        action, amount = arg if isinstance(arg, (tuple, list)) else ("get", None)
        if action != "get":
            to = int(amount) if action == "set" and amount is not None else now + (int(amount or 10) if action == "up" else -int(amount or 10))
            now = mac_parts.brightness(max(1, min(100, to))) or now
        return f"[calm] Brightness {now} percent."
    if what == "lock":
        osa('tell application "System Events" to keystroke "q" using {control down, command down}')
        return "[calm] Locked."
    if what == "screenshot":
        path = os.path.join(os.path.expanduser("~"), "Desktop", time.strftime("Screenshot %Y-%m-%d at %H.%M.%S.png"))
        subprocess.run(["screencapture", "-x", path], capture_output=True, timeout=15)
        return "[happy] Got it. It's on your Desktop."
    if what == "radio":
        which, state = arg
        if re.search(r"wi-?fi|wireless|internet", str(which), re.I):
            dev = "en0"
            try:
                ports = subprocess.run(["networksetup", "-listallhardwareports"], capture_output=True, text=True, timeout=5).stdout
                m = re.search(r"Hardware Port: Wi-Fi\s*\nDevice: (\w+)", ports)
                dev = m.group(1) if m else dev
                subprocess.run(["networksetup", "-setairportpower", dev, "on" if state in (True, "on") else "off"], capture_output=True, timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                return "[sympathetic] I couldn't reach the Wi-Fi switch."
            return f"[calm] Wi-Fi {'on' if state in (True, 'on') else 'off'}."
        return "[calm] On a Mac, switch that in Control Centre: I can't do it from here yet."
    if what == "theme":
        dark = "true" if arg == "dark" else "false"
        if mac_parts.dark_mode(arg == "dark") is None:
            osa(f'tell application "System Events" to tell appearance preferences to set dark mode to {dark}')
            got = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True, text=True, timeout=5).stdout.strip()
            if (got == "Dark") != (arg == "dark"):
                return "[sympathetic] Your Mac didn't let me change that. When it asks whether Pluto may control System Events, press Allow, then ask me again."
        return f"[calm] {'Dark' if arg == 'dark' else 'Light'} mode."
    if what == "settings":
        subprocess.run(["open", "x-apple.systempreferences:"], capture_output=True, timeout=10)
        return "[calm] Here you go."
    if what == "folder":
        sub = {"my pictures": "Pictures", "pictures": "Pictures", "my music": "Music", "my video": "Movies", "videos": "Movies",
               "personal": "Documents", "documents": "Documents", "downloads": "Downloads", "desktop": "Desktop"}.get(str(arg).lower(), str(arg))
        path = os.path.join(os.path.expanduser("~"), sub)
        subprocess.run(["open", path if os.path.isdir(path) else os.path.expanduser("~")], capture_output=True, timeout=10)
        return f"[calm] Opening your {sub} folder."
    if what == "media":
        media(arg)
        return {"playpause": "[calm] Done.", "nexttrack": "[happy] Next one.", "prevtrack": "[calm] Going back one."}[arg]
    return NotImplemented
