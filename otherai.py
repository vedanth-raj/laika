"""A backup AI of your own choosing (Pluto Control, Settings, Brain): it answers when Google's free AI is busy or at its
daily limit, or, if you like, all the time. Any service that speaks the usual "OpenAI" way works: OpenRouter (many free
models), Groq, OpenAI, DeepSeek, Mistral, or LM Studio on this PC.

Off until you add one. What you ask then goes to that service (with your own key), as it goes to Google otherwise: your
words, the last few lines of the conversation and what Pluto is told about you. Tasks on the screen still use Gemini or
the offline brain. In offline mode only one on this PC (LM Studio) is used.

Kept on this PC: cache/other_ai.json {"url", "model", "key", "first"}. The key goes only to that service: never to the
page, the log, or anywhere a link might lead (no redirects are followed).
"""
import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import paths

HERE = paths.DATA
FILE = os.path.join(HERE, "cache", "other_ai.json")
SERVICES = [("OpenRouter (many free models)", "https://openrouter.ai/api/v1"), ("Groq (free, fast)", "https://api.groq.com/openai/v1"),
            ("OpenAI", "https://api.openai.com/v1"), ("DeepSeek", "https://api.deepseek.com/v1"), ("Mistral", "https://api.mistral.ai/v1"),
            ("LM Studio on this PC", "http://127.0.0.1:1234/v1")]
PROVIDER_KEYS = {"gemini": "https://aistudio.google.com/apikey", "groq": "https://console.groq.com/keys",
                 "openrouter": "https://openrouter.ai/keys", "openai": "https://platform.openai.com/api-keys"}
DEFAULTS = {
    "https://api.groq.com/openai/v1": ("llama-3.3-70b-versatile", "meta-llama/llama-4-scout-17b-16e-instruct"),
    "https://openrouter.ai/api/v1": ("google/gemini-2.0-flash-exp:free", "google/gemini-2.0-flash-exp:free"),
    "https://api.openai.com/v1": ("gpt-4o-mini", "gpt-4o-mini"),
    "https://api.deepseek.com/v1": ("deepseek-chat", ""),
    "https://api.mistral.ai/v1": ("mistral-small-latest", "pixtral-12b-2409"),
}
NON_CHAT = re.compile(r"whisper|tts|playai|orpheus|prompt-guard|guard|safeguard|embed|moderation|rerank|dall-e|sora", re.I)
VISION_MODEL = re.compile(r"llama-4-scout|llama-4-maverick|vision|pixtral|gpt-4o|gpt-4\.1|gemini|claude-3|qwen2(?:\.5)?-vl|qvq", re.I)
PREF_MODELS = ("llama-3.3-70b-versatile", "openai/gpt-oss-120b", "qwen/qwen3-32b", "llama-3.1-8b-instant",
               "google/gemini-2.0-flash-exp:free", "gpt-4o-mini", "deepseek-chat", "mistral-small-latest")
HEADERS = {"User-Agent": "Pluto/1.0", "Accept": "application/json"}


def _headers(url, key="", post=False):
    h = dict(HEADERS)
    if post:
        h["Content-Type"] = "application/json"
    if key:
        h["Authorization"] = f"Bearer {key}"
    if "openrouter.ai" in (url or ""):
        h.update({"HTTP-Referer": "https://github.com/vedanth-raj/Pluto", "X-Title": "Pluto"})
    return h


def detect_provider(key="", hint=""):
    """Identify AI provider from key prefix or explicit provider hint ('gemini', 'groq', 'openrouter', 'openai', etc.)."""
    k, p = str(key or "").strip(), str(hint or "").strip().lower()
    if not p or p == "auto":
        if k.startswith("AIza"):
            p = "gemini"
        elif k.startswith("gsk_"):
            p = "groq"
        elif k.startswith("sk-or-"):
            p = "openrouter"
        elif k.startswith("sk-"):
            p = "openai"
        else:
            p = "gemini"
    if p == "gemini":
        return {"id": "gemini", "name": "Google Gemini", "url": "gemini", "default_model": "", "vision_model": ""}
    by_id = {"groq": "https://api.groq.com/openai/v1", "openrouter": "https://openrouter.ai/api/v1",
             "openai": "https://api.openai.com/v1", "deepseek": "https://api.deepseek.com/v1",
             "mistral": "https://api.mistral.ai/v1"}
    u = by_id.get(p) or tidy_url(hint) or "https://api.groq.com/openai/v1"
    dm, vm = DEFAULTS.get(u, ("", ""))
    return {"id": p if p in by_id else "custom", "name": service_name(u) or "Custom AI", "url": u, "default_model": dm, "vision_model": vm}


def pick_best_model(names, url=""):
    """Pick the strongest fast chat model from a /models list, skipping audio/guard/embedding models."""
    chats = [n for n in (names or []) if not NON_CHAT.search(n)]
    for pref in PREF_MODELS:
        if pref in chats:
            return pref
    if "openrouter.ai" in (url or ""):
        free = [n for n in chats if n.endswith(":free")]
        if free:
            return free[0]
    return chats[0] if chats else DEFAULTS.get(url, ("", ""))[0]


def pick_vision_model(names, url=""):
    """Pick a vision-capable model from a /models list when present (e.g. Llama 4 Scout on Groq)."""
    hits = [n for n in (names or []) if VISION_MODEL.search(n) and not NON_CHAT.search(n)]
    return hits[0] if hits else DEFAULTS.get(url, ("", ""))[1]
LOCAL = re.compile(r"^http://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(?:/|$)", re.I)
REST = {429: 60, 500: 20, 502: 20, 503: 30, 504: 20}  # seconds it's left alone after these
REFUSED_FOR = 3600


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # (the key would go along to wherever it points)
        return None


def tidy_url(url):
    """'https://api.groq.com/openai/v1/chat/completions/' -> 'https://api.groq.com/openai/v1'; '' if it isn't one Pluto
    may use (only https, or http on this PC)."""
    u = (url or "").strip().rstrip("/")
    u = re.sub(r"/(?:chat/completions|completions|models)$", "", u)
    p = urllib.parse.urlparse(u)
    if not p.netloc or p.username or p.password or not (p.scheme == "https" or LOCAL.match(u)):
        return ""
    return u


def service_name(url):
    return next((name for name, u in SERVICES if u == url), urllib.parse.urlparse(url).netloc if url else "")


def text_of(answer):
    """The words of a chat answer: plain text or a list of parts; a reasoning model's <think> part left out."""
    msg = ((answer.get("choices") or [{}])[0].get("message") or {}) if isinstance(answer, dict) else {}
    c = msg.get("content")
    if isinstance(c, list):
        c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
    return re.sub(r"<think>.*?</think>", "", c or "", flags=re.S).strip()


class Other:
    def __init__(self, path=FILE, log=lambda *a: None, opener=None):
        self.path, self.log = path, log
        self.open = (opener or urllib.request.build_opener(_NoRedirect)).open
        self.lock = threading.Lock()
        self.rest_until, self.refused_at, self.problem = 0.0, 0.0, ""

    # ---- what's saved ----
    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            if not (isinstance(d, dict) and tidy_url(d.get("url")) and d.get("model")):
                return {}
            if NON_CHAT.search(d["model"]):  # self-heal audio/classifier models saved earlier (e.g. llama-prompt-guard)
                d = dict(d, model=DEFAULTS.get(d["url"], ("llama-3.3-70b-versatile", ""))[0] or "llama-3.3-70b-versatile")
            return d
        except (OSError, ValueError):
            return {}

    def _write(self, d):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, self.path)

    def status(self):
        """For Pluto Control: never the key itself."""
        d = self.load()
        refused = self.refused_at and time.time() - self.refused_at < REFUSED_FOR
        return {"on": bool(d), "url": d.get("url", ""), "model": d.get("model", ""), "first": bool(d.get("first")), "key": bool(d.get("key")),
                "service": service_name(d.get("url", "")), "problem": "it refused the key" if refused else self.problem}

    def save(self, url, model, key="", first=False, check=True, vision_model=""):
        """Add it, or change it. '' when it worked, else what's wrong (said to you)."""
        u, model, key = tidy_url(url), str(model or "").strip()[:120], str(key or "").strip()
        if not u:
            return "That address won't do: it must start with https:// (or be on this PC)."
        if not model or re.search(r"\s", model):
            return "Type the model's name (press Find models to see them)."
        if NON_CHAT.search(model):
            return "That model isn't a chat assistant (pick a chat model like llama-3.3-70b-versatile)."
        old = self.load()
        same_place = old and urllib.parse.urlparse(old["url"]).netloc == urllib.parse.urlparse(u).netloc
        if not key and same_place:
            key = old.get("key", "")  # (the saved key stays, for the same service only)
        if not key and not LOCAL.match(u):
            return "Paste the API key from that service."
        if key and not re.fullmatch(r"[\x21-\x7e]{8,300}", key):
            return "That doesn't look like an API key."
        vm = str(vision_model or (old.get("vision_model", "") if same_place else DEFAULTS.get(u, ("", ""))[1]) or "").strip()[:120]
        d = {"url": u, "model": model, "key": key, "first": bool(first), **({"vision_model": vm} if vm else {})}
        if check:
            self.rest_until, self.refused_at, self.problem = 0.0, 0.0, ""
            got = self._ask(d, [{"role": "user", "content": "Say OK."}], 20, 30)
            if got is None:
                return self.problem or "It didn't answer. Check the model's name and the key."
        with self.lock:
            self._write(d)
        self.rest_until, self.refused_at, self.problem = 0.0, 0.0, ""
        self.log("backup AI added", service_name(u), model)
        return ""

    def remove(self):
        with self.lock:
            try:
                os.remove(self.path)
            except OSError:
                pass

    def models(self, url, key=""):
        """The models the service has (for the list to pick from): [] if it won't say."""
        u, old = tidy_url(url), self.load()
        if not u:
            return []
        if not key and old and urllib.parse.urlparse(old["url"]).netloc == urllib.parse.urlparse(u).netloc:
            key = old.get("key", "")
        req = urllib.request.Request(u + "/models", headers=_headers(u, key))
        try:
            with self.open(req, timeout=15) as r:
                data = json.loads(r.read(4_000_000) or b"{}")
        except (OSError, ValueError, urllib.error.URLError):
            return []
        items = data.get("data") if isinstance(data, dict) else data
        names = [str(x.get("id", "")) for x in items or [] if isinstance(x, dict) and x.get("id") and not NON_CHAT.search(str(x.get("id", "")))]
        pref = [n for n in PREF_MODELS if n in names]
        free = [n for n in names if n.endswith(":free") and n not in pref]
        rest = [n for n in names if n not in pref and n not in free]
        return (pref + free + rest)[:400]

    # ---- asking it ----
    def first(self):
        return bool(self.load().get("first"))

    def ready(self, offline=False):
        """Can it be asked now? (added, not resting after a failure, its key not refused, and in offline mode only on this PC)"""
        d = self.load()
        if not d or time.time() < self.rest_until or (self.refused_at and time.time() - self.refused_at < REFUSED_FOR):
            return False
        return not offline or bool(LOCAL.match(d["url"]))

    def ask(self, system, history, question, most=300, wait=15):
        """Its answer, or None. history: [(role 'user' or 'model', text)]."""
        d = self.load()
        if not d:
            return None
        msgs = [{"role": "system", "content": system}] + [{"role": "assistant" if r == "model" else "user", "content": t} for r, t in history]
        return self._ask(d, msgs + [{"role": "user", "content": question}], most, wait)

    def _ask(self, d, msgs, most, wait):
        body = {"model": d["model"], "messages": msgs, "max_tokens": most, "temperature": 0.6}
        headers = _headers(d["url"], d.get("key", ""), post=True)
        for tries in range(2):
            req = urllib.request.Request(d["url"] + "/chat/completions", data=json.dumps(body).encode(), headers=headers)
            try:
                with self.open(req, timeout=wait) as r:
                    text = text_of(json.loads(r.read(2_000_000) or b"{}"))
                if text:
                    self.problem = ""
                    return text
                self.problem = "it gave an empty answer"
                return None
            except urllib.error.HTTPError as e:
                if e.code == 400 and tries == 0:  # some newer models refuse max_tokens or temperature: once more without them
                    body = {"model": d["model"], "messages": msgs}
                    continue
                self._failed(e.code)
                return None
            except (OSError, ValueError) as e:
                self.log("backup AI", type(e).__name__)
                self.problem, self.rest_until = "it didn't answer in time", time.time() + 20
                return None
        return None

    def _failed(self, code):
        self.log("backup AI", "http", code)
        if code in (401, 403):
            self.refused_at, self.problem = time.time(), "it refused the key"
        elif code == 402:
            self.problem, self.rest_until = "it says there's no credit left on that account", time.time() + 600
        elif code == 404:
            self.problem, self.rest_until = "it doesn't have that model", time.time() + 600
        else:
            self.problem, self.rest_until = "it's busy" if code == 429 else "it failed", time.time() + REST.get(code, 20)

    def ask_tools(self, system, contents, decls, wait=18):
        """Translate Gemini contents + tool declarations to OpenAI chat/completions with tool_calls (vision supported)."""
        d = self.load()
        if not d:
            return None
        msgs, has_img = _to_openai_messages(system, contents)
        model = d["model"]
        if has_img and not VISION_MODEL.search(model):
            vm = d.get("vision_model") or DEFAULTS.get(d["url"], ("", ""))[1]
            if vm:
                model = vm
            else:  # configured text-only model: omit image parts cleanly so request succeeds when no vision model exists
                for m in msgs:
                    if isinstance(m.get("content"), list):
                        m["content"] = "\n".join(p["text"] for p in m["content"] if p.get("type") == "text")
        tools = _to_openai_tools(decls)
        body = {"model": model, "messages": msgs, "tools": tools, "tool_choice": "auto", "max_tokens": 500, "temperature": 0.2}
        headers = _headers(d["url"], d.get("key", ""), post=True)
        req = urllib.request.Request(d["url"] + "/chat/completions", data=json.dumps(body).encode(), headers=headers)
        try:
            with self.open(req, timeout=wait) as r:
                ans = json.loads(r.read(2_000_000) or b"{}")
            msg = ((ans.get("choices") or [{}])[0].get("message") or {})
            parts = []
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {}
                raw_args = fn.get("arguments") or "{}"
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except ValueError:
                    args = {}
                if fn.get("name"):
                    parts.append({"functionCall": {"name": fn["name"], "args": args}})
            if not parts and msg.get("content"):
                parts.append({"text": str(msg["content"])})
            return {"role": "model", "parts": parts} if parts else None
        except urllib.error.HTTPError as e:
            self._failed(e.code)
            return None
        except (OSError, ValueError) as e:
            self.log("backup AI tools", type(e).__name__)
            self.problem, self.rest_until = "it didn't answer in time", time.time() + 20
            return None


def _lower_schema(sch):
    if not isinstance(sch, dict):
        return sch
    out = {}
    for k, v in sch.items():
        if k == "type" and isinstance(v, str):
            out[k] = v.lower()
        elif isinstance(v, dict):
            out[k] = _lower_schema(v)
        elif isinstance(v, list):
            out[k] = [_lower_schema(x) for x in v]
        else:
            out[k] = v
    return out


def _to_openai_tools(decls):
    return [{"type": "function", "function": {"name": d["name"], "description": d.get("description", ""),
                                               "parameters": _lower_schema(d.get("parameters") or {"type": "object", "properties": {}})}}
            for d in (decls or [])]


def _to_openai_messages(system, contents):
    msgs = [{"role": "system", "content": system}]
    has_img, cid_n = False, 0
    for turn in contents or []:
        role = "assistant" if turn.get("role") == "model" else "user"
        parts = turn.get("parts") or []
        fcalls, fresps, items = [], [], []
        for p in parts:
            if "text" in p and p["text"]:
                items.append({"type": "text", "text": str(p["text"])})
            elif "inlineData" in p:
                has_img = True
                d = p["inlineData"]
                items.append({"type": "image_url", "image_url": {"url": f"data:{d.get('mimeType', 'image/jpeg')};base64,{d.get('data', '')}"}})
            elif "functionCall" in p:
                cid_n += 1
                fc = p["functionCall"]
                fcalls.append({"id": f"call_{cid_n}", "type": "function",
                               "function": {"name": fc.get("name", ""), "arguments": json.dumps(fc.get("args") or {})}})
            elif "functionResponse" in p:
                fr = p["functionResponse"]
                fresps.append({"role": "tool", "tool_call_id": f"call_{max(1, cid_n)}", "name": fr.get("name", ""),
                               "content": json.dumps(fr.get("response") or {})})
        if role == "assistant" and fcalls:
            msgs.append({"role": "assistant", "content": None, "tool_calls": fcalls})
        elif fresps:
            msgs.extend(fresps)
            if items:
                msgs.append({"role": "user", "content": items if len(items) > 1 or items[0]["type"] != "text" else items[0]["text"]})
        elif items:
            msgs.append({"role": role, "content": items if any(x["type"] != "text" for x in items) else "\n".join(x["text"] for x in items)})
    return msgs, has_img


def fast_json(system, user_text, wait=8):
    """Fast structured answer from configured backup AI (e.g. Groq) when ready; None if unavailable."""
    ai = Other()
    if not ai.ready():
        return None
    return ai.ask(system, [], user_text, most=450, wait=wait)
