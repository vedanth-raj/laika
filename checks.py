"""Pluto's checks before what can't be undone, the way a careful person works: read a file before sending it (what it
really is, not what its name suggests), and look over a message before it goes (who it's to, what it says, what's
attached).

14 Dec 22:46: asked for "my 10th marksheet", the desktop agent picked 1000186245.pdf because "10" was in its name (a photo
of handwritten notes), typed it into a Gmail window left open by an earlier job (an application to a company), and
pressed Send. Nothing had read the file, and nothing had looked at who the mail was going to.

A check that can't be made (no internet, Google busy) never counts as a pass: the caller asks you instead.
"""
import os
import re
import time

FILE_PROMPT = """The user asked: "{task}"
A file is about to be {use}: "{name}". Its contents are below (or attached). Judge by what is IN it, not by its name.
In under 15 words, say what this file really is (for example "a Class 10 CBSE marksheet", "a photo of handwritten notes",
"Alex's resume for data science roles"). Then say whether it is the file the user meant.
Reply with JSON only: {{"is": "...", "right": true or false, "why": "if it isn't: why, in one sentence"}}"""

SEND_PROMPT = """You are the last check before a message is sent for the user, like a careful assistant looking over it.
Today is {today}.
WHAT THE USER ASKED (their own words, where given, matter most): "{task}"
ABOUT TO BE SENT:
{what}
It is NOT ok if any of these is true:
- It goes to someone the user didn't ask to write to. "Send me", "to me" or "myself" means the user themself (their own
  phone or their own address), never another person or a company. In a job search the user asked for, companies the
  agent found are fine.
- It is a message, mail or draft that was already there from earlier, not one written for this request.
- An attached file isn't what the user asked to send (judge by what the file IS, not its name).
- The words claim things that aren't true or that the user didn't ask to say, or are meant for someone else.
- It is unclear who it is for, or what the user wanted sent.
Reply with JSON only: {{"ok": true or false, "problem": "if not ok: what is wrong, in one plain sentence"}}"""

_FILES = {}  # (file, size, time, request, use) -> what it is: a file isn't read twice for the same request


def _ask(prompt, parts, log, budget):
    """The real AI. parts may be a function: then what's on the screen is only taken now, when it's really asked."""
    import resume
    return resume._ask_json(prompt, parts() if callable(parts) else parts, smart=True, tokens=500, log=log, budget=budget)


def look_at(path, task, use="attached and sent", ask=None, log=lambda *a: None, budget=40):
    """What a file really is, and whether it's the one meant: {"is", "right": True / False / None, "why"}.
    right None: it couldn't be checked (unreadable, offline, Google busy), so it isn't known to be right."""
    import docs
    name = os.path.basename(path)
    try:
        st = os.stat(path)
    except OSError:
        return {"is": "", "right": False, "why": f"{name} isn't there"}
    key = (os.path.normcase(os.path.abspath(path)), st.st_size, int(st.st_mtime), (task or "")[:600], use)
    if key in _FILES:
        return _FILES[key]
    words, whole, why = docs.read(path)
    if not words and whole is None:
        return {"is": "", "right": None, "why": why or f"I couldn't read {name}"}
    parts = [whole] if whole else [{"text": f"<<<\n{words[:8000]}\n>>>"}]
    got = (ask or _ask)(FILE_PROMPT.format(task=(task or "")[:600], use=use, name=name), parts, log, budget)
    if not isinstance(got, dict) or not isinstance(got.get("right"), bool):
        return {"is": "", "right": None, "why": "I couldn't check what's in it just now"}
    out = {"is": str(got.get("is", "")).strip()[:120], "right": got["right"], "why": str(got.get("why", "")).strip()[:200]}
    _FILES[key] = out
    return out


def look_over(task, what, parts=(), ask=None, log=lambda *a: None, budget=40):
    """The last look before something is sent: {"ok": True / False / None, "problem"}. ok None: it couldn't be checked.
    parts: what's on the screen, or a function that gets it (called only when the AI is really asked)."""
    got = (ask or _ask)(SEND_PROMPT.format(today=time.strftime("%d %B %Y"), task=(task or "")[:1500], what=(what or "")[:6000]),
                        parts if callable(parts) else list(parts), log, budget)
    if not isinstance(got, dict) or not isinstance(got.get("ok"), bool):
        return {"ok": None, "problem": "I couldn't double-check it just now"}
    return {"ok": got["ok"], "problem": str(got.get("problem", "")).strip()[:300]}


# A file's full path, as typed into a file window: C:\...\x.pdf, or /Users/.../x.pdf on a Mac
PATH = re.compile(r'^\s*"?((?:[A-Za-z]:\\|/(?:Users|Volumes)/)[^"<>|?*\r\n]+\.[A-Za-z0-9]{2,5})"?\s*$')


def typed_file(text):
    """The file whose full path this is, if it exists, else ''."""
    m = PATH.match(text or "")
    return m.group(1) if m and os.path.isfile(m.group(1)) else ""
