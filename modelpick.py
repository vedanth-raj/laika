"""Which Gemini models answer quickest on YOUR key, picked by Pluto itself.

Google adds, renames and shuts down models every few weeks, and which one is quick changes from day to day (18 Dec: one
answered in 0.8 s while the one Pluto asked first took 3.7 s). So, in the background: Pluto asks Google which models the
key may use, asks the likely quick ones one tiny question each (twice), and puts the quickest first. Once at the start and
then once a day, or at once when you paste a new key. A Store copy never needs an update just because a model changed.

Only the model list and two words go to Google, with your key as usual; nothing about you. What it found is kept in
cache/models.json (the order, the seconds, and a fingerprint of the key, never the key itself).
"""
import hashlib
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request

import paths

API = "https://generativelanguage.googleapis.com/v1beta/models"
CACHE = os.path.join(paths.DATA, "cache", "models.json")
DAY = 24 * 3600
TRIES = 2          # each model is asked twice (Google's free models vary from one answer to the next)
MOST = 6           # at most this many models are timed (they share the key's free limits)
SLOWEST = 8.0      # seconds: a model slower than this to say "OK" isn't one for quick steps
# A step model: Gemini Flash or Flash-Lite, any version ("gemini-3.1-flash-lite", "gemini-3-flash-preview",
# "gemini-flash-lite-latest"). Not the ones made for pictures, speech, live talk or long thinking.
STEP = re.compile(r"gemini-(?:\d+(?:\.\d+)?-)?flash(?:-lite)?(?:-preview(?:-[\d-]+)?|-latest|-\d{3})?")
NOT_STEP = re.compile(r"image|tts|audio|live|thinking|exp|embed|computer|robotics|native|vision|search", re.I)

_state = {"order": [], "secs": {}, "lives": [], "when": 0.0, "running": False}
_wake = threading.Event()


def _version(name):
    """'gemini-3.5-flash-lite' -> 3.5 (0 when there's no number, like 'gemini-flash-lite-latest')."""
    m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
    return float(m.group(1)) if m else 0.0


def fingerprint(key):
    """Which key the saved choice was made for, without keeping the key."""
    return hashlib.sha256(("pluto-models:" + (key or "")).encode()).hexdigest()[:16]


def listed(key, timeout=8):
    """The models this key may use: {name: [what it can do]} ({} if Google couldn't be asked)."""
    found, token = {}, ""
    for _ in range(5):  # (a few pages at most)
        url = API + "?pageSize=1000" + ("&pageToken=" + urllib.parse.quote(token) if token else "")
        req = urllib.request.Request(url, headers={"x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
        except (OSError, ValueError):
            return found
        for m in data.get("models", []):
            name = str(m.get("name", "")).replace("models/", "", 1)
            if name:
                found[name] = list(m.get("supportedGenerationMethods") or [])
        token = data.get("nextPageToken") or ""
        if not token:
            break
    return found


def step_models(found):
    """The likely quick models among those listed, most likely first: Flash-Lite before Flash, newer before older,
    finished ones before previews."""
    names = [n for n, can in found.items() if "generateContent" in can and STEP.fullmatch(n) and not NOT_STEP.search(n)]
    return sorted(names, key=lambda n: ("-lite" not in n, -_version(n), "preview" in n or "latest" in n, n))


SPECIAL = re.compile(r"translate|transcribe|robotics|thinking|tts", re.I)  # live models made for one job only


def live_models(found):
    """The models this key can hold a live talk with (not the ones that only translate or write down what's said)."""
    return sorted(n for n, can in found.items() if "bidiGenerateContent" in can and not SPECIAL.search(n))


def live_model(found, wanted):
    """The model for live talks: the one Pluto is set to use if this key has it, else the newest live one it has.
    'models/...' (or '' when the list has none)."""
    live = live_models(found)
    if not live:
        return ""
    want = (wanted or "").replace("models/", "", 1)
    if want in live:
        return "models/" + want
    return "models/" + sorted(live, key=lambda n: ("live" not in n, "preview" in n, -_version(n), n))[0]


def time_one(model, key, quick=False, timeout=SLOWEST):
    """Seconds this model takes to answer a two-word question, or None (busy, at its limit, retired, too slow)."""
    gen = {"maxOutputTokens": 8, "temperature": 0}
    if quick:
        gen["thinkingConfig"] = {"thinkingLevel": "minimal"}  # (as Pluto asks it during a task)
    body = {"contents": [{"role": "user", "parts": [{"text": "Reply with just: OK"}]}], "generationConfig": gen}
    req = urllib.request.Request(f"{API}/{model}:generateContent", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            json.load(r)
    except (OSError, ValueError):
        return None
    return time.time() - t


def measure(models, key, quick=(), tries=TRIES):
    """{model: average seconds} for the models that answered every time (asked at the same time, each one twice)."""
    out, threads = {}, []

    def run(m):
        times = []
        for _ in range(tries):
            s = time_one(m, key, quick=m in quick)
            if s is None:
                return
            times.append(s)
        out[m] = sum(times) / len(times)
    for m in models:
        th = threading.Thread(target=run, args=(m,), daemon=True, name="modelpick-time")
        th.start()
        threads.append(th)
    for th in threads:
        th.join(SLOWEST * tries + 5)
    return dict(out)


def choose(now, found, secs):
    """The new order: the ones that answered, quickest first; then the rest as they were. One Google no longer lists is
    left out (only when the list could be read, and never all of them)."""
    quick = sorted(secs, key=secs.get)
    rest = [m for m in now if m not in secs and (not found or m in found)]
    return list(dict.fromkeys(quick + rest)) or list(now)


def pick(key, now, quick=()):
    """Ask Google and time the likely ones: (order, seconds, the live models). Nothing changes if Google can't be reached."""
    found = listed(key)
    if not found:
        return list(now), {}, []
    likely = list(dict.fromkeys([m for m in now if m in found] + step_models(found)))[:MOST]
    secs = measure(likely, key, quick=quick)
    return choose(now, found, secs), secs, live_models(found)


def apply(order, lists, note=None, secs=None):
    """Put the order into Pluto's model lists (in place: every part of Pluto that holds one sees it at once), and tell
    Pluto how quick each one was."""
    if not order:
        return
    for lst in lists:
        lst[:] = list(order)
    if note is not None:
        for m, s in (secs or {}).items():
            note(m, s)


def _load():
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(what):
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE + ".new", "w", encoding="utf-8") as f:
            json.dump(what, f, indent=1)
        os.replace(CACHE + ".new", CACHE)
    except OSError:
        pass


def live(wanted):
    """The model for live talks ('models/...'): the one Pluto is set to use, unless this key doesn't have it (Google retired
    or renamed it); then the newest live one the key has."""
    lives = _state["lives"]
    return live_model({n: ["bidiGenerateContent"] for n in lives}, wanted) if lives else wanted


def again():
    """A new key was pasted: pick again now."""
    _wake.set()


def once(key_fn, lists, base, quick=(), note=None, log=lambda *a: None, wait=0.0):
    """One round: the saved choice if it's from today and for this key; else ask Google and time them. True if an order
    was put in place."""
    key = (key_fn() or "").strip()
    if not key:
        return False
    saved = _load()
    if saved.get("key") == fingerprint(key) and time.time() - float(saved.get("when") or 0) < DAY and saved.get("order"):
        apply(saved["order"], lists)  # chosen today for this key: used as it is, nothing asked
        _state.update(order=saved["order"], secs=saved.get("secs") or {}, lives=saved.get("lives") or [], when=float(saved["when"]))
        return True
    if wait and _wake.wait(wait):  # (after start-up has settled; at once for a new key)
        _wake.clear()
        key = (key_fn() or "").strip()
    try:
        order, secs, lives = pick(key, base, quick)
    except Exception as e:  # noqa: BLE001  (never a reason for Pluto to stop)
        log("models: couldn't pick", repr(e)[:120])
        return False
    if not secs:
        log("models: kept the usual order (Google didn't answer)")
        return False
    apply(order, lists, note, secs)
    _state.update(order=order, secs=secs, lives=lives, when=time.time())
    _save({"when": time.time(), "key": fingerprint(key), "order": order, "secs": {m: round(s, 2) for m, s in secs.items()}, "lives": lives})
    log("models: quickest first", ", ".join(f"{m} {secs[m]:.1f}s" for m in order if m in secs)[:300], f"| {len(lives)} live models")
    return True


def start(key_fn, lists, quick=(), note=None, log=lambda *a: None, first_wait=20.0):
    """Keep Pluto's model lists in the best order for the key, in the background. key_fn() gives the key ('' = none)."""
    if _state["running"] or not lists:
        return
    _state["running"] = True
    base = list(lists[0])

    def loop():
        wait = first_wait
        while True:
            once(key_fn, lists, base, quick, note, log, wait)
            # again a day after the last pick (in an hour when nothing could be picked), or at once for a new key
            left = DAY - (time.time() - _state["when"]) if _state["when"] else 3600
            if _wake.wait(max(60.0, left)):
                _wake.clear()
                _state["when"] = 0.0
                try:
                    os.remove(CACHE)  # (a new key: what was chosen for the old one doesn't count)
                except OSError:
                    pass
            wait = 0.0

    threading.Thread(target=loop, daemon=True, name="modelpick").start()
