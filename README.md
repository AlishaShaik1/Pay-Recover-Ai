<div align="center">

<h1><img src="https://img.shields.io/badge/PayRecover_AI-103A30?style=for-the-badge&logoColor=BDE8D0" alt="PayRecover AI" height="36" /></h1>

<h3><strong>Multi-Agent Accounts Receivable &amp; Payment Recovery Platform for MSMEs</strong></h3>

<p>
  Import verified invoices · Automate buyer approvals &amp; collections · Reconcile payments · Resolve disputes<br/>
  <strong>One shared ledger powering both the Supplier Workbench and the Buyer Portal.</strong>
</p>

<p>
  <a href="#-quick-start"><img src="https://img.shields.io/badge/Python-3.11+-103A30?style=for-the-badge&logo=python&logoColor=A9D6C0" alt="Python 3.11+" /></a>
  <a href="#-tech-stack"><img src="https://img.shields.io/badge/FastAPI-0.115+-17634C?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI" /></a>
  <a href="#-tech-stack"><img src="https://img.shields.io/badge/React-19-1E5AA3?style=for-the-badge&logo=react&logoColor=white" alt="React 19" /></a>
  <a href="#-tech-stack"><img src="https://img.shields.io/badge/TypeScript-5.8-2563EB?style=for-the-badge&logo=typescript&logoColor=white" alt="TypeScript" /></a>
  <a href="#-multi-agent-architecture"><img src="https://img.shields.io/badge/LangGraph-Agents-5C3FB5?style=for-the-badge" alt="LangGraph" /></a>
  <a href="#-tech-stack"><img src="https://img.shields.io/badge/SQLAlchemy-2.0-9A5B12?style=for-the-badge&logo=sqlalchemy&logoColor=white" alt="SQLAlchemy 2" /></a>
</p>

<p>
  <img src="https://img.shields.io/badge/Version-0.1.0-0D9488?style=flat-square" alt="Version 0.1.0" />
  <img src="https://img.shields.io/badge/Vite-7.0-646CFF?style=flat-square&logo=vite&logoColor=white" alt="Vite 7" />
  <img src="https://img.shields.io/badge/Alembic_Migrations-22-4B5563?style=flat-square" alt="22 Alembic Migrations" />
  <img src="https://img.shields.io/badge/Test_Suites-14-15803D?style=flat-square&logo=pytest&logoColor=white" alt="14 Test Suites" />
  <img src="https://img.shields.io/badge/PostgreSQL_%7C_SQLite-RLS_Ready-336791?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL and SQLite" />
  <img src="https://img.shields.io/badge/Celery_%2B_Redis-Async_Workers-DC2626?style=flat-square&logo=redis&logoColor=white" alt="Celery and Redis" />
  <img src="https://img.shields.io/badge/Groq-Multi--Key_Rotation-F55036?style=flat-square" alt="Groq Multi-Key Rotation" />
</p>

<p>
  <a href="#-highlights"><strong>Highlights</strong></a> ·
  <a href="#-how-it-works"><strong>How It Works</strong></a> ·
  <a href="#-features"><strong>Features</strong></a> ·
  <a href="#-multi-agent-architecture"><strong>Architecture</strong></a> ·
  <a href="#-tech-stack"><strong>Tech Stack</strong></a> ·
  <a href="#-quick-start"><strong>Quick Start</strong></a> ·
  <a href="#-environment-configuration"><strong>Env Setup</strong></a> ·
  <a href="#-security--git-safety"><strong>Security</strong></a>
</p>

</div>

---

## ✨ Highlights

> [!TIP]
> **Built for trust, auditability, and human control.** AI outputs are treated strictly as *suggestions backed by source evidence*. Every money movement, status transition, tenant check, and eligible action is enforced deterministically on the FastAPI backend using minor-unit integer accounting.

| Pillar | What PayRecover AI Delivers |
| :--- | :--- |
| ![Emerald](https://img.shields.io/badge/Dual_Portal_Sync-17634C?style=flat-square) | **Supplier Workbench** and **Buyer Portal** read and write from one shared ledger with live polling notifications and instant status updates. |
| ![Blue](https://img.shields.io/badge/Evidence--First_AI-1E5AA3?style=flat-square) | PDF/image OCR + optional **Groq multi-key rotation** (`GROQ_API_KEY1`–`10`) extracts fields with quotes, flags PO mismatches, and pauses for review. |
| ![Violet](https://img.shields.io/badge/12_Typed_Agents-5C3FB5?style=flat-square) | **LangGraph-orchestrated workflows** cover intake, AP approvals, collections dunning, voice follow-ups, reconciliation, compliance research, and disputes. |
| ![Amber](https://img.shields.io/badge/Smart_Collections-9A5B12?style=flat-square) | Pre-due reminders, promise-to-pay tracking (**Completed / Failed** outcomes), receipt matching, extension approvals, and quiet suppression rules. |
| ![Rose](https://img.shields.io/badge/Dispute_Recovery-B23C47?style=flat-square) | Structured buyer/supplier complaint centre, evidence requests, curated legal source citations, human-approved proposals, and PDF/JSON/ZIP exports. |

---

## 🔄 How It Works

Every invoice travels through a deterministic, audited lifecycle from onboarding to settlement or dispute resolution:

```mermaid
flowchart LR
    A["1. Invite Buyer\n(One-Time Portal Link)"] --> B["2. Capture Invoice\n(PDF / Image / CSV / Manual)"]
    B --> C["3. Verify & Approve\n(Agent Centre Proposal)"]
    C --> D["4. Buyer Reviews\n(Accept / Reject in Portal)"]
    D -->|Accepted| E["5. Collect & Track\n(Reminders / Promises / UPI)"]
    D -->|Rejected| G["7. Dispute Centre\n(Evidence & Recovery Report)"]
    E --> F["6. Reconcile Payment\n(Receipt Match + Allocation)"]
    F -->|Shortfall / Issue| G
    F -->|Paid| H["Ledger Closed\n(Receipt & Acknowledgement)"]

    classDef dark fill:#103A30,stroke:#17634C,color:#FFFFFF
    classDef mint fill:#E4F4EB,stroke:#17634C,color:#0E2E22
    classDef blue fill:#EAF2FF,stroke:#1E5AA3,color:#123866
    classDef violet fill:#F2EDFF,stroke:#5C3FB5,color:#331F73
    classDef amber fill:#FFF4E3,stroke:#9A5B12,color:#5F3708
    classDef rose fill:#FBE5E9,stroke:#B23C47,color:#6E1E26

    class A,H dark
    class B blue
    class C violet
    class D,E mint
    class F amber
    class G rose
```

1. **Create a buyer.** An owner/admin creates a one-time invitation under **Buyers → Portal access**. The buyer activates their own isolated account.
2. **Capture the invoice.** Enter manually, upload a PDF/JPEG/PNG/WebP, or preview a CSV import. Local OCR/text extraction (and optional Groq analysis with explicit consent) returns suggested fields with source evidence and PO checks.
3. **Review and submit.** Saving a verified invoice can queue an AP workflow proposal. Inspect the source PDF, checks, and versioned trace in **Agent Centre**, then approve delivery to the Buyer Portal.
4. **Track & remind.** Unpaid shared invoices receive pre-due reminders inside the five-day window before due date and post-due payment requests afterward. Open disputes, pending reconciliations, and active promises automatically pause reminders.
5. **Buyer responds.** From the Buyer Portal, the buyer reviews invoices, submits promises to pay, shares UPI payment receipts, uploads evidence, requests extensions, or chats with the invoice assistant.
6. **Reconcile payments.** Buyer receipts are stored as evidence and automatically matched when a single eligible bank transaction matches. Staff can also manually allocate or execute audited reversals with a mandatory reason.
7. **Resolve disputes.** Both portals share a real complaint & dispute workflow with evidence requests, structured investigations, curated legal provisions, approval-gated actions, and exportable **PDF / JSON / ZIP** recovery packages.

---

## 🎯 Features

### ![Supplier Workbench](https://img.shields.io/badge/🏢_Supplier_Workbench-103A30?style=for-the-badge)

| Section | Capabilities |
| :--- | :--- |
| **Overview** | Real-time KPI summary (**Total amount**, **Collected to date**, **Outstanding**, **Due & overdue**), ageing breakdown, per-buyer balances, worker check, and due/overdue alert dialog. |
| **Buyers** | Buyer directory, contact & credit-term details, one-time Buyer Portal invites, multi-bill ledger with **Paid / Outstanding** totals, payment history, and direct links into invoice details. |
| **Invoices** | Drag-and-drop PDF/image intake queue, OCR + optional Groq extraction with evidence quotes, PO comparison, currency conversion rates, multi-open expandable invoice drawers, and inline workflow triggers. |
| **Payments** | Bank statement import, suggested match scoring, partial & full allocations, expandable detail sub-cards, and audited reversals requiring a documented reason. |
| **Collections** | Unified tab suite: **Payment requests** (with live **Promise Completed / Failed / Due today** outcomes), **Drafts & reminders**, **Promises to pay**, **Cases**, **Message analysis**, **Delivery history**, and **Reminder policy**. |
| **Messages** | Threaded inbox & sent view synchronized with the Buyer Portal, quick predefined replies, invoice context, and automatic payment-receipt acknowledgement messages. |
| **Agent Centre** | Multi-agent trace viewer, versioned proposal inspection, human approval gate, delivery channel metadata, submission receipts, and buyer acceptance timestamps. |
| **Voice Centre** | Shared buyer follow-up transcripts and callback requests, plus isolated connector history for optional Sarvam outbound telephony. |
| **Dispute Centre** | Full complaint management with searchable buyer/invoice picker, category-based auto-drafts, evidence requests, investigation runs, legal source lookup, approval queue, and exportable recovery packages. |
| **Company Settings** | Workspace details, contact configuration, calendar settings, and supplier receiving **UPI ID** used in buyer payment cards. |

### ![Buyer Portal](https://img.shields.io/badge/🧾_Buyer_Portal-17634C?style=for-the-badge)

| Section | Capabilities |
| :--- | :--- |
| **Overview** | Clean balance dashboard, live activity summary, and real-time **Supplier Update** / **New Invoice** alert pop-ups with direct section redirects. |
| **Invoices** | Pending approval cards (**Accept / Reject** with reason), submitted invoice ledger with due-date highlights, progress bars, downloadable PDFs, and copyable receipt IDs. |
| **Payment Requests** | Open request tracker, promise-to-pay confirmation, receiving **UPI payment card** with one-click Copy ID, and segmented payment-receipt/evidence uploader. |
| **Messages** | Two-way invoice-linked chat thread synced directly with the supplier Workbench, plus quick reply templates and receipt confirmations. |
| **Disputes** | Buyer-side complaint & dispute centre with category selection, auto-drafted starter messages, status tracking, and private separation from internal staff notes. |
| **Documents** | Dedicated workspace for viewing and fulfilling supplier evidence requests linked to open disputes. |
| **Invoice Assistant & Voice** | Grounded Q&A assistant powered by verified invoice facts, optional Groq browser speech-to-text (explicit opt-in & consent), and editable phone contact settings. |

---

## 🧠 Multi-Agent Architecture

```mermaid
flowchart TB
    subgraph Clients["Client Portals (React 19 + TypeScript + Vite)"]
        WB["Supplier Workbench\n(Overview · Invoices · Collections · Agent/Dispute Centres)"]
        BP["Buyer Portal\n(Invoices · Payments · Messages · Disputes · Assistant)"]
    end

    subgraph API["FastAPI Backend (/api/v1)"]
        AUTH["Auth & Tenant Isolation\n(Argon2 · JWT Cookies · RBAC)"]
        DOM["Modular Domain Services\n(Receivables · AP · Collections · Recovery · Voice)"]
        OUTBOX["Transactional Outbox\n(Atomic Business Write + Job Event)"]
    end

    subgraph Async["Execution & Orchestration"]
        LG["LangGraph Router\n(Checkpointed Approvals & Typed State)"]
        WRK["Inline Worker (SQLite Dev)\nor Celery + Redis Beat (Pilot)"]
    end

    subgraph Data["Persistence & Storage"]
        DB[("SQLite (Local)\nPostgreSQL + RLS (Pilot)")]
        STORE["Private File Store\nor S3 / MinIO"]
        LEGAL["Curated Legal Archive\n(PDF Snapshots + Search Index)"]
    end

    subgraph Ext["Optional External Providers (Server-Side Only)"]
        GROQ["Groq API\n(Multi-Key 429 Rotation + Speech)"]
        LAB["Controlled AP Lab /\nOptional Sarvam Telephony"]
    end

    WB --> AUTH
    BP --> AUTH
    AUTH --> DOM
    DOM --> OUTBOX
    DOM --> DB
    DOM --> STORE
    DOM --> LEGAL
    OUTBOX --> WRK
    WRK --> LG
    LG --> DOM
    WRK --> DB
    WRK --> STORE
    DOM -.-> GROQ
    WRK -.-> GROQ
    WRK -.-> LAB

    classDef client fill:#EAF2FF,stroke:#1E5AA3,color:#123866
    classDef api fill:#E4F4EB,stroke:#17634C,color:#0E2E22
    classDef async fill:#F2EDFF,stroke:#5C3FB5,color:#331F73
    classDef data fill:#FFF4E3,stroke:#9A5B12,color:#5F3708
    classDef ext fill:#FBE5E9,stroke:#B23C47,color:#6E1E26

    class WB,BP client
    class AUTH,DOM,OUTBOX api
    class LG,WRK async
    class DB,STORE,LEGAL data
    class GROQ,LAB ext
```

> [!NOTE]
> Every business write and its outbox event commit in a single transaction. Workers verify current balances, holds, and versioned approvals before acting — so retries after transient failures remain safe and idempotent.

<details>
<summary><strong>🤖 View all 12 Agent Responsibilities (A01 – A12)</strong></summary>

<br/>

| ID | Agent | Responsibility |
| :--- | :--- | :--- |
| **A01** | Coordinator | Routes typed invoice and recovery workflow steps and checkpoints human review decisions. |
| **A02** | Invoice Evidence | Extracts invoice/PO text via OCR & optional Groq, returning structured suggestions with source quotes. |
| **A03** | AP Submission | Sends the approved versioned invoice snapshot through the configured connector. |
| **A04** | AP Tracking | Records submission receipts, buyer decisions, and routes rejected bills straight into disputes. |
| **A05** | Payment Monitoring | Evaluates due dates, overdue ageing, and balances using the supplier workspace calendar. |
| **A06** | Message Intelligence | Classifies buyer intents, drafts safe replies, and routes promises, copies, disputes, and payment claims. |
| **A07** | Dunning | Schedules eligible reminders while enforcing contact caps, quiet rules, and active holds. |
| **A08** | Voice Assistant | Answers buyer questions from authorized invoice facts and saves follow-up summaries for staff. |
| **A09** | Reconciliation | Matches buyer receipts and transaction references to bank records, flagging ambiguous hits. |
| **A10** | Dispute Investigation | Organizes evidence, PO/delivery discrepancies, and missing documentation for review. |
| **A11** | Compliance Research | Searches the curated legal source library and cites provisions for human validation. |
| **A12** | Resolution | Drafts corrective proposals and compiles exportable recovery evidence packages for approval. |

</details>

---

## 🛠 Tech Stack

| Layer | Technologies |
| :--- | :--- |
| ![Frontend](https://img.shields.io/badge/Frontend-1E5AA3?style=flat-square) | **React 19** · **TypeScript 5.8** · **Vite 7** · **Lucide Icons** · **openapi-typescript** (generated API types) · Custom responsive CSS design system |
| ![Backend](https://img.shields.io/badge/Backend-17634C?style=flat-square) | **Python 3.11+** · **FastAPI 0.115+** · **Uvicorn** · **SQLAlchemy 2** · **Alembic** (22 migrations) · **python-dotenv** · **uv** |
| ![AI & OCR](https://img.shields.io/badge/AI_%26_OCR-5C3FB5?style=flat-square) | **LangGraph** (+ Postgres checkpointer) · **PyMuPDF** · **Pillow** · **Windows WinRT OCR** (`win32`) · **Optional Groq API** (multi-key rotation & speech) |
| ![Data & Queue](https://img.shields.io/badge/Data_%26_Queue-9A5B12?style=flat-square) | **SQLite** (local dev) · **PostgreSQL + Row-Level Security** (pilot) · **Celery 5 + Redis** (worker & Beat) · **Private disk store / MinIO (S3)** |
| ![Security](https://img.shields.io/badge/Security-B23C47?style=flat-square) | **Argon2** (`pwdlib`) · **PyJWT** · Workspace & buyer tenant isolation · Request IDs & `Cache-Control: no-store` on `/api/v1/` |
| ![Testing](https://img.shields.io/badge/Testing_%26_QA-4B5563?style=flat-square) | **pytest** (14 backend test modules) · **httpx** · **Playwright** browser verification · **Ruff** · **Pyrefly** · **Caddy & systemd** pilot templates |

---

## 📁 Project Structure

```text
PayRecover AI/
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI entrypoint, middleware, health/readiness, router wiring
│   │   ├── db.py                    # SQLAlchemy engine & tenant-scoped session helpers
│   │   ├── workers.py               # Inline SQLite worker & Celery/Beat task runner
│   │   ├── ap_lab.py                # Optional controlled AP connector lab server
│   │   └── modules/                 # Domain modules (identity, receivables, automation,
│   │       ├── legal_archive/       #   ap, buyer_portal, collections, voice, recovery,
│   │       └── ...                  #   portal_notifications, receipt_matching, etc.)
│   ├── alembic/                     # 22 database schema migrations
│   ├── deploy/                      # Caddyfile & systemd service templates for pilot hosting
│   ├── tests/                       # 14 pytest suites covering isolation, workflows & recovery
│   ├── tools/                       # Synthetic data generator & Playwright UI verification scripts
│   ├── openapi.json                 # OpenAPI schema snapshot powering frontend TypeScript types
│   └── pyproject.toml               # Python dependencies, pytest, Ruff, and Pyrefly config
├── frontend/
│   ├── src/                         # Supplier Workbench, Buyer Portal, API client & CSS modules
│   ├── package.json                 # React 19, Vite 7, TypeScript 5.8 scripts
│   └── vite.config.ts               # Dev server & API proxy configuration
├── .env.example                     # Safe, shareable environment template (no secrets)
├── .gitignore                       # Blocks .env, API keys, DBs, private docs, caches & builds
├── run.cmd                          # One-command Windows launcher (setup / migrate / all)
└── README.md
```

---

## 🚀 Quick Start

### Prerequisites
- **Python 3.11+** and **[uv](https://docs.astral.sh/uv/)**
- **Node.js** with **npm**
- **Google Chrome** *(optional — only needed for Playwright browser verification scripts)*

### Option A — One-command Windows launcher *(recommended)*

From the project root:

```powershell
Copy-Item .env.example .env      # 1. Create your local config (add optional Groq keys inside)
.\run.cmd setup                  # 2. Install backend (uv sync --locked) & frontend (npm ci)
.\run.cmd migrate                # 3. Apply all Alembic database migrations
.\run.cmd                        # 4. Launch API (:8000), worker & frontend (:5173)
```

> [!NOTE]
> Open **http://localhost:5173/** to create your supplier workspace. To test the **Buyer Portal**, invite a buyer via **Buyers → Portal access** and open the invite link in a separate browser profile or incognito window. Use **Ctrl+C** in each terminal window to stop services.

Individual launcher commands: `.\run.cmd api` · `.\run.cmd worker` · `.\run.cmd frontend`

### Option B — Manual terminals *(PowerShell)*

```powershell
# Terminal 1 — FastAPI backend
Set-Location backend
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app

# Terminal 2 — Background inline worker
Set-Location backend
uv run python -m app.workers --inline

# Terminal 3 — React frontend
Set-Location frontend
npm.cmd run dev
```

---

## ⚙ Environment Configuration

Copy [`.env.example`](.env.example) to `.env` in the repository root. Every setting defaults gracefully for local SQLite development — AI and telephony integrations are completely optional.

| Variable | Default / Required | Purpose |
| :--- | :--- | :--- |
| `FRONTEND_ORIGIN` | `http://localhost:5173` | Allowed origin for CORS and auth cookies. |
| `DATABASE_URL` | `sqlite:///./payrecover.db` | Local SQLite DB or private PostgreSQL connection URL. |
| `JWT_SECRET` | Optional locally *(32+ chars in prod)* | Private signing secret for auth tokens. |
| `APP_ENV` | Unset (`development`) | Set to `production` to enforce secure cookies & strong `JWT_SECRET`. |
| `CELERY_BROKER_URL` | Optional (`redis://localhost:6379/0`) | Redis broker for Celery workers & scheduled Beat jobs. |
| `GROQ_API_KEY1` … `GROQ_API_KEY10` | Optional | Multi-key Groq pool with **automatic rotation on HTTP 429 rate limits**. |
| `GROQ_API_KEY` | Optional | Legacy single-key fallback when numbered keys are unset. |
| `VOICE_GROQ_ENABLED`, `VOICE_BUYER_AUDIO_ENABLED` | Optional (`1` to enable) | Opt-in Groq speech-to-text (requires explicit buyer recording consent). |
| `VOICE_GROQ_API_KEY` | Optional | Dedicated Groq key for speech (falls back to `GROQ_API_KEY*`). |
| `DOCUMENT_STORAGE_DIR` | `backend/.private-documents` | Local private storage path for uploaded invoices & evidence. |
| `S3_ENDPOINT`, `S3_BUCKET`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_SECURE` | Optional | S3-compatible / MinIO object storage shared by API & worker. |
| `AP_LAB_ORIGIN`, `AP_LAB_SECRET`, `AP_LAB_BROWSER_CHANNEL`, `AP_LAB_DATABASE` | Optional *(testing only)* | Controlled AP lab REST & browser connector settings. |
| `COLLECTIONS_SANDBOX_ENABLED` | Optional (`1` to enable) | Enables sandbox email verification sweeps. |
| `SARVAM_*` (`API_KEY`, `ORG_ID`, `WORKSPACE_ID`, `AGENT_ID`, `AGENT_VERSION`, `CONNECTION_ID`, `FROM_PHONE`, `PAYRECOVER_WORKSPACE_ID`) | Optional | Optional Sarvam outbound telephony (leave unset for student/local setup). |
| `PAYRECOVER_API_PORT`, `PAYRECOVER_FRONTEND_PORT` | `8000`, `5173` | Port overrides used by `run.cmd`. |
| `PAYRECOVER_TEST_POSTGRES_URL`, `PAYRECOVER_TEST_REDIS_URL` | Optional *(testing only)* | Disposable services for PostgreSQL/Redis integration tests. |

> [!TIP]
> Running **Groq** on a free tier? Add `GROQ_API_KEY1`, `GROQ_API_KEY2`, `GROQ_API_KEY3` (up to `10`) inside your local `.env`. When one key hits a 429 rate limit, PayRecover automatically rotates to the next key without stopping the worker.

---

## 🔒 Security & Git Safety

> [!CAUTION]
> **Never commit `.env`, real API keys, customer invoices, or `.db` files to GitHub.** Always keep credentials server-side — the browser only communicates with `/api/v1`.

Before pushing this project to GitHub, verify `.gitignore` is doing its job:

- **Excluded by [`.gitignore`](.gitignore):**
  - `.env`, `.env.*`, `*.env`, `*.env.*`, `.envrc` *(only root `.env.example` is allowed via `!/.env.example`)*
  - `*.pem`, `*.key`, `*.crt`, `*.csr`, `*.p12`, `*.pfx`, `*.jks`, `*.keystore`, `*.ppk`, `*.token`, `*.secret`, `.secret*`, `id_rsa*`, `id_ed25519*`, `secrets/`, `credentials/`
  - `backend/payrecover.db`, `*.db`, `*.sqlite*`, `*.dump`, `*.bak`, `*.backup*`, `backups/`
  - `backend/.private-documents/`, `backend/.local/`, `.venv/`, `venv/`, `node_modules/`, `dist/`, `build/`, caches, logs, `.vscode/`, `.idea/`
- **Safe pre-push checklist:**
  ```powershell
  git init                      # If not initialized yet
  git add .
  git status                    # Confirm .env, *.db, .private-documents, .venv are NOT listed!
  ```
- **Application hardening:**
  - Tenant-scoped workspace & buyer isolation (plus PostgreSQL Row-Level Security policies for pilot deployments).
  - Argon2 password hashing (`pwdlib`) & signed JWT cookies (`Secure` when `APP_ENV=production`).
  - Minor-unit integer money handling to avoid floating-point rounding bugs.
  - Versioned human approvals and idempotent outbox jobs for consequential actions.
  - `X-Request-ID` tracing and `Cache-Control: no-store` on all `/api/v1/` responses.

---

## 🧪 Verification & Sample Data

```powershell
# Frontend typecheck + production build
npm.cmd --prefix frontend run build

# Backend test suite + Alembic schema check
Set-Location backend
$env:AP_LAB_BROWSER_CHANNEL = "chrome"
uv run pytest -ra
uv run alembic check

# Regenerate synthetic PDF & CSV invoice samples (written to backend/.local/sample-data/)
uv run python tools/create_sample_data.py

# Refresh TypeScript API client types from backend/openapi.json
npm.cmd --prefix ../frontend run api:generate
```

<details>
<summary><strong>🌐 Browser UI &amp; Phase 7 verification scripts</strong></summary>

<br/>

After building the frontend with installed Chrome, run from `backend/` (outputs go to `backend/.local/verification/`):

```powershell
uv run python tools/verification/verify_buyer_invoice_ui.py
uv run python tools/verification/verify_phase6_ui.py
```

For full disposable PostgreSQL + Redis + restore drill testing, use:

```powershell
.\tools\verification\verify_phase7.ps1 -PostgresDirectory <path> -RedisExecutable <path> -Browser -RestoreDrill
```

</details>

<details>
<summary><strong>🚢 Controlled pilot deployment guide</strong></summary>

<br/>

1. Build `frontend/dist` and serve it on the same **HTTPS** origin as `/api/v1` using [`backend/deploy/Caddyfile`](backend/deploy/Caddyfile) and [`backend/deploy/payrecover@.service`](backend/deploy/payrecover@.service).
2. Keep PostgreSQL, Redis, and the FastAPI process on **private interfaces** with secrets loaded from a restricted environment file outside the checkout.
3. Run Alembic migrations under a dedicated migration account; give app logins row-policy-scoped access (without table ownership or RLS bypass privileges).
4. Supervise **FastAPI**, **Celery worker**, and **one Celery Beat instance**. Monitor `/api/v1/health` (liveness) and `/api/v1/ready` (DB + configured Redis readiness).
5. Always back up the database and private document store **together** and test restores into an isolated environment before reopening writes.

</details>

<details>
<summary><strong>🗺 Implementation roadmap (Phases 0 – 7)</strong></summary>

<br/>

| Phase | Milestone |
| :--- | :--- |
| **0–1 · Foundation** | Onboarding, auth, RBAC, workspace isolation, buyer records, Alembic migrations, durable outbox worker check. |
| **2 · Invoice Intelligence & Payments** | PDF/image intake, OCR, optional Groq extraction, PO comparison, currencies, ageing, bank imports, allocations & reversals. |
| **3 · Agent Workflow & AP Submission** | LangGraph routing, versioned proposals, live Buyer Portal handoff, controlled REST/browser connectors, duplicate protection. |
| **4 · Messaging, Collections & Dunning** | Threaded synced messaging, intent classification, promises to pay, receipt matching, reminder scheduling & exception approvals. |
| **5 · Buyer Assistant & Voice** | Editable phone contacts, grounded invoice assistant, opt-in browser speech, callback follow-ups, optional Sarvam connector. |
| **6 · Disputes & Recovery** | Two-way complaint centre, evidence requests, investigations, curated legal citations, approvals, PDF/JSON/ZIP exports. |
| **7 · Integration & Pilot Readiness** | PostgreSQL RLS, Redis/Celery verification, readiness probes, Caddy/systemd templates, Playwright UI checks & restore drill. |

</details>

<details>
<summary><strong>📋 Master prompt for future development</strong></summary>

<br/>

```text
Work on PayRecover AI, a multi-agent receivables and payment recovery application for MSMEs.
Read this README and inspect the requested workflow, its normal entry points, existing tests,
and the current schema before changing anything. Implement the requested improvement in the
existing FastAPI backend and React frontend.

Preserve workspace and buyer isolation, authenticated document access, and minor-unit money
handling. Use server-side invoice facts and the workspace calendar. Keep provider credentials
in the server environment. Maintain versioned approvals for consequential actions, safe retry
behavior, and durable audit records. Model output needs evidence and should be validated.

Keep supplier approval in Agent Centre and buyer approval in the Buyer Portal. Use confirmed
allocations to update balances. Respect open disputes, reconciliation holds, payment promises,
contact caps, and due dates when sending reminders. Keep live phone calling deferred for this
student deployment unless explicitly requested and an authorized setup is available.

Reuse existing domain services and UI patterns. Keep active customer data, .env, the Python
environment, and migrations intact during maintenance. Use disposable accounts and test data
for validation. Exercise the relevant backend tests and frontend build, and verify the normal
browser workflow when the user interaction changes. Document what was verified and any open
limitations in this README.
```

</details>

---

<div align="center">
  <sub>Built for reliable, transparent, human-in-the-loop MSME receivables recovery · <strong>PayRecover AI</strong></sub>
</div>
