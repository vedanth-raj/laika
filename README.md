# Laika — AI Deal Memory & Failure-Prevention Agent

> **An AI meeting, deal, and workflow operator built on Pluto + [Hindsight](https://github.com/vectorize-io/hindsight) that remembers past objections, extracts commitments from raw transcripts, and stops repeat mistakes before you hit send or run a task.**

---

## The Problem

Stateless AI assistants start every conversation from zero. They forget:
- **Why** a previous pitch stalled (e.g., sending an annual pricing PDF to a CFO before sharing SOC2 compliance docs).
- **What** was promised on the last call (overdue technical deliverables or billing terms).
- **Which** outreach style or desktop step failed previously.

## The Solution

**Laika** splits persistent agent memory into **two isolated Hindsight banks** (`laika-clients` + `laika-playbooks`) and turns passive recall into **active failure prevention**:

| Bank | What It Stores | Memory Type |
|---|---|---|
| **`laika-clients`** | Accounts, stakeholders, pricing objections, channel preferences, open commitments | `world` |
| **`laika-playbooks`** | Operational scar tissue — failed pitches, winning playbooks, and stopped desktop workflows | `experience` |

---

## Where AI Runs & How It Stops Failures

| Layer | Engine | How It Prevents or Corrects Failures |
|---|---|---|
| **1. Dual-Bank Memory** | **Hindsight** (`retain`, `recall`, `reflect`) | Separates client context (`laika-clients`) from failure lessons (`laika-playbooks`). Runs `reflect()` before every meeting to surface a warning against repeating past stalls. |
| **2. Pre-Send Failure Guard** | **Gemini 2.5 Flash / Groq / Ollama** + playbook recall (`guard_followup`) | Audits outgoing follow-up drafts (`0–100` risk score) against past buyer stalls, missed open promises, rejected terms, and wrong recipient aliases, then rewrites unsafe drafts with **Auto-fix with AI**. |
| **3. Transcript Extractor** | **Gemini 2.5 Flash / Groq / Ollama** (`ingest_transcript`) | Converts raw call notes or imported `.vtt`, `.srt`, `.txt`, `.md`, `.json`, and `.eml` files into structured **objections**, **commitments**, and **win/loss lessons** automatically. |
| **4. Workflow & Desktop Guard** | **Pluto Core** (`agent.py` + `recover_workflow`) | Recalls `laika-playbooks` lessons before planning browser/desktop steps, retains failed runs automatically, and builds a step-by-step **AI-corrected execution plan** in the **Failure guard and recovery** tab. |

> **Honest Modes:** Without cloud keys, Laika transparently displays *"Local Hindsight store"* and *"Offline fallback"* (using local JSON storage + stem/recency recall and deterministic rules) — or lets you select an installed **local Ollama model** in Settings for offline LLM inference. Connect a **Hindsight Cloud API key** + **Gemini/Groq key** in **Settings and AI engines** and click **Sync to cloud** to run fully on Hindsight Cloud.

---

## Architecture

```text
   Call Notes / .vtt Transcripts / Voice / Failed Desktop Steps
                                │
                                ▼
               ┌─────────────────────────────────┐
               │   Local Privacy Scrubber        │  Redacts passwords, PINs, OTPs,
               │   hindsight_memory.scrub_private│  API keys, cards, IFSC, PAN, UPI
               └────────────────┬────────────────┘
                                │
                                ▼
               ┌─────────────────────────────────┐
               │   HindsightMemory (Dual-Bank)   │  hindsight-client SDK +
               │   retain() · recall() · reflect()│  DPAPI vault + local fallback
               └───────┬────────────────┬────────┘
                       │                │
            ┌──────────▼───┐        ┌───▼─────────────┐
            │ laika-clients│        │ laika-playbooks │
            └──────────┬───┘        └───┬─────────────┘
                       └────────┬───────┘
                                ▼
       ┌────────────────────────────────────────────────┐
       │   LaikaEngine (brief_engine.py) & Pluto Core   │
       │   • Pre-call briefs & Compare without memory   │
       │   • Pre-Send Failure Guard + Auto-fix with AI  │
       │   • Raw Transcript Extractor (.vtt/.srt/.txt)  │
       │   • Self-Correcting Workflow Recovery          │
       │   • assistant.py / agent.py / control.py hooks │
       └────────────────────────┬───────────────────────┘
                                ▼
       ┌────────────────────────────────────────────────┐
       │   Laika Web App (laika_server.py) + CLI (laika.py)
       │   http://127.0.0.1:8765                        │
       └────────────────────────────────────────────────┘
```

---

## Quick Start (For Teammates & Evaluators)

### 1. Clone & Install
```bash
git clone https://github.com/vedanth-raj/laika.git
cd laika
pip install -r requirements.txt
```

### 2. Optional: Add Hindsight & LLM Keys
You can set keys via environment variables **or** inside **Settings and AI engines** in the web UI (stored locally with Windows DPAPI encryption via `vault.py`):

**PowerShell (Windows):**
```powershell
$env:HINDSIGHT_API_KEY = "your-hindsight-api-key"      # optional
$env:HINDSIGHT_BASE_URL = "https://api.hindsight.vectorize.io"
$env:GEMINI_API_KEY = "your-gemini-key"               # or GROQ_API_KEY
```

**macOS / Linux:**
```bash
export HINDSIGHT_API_KEY="your-hindsight-api-key"
export HINDSIGHT_BASE_URL="https://api.hindsight.vectorize.io"
export GEMINI_API_KEY="your-gemini-key"               # or GROQ_API_KEY
```

### 3. Launch the Web App
```bash
python laika_server.py
# Or on Windows, double-click: start_laika.bat
```
Open **`http://127.0.0.1:8765`**.

---

## 60-Second Guided Walkthrough

1. **Overview tab (`Before` vs. `After`):** Select **Meridian Logistics** in the left sidebar. See the readiness pill (`2 item(s) to watch`), Hindsight reflection, past failure warnings, and open EDI commitment. Toggle **Compare without memory** to compare a stateless baseline against Laika side by side.
2. **Pre-Send Failure Guard:** Scroll to **Follow-up email** and click **Test risky draft** (it simulates attaching an annual pricing PDF before SOC2). Watch the Failure Guard block the draft (`90/100 risk`) and cite the 11-day CFO stall, then click **Auto-fix with AI** to repair it.
3. **Notes and transcripts:** Paste any messy note or click **Import file** (`.vtt`, `.srt`, `.txt`, `.md`, `.json`, `.eml`). Include a dummy secret like `pin=4321` or `priya@okhdfcbank` to watch the local privacy filter redact it before saving.
4. **Failure guard and recovery tab:** Pick a failure scenario (or type your own failed step), click **Diagnose and generate safe plan**, and watch Laika save the scar tissue to `laika-playbooks`, block unsafe steps, and generate a corrected plan.
5. **Ask Laika & Global Search (`Ctrl+K`):** Query a single account in **Ask Laika**, or press `Ctrl+K` / click **Ask across accounts** to search across your entire workspace.
6. **Export & Settings:** Click **Export brief** to download a Markdown dossier (`<account>-brief.md`), or open **Settings and AI engines** to switch Light/Dark mode, connect keys, enable a local Ollama model, sync local memories to Hindsight Cloud, or inspect the live trace console.

---

## CLI Usage (`laika.py`)

```bash
python laika.py status
python laika.py brief meridian-logistics --markdown
python laika.py guard meridian-logistics --subject "Pricing" --body "Attached standard annual pricing PDF." --fix
python laika.py ingest meridian-logistics --file call_notes.vtt
python laika.py recover meridian-logistics --task "Send renewal email" --failure "CFO stalled on annual PDF"
python laika.py ask "Who stalled on pricing?"
```

---

## REST API Reference (`laika_server.py`)

| Method & Endpoint | Purpose |
|---|---|
| `GET /api/status` | Hindsight bank counts, LLM/Ollama status, and account list |
| `GET /api/accounts` · `POST /api/accounts` · `DELETE /api/accounts/{id}` | List, create, and delete accounts |
| `GET /api/accounts/{id}/notes` · `GET /api/accounts/{id}/export` | Fetch account timeline or export Markdown dossier |
| `POST /api/brief/compare` · `POST /api/brief/single` | Generate stateless vs. Hindsight pre-call briefs |
| `POST /api/followup/compare` · `POST /api/followup/guard` | Draft follow-up emails and run Pre-Send Failure Guard (`auto_fix`) |
| `POST /api/interact/ingest` · `POST /api/transcript/extract` | Retain structured notes or parse raw `.vtt`/`.txt` transcripts |
| `POST /api/workflow/recover` · `POST /api/outcome` | Record failures and generate self-corrected workflow plans |
| `POST /api/ask` · `POST /api/recall` · `POST /api/reflect` | Query dual-bank memory directly |
| `GET /api/trace` · `POST /api/sync-cloud` · `POST /api/credentials` | Inspect operation trace, sync local store to cloud, and save DPAPI keys |

---

## Repository Map

### Laika Product & Hindsight Core
| File | Purpose |
|---|---|
| `laika_server.py` | FastAPI backend serving the Laika web workspace and REST API (also wrapped by `pluto_brief_server.py`) |
| `laika.py` | Standalone CLI (`serve`, `status`, `brief`, `guard`, `ingest`, `recover`, `ask`) |
| `brief_ui/index.html` | Two-pane Cobalt/Astryx web UI (`Overview`, `Notes and transcripts`, `Failure guard and recovery`, `Ask Laika`, `Ctrl+K`, Settings drawer) |
| `hindsight_memory.py` | Dual-bank Hindsight wrapper (`laika-clients`, `laika-playbooks`), `scrub_private()`, local fallback, trace log, and cloud sync |
| `brief_engine.py` | Pre-call brief synthesis, Pre-Send Failure Guard, transcript extractor, workflow recovery, Markdown export, Gemini/Groq/Ollama routing |
| `demo_data.py` | 100% synthetic B2B demo accounts (**Meridian Logistics**, **Kestrel FinTech**, **Apex Diagnostics**) |
| `DESIGN.md` | UI design system notes combining Hallmark, Unslop, Hairline, and Astryx patterns |
| `start_laika.bat` | One-click Windows launcher |
| `tests/test_hindsight_brief.py` | Unit + integration test suite |

### Pluto Desktop & Voice Core (Integrated with Laika Memory)
| File | Purpose |
|---|---|
| `assistant.py` | Voice assistant brain — `remember_fact()` retains facts to `laika-clients`; `recall_note()` queries both Hindsight banks alongside local chat history |
| `agent.py` | Desktop/browser automation loop — `_run()` recalls `laika-playbooks` lessons before planning and retains stopped/failed workflows as scar tissue |
| `control.py` | Local desktop control server exposing `/api/hindsight` status & live trace |
| `vault.py` · `paths.py` | Windows DPAPI secret storage and writable app/data path resolution |
| `voice.py` · `desktop.py` · `deskagent.py` · `eyes.py` · `hands.py` | Existing Pluto speech, UI automation, vision, and desktop execution modules |

---

## Security & Privacy

- `hindsight_memory.scrub_private()` locally redacts passwords, PINs, OTPs, API keys, card numbers, IFSC, PAN, Aadhaar, UPI handles, and long numeric IDs **before** retention.
- Credentials are encrypted on disk using Windows DPAPI (`vault.py`), ignored from git via `.gitignore`, and never returned to the client UI.
- All bundled account records (**Meridian Logistics**, **Kestrel FinTech**, **Apex Diagnostics**) are 100% synthetic.

---

## Running Tests

```bash
python -m pytest tests/test_hindsight_brief.py -v --cov=hindsight_memory --cov=brief_engine --cov=demo_data --cov=laika_server --cov-report=term-missing
```
