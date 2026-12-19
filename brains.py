"""The offline brain, after Pluto is installed (17 Dec 2026, asked for: "install immediately, and after installation and setup
it should ask for download, and should give best options of offline model ... on the basis of RAM and computation power").

  spec()      this computer: memory, graphics card, processor, free disk
  options()   up to three models that suit it: the best fit, a lighter one, a stronger one. Nothing is downloaded by this
  install_ollama(), pull()   you pressed Download: the program that runs it if it's missing, then the model, saying how far it is

The models are the ones on ollama.com/library on 17 Dec 2026 that can read pictures and use tools, as Pluto needs. Nothing
about this computer is sent anywhere.
"""
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

import paths

MAC = sys.platform == "darwin"
HERE = paths.DATA
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# (name, what people call it, download in GB, graphics memory it wants, memory it wants without a graphics card, processor cores)
MODELS = [
    ("qwen3.5:0.8b", "Qwen 3.5 mini", 1.3, 1.5, 3.5, 2),
    ("qwen3.5:2b", "Qwen 3.5 small", 2.7, 3.0, 7.5, 4),
    ("qwen3.5:4b", "Qwen 3.5 medium", 3.4, 3.5, 11.5, 6),
    ("qwen3.5:9b", "Qwen 3.5 large", 6.6, 7.5, 23.0, 8),
    ("gemma4:12b", "Gemma 4", 7.7, 10.0, 31.0, 10),
    ("qwen3.6:27b", "Qwen 3.6", 18.0, 22.0, 62.0, 16),
]
NAMES = [m[0] for m in MODELS]
TRIED = {"qwen3.5:0.8b", "qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b"}  # Pluto's words to the offline brain were written and tested with these
GOOD_FOR = {"qwen3.5:0.8b": "Short answers and simple requests, also on an older computer.", "qwen3.5:2b": "Everyday questions and opening things.",
            "qwen3.5:4b": "Good answers, small tasks and reading your screen.", "qwen3.5:9b": "The best answers and tasks of this family.",
            "gemma4:12b": "Google's newest at this size. Strong at languages and pictures.", "qwen3.6:27b": "Close to the online brain. For very strong computers."}


# ---- this computer ----
def _ram():
    if MAC:
        try:
            return int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5).stdout) / 2 ** 30
        except (OSError, ValueError, subprocess.SubprocessError):
            return 8.0

    class Mem(ctypes.Structure):
        _fields_ = [("n", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(k, ctypes.c_ulonglong) for k in ("total", "free", "tp", "fp", "tv", "fv", "x")]
    m = Mem()
    m.n = ctypes.sizeof(m)
    return m.total / 2 ** 30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else 8.0


def _card():
    """(name, its memory in GB) of the best graphics card; on Apple silicon the memory is shared with everything else."""
    if MAC:
        return "Apple silicon" if os.uname().machine == "arm64" else "", 0.0
    best = ("", 0.0)
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10,
                             creationflags=NOWIN).stdout
        for line in out.splitlines():
            name, _, mb = line.rpartition(",")
            if mb.strip().isdigit() and int(mb) / 1024 > best[1]:
                best = (name.strip(), int(mb) / 1024)
    except (OSError, subprocess.SubprocessError):
        pass
    if best[1]:
        return best
    import winreg  # other cards: the display driver writes down its memory
    base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    for i in range(12):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{base}\\{i:04d}") as k:
                size = winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0] / 2 ** 30
                if size > best[1]:
                    best = (str(winreg.QueryValueEx(k, "DriverDesc")[0]), size)
        except (OSError, TypeError):
            continue
    return best


FOLDER = ""  # a folder of your own for the models (Pluto's settings)


def store():
    """Where Ollama keeps its models."""
    return FOLDER or os.environ.get("OLLAMA_MODELS") or os.path.join(os.path.expanduser("~"), ".ollama", "models")


_spec = {}


def spec():
    """This computer, looked up once: {'ram', 'card', 'vram', 'cores', 'free'}."""
    if not _spec:
        name, vram = _card()
        _spec.update(ram=round(_ram(), 1), card=name, vram=round(vram, 1), cores=os.cpu_count() or 4)
    top = store()
    while top and not os.path.isdir(top) and os.path.dirname(top) != top:
        top = os.path.dirname(top)
    try:
        free = shutil.disk_usage(top or HERE).free / 2 ** 30
    except OSError:
        free = 0.0
    return dict(_spec, free=round(free, 1))


def have(name):
    """Is this model on this computer already? (Ollama's own list on the disk: it needn't be running)"""
    model, _, tag = str(name).partition(":")
    return os.path.isfile(os.path.join(store(), "manifests", "registry.ollama.ai", "library", model, tag or "latest"))


# ---- which ones suit it ----
def _runs(m, s):
    """'well' (at a talking pace), 'slow' (it fits, but takes its time) or '' (it doesn't fit)."""
    _name, _called, _gb, vram, ram, cores = m
    if "Apple" in s["card"]:  # one memory for everything: about half of it may go to the model
        room = s["ram"] * .5 - 1
        return "well" if room >= vram else "slow" if room * 1.35 >= vram else ""
    if s["vram"] >= vram and s["ram"] >= 7:
        return "well"
    if s["ram"] >= ram and s["cores"] >= cores:
        return "well" if ram < 20 else "slow"  # (the big ones without a graphics card are never quick)
    return "slow" if s["ram"] >= ram * .8 else ""


def options(s=None, has=have):
    """Up to three for this computer, the best one first: [{'id', 'name', 'gb', 'badge', 'why', 'here'}]."""
    s = s or spec()
    fits = [m for m in MODELS if has(m[0]) or s["free"] >= m[2] + 2]
    well = [m for m in fits if _runs(m, s) == "well"] or [m for m in fits if _runs(m, s)][:1] or fits[:1]
    if not well:
        return []
    best = next((m for m in reversed(well) if m[0] in TRIED), well[-1])
    lighter = next((m for m in reversed(well) if m[2] < best[2] * .85), None)
    more = [m for m in fits if m[2] > best[2] and _runs(m, s)]
    stronger = next((m for m in reversed(more) if _runs(m, s) == "well"), more[0] if more else None)
    where = f"its {s['vram']:.0f} GB graphics card" if s["vram"] >= best[3] else f"{s['ram']:.0f} GB of memory"
    out = [(best, "Best for this computer", f"Chosen for {where}.")]
    if lighter:
        out.append((lighter, "Lighter", "Smaller and quicker."))
    if stronger:
        out.append((stronger, "Stronger", ("Slower on this computer. " if _runs(stronger, s) == "slow" else "") + ("" if stronger[0] in TRIED else "Not tried with Pluto yet.")))
    return [{"id": m[0], "name": m[1], "gb": m[2], "badge": badge, "why": f"{GOOD_FOR[m[0]]} {why}".strip(), "here": bool(has(m[0]))} for m, badge, why in out]


# ---- getting it ----
WINDOWS_FROM = ("https://ollama.com/download/OllamaSetup.exe", "https://github.com/ollama/ollama/releases/latest/download/OllamaSetup.exe")
MAC_FROM = ("https://ollama.com/download/Ollama-darwin.zip", "https://github.com/ollama/ollama/releases/latest/download/Ollama-darwin.zip")


class CantGet(Exception):
    """Why it didn't work, in words for the person."""


def _fetch(urls, to, tell):
    """The first address that works: its maker's site, or the same file on its maker's GitHub page."""
    for url in urls:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Pluto"}), timeout=25) as r, open(to, "wb") as f:
                total, done = int(r.headers.get("Content-Length") or 0), 0
                while True:
                    piece = r.read(1 << 18)
                    if not piece:
                        break
                    f.write(piece)
                    done += len(piece)
                    tell("Getting the program that runs it", done, total)
            if not total or done == total:
                return
        except OSError:
            continue
    raise CantGet("I couldn't download Ollama, the program that runs the offline brain. Some college, office and hospital networks block it: try another Wi-Fi.")


def _theirs(path):
    """Is this file really signed by Ollama's makers, and unchanged?"""
    if MAC:
        out = subprocess.run(["codesign", "--verify", "--deep", "--strict", path], capture_output=True, timeout=120)
        who = subprocess.run(["codesign", "-dvv", path], capture_output=True, text=True, timeout=60).stderr
        return out.returncode == 0 and re.search(r"^Authority=Developer ID Application: .*(?:Ollama|Infra Technologies)", who, re.M | re.I) is not None
    ps = "$s=Get-AuthenticodeSignature -LiteralPath $env:PLUTO_FILE;\"$($s.Status)|$($s.SignerCertificate.Subject)\""
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=dict(os.environ, PLUTO_FILE=path), capture_output=True, text=True,
                         timeout=120, creationflags=NOWIN).stdout.strip()
    return out.startswith("Valid|CN=Ollama Inc.,")


def install_ollama(tell=lambda *a: None):
    """Ollama itself, from its makers, for your account only. Raises CantGet."""
    with tempfile.TemporaryDirectory(prefix="pluto-ollama-", ignore_cleanup_errors=True) as d:
        if MAC:
            z = os.path.join(d, "Ollama.zip")
            _fetch(MAC_FROM, z, tell)
            subprocess.run(["ditto", "-x", "-k", z, d], capture_output=True, timeout=300)
            app = os.path.join(d, "Ollama.app")
            if not os.path.isdir(app) or not _theirs(app):
                raise CantGet("The download wasn't what it should be, so I didn't use it. Please try again.")
            to = "/Applications" if os.access("/Applications", os.W_OK) else os.path.join(os.path.expanduser("~"), "Applications")
            os.makedirs(to, exist_ok=True)
            subprocess.run(["ditto", app, os.path.join(to, "Ollama.app")], capture_output=True, timeout=300)
            return
        exe = os.path.join(d, "OllamaSetup.exe")
        _fetch(WINDOWS_FROM, exe, tell)
        if not _theirs(exe):
            raise CantGet("The download wasn't what it should be, so I didn't use it. Please try again.")
        tell("Installing it", 0, 0)
        p = subprocess.Popen([exe, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], creationflags=NOWIN)
        try:
            p.wait(900)
        except subprocess.TimeoutExpired:
            p.kill()
        for _ in range(12):  # (its installer opens Ollama's own window, which Pluto doesn't need: only its service)
            if b"ollama app.exe" in subprocess.run(["tasklist", "/FI", "IMAGENAME eq ollama app.exe"], capture_output=True, creationflags=NOWIN).stdout:
                time.sleep(.7)
                subprocess.run(["taskkill", "/F", "/IM", "ollama app.exe"], capture_output=True, creationflags=NOWIN)
                break
            time.sleep(.5)


def pull(name, api, tell):
    """The model, through Ollama's own service, which says how far it is. Raises CantGet."""
    req = urllib.request.Request(api + "/api/pull", data=json.dumps({"model": name, "stream": True}).encode(), headers={"Content-Type": "application/json"})
    sizes, got, about = {}, {}, next((m[2] for m in MODELS if m[0] == name), 0) * 1e9
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            for line in r:
                st = json.loads(line or b"{}")
                if st.get("error"):
                    raise CantGet("Ollama couldn't download it: " + str(st["error"])[:120])
                if st.get("total"):  # (several pieces: added up, so the bar never jumps back)
                    part = st.get("digest") or "it"
                    sizes[part], got[part] = st["total"], st.get("completed", 0)
                    tell("Downloading it", sum(got.values()), max(sum(sizes.values()), about if len(sizes) < 2 else 0))
                if st.get("status") == "success":
                    return
    except (OSError, ValueError) as e:
        raise CantGet("The download stopped. What's here already is kept, so trying again goes on from there.") from e
    raise CantGet("The download stopped before it finished. Trying again goes on from there.")


def remember_pulled(name):
    """Written into install.json, so uninstalling Pluto can offer to take the model away too."""
    path = os.path.join(os.path.dirname(paths.DATA), "install.json")
    try:
        with open(path, encoding="utf-8-sig") as f:
            d = json.load(f)
        if not d.get("model"):
            d["model"] = name
            with open(path, "w", encoding="utf-8") as f:
                json.dump(d, f)
    except (OSError, ValueError):
        pass  # (not an installed copy)
