"""Tests for Pluto Brief dual-bank Hindsight integration, privacy scrubbing, and API routes."""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from brief_engine import LaikaEngine, clean_transcript_text
from hindsight_memory import (
    CLIENTS_BANK,
    PLAYBOOKS_BANK,
    HindsightMemory,
    scrub_private,
)
from laika_server import create_app


def _make_memory(tmp_path, client=None) -> HindsightMemory:
    store = str(tmp_path / "hs_local.json")
    return HindsightMemory(store_file=store, api_key="", base_url="https://api.hindsight.vectorize.io", client=client)


def test_privacy_scrubber_redacts_secrets_and_preserves_context():
    fake_api_key = "AIza" + "SyAbCdEfGhIjKlMnOpQrStUvWxYz1234"
    raw = (
        "Priya approved Q1 budget of $84k. password=Winter2026! pin: 4321 "
        "card=4111-2222-3333-4444 IFSC HDFC0001234 PAN ABCDE1234F "
        f"UPI priya@okhdfcbank key {fake_api_key}"
    )
    cleaned, count = scrub_private(raw)
    assert count >= 6
    assert "Winter2026!" not in cleaned
    assert "4111-2222-3333-4444" not in cleaned
    assert "HDFC0001234" not in cleaned
    assert "ABCDE1234F" not in cleaned
    assert "priya@okhdfcbank" not in cleaned
    assert fake_api_key not in cleaned
    assert "Priya approved Q1 budget of $84k." in cleaned
    spaced, n2 = scrub_private("card=4111-2222-3333-4444 with UPI priya@okhdfcbank")
    assert n2 == 2
    assert "[REDACTED_CARD] with UPI [REDACTED_UPI]" in spaced


def test_local_retain_recall_reflect_and_immutability(tmp_path):
    mem = _make_memory(tmp_path)
    r1 = mem.retain(
        "CFO Rajesh stalled after receiving annual pricing PDF before SOC2.",
        bank_id=CLIENTS_BANK,
        tags=["account:meridian-logistics", "pricing"],
    )
    assert r1["ok"] is True
    assert r1["mode"] == "local"

    mem.retain(
        "FAILED APPROACH: Annual PDF before SOC2 caused 11-day stall.",
        bank_id=PLAYBOOKS_BANK,
        tags=["account:meridian-logistics", "lesson", "failed"],
        mem_type="experience",
    )

    recalled = mem.recall("Rajesh pricing PDF SOC2", bank_id=CLIENTS_BANK, tags=["account:meridian-logistics"])
    assert len(recalled["results"]) == 1
    assert "Rajesh" in recalled["results"][0]["text"]

    # Mutating returned copy must not affect stored state
    recalled["results"][0]["tags"].append("mutated")
    again = mem.recall("Rajesh", bank_id=CLIENTS_BANK)
    assert "mutated" not in again["results"][0]["tags"]

    reflected = mem.reflect("What failed with pricing?", bank_id=PLAYBOOKS_BANK, tags=["account:meridian-logistics"])
    assert "11-day stall" in reflected["text"]
    assert len(mem.get_trace()) == 5


def test_cloud_sdk_retain_recall_reflect_and_sync(tmp_path):
    mock_cli = MagicMock()
    mock_cli.recall.return_value = SimpleNamespace(
        results=[
            SimpleNamespace(
                id="m1",
                text="Priya wants plain-text bullets under 120 words.",
                type="world",
                context="call",
                tags=["account:meridian-logistics"],
                occurred_start="2026-10-18T10:30:00Z",
                metadata={},
            )
        ]
    )
    mock_cli.reflect.return_value = SimpleNamespace(
        text="Lead with SOC2 summary and short bullets.",
        based_on=SimpleNamespace(memories=[SimpleNamespace(text="Annual PDF stalled CFO", type="experience")]),
    )

    mem = _make_memory(tmp_path, client=mock_cli)
    res = mem.retain("Secret password=abcd note about Priya", bank_id=CLIENTS_BANK, tags=["meridian"])
    assert res["mode"] == "cloud"
    assert res["scrubbed_count"] == 1
    assert "abcd" not in mock_cli.retain.call_args.kwargs["content"]

    rec = mem.recall("Priya email style", bank_id=CLIENTS_BANK)
    assert rec["mode"] == "cloud"
    assert rec["results"][0]["text"].startswith("Priya wants")

    ref = mem.reflect("How to approach Priya?", bank_id=PLAYBOOKS_BANK)
    assert ref["mode"] == "cloud"
    assert "SOC2" in ref["text"]
    assert len(ref["facts"]) == 1

    sync = mem.sync_local_to_cloud()
    assert sync["ok"] is True
    assert sync["synced"] == 1


def test_cloud_failure_falls_back_cleanly(tmp_path):
    failing_cli = MagicMock()
    failing_cli.retain.side_effect = RuntimeError("network timeout")
    failing_cli.recall.side_effect = RuntimeError("network timeout")
    mem = _make_memory(tmp_path, client=failing_cli)

    r = mem.retain("Meridian CFO likes quarterly billing.", bank_id=CLIENTS_BANK, tags=["meridian"])
    assert r["mode"] == "local-fallback"
    assert "RuntimeError" in r["error"]

    rec = mem.recall("quarterly billing", bank_id=CLIENTS_BANK)
    assert rec["mode"] == "local-fallback"
    assert len(rec["results"]) == 1


def test_brief_engine_learning_curve_before_and_after(tmp_path):
    mem = _make_memory(tmp_path)
    eng = LaikaEngine(memory=mem, accounts_file=str(tmp_path / "accounts.json"))
    seed = eng.seed_demo(reset=True)
    assert seed["seeded"] >= 10

    cmp_brief = eng.compare_brief("meridian-logistics")
    assert cmp_brief["stateless"]["memories_used"][CLIENTS_BANK] == []
    assert len(cmp_brief["hindsight"]["memories_used"][CLIENTS_BANK]) >= 2
    assert any("SOC2" in x or "PDF" in x for x in cmp_brief["hindsight"]["brief"]["avoid_list"])
    assert any("EDI" in x for x in cmp_brief["hindsight"]["brief"]["open_commitments"])

    cmp_fu = eng.compare_followup("meridian-logistics")
    assert "annual pricing PDF" in cmp_fu["stateless"]["draft"]["body"]
    assert "SOC2" in cmp_fu["hindsight"]["draft"]["body"]
    assert "EDI" in cmp_fu["hindsight"]["draft"]["body"]

    # Regression checks: no duplicate failed tactic in recommended_plays & no EDI leak from "credits"
    kestrel_brief = eng.compare_brief("kestrel-fintech")["hindsight"]["brief"]
    assert all("FAILED APPROACH" not in x for x in kestrel_brief["recommended_plays"])
    kestrel_fu = eng.compare_followup("kestrel-fintech")["hindsight"]["draft"]
    assert "EDI" not in kestrel_fu["body"]
    assert "curl" in kestrel_fu["body"]
    assert "90-day" in kestrel_fu["body"]

    apex_fu = eng.compare_followup("apex-diagnostics")["hindsight"]["draft"]
    assert "OpEx" in apex_fu["body"]
    assert "Dr. Sameer" in apex_fu["body"]

    qa = eng.ask("What happened with Meridian pricing?", account="meridian-logistics")
    assert "SOC2" in qa["answer"] or "Rajesh" in qa["answer"]

    # Pre-Send Failure Guard catches risky PDF + missing EDI promise and auto-fixes cleanly
    risky = eng.guard_followup(
        "meridian-logistics",
        subject="Standard Annual Pricing PDF",
        body="Hi Priya, I attached our standard annual pricing PDF for Rajesh.",
        auto_fix=True,
    )
    assert risky["status"] == "blocked"
    assert risky["risk_score"] >= 45
    assert any("SOC2" in r["title"] or "PDF" in r["title"] for r in risky["risks"])
    assert "SOC2" in risky["fixed_body"]
    assert "EDI" in risky["fixed_body"]

    # Safe draft passes Failure Guard cleanly
    safe_guard = eng.guard_followup(
        "meridian-logistics",
        subject="Quick recap — Meridian Logistics",
        body="Hi Priya, included SOC2 Type II summary, staggered quarterly billing, and the EDI webhook ETA promised on Dec 3.",
        auto_fix=False,
    )
    assert safe_guard["status"] == "pass"
    assert safe_guard["risks"] == []

    # Transcript extraction automatically identifies objections, commitments & failure lessons
    tx = eng.ingest_transcript(
        account="kestrel-fintech",
        contact="Arjun Mehta",
        channel="call",
        transcript="Arjun was worried about rate limits during peak hour. We promised p99 benchmark docs by Friday. Proposing an annual lock-in stalled the conversation.",
    )
    assert tx["ok"] is True
    assert len(tx["extracted"]["objections"]) >= 1
    assert len(tx["extracted"]["commitments"]) >= 1
    assert tx["extracted"]["outcome"] == "failed"

    # WebVTT transcript cleaning + Markdown export + AI failure recovery
    vtt = "WEBVTT\n\n1\n00:00:01.000 --> 00:00:04.000\n<v Priya>We need SOC2 first before pricing.</v>\n"
    assert clean_transcript_text(vtt, "call.vtt") == "We need SOC2 first before pricing."

    rec = eng.recover_workflow(
        "meridian-logistics",
        workflow_task="Send Q1 renewal pricing deck",
        failure_reason="Sending annual pricing PDF before SOC2 stalled CFO 11 days.",
    )
    assert rec["ok"] is True
    assert rec["retained_failure"] is not None
    assert len(rec["blocked_steps"]) >= 1
    assert len(rec["corrected_steps"]) >= 3

    md = eng.export_markdown("meridian-logistics")
    assert "# Laika Call Brief: Meridian Logistics" in md
    assert "SOC2" in md

    # Recording a new outcome updates subsequent briefs
    eng.record_outcome(
        account="Meridian Logistics",
        action_type="call",
        result="failed",
        lesson="Never pitch depot 7 rollout before IT completes warehouse Wi-Fi audit.",
    )
    after = eng.prepare_brief("meridian-logistics", topic="depot 7 rollout Wi-Fi")
    assert any("Wi-Fi audit" in x for x in after["brief"]["avoid_list"])


def test_fastapi_endpoints_end_to_end(tmp_path):
    mem = _make_memory(tmp_path)
    eng = LaikaEngine(memory=mem, accounts_file=str(tmp_path / "accounts.json"))
    client = TestClient(create_app(engine=eng))

    assert client.get("/").status_code == 200
    status = client.get("/api/status").json()
    assert status["app"] == "Laika"
    assert status["hindsight"]["mode"] == "local"
    assert len(status["accounts"]) == 3

    assert client.get("/api/memories?bank_id=invalid-bank").status_code == 400
    mems = client.get(f"/api/memories?bank_id={CLIENTS_BANK}").json()
    assert len(mems["items"]) >= 6

    cmp_res = client.post("/api/brief/compare", json={"account": "kestrel-fintech"}).json()
    assert "stateless" in cmp_res and "hindsight" in cmp_res

    ing = client.post(
        "/api/interact/ingest",
        json={
            "account": "Kestrel FinTech",
            "contact": "Arjun Mehta",
            "channel": "call",
            "summary": "Confirmed p99 latency under 120ms. Test otp=987654 should redact.",
            "lesson": "Sharing curl benchmark stopped technical hesitation immediately.",
            "outcome": "worked",
        },
    ).json()
    assert ing["client_memory"]["scrubbed_count"] == 1
    assert "987654" not in ing["client_memory"]["text"]
    assert ing["playbook_memory"] is not None

    trace = client.get("/api/trace?limit=20").json()
    assert len(trace["trace"]) > 0

    # Real account CRUD + per-account notes + delete memory
    created = client.post(
        "/api/accounts",
        json={
            "name": "Northstar Freight",
            "primary_contact": "Meera Kapoor (VP Ops)",
            "industry": "Logistics",
            "deal_value": "$60,000 ARR",
            "default_topic": "Q1 Pilot Kickoff",
        },
    )
    assert created.status_code == 200
    acct_id = created.json()["account"]["id"]
    assert any(a["id"] == acct_id for a in client.get("/api/accounts").json()["accounts"])

    note_res = client.post(
        "/api/interact/ingest",
        json={
            "account": acct_id,
            "contact": "Meera Kapoor",
            "channel": "call",
            "summary": "Requested a 30-day pilot with weekly SLA reports.",
            "lesson": "Lead with SLA reporting dashboard screenshot.",
            "outcome": "worked",
        },
    ).json()
    mem_id = note_res["client_memory"]["id"]

    acct_notes = client.get(f"/api/accounts/{acct_id}/notes").json()["items"]
    assert len(acct_notes) == 2

    assert client.get(f"/api/brief/single").status_code == 405
    single = client.post("/api/brief/single", json={"account": acct_id}).json()
    assert single["use_memory"] is True
    assert client.post("/api/followup/single", json={"account": acct_id}).status_code == 200

    guard_res = client.post(
        "/api/followup/guard",
        json={
            "account": "meridian-logistics",
            "subject": "Pricing PDF",
            "body": "Attached our standard annual pricing PDF.",
            "auto_fix": True,
        },
    )
    assert guard_res.status_code == 200
    assert guard_res.json()["status"] == "blocked"

    tx_res = client.post(
        "/api/transcript/extract",
        json={
            "account": acct_id,
            "contact": "Meera Kapoor",
            "channel": "call",
            "filename": "call.vtt",
            "transcript": "WEBVTT\n\n00:00:00.000 --> 00:00:05.000\nMeera asked for SLA proof by Monday. She rejected upfront onboarding fees.",
        },
    )
    assert tx_res.status_code == 200
    assert tx_res.json()["ok"] is True

    rec_res = client.post(
        "/api/workflow/recover",
        json={
            "account": acct_id,
            "workflow_task": "Send pilot pricing proposal",
            "failure_reason": "Upfront onboarding fee triggered procurement rejection.",
        },
    )
    assert rec_res.status_code == 200
    assert len(rec_res.json()["corrected_steps"]) >= 3

    exp_res = client.get(f"/api/accounts/{acct_id}/export")
    assert exp_res.status_code == 200
    assert "Laika Call Brief" in exp_res.text

    assert client.delete(f"/api/memories/{mem_id}").status_code == 200
    assert client.delete(f"/api/memories/{mem_id}").status_code == 404
    assert client.delete(f"/api/accounts/{acct_id}").status_code == 200
    assert client.delete(f"/api/accounts/{acct_id}").status_code == 404
