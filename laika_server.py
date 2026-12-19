"""Laika Studio — FastAPI server for AI Meeting Memory & Pre-Send Failure Guard.

Run:
    python laika_server.py
Open:
    http://127.0.0.1:8765
"""
from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import paths
from brief_engine import LaikaEngine, llm_status, save_llm_keys, save_ollama_model
from hindsight_memory import CLIENTS_BANK, PLAYBOOKS_BANK, get_memory, save_credentials

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UI_DIR = os.path.join(BASE_DIR, "brief_ui")


class BriefRequest(BaseModel):
    account: str = Field(..., min_length=1, max_length=120)
    contact: str = Field(default="", max_length=120)
    topic: str = Field(default="", max_length=200)


class FollowupRequest(BaseModel):
    account: str = Field(..., min_length=1, max_length=120)
    contact: str = Field(default="", max_length=120)
    call_summary: str = Field(default="", max_length=2000)


class GuardRequest(BaseModel):
    account: str = Field(..., min_length=1, max_length=120)
    subject: str = Field(default="", max_length=300)
    body: str = Field(default="", max_length=5000)
    auto_fix: bool = False


class IngestRequest(BaseModel):
    account: str = Field(..., min_length=1, max_length=120)
    contact: str = Field(..., min_length=1, max_length=120)
    channel: str = Field(default="call", max_length=40)
    summary: str = Field(..., min_length=3, max_length=3000)
    lesson: str = Field(default="", max_length=1000)
    outcome: str = Field(default="", max_length=40)


class TranscriptRequest(BaseModel):
    account: str = Field(..., min_length=1, max_length=120)
    contact: str = Field(default="", max_length=120)
    channel: str = Field(default="call", max_length=40)
    transcript: str = Field(..., min_length=5, max_length=25000)
    filename: str = Field(default="", max_length=160)


class RecoverRequest(BaseModel):
    account: str = Field(..., min_length=1, max_length=120)
    workflow_task: str = Field(..., min_length=3, max_length=400)
    failure_reason: str = Field(default="", max_length=1000)


class OutcomeRequest(BaseModel):
    account: str = Field(..., min_length=1, max_length=120)
    action_type: str = Field(default="email", max_length=60)
    result: str = Field(default="worked", max_length=40)
    lesson: str = Field(..., min_length=3, max_length=1200)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=600)
    account: str = Field(default="", max_length=120)


class ReflectRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=600)
    bank_id: str = Field(default=PLAYBOOKS_BANK, max_length=80)


class RecallRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=400)
    bank_id: str = Field(default=CLIENTS_BANK, max_length=80)


class CredentialsRequest(BaseModel):
    hindsight_api_key: str | None = None
    hindsight_base_url: str | None = None
    gemini_key: str | None = None
    groq_key: str | None = None
    ollama_model: str | None = None


class AccountCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    primary_contact: str = Field(..., min_length=2, max_length=120)
    industry: str = Field(default="Enterprise", max_length=80)
    deal_value: str = Field(default="", max_length=60)
    default_topic: str = Field(default="", max_length=180)
    default_call_summary: str = Field(default="", max_length=1200)


class SeedRequest(BaseModel):
    reset: bool = False


def create_app(engine: LaikaEngine | None = None) -> FastAPI:
    app = FastAPI(title="Laika — AI Meeting Memory & Pre-Send Failure Guard", version="1.0.0")
    eng = engine or LaikaEngine(get_memory())
    eng.ensure_seeded()

    if os.path.isdir(UI_DIR):
        app.mount("/static", StaticFiles(directory=UI_DIR), name="static")

    @app.get("/")
    def index() -> FileResponse:
        page = os.path.join(UI_DIR, "index.html")
        if not os.path.isfile(page):
            raise HTTPException(status_code=404, detail="UI not built")
        return FileResponse(page)

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        return {
            "app": "Laika",
            "data_dir": paths.DATA,
            "hindsight": eng.memory.status(),
            "llm": llm_status(),
            "accounts": eng.accounts(),
        }

    @app.get("/api/memories")
    def memories(bank_id: str | None = None) -> dict[str, Any]:
        allowed = {CLIENTS_BANK, PLAYBOOKS_BANK}
        if bank_id and bank_id not in allowed:
            raise HTTPException(status_code=400, detail=f"bank_id must be one of {sorted(allowed)}")
        return {
            "items": eng.memory.list_local(bank_id=bank_id),
            "banks": eng.memory.bank_counts(),
            "mode": eng.memory.status()["mode"],
        }

    @app.get("/api/trace")
    def trace(limit: int = 40) -> dict[str, Any]:
        safe_limit = max(1, min(limit, 80))
        return {"trace": eng.memory.get_trace(limit=safe_limit)}

    @app.get("/api/accounts")
    def list_accounts() -> dict[str, Any]:
        return {"accounts": eng.accounts()}

    @app.post("/api/accounts")
    def create_account(req: AccountCreateRequest) -> dict[str, Any]:
        acct = eng.create_account(
            name=req.name,
            primary_contact=req.primary_contact,
            industry=req.industry,
            deal_value=req.deal_value,
            default_topic=req.default_topic,
            default_call_summary=req.default_call_summary,
        )
        return {"ok": True, "account": acct, "accounts": eng.accounts()}

    @app.delete("/api/accounts/{account_id}")
    def delete_account(account_id: str) -> dict[str, Any]:
        if not eng.delete_account(account_id):
            raise HTTPException(status_code=404, detail="Account not found")
        return {"ok": True, "accounts": eng.accounts()}

    @app.get("/api/accounts/{account_id}/notes")
    def account_notes(account_id: str) -> dict[str, Any]:
        return {"items": eng.account_notes(account_id)}

    @app.delete("/api/memories/{doc_id}")
    def delete_memory(doc_id: str) -> dict[str, Any]:
        if not eng.memory.delete_local(doc_id):
            raise HTTPException(status_code=404, detail="Memory not found")
        return {"ok": True, "banks": eng.memory.bank_counts()}

    @app.post("/api/brief/single")
    def single_brief(req: BriefRequest) -> dict[str, Any]:
        return eng.prepare_brief(req.account, contact=req.contact, topic=req.topic, use_memory=True)

    @app.post("/api/followup/single")
    def single_followup(req: FollowupRequest) -> dict[str, Any]:
        return eng.draft_followup(req.account, contact=req.contact, call_summary=req.call_summary, use_memory=True)

    @app.post("/api/followup/guard")
    def guard_followup(req: GuardRequest) -> dict[str, Any]:
        return eng.guard_followup(req.account, subject=req.subject, body=req.body, auto_fix=req.auto_fix)

    @app.post("/api/brief/compare")
    def compare_brief(req: BriefRequest) -> dict[str, Any]:
        return eng.compare_brief(req.account, contact=req.contact, topic=req.topic)

    @app.post("/api/followup/compare")
    def compare_followup(req: FollowupRequest) -> dict[str, Any]:
        return eng.compare_followup(req.account, contact=req.contact, call_summary=req.call_summary)

    @app.post("/api/interact/ingest")
    def ingest(req: IngestRequest) -> dict[str, Any]:
        return eng.ingest_interaction(
            account=req.account,
            contact=req.contact,
            channel=req.channel,
            summary=req.summary,
            lesson=req.lesson,
            outcome=req.outcome,
        )

    @app.post("/api/transcript/extract")
    def extract_transcript(req: TranscriptRequest) -> dict[str, Any]:
        return eng.ingest_transcript(
            account=req.account,
            contact=req.contact,
            channel=req.channel,
            transcript=req.transcript,
            filename=req.filename,
        )

    @app.post("/api/workflow/recover")
    def recover_workflow(req: RecoverRequest) -> dict[str, Any]:
        return eng.recover_workflow(
            account=req.account,
            workflow_task=req.workflow_task,
            failure_reason=req.failure_reason,
        )

    @app.get("/api/accounts/{account_id}/export")
    def export_account_markdown(account_id: str) -> PlainTextResponse:
        md = eng.export_markdown(account_id)
        return PlainTextResponse(
            md,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{account_id}-brief.md"'},
        )

    @app.post("/api/outcome")
    def outcome(req: OutcomeRequest) -> dict[str, Any]:
        return eng.record_outcome(
            account=req.account,
            action_type=req.action_type,
            result=req.result,
            lesson=req.lesson,
        )

    @app.post("/api/ask")
    def ask(req: AskRequest) -> dict[str, Any]:
        return eng.ask(question=req.question, account=req.account)

    @app.post("/api/recall")
    def recall(req: RecallRequest) -> dict[str, Any]:
        if req.bank_id not in (CLIENTS_BANK, PLAYBOOKS_BANK):
            raise HTTPException(status_code=400, detail="Invalid bank_id")
        return eng.memory.recall(query=req.query, bank_id=req.bank_id, limit=8)

    @app.post("/api/reflect")
    def reflect(req: ReflectRequest) -> dict[str, Any]:
        if req.bank_id not in (CLIENTS_BANK, PLAYBOOKS_BANK):
            raise HTTPException(status_code=400, detail="Invalid bank_id")
        return eng.memory.reflect(query=req.query, bank_id=req.bank_id)

    @app.post("/api/seed")
    def seed(req: SeedRequest) -> dict[str, Any]:
        return eng.seed_demo(reset=req.reset)

    @app.post("/api/sync-cloud")
    def sync_cloud() -> dict[str, Any]:
        return eng.memory.sync_local_to_cloud()

    @app.post("/api/credentials")
    def credentials(req: CredentialsRequest) -> JSONResponse:
        if req.hindsight_api_key is not None or req.hindsight_base_url is not None:
            save_credentials(req.hindsight_api_key or "", base_url=req.hindsight_base_url)
        if req.gemini_key is not None or req.groq_key is not None:
            save_llm_keys(gemini_key=req.gemini_key, groq_key=req.groq_key)
        if req.ollama_model is not None:
            save_ollama_model(req.ollama_model)
        return JSONResponse(
            {
                "ok": True,
                "hindsight": eng.memory.status(),
                "llm": llm_status(),
            }
        )

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("LAIKA_PORT") or os.environ.get("PLUTO_BRIEF_PORT") or "8765")
    print(f"Laika running at http://127.0.0.1:{port}")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
