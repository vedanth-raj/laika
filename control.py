"""Pluto Control: a chat-style control panel for Pluto, served only on this laptop.

Security: listens on 127.0.0.1 only; every API call needs the secret token (cache/control_token.txt), the Host header
must be 127.0.0.1/localhost (blocks DNS-rebinding), and POSTs must be JSON. Websites cannot drive Pluto through it.

Open it:  pythonw control.py --open   (starts Pluto first if it isn't running)
"""
import hashlib
import datetime
import json
import os
import pathlib
import re
import secrets
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import account
import brains
import otherai
import paths
import permits
import usage
import vault

HERE = paths.APP
DATA = paths.DATA
PORT = 47830  # the usual one; if Windows has it reserved (Hyper-V, WSL and Docker reserve blocks) or another app has
PORTS = range(PORT, PORT + 10)  # it, the next free one is used, and saved in PORT_FILE so the shortcut finds it
TOKEN_FILE = os.path.join(DATA, "cache", "control_token.txt")
PORT_FILE = os.path.join(DATA, "cache", "control_port.txt")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MODELS = brains.NAMES


def token():
    os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
    if not os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write(secrets.token_urlsafe(24))
    with open(TOKEN_FILE, encoding="utf-8") as f:
        return f.read().strip()


MAC = sys.platform == "darwin"


def mac_app(name="Pluto"):
    """Where Pluto's own app is on a Mac: Applications, or the one in your home folder (older ones, or if yours is locked)."""
    places = [os.path.join(d, name + ".app") for d in ("/Applications", os.path.expanduser("~/Applications"))]
    return next((p for p in places if os.path.isdir(p)), places[1])


def startup_link():
    if MAC:  # a Mac starts programs at log-in from a small file in your LaunchAgents folder
        return os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents", "com.pluto.assistant.plist")
    return os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup", "Pluto.lnk")


_startup_cache = {"t": 0.0, "on": False}


def _msix_startup(action="get"):
    """Read or toggle Windows StartupTask ('PlutoStartup') when running from Microsoft Store."""
    ps = (
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime;"
        "$as=[System.WindowsRuntimeSystemExtensions].GetMethods()|"
        "Where-Object{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.IsGenericMethod}|Select-Object -First 1;"
        "function Await($op,$t){$as.MakeGenericMethod($t).Invoke($null,@($op)).GetAwaiter().GetResult()};"
        "[Windows.ApplicationModel.StartupTask,Windows.ApplicationModel,ContentType=WindowsRuntime]|Out-Null;"
        "$st=Await([Windows.ApplicationModel.StartupTask]::GetAsync('PlutoStartup'))([Windows.ApplicationModel.StartupTask]);"
        + ("$st.Disable();" if action == "off" else
           "if($st.State -eq 'Disabled'){Await($st.RequestEnableAsync())([Windows.ApplicationModel.StartupTaskState])|Out-Null};" if action == "on" else "")
        + "$st.State"
    )
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                             capture_output=True, text=True, timeout=15, creationflags=NOWIN).stdout.strip()
        return out in ("Enabled", "EnabledByPolicy")
    except (OSError, subprocess.SubprocessError):
        return False


def startup_on():
    if paths.PACKAGED:
        if time.time() - _startup_cache["t"] > 15:
            _startup_cache.update(t=time.time(), on=_msix_startup("get"))
        return _startup_cache["on"]
    return os.path.exists(startup_link())


def set_startup(on):
    if paths.PACKAGED:
        _startup_cache.update(t=time.time(), on=_msix_startup("on" if on else "off"))
        return
    if not on:
        if os.path.exists(startup_link()):
            os.remove(startup_link())
        return
    entry = paths.entry("assistant.py")
    if MAC:
        import plistlib
        os.makedirs(os.path.dirname(startup_link()), exist_ok=True)
        app = mac_app()
        # As its own app, so what you allowed Pluto (the mic, clicking, the screen) counts at log-in too
        start = ["/usr/bin/open", "-g", app] if os.path.isdir(app) else [sys.executable, entry, "--supervise", "--delay", "20"]
        with open(startup_link(), "wb") as f:
            plistlib.dump({"Label": "com.pluto.assistant", "RunAtLoad": True, "WorkingDirectory": HERE, "ProgramArguments": start}, f)
        return
    py = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    # The paths go in environment variables: a Windows user name like O'Brien would end a '...' string in the command
    env = dict(os.environ, PLUTO_LNK=startup_link(), PLUTO_PY=py, PLUTO_HERE=HERE,
               PLUTO_ARGS=f'"{entry}" --supervise --delay 20',
               PLUTO_ICON=os.path.join(HERE, "pluto.ico") + ",0")
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:PLUTO_LNK);$s.TargetPath=$env:PLUTO_PY;"
          "$s.Arguments=$env:PLUTO_ARGS;$s.WorkingDirectory=$env:PLUTO_HERE;$s.IconLocation=$env:PLUTO_ICON;$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, creationflags=NOWIN)


def agents(p):
    """Everything that can be doing a job."""
    return [a for a in (getattr(p, "web_agent", None), getattr(p, "desk_agent", None), getattr(p, "builder", None),
                        getattr(p, "local_agent", None), *getattr(p, "extra", ())) if a is not None]


_eyes_fault = {"last": ""}  # the eyes' last status error: logged once (the page asks for the status every second)


def eyes_status(p, s):
    """Pluto's eyes, for Settings: on or off, what they see, the cameras, and why a live talk can't start now. Until the
    eyes are ready (Pluto starting, or eyes.py couldn't load) only what's saved. "choice" is the camera you picked
    ('' = automatic), kept apart from the one in use, so pressing Save never pins the automatic pick."""
    import assistant as A
    got = None
    if getattr(p, "eyes", None) is not None:
        try:
            got = dict(p.eyes.status())
        except Exception as e:  # a fault in the eyes mustn't take the whole panel down with it
            if repr(e) != _eyes_fault["last"]:
                _eyes_fault["last"] = repr(e)
                A.log("eyes: status failed", repr(e)[:120])
    if got is None:
        got = {"on": s.get("eyes", True) is not False, "talking": False, "cameras": [], "why_not": "not ready"}
    got.setdefault("see", s.get("eyes_see", "both"))
    got["choice"] = s.get("eyes_camera", "")
    return got


def status(p):
    import assistant as A
    import agent
    now = time.time()
    jobs = [a for a in agents(p) if a.busy]  # several can run at once
    busy = jobs[0] if jobs else None
    if not p.ready.is_set():
        state = getattr(p, "loading_note", "") or "Starting up..."
    elif p.paused_for:
        state = f"Paused: {p.paused_for} is using the mic"
    elif not getattr(p, "device", None):
        state = "No microphone found: type to Pluto below"
    elif (getattr(p, "mouth", None) and p.mouth.playing) or (p.speaking_until > now and p.speaking_until - now < 50):
        state = "Speaking (talk over me to interrupt)" if getattr(p, "gate", None) else "Speaking"
    elif busy:
        state = "Working: " + ((busy.report().get("doing_now") if hasattr(busy, "report") else "") or busy.status_text)[:70]
    elif getattr(p, "mic_muted", False):
        state = "Your microphone is muted: type to Pluto below"
    elif getattr(p, "resting", False):
        state = "Resting: the screen is off"
    elif p.convo:
        state = "Listening"
    else:
        state = "Waiting for \"Hey Pluto\""
    s = A.settings()
    voice_catalog = [{"id": v["id"], "label": v["label"], "gender": v["gender"]} for v in getattr(A.voice, "VOICES", [])]
    api_ready = bool(A.gemini_available() or A.backup().ready())
    return {"state": state, "mode": s.get("mode", "auto"), "online": bool(api_ready and A.is_online()),
            "api_ready": api_ready,
            "gemini": A.gemini_available(), "key_refused": A.key_refused(), "chrome": bool(agent.BRIDGE and agent.BRIDGE.connected()), "task": bool(busy),
            "hotkey": getattr(p, "hotkey", ""), "mic": getattr(p, "device", ""), "user_name": A.user_name(),
            "voice": A.voice.voice_kokoro(s.get("voice", "af_kore")), "voices": voice_catalog,
            "offline_model": A.brain_model(), "models": MODELS, "startup": startup_on(),
            "brain": A._online.get("model", ""), "backup": A.backup().status(), "services": [{"name": n, "url": u} for n, u in otherai.SERVICES], "save_history": s.get("save_history", True), "dont_ask": bool(s.get("dont_ask")), "convo_quiet": A.convo_quiet(), "log_days": A.log_days(),
            "languages": A.languages(), "screen_off": A.screen_off(), "mic_muted": getattr(p, "mic_muted", False),
            "theme": s.get("theme", "system"), "version": version(), "account": account.status(), "usage": usage.on(), "rate_ask": rate_ask(s), "first_steps": not s.get("onboarded"),
            "task_text": ((f"{len(jobs)} jobs: " if len(jobs) > 1 else "") + "  +  ".join(getattr(a, "task_text", "") for a in jobs))[:140],
            "phone": p.phone.status() if getattr(p, "phone", None) else {"on": False},
            "eyes": eyes_status(p, s),  # Pluto's eyes (your screen and camera, only while you talk): shown in Settings
            "doing": (busy.report().get("doing_now", "") if busy and hasattr(busy, "report") else "")[:140],
            "ears": getattr(getattr(p, "ears", None), "device", ""),
            "pull": {"model": PULL["model"], "pct": int(100 * PULL["done"] / PULL["total"]) if PULL["total"] else 0}
            if PULL["busy"] else None,  # a new offline brain downloading
            "timers": [{"kind": x["kind"], "label": x.get("text", "")[:30] if x["kind"] == "timer" else "", "due": x["due"]}
                       for x in p.timers.pending()[:5]] if getattr(p, "timers", None) else [],
            "brain_card": brain_card(p),
            # what this computer doesn't let Pluto do yet: shown at the top until it's all allowed
            "permits": permits.pending(s.get("eyes", True) is not False and s.get("eyes_see", "both") != "screen" and bool(s.get("onboarded"))),
            "wakes": getattr(p, "stats", {}).get("wakes", 0),  # the getting-started guide: "Hey Pluto" has worked
            "ext_dir": os.path.join(paths.ensure_data(), "pluto-bridge-extension")}  # where Chrome loads the Pluto Bridge extension from


RELEASES = "https://api.github.com/repos/vedanth-raj/Pluto/releases/latest"
DOWNLOAD_PAGE = "https://main.dawsg4yjdurrr.amplifyapp.com"
STORE_UPDATES = "ms-windows-store://downloadsandupdates"  # a Store copy is updated by the Store itself (on by default)
_update = {"t": 0.0, "info": None}


def version():
    for p in (os.path.join(HERE, "VERSION"),):
        try:
            with open(p, encoding="utf-8") as f:
                return f.read().strip() or "dev"
        except OSError:
            pass
    return "dev"


def _vt(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


def check_update(force=False):
    """Is a newer Pluto on GitHub? Checked at most every 6 hours (no personal data is sent). Not for a Microsoft Store copy:
    the Store updates it once the new version has passed its checks (GitHub's installer would add a second Pluto)."""
    if paths.PACKAGED:
        return {"current": version(), "latest": version(), "update": False, "url": STORE_UPDATES, "itself": False, "store": True}
    if _update["info"] and not force and time.time() - _update["t"] < 6 * 3600:
        return _update["info"]
    cur = version()
    info = {"current": cur, "latest": cur, "update": False, "url": DOWNLOAD_PAGE, "itself": can_update_itself()}
    try:
        req = urllib.request.Request(RELEASES, headers={"User-Agent": "Pluto", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            tag = json.load(r).get("tag_name", "").lstrip("v")
        if tag:
            info["latest"] = tag
            info["update"] = cur != "dev" and _vt(tag) > _vt(cur)
    except (OSError, ValueError):
        info["error"] = "Couldn't check right now."
    # an answer is kept for 6 hours; a failed check (no internet yet) only for 10 minutes
    _update.update(t=time.time() - (6 * 3600 - 600 if "error" in info else 0), info=info)
    return info


INSTALLER = "PlutoSetup.exe"
INSTALLER_FROM = "https://github.com/vedanth-raj/Pluto/releases/download/"


def can_update_itself():
    """Is this the copy that setup installs (and would replace)? Not a copy run from some other folder. (Never on a Mac:
    the installer that Update now opens is for Windows; a Mac gets the download page.)"""
    if MAC or paths.PACKAGED:
        return False
    here = os.path.normcase(os.path.dirname(HERE))
    return here == os.path.normcase(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Pluto"))


def install_update():
    """You pressed Update now: download the newest installer from Pluto's GitHub page, check that it's exactly the file
    GitHub lists there (its SHA-256), and open it. Returns '' when it has opened, else what went wrong."""
    try:
        req = urllib.request.Request(RELEASES, headers={"User-Agent": "Pluto", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            rel = json.load(r)
        if _vt(rel.get("tag_name", "")) <= _vt(version()):
            return "You already have the newest version."
        a = next((x for x in rel.get("assets", []) if x.get("name") == INSTALLER), None)
        want = re.fullmatch(r"sha256:([0-9a-f]{64})", str((a or {}).get("digest") or ""))
        if not a or not want or not str(a.get("browser_download_url", "")).startswith(INSTALLER_FROM):
            return "The new version can't be installed from here."
        req = urllib.request.Request(a["browser_download_url"], headers={"User-Agent": "Pluto"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(100_000_000)
        if hashlib.sha256(data).hexdigest() != want.group(1):
            return "The download didn't arrive whole, so it wasn't opened."
        path = os.path.join(tempfile.mkdtemp(prefix="pluto-update-"), INSTALLER)
        with open(path, "wb") as f:
            f.write(data)
        os.startfile(path)
        return ""
    except (OSError, ValueError, AttributeError) as e:
        import assistant
        assistant.log("update failed", repr(e)[:120])
        return "The update couldn't be downloaded."


def check_key(key):
    """Does this Gemini key work? True, False (refused), or None (couldn't check, e.g. no internet)."""
    req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", headers={"x-goog-api-key": key})
    try:
        urllib.request.urlopen(req, timeout=8).close()
        return True
    except urllib.error.HTTPError as e:
        return False if e.code in (400, 401, 403) else None
    except OSError:
        return None


SIZES = {m[0]: f"{m[2]:g} GB" for m in brains.MODELS}
PULL = {"model": "", "what": "", "done": 0, "total": 0, "error": "", "busy": False}  # an offline brain being downloaded


def have_model(m):
    """Is this offline brain downloaded in Ollama? True / False, or None if Ollama isn't running (can't tell)."""
    import assistant as A
    try:
        with urllib.request.urlopen(A.OLLAMA + "/api/tags", timeout=2) as r:
            names = {x.get("name", "") for x in json.load(r).get("models", [])}
        return m in names or m + ":latest" in names
    except (OSError, ValueError):
        return None


def start_pull(p, m):
    """A new offline brain picked in Settings that isn't on this PC yet: download it in the background, then switch to
    it. The one in use keeps answering meanwhile. Returns what Settings shows."""
    import assistant as A
    if PULL["busy"]:
        return f"Already downloading {PULL['model']}. Pick another when it's done."
    PULL.update(model=m, done=0, total=0, error="", busy=True)
    threading.Thread(target=_pull, args=(p, m), daemon=True).start()
    return f"Downloading {m} ({SIZES.get(m, 'a few GB')}) in the background." + (f" {A.brain_model()} answers until it's ready." if brains.have(A.brain_model()) else "")


def _pull(p, m):
    import assistant as A
    had = brains.have(A.brain_model())

    def tell(what, done, total):
        PULL.update(what=what, done=done, total=total)
    try:
        if not A.ensure_ollama():  # (the program that runs it isn't here yet)
            A.log("offline brain: installing Ollama")
            brains.install_ollama(tell)
            if not A.ensure_ollama():
                raise brains.CantGet("Ollama is installed but didn't start. Restart the computer, then try again.")
        here = brains.have(m)
        brains.pull(m, A.OLLAMA, tell)
        if not here:
            brains.remember_pulled(m)
        s = A.settings()
        s["offline_model"] = m
        A.save_settings(s)
        A.log("offline brain: downloaded, now using", m)
        p.event("pluto", "Your offline brain is ready. I can answer without the internet now, too." if not had else f"Your new offline brain ({m}) is downloaded and in use.")
        A.warm_offline_brain()
    except Exception as e:
        PULL["error"] = str(e)[:220] if isinstance(e, brains.CantGet) else "It didn't work this time. Please try again."
        A.log("offline brain: download failed", m, repr(e)[:120])
        p.event("pluto", PULL["error"] + (f" {A.brain_model()} still answers." if had else " Everything online works meanwhile."))
    finally:
        PULL["busy"] = False


def brain_card(p):
    """The offline brain, as Pluto Control and the first steps show it: is there one, may it ask, and how a download is going."""
    import assistant as A
    s = A.settings()
    brains.FOLDER = s.get("ollama_models") or ""
    there = brains.have(A.brain_model())
    return {"have": there, "ask": not there and s.get("offline_ask") != "no", "error": PULL["error"],
            "pull": {"model": PULL["model"], "what": PULL["what"], "pct": int(100 * PULL["done"] / PULL["total"]) if PULL["total"] else 0,
                     "gb": [round(PULL["done"] / 1e9, 1), round(PULL["total"] / 1e9, 1)]} if PULL["busy"] else None}


def load_memory(c):
    """Continue an old conversation: give the brain its last few messages, so follow-up questions make sense. Not the ones
    said in offline mode (unless it's on now): they'd go to Google with your next question."""
    import assistant as A
    A.HISTORY.clear()
    offline = A.settings().get("mode", "auto") == "offline"
    for m in [m for m in c.get("messages", []) if offline or m.get("on")][-12:]:
        A.HISTORY.append(("user" if m.get("who") == "you" else "model", str(m.get("text", ""))))


AI_STUDIO = "https://aistudio.google.com/apikey"
GROQ_KEYS = "https://console.groq.com/keys"


def connect_any_key(key, provider="", model=""):
    """Connect any API key (Gemini, Groq, OpenRouter, OpenAI, DeepSeek, Mistral, custom) from the main box.
    Returns (err_or_empty, note). Gemini is stored in vault (used for Live Talk + Search); OpenAI-compatible
    providers (like Groq) are saved in backup AI with first=True so fast answers run there right away."""
    import assistant as A
    key = str(key or "").strip()
    prov = otherai.detect_provider(key, provider)
    if prov["id"] == "gemini":
        if not re.fullmatch(r"[A-Za-z0-9._\-]{20,200}", key):
            return "That doesn't look like a Gemini key.", ""
        works = check_key(key)
        if works is False:
            return "That key didn't work. Copy it again from aistudio.google.com/apikey.", ""
        vault.write(A.KEY_FILE, key)
        import modelpick
        modelpick.again()
        return "", "Connected Gemini." if works else "Saved. I'll check it when you're online."
    ai = A.backup()
    url = prov["url"]
    if not re.fullmatch(r"[\x21-\x7e]{8,300}", key):
        return f"That doesn't look like a {prov['name']} API key.", ""
    found = ai.models(url, key)
    chosen = str(model or "").strip() or otherai.pick_best_model(found, url)
    vision = otherai.pick_vision_model(found, url)
    if not chosen:
        return f"Couldn't find a chat model on {prov['name']}. Pick one in Backup AI settings.", ""
    wrong = ai.save(url, chosen, key, first=True, check=True, vision_model=vision)
    if wrong:
        return wrong, ""
    return "", f"Connected {prov['name'].split(' (')[0]} ({chosen}) for fast replies."


def open_in_browser(url):
    """Your own Chrome (your Google sign-in is there), else your usual browser. False if none would open."""
    if MAC:
        for app in ("/Applications/Google Chrome.app", os.path.expanduser("~/Applications/Google Chrome.app")):
            if os.path.isdir(app):
                subprocess.Popen(["open", "-a", app, url])
                return True
    else:
        for root in (os.environ.get("ProgramFiles", ""), os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles(x86)", "")):
            exe = os.path.join(root, "Google", "Chrome", "Application", "chrome.exe")
            if root and os.path.exists(exe):
                subprocess.Popen([exe, url], creationflags=NOWIN)
                return True
    import webbrowser
    return bool(webbrowser.open(url))


def welcome(p):
    """What the first steps still need: your account, a Gemini key, and whether "Hey Pluto" has worked."""
    import assistant as A
    name, s = A.user_name(), A.settings()
    note = ""
    if not getattr(p, "device", ""):
        note = "I can't find a microphone. Plug one in, or type to me in Pluto Control."
    elif getattr(p, "mic_muted", False):
        note = "Your microphone is muted. Press the mic key on your keyboard, then say \"Hey Pluto\"."
    return {"name": "" if name.lower() == "friend" else name, "brain": brain_card(p),
            "key": bool((A.gemini_key() and not A.key_refused()) or A.backup().ready()),
            "account": {k: v for k, v in account.status().items() if k != "mail"},
            "eyes_ask": s.get("eyes") is False and not s.get("eyes_asked"),  # (setup leaves the eyes closed until you've said yes)
            "wakes": getattr(p, "stats", {}).get("wakes", 0), "mic_note": note, "usage": s.get("usage") if usage.asked() else None}


def rate_ask(s):
    """Ask once, gently, how you like Pluto: after three days with it."""
    try:
        days = (datetime.date.today() - datetime.date.fromisoformat(str(s.get("first_day") or ""))).days
    except ValueError:
        return False
    return days >= 3 and not s.get("rate_asked")


class Server(ThreadingHTTPServer):
    """Python's small web server, without looking up its own address's name when it starts: a Mac took that for "Python would like
    to find devices on local networks" and asked you about it."""
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def make_handler(p, tok):
    import assistant as A

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _ok_host(self):  # only pages served by this panel itself (another site's page can't call it)
            port = self.server.server_address[1]
            return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            # the page may only talk to Pluto itself: nothing shown in a chat can load or send anything elsewhere
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src "
                             "'unsafe-inline'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
                             "form-action 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if not self._ok_host():
                return self._send(403, {"error": "bad host"})
            if u.path == "/api/hello":  # "is this Pluto?" for the shortcut (says nothing else, no token needed)
                return self._send(200, {"app": "pluto"})
            if u.path == "/":
                if not secrets.compare_digest(q.get("t", [""])[0], tok):
                    return self._send(403, b"Open Pluto Control from its desktop shortcut.", "text/plain")
                return self._send(200, PAGE.replace("__TOKEN__", tok).encode(), "text/html; charset=utf-8")
            if u.path == "/welcome":  # the first steps: account, Gemini key, "Hey Pluto" (onboard.html)
                if not secrets.compare_digest(q.get("t", [""])[0], tok):
                    return self._send(403, b"Open Pluto Control from its desktop shortcut.", "text/plain")
                return self._send(200, onboard({"mode": "welcome", "token": tok}).encode(), "text/html; charset=utf-8")
            if not secrets.compare_digest(self.headers.get("X-Pluto-Token", ""), tok):
                return self._send(403, {"error": "token"})
            if u.path == "/api/welcome":
                return self._send(200, welcome(p))
            if u.path == "/api/usage":  # exactly what the usage numbers send (or would)
                return self._send(200, {"on": usage.on(), "sent": usage.preview()})
            if u.path == "/api/state":  # the conversation going on now: messages from index n (all of them if it changed)
                try:
                    n = max(0, int(q.get("n", ["0"])[0] or 0))
                except ValueError:
                    n = 0
                sid = p.history.current_id()
                if sid != q.get("sid", [""])[0]:
                    n = 0
                sid, msgs = p.history.current(n)
                return self._send(200, {"status": status(p), "sid": sid, "from": n, "messages": msgs})
            if u.path == "/api/android":  # the Android phone card: is adb here, the paired phone, a pairing under way
                import android
                return self._send(200, android.status(getattr(p, "android_pairing", None)))
            if u.path == "/api/mic":  # the mic check: sound level now, and what Pluto heard lately (memory only)
                return self._send(200, p.mic_report())
            if u.path == "/api/mics":  # the mic check's list: every microphone, the one you picked ('' = automatic)
                try:
                    names = p.voice.list_mics() if getattr(p, "voice", None) else []
                except (OSError, RuntimeError):
                    names = []
                return self._send(200, {"mics": names, "choice": A.settings().get("mic", ""),
                                        "using": getattr(p, "device", "") or ""})
            if u.path == "/api/update":
                return self._send(200, check_update(force=q.get("force", [""])[0] == "1"))
            if u.path == "/api/addons":
                import connectors
                return self._send(200, {"addons": p.addons.status() if getattr(p, "addons", None) else [], "catalog": connectors.CATALOG,
                                        "built_in": connectors.BUILT_IN})
            if u.path == "/api/jobs":  # Job search: your wishes, your job profile, and the job mails so far (this laptop only)
                import jobhunt
                return self._send(200, jobhunt.page())
            if u.path == "/api/hindsight":  # Hindsight dual-bank memory status & recent operation trace
                import hindsight_memory
                mem = hindsight_memory.get_memory()
                return self._send(200, {"status": mem.status(), "trace": mem.get_trace(25)})
            if u.path == "/api/sessions":
                return self._send(200, {"sessions": p.history.list(q.get("q", [""])[0])})
            if u.path == "/api/session":
                c = p.history.get(q.get("id", [""])[0])
                return self._send(200, {"session": c}) if c else self._send(404, {"error": "no such conversation"})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._ok_host() or not secrets.compare_digest(self.headers.get("X-Pluto-Token", ""), tok) or \
                    not self.headers.get("Content-Type", "").startswith("application/json"):
                return self._send(403, {"error": "not allowed"})
            try:
                n = min(int(self.headers.get("Content-Length", 0) or 0), 20000)
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/command":
                text = str(body.get("text", "")).strip()[:2000]
                if text:  # typed, not spoken: the reply shows here and the mic conversation is not opened
                    threading.Thread(target=p.run_command, args=(text, True), daemon=True).start()
                return self._send(200, {"ok": True})
            if path == "/api/action":
                a = body.get("action")
                if a == "talk":  # also stops Pluto if it is talking
                    p.interrupt()
                elif a == "dismiss":
                    threading.Thread(target=p.end_convo, args=("",), daemon=True).start()
                elif a == "stop_task":
                    for ag in agents(p):
                        ag.stop()
                    getattr(p, "_drop_question", lambda: None)()  # it may have been waiting for your answer
                    getattr(p, "queue", []).clear()
                    p.event("pluto", "Stopped the task.")
                elif a in ("online", "offline"):
                    s = A.settings()
                    if s.get("mode") == "offline" and a == "online":
                        A.forget_talk()  # what you said in offline mode isn't sent along with your next question
                    s["mode"] = "auto" if a == "online" else "offline"
                    A.save_settings(s)
                elif a == "quit":  # same path as saying "terminate assistant": exits cleanly, the supervisor stops too
                    threading.Thread(target=p.run_command, args=("terminate assistant", True), daemon=True).start()
                return self._send(200, {"ok": True})
            if path == "/api/android":  # pair (QR code) / code (typed) / cancel / forget / test
                import android
                a, pr = str(body.get("action", "")), getattr(p, "android_pairing", None)
                if a == "pair":
                    if pr is not None:
                        pr.cancelled = True
                    p.android_pairing = android.Pairing(log=A.log).start()
                elif a == "code":
                    if pr is None or pr.step not in ("scan", "failed"):
                        p.android_pairing = pr = android.Pairing(log=A.log)
                        pr.cancelled = True
                    if not pr.with_code(str(body.get("address", ""))[:40], str(body.get("code", ""))[:12]):
                        return self._send(200, dict(android.status(pr), error=pr.message))
                elif a == "cancel" and pr is not None:
                    pr.cancelled, pr.step, pr.message = True, "failed", "Stopped."
                elif a == "forget":
                    android.forget()
                    p.android_pairing = None
                elif a == "test":
                    return self._send(200, dict(android.status(pr), said=android.do(("battery",), log=A.log)))
                else:
                    return self._send(400, {"error": "unknown action"})
                return self._send(200, android.status(p.android_pairing))
            if path == "/api/wake-train":  # "Teach Pluto your voice" in the mic check: start / stop / forget
                a = str(body.get("action", ""))
                if a not in ("start", "stop", "forget") or not hasattr(p, "wake_train"):
                    return self._send(400, {"error": "unknown action"})
                return self._send(200, p.wake_train(a))
            if path == "/api/settings":
                s = A.settings()
                if str(body.get("user_name", "")).strip():
                    s["user_name"] = str(body["user_name"]).strip()[:40]
                note, warm, m = "", False, body.get("offline_model")
                if m in MODELS:
                    have = have_model(m)
                    if m != A.brain_model() and have:  # a different one that's already on this PC: used at once
                        s["offline_model"], warm = m, True
                    elif (m != A.brain_model() and not have) or have is False:  # (also the one in use, if it's missing)
                        note = start_pull(p, m)  # downloaded first, then used; until then the old one answers
                if "dont_ask" in body:  # "Don't ask" mode, like a bypass mode
                    s["dont_ask"] = bool(body["dont_ask"])
                if "save_history" in body:
                    s["save_history"] = bool(body["save_history"])
                if str(body.get("convo_quiet", "")).isdigit() and int(body["convo_quiet"]) in A.QUIET_CHOICES:
                    s["convo_quiet"] = int(body["convo_quiet"])  # seconds of quiet before a conversation ends; 0 = never
                if isinstance(body.get("languages"), list):  # besides English
                    s["languages"] = [x for x in A.tongues.NAMES if x in body["languages"]]
                if body.get("screen_off") in A.micguard.SCREEN_OFF:
                    s["screen_off"] = body["screen_off"]  # with the screen off, listen: when plugged in, always, never
                if str(body.get("log_days", "")).isdigit() and int(body["log_days"]) in A.LOG_CHOICES:
                    s["log_days"] = int(body["log_days"])  # days Pluto's log keeps what it heard and did
                if body.get("voice") is not None:
                    vid = A.voice.voice_kokoro(body["voice"])
                    s["voice"] = vid
                    s["eyes_voice"] = A.voice.live_voice_for(vid)
                    if getattr(p, "mouth", None) is not None and hasattr(p.mouth, "set_voice"):
                        p.mouth.set_voice(vid)
                key = str(body.get("api_key") or body.get("gemini_key") or "").strip()
                if key:
                    err, knote = connect_any_key(key, str(body.get("api_provider", "") or ""), str(body.get("api_model", "") or ""))
                    if err:
                        return self._send(400, {"error": err})
                    note = " ".join(x for x in (knote, note) if x)
                if body.get("theme") in ("system", "light", "dark"):
                    s["theme"] = body["theme"]
                if isinstance(body.get("eyes"), bool):  # Pluto's eyes: on (the default) or off
                    s["eyes"] = body["eyes"]
                if body.get("eyes_see") in ("both", "screen", "camera"):
                    s["eyes_see"] = body["eyes_see"]  # what Pluto sees while you talk to it
                cam = body.get("eyes_camera")
                if isinstance(cam, str) and (not cam or cam in (eyes_status(p, s).get("cameras") or [])):
                    s["eyes_camera"] = cam  # '' = automatic; a camera that isn't there now is ignored
                A.save_settings(s)
                if body.get("eyes") is False and getattr(p, "eyes", None) is not None:
                    # off now: the live talk ends and the camera closes. Saved first, so a talk starting at that moment
                    # already finds them off; on its own thread, because closing the connection to Gemini Live can
                    # take a few seconds and Save shouldn't wait for it.
                    threading.Thread(target=p.eyes.close, daemon=True).start()
                if warm:  # the new offline brain loads now, so its first answer is quick
                    threading.Thread(target=A.warm_offline_brain, daemon=True).start()
                if hasattr(p, "ui"):
                    p.ui.light = A.theme_is_light()  # the "Ask Pluto" bar follows the new theme at once
                if "startup" in body and bool(body["startup"]) != startup_on():
                    set_startup(bool(body["startup"]))
                return self._send(200, {"ok": True, "note": note, "status": status(p)})
            if path == "/api/update":  # Update now: the installer opens in its own window (and closes Pluto itself)
                if paths.PACKAGED:  # a Store copy: the Store's own Updates page
                    os.startfile(STORE_UPDATES)
                    return self._send(200, {"ok": True, "store": True})
                if not can_update_itself():
                    return self._send(409, {"error": "This copy of Pluto wasn't installed with the installer."})
                wrong = install_update()
                return self._send(502, {"error": wrong}) if wrong else self._send(200, {"ok": True})
            if path == "/api/mic":  # a mic picked in the mic check ('' = let Pluto choose the best one)
                name = str(body.get("device", "") or "")
                if not getattr(p, "voice", None):
                    return self._send(409, {"error": "Pluto is still starting. Try again in a moment."})
                try:
                    names = p.voice.list_mics()
                except (OSError, RuntimeError):
                    names = []
                if name and name not in names:
                    return self._send(400, {"error": "That microphone isn't connected now."})
                return self._send(200, {"ok": True, "using": p.use_mic(name) or ""})
            if path == "/api/phone":  # Your phone: connect your Telegram bot, a new pairing code, disconnect
                ph, a = getattr(p, "phone", None), body.get("action")
                if ph is None:
                    return self._send(409, {"error": "Pluto is still starting. Try again in a moment."})
                wrong = ph.connect(str(body.get("token", ""))[:200]) if a == "connect" else ""
                if a == "code" and not ph.paired:
                    ph.new_code()
                elif a == "disconnect":
                    ph.disconnect()
                return self._send(400, {"error": wrong}) if wrong else self._send(200, {"ok": True, "phone": ph.status()})
            if path == "/api/brain":  # the offline brain: what suits this computer, get it, or no thanks
                a, m = body.get("action"), str(body.get("model", ""))
                if a == "get" and m in brains.NAMES:
                    return self._send(200, {"ok": True, "note": start_pull(p, m), "brain": brain_card(p)})
                if a == "no":
                    s = A.settings()
                    s["offline_ask"] = "no"
                    A.save_settings(s)
                    return self._send(200, {"ok": True})
                if a == "options":
                    sp = brains.spec()
                    about = f"{round(sp['ram'])} GB of memory, {sp['cores']} processor threads" + (f", {sp['card']}" + (f" ({sp['vram']:g} GB)" if sp["vram"] >= 1 else "") if sp["card"] else "")
                    return self._send(200, {"options": brains.options(sp), "computer": about, "free": sp["free"], "brain": brain_card(p)})
                return self._send(400, {"error": "unknown action"})
            if path == "/api/permits":  # the permissions card: you pressed Allow, or Restart Pluto
                if body.get("action") == "restart":
                    if not os.environ.get("PLUTO_SUPERVISED"):
                        return self._send(409, {"error": "Please close Pluto and open it again."})
                    A.log("restarting: you allowed something that counts from the next start")
                    threading.Timer(0.6, lambda: os._exit(5)).start()  # (the one that keeps Pluto running starts it again at once)
                    return self._send(200, {"ok": True})
                if not permits.ask(str(body.get("id", ""))):
                    return self._send(500, {"error": "I couldn't open your computer's settings. Open them yourself: Privacy & Security."})
                return self._send(200, {"ok": True})
            if path == "/api/backup":  # Settings, Backup AI: the models it has, save it, take it away
                ai, a = A.backup(), body.get("action")
                url, key = str(body.get("url", ""))[:300], str(body.get("key", ""))[:300]
                if a == "models":
                    found = ai.models(url, key)
                    return self._send(200 if found else 400, {"models": found} if found else {"error": "It didn't list its models. Check the address and the key."})
                if a == "remove":
                    ai.remove()
                    return self._send(200, {"ok": True, "backup": ai.status()})
                if a == "save":
                    found = ai.models(url, key) if not body.get("vision_model") else []
                    vm = str(body.get("vision_model") or otherai.pick_vision_model(found, otherai.tidy_url(url)))
                    wrong = ai.save(url, str(body.get("model", ""))[:120], key, bool(body.get("first")), vision_model=vm)
                    return self._send(400, {"error": wrong}) if wrong else self._send(200, {"ok": True, "backup": ai.status()})
                return self._send(400, {"error": "unknown action"})
            if path == "/api/addons":  # Add-ons: add one, switch it on or off, remove it
                ad, a, name = getattr(p, "addons", None), body.get("action"), str(body.get("name", ""))
                if ad is None:
                    return self._send(409, {"error": "Pluto is still starting. Try again in a moment."})
                wrong = ad.add(str(body.get("text", ""))[:15000]) if a == "add" else \
                    ad.connect(str(body.get("name") or body.get("text") or "")[:500]) if a == "connect" else ""  # (your browser opens its sign-in page)
                if a == "remove":
                    ad.remove(name)
                elif a in ("on", "off"):
                    ad.switch(name, a == "on")
                return self._send(400, {"error": wrong}) if wrong else self._send(200, {"ok": True, "addons": ad.status()})
            if path == "/api/jobs":  # Job search: save your wishes, build your profile, start a round, check for replies
                import jobhunt
                a = body.get("action")
                if a == "save":
                    got, now = body.get("fields"), jobhunt.page()
                    if not isinstance(got, dict):
                        return self._send(400, {"error": "nothing to save"})
                    have = {f["label"]: f["value"] for f in now["fields"]}
                    bad = [k for k, v in got.items() if k in have and jobhunt.tidy(v) != have[k] and not jobhunt.set_field(k, str(v)[:300])]
                    if bad:
                        return self._send(400, {"error": "That looks like a password, card or ID number, so it wasn't saved: " + ", ".join(bad)})
                    return self._send(200, jobhunt.page())
                n = body.get("count")
                n = max(1, min(20, int(n))) if str(n).isdigit() else 5
                words = {"start": f"start my job search for {n} companies", "profile": "build my job profile",
                         "replies": "check for replies to my job mails"}.get(a)
                if not words:
                    return self._send(400, {"error": "unknown action"})
                threading.Thread(target=p.run_command, args=(words, True), daemon=True).start()  # (as if typed here)
                return self._send(200, {"ok": True})
            if path == "/api/session":  # History: continue, delete, or start a new chat
                a, sid = body.get("action"), str(body.get("id", ""))
                if a == "continue":
                    c = p.history.resume(sid)
                    if not c:
                        return self._send(404, {"error": "no such conversation"})
                    load_memory(c)
                    return self._send(200, {"ok": True, "sid": c["id"]})
                if a == "delete":
                    A.forget_talk()  # (in case it's the one going on now, or that just ended)
                    return self._send(200, {"ok": p.history.delete(sid)})
                if a == "new":
                    p.history.new()
                    A.forget_talk()
                    return self._send(200, {"ok": True})
                return self._send(400, {"error": "unknown action"})
            if path == "/api/welcome":  # the first steps
                if body.get("action") in ("studio", "groq", "openrouter"):
                    act = body.get("action")
                    target_url = GROQ_KEYS if act == "groq" else "https://openrouter.ai/keys" if act == "openrouter" else AI_STUDIO
                    if not open_in_browser(target_url):
                        return self._send(500, {"error": f"I couldn't open your browser. Go to {target_url} yourself."})
                    if act == "studio" and getattr(p, "mouth", None):
                        threading.Thread(target=p.say, args=("[warm] I've opened Google AI Studio for you. Sign in there, press Create "
                                                             "API key, and copy the key. Then come back to my window and press Paste.", False),
                                         daemon=True).start()
                elif body.get("action") == "eyes" and isinstance(body.get("on"), bool):  # may it see your screen and camera?
                    s = A.settings()
                    s["eyes"], s["eyes_asked"] = body["on"], True
                    A.save_settings(s)
                    A.log("eyes: you said", "yes" if body["on"] else "no", "in the first steps")
                elif body.get("action") == "done":
                    s = A.settings()
                    s["onboarded"] = True
                    A.save_settings(s)
                return self._send(200, {"ok": True})
            if path == "/api/usage":  # share usage numbers or not; a star rating without an account
                if isinstance(body.get("on"), bool):
                    usage.choose(body["on"])
                    return self._send(200, {"ok": True, "on": usage.on(), "sent": usage.preview()})
                s = A.settings()
                s["rate_asked"] = True  # (asked once, whatever the answer)
                A.save_settings(s)
                if body.get("stars") in (1, 2, 3, 4, 5):
                    try:
                        if not usage.rate(body["stars"]):
                            raise OSError("not taken")
                    except (OSError, ValueError):
                        return self._send(502, {"error": "It couldn't be sent just now. Please try again in a minute."})
                return self._send(200, {"ok": True})
            if path in ("/api/account", "/api/feedback"):  # (account.py: the password goes straight on to Amazon, kept nowhere)
                word = {k: str(body.get(k) or "")[:300] for k in ("mail", "password", "code")}
                try:
                    if path == "/api/feedback":  # only when you press Send: your words, your address and Pluto's version
                        account.feedback(str(body.get("text") or "")[:5000], body.get("kind"), body.get("stars"), version())
                    else:
                        do = {"signup": lambda: account.sign_up(word["mail"], word["password"]),
                              "confirm": lambda: account.confirm(word["mail"], word["code"], word["password"]),
                              "resend": lambda: account.resend(word["mail"]), "signin": lambda: account.sign_in(word["mail"], word["password"]),
                              "forgot": lambda: account.forgot(word["mail"]), "signout": account.sign_out, "delete": account.delete,
                              "reset": lambda: account.reset(word["mail"], word["code"], word["password"]), "later": account.later
                              }.get(body.get("action"))
                        if do is None:
                            return self._send(400, {"error": "Unknown."})
                        do()
                    return self._send(200, {"ok": True, "account": account.status()})
                except account.Problem as e:
                    return self._send(400, {"error": str(e), "kind": e.kind})
                except OSError as e:  # (the disk is full, say: never what was typed)
                    A.log("account: couldn't save", type(e).__name__)
                    return self._send(500, {"error": "That couldn't be saved on this computer."})
            if path == "/api/report":  # Report a problem: a private-details-removed file you read first (nothing is sent)
                import report
                try:
                    where = report.save(status(p), A.settings(), str(body.get("note", ""))[:1500], version())
                except OSError as e:
                    return self._send(500, {"error": f"Couldn't save the report: {e.strerror or e}"})
                try:  # show it: File Explorer (Finder on a Mac) with the report selected
                    subprocess.Popen(["open", "-R", where] if MAC else ["explorer", "/select,", where], creationflags=NOWIN)
                except OSError:
                    pass
                return self._send(200, {"ok": True, "path": where, "issues": report.ISSUES})
            if path == "/api/history" and body.get("action") == "clear":
                p.history.clear()
                A.forget_talk()
                A.trim_log(days=1e-9)  # (what you said is in the log as well)
                return self._send(200, {"ok": True})
            self._send(404, {"error": "not found"})
    return H


def start(p):
    """Called by Pluto once it is ready. Returns the panel URL (with the token), or None if the port is taken."""
    import assistant as A
    tok = token()
    for port in PORTS:
        try:
            srv = Server(("127.0.0.1", port), make_handler(p, tok))
            break
        except OSError:  # reserved by Windows, or another app has it
            continue
    else:
        A.log("Pluto Control couldn't start: no free port", f"{PORTS[0]}-{PORTS[-1]}")
        return None
    if port != PORT:
        A.log("Pluto Control is on another port", port)
    try:
        with open(PORT_FILE, "w", encoding="utf-8") as f:
            f.write(str(port))
    except OSError:
        pass
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{port}/?t={tok}"


def saved_port():
    """The port Pluto Control last started on (the usual one if it hasn't said)."""
    try:
        with open(PORT_FILE, encoding="utf-8") as f:
            port = int(f.read().strip())
        return port if port in PORTS else PORT
    except (OSError, ValueError):
        return PORT


FIRST = {"steps": False}  # the first steps are still to do (as your Pluto said when it last answered)


def running(port=None):
    """Is YOUR Pluto Control answering there? (Pluto itself, with your token: another Windows user's Pluto on this PC
    answers the port too, but not to your token.)"""
    port = port or saved_port()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/state?n=0", headers={"X-Pluto-Token": token(), "Host": f"127.0.0.1:{port}"})
    try:
        with urllib.request.urlopen(req, timeout=2) as r:
            got = json.loads(r.read() or b"{}")
        if "status" in got:
            FIRST["steps"] = bool((got["status"] or {}).get("first_steps"))
        return "status" in got
    except (OSError, ValueError, AttributeError):
        return False


def address():
    """Where the panel is now: the first steps if they're still to do, else the chat."""
    return f"http://127.0.0.1:{saved_port()}/{'welcome' if FIRST['steps'] else ''}?t={token()}"


def wake():
    """Start Pluto and wait until its panel answers (about a minute). True when it does."""
    if not running():
        app = mac_app()
        py = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        exe = os.path.join(os.path.dirname(HERE), "Pluto.exe")
        if MAC and os.path.isdir(app):  # as its own app, so the Mac asks about the microphone in Pluto's name
            subprocess.Popen(["open", app])
        elif paths.PACKAGED and os.path.exists(exe):
            subprocess.Popen([exe], cwd=HERE, creationflags=NOWIN)
        else:
            subprocess.Popen([sys.executable if MAC or not os.path.exists(py) else py, paths.entry("assistant.py"), "--supervise"],
                             cwd=HERE, creationflags=NOWIN)
        for _ in range(180):
            if running():  # (reads the saved port again each time: Pluto saves it once the panel is up)
                return True
            time.sleep(1)
        return False
    return True


SLOW = "Pluto didn't start in three minutes. Restart the computer and open Pluto again."


def _tell(path, what):
    """Tell a page that's waiting where to go on: progress.js for one opened as a file, plain JSON for the installer. The
    page reads it every moment, so it's put there in one go."""
    text = json.dumps(what)
    with open(path + ".new", "w", encoding="utf-8") as f:
        f.write(f"plutoProgress({text});" if path.endswith(".js") else text)
    os.replace(path + ".new", path)


def open_panel():
    """Open the panel as its own app window. Pluto isn't on yet? Then a loading page (with tips) is up at once, and turns into
    the panel when Pluto is awake: it used to take a minute with nothing to see."""
    if running():
        return _window(address())
    folder = tempfile.mkdtemp(prefix="pluto-loading-")
    try:
        with open(os.path.join(folder, "index.html"), "w", encoding="utf-8") as f:
            f.write(onboard({"mode": "file", "start": {"phase": "wake"}}))
        _window(pathlib.Path(folder, "index.html").as_uri())
        up = wake()
        _tell(os.path.join(folder, "progress.js"), {"go": address()} if up else {"error": SLOW})
        time.sleep(15 if up else 600)  # (the page has gone on by then)
    finally:
        shutil.rmtree(folder, ignore_errors=True)  # the address in it has your panel's token


def _window(url):
    if MAC:  # its own small window, from Chrome if it's there
        if os.path.isdir("/Applications/Google Chrome.app"):
            subprocess.Popen(["open", "-na", "/Applications/Google Chrome.app", "--args", f"--app={url}", "--window-size=480,760"])
            return
        import webbrowser
        webbrowser.open(url)
        return
    for exe in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Google\Chrome\Application\chrome.exe"),
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(exe):
            subprocess.Popen([exe, f"--app={url}", "--window-size=480,760"], creationflags=NOWIN)
            return
    import webbrowser
    webbrowser.open(url)


def _page():
    """The panel's page (control.html, next to this file)."""
    try:
        with open(os.path.join(HERE, "control.html"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return "<!doctype html><title>Pluto</title><p>Pluto Control's page (control.html) is missing. Please reinstall Pluto."


PAGE = _page()
SLOT = '/*PLUTO*/{"mode":"file"}/*PLUTO*/'  # where onboard.html is told how it was opened


def onboard(how):
    """The setup, loading and first-steps page (onboard.html)."""
    try:
        with open(os.path.join(HERE, "onboard.html"), encoding="utf-8") as f:
            return f.read().replace(SLOT, json.dumps(how).replace("<", "\\u003c"))
    except OSError:
        return "<!doctype html><title>Pluto</title><p>Pluto is starting. Open Pluto Control again in a minute."


def main():
    paths.ensure_data()
    threading.Thread(target=paths.store_desktop_shortcut).start()  # a Store install: once, on the desktop (finishes first)
    if "--open" in sys.argv:
        open_panel()
    elif "--handoff" in sys.argv[:-1]:  # the installer's window waits for this file, then goes on to the first steps
        _tell(sys.argv[sys.argv.index("--handoff") + 1], {"go": address()} if wake() else {"error": SLOW})


if __name__ == "__main__":
    main()
