# ClipForge Documentation Package

**Documentation package version:** 2.0.0  
**Status:** Proposed Agentic Architecture & Documentation Migration (Pending Project-Owner Review)  
**Update:** Upgraded ClipForge architecture from an AI-assisted linear pipeline (v1.1.0) to a **fully autonomous, cost-governed Hybrid Multi-Agent AI Video Production Platform** using LangGraph, Cloud AI APIs via a provider-independent Gateway, deterministic execution services (`faster-whisper`, OpenCV/MediaPipe, FFmpeg, PostgreSQL, Redis/Celery), and a non-bypassable human publishing approval gate.

> **Important:** This is an architecture and documentation migration. No application code rewrite has been started, and the existing source-code repository was not present in the workspace for direct code verification (`00_Validation_Report.md`).

---

## Document Index

| File | Contents | Version |
|---|---|---|
| `00_Pre-Analysis.md` | Contradictions, architecture decisions (D-1..D-14), risks (R-1..R-12), assumptions | 2.0.0 |
| `00_Validation_Report.md` | Verification checks, fixed items, repository audit gap, open items | 2.0.0 |
| `01_PRD.md` | Product requirements, personas, goals, MoSCoW, FR-001..FR-023 | 2.0.0 |
| `02_TRD.md` | Technical requirements, LangGraph + Celery + Gateway + Docker segmentation | 2.0.0 |
| `03_UI_UX_Design_Brief.md` | Design system + 22 page specs (Workflow Monitor, Cost Dashboard, Learning Proposals) | 2.0.0 |
| `04_Application_Flow.md` | Core + autonomous agentic user/system journeys with Mermaid charts | 2.0.0 |
| `05_AI_ML_Specification.md` | Separation of deterministic media ML vs Cloud AI agents, scoring, evals | 2.0.0 |
| `06_Video_Editing_Engine.md` | Agent-directed EDL v2, `PlanValidator`, sandboxed FFmpeg stages, QC loop | 2.0.0 |
| `07_Database_Design.md` | Core `0001` + Agentic `0002` SQL, retention, hardened publish-gate trigger | 2.0.0 |
| `08_API_Specification.md` | 90 REST endpoints (`1–70` core + `71–90` agentic), human-only guards | 2.0.0 |
| `09_Development_Roadmap.md` | 10-step incremental migration plan, 7 phases, agent backlog, risk/dependency report | 2.0.0 |
| `10_QA_Testing_Plan.md` | Core + 13 deterministic/nightly agentic security, budget, routing & gate test plans | 2.0.0 |
| `11_Security_Infrastructure.md` | Threat model, 4-network Docker segmentation, prompt injection defense, publish gate | 2.0.0 |
| `12_Complete_App_Flow.md` | End-to-end agentic + classic fallback Mermaid workflow diagram | 2.0.0 |
| `13_Software_Development_Lifecycle_and_Agile_Process.md` | Agile SDLC, agentic DoR/DoD gates, migration mapping | 2.0.0 |
| **`14_Agentic_System_Architecture.md`** | **NEW:** Hybrid multi-agent architecture, LangGraph state/checkpoints, network boundaries | 2.0.0 |
| **`15_Agent_Specifications.md`** | **NEW:** Complete 14-point specifications for all 9 ClipForge agents | 2.0.0 |
| **`16_Agent_Tool_Registry_and_Permissions.md`** | **NEW:** Tool Registry, Pydantic contracts, RBAC, negative boundaries, idempotency | 2.0.0 |
| **`17_AI_Model_and_Cost_Governance.md`** | **NEW:** Provider-independent AI Gateway, tiering, caching, budgets, cost framework | 2.0.0 |
| `diagrams/*.mmd` | `system_architecture`, `agentic_orchestration`, `ai_pipeline`, `application_flow`, `database_relationships`, `complete_app_flow` | 2.0.0 |

**Recommended reading order:** `00_Pre-Analysis` → `14_Agentic_System_Architecture` → `15_Agent_Specifications` → `16_Agent_Tool_Registry` → `17_AI_Model_and_Cost_Governance` → `01_PRD` → `02_TRD` → role-specific docs (`03/04`, `05`, `06`, `07/08`, `10`, `11`, `13`) → `09_Development_Roadmap`.

---

## Core Terminology (v2.0.0)
- **Source:** An uploaded or authorized-imported video.
- **Workflow (`workflow_executions`):** A stateful LangGraph execution owned by the Orchestrator Agent (`agentic` or `classic_fallback`).
- **Agent Execution / Decision:** One bounded invocation of one of the 9 agents producing a Pydantic-validated `agent_decisions` record.
- **Tool Execution:** A validated, org-scoped, audited call through the Tool Registry to a deterministic service.
- **Job (`processing_jobs`):** A durable Celery unit of deterministic work (`ingest`, `transcribe`, `analyze`, `select`, `render`, `export`, `publish`, `cleanup`).
- **Candidate clip:** A scored time range proposed by Highlight Discovery (not rendered).
- **Generated clip:** A rendered file produced from a candidate + validated Render Plan (EDL v2).
- **Heuristic score (HS):** Internal 0–100 score. Never a view/virality prediction.
- **Approval gate:** Non-negotiable **human-only** approval bound to exact `content_hash` and destination (`social_account_id`), enforced in UI, API, DB trigger, and `worker-publish`.

---

## Version 2.0.0 Change Log
- **Added 4 new core agentic specifications:** `14_Agentic_System_Architecture.md`, `15_Agent_Specifications.md`, `16_Agent_Tool_Registry_and_Permissions.md`, and `17_AI_Model_and_Cost_Governance.md`.
- **Defined 9 specialized agents** (Orchestrator, Content Analysis, Highlight Discovery, Storytelling, Editing Director, Caption & Audio, Quality Control, Platform Optimization, Learning & Feedback) with all 14 required attributes and shared complexity-tiered Cloud AI routing.
- **Adopted LangGraph** stateful orchestration with PostgreSQL checkpoints, bounded retries, timeouts, cancellation, safe budget pause, and `classic_fallback`.
- **Designed Provider-Independent AI API Gateway** with multi-provider support, complexity routing, RPM/TPM rate limits, prompt caching, token/cost tracking, pre-flight spend caps, and zero invented provider prices.
- **Extended PostgreSQL Schema (Migration `0002`):** Added `agent_definitions`, `workflow_executions`, `workflow_checkpoints`, `agent_executions`, `agent_tasks`, `agent_decisions`, `tool_executions`, `provider_rate_cards`, `model_usage`, `token_consumption`, `cost_records`, `quality_evaluations`, `revision_history`, `publishing_attempts`, and hardened `approvals` + `enforce_publish_approval()` trigger (`actor_type = 'human'`, `content_hash`, destination binding, auto-invalidation on edit).
- **Extended REST API (`/api/v1`):** Added endpoints `71–90` covering workflows, cancellation, resumption, agent monitoring/logs, tasks, cost/usage, clip revision, QC evaluation, and publishing eligibility.
- **Updated all existing specs & Mermaid diagrams:** `00`–`13` and `diagrams/*.mmd` (plus new `diagrams/agentic_orchestration.mmd`).
- **Added 10-step incremental migration plan, 12-epic agent implementation backlog, 13-area agentic QA plan, and risk/dependency report.**
- **Preserved v1.1.0 baseline:** `ClipForge_Documentation_v1.1.0.zip` remains untouched; no application code was rewritten.

## Prior Version 1.1.0 Change Log
- Added `13_Software_Development_Lifecycle_and_Agile_Process.md` recommending Agile SDLC with Scrum-inspired two-week sprints and mapping the seven roadmap phases to sprint execution without changing implementation code.
