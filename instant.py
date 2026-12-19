"""Jobs done in about a second: one quick question to the fastest model, then straight to it, with no screenshots.

Most spoken jobs don't need anyone to look at the screen: "open my downloads folder", "make a folder called Reports on
my desktop", "how much space is left on C?", "search Amazon for running shoes", "show me flights to Goa on Google".
The step-by-step agent took 4 s a step for those (19 Dec log: 44 steps, 2.5 minutes, for one small Excel job). Here the
fastest model (picked from your key by modelpick.py) answers once, in about 0.7 s, with the quickest way:

- open:  a web address (a site's own search page, in YOUR browser), a file or folder, or an app;
- shell: one PowerShell command, checked by the same safety rules as the desktop agent's (anything risky goes to the
         agent, which asks you first). PowerShell stays started, so it runs in a few hundredths of a second;
- agent: it needs to see the screen. If the first step is surely "open X", X opens at once and the agent carries on.

Messages, mail, payments, bookings, deleting, signing in: never here; the agent does those, with its yes/no questions.
A plan that worked is remembered (cache/instant.json), so asking again needs no model at all.
"""
import base64
import json
import os
import queue
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request

import paths

API = "https://generativelanguage.googleapis.com/v1beta/models"
CACHE = os.path.join(paths.DATA, "cache", "instant.json")
WAIT = 1.2      # seconds before the next model is asked too (the first answer wins)
LONGEST = 2.6   # seconds: no plan by then, and the agent does it as usual
KEEP = 300      # plans remembered
# Never planned blind: these need the agent's eyes and its "should I?" questions.
AGENT_ONLY = re.compile(r"\b(send|message|text|whatsapp|telegram|mail|e-?mail|reply|post|tweet|comment|pay|payment|buy|order|"
                        r"book|purchase|transfer|delete|remove|erase|wipe|uninstall|format|password|log ?in|sign ?in|login|"
                        r"otp|code|fill|form|apply|submit|call|share|upload)\b", re.I)
PROMPT = r"""You turn one spoken request into the fastest way to do it on the user's Windows PC, without looking at the screen.
Reply with JSON only: {"kind": "open" | "shell" | "agent", "target": "", "ps": "", "say": "", "first": ""}

- "open": one thing opened at once. target = a full https:// address, a folder ({Downloads}, {Desktop}, {Documents},
  {Pictures} or a full path), a full file path, or an app's name.
  For a search on a site, build that site's own search address, e.g.
  YouTube https://www.youtube.com/results?search_query=WORDS  Amazon https://www.amazon.in/s?k=WORDS
  Flipkart https://www.flipkart.com/search?q=WORDS  Google https://www.google.com/search?q=WORDS
  Maps https://www.google.com/maps/search/WORDS  Wikipedia https://en.wikipedia.org/wiki/Special:Search?search=WORDS
  GitHub https://github.com/search?q=WORDS  LinkedIn jobs https://www.linkedin.com/jobs/search/?keywords=WORDS
  Flights https://www.google.com/travel/flights?q=WORDS  A site by name only: its home page.
- "shell": ONE Windows PowerShell 5.1 command that does all of it and finishes in seconds: files and folders (create, copy,
  move, rename, list, find), system information (disk space, battery, IP, Wi-Fi name, uptime, RAM, CPU), opening things,
  settings pages (Start-Process ms-settings:...). For the user's folders write {Desktop}, {Documents}, {Downloads},
  {Pictures}, {Music}, {Videos} or {Home} (Pluto puts the real path in), e.g. New-Item -ItemType Directory -Path "{Desktop}\Reports".
  Keep it plain: no $( ), no variables, no -Force. Change only what was asked. Never delete anything. Never download.
  Never use Read-Host.
  say = the short sentence Pluto speaks; write {out} where the command's printed result belongs when the user asked a
  question. Keep printed results short (Select-Object, round numbers to 1 decimal, one line).
- "agent": it needs eyes or several screens: clicking or typing inside an app or a web page, reading a page or a document,
  anything you are not sure of. first = a web address or app name that surely comes first (else "").

Never invent personal details (names, numbers, addresses, accounts). If in doubt, "agent"."""
SCHEMA = {"type": "object", "properties": {
    "kind": {"type": "string", "enum": ["open", "shell", "agent"]}, "target": {"type": "string"}, "ps": {"type": "string"},
    "say": {"type": "string"}, "first": {"type": "string"}}, "required": ["kind"]}


# ---- PowerShell that stays started (0.37 s to start one, a few hundredths to use one already running) ----
HOST = r"""
$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$start = (Get-Location).Path
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $cmd = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($line))
    Set-Location $start
    $global:LASTEXITCODE = 0
    $res = @(try { & ([scriptblock]::Create($cmd)) 2>&1 } catch { $_ })
    $errs = @($res | Where-Object { $_ -is [System.Management.Automation.ErrorRecord] })
    $outs = @($res | Where-Object { $_ -isnot [System.Management.Automation.ErrorRecord] })
    $o = ($outs | Out-String -Width 4096).Trim()
    $e = (@($errs | ForEach-Object { $_.ToString() }) -join "`n").Trim()
    $c = if ($errs.Count) { 1 } elseif ($global:LASTEXITCODE) { [int]$global:LASTEXITCODE } else { 0 }
    $json = @{ o = $o; e = $e; c = $c } | ConvertTo-Json -Compress
    [Console]::Out.WriteLine('@@PLUTO@@' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json)))
    [Console]::Out.Flush()
}
"""


class Warm:
    """One hidden PowerShell kept running; each command runs in its own scope, from the same folder, one at a time."""

    def __init__(self):
        self.p, self.lines, self.lock = None, None, threading.Lock()

    def _start(self):
        if self.p is not None and self.p.poll() is None:
            return True
        enc = base64.b64encode(HOST.encode("utf-16-le")).decode()
        try:
            self.p = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            self.p = None
            return False
        self.lines = queue.Queue()
        threading.Thread(target=self._read, args=(self.p, self.lines), daemon=True, name="warm-powershell").start()
        return True

    @staticmethod
    def _read(p, lines):
        for raw in iter(p.stdout.readline, b""):
            lines.put(raw.decode("utf-8", "replace").rstrip("\r\n"))
        lines.put(None)

    def start(self):
        """Start it ahead of time (Pluto does at start-up), so the first command is quick too."""
        with self.lock:
            return self._start()

    def stop(self):
        p, self.p = self.p, None
        if p is not None and p.poll() is None:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def run(self, cmd, timeout=60, cancel=None):
        """{"exit_code", "output"} as desktop.run_powershell gives it, or None if PowerShell couldn't be used."""
        with self.lock:
            if not self._start():
                return None
            try:
                self.p.stdin.write(base64.b64encode(cmd.encode("utf-8")) + b"\n")
                self.p.stdin.flush()
            except OSError:
                self.stop()
                return None
            extra, end = [], time.time() + timeout
            while True:
                if cancel is not None and cancel.is_set():
                    self.stop()  # (and what it started)
                    return {"error": "you stopped it"}
                try:
                    line = self.lines.get(timeout=max(0.01, min(0.1, end - time.time())))
                except queue.Empty:
                    if time.time() >= end:
                        self.stop()
                        return {"error": f"the command took longer than {timeout} s and was stopped"}
                    continue
                if line is None:  # PowerShell itself ended (exit in the command)
                    self.p = None
                    return {"exit_code": 0, "output": "\n".join(extra)[-4000:] or "(no output)"}
                if not line.startswith("@@PLUTO@@"):
                    extra.append(line)  # Write-Host and the like
                    continue
                try:
                    r = json.loads(base64.b64decode(line[9:]).decode("utf-8", "replace"))
                except ValueError:
                    return None
                out = "\n".join(x for x in ("\n".join(extra), str(r.get("o") or "")) if x)
                if r.get("e"):
                    out += "\nERRORS:\n" + str(r["e"])
                return {"exit_code": int(r.get("c") or 0), "output": out[-4000:] or "(no output)"}


WARM = Warm()


# ---- the user's folders (where they really are: OneDrive often moves Desktop and Documents) ----
KNOWN = {"Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
         "Downloads": "374DE290-123F-4565-9164-39C4925E467B", "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
         "Music": "4BD8D571-6D19-48D3-BE97-422220080E43", "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC"}


def folder(name):
    """The real path of one of your folders ('Desktop', 'Downloads', ... or 'Home'), or '' if Windows doesn't say."""
    if name == "Home":
        return os.path.expanduser("~")
    try:
        import ctypes
        import uuid
        guid = ctypes.create_string_buffer(uuid.UUID(KNOWN[name]).bytes_le, 16)
        ptr = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(guid, 0, None, ctypes.byref(ptr)) != 0:
            return ""
        path = ptr.value or ""
        ctypes.windll.ole32.CoTaskMemFree(ptr)
        return path
    except (KeyError, OSError, AttributeError, ValueError):
        return ""


def fill_folders(text):
    """'{Desktop}\\Reports' -> 'C:\\Users\\you\\OneDrive\\Desktop\\Reports'. None if a folder isn't known (the plan isn't used)."""
    missing = []

    def put(m):
        path = folder(m.group(1))
        if not path:
            missing.append(m.group(1))
        return path
    out = re.sub(r"\{(Desktop|Documents|Downloads|Pictures|Music|Videos|Home)\}", put, text or "")
    return None if missing else out


# ---- the plan ----
def _key(task):
    return re.sub(r"[^\w ]+", "", task.lower()).strip()[:200]


def _load():
    try:
        with open(CACHE, encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(task, plan):
    got = _load()
    got[_key(task)] = dict(plan, t=time.time())
    if len(got) > KEEP:
        got = dict(sorted(got.items(), key=lambda kv: -float(kv[1].get("t", 0)))[:KEEP])
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE + ".new", "w", encoding="utf-8") as f:
            json.dump(got, f, indent=0)
        os.replace(CACHE + ".new", CACHE)
    except OSError:
        pass


def ask(model, key, task, quick=False, timeout=LONGEST):
    """The plan from one model, or None (busy, at its limit, slow, or not JSON)."""
    gen = {"maxOutputTokens": 300, "temperature": 0, "responseMimeType": "application/json", "responseSchema": SCHEMA}
    if quick:
        gen["thinkingConfig"] = {"thinkingLevel": "minimal"}
    body = {"systemInstruction": {"parts": [{"text": PROMPT}]}, "generationConfig": gen,
            "contents": [{"role": "user", "parts": [{"text": "Request: " + task[:600]}]}]}
    req = urllib.request.Request(f"{API}/{model}:generateContent", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.load(r)
        text = "".join(p.get("text", "") for p in out["candidates"][0]["content"]["parts"])
        plan = json.loads(text)
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None
    return plan if isinstance(plan, dict) and plan.get("kind") in ("open", "shell", "agent") else None


def plan(task, key, models, quick=(), wait=WAIT, longest=LONGEST):
    """The first good plan of the quickest models (the next one is asked too if the first is slow): (model, plan) or None."""
    got, done = [], threading.Event()

    def one(m):
        p = ask(m, key, task, quick=m in quick, timeout=longest)
        if p is not None and not got:
            got.append((m, p))
            done.set()
    end = time.time() + longest
    for i, m in enumerate(list(models)[:2]):
        threading.Thread(target=one, args=(m,), daemon=True, name="instant-plan").start()
        if done.wait(wait if i == 0 else max(0.0, end - time.time())):
            break
    return got[0] if got else None


def _is_url(x):
    return bool(re.match(r"https?://[^\s]+$", x or ""))


def _open(target, open_app):
    """Open a web address (in your own browser), a file or folder, or an app. True if it was opened."""
    target = (target or "").strip().strip('"')
    if not target:
        return False
    if _is_url(target):
        host = urllib.parse.urlparse(target).netloc
        if not host or "." not in host:
            return False
        os.startfile(target)
        return True
    if target.lower().startswith("shell:"):
        os.startfile(target)
        return True
    full = os.path.expandvars(os.path.expanduser(target))
    if os.path.isabs(full) or "\\" in target or "/" in target:  # a path: opened only if it's there
        if not os.path.exists(full):
            return False
        os.startfile(full)
        return True
    return bool(open_app and open_app(target))


def _browser_front():
    try:
        import desktop
        desktop.bring_to_front(["chrome", "edge", "brave", "firefox"], wait=3, any_of=True)
    except Exception:  # noqa: BLE001  (only a nicety)
        pass


def try_now(task, key, models, quick=(), open_app=None, screen_busy=False, log=lambda *a: None):
    """Do it at once if it can be done blind. {"reply", "kind"} when it's done; {"note"} when the agent should carry on
    (its first step already done); None when the agent does all of it, as before."""
    if not key or AGENT_ONLY.search(task):
        return None
    import desktop
    t0 = time.time()
    cached = _load().get(_key(task))
    if cached:
        m, p = "remembered", cached
    else:
        got = plan(task, key, models, quick)
        if got is None:
            log("instant: no quick plan, the agent does it")
            return None
        m, p = got
    kind = p.get("kind")
    for field in ("target", "ps", "first"):
        if p.get(field):
            filled = fill_folders(str(p[field]))
            if filled is None:
                return None
            p = dict(p, **{field: filled})
    if kind == "open" and not screen_busy:
        target = str(p.get("target") or "")
        try:
            ok = _open(target, open_app)
        except OSError:
            ok = False
        if not ok:
            return None
        if _is_url(target):
            _browser_front()
        log("instant: opened", target[:120], f"| {m} | {time.time() - t0:.2f}s")
        if not cached:
            _save(task, {"kind": "open", "target": target, "say": p.get("say", "")})
        return {"reply": "[happy] " + (str(p.get("say") or "").strip() or "Opening it."), "kind": "open"}
    if kind == "shell":
        cmd = str(p.get("ps") or "").strip()
        risk = desktop.command_risk(cmd) if cmd else "block"
        if risk == "ask" and desktop.asked_change(cmd, task):
            risk = "asked"
        if risk in ("block", "ask") or "Read-Host" in cmd:
            log("instant: the command needs the agent (and your OK)", risk, cmd[:200])
            return None
        r = WARM.run(cmd, timeout=20) or desktop.run_powershell(cmd, timeout=20)
        if "error" in r or r.get("exit_code"):
            log("instant: the command didn't work, the agent does it", cmd[:200], str(r)[:200])
            return None
        out = str(r.get("output") or "").replace("(no output)", "").strip()
        said = str(p.get("say") or "").strip()
        say = (said or ("{out}" if out and len(out) < 200 else "Done.")).replace("{out}", re.sub(r"\s+", " ", out)[:300] or "nothing")
        log("instant: ran", cmd[:200], f"| {m} | {time.time() - t0:.2f}s")
        if not cached and "{out}" not in said:
            _save(task, {"kind": "shell", "ps": cmd, "say": said})
        return {"reply": "[happy] " + say, "kind": "shell"}
    first = str(p.get("first") or "").strip()
    if kind == "agent" and first and not screen_busy:
        try:
            if _open(first, open_app):
                if _is_url(first):
                    _browser_front()
                log("instant: opened first", first[:120], f"| {time.time() - t0:.2f}s")
                return {"note": f"({first} is already open in front, in the user's own browser or app: carry on from there.)"}
        except OSError:
            pass
    return None
