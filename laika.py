"""Laika CLI — terminal interface & launcher for Laika AI Deal & Meeting Memory.

Examples:
    python laika.py serve
    python laika.py status
    python laika.py brief meridian-logistics
    python laika.py guard meridian-logistics --subject "Pricing" --body "Attached standard annual pricing PDF." --fix
    python laika.py ingest meridian-logistics --file call_notes.vtt
    python laika.py recover meridian-logistics --task "Send renewal email" --failure "CFO stalled on annual PDF"
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from brief_engine import LaikaEngine, llm_status
from hindsight_memory import get_memory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="laika", description="Laika — AI Deal Memory & Failure-Prevention Operator")
    sub = parser.add_subparsers(dest="cmd", required=True)

    s_serve = sub.add_parser("serve", help="Start the Laika web workspace")
    s_serve.add_argument("--port", type=int, default=int(os.environ.get("LAIKA_PORT", "8765")))

    sub.add_parser("status", help="Show Hindsight banks, active AI engine, and accounts")

    s_brief = sub.add_parser("brief", help="Generate a memory-backed pre-call brief")
    s_brief.add_argument("account", help="Account id or name (e.g., meridian-logistics)")
    s_brief.add_argument("--markdown", action="store_true", help="Output formatted Markdown brief")

    s_guard = sub.add_parser("guard", help="Run Pre-Send Failure Guard on an email draft")
    s_guard.add_argument("account", help="Account id or name")
    s_guard.add_argument("--subject", default="", help="Email subject")
    s_guard.add_argument("--body", required=True, help="Email body")
    s_guard.add_argument("--fix", action="store_true", help="Auto-fix draft if risks are detected")

    s_ingest = sub.add_parser("ingest", help="Extract & retain transcript/notes with privacy scrubbing")
    s_ingest.add_argument("account", help="Account id or name")
    s_ingest.add_argument("--contact", default="", help="Contact name")
    s_ingest.add_argument("--channel", default="call", help="Channel (call/email/slack)")
    s_ingest.add_argument("--text", default="", help="Raw transcript or notes text")
    s_ingest.add_argument("--file", default="", help="Path to .txt/.md/.vtt/.srt/.json transcript file")

    s_rec = sub.add_parser("recover", help="Diagnose a workflow failure and generate a self-corrected plan")
    s_rec.add_argument("account", help="Account id or name")
    s_rec.add_argument("--task", required=True, help="Workflow or agent task")
    s_rec.add_argument("--failure", default="", help="Failure description to record in laika-playbooks")

    s_ask = sub.add_parser("ask", help="Ask Laika a grounded question")
    s_ask.add_argument("question", help="Question")
    s_ask.add_argument("--account", default="", help="Optional account id filter")

    args = parser.parse_args(argv)
    if args.cmd == "serve":
        import uvicorn
        from laika_server import app

        print(f"Laika running at http://127.0.0.1:{args.port}")
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
        return 0

    eng = LaikaEngine(get_memory())
    eng.ensure_seeded()

    if args.cmd == "status":
        print(json.dumps({"hindsight": eng.memory.status(), "llm": llm_status(), "accounts": eng.accounts()}, indent=2))
    elif args.cmd == "brief":
        if args.markdown:
            print(eng.export_markdown(args.account))
        else:
            print(json.dumps(eng.prepare_brief(args.account, use_memory=True), indent=2))
    elif args.cmd == "guard":
        res = eng.guard_followup(args.account, subject=args.subject, body=args.body, auto_fix=args.fix)
        print(json.dumps(res, indent=2))
        return 2 if res["status"] == "blocked" and not args.fix else 0
    elif args.cmd == "ingest":
        raw = args.text
        if args.file:
            with open(args.file, encoding="utf-8") as f:
                raw = f.read()
        if not raw.strip():
            print("Provide --text or --file", file=sys.stderr)
            return 1
        print(json.dumps(eng.ingest_transcript(args.account, args.contact, args.channel, raw, filename=args.file), indent=2))
    elif args.cmd == "recover":
        print(json.dumps(eng.recover_workflow(args.account, args.task, args.failure), indent=2))
    elif args.cmd == "ask":
        print(json.dumps(eng.ask(args.question, account=args.account), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
