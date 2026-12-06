# 01 Product Requirements Document (PRD) — ClipForge

**Document version:** 2.0.0  
**Tags:** `[EXISTS-UNVERIFIED]` (per v1.1.0 docs; source repo not yet inspected) · `[MVP]` required · `[AGENTIC]` v2.0 multi-agent upgrade · `[V2]` future · `[EXP]` experimental

---

## 1. Executive Summary
ClipForge is a **fully autonomous, hybrid multi-agent AI video production platform** that transforms long-form video into quality-checked, platform-ready short clips (Reels, Shorts, TikTok) with an anime/meme/cinematic editing identity.

Specialized AI agents—coordinated by a stateful **LangGraph Orchestrator** and backed by a **provider-independent Cloud AI API Gateway**—autonomously analyze content, discover highlights, shape clip narratives, direct editing plans, optimize captions/audio, verify technical quality through bounded revision loops, and prepare platform metadata. **Deterministic services** (FFmpeg, `faster-whisper`, OpenCV/MediaPipe, PostgreSQL, Redis/Celery) execute all media and data operations. **Humans retain absolute control over publishing**: no clip can be approved or published by an agent.

---

## 2. Vision
The fastest, cost-controlled autonomous path from one long recording to a week of quality-checked, creator-approved short-form content.

---

## 3. Mission
Remove 85%+ of manual clipping, narrative structuring, captioning, and QC time through bounded autonomous agents while preserving deterministic media reliability, strict budget governance, and a non-bypassable human publishing approval gate.

---

## 4. Problem Statement
Creators and agencies spend hours scrubbing footage, identifying self-contained stories, cropping to vertical, adding dynamic effects/captions, fixing bad cuts, and adapting metadata per platform. Existing tools either lack stylistic control, run opaque single-shot heuristics that produce broken cuts, or lack cost predictability and human-safe publishing governance.

---

## 5. Proposed Solution
A hybrid multi-agent production loop (`execution_mode: agentic`, with `classic_fallback` preserved):
1. **Deterministic Ingest & Feature Extraction:** Upload/URL import → `faster-whisper` ASR → PySceneDetect/OpenCV/MediaPipe CV + audio prosody.
2. **Autonomous Multi-Agent Production (LangGraph):**
   - **Orchestrator Agent** manages state, budgets, retries, and fallbacks.
   - **Content Analysis Agent** & **Highlight Discovery Agent** synthesize multimodal signals and rank non-overlapping moments.
   - **Storytelling Agent** crafts hooks, micro-trims, and narrative arcs.
   - **Editing Director Agent** & **Caption and Audio Agent** build validated Render Plans (EDLs) and ASS/audio specs.
   - **Deterministic FFmpeg Render** executes the validated plan.
   - **Quality Control Agent** verifies technical & aesthetic quality and requests bounded autonomous revisions if needed.
   - **Platform Optimization Agent** prepares per-platform export packages and metadata.
3. **Mandatory Human Gate:** Human reviews clips, approves exact `content_hash` + destination, exports or schedules publishing.
4. **Learning & Feedback Agent:** Turns human approvals, rejection reasons, edits, and analytics into human-approved scoring/template improvements.

---

## 6. Business Objectives
- **BO-1:** Validate with 20 pilot users within MVP + 8 weeks.
- **BO-2:** Keep infrastructure + AI spend minimal and strictly capped (single-VPS baseline + bounded per-job Cloud AI spend with free-tier/caching optimization).
- **BO-3:** Reach ≥ 50% of autonomously QC-passed clips approved by users (up from ≥ 40% classic baseline).
- **BO-4:** Zero unauthorized or unapproved publishing incidents (100% gate integrity).

---

## 7. Product Goals
- **G-1:** Reliable, checkpointed autonomous orchestration with classic pipeline fallback.
- **G-2:** Transparent clip scoring and explainable agent decisions.
- **G-3:** Distinct, reusable, license-safe editing templates directed intelligently by narrative beats.
- **G-4:** Autonomous self-healing QC before clips reach the human review queue.
- **G-5:** Cost-governed Cloud AI usage with real-time per-job/per-org visibility.
- **G-6:** Non-bypassable human approval bound to clip version hash and destination.

---

## 8. Non-Goals
Full NLE replacement; generating synthetic video/deepfakes; **autonomous publishing without human approval**; agents modifying critical DB state directly; using third-party copyrighted footage/music; guaranteeing virality; scraping platforms; defaulting to heavy local reasoning LLMs on CPU-only VPS nodes.

---

## 9–11. Audience, Personas & Pain Points
| Persona | Goals | Pain points | Agentic Value |
|---|---|---|---|
| P1 Individual creator | Grow channels fast | Manual cutting, broken context | Storytelling + QC agents deliver ready-to-approve clips |
| P2 Streamer | Clip VOD highlights | Long VODs, flat pacing | Highlight + Editing Director add reaction zooms/SFX |
| P3 Podcaster | Promote episodes | Mid-sentence cuts, speaker framing | Storytelling micro-trims + speaker-aware crop |
| P4 Social media manager | Multi-platform consistency | Per-platform specs, approval chains | Platform Opt agent + non-bypassable Approval Center |
| P5 Agency | Multi-client scale | Cost predictability, auditability | Per-job AI budgets, cost reports, full agent audit trail |
| P6 Editing team | Polish drafts | Fixing AI mistakes | QC Agent catches bad cuts/audio before review; EDL editable |
| P7 Repurposing business | High throughput | Cost per clip, failed jobs | Bounded concurrency, checkpoint recovery, usage dashboards |

---

## 12. User Stories (Expanded for Agentic Platform)
- As a creator, I upload a video with a max AI budget cap and receive QC-verified, story-complete clips ready for one-click approval.
- As an agency manager, I monitor live agent progress, token consumption, and spend per workflow, and pause/cancel runs safely.
- As a reviewer, I inspect why an agent selected a clip, view its QC report, and approve it specifically for a target platform without any risk of auto-publishing.
- As a creator, if Cloud AI credits/budget run out mid-job, the system pauses safely and lets me top up or finish in deterministic Classic Mode.
- As an admin, I review weekly proposals from the Learning & Feedback Agent and decide whether to activate updated scoring profiles.

---

## 13. Functional Requirements Summary
- **Core Pipeline (v1.1 preserved):** FR-001 Auth/accounts · FR-002 Upload · FR-003 Authorized import · FR-004 Durable jobs · FR-005 Transcription (`faster-whisper`) · FR-006 Multimodal analysis · FR-007 Scoring/selection · FR-008 Vertical render · FR-009 Captions · FR-010 Effects/templates · FR-011 Human review/approval · FR-012 Export profiles · FR-013 Metadata generation · FR-014 Publishing · FR-015 Analytics · FR-016 Notifications · FR-017 Audit log.
- **New Agentic Requirements (v2.0):**
  - **FR-018 Stateful LangGraph Workflow Orchestration:** Create, monitor, pause, resume, and cancel multi-agent workflows with checkpoint recovery and `classic_fallback`.
  - **FR-019 Autonomous Multi-Agent Production:** 9-agent collaboration producing narrative-backed, QC-verified clips within explicit autonomy limits.
  - **FR-020 Provider-Independent AI Gateway & Budget Governance:** Multi-provider routing by task complexity, token/cost tracking, caching, rate limits, and hard per-job spend caps.
  - **FR-021 Autonomous Quality Control & Bounded Revision Loops:** Deterministic + semantic QC evaluation with up to 2 automated revision passes per clip.
  - **FR-022 Agent Activity & Cost Observability:** Real-time SSE agent timeline, structured decision logs, and cost/usage reporting.
  - **FR-023 Human-Only Destination-Bound Approval Gate:** Explicit human actor verification, version hash binding, destination binding (`platform`/`social_account_id`), and automatic invalidation on material edits.

---

## 14. Non-Functional Requirements
- **NFR-001 Availability:** 99% (single node).
- **NFR-002 Durability:** Zero lost workflows or jobs on worker restart (Postgres checkpoints + Celery `acks_late`).
- **NFR-003 Processing Speed:** Deterministic ASR/CV analysis ≤ 1.5× source duration (`small` int8 on 8 vCPU); render ≤ 60 s per 45 s clip; agent reasoning overhead ≤ 60 s total per clip batch.
- **NFR-004 API Latency:** UI p95 < 400 ms (non-job/non-LLM endpoints).
- **NFR-005 Security:** Per `11_Security_Infrastructure.md` + `16_Agent_Tool_Registry_and_Permissions.md` (prompt injection isolation, tool allow-lists, human-only approval gate).
- **NFR-006 Accessibility:** WCAG 2.2 AA + WCAG 2.3.1 photosensitivity flash limits.
- **NFR-007 Browser Support:** Latest two Chrome/Edge/Firefox/Safari.
- **NFR-008 Observability:** Structured logs correlating `request_id`, `workflow_id`, `agent_execution_id`, and `job_id`.
- **NFR-009 Cost Determinism:** Hard pre-flight budget enforcement prevents exceeding configured `max_cost_usd` / `max_tokens`.

---

## 15. MoSCoW Prioritization (v2.0 Migration)
| Must (Core Agentic Platform) | Should | Could | Won't (Now) |
|---|---|---|---|
| Preserved Classic MVP pipeline, LangGraph Orchestrator + checkpoints, AI Gateway + budget caps, Tool Registry, Content Analysis + Highlight + Storytelling + Editing + Caption/Audio + QC + Platform Opt agents, human-only destination-bound approval gate, usage/cost API & UI | Learning & Feedback Agent proposals, multi-provider automatic failover, prompt caching, agent activity drawer | BYOK (Bring Your Own Key) per org, YouTube publishing GA, speaker diarization | Auto-publishing without human gate, local 70B LLMs on CPU VPS, livestream ingest, TikTok/IG auto-publish without audit |

---

## 16–20. Scope, Success Metrics & KPIs
| KPI | Target |
|---|---|
| Clip approval rate (agentic QC-passed) | ≥ 50% (classic fallback ≥ 40%) |
| Time source → first reviewable clip | ≤ 1.5× source duration + ~3 min (render + agent planning) |
| Workflow / job failure rate | < 3% |
| QC first-pass or autonomous-recovery rate | ≥ 85% of generated clips pass QC within ≤ 2 revisions |
| Median human edits per approved clip | ≤ 1.5 |
| Budget cap compliance | 100% (0 overspends past configured hard ceiling) |
| Unauthorized publish bypasses | 0 (non-negotiable invariant) |

---

## 21. Acceptance Criteria (Global)
- **AC-G1:** Every feature passes unit, integration, contract, and agentic safety tests in CI/staging.
- **AC-G2:** No `publish_jobs` row can exist without a human-created, non-revoked `approvals` row matching exact `content_hash` and destination.
- **AC-G3:** All user-visible AI scores carry a "Heuristic score" label and never claim guaranteed views.
- **AC-G4:** Classic deterministic pipeline remains operational as `classic_fallback` throughout migration.

---

## 22–24. Dependencies & Out of Scope
- **Dependencies:** FFmpeg ≥ 6, `faster-whisper`, PySceneDetect, OpenCV/MediaPipe, LangGraph, PostgreSQL 16, Redis 7, Celery, Cloud AI API provider keys, VPS ≥ 8 GB RAM, platform developer approvals (Phase 6).
- **Out of Scope:** Unapproved auto-publishing, synthetic video generation, scraping, unverified provider price assumptions, local reasoning LLM defaults.

*(Detailed v1.1 feature specs F-001 through F-017 remain active and are extended by F-018 through F-023 in `14`–`17`, `07`, and `08`.)*
