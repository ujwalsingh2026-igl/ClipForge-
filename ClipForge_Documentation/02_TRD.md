# 02 Technical Requirements Document (TRD) — ClipForge

**Document version:** 2.0.0  
**Last updated:** 2026-12-06  
**Architecture:** Hybrid Multi-Agent AI System (LangGraph + Cloud AI Gateway + Deterministic FastAPI/Celery/FFmpeg Execution Engine).

---

## 1. Technical Overview
ClipForge runs as a **modular monolith FastAPI control plane** paired with **LangGraph stateful orchestration**, a **provider-independent Cloud AI API Gateway**, **Celery + Redis workers** (separating agent orchestration from no-egress deterministic media workers), **PostgreSQL 16**, and a **React + TypeScript SPA** deployed via Docker Compose.

---

## 2. Architecture Principles
1. **Hybrid separation:** Reasoning/planning in bounded Cloud AI agents; media/file/DB execution in deterministic Python services and FFmpeg.
2. **Orchestrator owns state:** LangGraph Orchestrator is the sole owner of `workflow_executions` and `workflow_checkpoints`. Agents return validated Pydantic models and never touch critical DB tables directly.
3. **Provider-independent AI Gateway:** Shared model pool routed by task complexity (`tier_fast`, `tier_balanced`, `tier_reasoning`), never one bespoke model per agent; no local reasoning LLM default.
4. **Non-bypassable human gate:** Enforced across UI, FastAPI (`actor_type='human'`), PostgreSQL trigger (`enforce_publish_approval`), and `worker-publish`.
5. **Cost & safety bounded:** Pre-flight token/cost caps, bounded QC loops (≤ 2), tool allow-lists, prompt-injection delimiters, and graceful pause/classic fallback.
6. **Durable & idempotent:** Postgres checkpoints + Celery `acks_late=True` + deterministic `idempotency_key`s.
7. **Observable:** `request_id`, `workflow_id`, `agent_execution_id`, and `job_id` correlated across JSON logs and DB audit tables.

---

## 3. High-Level Architecture
See `diagrams/system_architecture.mmd` and `diagrams/agentic_orchestration.mmd`.

```mermaid
flowchart LR
  U[React + TS SPA] -->|HTTPS| P[Caddy Reverse Proxy]
  P --> API[FastAPI Control Plane]
  API --> Orch[LangGraph Orchestrator]
  Orch --> Reg[Tool Registry & Guard]
  Orch --> GW[AI API Gateway]
  GW -->|HTTPS| Cloud[Cloud AI Providers]
  API --> DB[(PostgreSQL 16)]
  Orch --> DB
  API --> R[(Redis 7)]
  GW --> R
  R --> WA[worker-agent]
  R --> WM[worker-asr / analysis / render - No Egress]
  R --> WP[worker-publish - Human Gate Enforced]
  WM --> FS[(StorageBackend)]
  WM --> DB
  WP --> DB
```

---

## 4. Low-Level Architecture (Proposed Repository Layout)
> **Note:** Target layout extending `02_TRD.md` v1.1.0; do not start major refactoring until existing source repo is inspected and owner approves architecture.

```
backend/app/
  api/v1/          (REST routers: workflows, agents, usage, clips, approvals, publish...)
  core/            (config, security, logging, rate_limits, human_auth)
  models/          (SQLAlchemy 2 models)
  schemas/         (Pydantic v2 strict schemas, extra='forbid')
  services/        (business logic, repositories, approval gate, budget service)
  agents/          (LangGraph state, graph topology, 9 agent definitions & prompts)
  tools/           (Tool Registry, permission matrix, deterministic service wrappers)
  ai_gateway/      (provider adapters, complexity router, cache, token/cost tracker)
  pipeline/        (deterministic: ingest, transcribe, analyze, score, render, qc, publish)
  workers/         (celery_app, agent_tasks, asr_tasks, analysis_tasks, render_tasks, publish_tasks)
  storage/         (StorageBackend: LocalFS, S3)
  publishers/      (PublisherAdapter: YouTube, Instagram, TikTok)
frontend/src/      (features/: workflows, agents, usage, review, editor, publish, analytics)
infra/             (docker-compose, caddy, egress-policy, scripts)
```

---

## 5. Technology Stack Justification
| Layer | Choice | Why | Trade-off / Guardrail |
|---|---|---|---|
| Orchestration | LangGraph | Stateful cyclic graphs, Postgres checkpointing, interrupts, resumption | Requires strict async handoff to Celery for long FFmpeg/ASR jobs |
| Cloud AI | Provider-independent AI Gateway | Avoids vendor lock-in, supports complexity routing & fallback | Cloud spend & privacy governed by `17_AI_Model_and_Cost_Governance.md` |
| API | FastAPI (Python 3.11+) | Async, Pydantic v2 native, OpenAPI 3.1 generation | None significant |
| Frontend | React + TS + Tailwind + Vite | Typed OpenAPI client, TanStack Query, SSE streaming | SPA SEO irrelevant |
| DB | PostgreSQL 16 | ACID, JSONB, partial indexes, triggers, LangGraph checkpoints | Nightly encrypted backups required |
| Queue & Cache | Redis 7 + Celery | Reliable job queues, retries, RPM/TPM token buckets, prompt cache | Redis AOF persistence required |
| Video | FFmpeg (≥ 6) + libass | Deterministic filtergraphs, ASS karaoke, loudnorm, `ffprobe` QC | Runs sandboxed with no network egress |
| ASR | `faster-whisper` (int8 CPU) | Separate from LLM reasoning; deterministic word timestamps | Subject to Phase 1/2 cost & latency benchmarks |
| CV & Scenes | OpenCV / MediaPipe + PySceneDetect | CPU-friendly face/mouth tracking, optical flow, adaptive scene cuts | Apache-2.0 compatible; no biometric storage |
| Proxy | Caddy | Auto HTTPS, TLS 1.3, security headers | Nginx alternative |

---

## 6. Agentic & Backend Execution Architecture
- **Control Plane (FastAPI):** Exposes `/api/v1/workflows`, `/api/v1/clips`, `/api/v1/usage`, `/api/v1/approvals`, `/api/v1/publish-jobs`, and SSE `/api/v1/events`.
- **LangGraph Orchestrator & `worker-agent`:** Executes graph super-steps. Each super-step:
  1. Checks `cancel_requested` and remaining `budget_policy`.
  2. Runs an agent node (calling AI Gateway if needed) OR dispatches a deterministic Celery task.
  3. Persists state to `workflow_checkpoints` and logs `agent_executions`, `agent_decisions`, `tool_executions`.
  4. Suspends cleanly while waiting for async media workers or human approval (`paused_human`).
- **Tool Registry (`16_Agent_Tool_Registry_and_Permissions.md`):** Wraps all deterministic `services/` and `pipeline/` modules. Validates agent allow-list, org scope, and Pydantic args before execution.

---

## 7. Frontend Architecture
Extends v1.1 React + TS SPA with:
- **Workflow & Agent Activity Monitor:** Live LangGraph node stepper, active agent indicator, decision/QC log drawer, Pause/Resume/Cancel controls, Classic fallback toggle.
- **Cost & Usage Dashboard:** Per-workflow and per-org token/cost meters, model tier breakdown, cache hit ratio, budget cap alerts.
- **Destination-Bound Approval Center:** Explicit human checklist bound to clip `content_hash` and target `social_account_id`/platform, with visual QC evaluation badge.

---

## 8. Database Architecture
Extends `07_Database_Design.md` (PostgreSQL 16) with:
- Agentic orchestration & observability tables: `agent_definitions`, `workflow_executions`, `workflow_checkpoints`, `agent_executions`, `agent_tasks`, `agent_decisions`, `tool_executions`.
- AI Gateway & cost governance tables: `model_usage`, `token_consumption`, `cost_records` (plus `provider_rate_cards` config).
- Quality & lineage tables: `quality_evaluations`, `revision_history`, `publishing_attempts`.
- Hardened `approvals` table (`actor_type CHECK ('human')`, `destination_platform`, `social_account_id`) and enhanced `enforce_publish_approval()` trigger.

---

## 9. AI/ML & Gateway Architecture
- **Deterministic ML Workers:** `faster-whisper`, Silero VAD, PySceneDetect, OpenCV/MediaPipe remain in `worker-asr` and `worker-analysis` (no Cloud AI keys, no external egress).
- **Cloud AI Gateway:** Centralized module with `LLMProviderAdapter` (multi-provider), Redis RPM/TPM limiter, exact prompt/schema cache, pre-flight budget reservation, fallback chain, and structured output repair. Full spec in `05_AI_ML_Specification.md` and `17_AI_Model_and_Cost_Governance.md`.

---

## 10. Video Processing Architecture
Unchanged deterministic core (`06_Video_Editing_Engine.md`), now fed by **Storytelling**, **Editing Director**, and **Caption & Audio** agent plans:
1. Agents produce a structured Render Plan (EDL) + Caption/Audio plan.
2. Deterministic `PlanValidator` verifies bounds, licensed assets, effect density, and WCAG flash limits.
3. Sandboxed FFmpeg (`worker-render`) executes the single fused filtergraph + `loudnorm` + platform encode.
4. Deterministic QC probes + **Quality Control Agent** verify the artifact; up to 2 bounded revisions if defects occur.

---

## 11. Queue and Worker Architecture
Queues: `agent`, `ingest`, `asr`, `analysis`, `render`, `publish`, `default`.
- `worker-agent`: Runs LangGraph nodes & gateway calls (egress restricted to Cloud AI endpoints only; no social token access).
- `worker-asr`, `worker-analysis`, `worker-render`: **No internet egress** (`backnet` only).
- `worker-publish`: Isolated `egress` network; reads `social_accounts` only after DB `enforce_publish_approval` check succeeds.

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> running
  running --> waiting_worker: Dispatched Celery media job
  waiting_worker --> running: Worker callback + checkpoint resume
  running --> paused_budget: Budget/limit reached
  running --> paused_human: Ready for human approval
  paused_budget --> running: User tops up or switches to classic
  paused_human --> completed: Human approves/finishes
  running --> cancelling: Cancel requested
  cancelling --> cancelled
  running --> failed
  failed --> queued: Bounded retry
  completed --> [*]
```

---

## 12–15. Storage, Auth, API, and Integrations
- **StorageBackend:** Unchanged (`org/{org}/source/{id}/...`, `clips/{clip}/v{n}.mp4`, `exports/...`); opaque keys only.
- **Auth & Human Gate:** Existing Argon2id + JWT + rotating refresh cookie. API distinguishes human user sessions (`actor_type='human'`) from internal worker/agent contexts; `/approve` and `/reject` strictly reject non-human callers.
- **API:** Extended `/api/v1` (`08_API_Specification.md`) with workflow, agent monitoring, usage/cost, revision, QC evaluation, and publishing-eligibility endpoints.
- **Integrations:** Multi-provider Cloud AI adapters in `ai_gateway/`; YouTube/Instagram/TikTok adapters remain behind `PublisherAdapter` and Phase 6 approvals.

---

## 16–23. Deployment, Observability, Security & Cost Optimization
- **Docker Compose Services:** `proxy` (Caddy), `api`, `worker-agent`, `worker-asr`, `worker-analysis`, `worker-render`, `worker-publish`, `worker-default`, `beat`, `db` (Postgres 16), `redis` (Redis 7 AOF), `frontend`.
- **Network Segmentation:** `frontnet` (Caddy/API), `backnet` (internal no-egress: Postgres, Redis, `worker-asr`, `worker-analysis`, `worker-render`, `worker-default`), `ai_egress` (`api` & `worker-agent` -> allow-listed Cloud AI APIs only), `publish_egress` (`worker-publish` -> social APIs + SMTP).
- **Cost Optimization:** Shortlist top windows before Cloud AI calls; prompt caching; complexity tiering (`tier_fast` for routine tasks); per-job/per-agent caps; `classic_fallback` always available at zero LLM cost.
