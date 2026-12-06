# 14 Agentic System Architecture — ClipForge

**Document version:** 2.0.0  
**Status:** Proposed Architecture Migration (Pending Project-Owner Review)  
**Tags:** `[TARGET-AGENTIC]` · `[MVP-FALLBACK-PRESERVED]` · `[HUMAN-GATE-NON-NEGOTIABLE]`

> **Repository verification note:** During preparation of v2.0.0, inspection of the local workspace (`H:\My Drive\Clip forge`) found only documentation archives (`ClipForge_Documentation_v1.1.0.zip` and prior doc packages) and no source-code repository. Accordingly, references to v1.x prototype behavior are derived strictly from `01_PRD.md` and `00_Validation_Report.md` and remain unverified against code until the source repository is inspected.

---

## 1. Executive Architectural Shift

ClipForge transitions from a **fixed, linear AI-assisted pipeline** (ingest → transcribe → heuristic analysis → render → review) to a **Hybrid Multi-Agent AI Video Production Platform** orchestrated by **LangGraph**, backed by **provider-independent Cloud AI APIs**, and coupled to **ClipForge's deterministic execution engine** (FFmpeg, `faster-whisper`, OpenCV/MediaPipe, PostgreSQL, Redis/Celery).

The design obeys four non-negotiable invariants:
1. **Hybrid separation of concerns:** Reasoning, planning, narrative framing, creative direction, quality evaluation, and optimization are performed by bounded LLM-backed agents. Media probing, ASR transcription, computer vision, FFmpeg rendering, subtitle rasterization, file storage, and database persistence remain **deterministic services**.
2. **Orchestrator-owned state:** Only the LangGraph Orchestrator (via the backend service layer) owns and advances `workflow_executions` and `workflow_checkpoints`. Domain agents return validated Pydantic outputs and cannot mutate critical DB rows or bypass service validation.
3. **Budget-controlled full autonomy:** Once a source is ingested with rights attestation, agents autonomously analyze, discover highlights, structure narratives, direct edits, tune captions/audio, run QC loops, and prepare platform-optimized metadata/export plans within strict token, time, tool-call, retry, and spend caps.
4. **Non-bypassable human publishing gate:** Agents can propose, revise, and evaluate clips, but **cannot** approve clips, invoke publishing endpoints, access social OAuth credentials, or enqueue `publish_jobs`. Human approval is cryptographically/hash-bound to the exact rendered clip version (`content_hash`) and target publishing destination, enforced at the API, worker, and PostgreSQL trigger layers.

---

## 2. Confirmed Technology & Architecture Decisions

| Decision | Confirmed Choice | Architectural Role |
|---|---|---|
| Architecture | Hybrid Multi-Agent AI System | 9 specialized agents + deterministic execution services |
| Autonomy | Full autonomy (bounded) | End-to-end production from ingest to review-ready deliverables; safe pause on limit exhaustion |
| Budget Strategy | Free / minimum budget | Zero unnecessary agents/models; shared Cloud AI API gateway with complexity-based routing, caching, hard per-job caps |
| AI Model Strategy | Cloud AI APIs | Primary reasoning via provider-independent AI Gateway; no local reasoning LLM default |
| Orchestration | LangGraph | Stateful directed cyclic graph, Postgres checkpointing, bounded retries, interrupts, cancellation, resumption |
| Backend | Python + FastAPI | Control plane, REST `/api/v1`, SSE `/events`, AI Gateway, Tool Registry, service layer |
| Frontend | React + TypeScript | Review Center, Workflow & Agent Monitor, Cost/Usage Dashboard, Editing Workspace, Publishing Gate |
| Database | PostgreSQL 16 | Domain records, LangGraph checkpoints, agent executions/decisions, cost ledger, publish-gate trigger |
| Background Processing | Redis + Celery | Long-running deterministic media jobs (`ingest`, `asr`, `analysis`, `render`, `export`, `publish`) + agent graph workers |
| Video Processing | FFmpeg (≥ 6) | Sandboxed deterministic filtergraph execution, reframing, ASS burn-in, loudnorm, QC probing |
| Transcription | `faster-whisper` | Deterministic ASR service (kept separate from LLM reasoning; subject to cost/performance validation) |
| Computer Vision | OpenCV / MediaPipe (+ PySceneDetect) | Deterministic face tracking, mouth-motion VAD correlation, optical flow, scene cuts |
| Deployment | Docker-based cloud deployment | Compose services with network segmentation (`frontnet`, `backnet` no-egress media workers, `egress` gateway/publish) |
| Publishing | Mandatory human approval | Multi-layer gate (UI, API RBAC + human-actor check, PostgreSQL trigger, worker verification) |

---

## 3. High-Level Hybrid Architecture

```mermaid
flowchart TB
  User[Creator / Reviewer React + TS SPA] -->|HTTPS| Proxy[Caddy Reverse Proxy]
  Proxy --> API[FastAPI Control Plane & Service Layer]

  subgraph Control[Agentic Control & Orchestration]
    Orch[LangGraph Orchestrator]
    Reg[Tool Registry & Permission Guard]
    GW[Provider-Independent AI API Gateway]
    Budget[Budget & Rate-Limit Enforcer]
    Orch --> Reg
    Orch --> GW
    GW --> Budget
  end

  API --> Orch
  API --> DB[(PostgreSQL 16)]
  API --> Redis[(Redis 7)]
  Orch --> DB
  GW --> Redis

  subgraph CloudAI[External Cloud AI Providers - Egress Allowed]
    ProvA[Primary Cloud LLM Provider]
    ProvB[Fallback Cloud LLM Provider]
  end
  GW -->|HTTPS + TLS| ProvA
  GW -.->|Fallback| ProvB

  subgraph Workers[Celery Deterministic Execution Engine]
    WAgent[worker-agent: LangGraph step runner]
    WASR[worker-asr: faster-whisper / Silero]
    WCV[worker-analysis: OpenCV / MediaPipe / PySceneDetect]
    WRender[worker-render: Sandboxed FFmpeg / libass]
    WPub[worker-publish: OAuth Publisher Adapters]
  end

  Redis --> WAgent
  Redis --> WASR
  Redis --> WCV
  Redis --> WRender
  Redis --> WPub

  WAgent --> Orch
  WASR --> FS[(StorageBackend: Local FS / S3)]
  WCV --> FS
  WRender --> FS
  WASR --> DB
  WCV --> DB
  WRender --> DB

  subgraph HumanGate[Non-Bypassable Human Approval Gate]
    ReviewUI[Review & Publishing Approval UI]
    GateDB[(DB Trigger: enforce_publish_approval)]
  end
  User --> ReviewUI --> API --> GateDB
  WPub -->|Verifies Human Approval + Hash| GateDB
  WPub -->|Egress Only| Social[YouTube / Instagram / TikTok APIs]
```

### Key Network & Execution Boundaries
- **Deterministic Media Workers (`worker-asr`, `worker-analysis`, `worker-render`):** Remain on the **no-egress internal network (`backnet`)**. They have zero internet access and never hold Cloud AI API keys or social OAuth tokens.
- **Agent & Gateway Layer (`worker-agent`, `AI API Gateway`):** Allowed controlled HTTPS egress **only** to configured Cloud AI API endpoints (via allow-listed domains/egress proxy). Cannot access `social_accounts` encrypted OAuth tokens.
- **Publishing Worker (`worker-publish`):** Isolated egress worker that can **only** execute after PostgreSQL verifies a non-revoked, human-created `publish`-stage approval matching the clip's current `content_hash` and target destination.

---

## 4. LangGraph Orchestration Design

### 4.1 Stateful Graph Topology
Each autonomous production run is modeled as a LangGraph `StateGraph` backed by `ClipForgeWorkflowState` and persisted via PostgreSQL checkpointing (`workflow_checkpoints`).

```mermaid
stateDiagram-v2
  [*] --> initialize_workflow: User submits source + budget policy
  initialize_workflow --> dispatch_ingest_asr_cv: Create workflow & checkpoints
  dispatch_ingest_asr_cv --> content_analysis: Deterministic ASR + CV complete
  dispatch_ingest_asr_cv --> safe_pause: Media fatal / missing audio+video

  content_analysis --> highlight_discovery: Structured content map ready
  highlight_discovery --> storytelling: Ranked candidates selected
  highlight_discovery --> safe_pause: Zero viable highlights found

  storytelling --> editing_director: Narrative arc & hooks defined
  editing_director --> caption_and_audio: Render Plan (EDL) validated
  caption_and_audio --> dispatch_render: ASS + audio mix plan validated

  dispatch_render --> quality_control: FFmpeg render + deterministic QC metrics
  quality_control --> platform_optimization: QC Pass (score >= threshold)
  quality_control --> editing_director: QC Fail - visual/pacing/crop issue (retry < max)
  quality_control --> caption_and_audio: QC Fail - caption/audio issue (retry < max)
  quality_control --> safe_pause: QC retry limit or budget exhausted

  platform_optimization --> await_human_approval: Deliverables + metadata ready
  await_human_approval --> human_approved: Human approves clip + hash + destination
  await_human_approval --> editing_director: Human requests revision
  await_human_approval --> learning_feedback: Human rejects with reasons

  human_approved --> learning_feedback: Record approval signal
  learning_feedback --> [*]: Workflow complete (Export/Publish stays human-gated)
  safe_pause --> [*]: Paused with checkpoint & user notification
```

### 4.2 Graph State Ownership & Schema
The Orchestrator owns `ClipForgeWorkflowState` (serialized to `workflow_checkpoints` after every super-step):
- `workflow_id`, `organization_id`, `source_id`, `execution_mode` (`agentic` | `classic_fallback`)
- `current_node`, `status` (`queued`, `running`, `paused_budget`, `paused_human`, `cancelling`, `cancelled`, `completed`, `failed`)
- `budget_policy`: `max_cost_usd`, `max_tokens`, `max_tool_calls`, `max_wall_clock_s`, `spent_cost_usd`, `spent_tokens`, `tool_calls_used`
- `artifacts`: references (`transcript_id`, `analysis_version`, `candidate_ids[]`, `clip_ids[]`, `render_plan_ids[]`, `evaluation_ids[]`) — **IDs only, never raw video/audio blobs**
- `retry_counters`: per-node and per-clip bounded retry counts (`qc_revisions`, `tool_retries`, `gateway_fallbacks`)
- `degraded_flags`: e.g., `no_speech`, `no_faces`, `llm_fallback_used`, `qc_simplified_graph`
- `cancel_requested`: boolean flag checked before every node transition and tool dispatch

### 4.3 Async Celery + LangGraph Execution Pattern
Because media tasks (`faster-whisper`, MediaPipe, FFmpeg) take seconds to minutes on CPU:
1. `worker-agent` executes lightweight LangGraph reasoning nodes (calling the AI API Gateway and writing a checkpoint).
2. When a node requires heavy media processing (`dispatch_ingest_asr_cv`, `dispatch_render`), the Orchestrator dispatches a Celery task with an `idempotency_key` and pauses the LangGraph execution at an async wait checkpoint (`status = 'waiting_worker'`).
3. When the Celery task completes (`succeeded` or `failed`), a completion callback enqueues a `resume_workflow` task on `worker-agent`, restoring exact state from `workflow_checkpoints` and continuing graph execution.
4. This prevents holding LLM connections or Python threads open during CPU-bound FFmpeg/Whisper jobs.

### 4.4 Checkpoints, Cancellation, Timeouts, and Human Interrupts
- **Persistent Checkpoints:** Every node transition writes an immutable row to `workflow_checkpoints` (`thread_id = workflow_id`, `checkpoint_id`, `parent_checkpoint_id`, `state_json`, `channel_versions`). On worker crash (`acks_late=True`), the workflow resumes from the latest committed checkpoint without duplicating completed Celery tasks or paid LLM calls (verified via idempotency keys + gateway cache).
- **Bounded Retries:**
  - Tool/API transient errors: max 3 retries with exponential backoff + jitter.
  - QC revision loop (`quality_control` → `editing_director` / `caption_and_audio`): max **2 autonomous revision cycles per clip** (configurable, hard cap 3). If still failing, mark clip `degraded` or `qc_failed` and surface to human rather than burning tokens infinitely.
- **Timeouts:**
  - Per-LLM call timeout (e.g., 30–60 s depending on tier).
  - Per-node timeout (e.g., 120 s for reasoning nodes; Celery hard time limits for media workers).
  - Per-workflow wall-clock ceiling (e.g., `max(900s, 3 × source_duration_s)`).
- **Cancellation:** `POST /workflows/{id}/cancel` sets `cancel_requested = true` in PostgreSQL and revokes active Celery subtasks (`revoke(terminate=False)` or graceful signal). Before any node or tool call runs, the Orchestrator checks `cancel_requested` and exits cleanly into `cancelled`, preserving partial artifacts (e.g., transcripts).
- **Human Intervention & Resumption:**
  - LangGraph `interrupt()` pauses execution at `await_human_approval` (or `safe_pause` on budget exhaustion).
  - Resumption (`POST /workflows/{id}/resume`) validates user authority (human RBAC), updated budget/approval state, and continues from the exact checkpoint.

---

## 5. Multi-Agent Architecture Summary (9 Agents)

All 9 agents operate on strict Pydantic I/O contracts (`extra='forbid'`). Rather than provisioning 9 separate models, agents share the **AI API Gateway** using task-complexity tiers:

| # | Agent | Primary Complexity Tier | Deterministic Tools Used | Core Responsibility |
|---|---|---|---|---|
| 1 | **Orchestrator Agent** | `tier_fast` (or deterministic graph rules + fast routing) | Workflow/Job dispatcher, Checkpoint manager, Budget guard | Owns graph state, delegates tasks, enforces budgets/retries/timeouts, manages fallback to classic pipeline |
| 2 | **Content Analysis Agent** | `tier_balanced` | Transcript reader, Feature window reader, Scene/Audio/CV readers | Synthesizes multimodal signals (transcript, audio energy, scenes, faces) into semantic topics, tone, and safety/compliance flags |
| 3 | **Highlight Discovery Agent** | `tier_balanced` | Scoring engine (8-component), NMS/Dedup tool, Boundary snapper | Ranks candidate moments, balances heuristic signals with semantic virality/completeness, eliminates duplicates/sponsors |
| 4 | **Storytelling Agent** | `tier_reasoning` | Transcript excerpt tool, Narrative structure validator | Refines clip start/end hooks, resolves missing context, crafts narrative arc, generates hook/title/CTA options |
| 5 | **Editing Director Agent** | `tier_reasoning` | Template loader, Effect registry, Crop-path reader, EDL validator | Translates narrative beats + template rules into a valid, photosensitivity-safe Render Plan (EDL) |
| 6 | **Caption & Audio Agent** | `tier_fast` | Word-timestamp reader, ASS generator, Loudnorm/Ducking planner | Optimizes caption line breaks, emphasis words, profanity masking, and audio ducking/SFX alignment |
| 7 | **Quality Control Agent** | `tier_fast` (+ deterministic checks) | `ffprobe`, `blackdetect`, `silencedetect`, loudness analyzer, frame-OCR/safe-area check | Evaluates rendered clips against technical & aesthetic standards; triggers bounded revision requests |
| 8 | **Platform Optimization Agent** | `tier_fast` | Export profile reader, Metadata limit validator | Tailors title, description, hashtags, safe-area profile, and AI-disclosure flags per platform (Reels/Shorts/TikTok) |
| 9 | **Learning & Feedback Agent** | `tier_balanced` | Approval/Rejection query, Analytics snapshot reader, Scoring profile proposal writer | Analyzes human approvals/rejections and post-publish metrics to propose versioned scoring/template adjustments (requires human confirmation) |

*(Full 14-attribute specifications for every agent are defined in `15_Agent_Specifications.md`.)*

---

## 6. Deterministic Execution Engine Preservation

The deterministic services from ClipForge v1.1.0 remain the **sole execution mechanism** for media and state mutation:
- **Media Validation & Probing:** Magic-byte validation, container sanity, SSRF-safe URL download, `ffprobe` extraction.
- **ASR & CV Feature Extraction:** `faster-whisper`, Silero VAD, PySceneDetect, OpenCV/MediaPipe face/mouth tracking.
- **Render Plan Execution:** `PlanValidator` checks all agent-proposed EDLs before FFmpeg runs (time bounds, active licensed assets only, WCAG 2.3.1 flash limit ≤ 3/s, duration limits). FFmpeg runs sandboxed in `worker-render` with no network egress.
- **Database & File Operations:** Agents never emit raw SQL or filesystem paths; all persistence flows through FastAPI service/repository classes scoped by `organization_id` and `StorageBackend` opaque keys.

---

## 7. Security, Prompt Injection Defense, and Fallback Guarantees

- **Prompt Injection Resistance:** Video transcripts, video titles, URLs, and social comments are treated as **untrusted data**. Prompts isolate untrusted text in delimited `<untrusted_transcript>` blocks with explicit system instructions, tool arguments are validated against strict Pydantic schemas + Tool Registry allow-lists, and agents have zero shell, SQL, or arbitrary HTTP tools.
- **Classic Pipeline Fallback:** If Cloud AI APIs are unavailable, disabled by org privacy settings (`allow_cloud_ai = false`), or workflow budgets are exhausted, the Orchestrator cleanly falls back to ClipForge's deterministic heuristic pipeline (`execution_mode = 'classic_fallback'`) so the user still receives clips without hard failure.
- **Mandatory Human Publishing Gate:** Enforced at UI, API (`human_only` auth guard), DB trigger (`enforce_publish_approval` requiring `actor_type = 'human'`, matching `content_hash`, and target destination), and `worker-publish`.

---

## 8. Cross-References
- `15_Agent_Specifications.md` — Complete 14-point specs + structured I/O schemas for all 9 agents.
- `16_Agent_Tool_Registry_and_Permissions.md` — Tool contracts, RBAC scopes, validation rules, and sandbox boundaries.
- `17_AI_Model_and_Cost_Governance.md` — Provider-independent AI Gateway, model tiering, caching, rate limits, and cost comparison framework.
- `02_TRD.md`, `05_AI_ML_Specification.md`, `06_Video_Editing_Engine.md`, `07_Database_Design.md`, `08_API_Specification.md`, `11_Security_Infrastructure.md` — Updated system specifications.
