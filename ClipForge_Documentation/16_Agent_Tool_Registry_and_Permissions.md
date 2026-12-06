# 16 Agent Tool Registry and Permissions — ClipForge

**Document version:** 2.0.0  
**Status:** Proposed Architecture Migration (Pending Project-Owner Review)  
**Purpose:** Define the centralized Tool Registry, structured I/O contracts, validation rules, sandboxing, and RBAC permission boundaries governing all agent-to-service interactions.

---

## 1. Core Governance Principle

Agents **never** access the database, filesystem, FFmpeg binary, Redis queues, or external HTTP endpoints directly. Every capability exposed to an agent is registered in the **Agent Tool Registry** with:
1. A unique `tool_id` and semantic version.
2. Strict Pydantic v2 input and output schemas (`extra='forbid'`).
3. Explicit **agent allow-list** (only named agents may invoke a given tool).
4. **Organization-scoping enforcement** (`organization_id` injected by the Orchestrator/service context, never trusted from LLM arguments).
5. **Audit logging** (`tool_executions` table recording args hash, latency, status, and caller `agent_execution_id`).
6. **Hard denial of critical mutations** (no tool exists for agents to create `approvals`, modify `social_accounts`, or create `publish_jobs`).

---

## 2. Tool Inventory & Agent Permission Matrix

### 2.1 Orchestration, Budget & Notification Tools
| Tool ID | Underlying Service | Allowed Agents | Side Effects / DB Writes | Timeout |
|---|---|---|---|---|
| `tool.workflow.checkpoint_write` | LangGraph PostgresSaver | Orchestrator only | Writes `workflow_checkpoints` | 5 s |
| `tool.jobs.dispatch_celery` | Celery Task Service | Orchestrator only | Creates `processing_jobs` + enqueues Redis task with `idempotency_key` | 10 s |
| `tool.jobs.check_status` | Job Repository | Orchestrator only | Read-only `processing_jobs` | 5 s |
| `tool.jobs.cancel` | Celery Revoke + Job Service | Orchestrator only | Updates `processing_jobs.status = 'cancelled'` | 10 s |
| `tool.budget.check_and_reserve` | Budget Governance Service | Orchestrator only | Atomic reserve/check in `cost_records` / Redis | 5 s |
| `tool.notify.send_user` | Notification Service | Orchestrator only | Inserts `notifications` + optional email queue | 5 s |
| `tool.audit.record` | Audit Log Service | Orchestrator only | Appends immutable row to `audit_logs` | 5 s |

### 2.2 Media & Analysis Read Tools (Read-Only)
| Tool ID | Underlying Service | Allowed Agents | Input Scope | Timeout |
|---|---|---|---|---|
| `tool.media.read_transcript` | Transcript Repository | Content Analysis, Highlight Discovery, Storytelling | `source_id`, `from_ms`, `to_ms` | 5 s |
| `tool.media.read_transcript_window` | Transcript Repository | Storytelling, Caption & Audio | `source_id`, `start_ms`, `end_ms` (±15 s cap) | 5 s |
| `tool.media.read_feature_windows` | Analysis Repository | Content Analysis, Highlight Discovery | `source_id`, `limit` | 5 s |
| `tool.media.read_scenes` | Scene Repository | Content Analysis, Storytelling | `source_id` | 5 s |
| `tool.media.read_face_tracks` | CV Track Reader | Editing Director, Quality Control | `source_id`, `start_ms`, `end_ms` | 5 s |

### 2.3 Deterministic Analysis, Scoring & Persistence Tools
| Tool ID | Underlying Service | Allowed Agents | Validation & Constraints | Timeout |
|---|---|---|---|---|
| `tool.analysis.save_annotations` | Analysis Service | Content Analysis | Validates tags against enum; sets `degraded` if partial | 5 s |
| `tool.scoring.run_heuristic_scorer` | Deterministic Scorer (`05` §D) | Highlight Discovery | Computes 8-component HS + penalties; pure deterministic | 30 s |
| `tool.scoring.run_nms_dedup` | Dedup & NMS Engine | Highlight Discovery | Enforces IoU ≤ 0.10, min gap ≥ 3 s, diversity cap | 15 s |
| `tool.scoring.snap_boundaries` | Boundary Snapper | Highlight Discovery | Snaps to utterance/scene boundaries within source bounds | 10 s |
| `tool.candidates.persist_candidates` | Candidate Service | Highlight Discovery | Writes `candidate_clips` with `heuristic_score`, `model_versions` | 5 s |
| `tool.story.validate_time_bounds` | Clip Bounds Validator | Storytelling | Verifies `0 <= start_ms < end_ms <= source.duration_ms` and duration limits | 5 s |

### 2.4 Editing, Assets, Captions & Render Plan Tools
| Tool ID | Underlying Service | Allowed Agents | Validation & Constraints | Timeout |
|---|---|---|---|---|
| `tool.templates.get` | Template Repository | Editing Director | Returns active org/global `editing_templates` | 5 s |
| `tool.assets.list_licensed` | Asset Repository | Editing Director, Caption & Audio | Filters strictly to `license IS NOT NULL` & active org/global scope | 5 s |
| `tool.render.validate_plan` | `PlanValidator` (`06` §2) | Editing Director | Checks bounds, asset licenses, effect compatibility matrix, WCAG flash ≤ 3/s | 10 s |
| `tool.render.save_plan` | Clip Version Service | Editing Director | Saves validated EDL to `generated_clips` + `revision_history` (invalidates prior approvals!) | 5 s |
| `tool.captions.validate_timings` | Caption Validator | Caption & Audio | Monotonic `t0 < t1`, within clip bounds, line length & safe-area check | 5 s |
| `tool.captions.generate_ass` | Deterministic ASS Builder | Caption & Audio | Generates `.ass` artifact in `StorageBackend` | 10 s |
| `tool.audio.validate_mix_plan` | Audio Plan Validator | Caption & Audio | Clamps gain dB, enforces `loudnorm` target, licensed SFX only | 5 s |
| `tool.captions.save` | Caption Service | Caption & Audio | Saves `captions` row + invalidates prior approval if material | 5 s |

### 2.5 Quality Control, Export Planning & Learning Tools
| Tool ID | Underlying Service | Allowed Agents | Validation & Constraints | Timeout |
|---|---|---|---|---|
| `tool.qc.run_ffprobe_checks` | Sandboxed Probe Service | Quality Control | Checks stream integrity, resolution, fps, duration ±0.1 s | 15 s |
| `tool.qc.run_black_silence_detect` | Sandboxed FFmpeg Analyzer | Quality Control | `blackdetect` + `silencedetect` on rendered clip | 20 s |
| `tool.qc.measure_loudness` | Sandboxed FFmpeg `loudnorm` pass-1 | Quality Control | Verifies `-14 ± 1 LUFS`, `≤ -1.0 dBTP` | 15 s |
| `tool.qc.check_safe_area_and_flash` | Deterministic Frame/Plan Checker | Quality Control | Safe-area overlap & WCAG flash-rate verification | 10 s |
| `tool.qc.save_evaluation` | QC Service | Quality Control | Writes `quality_evaluations`; transitions clip to `ready_for_review` on pass | 5 s |
| `tool.export.get_profiles` | Export Profile Repository | Platform Optimization, Caption & Audio | Read-only `export_profiles` | 5 s |
| `tool.export.validate_clip_against_profile` | Export Profile Validator | Platform Optimization | Checks duration, res, codec, metadata limits | 5 s |
| `tool.clips.save_metadata_draft` | Clip Metadata Service | Platform Optimization | Updates draft `title`, `description`, `hashtags`, `disclosure_flags` (does NOT approve) | 5 s |
| `tool.analytics.read_approval_stats` | Feedback Analytics Repo | Learning & Feedback | Aggregated org-only approval/rejection counts & reason codes | 10 s |
| `tool.analytics.read_edit_diffs` | Revision Diff Repo | Learning & Feedback | Anonymized EDL/caption manual edit deltas | 10 s |
| `tool.analytics.read_platform_metrics` | Analytics Repository | Learning & Feedback | Read-only `analytics_snapshots` | 10 s |
| `tool.learning.save_proposal` | Tuning Proposal Service | Learning & Feedback | Saves `status='draft'` proposal; cannot activate without human admin | 5 s |

---

## 3. Explicitly Prohibited Capabilities (Hard Negative Boundaries)

No agent may register, request, or invoke tools for any of the following operations:
1. **Approval Mutations:** Creating, modifying, or revoking rows in `approvals` (`POST /clips/{id}/approve`, `POST /clips/{id}/reject`, `POST /clips/bulk-review`).
2. **Publishing & Credentials:** Reading `social_accounts` encrypted tokens, invoking OAuth refresh/connect, creating `publish_jobs`, or calling external YouTube/Instagram/TikTok APIs.
3. **Arbitrary Execution:** Shell execution (`subprocess`, `bash`, `powershell`), raw SQL execution, arbitrary filesystem path reads/writes, or arbitrary outbound HTTP requests (SSRF prevention).
4. **Cross-Tenant Access:** Any query or storage read without server-injected `organization_id` matching the workflow's owning organization.
5. **Budget Bypass:** Modifying `budget_policy` ceilings or `cost_records` limits.

---

## 4. Tool Execution Lifecycle & Validation Flow

```mermaid
sequenceDiagram
  participant Agent as Domain Agent
  participant Orch as LangGraph Orchestrator
  participant Reg as Tool Registry & Guard
  participant Svc as Deterministic Backend Service
  participant DB as PostgreSQL

  Agent->>Orch: Return structured tool intent (tool_id, args)
  Orch->>Reg: invoke(tool_id, args, ctx={org_id, workflow_id, agent_id, cancel_flag})
  Reg->>Reg: 1. Verify agent_id in tool.allowed_agents
  Reg->>Reg: 2. Verify cancel_flag == false & tool_call_budget > 0
  Reg->>Reg: 3. Validate args via Pydantic (extra='forbid') + inject org_id
  alt Validation or Permission Failed
    Reg->>DB: Log denied/invalid attempt in tool_executions
    Reg-->>Orch: Structured ToolError (permission_denied / validation_error)
  else Allowed & Valid
    Reg->>Svc: Execute deterministic service (with timeout)
    Svc->>DB: Transactional read/write (org-scoped)
    Svc-->>Reg: Typed result object
    Reg->>DB: Log success/latency/result_hash in tool_executions
    Reg-->>Orch: Validated ToolResult
  end
```

---

## 5. Idempotency & Duplicate Prevention

- Every mutating or worker-dispatching tool call carries a deterministic `idempotency_key = sha256(workflow_id : node_name : attempt_or_clip_version : tool_id : canonical_args)`.
- If LangGraph replays a node after a crash, `tool_executions` and `processing_jobs` detect the existing `idempotency_key` and return the prior committed result rather than re-running FFmpeg, re-charging Cloud AI tokens, or creating duplicate `candidate_clips` / `generated_clips`.
