# 09 Development Roadmap, Migration Plan & Agent Backlog — ClipForge

**Document version:** 2.0.0  
**Last updated:** 2026-12-06  
**Note:** Estimates remain planning-level for 2–3 engineers and must be re-baselined after inspecting the existing source-code repository and running Phase 1 CPU/API benchmarks. **Do not begin major application code rewrites until the project owner approves this v2.0.0 architecture.**

---

## 1. Incremental Agentic Migration Plan (10-Step Strategy)

ClipForge **does not destroy or replace** the existing MVP/classic pipeline. Instead, it upgrades incrementally while keeping `execution_mode = 'classic_fallback'` operational at every step:

| Step | Migration Stage | Scope & Deliverable | Fallback / Safety Guarantee |
|---|---|---|---|
| **M-0** | Source Code Audit *(Prerequisite)* | Inspect existing ClipForge repo against `01_PRD.md` `[EXISTS-UNVERIFIED]` list; catalog actual gaps | No code modified until audit & owner approval complete |
| **M-1** | Preserve & Stabilize Classic Pipeline | Harden Auth, Postgres (`0001`), Celery/Redis, chunked upload, `faster-whisper`, FFmpeg sandbox, human approval gate | Classic pipeline runs end-to-end as production baseline |
| **M-2** | Introduce Database & Gateway Foundations | Apply Alembic `0002` (`workflow_*`, `agent_*`, `model_usage`, `cost_records`, `quality_evaluations`, hardened `approvals`); deploy AI API Gateway + Budget Guard | Zero agents active yet; classic pipeline untouched |
| **M-3** | Wrap Deterministic Services as Tools | Implement `Tool Registry` (`16_Agent_Tool_Registry_and_Permissions.md`) wrapping existing `pipeline/` & `services/` with Pydantic validation and org scoping | Deterministic services remain directly callable by classic mode |
| **M-4** | Introduce LangGraph Orchestrator | Deploy `worker-agent` and `Orchestrator Agent` managing stateful checkpoints, cancellation, and Celery async handoffs | Classic mode available via `execution_mode = 'classic_fallback'` |
| **M-5** | Add Content Analysis Agent | Enable `Content Analysis Agent` (`tier_balanced`) on shortlisted windows with prompt-injection delimiters | Degrades to deterministic text tags on failure/budget block |
| **M-6** | Add Highlight Discovery Agent | Enable `Highlight Discovery Agent` combining 8-component scoring + semantic diversity + deterministic NMS | Degrades to pure heuristic ranking |
| **M-7** | Add Storytelling, Editing Director & Caption/Audio Agents | Enable narrative structuring, EDL v2 generation (`PlanValidator` enforced), and ASS/audio optimization | Degrades to template rule engine + raw Whisper captions |
| **M-8** | Integrate Autonomous QC Loop & Platform Opt Agent | Enable `Quality Control Agent` (max 2 revision cycles) and `Platform Optimization Agent` | Hard cap prevents loops; `fail_manual_review` surfaces to human |
| **M-9** | Add Learning & Feedback Agent + Usage Dashboards | Enable `Learning & Feedback Agent` draft proposals and full UI Cost/Workflow monitors | Proposals require explicit admin approval before activation |
| **M-10** | Full System Validation & Hardening | Execute full agentic QA suite (`10_QA_Testing_Plan.md`), red-team prompt injection & approval-gate bypass tests | Zero bypasses verified before GA |

---

## 2. Product Roadmap Phases (Aligned with Agentic Migration)

```mermaid
flowchart LR
  P0["Phase 0: Repo Audit & Architecture Approval"] --> P1["Phase 1: MVP Stabilization + Classic Baseline"]
  P1 --> P2["Phase 2: Gateway, Tool Registry, Orchestrator + Analysis/Highlight Agents"]
  P2 --> P3["Phase 3: Advanced Editing + Storytelling, Editing Director & Caption Agents"]
  P3 --> P4["Phase 4: Anime/Meme Effects Engine + Autonomous QC Loop"]
  P3 --> P5["Phase 5: Multi-Platform Exports + Platform Optimization Agent"]
  P5 --> P6["Phase 6: Publishing Integrations + Hardened Destination Gate"]
  P6 --> P7["Phase 7: Analytics + Learning & Feedback Agent"]
```

---

## 3. Agent Implementation Backlog (Prioritized Epics & Stories)

| Backlog ID | Migration Step | Agent / Module | User/System Story & Acceptance Summary | Dependencies |
|---|---|---|---|---|
| **AG-001** | M-2 | AI API Gateway | Multi-provider adapter, complexity tier router, Redis RPM/TPM limiter, prompt cache, token/cost ledger, pre-flight budget check | Postgres `0002`, Redis |
| **AG-002** | M-3 | Tool Registry | Centralized registry with Pydantic `extra='forbid'`, agent allow-list, org-ID injection, `tool_executions` audit, negative boundary enforcement | AG-001, `services/` |
| **AG-003** | M-4 | Orchestrator Agent | LangGraph `StateGraph`, Postgres checkpointing, async Celery wait/resume, cancellation, `paused_budget`, `classic_fallback` | AG-002 |
| **AG-004** | M-5 | Content Analysis Agent | Multimodal window synthesis, chaptering, sponsor/sensitivity flags, prompt-injection isolation, `no_speech` degradation | AG-001, AG-003, ASR/CV |
| **AG-005** | M-6 | Highlight Discovery Agent | Semantic + 8-component re-ranking, deterministic NMS/dedup/boundary snapping, heuristic labeling | AG-004 |
| **AG-006** | M-7 | Storytelling Agent | ±15 s context inspection, micro-trimming within bounds, narrative beat extraction, working titles | AG-005 |
| **AG-007** | M-7 | Editing Director Agent | Narrative-to-EDL v2 translation, licensed asset selection, `PlanValidator` integration, QC feedback remediation | AG-006, `PlanValidator` |
| **AG-008** | M-7 | Caption & Audio Agent | Word-level emphasis polish, 9:16 ASS wrapping, profanity masking, SFX/loudnorm mix plan | AG-007 |
| **AG-009** | M-8 | Quality Control Agent | Deterministic `ffprobe`/`blackdetect`/`loudnorm`/flash checks + semantic QC verdict + max-2 revision loop | AG-007, AG-008 |
| **AG-010** | M-8 | Platform Optimization Agent | Reels/Shorts/TikTok profile checks, char-limited metadata, AI disclosure recommendations (no publish access) | AG-009, `export_profiles` |
| **AG-011** | M-9 | Learning & Feedback Agent | Approval/rejection & analytics correlation, draft `scoring_profile` proposals (human activation only) | `approvals`, `analytics` |
| **AG-012** | M-2..10 | Human Gate & UI Monitors | Hardened `human_only` `/approve` + DB trigger (`content_hash` + destination), Workflow Stepper, Cost Dashboard | AG-001..AG-010 |

---

## 4. Risk & Dependency Report

| Risk / Dependency | Category | Impact | Mitigation / Action Required |
|---|---|---|---|
| **Missing source repo in workspace** | Audit Blocker | Cannot verify `[EXISTS-UNVERIFIED]` modules or exact refactor scope | Obtain repo access before Phase 1/M-0 code work |
| **Cloud AI rate limits / pricing changes** | Cost & Ops | Free-tier throttling or unexpected spend | Redis RPM/TPM limits, prompt caching, shortlist-first funnel, hard `max_cost_usd` pause, verified `provider_rate_cards` |
| **Cloud AI data-training terms** | Privacy / Legal | Free tiers may permit provider training on transcripts | Enforce `org.cloud_ai_data_policy` (`no_training_only` blocks non-compliant providers) |
| **Platform developer app reviews** | External Lead Time | YouTube/IG/TikTok publishing blocked or private-only | Apply in Phase 3–4; ship manual export ZIP first |
| **CPU throughput on single VPS** | Performance | `faster-whisper` + FFmpeg contention with agent workers | Keep `worker-agent` lightweight; cap render/ASR concurrency; 480p proxy analysis |
| **Prompt injection in transcripts** | Security | Malicious speech/metadata attempts to trigger unauthorized tools | Delimiter isolation, strict Pydantic schemas, Tool Registry allow-lists, zero shell/SQL/publish tools |
| **Infinite QC revision loops** | Reliability / Cost | Repeated FFmpeg/LLM retries waste compute and budget | Hard cap `max_qc_revisions_per_clip = 2` + fallback `simplified_graph` |

---

## 5. Delivery Methodology
Sprint execution follows `13_Software_Development_Lifecycle_and_Agile_Process.md` (Agile iterative delivery, two-week recommended sprints). Roadmap phases and migration steps are split into DoR-compliant sprint stories; sprint acceptance never substitutes for the per-clip human publishing gate.
