# 04 Application Flow Document — ClipForge

**Document version:** 2.0.0  
**Conventions:** Tags `[MVP]` · `[AGENTIC]` · `[V2]`. Flows F1–F20 from v1.1.0 are preserved for core user journeys and extended below with autonomous LangGraph workflows, QC loops, budget handling, agent-assisted revision, and the hardened human publishing gate.

---

## Preserved Core Flows (F1–F4, F13, F15–F17, F19)
- **F1–F4 (Auth, Onboarding, Chunked Upload, Authorized URL Import):** Unchanged; rights attestation and SSRF/magic-byte/`ffprobe` validation remain mandatory before any workflow starts.
- **F13, F15–F17, F19 (Preview, Reject, Export, OAuth Connect, Published Library):** Preserved; rejection reasons now feed the Learning & Feedback Agent batch dataset.

---

## Updated & New Agentic Flows

### F5A. Starting & Monitoring an Autonomous Workflow `[AGENTIC]`
- **Start:** After upload/import validation (`Source = ready`) or Reprocess.
- **User:** Chooses `execution_mode` (`agentic` default or `classic_fallback`), template, target platforms, and confirms per-job budget cap.
- **System:** Creates `workflow_executions` row with `idempotency_key`, initializes LangGraph checkpoint, dispatches deterministic `ingest`/`asr`/`analysis` Celery tasks, streams SSE `workflow.*` & `agent.*` events.
- **Cancellation:** User clicks Cancel → `cancel_requested = true` → Orchestrator halts before next node/tool call and revokes active Celery tasks within 10 s.
- **Final:** `completed` (awaiting human review), `paused_budget`, `cancelled`, or `failed`.

```mermaid
flowchart TD
  A[Confirm Settings + Budget Cap] --> B[Create workflow_execution + checkpoint]
  B --> C{execution_mode?}
  C -- classic_fallback --> D[Deterministic Classic Pipeline]
  C -- agentic --> E[Dispatch Deterministic ASR + CV Celery Jobs]
  E --> F[LangGraph Agentic Production Loop]
  F --> G{Cancel requested?}
  G -- yes --> H[Halt safely + revoke tasks -> cancelled]
  G -- no --> I{Budget / retry limit hit?}
  I -- yes --> J[Checkpoint paused_budget + notify user]
  I -- no --> K[Ready for Human Review]
```

### F6–F9A. Hybrid Transcription, Content Analysis, Highlight Discovery & Storytelling `[AGENTIC]`
- **System:**
  1. `worker-asr` (`faster-whisper`) and `worker-analysis` (PySceneDetect, OpenCV/MediaPipe, audio prosody) run deterministically with zero LLM tokens.
  2. **Content Analysis Agent** (`tier_balanced`) analyzes top ~30 pre-scored windows (isolated against prompt injection) for semantic tags, chapters, sponsor probability, and sensitivity flags.
  3. **Highlight Discovery Agent** combines 8-component heuristic scores + semantic tags + deterministic NMS/dedup/boundary snapping.
  4. **Storytelling Agent** (`tier_reasoning`) refines hooks, ±10 s micro-trims, narrative beats, and working titles for top `N` clips.
- **Fallbacks:** `no_speech` → skip text LLM, visual/audio fallback; Cloud AI down or disabled → deterministic `classic_fallback`.

```mermaid
flowchart LR
  ASR[faster-whisper + CV Workers] --> CA[Content Analysis Agent]
  CA --> HD[Highlight Discovery Agent + NMS]
  HD --> ST[Storytelling Agent]
  CA -.->|Cloud AI fail / disabled| CL[Classic Heuristic Fallback]
  ST --> ED[To Editing Director]
```

### F10A. Editing Direction, Deterministic Render & Autonomous QC Loop `[AGENTIC]`
- **System:**
  1. **Editing Director Agent** + **Caption & Audio Agent** produce a Render Plan (EDL v2) + ASS/audio mix plan.
  2. Deterministic `PlanValidator` checks bounds, licensed assets, effect density, and WCAG flash rate (≤ 3/s).
  3. Sandboxed FFmpeg (`worker-render`) renders the clip.
  4. Deterministic QC (`ffprobe`, `blackdetect`, `silencedetect`, `loudnorm`) + **Quality Control Agent** evaluate output.
  5. If defects exist (`revise_editing` or `revise_captions_audio`) and `revision_attempt < 2`, route back to the target agent; otherwise pass to `ready_for_review` (or `fail_manual_review` after 2 failed retries).

```mermaid
flowchart TD
  ED[Editing Director + Caption/Audio Agents] --> VAL{PlanValidator OK?}
  VAL -- no --> ED
  VAL -- yes --> FF[Sandboxed FFmpeg Render]
  FF --> DET[Deterministic QC Probes + QC Agent]
  DET --> QC{Verdict}
  QC -- pass --> OPT[Platform Optimization Agent] --> REV[ready_for_review]
  QC -- revise_editing / revise_captions --> LIM{revision_attempt < 2?}
  LIM -- yes --> ED
  LIM -- no --> MAN[Flag fail_manual_review -> Human Review]
```

### F11A. Human-Requested Agent Revision & Approval Invalidation `[AGENTIC]`
- **User:** Clicks "Ask Agent to Revise" (or edits manually in Clip Editing Workspace).
- **System:** Re-invokes Editing Director / Caption & Audio Agent with user instruction, creates clip `version = n + 1`, logs `revision_history`, and **automatically revokes any prior `approvals` rows via DB trigger**.

### F14A & F18A. Mandatory Human Approval & Destination-Bound Publishing Gate `[MVP / V2]`
- **Invariant:** Agents and background workers are **strictly blocked** from `/approve` and `publish_jobs`.
- **Flow:**
  1. Human reviewer inspects clip, QC report, and platform eligibility (`GET /clips/{id}/publishing-eligibility`).
  2. Human approves review stage (`POST /clips/{id}/approve`, `actor_type='human'`, bound to `content_hash`).
  3. To publish (`[V2]`): Human opens Publishing Approval Center, confirms compliance checklist, selects exact `social_account_id` + platform, and issues `publish`-stage human approval bound to `(clip_id, content_hash, social_account_id, destination_platform)`.
  4. `POST /publish-jobs` verifies human approval at API and PostgreSQL trigger (`enforce_publish_approval`) before `worker-publish` uploads.

```mermaid
flowchart TD
  A[Clip ready_for_review + QC Report] --> B{Caller is human JWT?}
  B -- no: agent/service --> X[403 Forbidden: agent_approval_forbidden]
  B -- yes --> C[Human Review Approval bound to content_hash]
  C --> D[Export / Platform Packages]
  D --> E{Publish to social platform?}
  E -- download only --> F[Download ZIP + metadata]
  E -- publish --> G[Publishing Approval Center: checklist + target social_account_id]
  G --> H[Human Publish Approval + DB Trigger Check]
  H -- missing / stale hash / wrong destination --> Y[Blocked by API & DB Trigger]
  H -- valid --> I[worker-publish Adapter Upload + publishing_attempts log]
```

### F21. Budget Exhaustion, Safe Pause & Workflow Resumption `[AGENTIC]`
- **Start:** AI Gateway pre-flight check detects `spent + reserved > budget_policy.max_cost_usd` (or `max_tokens`).
- **System:** Blocks external LLM call, checkpoints graph at `paused_budget`, preserves all completed transcripts/renders, notifies user.
- **User:** Chooses **Increase Budget & Resume** (`POST /workflows/{id}/resume`) OR **Finish in Classic Mode** (zero LLM cost).

### F22. Learning & Feedback Proposal Cycle `[AGENTIC / V2]`
- **System:** Scheduled batch triggers **Learning & Feedback Agent** to analyze `approvals`, `reason_codes`, `revision_history`, and `analytics_snapshots`. Saves `draft` scoring/template proposal.
- **Admin:** Reviews proposal + sample size + CI non-regression report, then explicitly activates or dismisses.
