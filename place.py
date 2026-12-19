"""Where you are: the app or site you're using, so what you ask next is done there.

16 Dec 2026, asked for: "if the user asked to open WhatsApp, and after a while asks to message a guy or search for this guy,
it should search in the same already opened WhatsApp only, similar for all applications, even mail ... in case of doubt
Pluto should ask". Until then "search for Rahul" went to Google, seconds after Pluto had opened WhatsApp.

decide() takes your words, the window in front, the other open windows and the app Pluto last used for you, and answers:
  in      do it there (your words say it's for an app like this one)
  ask     it could be meant for there or for the web: one short question
  brain   "message him", "search for this guy": done there, but the brain has to work out who that is
  None    it has nothing to do with a place: Pluto goes on as always

Only names from the list below are ever used: never a page's, chat's, mail's or document's title. Nothing here clicks,
types, sends or saves anything. The same on Windows and on a Mac.
"""
import re
import time
import urllib.parse

KEEP = 45 * 60    # seconds the app Pluto last used for you still counts as where you are, if it's still open
OTHER = "Google"  # where a search goes when it isn't for the app you're in

# name: (what it's for, how its window, page or program is called, other things people call it)
KNOWN = {
    "WhatsApp": ("chat", r"whatsapp(?: web| business| beta)?", r"whats ?app"), "Telegram": ("chat", r"telegram(?: web| desktop)?", r"telegram"),
    "Signal": ("chat", r"signal", ""), "Discord": ("chat", r"discord", r"discord"), "Slack": ("chat", r"slack", r"slack"),
    "Microsoft Teams": ("chat", r"(?:microsoft )?teams(?: \(.*\))?", r"(?:microsoft )?teams"), "Messenger": ("chat", r"messenger", r"messenger"),
    "Instagram": ("chat", r"instagram", r"insta(?:gram)?"), "Messages": ("chat", r"messages|google messages(?: for web)?", ""), "Skype": ("chat", r"skype", r"skype"),
    "Gmail": ("mail", r"gmail", r"g ?mail"), "Outlook": ("mail", r"(?:microsoft )?outlook(?: \(.*\))?", r"outlook"), "Mail": ("mail", r"mail", ""),
    "Thunderbird": ("mail", r"mozilla thunderbird|thunderbird", r"thunderbird"), "Yahoo Mail": ("mail", r"yahoo mail", r"yahoo mail"),
    "Spotify": ("music", r"spotify(?: premium| free)?", r"spotify"), "Apple Music": ("music", r"apple music|music", r"apple music"),
    "YouTube Music": ("music", r"youtube music", r"youtube music"), "JioSaavn": ("music", r"jio ?saavn", r"(?:jio )?saavn"),
    "YouTube": ("video", r"youtube", r"you ?tube"), "Netflix": ("video", r"netflix", r"netflix"), "Prime Video": ("video", r"(?:amazon )?prime video", r"prime video"),
    "JioHotstar": ("video", r"(?:jio|disney\+? ?)?hotstar", r"(?:jio ?)?hotstar"),
    "Amazon": ("shop", r"amazon(?:\.[a-z.]{2,6})?", r"amazon"), "Flipkart": ("shop", r"flipkart(?:\.com)?", r"flipkart"), "Myntra": ("shop", r"myntra", r"myntra"),
    "Meesho": ("shop", r"meesho(?:\.com)?", r"meesho"), "Swiggy": ("shop", r"swiggy", r"swiggy"), "Zomato": ("shop", r"zomato", r"zomato"),
    "Blinkit": ("shop", r"blinkit", r"blinkit"), "Zepto": ("shop", r"zepto", r"zepto"),
    "File Explorer": ("files", r"file explorer|windows explorer", r"(?:file|windows) explorer"), "Finder": ("files", r"finder", r"finder"),
    "Google Drive": ("files", r"google drive", r"(?:google |my )drive"), "Settings": ("settings", r"settings", ""),
    "System Settings": ("settings", r"system (?:settings|preferences)", ""),
    "LinkedIn": ("site", r"linkedin", r"linked ?in"), "GitHub": ("site", r"github", r"git ?hub"), "Reddit": ("site", r"reddit", r"reddit"),
    "Wikipedia": ("site", r"wikipedia", r"wikipedia"), "Google Maps": ("site", r"google maps", r"(?:google )?maps"),
    "Pinterest": ("site", r"pinterest", r"pinterest"), "Facebook": ("site", r"facebook", r"facebook"),
    "Naukri": ("site", r"naukri(?:\.com)?", r"naukri"), "Internshala": ("site", r"internshala", r"internshala"), "Indeed": ("site", r"indeed(?:\.com)?", r"indeed"),
    "Udemy": ("site", r"udemy", r"udemy"), "Coursera": ("site", r"coursera", r"coursera"), "Notion": ("site", r"notion", r"notion"),
}
# Programs whose window may only show a song's or a chat's name
PROGRAMS = {"whatsapp": "WhatsApp", "whatsapp.root": "WhatsApp", "telegram": "Telegram", "signal": "Signal", "discord": "Discord", "slack": "Slack",
            "ms-teams": "Microsoft Teams", "teams": "Microsoft Teams", "spotify": "Spotify", "outlook": "Outlook", "olk": "Outlook",
            "thunderbird": "Thunderbird", "explorer": "File Explorer", "systemsettings": "Settings", "applemusic": "Apple Music", "notion": "Notion"}
BROWSER = re.compile(r"chrome|chromium|edge|firefox|brave|opera|vivaldi|\barc\b|safari", re.I)
# Sites whose search is an address: the results show at once, in the same tab. {} is what you're looking for.
SEARCH_AT = {"YouTube": "https://www.youtube.com/results?search_query={}", "Flipkart": "https://www.flipkart.com/search?q={}",
             "LinkedIn": "https://www.linkedin.com/search/results/all/?keywords={}", "GitHub": "https://github.com/search?q={}",
             "Reddit": "https://www.reddit.com/search/?q={}", "Wikipedia": "https://en.wikipedia.org/w/index.php?search={}",
             "Google Maps": "https://www.google.com/maps/search/{}", "Pinterest": "https://www.pinterest.com/search/pins/?q={}",
             "YouTube Music": "https://music.youtube.com/search?q={}"}

NAMED = re.compile(r"\b(?:" + "|".join(sorted((w for _k, _t, w in KNOWN.values() if w), key=len, reverse=True)) + r")\b", re.I)
# Somewhere else, in so many words
ELSEWHERE = re.compile(r"\b(?:google|chrome|browser|internet|online|web|website|web ?site|chat ?gpt|gemini|claude|perplexity|bing|\w+\.(?:com|in|org|net|io))\b|"
                       r"\bon (?:my|the) (?:pc|laptop|computer|phone|desktop)\b|"
                       r"\bin (?:my |the )?(?:downloads?|documents?|pictures|folders?|files|notes|calendar|settings|contacts)\b", re.I)
POLITE = re.compile(r"^(?:(?:hey |ok |okay )?pluto|please|can you|could you|will you|would you|just|now|ok|okay|so|and|then|also|go ahead and|"
                    r"i want you to|i want to|i need to|i'd like to|let's|help me|kindly)\b[\s,]*", re.I)
ENDS = re.compile(r"[\s,]*\b(?:please|for me|right now|now|quickly|once|okay|ok)$", re.I)

SEARCH = re.compile(r"(?P<verb>search(?: up)?|look|find(?: me| out)?|check(?= for )|look up|lookup)(?: for| through)? (?P<what>.+)", re.I)
PLAY = re.compile(r"play (?:me )?(?P<what>.+)", re.I)
CHAT_OF = re.compile(r"(?:open|go to|show(?: me)?|switch to)(?: the| my)? (?P<what>.+?)(?:'s|’s)? (?P<kind>group chat|chat|group|conversation|messages|dms?)", re.I)
MESSAGE = re.compile(r"(?:(?:message|msg|text|ping|dm)\s+(?!me\b|us\b)(?P<a>\S.*)|tell\s+(?!me\b|us\b|a\b|an\b|the\b|some\b|your\b)(?P<b>\S.*)|"
                     r"send\s+(?!me\b|us\b)(?P<c>\S.*)|(?:reply|respond)\b\s*(?P<d>.*)|"
                     r"(?:video |voice |whatsapp )?call\s+(?!me\b|us\b|it\b|this\b)(?P<e>\S.*))", re.I)
MAILISH = re.compile(r"\b(?:e-?mails?|mails?|inbox|newsletters?|gmail|subject|unsubscribe)\b|@", re.I)
# Who or what only makes sense after what was said before, or with the screen in view
WHO = re.compile(r"^(?:for )?(?:him|her|them|it|this|that|these|those|(?:his|her|their) \w+|(?:this|that|same|the same) (?:guy|person|man|woman|girl|boy|one|contact|number|name|chat|"
                 r"group|mail|email|thing|user|fellow)|the (?:guy|person|man|woman|girl|boy|one|contact|chat|group|mail|email|user|fellow)$)\b", re.I)
ABOUT_PEOPLE = re.compile(r"\b(?:chats?|messages?|msgs?|texts?|groups?|contacts?|number|photos?|pics?|pictures?|voice notes?|links?|status|guy|person|him|her|them|"
                          r"mom|mum|mummy|amma|dad|daddy|nanna|papa|bro|brother|sister|sis|friend|uncle|aunty|aunt|sir|ma'?am|madam|boss|sent|shared|said|told|"
                          r"texted|forwarded)\b", re.I)
IN_MAIL = re.compile(r"\b(?:mails?|e-?mails?|inbox|from|sent|invoices?|receipts?|orders?|bookings?|tickets?|statements?|attachments?|newsletters?|offer letter|"
                     r"subject|spam|drafts?)\b", re.I)
FILEISH = re.compile(r"\b(?:files?|folders?|documents?|docs?|pdfs?|photos?|pictures?|images?|videos?|resume|notes|ppts?|presentations?|sheets?|zip|named|called)\b", re.I)
SETTING = re.compile(r"\b(?:wi-?fi|bluetooth|display|brightness|sound|volume|battery|power|privacy|updates?|apps?|keyboard|mouse|trackpad|touchpad|language|time|"
                     r"date|wallpaper|themes?|dark mode|notifications?|storage|fonts?|printers?|accounts?|passwords?|vpn|network|camera|microphone|startup|default)\b", re.I)
# Plainly a question for the web, whatever is open
WEB = re.compile(r"^(?:how|what|why|who|when|where|which|is|are|does|do|can)\b|\b(?:weather|news|near me|nearby|flights?|trains?|hotels?|restaurants?|recipes?|"
                 r"meaning of|definition|prices?|cheapest|score|stock|exchange rate|tutorials?|lyrics|syllabus|exam dates?|directions to)\b", re.I)
NEW_THING = re.compile(r"^(?:an?|some|new|the best|best|good|cool|nice|top|any)\b", re.I)
# Things people shop for, study or read up on, not people: in a chat or your mail, not clear enough to just do
THINGS = re.compile(r"\b(?:earbuds?|headphones?|laptops?|phones?|mobiles?|shoes|clothes|jobs?|internships?|courses?|colleges?|universit(?:y|ies)|companies|movies?|"
                    r"songs?|music|games?|images|wallpapers?|animations?|templates?|examples?|projects?|ideas|research|papers?|datasets?|models?|code|software|apps?|"
                    r"websites?|places|tourism|visa|scholarships?)\b", re.I)


class Spot:
    """An app or site you're in. page: it's a page in a browser; host: its address, when the window says it (Amazon.in)."""
    __slots__ = ("name", "kind", "page", "host", "front")

    def __init__(self, name, page=False, host="", front=False):
        self.name, self.kind, self.page, self.host, self.front = name, KNOWN[name][0], page, host, front

    def __repr__(self):
        return f"<{self.name}{' page' if self.page else ''}{' in front' if self.front else ''}>"


def _site(part):
    """The known app or site this piece of a window's title names, or ''."""
    part = part.strip()
    return next((name for name, (_kind, title, _words) in KNOWN.items() if re.fullmatch(title, part, re.I)), "")


def spot(title, program="", front=False):
    """The known app or site in this window, or None. program: its program file ('spotify.exe'), where the system says."""
    t = re.sub(r"[​-‏‪-‮⁠﻿]", "", str(title or "")).strip()  # (WhatsApp and Edge put invisible marks in)
    t = re.sub(r"^\(\d+\+?\)\s*", "", t)  # "(3) WhatsApp"
    parts = [p.strip() for p in re.split(r"\s+[-–—|·•]\s+", t) if p.strip()]
    exe = re.sub(r"\.exe$", "", str(program or "").lower())
    if not parts:
        return None
    if exe in PROGRAMS:
        return Spot(PROGRAMS[exe], front=front)
    if len(parts) > 1 and BROWSER.search(parts[-1]):
        pages = [re.sub(r"\s*\(\d+\+?\)$", "", p) for p in parts[:-1]]
        for p in reversed(pages):
            name = _site(p)
            if name and name not in ("Mail", "Messages", "Settings", "System Settings", "Finder", "File Explorer", "Signal", "Apple Music"):
                return Spot(name, page=True, host=p.lower() if name == "Amazon" and "." in p else "", front=front)
        start = re.match(r"(amazon\.[a-z.]{2,6})(?![a-z])", pages[0], re.I)  # "Amazon.in : earbuds"
        return Spot("Amazon", page=True, host=start.group(1).lower().rstrip("."), front=front) if start else None
    name = _site(parts[-1])
    return Spot(name, front=front) if name else None


def named(text):
    """The known app or site these words name, or ''."""
    m = NAMED.search(text or "")
    return next((n for n, (_k, _t, w) in KNOWN.items() if w and re.fullmatch(w, m.group(), re.I)), "") if m else ""


def clean(text, ends=True):
    """Your words without the politeness around them. ends=False: only in front, because the last words may be part of a
    message ("tell Rahul I'm coming now")."""
    t = re.sub(r"\s+", " ", str(text or "")).strip().rstrip(".!?,").strip()
    while True:
        s = POLITE.sub("", t, count=1).strip()
        s = ENDS.sub("", s).strip() if ends else s
        if s == t or not s:
            return t
        t = s


def wants(text):
    """(what kind of thing, its object) for something people do inside an app, or None: ('search', 'Rahul'), ('open', 'Rahul'),
    ('message', 'Rahul saying hi'), ('reply', 'thanks'), ('call', 'Mom'), ('play', 'Tum Hi Ho')."""
    t = clean(text)
    if len(t.split()) > 40:
        return None
    m = CHAT_OF.fullmatch(t)
    if m:
        return "open", m.group("what").strip() + (" group" if "group" in m.group("kind").lower() else "")
    m = SEARCH.fullmatch(t)
    if m and not re.match(r"(?:out|if|whether|that (?!guy|person|man|woman|girl|boy|one|contact|number|chat|group|mail|message)|at|into|like|after|up|everything|my battery)\b", m.group("what"), re.I):
        return ("search" if re.match(r"search|look", m.group("verb"), re.I) else "find"), m.group("what").strip()
    m = MESSAGE.fullmatch(clean(text, ends=False))
    if m:
        kind = "reply" if m.group("d") is not None else "call" if m.group("e") else "message"
        return kind, next((g for g in m.groups() if g is not None), "").strip()
    m = PLAY.fullmatch(t)
    return ("play", m.group("what").strip()) if m else None


def fits(s, want):
    """Is this the kind of thing people do in that app?"""
    kind = want[0]
    if kind in ("search", "find"):
        return True
    if kind == "play":
        return s.kind in ("music", "video")
    if kind == "reply":
        return s.kind in ("chat", "mail")
    if kind == "message" and MAILISH.search(want[1]):
        return s.kind == "mail"
    return s.kind == "chat"


def sure(want, s):
    """For a search: 'in' (it's for this app), 'web' (it plainly isn't) or 'ask' (it could be either)."""
    kind, what = want
    if kind not in ("search", "find") or s.kind == "video":
        return "in"
    n, firm = len(what.split()), kind == "search"  # "find a nice animation" isn't worded as a search in an app: no question about it
    if s.kind in ("music", "shop", "site"):
        return "web" if re.match(r"(?:how|what|why|who|when|where)\b", what, re.I) or re.search(r"\b(?:weather|news|near me)\b", what, re.I) else "in"
    if s.kind == "files":
        return "in" if FILEISH.search(what) else "web" if WEB.search(what) or NEW_THING.match(what) else "in" if n <= 5 else "ask" if firm else "web"
    if s.kind == "settings":
        return "web" if WEB.search(what) or NEW_THING.match(what) else "in" if SETTING.search(what) and n <= 6 else "ask" if firm else "web"
    if (ABOUT_PEOPLE if s.kind == "chat" else IN_MAIL).search(what) and not re.match(r"(?:how|what|why|when|where)\b", what, re.I):
        return "in"
    if WEB.search(what) or NEW_THING.match(what):
        return "web"
    if THINGS.search(what):
        return "ask" if firm else "web"
    if n <= 3 or (n <= 5 and len(re.findall(r"\b[A-Z][a-z]+", what)) >= n - 1):  # a name: "Rahul Sharma", "STME group"
        return "in"
    return "ask" if firm else "web"


LAST = {"spot": None, "t": 0.0}  # the app or site Pluto last used for you


def used(name, page=False):
    """Pluto just opened this for you, or did something in it. A name that isn't on the list changes nothing."""
    known = name if name in KNOWN else named(name) or _site(str(name or ""))
    if known:
        LAST.update(spot=Spot(known, page=page), t=time.time())
    return known


def left(name=""):
    """You closed it (or everything, with no name): it isn't where you are any more."""
    if LAST["spot"] is not None and (not name or (named(name) or _site(name)) == LAST["spot"].name):
        LAST.update(spot=None, t=0.0)


def _last(now=None):
    return LAST["spot"] if LAST["spot"] is not None and (now or time.time()) - LAST["t"] < KEEP else None


def placed(text):
    """The app or site these words name as the place to do it ("on Telegram", "search Amazon for ...", "WhatsApp Mom"), or ''.
    "The mail from Amazon" and "tell Rahul about the Netflix plan" only mention one."""
    for m in NAMED.finditer(text or ""):
        before, after = text[:m.start()].rstrip().lower(), text[m.end():].lower()
        if re.search(r"\b(?:on|in|via|using|through|into|onto|open|to)(?: the| my)?$", before) or not before or \
                (re.search(r"^(?:search|look|find)(?: in| on| through)?(?: the| my)?$", before) and re.match(r"(?: app)? for ", after)):
            return named(m.group())
    return ""


def _said_where(said, want, spots):
    """You named the place yourself: "search for X in WhatsApp", "search Amazon for X". (Never a Google search for "X in WhatsApp".)"""
    name = placed(said)
    words = KNOWN[name][2]
    if want[0] not in ("search", "find"):
        return None  # the usual ways understand those
    m = re.match(rf"(?:search|look|find)(?: in| on| through)? (?:the |my )?(?:{words})(?: app)? for (.+)", said, re.I)
    if m:
        what = m.group(1)
    else:
        m = re.search(rf"\s*\b(?:on|in|using|from|through|via)\s+(?:the |my )?(?:{words})(?: app| website| site)?$", said, re.I)
        inner = SEARCH.fullmatch(said[:m.start()]) if m else None
        what = inner.group("what") if inner else ""
    if not what.strip() or placed(what):
        return None
    here = next((x for x in spots if x.name == name), None) or Spot(name)
    return {"do": "brain" if WHO.match(what) else "in", "spot": here, "want": (want[0], what.strip()), "other": "", "named": True}


def decide(text, windows=(), now=None, have=()):
    """What to do with these words, given where you are. windows: [(title, program, in front)], front to back. have: the chat
    apps on this computer, open or not.
    Returns None, or {'do': 'in' | 'ask' | 'brain', 'spot': Spot, 'want': (kind, what), 'other': 'Google' or another app's name}."""
    said = clean(text)
    want = wants(said)
    if not want or re.search(r"\b(?:and then|then|after that)\b|\band (?:open|send|tell|message|play|search|find|close|summari[sz]e|reply|delete)\b", said, re.I):
        return None  # several things in one: the brain and the agents see to those
    spots = [x for x in (spot(t, p, f) for t, p, f in windows or ()) if x is not None]
    if placed(said):
        return _said_where(said, want, spots)
    chatting = want[0] in ("message", "reply", "call")
    if ELSEWHERE.search(said) and (not chatting or re.search(r"\b(?:google|chrome|browser|calendar)\b", said, re.I)):
        return None
    if chatting and re.search(r"\bto (?:my phone|my email|myself|my mail)\b", said, re.I):
        return None
    front, last = next((x for x in spots if x.front), None), _last(now)
    still = next((x for x in spots if last is not None and x.name == last.name), None)
    searching = want[0] in ("search", "find")
    if front is not None and fits(front, want):
        here = front
    elif last is not None and fits(last, want) and (still is not None or not searching):
        here = still or last
        if searching and sure(want, here) == "in" and not WHO.match(want[1]) and not ABOUT_PEOPLE.search(want[1]) and any(f for _t, _p, f in windows or ()):
            return {"do": "ask", "spot": here, "want": want, "other": OTHER}  # you've since turned to something else: it may be meant for either
    elif not searching and want[0] != "play":  # "message Rahul", and a chat app is open somewhere
        chats = list({x.name: x for x in spots if fits(x, want)}.values())
        if not chats or want[0] == "reply":
            return None
        if len(chats) > 1:
            return {"do": "ask", "spot": chats[0], "want": want, "other": chats[1].name}
        here, other = chats[0], next((n for n in have if n != chats[0].name), "")
        if other and here.name != "WhatsApp":  # only Telegram happens to be open behind something else: a message isn't sent on a guess
            return {"do": "ask", "spot": here, "want": want, "other": other}
    else:
        return None
    how = sure(want, here)
    if how == "web":
        return None
    if how == "ask":
        return {"do": "ask", "spot": here, "want": want, "other": OTHER}
    vague = WHO.match(want[1]) or (want[0] == "message" and re.search(r"\bto (?:him|her|them|this (?:guy|person)|that (?:guy|person))\b", want[1], re.I))
    return {"do": "brain" if vague else "in", "spot": here, "want": want, "other": ""}


def question(d):
    """The one short question when it could be meant for either."""
    if d["other"] != OTHER:
        return f"[curious] On {d['spot'].name}, or on {d['other']}?"
    return f"[curious] Should I look for that in {d['spot'].name}, or on {OTHER}?"


HERE_WORDS = re.compile(r"\b(?:here|in (?:it|there|that|this)|there|same|this one|the first|first|yes|yeah|yep|haan|avunu)\b", re.I)
AWAY_WORDS = re.compile(r"\b(?:google|web|internet|online|chrome|browser|outside|else ?where|(?:some|any)where else|the second|second|other|no|nope|not (?:there|in))\b", re.I)


def answer(d, words):
    """Your answer to question(d): 'in', 'other', or '' when it's neither (a new request)."""
    w = str(words or "")
    if len(w.split()) > 7:
        return ""
    if named(w):
        return "in" if named(w) == d["spot"].name else "other" if named(w) == d["other"] else ""
    return "other" if AWAY_WORDS.search(w) else "in" if HERE_WORDS.search(w) else ""


def task(d, text):
    """Your words with the place in them, as the agents and the quick WhatsApp way read them best."""
    s, (kind, what) = d["spot"], d["want"]
    if s.kind == "chat" and kind in ("search", "find", "open"):
        people = re.sub(r"^(?:the|my)\s+", "", what, flags=re.I)
        plain = kind == "open" or (len(people.split()) <= 4 and not re.search(
            r"\b(?:messages?|msgs?|texts?|photos?|pics?|links?|said|sent|told|shared|about|details)\b", people, re.I))
        return f"open {people} in {s.name}" if plain else f"search for {what} in {s.name} and tell me what you find"
    if s.kind == "mail" and kind in ("search", "find"):
        return f"find {what} in {s.name} and tell me what you find"
    if kind in ("search", "find"):
        return f"search for {what} in {s.name}"
    said = clean(text, ends=kind == "play")
    return f"{said} {'in' if kind == 'reply' else 'on'} {s.name}"


def note(s):
    """For the agent: the app or page is open already, so nothing else is opened for this job."""
    if s.page:
        return (f" (Do it in the {s.name} page that's already open in the browser window on the screen: "
                "don't open another tab, window, app or website for it.)")
    return f" (Do it in the {s.name} window that's already open: don't open another app, window or website for it.)"


def address(s, what):
    """This site's own search for it, as an address ('' if it has none, or isn't known)."""
    q = urllib.parse.quote_plus(what)
    if s.name == "Amazon":
        return f"https://www.{s.host}/s?k={q}" if s.host else ""
    return SEARCH_AT[s.name].format(urllib.parse.quote(what) if s.name == "Google Maps" else q) if s.name in SEARCH_AT else ""


def context(windows=(), user=""):
    """For the brain: where they are, so it writes the place into the job itself. '' when that isn't a known app or site."""
    spots = [x for x in (spot(t, p, f) for t, p, f in windows or ()) if x is not None]
    here, last = next((x for x in spots if x.front), None), _last()
    at = here or last
    if at is None:
        return ""
    also = f" You last used {last.name} for them, {int((time.time() - LAST['t']) / 60)} min ago." if last is not None and last.name != at.name else ""
    return (f" {user + ' is' if user else 'They are'} in {at.name} now.{also} What they ask next is nearly always about the app they're in: do it there, and "
            f"write \"in {at.name}\" into the job yourself. Don't search Google or open something else for it unless they say so, or it plainly has nothing "
            f"to do with {at.name}. If you really can't tell, ask one short question first: in {at.name}, or somewhere else?")
