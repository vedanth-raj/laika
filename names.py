"""Which name did you say? Gemini Live hears names it doesn't know as names it does.

15 Dec 2026, real: "You can see the Antigravity on my screen, so prompt it to proceed" reached Pluto as "Prompt Integrately
to proceed". A website nobody had asked for was opened, and four corrections (one spelled out, letter by letter) came
back as "Integrately" again. The written transcript had "anti-gravity" in it, and Antigravity is an app on that laptop.

So a name in a request is compared with two things Pluto knows better: your own words as written down, and the names of
the apps on this laptop. Nothing here listens, sends or saves anything.
"""
import difflib
import re

# Letters said one by one: "A-N-T-I-G-R-A-V-I-T-Y", "N O T I O N" (five or more: "U S A" isn't a spelled name)
SPELLED = re.compile(r"\b[A-Za-z](?:(?:\s*[-.,]\s*|\s+)[A-Za-z]\b){4,}")
WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*")
# Apps named with an everyday word: hearing the word doesn't mean you named the app ("change my settings", "a clock")
EVERYDAY = {"settings", "photos", "paint", "clock", "camera", "calendar", "notes", "music", "maps", "weather", "people",
            "phone", "store", "terminal", "calculator", "recorder", "media", "movies", "films", "search", "control", "power",
            "system", "services", "computer", "network", "steps", "access", "excel", "teams", "project", "publisher"}
# Words that don't tell one job from another
SMALL = {"the", "a", "an", "my", "your", "their", "its", "please", "for", "me", "now", "just", "can", "you", "could", "pluto", "hey",
         "go", "ahead", "and", "with", "of", "on", "in", "to", "by", "it", "that", "this", "is", "from", "then", "so", "into", "at"}
CLOSE = 0.55       # how alike a capitalised name in the request must be to the app you named ('Integrately': 0.64)
CLOSE_PLAIN = 0.7  # ...and an ordinary word, which is less likely to be a misheard name
SPELT = 0.8        # spelled letters may be written down a little wrong ('A-N-T-I-G-R-A-T-E-L-Y': 0.82)
MAYBE = 0.6        # without your words to go by: alike enough to mention, never enough to change


def squash(s):
    """Only its letters and digits: 'anti-gravity' and 'Antigravity' are the same name."""
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def alike(a, b):
    return difflib.SequenceMatcher(None, squash(a), squash(b)).ratio()


def _known(apps):
    """{squashed name: name} of the apps ([{'name': ...}] or plain names), without names too short to be sure about."""
    out = {}
    for a in apps or ():
        name = a.get("name", "") if isinstance(a, dict) else str(a or "")
        if len(squash(name)) >= 5:
            out.setdefault(squash(name), name)
    return out


def said_app(words, apps):
    """The app you named in your own words ('the anti-gravity on my screen', 'A-N-T-I-G-R-A-V-I-T-Y'), or ''."""
    known = _known(apps)
    if not known or not words:
        return ""
    for m in SPELLED.finditer(words):  # you spelled it: nothing is clearer
        s = squash(m.group())
        if s in known:
            return known[s]
        best = max(known, key=lambda k: alike(s, k))
        if alike(s, best) >= SPELT:
            return known[best]
    toks = re.findall(r"[A-Za-z0-9]+", words)
    for size in (4, 3, 2, 1):  # the longest name first: 'YouTube Studio' before 'YouTube'
        for i in range(len(toks) - size + 1):
            s = squash("".join(toks[i:i + size]))
            if s in known and s not in EVERYDAY:
                return known[s]
    return ""


def wrong_word(request, app, words=""):
    """The word in the request that stands where the app you named should be ('Integrately' for Antigravity), or ''. Never a
    word you did say."""
    if not app or squash(app) in squash(request):
        return ""
    said, best = {squash(w) for w in WORD.findall(words or "")}, (0.0, "")
    for m in WORD.finditer(request or ""):
        w = m.group()
        if len(squash(w)) < 5 or squash(w) in said:
            continue
        r = alike(w, app)
        if r >= (CLOSE if w[0].isupper() and m.start() else CLOSE_PLAIN) and r > best[0]:
            best = (r, w)
    return best[1]


def swap(text, wrong, right):
    """The text with the misheard name put right."""
    return re.sub(rf"\b{re.escape(wrong)}\b", lambda m: right, text or "", flags=re.I) if wrong else (text or "")


def maybe(request, open_names):
    """(word, app): a name in the request that sounds like an app that's open now, or None. Only a hint: it may really be
    the name of something else."""
    known = _known(open_names)
    best = (MAYBE, None)
    for m in WORD.finditer(request or ""):
        w = m.group()
        if not w[0].isupper() or not m.start() or len(squash(w)) < 5 or squash(w) in known:
            continue
        for k, name in known.items():
            if k not in EVERYDAY and alike(w, k) >= best[0]:
                best = (alike(w, k), (w, name))
    return best[1]


def open_apps(titles, apps, most=15):
    """The apps with a window open, by name. Only names of apps on this laptop: never a page's, file's or chat's title."""
    known, out = _known(apps), []
    for t in titles or ():
        t = re.sub(r"^\(\d+\+?\)\s*", "", str(t or "").strip())  # "(3) WhatsApp": three unread
        parts = re.split(r"\s+[-–—|]\s+", t)
        name = known.get(squash(parts[-1])) or known.get(squash(t))
        if name and name not in out:
            out.append(name)
    return out[:most]


def _main_words(x):
    return set(re.findall(r"[a-z0-9']+", re.sub(r"\s*\(.*\)\s*$", "", (x or "").lower(), flags=re.S))) - SMALL


def shared(a, b):
    """How many of the words that matter two requests have in common."""
    return len(_main_words(a) & _main_words(b))


def same_job(request, task):
    """Is this the job that's already running, asked again? One says nothing the other doesn't ('send hi to Dad' while 'send
    hi to Mom' runs is another job: each has a name the other lacks)."""
    a, b = _main_words(request), _main_words(task)
    return len(a & b) >= 3 and (a <= b or b <= a)
