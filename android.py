"""Your Android phone, from Pluto, over Wi-Fi: Android's own Wireless debugging (Android 11 and newer), no app on the phone.

Pairing, once: Settings > Developer options > Wireless debugging > Pair device with QR code, and scan the code Pluto
Control shows (or type the six-digit code). Both on the same Wi-Fi. After that Pluto finds the phone by itself whenever
Wireless debugging is on.

Then, by voice or typed: "open YouTube on my phone", "search YouTube for lofi on my phone", "my phone's battery",
"lock my phone", "take a screenshot of my phone", "volume up on my phone", "pause the music on my phone", "type hello on
my phone", "what's on my phone's screen", "tap Settings on my phone". Each one is a single adb command: a fraction of a
second. Messages, calls and payments are not done here.

The tool is Google's adb (Android SDK Platform Tools): Pluto uses the one Android Studio installed, or one you put in
Pluto's tools folder. Pairing codes are never saved; android.json keeps only the phone's name and model.
"""
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import threading
import time
import urllib.parse

import paths

FILE = os.path.join(paths.DATA, "android.json")
TOOLS = os.path.join(paths.DATA, "tools", "platform-tools")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PAIR_S = 180  # seconds to scan the code
TOOLS_URL = "https://developer.android.com/tools/releases/platform-tools"


def find_adb():
    """Google's adb on this computer, or ''."""
    home = os.path.expanduser("~")
    places = [os.path.join(TOOLS, "adb.exe"), os.path.join(TOOLS, "adb"), shutil.which("adb") or "",
              os.path.join(os.environ.get("ANDROID_HOME", "") or "-", "platform-tools", "adb.exe"),
              os.path.join(os.environ.get("ANDROID_SDK_ROOT", "") or "-", "platform-tools", "adb.exe"),
              os.path.join(os.environ.get("LOCALAPPDATA", "") or "-", "Android", "Sdk", "platform-tools", "adb.exe"),
              os.path.join(os.environ.get("LOCALAPPDATA", "") or "-", "Microsoft", "WinGet", "Links", "adb.exe"),
              os.path.join(home, "Library", "Android", "sdk", "platform-tools", "adb"), "/opt/homebrew/bin/adb", "/usr/local/bin/adb"]
    return next((p for p in places if p and os.path.isfile(p)), "")


def run(*args, serial=None, timeout=15, binary=False):
    """(exit code, output) of one adb command; (-1, why) if adb isn't there or took too long. Tests replace this."""
    exe = find_adb()
    if not exe:
        return -1, "no adb"
    try:
        r = subprocess.run([exe] + (["-s", serial] if serial else []) + [str(a) for a in args], capture_output=True,
                           timeout=timeout, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)[:200]
    out = r.stdout if binary else (r.stdout + r.stderr).decode("utf-8", "replace")
    return r.returncode, out


# ---- the paired phone ----
def saved():
    try:
        with open(FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("guid") else None
    except (OSError, ValueError):
        return None


def _save(d):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    with open(FILE + ".new", "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    os.replace(FILE + ".new", FILE)


def forget():
    """Pluto forgets the phone (the phone keeps its own list: remove "Pluto" there under Paired devices)."""
    run("disconnect")
    try:
        os.remove(FILE)
    except OSError:
        pass


def services():
    """What adb hears on the Wi-Fi: [(name, kind, 'ip:port')], kind 'pair' or 'connect'."""
    code, out = run("mdns", "services", timeout=8)
    found = []
    for m in re.finditer(r"^(\S+)\s+_adb-tls-(pairing|connect)\._tcp\.?\s+(\d{1,3}(?:\.\d{1,3}){3}:\d+)", out if code == 0 else "", re.M):
        found.append((m.group(1), "pair" if m.group(2) == "pairing" else "connect", m.group(3)))
    return found


def devices():
    """Phones adb has now: {serial: model} (only ready ones)."""
    code, out = run("devices", "-l", timeout=8)
    got = {}
    for line in out.splitlines()[1:] if code == 0 else []:
        m = re.match(r"(\S+)\s+device\b(.*)", line)
        if m:
            model = re.search(r"model:(\S+)", m.group(2))
            got[m.group(1)] = model.group(1).replace("_", " ") if model else ""
    return got


def connect(guid="", wait=6.0):
    """The paired phone's adb name ('ip:port' or 'adb-...'), connecting if needed; '' if it can't be found."""
    have = devices()
    me = saved() or {}
    guid = guid or me.get("guid", "")
    if have and not guid:
        return next(iter(have))
    for serial in have:
        if guid and (serial.startswith(guid) or serial == me.get("address")):
            return serial
    end = time.time() + wait
    while True:
        for name, kind, addr in services():
            if kind == "connect" and (not guid or name.startswith(guid)):
                code, out = run("connect", addr, timeout=10)
                if code == 0 and ("connected to" in out or "already connected" in out):
                    if me:
                        me["address"] = addr
                        _save(me)
                    return addr
        if time.time() >= end:
            break
        time.sleep(0.7)
    if len(have) == 1:  # (connected some other way, e.g. by USB)
        return next(iter(have))
    return ""


def _remember(serial, guid):
    props = {}
    for key, prop in (("maker", "ro.product.manufacturer"), ("model", "ro.product.model"), ("android", "ro.build.version.release")):
        code, out = run("shell", "getprop", prop, serial=serial, timeout=8)
        props[key] = out.strip()[:40] if code == 0 else ""
    d = {"guid": guid or serial, "address": serial, "paired": time.strftime("%Y-%m-%d"), **props}
    _save(d)
    return d


class Pairing:
    """One pairing: the QR code to scan (or a code to type), then pair and connect. state() is what Pluto Control shows."""

    def __init__(self, log=lambda *a: None):
        self.name = "pluto-" + secrets.token_hex(3)
        self.password = f"{secrets.randbelow(10 ** 8):08d}"
        self.qr_text = f"WIFI:T:ADB;S:{self.name};P:{self.password};;"
        self.step, self.message, self.phone = "scan", "", None
        self.started, self.cancelled, self.log = time.time(), False, log
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self._wait_for_scan, daemon=True, name="android-pair")
        self.thread.start()
        return self

    def _wait_for_scan(self):
        while not self.cancelled and time.time() - self.started < PAIR_S:
            for name, kind, addr in services():
                if kind == "pair" and name == self.name:
                    return self._pair(addr, self.password)
            time.sleep(1.0)
        if not self.cancelled and self.step == "scan":
            self.step, self.message = "failed", "The code wasn't scanned in time. Try again."

    def with_code(self, address, code):
        """Paired by typing: the IP address & port and the six-digit code from "Pair device with pairing code"."""
        address, code = address.strip(), re.sub(r"\D", "", code)
        if not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}:\d{2,5}", address) or len(code) != 6:
            self.message = "Type the IP address and port (like 192.168.1.5:37123) and the 6-digit code from your phone."
            return False
        self.cancelled = True  # (the QR wait stops)
        threading.Thread(target=self._pair, args=(address, code), daemon=True, name="android-pair-code").start()
        return True

    def _pair(self, addr, secret):
        self.step = "pairing"
        code, out = run("pair", addr, secret, timeout=20)
        if code != 0 or "Successfully paired" not in out:
            self.step, self.message = "failed", "Your phone didn't accept the pairing. Try again (the code changes each time)."
            self.log("android: pairing failed", out.strip()[:120])
            return
        guid = (re.search(r"guid=([\w.-]+)", out) or re.search(r"(adb-[\w.-]+)", out))
        guid = guid.group(1) if guid else ""
        self.step = "connecting"
        serial = connect(guid, wait=20)
        if not serial:
            self.step, self.message = "failed", "Paired, but the phone wasn't found on the Wi-Fi. Is Wireless debugging still on?"
            return
        self.phone = _remember(serial, guid)
        self.step, self.message = "done", f"Connected to {self.phone.get('maker', '')} {self.phone.get('model', '')}".strip()
        self.log("android: paired", self.phone.get("model", ""))

    def state(self):
        import qr
        s = {"step": self.step, "message": self.message, "left": max(0, int(PAIR_S - (time.time() - self.started)))}
        if self.step == "scan":
            s["qr"] = qr.svg(self.qr_text, scale=5)
        if self.phone:
            s["phone"] = {k: self.phone.get(k, "") for k in ("maker", "model", "android")}
        return s


def status(pairing=None):
    """What Pluto Control's "Android phone" card shows."""
    me = saved()
    s = {"adb": bool(find_adb()), "tools_url": TOOLS_URL, "tools_dir": TOOLS,
         "phone": {k: me.get(k, "") for k in ("maker", "model", "android", "paired")} if me else None}
    if pairing is not None and (pairing.step in ("scan", "pairing", "connecting") or time.time() - pairing.started < PAIR_S + 30):
        s["pairing"] = pairing.state()
    return s


# ---- doing things on the phone ----
APPS = {"youtube": "com.google.android.youtube", "youtube music": "com.google.android.apps.youtube.music", "chrome": "com.android.chrome",
        "whatsapp": "com.whatsapp", "instagram": "com.instagram.android", "spotify": "com.spotify.music", "gmail": "com.google.android.gm",
        "maps": "com.google.android.apps.maps", "google maps": "com.google.android.apps.maps", "photos": "com.google.android.apps.photos",
        "google photos": "com.google.android.apps.photos", "play store": "com.android.vending", "telegram": "org.telegram.messenger",
        "x": "com.twitter.android", "twitter": "com.twitter.android", "linkedin": "com.linkedin.android", "netflix": "com.netflix.mediaclient",
        "amazon": "in.amazon.mShop.android.shopping", "flipkart": "com.flipkart.android", "zomato": "com.application.zomato",
        "swiggy": "in.swiggy.android", "snapchat": "com.snapchat.android", "facebook": "com.facebook.katana", "google": "com.google.android.googlequicksearchbox",
        "drive": "com.google.android.apps.docs", "google drive": "com.google.android.apps.docs", "calendar": "com.google.android.calendar",
        "keep": "com.google.android.keep", "meet": "com.google.android.apps.tachyon", "clock": "com.google.android.deskclock",
        "calculator": "com.google.android.calculator", "files": "com.google.android.apps.nbu.files", "uber": "com.ubercab", "ola": "com.olacabs.customer"}
INTENTS = {"settings": ("-a", "android.settings.SETTINGS"), "camera": ("-a", "android.media.action.STILL_IMAGE_CAMERA"),
           "wifi settings": ("-a", "android.settings.WIFI_SETTINGS"), "bluetooth settings": ("-a", "android.settings.BLUETOOTH_SETTINGS"),
           "dialer": ("-a", "android.intent.action.DIAL"), "phone app": ("-a", "android.intent.action.DIAL")}
KEYS = {"home": "KEYCODE_HOME", "back": "KEYCODE_BACK", "recents": "KEYCODE_APP_SWITCH", "lock": "KEYCODE_SLEEP", "wake": "KEYCODE_WAKEUP",
        "up": "KEYCODE_VOLUME_UP", "down": "KEYCODE_VOLUME_DOWN", "mute": "KEYCODE_VOLUME_MUTE", "play_pause": "KEYCODE_MEDIA_PLAY_PAUSE",
        "next": "KEYCODE_MEDIA_NEXT", "previous": "KEYCODE_MEDIA_PREVIOUS", "enter": "KEYCODE_ENTER"}
SEARCH = {"youtube": "https://www.youtube.com/results?search_query={}", "google": "https://www.google.com/search?q={}",
          "maps": "https://www.google.com/maps/search/{}", "google maps": "https://www.google.com/maps/search/{}",
          "amazon": "https://www.amazon.in/s?k={}", "flipkart": "https://www.flipkart.com/search?q={}", "spotify": "https://open.spotify.com/search/{}",
          "wikipedia": "https://en.wikipedia.org/wiki/Special:Search?search={}"}


class Phone:
    def __init__(self, serial):
        self.serial = serial

    def sh(self, *cmd, timeout=10):
        return run("shell", *cmd, serial=self.serial, timeout=timeout)

    def key(self, name):
        return self.sh("input", "keyevent", KEYS.get(name, name))[0] == 0

    def open_url(self, url):
        return self.sh("am", "start", "-a", "android.intent.action.VIEW", "-d", shlex.quote(url))[0] == 0

    def packages(self):
        code, out = self.sh("pm", "list", "packages", timeout=10)
        return [line[8:].strip() for line in out.splitlines() if line.startswith("package:")] if code == 0 else []

    def open_app(self, name):
        """Opens an app by its name. The app's package name, or '' if it isn't on the phone."""
        n = re.sub(r"\s+", " ", name.lower().strip(" .")).removesuffix(" app").strip()
        if n in INTENTS:
            return n if self.sh("am", "start", *INTENTS[n])[0] == 0 else ""
        have = self.packages()
        pkg = APPS.get(n) if APPS.get(n) in have else ""
        if not pkg:
            squashed = n.replace(" ", "")
            pkg = next((p for p in have if p.split(".")[-1] == squashed), "") or next((p for p in have if squashed in p.replace(".", "")), "")
        if not pkg:
            return ""
        code, out = self.sh("monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1")
        return pkg if code == 0 and "No activities found" not in out else ""

    def type(self, text):
        """Types into the box that's selected on the phone (plain English letters; Android's typing can't do others)."""
        if not text or not text.isascii():
            return False
        return self.sh("input", "text", shlex.quote(text.replace(" ", "%s")))[0] == 0

    def tap(self, x, y):
        return self.sh("input", "tap", int(x), int(y))[0] == 0

    def screen(self):
        """What's on the phone's screen: [{'text', 'x', 'y'}] (words and buttons, top to bottom)."""
        where = "/sdcard/pluto_screen.xml"
        if self.sh("uiautomator", "dump", where, timeout=15)[0] != 0:
            return []
        code, xml = self.sh("cat", where)
        self.sh("rm", "-f", where)
        items = []
        for m in re.finditer(r'<node [^>]*?text="([^"]*)"[^>]*?content-desc="([^"]*)"[^>]*?bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml):
            label = (m.group(1) or m.group(2)).strip()
            if label:
                x1, y1, x2, y2 = map(int, m.groups()[2:])
                items.append({"text": label.replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'"), "x": (x1 + x2) // 2, "y": (y1 + y2) // 2})
        return sorted(items, key=lambda i: (i["y"], i["x"]))

    def tap_text(self, label):
        want = label.lower().strip()
        items = self.screen()
        hit = next((i for i in items if i["text"].lower() == want), None) or next((i for i in items if want in i["text"].lower()), None)
        return hit["text"] if hit and self.tap(hit["x"], hit["y"]) else ""

    def battery(self):
        code, out = self.sh("dumpsys", "battery")
        level = re.search(r"level: (\d+)", out)
        charging = re.search(r"(AC|USB|Wireless) powered: true", out)
        return (int(level.group(1)), bool(charging)) if code == 0 and level else (None, False)

    def screenshot(self, folder):
        code, png = run("exec-out", "screencap", "-p", serial=self.serial, timeout=20, binary=True)
        if code != 0 or not png.startswith(b"\x89PNG"):
            return ""
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, time.strftime("phone-%Y%m%d-%H%M%S.png"))
        with open(path, "wb") as f:
            f.write(png)
        return path


# ---- what you say ----
ON = r"(?:on|in|from) (?:my|the) (?:android )?phone|on (?:my|the) android"
_ASK = r"(?:(?:please|pluto|hey|ok|okay|can you|could you|now|just) )*"
SAID = [
    ("pair", re.compile(rf"{_ASK}(?:connect|pair|link|add) (?:my |an |the )?android(?: phone)?(?: to pluto| with pluto)?")),
    ("battery", re.compile(rf"{_ASK}(?:how much battery (?:does|is left on|is on|has) my phone(?: have| got)?|(?:what'?s |what is )?my phone'?s? battery(?: level)?|phone battery)")),
    ("screenshot", re.compile(rf"{_ASK}(?:take |get )?(?:a )?screenshot (?:of|from|on) my phone|(?:take |get )?(?:a )?phone screenshot")),
    ("read", re.compile(rf"{_ASK}(?:what'?s|what is|read(?: me)?|tell me what'?s) (?:on )?my phone'?s? screen|(?:what'?s|what is) on my phone(?: now| right now)?")),
    ("lock", re.compile(rf"{_ASK}(?:lock|turn off the screen of|switch off the screen of) my phone")),
    ("wake", re.compile(rf"{_ASK}(?:wake(?: up)?|turn on the screen of|switch on the screen of) my phone(?: up)?")),
    ("search", re.compile(rf"{_ASK}search (youtube|google|google maps|maps|amazon|flipkart|spotify|wikipedia) for (.+?) (?:{ON})")),
    ("search", re.compile(rf"{_ASK}(?:{ON}),? search (youtube|google|google maps|maps|amazon|flipkart|spotify|wikipedia) for (.+)")),
    ("type", re.compile(rf"{_ASK}type (.+?) (?:{ON})")),
    ("tap", re.compile(rf"{_ASK}(?:tap|press|click)(?: on)? (.+?) (?:{ON})")),
    ("open", re.compile(rf"{_ASK}(?:open|launch|start)(?: up)? (?:the )?(.+?)(?: app)? (?:{ON})")),
    ("open", re.compile(rf"{_ASK}(?:{ON}),? (?:open|launch|start)(?: up)? (?:the )?(.+?)(?: app)?")),
    ("key", re.compile(rf"{_ASK}(?:go )?(home|back)(?: screen)? (?:{ON})")),
    ("key", re.compile(rf"{_ASK}(?:show )?(?:the )?(recents|recent apps) (?:{ON})")),
    ("volume", re.compile(rf"{_ASK}(?:turn |put )?(?:the )?volume (up|down) (?:{ON})|(?:turn )?(up|down) (?:the )?volume (?:{ON})|"
                          rf"(?:turn )?(?:my )?phone'?s? volume (up|down)|(mute) my phone")),
    ("media", re.compile(rf"{_ASK}(pause|play|resume|next|skip|previous)(?: the)?(?: song| music| track| video)?(?: (?:{ON}))")),
]
NOT_HERE = re.compile(r"\b(call|message|text|whatsapp to|send|pay|payment|transfer|delete|uninstall|reset|factory)\b", re.I)


def parse(text):
    """("open", "YouTube") for "open YouTube on my phone"; None if it isn't for the phone (or isn't done this way)."""
    t = re.sub(r"\s+", " ", re.sub(r"[,;:]", " ", text.lower()).strip(" .!?")).replace("’", "'")
    if "phone" not in t and "android" not in t:
        return None
    for act, rx in SAID:
        m = rx.fullmatch(t)
        if m:
            got = [g for g in m.groups() if g]
            if act in ("open", "type", "tap") and NOT_HERE.search(got[0] if got else t):
                return None  # "open WhatsApp and message Alex on my phone": the agent's (with its questions), not here
            if act == "type":  # what to type keeps your capitals
                said = re.search(r"\s+".join(map(re.escape, got[0].split())), text, re.I)
                got = [said.group(0) if said else got[0]]
            return (act, *got)
    return None


def do(act, log=lambda *a: None, pictures=None):
    """Does it on your phone. The sentence Pluto says."""
    name = act[0]
    if name == "pair":
        return "[happy] Open Pluto Control, Settings, Android phone, and scan the code with your phone. It takes a minute."
    if not find_adb():
        return ("[calm] I need Google's Android tools for that. In Pluto Control, Settings, Android phone, I'll show you how "
                "to add them. It's one small download.")
    if not saved():
        return "[calm] Your Android phone isn't paired yet. In Pluto Control, Settings, Android phone, scan the code with your phone."
    serial = connect()
    if not serial:
        return ("[calm] I can't find your phone on the Wi-Fi. Turn on Wireless debugging on it (Settings, Developer options), "
                "on the same Wi-Fi as this laptop, and ask me again.")
    p, t0 = Phone(serial), time.time()
    try:
        if name == "battery":
            level, charging = p.battery()
            return f"[happy] Your phone is at {level} percent{', and charging' if charging else ''}." if level is not None else "[calm] Your phone didn't say."
        if name == "screenshot":
            path = p.screenshot(pictures or os.path.join(os.path.expanduser("~"), "Pictures", "Pluto"))
            if path:
                os.startfile(path) if hasattr(os, "startfile") else None
                return "[happy] Here's your phone's screen. I saved it in Pictures, Pluto."
            return "[calm] Your phone didn't let me take a picture of the screen. Is it unlocked?"
        if name == "read":
            words = [i["text"] for i in p.screen()][:25]
            return "[calm] On your phone: " + "; ".join(words) + "." if words else "[calm] I can't read your phone's screen right now. Is it unlocked?"
        if name in ("lock", "wake"):
            return f"[happy] {'Locked your phone' if name == 'lock' else 'Your phone screen is on'}." if p.key(name) else "[calm] Your phone didn't respond."
        if name == "search":
            site, words = act[1], act[2]
            p.key("wake")
            ok = p.open_url(SEARCH[site].format(urllib.parse.quote(words)))
            return f"[happy] Searching {site.title()} for {words} on your phone." if ok else "[calm] Your phone didn't open it."
        if name == "open":
            p.key("wake")
            got = p.open_app(act[1])
            return f"[happy] Opening {act[1]} on your phone." if got else f"[calm] I couldn't find {act[1]} on your phone."
        if name == "type":
            return "[happy] Typed it on your phone." if p.type(act[1]) else "[calm] I can only type plain English letters on the phone."
        if name == "tap":
            hit = p.tap_text(act[1])
            return f"[happy] Tapped {hit}." if hit else f"[calm] I don't see {act[1]} on your phone's screen."
        if name == "key":
            return "[happy] Done." if p.key("recents" if act[1].startswith("recent") else act[1]) else "[calm] Your phone didn't respond."
        if name == "volume":
            return "[happy] Done." if p.key(act[1]) else "[calm] Your phone didn't respond."
        if name == "media":
            k = {"pause": "play_pause", "play": "play_pause", "resume": "play_pause", "skip": "next"}.get(act[1], act[1])
            return "[happy] Done." if p.key(k) else "[calm] Your phone didn't respond."
    finally:
        log("android:", name, f"{time.time() - t0:.2f}s")
    return "[calm] I can't do that on the phone yet."
