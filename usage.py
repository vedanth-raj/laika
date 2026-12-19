"""Anonymous usage numbers for Pluto's maker. Off until you say yes (in the first steps, or Settings > Privacy).

What goes out, at most a few times a day: a random number made on this computer (not your name, mail or account), Pluto's
version, Windows or Mac and its version, how many times each KIND of thing was used ("timer: 2"), and the kind and place of
Pluto's own errors ("OSError at voice.py:210"). Settings > Privacy shows exactly that, word for word, before and after.

What never goes out: anything you said, typed or asked, names, files, apps, websites, pictures, sound, your address or
your location. Nothing here can hold them: only words from the fixed lists below, and counts, are ever put in.

Say no again and nothing more is sent, the number on this computer is thrown away, and the server is told to delete what it
has under it.
"""
import datetime
import json
import os
import platform
import re
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid

import paths

HERE = paths.DATA
FILE = os.path.join(HERE, "cache", "usage.json")
URL = "https://si4ccvf2wg.execute-api.ap-south-1.amazonaws.com/usage"
MAC = sys.platform == "darwin"
EVERY = 6 * 3600   # seconds between two reports on the same day
FEATURES = ("wake", "question", "live", "hand", "show", "open", "quick", "timer", "routine", "browser", "desktop", "offline_job", "build", "document",
            "screen", "memory", "jobs", "phone", "dictation", "addon", "chat_app")
# the first part of what Pluto calls each thing it did (the second column of its log) -> the kind that's counted
KINDS = {"open": "open", "close": "open", "site": "open", "google": "question", "youtube": "open", "time": "question", "date": "question", "gemini": "question", "brain": "question",
         "backup": "question", "web": "question", "offline": "question", "quick": "quick", "mode": "quick", "timer": "timer", "routine": "routine", "doc": "document",
         "document": "document", "screen": "screen", "recall": "memory", "remembered": "memory", "forgot": "memory", "jobs": "jobs", "phone": "phone", "dictate": "dictation", "addon": "addon"}
JOBS = {"agent:web": "browser", "agent:desk": "desktop", "agent:build": "build", "agent:offline": "offline_job"}
ERROR = re.compile(r"[a-z_]{2,24}\.py:\d{1,5} [A-Za-z_]{2,40}")
_lock = threading.RLock()
_mem = {"d": None, "saved": 0.0, "tried": 0.0}
settings, save_settings, version, log = (lambda: {}), (lambda s: None), (lambda: "dev"), (lambda *a: None)  # (assistant.py gives the real ones)


def on():
    return settings().get("usage") is True


def asked():
    """Have you been asked yet?"""
    return isinstance(settings().get("usage"), bool)


def today():
    return datetime.date.today().isoformat()


def _load():
    if _mem["d"] is None:
        try:
            with open(FILE, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        _mem["d"] = d if isinstance(d, dict) and isinstance(d.get("days"), dict) else {"id": "", "days": {}, "sent": {}}
        _mem["d"].setdefault("sent", {})
    return _mem["d"]


def _save():
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    tmp = FILE + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_load(), f)
    os.replace(tmp, FILE)
    _mem["saved"] = time.time()


def save():
    """Keep the counts now (Pluto is stopping)."""
    try:
        with _lock:
            if _mem["d"] is not None:
                _save()
    except OSError:
        pass


def _bump(part, key):
    with _lock:
        day = _load()["days"].setdefault(today(), {"use": {}, "err": {}})
        if key in day[part] or len(day[part]) < 30:
            day[part][key] = min(99999, day[part].get(key, 0) + 1)
        if time.time() - _mem["saved"] > 20:
            try:
                _save()
            except OSError:
                pass


def used(kind):
    """One more use of this kind of thing (only counted if you said yes)."""
    if kind in FEATURES and on():
        _bump("use", kind)


def did(action):
    """Pluto finished something: counted by its kind, from Pluto's own name for it ("quick:volume" -> quick)."""
    a = str(action or "")
    used(JOBS.get(a) or KINDS.get(a.split(":")[0], ""))


def error(e=None, kind=""):
    """Pluto's own error: its type and the line of Pluto's code it happened at. Never its message (that could hold a name)."""
    if not on():
        return
    where = "pluto.py:0"
    for f in reversed(traceback.extract_tb(getattr(e, "__traceback__", None))):
        if os.path.dirname(os.path.abspath(f.filename)) in (paths.APP, HERE):
            where = f"{os.path.basename(f.filename).lower()}:{f.lineno}"
            break
    key = f"{where} {kind or type(e).__name__}"
    if ERROR.fullmatch(key):
        _bump("err", key)


def _system():
    if MAC:
        return "mac", ".".join(platform.mac_ver()[0].split(".")[:1]) or "0"
    return "windows", "11" if getattr(sys, "getwindowsversion", None) and sys.getwindowsversion().build >= 22000 else platform.release()[:12]


def report(day=None):
    """Exactly what is sent for a day."""
    with _lock:
        d, day = _load(), day or today()
        if not d.get("id"):
            d["id"] = uuid.uuid4().hex
        n = d["days"].get(day) or {"use": {}, "err": {}}
        name, number = _system()
        return {"id": d["id"], "day": day, "version": version(), "os": name, "os_version": number, "arch": "arm" if platform.machine().lower() in ("arm64", "aarch64") else "x64",
                "used": dict(n["use"]), "errors": dict(sorted(n["err"].items(), key=lambda x: -x[1])[:12])}


def preview():
    """What Settings shows. Before you've said yes there's no number and nothing counted, so it shows an example."""
    if on():
        return report()
    name, number = _system()
    return {"id": "(a random number, made only if you say yes)", "day": today(), "version": version(), "os": name, "os_version": number, "arch": "x64",
            "used": {"wake": 4, "timer": 1, "browser": 2}, "errors": {"voice.py:210 OSError": 1}}


def _post(body, timeout=12):
    if not URL.startswith("https://") and not URL.startswith("http://127.0.0.1:"):
        raise OSError("not a secure address")
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "User-Agent": "Pluto"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status == 200


def choose(yes):
    """Your answer. Yes: counting starts now, from zero. No: nothing more is sent, and what was sent is deleted."""
    s = settings()
    s["usage"] = bool(yes)
    save_settings(s)
    if yes:
        log("usage numbers: you said yes")
        return
    with _lock:
        was = _load().get("id")
        _mem["d"] = {"id": "", "days": {}, "sent": {}}
        if was:
            _mem["d"]["forget"] = was  # (kept until the server has been told: the internet may be off now)
        _save()
    log("usage numbers: you said no", "(and what was sent is being deleted)" if was else "")
    if was:
        threading.Thread(target=tick, daemon=True).start()


def tick(force=False):
    """Every few minutes: send what's due. True if something went out."""
    with _lock:
        d = _load()
        forget = d.get("forget")
    if forget:
        try:
            if _post({"forget": forget}):
                with _lock:
                    if _load().get("forget") == forget:
                        del _load()["forget"]
                        _save()
                log("usage numbers: deleted from the server")
                return True
        except (OSError, ValueError):
            return False  # (no internet: told next time)
    if not on() or settings().get("mode") == "offline":
        return False
    now, sent = time.time(), False
    with _lock:
        days = sorted(d["days"])
        due = [x for x in days if d["days"][x]["use"] and (x != today() and d["sent"].get(x) != "all" or x == today() and (force or now - _number(d["sent"].get(x)) > EVERY))]
    for day in due[-7:]:
        try:
            if not _post(report(day)):
                break
        except (OSError, ValueError):
            break
        sent = True
        with _lock:
            d["sent"][day] = "all" if day != today() else now
    with _lock:
        old = (datetime.date.today() - datetime.timedelta(days=8)).isoformat()
        d["days"] = {k: v for k, v in d["days"].items() if k > old}
        d["sent"] = {k: v for k, v in d["sent"].items() if k in d["days"]}
        if sent or time.time() - _mem["saved"] > 300:
            try:
                _save()
            except OSError:
                pass
    return sent


def _number(v):
    return v if isinstance(v, (int, float)) else 0.0


def rate(stars):
    """You pressed a star and Send, without an account: the number of stars and Pluto's version, nothing else. (Your press is
    the yes for this one message, whatever you chose for the usage numbers.)"""
    if stars not in (1, 2, 3, 4, 5):
        raise ValueError("stars")
    return _post({"stars": stars, "version": version(), "os": _system()[0]})


def start(quit_event):
    def run():
        while not quit_event.wait(240):
            try:
                tick()
            except Exception as e:  # noqa: BLE001  (never in Pluto's way)
                log("usage numbers: couldn't send", type(e).__name__)
    threading.Thread(target=run, daemon=True, name="usage").start()
