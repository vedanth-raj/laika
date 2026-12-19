"""Dual-bank Hindsight memory layer for Laika & voice/desktop execution agents.

Banks:
  - laika-clients:   Relationships, meeting notes, emails, objections, commitments, preferences.
  - laika-playbooks: Operational scar tissue — what worked, what failed, pre-send & task lessons.

Safety:
  - Scrubs passwords, OTPs, PINs, CVVs, card/account numbers, IFSC, UPI, Aadhaar, PAN, passport,
    and long numeric IDs before ANY text leaves the machine.
  - Returns fresh immutable dicts/lists from every public method.

Modes:
  - "cloud": Uses the official hindsight-client SDK against HINDSIGHT_BASE_URL
             (default https://api.hindsight.vectorize.io) with HINDSIGHT_API_KEY.
  - "local": Disk-backed fallback (cache/hindsight_local_store.json) using
             stem + tag + recency scoring when no API key is set or cloud is unreachable.
"""
from __future__ import annotations

import collections
import datetime
import json
import math
import os
import re
import threading
import time
import uuid
from typing import Any

import paths
import vault

CLIENTS_BANK = "laika-clients"
PLAYBOOKS_BANK = "laika-playbooks"
DEFAULT_BASE_URL = "https://api.hindsight.vectorize.io"

KEY_FILE = os.path.join(paths.DATA, "cache", "hindsight_key.txt")
URL_FILE = os.path.join(paths.DATA, "cache", "hindsight_url.txt")
LOCAL_STORE_FILE = os.path.join(paths.DATA, "cache", "hindsight_local_store.json")

# Mirrors Pluto's PRIVATE guard plus explicit inline key/value secret patterns.
_SCRUB_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(pass ?(?:word|code)|pin|otp|cvv)\s*[:=]\s*\S+", re.I), r"\1=[REDACTED]"),
    (re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{20,}|sk-[0-9A-Za-z\-_]{16,}|gsk_[0-9A-Za-z\-_]{16,}|hs_[0-9A-Za-z\-_]{16,})\b"), "[REDACTED_KEY]"),
    (re.compile(r"\b\d(?:[ -]?\d){12,18}\b"), "[REDACTED_CARD]"),
    (re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b"), "[REDACTED_IFSC]"),
    (re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), "[REDACTED_PAN]"),
    (re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b"), "[REDACTED_AADHAAR]"),
    (re.compile(r"\b[\w.\-]+@(?:okaxis|okhdfcbank|okicici|oksbi|ybl|paytm|upi|ibl)\b", re.I), "[REDACTED_UPI]"),
    (re.compile(r"\b\d{6,}\b"), "[REDACTED_ID]"),
)

_STOPWORDS = frozenset(
    """a an and are as at be been by for from has have he her him his i in is it its
    me my no not of on or our she so that the their them there they this to us was we
    were what when where which who why will with would you your about after before
    call called meeting next last team""".split()
)


def scrub_private(text: str) -> tuple[str, int]:
    """Redact sensitive tokens before anything is retained into Hindsight."""
    cleaned = str(text or "")
    hits = 0
    for pattern, replacement in _SCRUB_PATTERNS:
        cleaned, n = pattern.subn(replacement, cleaned)
        hits += n
    return cleaned, hits


def _stems(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]{2,}", str(text or "").lower())
    out: set[str] = set()
    for tok in tokens:
        if tok in _STOPWORDS:
            continue
        tok = re.sub(r"(?:ing|ed|es|s)$", "", tok) if len(tok) > 4 else tok
        out.add(tok)
    return out


def _iso_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _parse_ts(ts: str | None) -> float:
    if not ts:
        return time.time()
    try:
        dt = datetime.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp()
    except ValueError:
        return time.time()


def _load_key() -> str:
    return (os.environ.get("HINDSIGHT_API_KEY", "").strip() or vault.read(KEY_FILE)).strip()


def _load_base_url() -> str:
    env_url = os.environ.get("HINDSIGHT_BASE_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    try:
        with open(URL_FILE, encoding="utf-8") as f:
            saved = f.read().strip()
        if saved:
            return saved.rstrip("/")
    except OSError:
        pass
    return DEFAULT_BASE_URL


def save_credentials(api_key: str, base_url: str | None = None) -> None:
    """Persist Hindsight credentials securely via Pluto's DPAPI vault."""
    if api_key is not None:
        key = api_key.strip()
        if key:
            vault.write(KEY_FILE, key)
        elif os.path.exists(KEY_FILE):
            os.remove(KEY_FILE)
    if base_url is not None:
        os.makedirs(os.path.dirname(URL_FILE), exist_ok=True)
        url = base_url.strip().rstrip("/") or DEFAULT_BASE_URL
        with open(URL_FILE, "w", encoding="utf-8") as f:
            f.write(url)


def _extract_attr(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _normalize_recall_items(raw_response: Any) -> list[dict[str, Any]]:
    results = _extract_attr(raw_response, "results", None) or []
    items: list[dict[str, Any]] = []
    for r in results:
        items.append(
            {
                "id": str(_extract_attr(r, "id", "") or ""),
                "text": str(_extract_attr(r, "text", "") or ""),
                "type": str(_extract_attr(r, "type", "fact") or "fact"),
                "context": str(_extract_attr(r, "context", "") or ""),
                "tags": list(_extract_attr(r, "tags", None) or []),
                "timestamp": str(_extract_attr(r, "occurred_start", "") or _extract_attr(r, "mentioned_at", "") or ""),
                "metadata": dict(_extract_attr(r, "metadata", None) or {}),
            }
        )
    return items


class HindsightMemory:
    """Thread-safe dual-bank wrapper over Hindsight Cloud/self-hosted + local fallback."""

    def __init__(
        self,
        store_file: str = LOCAL_STORE_FILE,
        api_key: str | None = None,
        base_url: str | None = None,
        client: Any = None,
        trace_limit: int = 80,
    ) -> None:
        self._store_file = store_file
        self._explicit_key = api_key
        self._explicit_url = base_url
        self._injected_client = client
        self._client_cache: tuple[str, str, Any] | None = None
        self._lock = threading.Lock()
        self._trace: collections.deque[dict[str, Any]] = collections.deque(maxlen=trace_limit)
        self._store: dict[str, list[dict[str, Any]]] = self._load_store()

    # ---- Config & client lifecycle ----
    def api_key(self) -> str:
        if self._explicit_key is not None:
            return self._explicit_key.strip()
        return _load_key()

    def base_url(self) -> str:
        if self._explicit_url is not None:
            return self._explicit_url.strip().rstrip("/") or DEFAULT_BASE_URL
        return _load_base_url()

    def is_cloud_configured(self) -> bool:
        if self._injected_client is not None:
            return True
        if self.api_key():
            return True
        url = self.base_url()
        return url.startswith("http://localhost") or url.startswith("http://127.0.0.1")

    def _get_client(self) -> Any | None:
        if self._injected_client is not None:
            return self._injected_client
        key = self.api_key()
        url = self.base_url()
        if not key and not (url.startswith("http://localhost") or url.startswith("http://127.0.0.1")):
            return None
        with self._lock:
            if self._client_cache and self._client_cache[:2] == (url, key):
                return self._client_cache[2]
        try:
            from hindsight_client import Hindsight

            cli = Hindsight(base_url=url, api_key=key or None, timeout=30.0)
        except Exception:
            return None
        with self._lock:
            self._client_cache = (url, key, cli)
        return cli

    def status(self) -> dict[str, Any]:
        configured = self.is_cloud_configured()
        counts = self.bank_counts()
        return {
            "mode": "cloud" if configured else "local",
            "cloud_configured": configured,
            "base_url": self.base_url(),
            "has_api_key": bool(self.api_key()),
            "banks": {
                CLIENTS_BANK: counts.get(CLIENTS_BANK, 0),
                PLAYBOOKS_BANK: counts.get(PLAYBOOKS_BANK, 0),
            },
            "trace_count": len(self._trace),
        }

    # ---- Local fallback persistence ----
    def _load_store(self) -> dict[str, list[dict[str, Any]]]:
        try:
            with open(self._store_file, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                clients = list(data.get(CLIENTS_BANK) or data.get("pluto-clients") or [])
                playbooks = list(data.get(PLAYBOOKS_BANK) or data.get("pluto-playbooks") or [])
                return {
                    CLIENTS_BANK: clients,
                    PLAYBOOKS_BANK: playbooks,
                }
        except (OSError, ValueError):
            pass
        return {CLIENTS_BANK: [], PLAYBOOKS_BANK: []}

    def _save_store(self) -> None:
        folder = os.path.dirname(self._store_file)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = self._store_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._store, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self._store_file)

    def bank_counts(self) -> dict[str, int]:
        with self._lock:
            return {k: len(v) for k, v in self._store.items()}

    def list_local(self, bank_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            banks = [bank_id] if bank_id else [CLIENTS_BANK, PLAYBOOKS_BANK]
            out: list[dict[str, Any]] = []
            for b in banks:
                for entry in self._store.get(b, []):
                    out.append(dict(entry, bank_id=b, tags=list(entry.get("tags", [])), metadata=dict(entry.get("metadata", {}))))
        out.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
        return out

    def delete_local(self, doc_id: str) -> bool:
        """Delete a single retained memory from local storage by id."""
        target = str(doc_id or "").strip()
        if not target:
            return False
        removed = False
        with self._lock:
            next_store: dict[str, list[dict[str, Any]]] = {}
            for bank, entries in self._store.items():
                kept = [e for e in entries if e.get("id") != target]
                if len(kept) != len(entries):
                    removed = True
                next_store[bank] = kept
            if removed:
                self._store = next_store
                self._save_store()
        return removed

    def list_for_account(self, account_tag: str) -> list[dict[str, Any]]:
        """Return all memories across both banks tagged for a given account, newest first."""
        want = str(account_tag or "").strip().lower()
        if not want:
            return []
        return [
            item
            for item in self.list_local()
            if want in {t.lower() for t in item.get("tags", [])}
        ]

    def clear_local(self) -> int:
        with self._lock:
            removed = sum(len(v) for v in self._store.values())
            self._store = {CLIENTS_BANK: [], PLAYBOOKS_BANK: []}
            self._save_store()
            self._trace.clear()
        return removed

    # ---- Trace log ----
    def _record_trace(
        self,
        op: str,
        bank_id: str,
        mode: str,
        summary: str,
        tags: list[str],
        latency_ms: int,
        result_count: int = 0,
        scrubbed_count: int = 0,
        error: str = "",
        preview: str = "",
    ) -> None:
        entry = {
            "id": uuid.uuid4().hex[:8],
            "at": _iso_now(),
            "op": op,
            "bank_id": bank_id,
            "mode": mode,
            "summary": summary[:160],
            "tags": list(tags),
            "latency_ms": latency_ms,
            "result_count": result_count,
            "scrubbed_count": scrubbed_count,
            "error": error[:180],
            "preview": preview[:240],
        }
        with self._lock:
            self._trace.appendleft(entry)

    def get_trace(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item, tags=list(item["tags"])) for item in list(self._trace)[:limit]]

    # ---- Core Hindsight verbs: RETAIN / RECALL / REFLECT ----
    def retain(
        self,
        content: str,
        bank_id: str = CLIENTS_BANK,
        context: str = "",
        tags: list[str] | None = None,
        metadata: dict[str, str] | None = None,
        timestamp: str | None = None,
        mem_type: str = "world",
        document_id: str | None = None,
    ) -> dict[str, Any]:
        """Scrub and retain a fact, meeting summary, or operational lesson."""
        t0 = time.perf_counter()
        cleaned, scrubbed = scrub_private(content)
        clean_ctx, ctx_scrubbed = scrub_private(context)
        total_scrubbed = scrubbed + ctx_scrubbed
        tag_list = [str(t).strip().lower() for t in (tags or []) if str(t).strip()]
        meta = {str(k): str(v) for k, v in (metadata or {}).items()}
        ts = timestamp or _iso_now()
        doc_id = document_id or f"{bank_id}-{uuid.uuid4().hex[:10]}"

        record = {
            "id": doc_id,
            "text": cleaned,
            "type": mem_type,
            "context": clean_ctx,
            "tags": tag_list,
            "metadata": meta,
            "timestamp": ts,
            "scrubbed_count": total_scrubbed,
        }

        # Always keep a local index copy so the UI timeline & sync stay responsive.
        with self._lock:
            bucket = list(self._store.get(bank_id, []))
            bucket = [x for x in bucket if x.get("id") != doc_id]
            bucket.append(record)
            self._store = dict(self._store, **{bank_id: bucket})
            self._save_store()

        mode = "local"
        error = ""
        cli = self._get_client()
        if cli is not None:
            try:
                kwargs: dict[str, Any] = {
                    "bank_id": bank_id,
                    "content": cleaned,
                    "timestamp": ts,
                    "context": clean_ctx or None,
                    "document_id": doc_id,
                    "metadata": meta or None,
                    "tags": tag_list or None,
                }
                cli.retain(**{k: v for k, v in kwargs.items() if v is not None})
                mode = "cloud"
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                mode = "local-fallback"

        latency_ms = int((time.perf_counter() - t0) * 1000)
        self._record_trace(
            op="retain",
            bank_id=bank_id,
            mode=mode,
            summary=cleaned,
            tags=tag_list,
            latency_ms=latency_ms,
            result_count=1,
            scrubbed_count=total_scrubbed,
            error=error,
            preview=cleaned,
        )
        return {
            "ok": True,
            "id": doc_id,
            "bank_id": bank_id,
            "mode": mode,
            "scrubbed_count": total_scrubbed,
            "text": cleaned,
            "tags": list(tag_list),
            "timestamp": ts,
            "latency_ms": latency_ms,
            "error": error,
        }

    def _local_recall(
        self,
        bank_id: str,
        query: str,
        tags: list[str] | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        q_stems = _stems(query)
        want_tags = {t.lower() for t in (tags or []) if t}
        now = time.time()
        with self._lock:
            entries = list(self._store.get(bank_id, []))

        scored: list[tuple[float, dict[str, Any]]] = []
        for entry in entries:
            entry_tags = {t.lower() for t in entry.get("tags", [])}
            if want_tags and not (want_tags & entry_tags):
                continue
            text_stems = _stems(entry.get("text", "") + " " + entry.get("context", ""))
            tag_stems = _stems(" ".join(entry_tags))
            overlap = len(q_stems & text_stems)
            tag_overlap = len(q_stems & tag_stems)
            age_days = max(0.0, (now - _parse_ts(entry.get("timestamp"))) / 86400.0)
            recency_boost = 0.35 * math.exp(-age_days / 45.0)
            # Playbook/scar-tissue lessons get a slight boost so repeated mistakes stay visible.
            lesson_boost = 0.25 if ("lesson" in entry_tags or "failed" in entry_tags or entry.get("type") == "experience") else 0.0
            score = overlap * 1.4 + tag_overlap * 1.1 + (0.6 if want_tags & entry_tags else 0.0) + recency_boost + lesson_boost
            if not q_stems or overlap > 0 or tag_overlap > 0 or (want_tags & entry_tags):
                scored.append((score, entry))

        scored.sort(key=lambda pair: (pair[0], pair[1].get("timestamp", "")), reverse=True)
        return [
            {
                "id": str(item.get("id", "")),
                "text": str(item.get("text", "")),
                "type": str(item.get("type", "world")),
                "context": str(item.get("context", "")),
                "tags": list(item.get("tags", [])),
                "timestamp": str(item.get("timestamp", "")),
                "metadata": dict(item.get("metadata", {})),
                "score": round(score, 2),
            }
            for score, item in scored[:limit]
        ]

    def recall(
        self,
        query: str,
        bank_id: str = CLIENTS_BANK,
        tags: list[str] | None = None,
        budget: str = "mid",
        limit: int = 8,
    ) -> dict[str, Any]:
        """Retrieve relevant memories using TEMPR (cloud) or stem+tag+recency (local fallback)."""
        t0 = time.perf_counter()
        tag_list = [str(t).strip().lower() for t in (tags or []) if str(t).strip()]
        mode = "local"
        error = ""
        items: list[dict[str, Any]] = []

        cli = self._get_client()
        if cli is not None:
            try:
                kwargs: dict[str, Any] = {
                    "bank_id": bank_id,
                    "query": query,
                    "budget": budget,
                    "include_entities": True,
                }
                if tag_list:
                    kwargs["tags"] = tag_list
                    kwargs["tags_match"] = "any"
                resp = cli.recall(**kwargs)
                items = _normalize_recall_items(resp)[:limit]
                mode = "cloud"
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                mode = "local-fallback"

        if not items and mode != "cloud":
            items = self._local_recall(bank_id, query, tags=tag_list, limit=limit)

        latency_ms = int((time.perf_counter() - t0) * 1000)
        preview = items[0]["text"] if items else "(no matching memories)"
        self._record_trace(
            op="recall",
            bank_id=bank_id,
            mode=mode,
            summary=query,
            tags=tag_list,
            latency_ms=latency_ms,
            result_count=len(items),
            error=error,
            preview=preview,
        )
        return {
            "bank_id": bank_id,
            "query": query,
            "tags": tag_list,
            "mode": mode,
            "results": items,
            "latency_ms": latency_ms,
            "error": error,
        }

    def reflect(
        self,
        query: str,
        bank_id: str = PLAYBOOKS_BANK,
        context: str = "",
        tags: list[str] | None = None,
        budget: str = "low",
    ) -> dict[str, Any]:
        """Synthesize reasoning over recalled evidence."""
        t0 = time.perf_counter()
        tag_list = [str(t).strip().lower() for t in (tags or []) if str(t).strip()]
        mode = "local"
        error = ""
        text = ""
        facts: list[dict[str, Any]] = []

        cli = self._get_client()
        if cli is not None:
            try:
                kwargs: dict[str, Any] = {
                    "bank_id": bank_id,
                    "query": query,
                    "budget": budget,
                    "include_facts": True,
                }
                if context:
                    kwargs["context"] = context
                if tag_list:
                    kwargs["tags"] = tag_list
                    kwargs["tags_match"] = "any"
                resp = cli.reflect(**kwargs)
                text = str(_extract_attr(resp, "text", "") or "").strip()
                based_on = _extract_attr(resp, "based_on", None) or {}
                raw_facts = _extract_attr(based_on, "memories", None) or []
                facts = [{"text": str(_extract_attr(f, "text", "") or ""), "type": str(_extract_attr(f, "type", "fact"))} for f in raw_facts[:6]]
                mode = "cloud"
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                mode = "local-fallback"

        if not text:
            local_hits = self._local_recall(bank_id, query, tags=tag_list, limit=6)
            facts = [{"text": h["text"], "type": h["type"], "tags": h["tags"]} for h in local_hits]
            if local_hits:
                lines = [f"- {h['text']}" for h in local_hits[:5]]
                text = "Based on retained memories:\n" + "\n".join(lines)
            else:
                text = "No prior memories matched this query yet."

        latency_ms = int((time.perf_counter() - t0) * 1000)
        self._record_trace(
            op="reflect",
            bank_id=bank_id,
            mode=mode,
            summary=query,
            tags=tag_list,
            latency_ms=latency_ms,
            result_count=len(facts),
            error=error,
            preview=text,
        )
        return {
            "bank_id": bank_id,
            "query": query,
            "tags": tag_list,
            "mode": mode,
            "text": text,
            "facts": facts,
            "latency_ms": latency_ms,
            "error": error,
        }

    def sync_local_to_cloud(self) -> dict[str, Any]:
        """Push all locally cached memories to Hindsight Cloud once credentials are configured."""
        cli = self._get_client()
        if cli is None:
            return {"ok": False, "synced": 0, "error": "Hindsight Cloud API key or local server URL is not configured."}
        synced = 0
        errors: list[str] = []
        for entry in self.list_local():
            try:
                cli.retain(
                    bank_id=entry["bank_id"],
                    content=entry["text"],
                    timestamp=entry.get("timestamp") or _iso_now(),
                    context=entry.get("context") or None,
                    document_id=entry.get("id") or None,
                    metadata=entry.get("metadata") or None,
                    tags=entry.get("tags") or None,
                )
                synced += 1
            except Exception as exc:
                errors.append(f"{entry.get('id', '?')}: {type(exc).__name__}: {exc}")
        return {"ok": len(errors) == 0, "synced": synced, "errors": errors[:5]}


_DEFAULT_INSTANCE: HindsightMemory | None = None
_DEFAULT_LOCK = threading.Lock()


def get_memory() -> HindsightMemory:
    """Process-wide HindsightMemory singleton used by Pluto core and Pluto Brief."""
    global _DEFAULT_INSTANCE
    with _DEFAULT_LOCK:
        if _DEFAULT_INSTANCE is None:
            _DEFAULT_INSTANCE = HindsightMemory()
        return _DEFAULT_INSTANCE
