"""Teach Pluto your "Hey Pluto", like training "Hey Google" on a phone.

In the mic check you say "Hey Pluto" five times. Pluto keeps two things from that, on this PC only:
- how the quick ears write YOUR "Hey Pluto" ("hey brutal", "hi pluton"...): those now count as a call when your voice
  matches too;
- a sound print of each one (13 numbers every 10 ms: no recording is kept). When the quick ears aren't sure ("Pluto?",
  "Happy Pluto"), Pluto compares the start of what you said with your prints (a few milliseconds), instead of hearing it
  all again with the slow careful ears, so it answers at once. A voice that doesn't match is checked the old way.

A match is only ever used together with the words: a print alone never wakes Pluto, so the TV can't.
"""
import json
import os
import re
import threading
import time

import numpy as np

import paths

FILE = os.path.join(paths.DATA, "wake_voice.json")
RATE = 16000
NEED = 5           # "Hey Pluto"s to say
MIN_GOOD = 3       # ...of which at least this many must be clear
QUIET_S = 120      # training stops by itself after this long without a sample
HOP, WIN, BANDS, KEEP = 160, 400, 26, 13  # 10 ms steps, 25 ms windows, 26 mel bands, 13 coefficients
LONGEST_S = 1.8    # a "Hey Pluto" is shorter than this
_BANK = None


def _mel_bank():
    global _BANK
    if _BANK is None:
        mel = lambda f: 2595 * np.log10(1 + f / 700)  # noqa: E731
        hz = lambda m: 700 * (10 ** (m / 2595) - 1)  # noqa: E731
        pts = hz(np.linspace(mel(80), mel(7600), BANDS + 2))
        bins = np.floor((512 + 1) * pts / RATE).astype(int)
        bank = np.zeros((BANDS, 257))
        for b in range(1, BANDS + 1):
            lo, mid, hi = bins[b - 1], bins[b], bins[b + 1]
            bank[b - 1, lo:mid] = (np.arange(lo, mid) - lo) / max(1, mid - lo)
            bank[b - 1, mid:hi] = (hi - np.arange(mid, hi)) / max(1, hi - mid)
        n = np.arange(BANDS)
        dct = np.cos(np.pi / BANDS * (n[None, :] + 0.5) * np.arange(KEEP)[:, None])
        _BANK = (bank, dct)
    return _BANK


def speech(audio):
    """The part with a voice in it (quiet before and after cut off): float32, 16 kHz. Empty if there's no voice."""
    a = np.asarray(audio, dtype=np.float32).ravel()
    if len(a) < WIN:
        return a[:0]
    frames = len(a) // HOP
    loud = np.sqrt(np.mean(a[:frames * HOP].reshape(frames, HOP) ** 2, axis=1) + 1e-12)
    floor = max(np.percentile(loud, 10) * 3, loud.max() * 0.08, 1e-4)
    on = np.where(loud > floor)[0]
    if not len(on):
        return a[:0]
    return a[max(0, on[0] - 3) * HOP:min(frames, on[-1] + 4) * HOP]


def print_of(audio):
    """The sound print: frames x 13 (MFCC, each band's average taken away so the mic and room matter less)."""
    a = np.asarray(audio, dtype=np.float32).ravel()
    if len(a) < WIN:
        return np.zeros((0, KEEP), np.float32)
    a = np.append(a[0], a[1:] - 0.97 * a[:-1])
    n = 1 + (len(a) - WIN) // HOP
    idx = np.arange(WIN)[None, :] + HOP * np.arange(n)[:, None]
    spec = np.abs(np.fft.rfft(a[idx] * np.hamming(WIN), 512)) ** 2
    bank, dct = _mel_bank()
    feats = np.log(spec @ bank.T + 1e-9) @ dct.T
    feats -= feats.mean(axis=0)
    return (feats / (feats.std(axis=0) + 1e-6)).astype(np.float32)


def distance(template, query):
    """How far the start of `query` is from `template` (both prints): about 0.2 for the same words in the same voice,
    0.5 or more for other words. The query may go on after it ("Hey Pluto, open Chrome")."""
    t, q = np.asarray(template), np.asarray(query)
    n, m = len(t), len(q)
    if n < 5 or m < n // 2:
        return 9.0
    tn = t / (np.linalg.norm(t, axis=1, keepdims=True) + 1e-9)
    qn = q / (np.linalg.norm(q, axis=1, keepdims=True) + 1e-9)
    cost = 1.0 - tn @ qn.T  # n x m, 0 = same sound
    inf = np.inf
    D = np.full((n, m + 2), inf)  # (2 extra columns on the left for the j-2 step)
    start = min(m, 15)  # it may begin a little late
    D[0, 2:2 + start] = cost[0, :start]
    for i in range(1, n):
        row = np.minimum(D[i - 1, 1:m + 1], D[i - 1, :m])  # from (i-1, j-1) and (i-1, j-2)
        if i >= 2:
            row = np.minimum(row, D[i - 2, 1:m + 1] + cost[i - 1, :])  # from (i-2, j-1): the skipped row counts too
        D[i, 2:] = row + cost[i]
    lo, hi = max(1, n // 2), min(m, 2 * n)
    return float(np.min(D[n - 1, 2 + lo - 1:2 + hi]) / n) if hi >= lo else 9.0


def _words(text):
    return re.findall(r"[a-z']+", (text or "").lower())


# ---- your profile ----
def load():
    """Your trained "Hey Pluto", or None if Pluto hasn't learned it."""
    try:
        with open(FILE, encoding="utf-8") as f:
            p = json.load(f)
        prints = [np.asarray(x, dtype=np.float32) for x in p.get("prints", [])]
        if len(prints) < MIN_GOOD:
            return None
        return {"prints": prints, "limit": float(p.get("limit", 0.3)), "heard": [str(h) for h in p.get("heard", [])][:12],
                "made": p.get("made", "")}
    except (OSError, ValueError, TypeError):
        return None


def save(profile):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    data = {"prints": [np.round(p, 3).tolist() for p in profile["prints"]], "limit": round(profile["limit"], 4),
            "heard": profile["heard"], "made": profile.get("made", "")}
    with open(FILE + ".new", "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(FILE + ".new", FILE)


def forget():
    """Pluto forgets your voice (Pluto Control's "Forget my voice")."""
    try:
        os.remove(FILE)
    except OSError:
        pass


def build(samples, texts):
    """The profile from your "Hey Pluto"s (audio) and how the quick ears wrote each one; None if too few were clear."""
    prints = []
    for a in samples:
        s = speech(a)
        if 0.35 * RATE <= len(s) <= LONGEST_S * RATE:
            prints.append(print_of(s))
    if len(prints) < MIN_GOOD:
        return None
    pair = [distance(a, b) for i, a in enumerate(prints) for j, b in enumerate(prints) if i != j]
    limit = float(min(0.42, max(0.22, np.percentile(pair, 90) * 1.3)))  # your own spread, a little wider
    heard = []
    for t in texts:
        w = _words(t)[:2]
        phrase = " ".join(w)
        if len(w) == 2 and phrase not in heard and phrase not in ("hey pluto", "hi pluto", "ok pluto", "okay pluto"):
            heard.append(phrase)
    return {"prints": prints, "limit": limit, "heard": heard[:12], "made": time.strftime("%Y-%m-%d")}


def matches(audio, profile):
    """Does the start of this sound like YOUR "Hey Pluto"? (Closest print within your limit.)"""
    if not profile:
        return False
    s = speech(audio)[:int(RATE * (LONGEST_S + 1.2))]
    if len(s) < 0.3 * RATE:
        return False
    q = print_of(s)
    return min(distance(p, q) for p in profile["prints"]) <= profile["limit"]


def rest_after(text, profile):
    """'hey brutal open chrome' -> 'open chrome' if 'hey brutal' is how the ears write your "Hey Pluto"; else None."""
    if not profile:
        return None
    w = _words(text)
    for phrase in profile.get("heard", []):
        p = phrase.split()
        if w[:len(p)] == p:
            spans = list(re.finditer(r"[A-Za-z']+", text))
            return text[spans[len(p) - 1].end():].strip(" .,!?;:-") if len(spans) >= len(p) else ""
    return None


class Trainer:
    """Collects your "Hey Pluto"s while the mic check's "Teach Pluto your voice" is on."""

    def __init__(self, hear, on_done=None, need=NEED):
        self.hear, self.on_done, self.need = hear, on_done, need
        self.samples, self.texts, self.last, self.lock = [], [], "", threading.Lock()
        self.t, self.done, self.result = time.time(), False, ""

    def add(self, audio):
        """One utterance heard while training. True when the training has just finished."""
        with self.lock:
            if self.done:
                return False
            self.t = time.time()
            s = speech(audio)
            secs = len(s) / RATE
            if secs < 0.35:
                self.last = "too quiet: say it a little louder"
                return False
            if secs > LONGEST_S + 0.8:
                self.last = 'too long: say only "Hey Pluto"'
                return False
            text = (self.hear(audio) or "").strip()
            self.samples.append(audio)
            self.texts.append(text)
            self.last = f'heard "{text[:40]}"' if text else "heard it"
            if len(self.samples) < self.need:
                return False
            return self._finish()

    def _finish(self):
        self.done = True
        profile = build(self.samples, self.texts)
        self.samples = []  # (the sound itself is never kept)
        if profile is None:
            self.result = "Those weren't clear enough. Try again somewhere quieter."
        else:
            save(profile)
            self.result = "Learned your voice."
        if self.on_done:
            self.on_done(profile)
        return True

    def expired(self):
        return not self.done and time.time() - self.t > QUIET_S

    def state(self):
        return {"active": not self.done, "got": len(self.samples) if not self.done else self.need, "need": self.need,
                "last": self.last, "result": self.result}
