"""Realistic 100% synthetic B2B account interactions & playbook lessons for Laika.

Covers 3 enterprise accounts spanning multiple weeks so anyone testing Laika immediately
sees how dual-bank memory turns fragmented calls, emails, objections, and failed approaches
into sharp pre-call briefs and pre-send failure prevention.
"""
from __future__ import annotations

from typing import Any

from hindsight_memory import CLIENTS_BANK, PLAYBOOKS_BANK

SYNTHETIC_ACCOUNTS: list[dict[str, Any]] = [
    {
        "id": "meridian-logistics",
        "name": "Meridian Logistics",
        "industry": "Supply Chain & Fleet Ops",
        "deal_value": "$84,000 ARR",
        "primary_contact": "Priya Nair (VP Operations)",
        "stakeholders": ["Priya Nair (VP Operations)", "Rajesh Menon (CFO)"],
        "default_topic": "Q1 Renewal & Warehouse Automation Rollout",
        "default_call_summary": "Discussed rolling out automated dispatch alerts to 6 new depots in Q1. Rajesh asked about payment terms and security compliance timeline. Priya wants next steps sent to the leadership group today.",
    },
    {
        "id": "kestrel-fintech",
        "name": "Kestrel FinTech",
        "industry": "B2B Payments Infrastructure",
        "deal_value": "$120,000 ARR",
        "primary_contact": "Arjun Mehta (Head of Engineering)",
        "stakeholders": ["Arjun Mehta (Head of Engineering)", "Elena Vance (CTO)"],
        "default_topic": "Webhook Reliability & SLA Pilot Review",
        "default_call_summary": "Reviewed webhook delivery benchmarks during peak settlement hour. Arjun requested technical proof of idempotency and asked how contract lock-in works if traffic doubles.",
    },
    {
        "id": "apex-diagnostics",
        "name": "Apex Diagnostics",
        "industry": "Clinical Lab Network",
        "deal_value": "$54,000 ARR",
        "primary_contact": "Kavita Rao (Procurement Lead)",
        "stakeholders": ["Kavita Rao (Procurement Lead)", "Dr. Sameer Kulkarni (Ops Director)"],
        "default_topic": "Budget Approval & Phased Lab Onboarding",
        "default_call_summary": "Kavita confirmed the regional team likes the intake workflow but financing wants to delay big upfront invoices. Need to send a follow-up proposal before Friday.",
    },
]

SYNTHETIC_MEMORIES: list[dict[str, Any]] = [
    # ---- Meridian Logistics ----
    {
        "id": "seed-meridian-1",
        "bank_id": CLIENTS_BANK,
        "timestamp": "2026-10-18T10:30:00+00:00",
        "context": "Discovery call with Meridian Logistics",
        "tags": ["account:meridian-logistics", "meridian", "discovery", "stakeholder"],
        "metadata": {"account": "Meridian Logistics", "contact": "Priya Nair", "channel": "call"},
        "text": "Meridian Logistics initial discovery call with Priya Nair (VP Operations). Managing 14 regional depots; frustrated by manual spreadsheet dispatch updates. She prefers concise bullet-point email recaps under 120 words and never reads long PDF attachments on mobile.",
    },
    {
        "id": "seed-meridian-2",
        "bank_id": CLIENTS_BANK,
        "timestamp": "2026-11-04T14:15:00+00:00",
        "context": "Pricing review email thread with CFO",
        "tags": ["account:meridian-logistics", "meridian", "pricing", "objection"],
        "metadata": {"account": "Meridian Logistics", "contact": "Rajesh Menon", "channel": "email"},
        "text": "Meridian Logistics CFO Rajesh Menon stalled the deal for 11 days after receiving an annual upfront pricing PDF before the SOC2 Type II report. He explicitly requires security documentation and staggered quarterly billing before approving deals over $50k.",
    },
    {
        "id": "seed-meridian-3",
        "bank_id": CLIENTS_BANK,
        "timestamp": "2026-12-03T11:00:00+00:00",
        "context": "Technical check-in call — open commitment",
        "tags": ["account:meridian-logistics", "meridian", "commitment", "open-item"],
        "metadata": {"account": "Meridian Logistics", "contact": "Priya Nair", "channel": "call"},
        "text": "Open commitment for Meridian Logistics: our team promised Priya Nair a custom EDI webhook ETA and sample retry payload by December 20. No confirmation email has been sent yet — follow up proactively before pitching the 6-depot expansion.",
    },
    {
        "id": "seed-meridian-pb-1",
        "bank_id": PLAYBOOKS_BANK,
        "timestamp": "2026-11-12T16:00:00+00:00",
        "context": "Failed follow-up lesson (scar tissue)",
        "tags": ["account:meridian-logistics", "meridian", "lesson", "failed", "email"],
        "metadata": {"outcome": "failed", "account": "Meridian Logistics"},
        "text": "FAILED APPROACH at Meridian Logistics: sending a 6-page annual pricing PDF before the SOC2 compliance pack triggered an 11-day CFO stall. Never lead with annual pricing PDFs — attach SOC2 summary first and offer staggered quarterly terms.",
    },
    {
        "id": "seed-meridian-pb-2",
        "bank_id": PLAYBOOKS_BANK,
        "timestamp": "2026-11-26T09:45:00+00:00",
        "context": "Winning follow-up pattern",
        "tags": ["account:meridian-logistics", "meridian", "lesson", "worked", "email"],
        "metadata": {"outcome": "worked", "account": "Meridian Logistics"},
        "text": "WINNING PLAYBOOK for Priya Nair (Meridian Logistics): a 95-word plain-text email with 3 bullet points and a direct link (no heavy PDF attachment) earned a reply in 22 minutes and unlocked the technical check-in.",
    },

    # ---- Kestrel FinTech ----
    {
        "id": "seed-kestrel-1",
        "bank_id": CLIENTS_BANK,
        "timestamp": "2026-10-29T12:00:00+00:00",
        "context": "Architecture review with Kestrel FinTech",
        "tags": ["account:kestrel-fintech", "kestrel", "technical", "objection"],
        "metadata": {"account": "Kestrel FinTech", "contact": "Arjun Mehta", "channel": "call"},
        "text": "Kestrel FinTech Head of Engineering Arjun Mehta was burned last year when a prior vendor silently deprecated a webhook header and caused $18k in failed settlements. He distrusts marketing claims and asks for curl examples, idempotency keys, and p99 latency guarantees.",
    },
    {
        "id": "seed-kestrel-2",
        "bank_id": CLIENTS_BANK,
        "timestamp": "2026-11-21T15:30:00+00:00",
        "context": "Commercial discussion with CTO",
        "tags": ["account:kestrel-fintech", "kestrel", "pricing", "objection"],
        "metadata": {"account": "Kestrel FinTech", "contact": "Elena Vance", "channel": "email"},
        "text": "Kestrel FinTech CTO Elena Vance rejected a 2-year lock-in clause twice. She wants a 90-day usage-based pilot with explicit exit clauses and 99.95% uptime SLA credits before committing to annual terms.",
    },
    {
        "id": "seed-kestrel-pb-1",
        "bank_id": PLAYBOOKS_BANK,
        "timestamp": "2026-11-25T10:15:00+00:00",
        "context": "Failed outreach lesson (scar tissue)",
        "tags": ["account:kestrel-fintech", "kestrel", "lesson", "failed", "messaging"],
        "metadata": {"outcome": "failed", "account": "Kestrel FinTech"},
        "text": "FAILED APPROACH at Kestrel FinTech: using buzzwords like 'seamless AI-powered reliability' and proposing a 2-year contract caused Arjun to go silent for 2 weeks. Lead with concrete p99 metrics, curl payloads, and a 90-day pilot option.",
    },

    # ---- Apex Diagnostics ----
    {
        "id": "seed-apex-1",
        "bank_id": CLIENTS_BANK,
        "timestamp": "2026-11-08T11:20:00+00:00",
        "context": "Procurement call with Apex Diagnostics",
        "tags": ["account:apex-diagnostics", "apex", "budget", "preference"],
        "metadata": {"account": "Apex Diagnostics", "contact": "Kavita Rao", "channel": "call"},
        "text": "Apex Diagnostics has a strict year-end CapEx freeze until January 15, 2027. Procurement Lead Kavita Rao can only approve phased monthly onboarding under $4,500/month out of OpEx before mid-January.",
    },
    {
        "id": "seed-apex-2",
        "bank_id": CLIENTS_BANK,
        "timestamp": "2026-12-01T13:10:00+00:00",
        "context": "Missed routing / escalation lesson",
        "tags": ["account:apex-diagnostics", "apex", "stakeholder", "open-item"],
        "metadata": {"account": "Apex Diagnostics", "contact": "Kavita Rao", "channel": "email"},
        "text": "Always CC Dr. Sameer Kulkarni (Ops Director) on clinical workflow changes, but never send automated follow-up reminders to the generic labs-billing alias — Kavita flagged that mistake on Dec 1.",
    },
    {
        "id": "seed-apex-pb-1",
        "bank_id": PLAYBOOKS_BANK,
        "timestamp": "2026-12-02T09:00:00+00:00",
        "context": "Desktop automation scar tissue",
        "tags": ["account:apex-diagnostics", "apex", "lesson", "failed", "desktop"],
        "metadata": {"outcome": "failed", "account": "Apex Diagnostics"},
        "text": "FAILED WORKFLOW at Apex Diagnostics: Laika auto-filled the generic labs-billing@ alias from Chrome history and annoyed procurement. Always verify direct recipient address against retained contact memory before drafting or sending.",
    },
]


def get_accounts() -> list[dict[str, Any]]:
    return [dict(a, stakeholders=list(a["stakeholders"])) for a in SYNTHETIC_ACCOUNTS]


def find_account(account_id_or_name: str) -> dict[str, Any] | None:
    target = str(account_id_or_name or "").strip().lower()
    for acct in SYNTHETIC_ACCOUNTS:
        if acct["id"].lower() == target or acct["name"].lower() == target:
            return dict(acct, stakeholders=list(acct["stakeholders"]))
    return None
