"""Laika Engine — AI Meeting Memory, Pre-Send Failure Guard & Transcript Extractor.

Uses dual Hindsight memory banks (laika-clients + laika-playbooks) and actively
stops or corrects mistakes before emails go out or desktop workflows repeat dead ends.
"""
from __future__ import annotations

import json
import os
import re
import threading
import urllib.request
from typing import Any

import paths
import vault
from demo_data import SYNTHETIC_MEMORIES, find_account, get_accounts
from hindsight_memory import CLIENTS_BANK, PLAYBOOKS_BANK, HindsightMemory, get_memory

GEMINI_KEY_FILE = os.path.join(paths.DATA, "cache", "gemini_key.txt")
GROQ_KEY_FILE = os.path.join(paths.DATA, "cache", "groq_key.txt")
OLLAMA_MODEL_FILE = os.path.join(paths.DATA, "cache", "ollama_model.txt")
ACCOUNTS_FILE = os.path.join(paths.DATA, "cache", "accounts.json")
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
OLLAMA_API_URL = "http://127.0.0.1:11434"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


def _load_gemini_key() -> str:
    return (
        os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
        or vault.read(GEMINI_KEY_FILE)
        or vault.read(os.path.join(paths.DATA, "gemini_key.txt"))
    ).strip()


def _load_groq_key() -> str:
    return (os.environ.get("GROQ_API_KEY", "").strip() or vault.read(GROQ_KEY_FILE)).strip()


def _load_ollama_model() -> str:
    env = os.environ.get("LAIKA_OLLAMA_MODEL", "").strip()
    if env:
        return env
    try:
        with open(OLLAMA_MODEL_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def detect_ollama_models() -> list[str]:
    try:
        with urllib.request.urlopen(OLLAMA_API_URL + "/api/tags", timeout=1.5) as r:
            data = json.loads(r.read().decode("utf-8"))
        return [str(m["name"]) for m in data.get("models", []) if isinstance(m, dict) and m.get("name")]
    except Exception:
        return []


def save_ollama_model(model_name: str | None) -> None:
    if model_name is None:
        return
    val = model_name.strip()
    if val:
        os.makedirs(os.path.dirname(OLLAMA_MODEL_FILE), exist_ok=True)
        with open(OLLAMA_MODEL_FILE, "w", encoding="utf-8") as f:
            f.write(val)
    elif os.path.exists(OLLAMA_MODEL_FILE):
        os.remove(OLLAMA_MODEL_FILE)


def save_llm_keys(gemini_key: str | None = None, groq_key: str | None = None) -> None:
    if gemini_key is not None:
        val = gemini_key.strip()
        if val:
            vault.write(GEMINI_KEY_FILE, val)
        elif os.path.exists(GEMINI_KEY_FILE):
            os.remove(GEMINI_KEY_FILE)
    if groq_key is not None:
        val = groq_key.strip()
        if val:
            vault.write(GROQ_KEY_FILE, val)
        elif os.path.exists(GROQ_KEY_FILE):
            os.remove(GROQ_KEY_FILE)


def llm_status() -> dict[str, Any]:
    has_gemini = bool(_load_gemini_key())
    has_groq = bool(_load_groq_key())
    ollama_model = _load_ollama_model()
    available_ollama = detect_ollama_models()
    provider = "gemini" if has_gemini else "groq" if has_groq else "ollama" if (ollama_model and available_ollama) else "deterministic"
    model = (
        DEFAULT_GEMINI_MODEL if has_gemini
        else DEFAULT_GROQ_MODEL if has_groq
        else ollama_model if (ollama_model and available_ollama)
        else "structured-synthesizer"
    )
    return {
        "provider": provider,
        "has_gemini_key": has_gemini,
        "has_groq_key": has_groq,
        "ollama_model": ollama_model,
        "available_ollama": available_ollama,
        "model": model,
    }


def _call_llm(prompt: str, system: str) -> tuple[str | None, str]:
    """Call Gemini or Groq if configured; return (text_or_none, provider_name)."""
    gemini_key = _load_gemini_key()
    if gemini_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=gemini_key)
            resp = client.models.generate_content(
                model=DEFAULT_GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    temperature=0.3,
                ),
            )
            txt = (getattr(resp, "text", "") or "").strip()
            if txt:
                return txt, f"gemini:{DEFAULT_GEMINI_MODEL}"
        except Exception:
            pass

    groq_key = _load_groq_key()
    if groq_key:
        try:
            payload = json.dumps(
                {
                    "model": DEFAULT_GROQ_MODEL,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.3,
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                GROQ_API_URL,
                data=payload,
                headers={
                    "Authorization": f"Bearer {groq_key}",
                    "Content-Type": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=25) as r:
                data = json.loads(r.read().decode("utf-8"))
            txt = str(data["choices"][0]["message"]["content"]).strip()
            if txt:
                return txt, f"groq:{DEFAULT_GROQ_MODEL}"
        except Exception:
            pass

    ollama_model = _load_ollama_model()
    if ollama_model:
        try:
            body: dict[str, Any] = {
                "model": ollama_model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                "stream": False,
                "options": {"temperature": 0.2},
            }
            if "qwen3.5" in ollama_model:
                body["think"] = False
            req = urllib.request.Request(
                OLLAMA_API_URL + "/api/chat",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=25) as r:
                data = json.loads(r.read().decode("utf-8"))
            txt = str(data.get("message", {}).get("content", "")).strip()
            if txt:
                return txt, f"ollama:{ollama_model}"
        except Exception:
            pass

    return None, "deterministic"


def clean_transcript_text(raw: str, filename: str = "") -> str:
    """Normalize .vtt, .srt, .json, .eml, or plain text meeting transcripts."""
    text = str(raw or "").strip()
    ext = os.path.splitext(filename.lower())[1]
    if ext == ".json":
        try:
            data = json.loads(text)
            if isinstance(data, list):
                lines = []
                for item in data:
                    if isinstance(item, dict):
                        who = item.get("speaker") or item.get("who") or ""
                        msg = item.get("text") or item.get("content") or ""
                        lines.append(f"{who}: {msg}".strip(": "))
                    else:
                        lines.append(str(item))
                return "\n".join(x for x in lines if x)
            if isinstance(data, dict):
                return str(data.get("transcript") or data.get("summary") or json.dumps(data))
        except ValueError:
            pass
    if ext in (".vtt", ".srt") or "WEBVTT" in text[:40]:
        cleaned_lines: list[str] = []
        for line in text.splitlines():
            s = line.strip()
            if not s or s == "WEBVTT" or s.isdigit():
                continue
            if re.match(r"^\d{2}:\d{2}(?::\d{2})?[.,]\d{3}\s*-->", s):
                continue
            s = re.sub(r"</?v[^>]*>", "", s).strip()
            if s:
                cleaned_lines.append(s)
        return " ".join(cleaned_lines)
    return text


def _account_tag(account: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(account or "").strip().lower()).strip("-")
    return f"account:{slug}" if slug else ""


def _parse_json_block(text: str | None) -> dict[str, Any] | None:
    if not text:
        return None
    cleaned = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.S | re.I)
    if m:
        cleaned = m.group(1)
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _synthesize_brief_fallback(
    account: str,
    contact: str,
    topic: str,
    client_facts: list[dict[str, Any]],
    playbook_facts: list[dict[str, Any]],
    reflection_text: str,
    use_memory: bool,
) -> dict[str, Any]:
    if not use_memory or (not client_facts and not playbook_facts):
        return {
            "headline": f"General Prep: {account} — {topic}",
            "summary": (
                f"Standard meeting agenda for {contact or account} on '{topic}'. "
                "Ask about goals, budget timeline, stakeholders, and key objections during the call."
            ),
            "key_context": [
                "No prior relationship history loaded.",
                "Ask the buyer about preferred communication format and billing cycle.",
                "Confirm who needs to approve pricing and security documentation.",
            ],
            "open_commitments": ["None found (stateless run cannot check past promises)."],
            "avoid_list": ["No past failed approaches tracked."],
            "recommended_plays": ["Open with a discovery recap and send a standard slide deck after the call."],
        }

    key_context = [f["text"] for f in client_facts[:4]]
    open_items = [
        f["text"]
        for f in client_facts
        if any(w in f["text"].lower() or w in " ".join(f.get("tags", [])) for w in ("commitment", "promised", "open-item", "pending", "december 20", "never send"))
    ]
    failed_items = [
        f["text"]
        for f in playbook_facts
        if "failed" in " ".join(f.get("tags", [])) or "failed" in f["text"].lower() or "never" in f["text"].lower()
    ]
    worked_items = [
        f["text"]
        for f in playbook_facts
        if ("worked" in " ".join(f.get("tags", [])) or "winning" in f["text"].lower())
        and f["text"] not in failed_items
    ]
    if not worked_items and failed_items:
        worked_items = [
            f"Address {contact or account}'s stated constraints directly rather than repeating the flagged failed approach above."
        ]

    return {
        "headline": f"Memory-Backed Brief: {account} — {topic}",
        "summary": (
            f"Prepared with {len(client_facts)} retained account memories and {len(playbook_facts)} playbook lessons. "
            f"{reflection_text.splitlines()[0] if reflection_text else ''}"
        ).strip(),
        "key_context": key_context or ["Retained client history attached."],
        "open_commitments": open_items or ["No overdue commitments flagged in retained memories."],
        "avoid_list": failed_items or ["No failed approaches recorded for this account yet."],
        "recommended_plays": worked_items or ["Follow a concise, memory-grounded executive recap format."],
    }


def _synthesize_followup_fallback(
    account: str,
    contact: str,
    call_summary: str,
    client_facts: list[dict[str, Any]],
    playbook_facts: list[dict[str, Any]],
    use_memory: bool,
) -> dict[str, Any]:
    first_name = (contact or "there").split()[0].strip(",")
    if not use_memory or (not client_facts and not playbook_facts):
        return {
            "subject": f"Following up on today's call — {account}",
            "body": (
                f"Hi {first_name},\n\n"
                f"Thank you for taking the time to speak today regarding {account}. "
                f"As discussed ({call_summary[:160].rstrip('.')}), I have attached our full company overview "
                "and standard annual pricing PDF for your review.\n\n"
                "Please let me know if you have any questions or would like to schedule another call next week.\n\n"
                "Best regards,\nLaika"
            ),
            "adaptations": ["Standard generic template — does NOT reflect past objections, preferences, or failed attempts."],
        }

    joined = " ".join(f["text"].lower() for f in client_facts + playbook_facts)
    bullets: list[str] = []
    adaptations: list[str] = []

    if "soc2" in joined or "quarterly" in joined:
        bullets.append("Security & billing: linked our SOC2 Type II summary first plus a staggered quarterly billing option (no heavy annual PDF).")
        adaptations.append("Avoided sending an annual pricing PDF before SOC2 (prevented repeat of 11-day CFO stall).")
    if re.search(r"\bedi\b", joined) and "promised" in joined:
        bullets.append("Open commitment: included the EDI webhook ETA and sample retry payload promised on Dec 3.")
        adaptations.append("Proactively closed the overdue Dec 3 EDI webhook commitment before pitching expansion.")
    if "curl" in joined or "idempotency" in joined:
        bullets.append("Technical proof: included curl payload examples, idempotency key headers, and p99 latency benchmarks.")
        adaptations.append("Replaced marketing claims with curl snippets & p99 metrics tailored for engineering.")
    if "90-day" in joined or "lock-in" in joined:
        bullets.append("Commercial terms: drafted a 90-day usage-based pilot with explicit exit clauses and 99.95% SLA credits.")
        adaptations.append("Dropped 2-year lock-in (previously rejected twice by CTO).")
    if "capex" in joined or "january 15" in joined or "4,500" in joined:
        bullets.append("Budget fit: structured as phased monthly OpEx onboarding under $4,500/mo ahead of the Jan 15 CapEx unlock.")
        adaptations.append("Structured around the year-end CapEx freeze and OpEx ceiling.")
    if "dr. sameer" in joined or "labs-billing" in joined:
        bullets.append("Routing note: CC'd Dr. Sameer Kulkarni and addressed directly to Kavita (excluding the labs-billing alias).")
        adaptations.append("Prevented repeat routing mistake to the generic labs-billing alias.")

    if not bullets:
        bullets.append(f"Next steps based on today's call: {call_summary[:180].rstrip('.')}.")
        adaptations.append("Incorporated retained account context from Hindsight.")

    if "120 words" in joined or "95-word" in joined or "no heavy pdf" in joined:
        adaptations.append("Kept email under 120 words in plain-text bullets (earned 22-min reply previously).")

    bullet_block = "\n".join(f"- {b}" for b in bullets)
    return {
        "subject": f"Quick recap + next steps — {account}",
        "body": (
            f"Hi {first_name},\n\n"
            f"Thanks for the crisp conversation today. Keeping this brief:\n\n"
            f"{bullet_block}\n\n"
            "Reply with 'go' if you'd like me to send the pilot sheet or lock the kickoff slot.\n\n"
            "Best,\nVedanth"
        ),
        "adaptations": adaptations,
    }


class PlutoBriefEngine:
    """High-level meeting prep, follow-up drafting, and outcome-learning engine."""

    def __init__(self, memory: HindsightMemory | None = None, accounts_file: str = ACCOUNTS_FILE) -> None:
        self.memory = memory or get_memory()
        self._accounts_file = accounts_file
        self._lock = threading.Lock()
        self._accounts: list[dict[str, Any]] = self._load_accounts()

    def _load_accounts(self) -> list[dict[str, Any]]:
        try:
            with open(self._accounts_file, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list) and data:
                return [dict(a, stakeholders=list(a.get("stakeholders", []))) for a in data if isinstance(a, dict) and a.get("id")]
        except (OSError, ValueError):
            pass
        return get_accounts()

    def _save_accounts(self) -> None:
        folder = os.path.dirname(self._accounts_file)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = self._accounts_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._accounts, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self._accounts_file)

    def _find_acct(self, account_id_or_name: str) -> dict[str, Any] | None:
        target = str(account_id_or_name or "").strip().lower()
        with self._lock:
            for acct in self._accounts:
                if acct["id"].lower() == target or acct["name"].lower() == target:
                    return dict(acct, stakeholders=list(acct.get("stakeholders", [])))
        return find_account(account_id_or_name)

    def create_account(
        self,
        name: str,
        primary_contact: str,
        industry: str = "Enterprise",
        deal_value: str = "",
        default_topic: str = "",
        default_call_summary: str = "",
    ) -> dict[str, Any]:
        clean_name = name.strip()
        slug = re.sub(r"[^a-z0-9]+", "-", clean_name.lower()).strip("-") or "account"
        with self._lock:
            existing_ids = {a["id"] for a in self._accounts}
            acct_id = slug
            n = 2
            while acct_id in existing_ids:
                acct_id = f"{slug}-{n}"
                n += 1
            record: dict[str, Any] = {
                "id": acct_id,
                "name": clean_name,
                "industry": industry.strip() or "Enterprise",
                "deal_value": deal_value.strip() or "In pipeline",
                "primary_contact": primary_contact.strip(),
                "stakeholders": [primary_contact.strip()] if primary_contact.strip() else [],
                "default_topic": default_topic.strip() or "Executive Check-In",
                "default_call_summary": default_call_summary.strip() or (
                    f"Discussed {default_topic.strip()} with {primary_contact.strip() or clean_name}."
                    if default_topic.strip()
                    else f"Follow-up after speaking with {primary_contact.strip() or clean_name}."
                ),
            }
            self._accounts = [record] + list(self._accounts)
            self._save_accounts()
        return dict(record, stakeholders=list(record["stakeholders"]), note_count=0, open_count=0)

    def delete_account(self, account_id: str) -> bool:
        target = str(account_id or "").strip().lower()
        with self._lock:
            kept = [a for a in self._accounts if a["id"].lower() != target]
            if len(kept) == len(self._accounts):
                return False
            self._accounts = kept
            self._save_accounts()
        return True

    def account_notes(self, account_id: str) -> list[dict[str, Any]]:
        acct = self._find_acct(account_id)
        name = acct["name"] if acct else account_id
        tag = _account_tag(name)
        return self.memory.list_for_account(tag)

    def seed_demo(self, reset: bool = False) -> dict[str, Any]:
        """Populate synthetic B2B account interactions & playbook scar-tissue memories."""
        if reset:
            self.memory.clear_local()
            with self._lock:
                self._accounts = get_accounts()
                self._save_accounts()
        results = []
        for item in SYNTHETIC_MEMORIES:
            res = self.memory.retain(
                content=item["text"],
                bank_id=item["bank_id"],
                context=item["context"],
                tags=item["tags"],
                metadata=item["metadata"],
                timestamp=item["timestamp"],
                mem_type="experience" if item["bank_id"] == PLAYBOOKS_BANK else "world",
                document_id=item["id"],
            )
            results.append(res)
        return {
            "ok": True,
            "seeded": len(results),
            "mode": self.memory.status()["mode"],
            "banks": self.memory.bank_counts(),
        }

    def ensure_seeded(self) -> None:
        counts = self.memory.bank_counts()
        if counts.get(CLIENTS_BANK, 0) == 0 and counts.get(PLAYBOOKS_BANK, 0) == 0:
            self.seed_demo(reset=False)

    def accounts(self) -> list[dict[str, Any]]:
        with self._lock:
            accts = [dict(a, stakeholders=list(a.get("stakeholders", []))) for a in self._accounts]
        all_mems = self.memory.list_local()
        out: list[dict[str, Any]] = []
        for a in accts:
            tag = _account_tag(a["name"])
            matched = [m for m in all_mems if tag in {t.lower() for t in m.get("tags", [])}]
            open_cnt = sum(
                1
                for m in matched
                if "open-item" in m.get("tags", []) or "commitment" in m.get("tags", []) or "failed" in m.get("tags", [])
            )
            a["note_count"] = len(matched)
            a["open_count"] = open_cnt
            out.append(a)
        return out

    def prepare_brief(
        self,
        account: str,
        contact: str = "",
        topic: str = "",
        use_memory: bool = True,
    ) -> dict[str, Any]:
        acct = self._find_acct(account)
        acct_name = acct["name"] if acct else account
        contact_name = contact or (acct["primary_contact"] if acct else "")
        meeting_topic = topic or (acct["default_topic"] if acct else "Upcoming Executive Check-In")
        acct_tag = _account_tag(acct_name)

        client_facts: list[dict[str, Any]] = []
        playbook_facts: list[dict[str, Any]] = []
        reflection_text = ""
        memory_mode = "stateless"

        if use_memory:
            query = f"{acct_name} {contact_name} {meeting_topic} objections commitments preferences"
            tags = [acct_tag] if acct_tag else None
            c_res = self.memory.recall(query=query, bank_id=CLIENTS_BANK, tags=tags, limit=6)
            p_res = self.memory.recall(
                query=f"{acct_name} failed approach winning playbook email pricing lesson",
                bank_id=PLAYBOOKS_BANK,
                tags=tags,
                limit=5,
            )
            r_res = self.memory.reflect(
                query=(
                    f"Give a sharp 2-sentence pre-call strategy warning for meeting {contact_name} "
                    f"at {acct_name} about '{meeting_topic}'. Highlight any past failed tactic to avoid."
                ),
                bank_id=PLAYBOOKS_BANK,
                tags=tags,
            )
            client_facts = c_res["results"]
            playbook_facts = p_res["results"]
            reflection_text = r_res["text"]
            memory_mode = c_res["mode"]

        llm_provider = "deterministic"
        brief: dict[str, Any] | None = None
        if use_memory:
            sys_prompt = (
                "You are Laika, an executive meeting-prep AI agent. Return ONLY valid JSON with keys: "
                "headline (str), summary (str), key_context (list[str]), open_commitments (list[str]), "
                "avoid_list (list[str]), recommended_plays (list[str]). Ground every item strictly in the provided memories."
            )
            usr_prompt = (
                f"Account: {acct_name}\nContact: {contact_name}\nTopic: {meeting_topic}\n\n"
                f"CLIENT MEMORIES:\n{json.dumps([f['text'] for f in client_facts], ensure_ascii=False)}\n\n"
                f"PLAYBOOK / SCAR-TISSUE LESSONS:\n{json.dumps([f['text'] for f in playbook_facts], ensure_ascii=False)}\n\n"
                f"REFLECTION:\n{reflection_text}\n"
            )
            raw, llm_provider = _call_llm(usr_prompt, sys_prompt)
            brief = _parse_json_block(raw)

        if brief is None:
            brief = _synthesize_brief_fallback(
                acct_name,
                contact_name,
                meeting_topic,
                client_facts,
                playbook_facts,
                reflection_text,
                use_memory=use_memory,
            )

        real_avoid = [x for x in brief.get("avoid_list", []) if "no failed approaches" not in x.lower()]
        real_open = [x for x in brief.get("open_commitments", []) if "no overdue" not in x.lower() and "none found" not in x.lower()]
        real_wins = [x for x in brief.get("recommended_plays", []) if "no prior" not in x.lower()]
        readiness = {
            "risk_count": len(real_avoid),
            "promise_count": len(real_open),
            "win_count": len(real_wins),
            "status": "attention" if (real_avoid or real_open) else ("ready" if (client_facts or playbook_facts) else "new"),
        }

        return {
            "account": acct_name,
            "contact": contact_name,
            "topic": meeting_topic,
            "use_memory": use_memory,
            "memory_mode": memory_mode,
            "llm_provider": llm_provider,
            "brief": brief,
            "readiness": readiness,
            "reflection": reflection_text,
            "memories_used": {
                CLIENTS_BANK: client_facts,
                PLAYBOOKS_BANK: playbook_facts,
            },
        }

    def compare_brief(self, account: str, contact: str = "", topic: str = "") -> dict[str, Any]:
        stateless = self.prepare_brief(account, contact=contact, topic=topic, use_memory=False)
        with_memory = self.prepare_brief(account, contact=contact, topic=topic, use_memory=True)
        return {"stateless": stateless, "hindsight": with_memory}

    def draft_followup(
        self,
        account: str,
        contact: str = "",
        call_summary: str = "",
        use_memory: bool = True,
    ) -> dict[str, Any]:
        acct = self._find_acct(account)
        acct_name = acct["name"] if acct else account
        contact_name = contact or (acct["primary_contact"] if acct else "")
        summary = call_summary or (acct["default_call_summary"] if acct else "Great catching up today.")
        acct_tag = _account_tag(acct_name)

        client_facts: list[dict[str, Any]] = []
        playbook_facts: list[dict[str, Any]] = []
        memory_mode = "stateless"

        if use_memory:
            tags = [acct_tag] if acct_tag else None
            c_res = self.memory.recall(
                query=f"{acct_name} {contact_name} preferences objections commitments {summary}",
                bank_id=CLIENTS_BANK,
                tags=tags,
                limit=6,
            )
            p_res = self.memory.recall(
                query=f"{acct_name} email follow-up worked failed tone attachment",
                bank_id=PLAYBOOKS_BANK,
                tags=tags,
                limit=5,
            )
            client_facts = c_res["results"]
            playbook_facts = p_res["results"]
            memory_mode = c_res["mode"]

        llm_provider = "deterministic"
        draft: dict[str, Any] | None = None
        if use_memory:
            sys_prompt = (
                "You are Laika, drafting a B2B follow-up email. Respect every retained preference, "
                "open commitment, and failed-approach warning. Return ONLY valid JSON with keys: "
                "subject (str), body (str), adaptations (list[str]). Keep it crisp and human."
            )
            usr_prompt = (
                f"Account: {acct_name}\nContact: {contact_name}\nCall summary: {summary}\n\n"
                f"CLIENT MEMORIES:\n{json.dumps([f['text'] for f in client_facts], ensure_ascii=False)}\n\n"
                f"PLAYBOOK LESSONS:\n{json.dumps([f['text'] for f in playbook_facts], ensure_ascii=False)}\n"
            )
            raw, llm_provider = _call_llm(usr_prompt, sys_prompt)
            draft = _parse_json_block(raw)

        if draft is None:
            draft = _synthesize_followup_fallback(
                acct_name,
                contact_name,
                summary,
                client_facts,
                playbook_facts,
                use_memory=use_memory,
            )

        return {
            "account": acct_name,
            "contact": contact_name,
            "call_summary": summary,
            "use_memory": use_memory,
            "memory_mode": memory_mode,
            "llm_provider": llm_provider,
            "draft": draft,
            "memories_used": {
                CLIENTS_BANK: client_facts,
                PLAYBOOKS_BANK: playbook_facts,
            },
        }

    def compare_followup(self, account: str, contact: str = "", call_summary: str = "") -> dict[str, Any]:
        stateless = self.draft_followup(account, contact=contact, call_summary=call_summary, use_memory=False)
        with_memory = self.draft_followup(account, contact=contact, call_summary=call_summary, use_memory=True)
        return {"stateless": stateless, "hindsight": with_memory}

    def ingest_interaction(
        self,
        account: str,
        contact: str,
        channel: str,
        summary: str,
        lesson: str = "",
        outcome: str = "",
    ) -> dict[str, Any]:
        acct = self._find_acct(account)
        acct_name = acct["name"] if acct else account.strip()
        acct_tag = _account_tag(acct_name)
        tags = [acct_tag, channel.lower().strip() or "note"]
        text = f"{acct_name} ({channel}) with {contact}: {summary.strip()}"
        client_res = self.memory.retain(
            content=text,
            bank_id=CLIENTS_BANK,
            context=f"{channel} interaction with {acct_name}",
            tags=tags,
            metadata={"account": acct_name, "contact": contact, "channel": channel},
            mem_type="world",
        )
        playbook_res = None
        if lesson.strip():
            playbook_res = self.record_outcome(
                account=acct_name,
                action_type=channel or "follow-up",
                result=outcome or "lesson",
                lesson=lesson.strip(),
            )
        return {"client_memory": client_res, "playbook_memory": playbook_res}

    def record_outcome(self, account: str, action_type: str, result: str, lesson: str) -> dict[str, Any]:
        acct = self._find_acct(account)
        acct_name = acct["name"] if acct else account.strip()
        acct_tag = _account_tag(acct_name)
        norm_result = result.strip().lower() or "worked"
        label = "FAILED APPROACH" if norm_result in ("failed", "stalled", "negative", "error") else "WINNING PLAYBOOK"
        tags = [acct_tag, "lesson", "failed" if label == "FAILED APPROACH" else "worked", action_type.lower().strip() or "workflow"]
        content = f"{label} at {acct_name} ({action_type}): {lesson.strip()}"
        return self.memory.retain(
            content=content,
            bank_id=PLAYBOOKS_BANK,
            context=f"Outcome feedback for {acct_name}",
            tags=tags,
            metadata={"account": acct_name, "outcome": norm_result, "action_type": action_type},
            mem_type="experience",
        )

    def ask(self, question: str, account: str = "") -> dict[str, Any]:
        tags = [_account_tag(account)] if account else None
        c_res = self.memory.recall(query=question, bank_id=CLIENTS_BANK, tags=tags, limit=5)
        p_res = self.memory.recall(query=question, bank_id=PLAYBOOKS_BANK, tags=tags, limit=4)
        r_res = self.memory.reflect(
            query=question,
            bank_id=CLIENTS_BANK if c_res["results"] else PLAYBOOKS_BANK,
            tags=tags,
        )
        context_block = json.dumps(
            {
                "client_memories": [x["text"] for x in c_res["results"]],
                "playbook_lessons": [x["text"] for x in p_res["results"]],
                "reflection": r_res["text"],
            },
            ensure_ascii=False,
        )
        llm_text, provider = _call_llm(
            f"Question: {question}\n\nRetained evidence:\n{context_block}\n\nAnswer concisely in 2-4 grounded sentences.",
            "You are Laika, a crisp executive meeting and deal memory agent. Never invent facts not in the evidence.",
        )
        return {
            "question": question,
            "answer": llm_text or r_res["text"],
            "llm_provider": provider,
            "memory_mode": c_res["mode"],
            "memories_used": {
                CLIENTS_BANK: c_res["results"],
                PLAYBOOKS_BANK: p_res["results"],
            },
        }

    def guard_followup(
        self,
        account: str,
        subject: str,
        body: str,
        auto_fix: bool = False,
    ) -> dict[str, Any]:
        """Audit an outgoing follow-up draft against retained Hindsight failure memories and optionally fix it."""
        acct = self._find_acct(account)
        acct_name = acct["name"] if acct else account
        contact_name = acct["primary_contact"] if acct else ""
        acct_tag = _account_tag(acct_name)
        tags = [acct_tag] if acct_tag else None

        c_res = self.memory.recall(
            query=f"{acct_name} objections commitments preferences security billing recipient",
            bank_id=CLIENTS_BANK,
            tags=tags,
            limit=6,
        )
        p_res = self.memory.recall(
            query=f"{acct_name} failed approach never avoid mistake",
            bank_id=PLAYBOOKS_BANK,
            tags=tags,
            limit=5,
        )
        client_facts = c_res["results"]
        playbook_facts = p_res["results"]
        draft_text = f"{subject}\n{body}".lower()
        mem_blob = " ".join(f["text"].lower() for f in client_facts + playbook_facts)

        # Ask LLM first when configured so semantic risks are evaluated deeply.
        llm_provider = "deterministic"
        llm_parsed: dict[str, Any] | None = None
        if client_facts or playbook_facts:
            sys_prompt = (
                "You are Laika's Pre-Send Failure Guard. Inspect the draft email against the retained client "
                "memories and past failed approaches. Catch any mistake that could stall or harm the deal, "
                "missed open commitment, wrong alias, or ignored preference. Return ONLY valid JSON with keys: "
                "status ('pass'|'warn'|'blocked'), risks (list of {severity, title, reason, memory_cited}), "
                "fixed_subject (str), fixed_body (str)."
            )
            usr_prompt = (
                f"Account: {acct_name}\nDraft Subject: {subject}\nDraft Body:\n{body}\n\n"
                f"CLIENT MEMORIES:\n{json.dumps([f['text'] for f in client_facts], ensure_ascii=False)}\n\n"
                f"PLAYBOOK FAILURES & LESSONS:\n{json.dumps([f['text'] for f in playbook_facts], ensure_ascii=False)}\n"
            )
            raw, llm_provider = _call_llm(usr_prompt, sys_prompt)
            llm_parsed = _parse_json_block(raw)

        if llm_parsed and isinstance(llm_parsed.get("risks"), list):
            risks = [dict(r) for r in llm_parsed["risks"] if isinstance(r, dict)]
            status = str(llm_parsed.get("status") or ("blocked" if risks else "pass"))
            fixed_subject = str(llm_parsed.get("fixed_subject") or subject)
            fixed_body = str(llm_parsed.get("fixed_body") or body)
        else:
            risks = []
            if ("pricing pdf" in draft_text or "annual pricing" in draft_text or "standard annual" in draft_text) and "soc2" in mem_blob and "soc2" not in draft_text:
                risks.append({
                    "severity": "high",
                    "title": "Sending annual pricing PDF before SOC2",
                    "reason": "CFO Rajesh Menon previously stalled 11 days when annual pricing arrived without the SOC2 summary and quarterly option.",
                    "memory_cited": next((f["text"] for f in playbook_facts + client_facts if "soc2" in f["text"].lower()), ""),
                })
            if re.search(r"\bedi\b", mem_blob) and "promised" in mem_blob and not re.search(r"\bedi\b", draft_text):
                risks.append({
                    "severity": "high",
                    "title": "Missing overdue EDI webhook commitment",
                    "reason": "Draft omits the EDI webhook ETA and sample retry payload promised on Dec 3.",
                    "memory_cited": next((f["text"] for f in client_facts if "edi" in f["text"].lower()), ""),
                })
            if ("120 words" in mem_blob or "95-word" in mem_blob) and len(body.split()) > 125:
                risks.append({
                    "severity": "medium",
                    "title": "Draft exceeds buyer's 120-word ceiling",
                    "reason": f"Draft is {len(body.split())} words; concise bullets under 120 words earned a 22-minute reply previously.",
                    "memory_cited": next((f["text"] for f in playbook_facts + client_facts if "120" in f["text"] or "95-word" in f["text"].lower()), ""),
                })
            if ("2-year" in draft_text or "two-year" in draft_text or "lock-in" in draft_text) and "lock-in" in mem_blob:
                risks.append({
                    "severity": "high",
                    "title": "Proposing rejected 2-year lock-in",
                    "reason": "CTO rejected 2-year lock-in twice; offer a 90-day pilot with exit clauses instead.",
                    "memory_cited": next((f["text"] for f in client_facts if "lock-in" in f["text"].lower()), ""),
                })
            if any(bw in draft_text for bw in ("seamless", "ai-powered", "revolutionary", "unlock")) and "buzzword" in mem_blob:
                risks.append({
                    "severity": "medium",
                    "title": "Marketing buzzwords clash with engineering buyer",
                    "reason": "Buyer distrusts marketing fluff and responds to curl snippets, idempotency, and p99 metrics.",
                    "memory_cited": next((f["text"] for f in playbook_facts if "buzzword" in f["text"].lower()), ""),
                })
            if "labs-billing" in draft_text or ("dr. sameer" in mem_blob and "sameer" not in draft_text and ("clinical" in draft_text or "onboarding" in draft_text)):
                risks.append({
                    "severity": "high",
                    "title": "Routing risk (labs-billing alias / missing Dr. Sameer)",
                    "reason": "Procurement flagged reminders sent to labs-billing@ and requested CC'ing Dr. Sameer on workflow steps.",
                    "memory_cited": next((f["text"] for f in client_facts + playbook_facts if "labs-billing" in f["text"].lower()), ""),
                })
            if not risks:
                acct_tokens = set(re.findall(r"[a-z]{4,}", acct_name.lower()))
                common_skip = {
                    "failed", "approach", "never", "avoid", "before", "after", "about",
                    "summary", "quarterly", "staggered", "billing", "email", "follow",
                    "worked", "lesson", "tighten", "bullets", "first", "instead",
                } | acct_tokens
                for pb in playbook_facts:
                    if str(pb.get("id", "")).startswith("seed-"):
                        continue
                    if "failed" in " ".join(pb.get("tags", [])) or "failed" in pb["text"].lower():
                        words = [w for w in re.findall(r"[a-z]{5,}", pb["text"].lower()) if w not in common_skip]
                        if len([w for w in words[:5] if w in draft_text]) >= 2:
                            risks.append({
                                "severity": "medium",
                                "title": "Matches recorded failure lesson",
                                "reason": pb["text"],
                                "memory_cited": pb["text"],
                            })
                            break

            status = "blocked" if any(r["severity"] == "high" for r in risks) else ("warn" if risks else "pass")
            fixed_subject, fixed_body = subject, body
            if auto_fix and risks:
                repaired = self.draft_followup(
                    account=acct_name,
                    contact=contact_name,
                    call_summary=acct["default_call_summary"] if acct else body[:220],
                    use_memory=True,
                )
                fixed_subject = repaired["draft"]["subject"]
                fixed_body = repaired["draft"]["body"]

        risk_score = min(100, sum(45 if r.get("severity") == "high" else 25 for r in risks))
        return {
            "account": acct_name,
            "status": status,
            "risk_score": risk_score,
            "risks": risks,
            "fixed_subject": fixed_subject,
            "fixed_body": fixed_body,
            "llm_provider": llm_provider,
            "memory_mode": c_res["mode"],
        }

    def ingest_transcript(
        self,
        account: str,
        contact: str,
        channel: str,
        transcript: str,
        filename: str = "",
    ) -> dict[str, Any]:
        """Use AI (with structured fallback) to extract summary, objections, promises, and lessons from raw transcript."""
        acct = self._find_acct(account)
        acct_name = acct["name"] if acct else account.strip()
        raw_text = clean_transcript_text(transcript, filename=filename)

        sys_prompt = (
            "You are Laika. Extract structured deal intelligence from the raw meeting/email transcript. "
            "Return ONLY valid JSON with keys: summary (concise 1-2 sentence string), "
            "objections (list[str]), commitments (list[str]), outcome ('worked'|'failed'|''), "
            "lesson (str — one reusable rule for future calls, or '' if none)."
        )
        raw_ai, llm_provider = _call_llm(f"Account: {acct_name}\nContact: {contact}\nTranscript:\n{raw_text}", sys_prompt)
        parsed = _parse_json_block(raw_ai)

        if parsed and parsed.get("summary"):
            summary = str(parsed["summary"]).strip()
            objections = [str(x) for x in (parsed.get("objections") or [])][:4]
            commitments = [str(x) for x in (parsed.get("commitments") or [])][:4]
            outcome = str(parsed.get("outcome") or "").lower()
            lesson = str(parsed.get("lesson") or "").strip()
        else:
            sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw_text) if s.strip()]
            summary = " ".join(sents[:3])[:450] or raw_text[:300]
            objections = [s for s in sents if any(k in s.lower() for k in ("stall", "concern", "objection", "freeze", "reject", "blocked", "worried", "avoid", "hate"))][:3]
            commitments = [s for s in sents if any(k in s.lower() for k in ("promise", "commit", "by ", "will send", "eta", "deliver", "follow up"))][:3]
            low = raw_text.lower()
            if any(k in low for k in ("stalled", "failed", "annoyed", "rejected", "never ", "mistake", "do not ")):
                outcome = "failed"
                lesson = (objections[0] if objections else sents[-1])[:220]
            elif any(k in low for k in ("approved", "replied", "worked", "loved", "signed off", "fast reply")):
                outcome = "worked"
                lesson = sents[-1][:220]
            else:
                outcome = ""
                lesson = ""

        enriched = summary
        if objections:
            enriched += " Objections: " + "; ".join(objections)
        if commitments:
            enriched += " Commitments: " + "; ".join(commitments)

        saved = self.ingest_interaction(
            account=acct_name,
            contact=contact,
            channel=channel,
            summary=enriched,
            lesson=lesson,
            outcome=outcome,
        )
        return {
            "ok": True,
            "llm_provider": llm_provider,
            "extracted": {
                "summary": summary,
                "objections": objections,
                "commitments": commitments,
                "outcome": outcome,
                "lesson": lesson,
            },
            "client_memory": saved["client_memory"],
            "playbook_memory": saved["playbook_memory"],
        }

    def recover_workflow(
        self,
        account: str,
        workflow_task: str,
        failure_reason: str = "",
    ) -> dict[str, Any]:
        """Self-correct a workflow or agent task using Hindsight scar tissue + AI re-planning."""
        acct = self._find_acct(account)
        acct_name = acct["name"] if acct else account.strip()
        acct_tag = _account_tag(acct_name)
        tags = [acct_tag] if acct_tag else None

        retained_failure = None
        if failure_reason.strip():
            retained_failure = self.record_outcome(
                account=acct_name,
                action_type="workflow",
                result="failed",
                lesson=f"Task '{workflow_task[:120]}' failed: {failure_reason.strip()}",
            )

        c_res = self.memory.recall(
            query=f"{acct_name} {workflow_task} contact preferences commitments objections",
            bank_id=CLIENTS_BANK,
            tags=tags,
            limit=5,
        )
        p_res = self.memory.recall(
            query=f"{acct_name} {workflow_task} failed approach worked workflow",
            bank_id=PLAYBOOKS_BANK,
            tags=tags,
            limit=5,
        )
        r_res = self.memory.reflect(
            query=f"How should Laika execute '{workflow_task}' for {acct_name} without repeating prior failures?",
            bank_id=PLAYBOOKS_BANK,
            tags=tags,
        )

        client_facts = c_res["results"]
        playbook_facts = p_res["results"]

        sys_prompt = (
            "You are Laika's AI Recovery Planner. Given a proposed workflow task, optional failure log, and "
            "Hindsight memories, produce a failure-proof corrected plan. Return ONLY valid JSON with keys: "
            "root_cause (str), blocked_steps (list[str]), corrected_steps (list[str]), verification_rule (str)."
        )
        usr_prompt = (
            f"Account: {acct_name}\nProposed Task: {workflow_task}\nFailure Log: {failure_reason or 'Pre-flight check'}\n\n"
            f"CLIENT MEMORIES:\n{json.dumps([x['text'] for x in client_facts], ensure_ascii=False)}\n\n"
            f"PLAYBOOK SCAR TISSUE:\n{json.dumps([x['text'] for x in playbook_facts], ensure_ascii=False)}\n"
        )
        raw_ai, llm_provider = _call_llm(usr_prompt, sys_prompt)
        parsed = _parse_json_block(raw_ai)

        if parsed and isinstance(parsed.get("corrected_steps"), list):
            root_cause = str(parsed.get("root_cause") or r_res["text"])
            blocked_steps = [str(x) for x in (parsed.get("blocked_steps") or [])][:4]
            corrected_steps = [str(x) for x in parsed["corrected_steps"]][:5]
            verification_rule = str(parsed.get("verification_rule") or "Confirm against Pre-Send Failure Guard before execution.")
        else:
            failed_lessons = [
                x["text"]
                for x in playbook_facts
                if "failed" in " ".join(x.get("tags", [])) or "failed" in x["text"].lower() or "never" in x["text"].lower()
            ]
            worked_lessons = [
                x["text"]
                for x in playbook_facts
                if "worked" in " ".join(x.get("tags", [])) or "winning" in x["text"].lower()
            ]
            root_cause = failure_reason.strip() or (failed_lessons[0] if failed_lessons else "Pre-flight safety verification against account constraints.")
            blocked_steps = failed_lessons[:3] or ["Blindly executing without checking account preferences or open promises."]
            corrected_steps = [
                f"1. Verify recipient and stakeholder rules for {acct_name} from laika-clients ({len(client_facts)} facts recalled).",
                f"2. Apply winning playbook constraint: {worked_lessons[0][:180]}" if worked_lessons else "2. Keep outreach concise and address open commitments before pitching.",
                f"3. Run Pre-Send Failure Guard before dispatching '{workflow_task[:80]}'.",
            ]
            if failure_reason.strip():
                corrected_steps.insert(2, f"3. Avoid the newly logged failure cause: {failure_reason.strip()[:160]}")
                corrected_steps[-1] = f"4. Run Pre-Send Failure Guard before dispatching '{workflow_task[:80]}'."
            verification_rule = "Require Risk Score = 0/100 in Pre-Send Failure Guard before final send or desktop commit."

        return {
            "ok": True,
            "account": acct_name,
            "workflow_task": workflow_task,
            "retained_failure": retained_failure,
            "root_cause": root_cause,
            "blocked_steps": blocked_steps,
            "corrected_steps": corrected_steps,
            "verification_rule": verification_rule,
            "reflection": r_res["text"],
            "llm_provider": llm_provider,
            "memory_mode": c_res["mode"],
            "memories_used": {
                CLIENTS_BANK: client_facts,
                PLAYBOOKS_BANK: playbook_facts,
            },
        }

    def export_markdown(self, account: str) -> str:
        """Render a portable Markdown call-prep and playbook dossier for an account."""
        acct = self._find_acct(account)
        acct_name = acct["name"] if acct else account
        prep = self.prepare_brief(account, use_memory=True)
        fu = self.draft_followup(account, use_memory=True)
        b = prep["brief"]
        d = fu["draft"]
        lines = [
            f"# Laika Call Brief: {acct_name}",
            "",
            f"- **Contact:** {prep['contact']}",
            f"- **Topic:** {prep['topic']}",
            f"- **Memory mode:** {prep['memory_mode']} | **AI engine:** {prep['llm_provider']}",
            "",
            "## Hindsight Reflection",
            prep["reflection"] or "No prior reflections yet.",
            "",
            "## Watch Out (Past Failed Tactics)",
            *[f"- {x}" for x in b["avoid_list"]],
            "",
            "## Open Commitments",
            *[f"- {x}" for x in b["open_commitments"]],
            "",
            "## Winning Playbooks",
            *[f"- {x}" for x in b["recommended_plays"]],
            "",
            "## Retained Account Context",
            *[f"- {x}" for x in b["key_context"]],
            "",
            "## Safe Follow-Up Draft",
            f"**Subject:** {d['subject']}",
            "",
            d["body"],
            "",
        ]
        return "\n".join(lines)


LaikaEngine = PlutoBriefEngine
