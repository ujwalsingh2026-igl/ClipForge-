# 15 Agent Specifications — ClipForge

**Document version:** 2.0.0  
**Status:** Proposed Architecture Migration (Pending Project-Owner Review)  
**Scope:** Full 14-point specification for all 9 ClipForge agents.

---

## Global Agent Conventions

1. **Structured Outputs Only:** Every agent output MUST validate against a strict Pydantic v2 schema (`extra='forbid'`). Free-form prose outside defined fields is rejected.
2. **Shared Model Pool:** Agents do NOT instantiate independent models. All LLM reasoning routes through the **AI API Gateway** (`17_AI_Model_and_Cost_Governance.md`) using complexity tiers:
   - `deterministic`: No LLM call (pure rules / Celery tools).
   - `tier_fast`: Low-latency, low-cost Cloud AI model for classification, formatting, caption polish, and routing checks.
   - `tier_balanced`: Mid-tier Cloud AI model for multimodal synthesis, highlight evaluation, and feedback analysis.
   - `tier_reasoning`: Higher-capability Cloud AI model used sparingly for narrative structuring and complex editing direction.
3. **No Direct DB / Credential Access:** Agents invoke approved tools from `16_Agent_Tool_Registry_and_Permissions.md`. Only the Orchestrator (via the backend service layer) commits workflow state transitions. No agent ever receives social OAuth tokens or publishing write access.
4. **Budget & Cancellation Pre-Checks:** Before every agent invocation and tool call, the Orchestrator verifies remaining workflow token/cost/time/tool-call budget and `cancel_requested == false`.

---

## Agent 1: Orchestrator Agent

- **Purpose:** Act as the single state-owning coordinator of the LangGraph workflow, driving autonomous end-to-end video production from source ingestion through QC-passed, review-ready clips while enforcing budgets, retries, timeouts, and the human approval gate.
- **Responsibilities:**
  - Initialize `ClipForgeWorkflowState` and persist `workflow_checkpoints` in PostgreSQL.
  - Dispatch deterministic pre-processing (`ingest`, `faster-whisper` ASR, CV feature extraction) to Celery queues.
  - Route execution between domain agents (Analysis → Highlight Discovery → Storytelling → Editing Director → Caption & Audio → Render → QC → Platform Optimization → Learning).
  - Handle async worker wakeups, partial failures, degraded modes, and fallback to `classic_fallback` if Cloud AI is unavailable or budget is exhausted.
  - Pause safely at `await_human_approval` or `paused_budget` and emit SSE/in-app notifications.
- **Inputs:**
  - `WorkflowStartRequest` (`workflow_id`, `organization_id`, `source_id`, `project_id`, `settings`, `budget_policy`, `execution_mode`).
  - Worker completion events (`job_id`, `status`, `artifact_ids`, `degraded_flags`).
  - Human resume/cancel signals (`action`: `resume` | `cancel` | `approve` | `reject`).
- **Outputs:**
  - `OrchestratorDecision` (`next_node`, `delegated_tasks[]`, `state_patch`, `pause_reason`, `notifications[]`, `audit_event`).
- **Model Requirements:** Primarily **deterministic state-machine transitions** in Python/LangGraph; optional `tier_fast` Cloud AI call ONLY for ambiguous failure triage or dynamic plan adaptation when static transition rules cannot resolve a partial degradation.
- **Available Tools:** `tool.workflow.checkpoint_write`, `tool.jobs.dispatch_celery`, `tool.jobs.check_status`, `tool.jobs.cancel`, `tool.budget.check_and_reserve`, `tool.notify.send_user`, `tool.audit.record`.
- **Decision-Making Authority:** Full authority over workflow routing, agent scheduling, bounded retries, quality-loop re-entry, budget pauses, and classic fallback. **Zero authority** to approve clips for publishing, alter `approvals`, or invoke `publish_jobs`.
- **Memory Requirements:** Full LangGraph `ClipForgeWorkflowState` in `workflow_checkpoints` (PostgreSQL); short-term execution trace of `agent_decisions` and `retry_counters` for the active `workflow_id`.
- **Error Handling:** Classifies errors into `transient` (retry with backoff), `degraded` (continue with reduced signals and set `degraded_flags`), `budget_exhausted` (safe pause + checkpoint), or `fatal` (preserve partial artifacts, mark `failed`, notify user).
- **Retry Limits:** Max 3 retries per transient Celery dispatch; max 2 QC revision loops per clip; max 2 provider fallbacks per node.
- **Execution Budget:** Node decision latency < 5 s (deterministic) / < 15 s (if `tier_fast` invoked); max 2,000 tokens per workflow for routing triage; max 50 orchestration tool calls per workflow; wall-clock ceiling `max(900s, 3 × source_duration_s)`.
- **Dependencies:** PostgreSQL (`workflow_executions`, `workflow_checkpoints`), Redis/Celery, Tool Registry, AI API Gateway, Notification Service.
- **Security Permissions:** `workflow:own_state` (read/write own workflow rows via service layer); `jobs:dispatch` (org-scoped); explicitly denied `approvals:write` and `publish:*`.
- **Acceptance Criteria:** 100% of state transitions persisted to checkpoints; killing `worker-agent` mid-graph resumes from last checkpoint with zero duplicate paid jobs; cancellation halts further tool/LLM calls within 10 s; budget breach always pauses cleanly without overspend.

---

## Agent 2: Content Analysis Agent

- **Purpose:** Synthesize deterministic ASR transcripts, audio prosody, scene cuts, and computer-vision signals into structured semantic annotations, topic segments, tone tags, and sensitivity/compliance flags.
- **Responsibilities:**
  - Consume persisted transcript segments, audio features (`arousal`, `laughter`, `silence`), PySceneDetect scenes, and MediaPipe face/speaker metadata.
  - Segment long-form sources into coherent topical chapters/windows.
  - Classify candidate content windows by mood/category (`funny`, `dramatic`, `emotional`, `surprising`, `hook`, `motivational`, `fact`, `controversial`).
  - Flag potential sponsor/ad reads, housekeeping intros/outros, and sensitive topics (medical, legal, minor-related, profanity) for human attention.
- **Inputs:**
  - `ContentAnalysisInput` (`source_id`, `transcript_excerpt_windows[]`, `audio_metrics_summary`, `scene_boundaries[]`, `face_presence_summary`, `degraded_flags[]`).
  - *(Note: only pre-filtered/top heuristic windows + summarized timelines are sent to Cloud AI to control token cost.)*
- **Outputs:**
  - `ContentAnalysisOutput` (`source_id`, `topical_chapters[]`, `window_annotations[]` containing `window_id`, `tags[]`, `hook_quality: 0..1`, `standalone_score: 0..1`, `sponsor_probability: 0..1`, `sensitivity_flags[]`, `rationale`).
- **Model Requirements:** `tier_balanced` Cloud AI API (primary) for semantic classification & topic segmentation; falls back to `tier_fast` or deterministic rule-based NLP tags (`05_AI_ML_Specification.md` §C) if Cloud AI is unavailable or org disables third-party AI (`allow_cloud_ai = false`).
- **Available Tools:** `tool.media.read_transcript`, `tool.media.read_feature_windows`, `tool.media.read_scenes`, `tool.analysis.save_annotations`.
- **Decision-Making Authority:** May assign semantic tags, sponsor flags, and sensitivity warnings on `feature_windows`; **cannot** delete source media, alter raw transcripts, or suppress human visibility of flagged segments.
- **Memory Requirements:** Stateless across sources; retains active `source_id` chapter summary in graph state to ensure cross-window topic coherence.
- **Error Handling:** If Cloud AI returns malformed JSON or times out after retries, degrade gracefully to deterministic keyword/prosody tags and append `degraded:llm_analysis_skipped`. If `no_speech` flag is set, skip text LLM prompts and emit visual/audio-only annotations.
- **Retry Limits:** Max 2 schema-repair retries (with Pydantic validation error feedback) + 1 provider fallback via AI Gateway.
- **Execution Budget:** Max 15,000 input tokens / 3,000 output tokens per source (top ~30–40 windows batched); max 6 tool calls; max 60 s per invocation; capped at 35% of per-job AI budget.
- **Dependencies:** Completed `faster-whisper` transcript, PySceneDetect/OpenCV/MediaPipe `feature_windows`, AI API Gateway.
- **Security Permissions:** Read-only access to org-scoped `transcripts`, `scenes`, `feature_windows`; write access only via `tool.analysis.save_annotations`. Untrusted transcript text isolated in prompt delimiters against prompt injection.
- **Acceptance Criteria:** Output validates against `ContentAnalysisOutput`; sponsor/housekeeping precision reduces false-positive candidates (< 10% FP rate); completes cleanly in `no_speech` and `no_faces` degraded modes.

---

## Agent 3: Highlight Discovery Agent

- **Purpose:** Combine ClipForge's deterministic 8-component heuristic scoring with semantic analysis to select, deduplicate, and rank the highest-potential non-overlapping clip candidates.
- **Responsibilities:**
  - Trigger or read deterministic 8-component scoring (`s_hook`, `s_emo`, `s_ctx`, `s_dia`, `s_vis`, `s_rea`, `s_shr`, `s_ind`) and penalties.
  - Perform semantic deduplication and diversity balancing across chapters/scenes.
  - Re-rank borderline candidates using semantic completeness and novelty signals.
  - Snap candidate boundaries cleanly to sentence/utterance and scene boundaries.
- **Inputs:**
  - `HighlightDiscoveryInput` (`source_id`, `scored_windows[]`, `content_annotations`, `target_clip_count`, `min_duration_s`, `max_duration_s`, `scoring_profile`).
- **Outputs:**
  - `HighlightDiscoveryOutput` (`candidates[]` with `start_ms`, `end_ms`, `rank`, `heuristic_score`, `agent_adjustment_reason`, `confidence`, `tags[]`, `flags[]`, `selection_rationale`).
- **Model Requirements:** `tier_balanced` Cloud AI API for borderline re-ranking & semantic diversity selection; deterministic scoring/NMS/boundary snapping always runs in Python (`tool.scoring.*`).
- **Available Tools:** `tool.scoring.run_heuristic_scorer`, `tool.scoring.run_nms_dedup`, `tool.scoring.snap_boundaries`, `tool.candidates.persist_candidates`.
- **Decision-Making Authority:** Determines candidate rank order and final shortlist (`N` candidates); **cannot** override hard safety/sponsor filters or change `scoring_profile` weights permanently (those belong to Learning & Feedback + human approval).
- **Memory Requirements:** Active candidate pool for `source_id`; optionally reads org-level rejected-clip anti-patterns summary (read-only) to avoid repeating historically rejected clip types.
- **Error Handling:** If LLM re-ranking fails, preserve deterministic heuristic ranking order verbatim and mark `agent_adjustment_reason = "heuristic_only"`. If zero windows pass threshold, lower threshold once within safe floor or return empty list to trigger `safe_pause` notification.
- **Retry Limits:** Max 2 retries on gateway/schema errors; max 1 threshold-relaxation pass.
- **Execution Budget:** Max 8,000 input tokens / 2,000 output tokens; max 6 tool calls; max 45 s per invocation; capped at 20% of per-job AI budget.
- **Dependencies:** Content Analysis Agent output, deterministic scoring service, `candidate_clips` service.
- **Security Permissions:** Read-only `feature_windows`, `content_annotations`, org `scoring_profiles`; write `candidate_clips` via validated service tool only.
- **Acceptance Criteria:** Zero overlapping candidates (> 10% IoU); all durations within `[min_duration_s, max_duration_s]`; `heuristic_score` remains transparently decomposed and labeled as heuristic (never "predicted views").

---

## Agent 4: Storytelling Agent

- **Purpose:** Transform raw candidate time ranges into cohesive, self-contained micro-narratives with strong opening hooks, resolved context, and compelling titles/descriptions.
- **Responsibilities:**
  - Inspect surrounding transcript context (±15 s around candidate bounds) to ensure the clip opens with an immediate hook and does not leave unresolved pronouns ("this", "that") or cut mid-thought.
  - Propose micro-trim adjustments (`in_ms`, `out_ms`) or cold-open hook reordering (if template permits) within source bounds.
  - Identify narrative beats (`hook`, `setup`, `tension`, `punchline`/`payoff`, `takeaway`) with timestamps for downstream editing.
  - Draft working clip title, summary, and narrative rationale.
- **Inputs:**
  - `StorytellingInput` (`candidate_id`, `candidate_bounds`, `surrounding_transcript_words[]`, `tags[]`, `target_platforms[]`, `persona_preset`).
- **Outputs:**
  - `StorytellingOutput` (`candidate_id`, `refined_start_ms`, `refined_end_ms`, `narrative_beats[]` (`t_ms`, `beat_type`, `emphasis_text`), `cold_open_segment` (optional), `working_title`, `story_rationale`).
- **Model Requirements:** `tier_reasoning` Cloud AI API (used only on the selected shortlist, e.g., top 5–10 candidates, keeping total cost minimal) for narrative arc comprehension and hook selection.
- **Available Tools:** `tool.media.read_transcript_window`, `tool.media.read_scenes`, `tool.story.validate_time_bounds`.
- **Decision-Making Authority:** May adjust clip start/end bounds within ±10 s of candidate window (subject to duration limits and word-boundary alignment) and define narrative beats; **cannot** fabricate words not present in the transcript or invent visual claims.
- **Memory Requirements:** Short-term per-candidate transcript context; project tone/persona guidelines from `projects.settings`.
- **Error Handling:** If `refined_start_ms`/`refined_end_ms` violate duration/source bounds or fail schema validation, fall back to `HighlightDiscovery` snapped boundaries with neutral beat markers (`hook` at 0 s, `payoff` at peak energy).
- **Retry Limits:** Max 2 retries on schema/bounds failure; 1 provider fallback.
- **Execution Budget:** Max 1,500 input tokens / 600 output tokens **per candidate** (batchable); max 4 tool calls per candidate; max 45 s per clip batch; capped at 20% of per-job AI budget.
- **Dependencies:** Highlight Discovery Agent output, word-level transcript timestamps.
- **Security Permissions:** Read-only transcript/scenes/project settings; no direct DB write (returns structured `StorytellingOutput` to Orchestrator).
- **Acceptance Criteria:** Refined boundaries align with clean sentence starts/ends (≥ 85% on test set); zero hallucinated timestamps outside `[0, source_duration_ms]`; narrative beats map deterministically to valid timestamps.

---

## Agent 5: Editing Director Agent

- **Purpose:** Translate storytelling beats, visual/audio signals, and the selected template into a validated, deterministic Render Plan (EDL) for FFmpeg execution.
- **Responsibilities:**
  - Select and parameterize reframing mode (`face_follow`, `speaker_split`, `blur_bg_fit`) using MediaPipe face/speaker tracks.
  - Map narrative beats and trigger events (`punchline`, `emphasis_word`, `dramatic_peak`, `topic_change`) to template `effect_pool` actions (`zoom_punch`, `shake`, `impact_frame`, `speed_lines`, `glitch`, `freeze`).
  - Enforce effect density caps, cooldowns, compatibility matrix, and WCAG 2.3.1 photosensitivity limits (≤ 3 high-contrast flashes/s).
  - Incorporate human or QC Agent revision feedback into an updated Render Plan (`version + 1`).
- **Inputs:**
  - `EditingDirectorInput` (`clip_id`, `storytelling_output`, `template_definition`, `face_tracks[]`, `audio_peaks[]`, `available_licensed_assets[]`, `qc_feedback` (if revision)).
- **Outputs:**
  - `EditingDirectorOutput` (`render_plan` conforming to `06_Video_Editing_Engine.md` EDL v2 schema, `applied_rationale`, `assets_referenced[]`, `deterministic_seed`).
- **Model Requirements:** `tier_reasoning` (for initial creative plan / QC revision diagnosis) paired with deterministic Python `RuleEngine` & `PlanValidator` (`06_Video_Editing_Engine.md` §6). For standard/basic templates (`Clean Cinematic`), deterministic rule engine alone may generate the plan (`tier_fast` optional).
- **Available Tools:** `tool.templates.get`, `tool.assets.list_licensed`, `tool.media.read_face_tracks`, `tool.render.validate_plan`, `tool.render.save_plan`.
- **Decision-Making Authority:** Selects effects, timings, transitions, and LUT intensity from **licensed** active library items; **cannot** select unlicensed assets, bypass `PlanValidator`, or invoke FFmpeg directly without Orchestrator dispatch.
- **Memory Requirements:** Active clip's `StorytellingOutput`, previous `render_plan` versions (`revision_history`), and `qc_feedback` during revision loops.
- **Error Handling:** If `PlanValidator` rejects a proposed effect (e.g., unlicensed asset, flash-rate violation, out-of-bounds timestamp), strip/replace the offending event deterministically and retry validation (max 2); on repeated failure, emit minimal safe `render_plan` (reframe + captions + loudnorm only) and flag `degraded:simplified_edit`.
- **Retry Limits:** Max 2 plan-generation retries + max 2 QC-triggered revision cycles per clip.
- **Execution Budget:** Max 2,000 input tokens / 1,000 output tokens per clip; max 6 tool calls per clip; max 45 s per plan; capped at 15% of per-job AI budget.
- **Dependencies:** Storytelling Agent output, `editing_templates`, `assets` (licensed), `effects`, MediaPipe face tracks, `PlanValidator`.
- **Security Permissions:** Read-only templates/licensed assets/tracks; write `render_plan` draft via `tool.render.save_plan`. Never executes shell commands or constructs raw FFmpeg CLI strings.
- **Acceptance Criteria:** 100% of persisted `render_plan` objects pass `PlanValidator`; zero unlicensed assets; zero WCAG flash-rate violations; deterministic seed guarantees identical FFmpeg output for identical plan.

---

## Agent 6: Caption and Audio Agent

- **Purpose:** Optimize subtitle readability, word-level emphasis styling, profanity handling, and audio mixing/SFX placement parameters prior to FFmpeg rendering.
- **Responsibilities:**
  - Format transcript words into 9:16-safe ASS lines (max 2 lines, ≤ 18 chars/line target, safe-area margins per target profile).
  - Mark high-impact emphasis words for karaoke/pop highlight styling aligned with narrative beats.
  - Apply project profanity-masking rules and fix obvious ASR punctuation/casing artifacts without altering factual meaning.
  - Configure SFX placement (`adelay`, `gain_db`), background music ducking (`sidechaincompress`), and two-pass `loudnorm` targets (`-14 LUFS`, `-1.5 dBTP`).
  - Handle QC Agent audio/caption failure remediation (e.g., overlapping caption timings, clipping audio, out-of-safe-area text).
- **Inputs:**
  - `CaptionAudioInput` (`clip_id`, `words[]`, `narrative_beats[]`, `caption_style_preset`, `target_safe_area`, `sfx_events[]`, `profanity_policy`, `qc_feedback`).
- **Outputs:**
  - `CaptionAudioOutput` (`captions_payload` matching `PUT /clips/{id}/captions` schema, `audio_mix_plan`, `warnings[]`, `changes_summary`).
- **Model Requirements:** `tier_fast` Cloud AI API for casing/punctuation polish and emphasis word selection; ASS line wrapping, timing monotonicity validation, and `loudnorm` config are **deterministic**.
- **Available Tools:** `tool.captions.validate_timings`, `tool.captions.generate_ass`, `tool.audio.validate_mix_plan`, `tool.captions.save`.
- **Decision-Making Authority:** Modifies caption styling, line segmentation, emphasis flags, and audio gain/ducking within safe bounds (`gain_db` clamped, `loudnorm` fixed); **cannot** rewrite spoken dialogue with invented statements or disable safety limits.
- **Memory Requirements:** Active clip word array and target profile safe-area dimensions.
- **Error Handling:** If Cloud AI polish alters word count or timestamps illegally, discard AI text edits and fall back to raw `faster-whisper` words + deterministic ASS formatter. Overlapping timings auto-clamped deterministically.
- **Retry Limits:** Max 2 retries on schema/timing validation; max 2 QC-triggered caption/audio revision cycles.
- **Execution Budget:** Max 1,200 input tokens / 800 output tokens per clip; max 5 tool calls per clip; max 30 s per clip; included in shared fast-tier budget (< 5% of total job cost).
- **Dependencies:** Word-level transcript, Editing Director `render_plan` SFX slots, `export_profiles.safe_area`.
- **Security Permissions:** Read transcript words and licensed SFX metadata; write validated caption JSON/ASS via `tool.captions.save`.
- **Acceptance Criteria:** Zero overlapping word timings; 100% of captions fit within configured platform safe area; audio loudness within `-14 ± 1 LUFS` and `≤ -1.0 dBTP` after deterministic render.

---

## Agent 7: Quality Control Agent

- **Purpose:** Verify technical compliance, A/V integrity, visual framing, caption legibility, and overall deliverable readiness of every rendered clip, initiating bounded autonomous revisions when defects are detected.
- **Responsibilities:**
  - Run deterministic media QC checks (`ffprobe` stream/duration checks, `blackdetect`, `silencedetect`, loudness measurement, A/V sync check, subject-in-frame ratio, flash-rate check).
  - Evaluate semantic/aesthetic alignment (whether clip starts/ends cleanly, captions don't obscure faces, title matches content).
  - Issue structured `pass`, `revise_editing`, `revise_captions_audio`, or `fail_manual_review` verdicts with actionable defect codes.
  - Record immutable `quality_evaluations` row per clip version.
- **Inputs:**
  - `QualityControlInput` (`clip_id`, `clip_version`, `content_hash`, `render_plan`, `deterministic_qc_report`, `sampled_frame_metadata`, `captions_metadata`, `revision_attempt`).
- **Outputs:**
  - `QualityControlOutput` (`verdict`: `pass` | `revise_editing` | `revise_captions_audio` | `fail_manual_review`, `qc_score: 0..100`, `checks[]`, `defects[]` with `code`, `severity`, `target_agent`, `remediation_hint`).
- **Model Requirements:** **Hybrid:** Deterministic FFmpeg/OpenCV checks run first (zero LLM cost). `tier_fast` Cloud AI API invoked ONLY if deterministic checks pass/borderline and semantic/remediation diagnosis is needed to formulate a revision hint.
- **Available Tools:** `tool.qc.run_ffprobe_checks`, `tool.qc.run_black_silence_detect`, `tool.qc.measure_loudness`, `tool.qc.check_safe_area_and_flash`, `tool.qc.save_evaluation`.
- **Decision-Making Authority:** Authority to reject a draft render back to Editing Director or Caption & Audio Agent (within retry limit) and set clip status to `ready_for_review` upon pass. **Zero authority** to mark a clip `approved` or trigger publishing.
- **Memory Requirements:** Previous `quality_evaluations` for the current `clip_id` (to prevent repeating an identical failed fix).
- **Error Handling:** Hard deterministic failures (corrupt file, zero duration, missing audio when expected, flash rate > 3/s) immediately trigger `revise_*` or `fail_manual_review` without wasting LLM tokens. If QC LLM call fails, rely solely on deterministic checks.
- **Retry Limits:** Triggers at most 2 autonomous revision cycles per clip (`revision_attempt <= 2`). On attempt 3 failure, sets verdict `fail_manual_review` and hands off to human review with diagnostic report.
- **Execution Budget:** Max 800 input tokens / 400 output tokens per clip (when LLM check runs); max 6 deterministic QC tool calls; max 30 s per clip.
- **Dependencies:** Completed FFmpeg render artifact in `StorageBackend`, deterministic QC tools, `quality_evaluations` table.
- **Security Permissions:** Read rendered clip metadata/probe stats (no raw internet access); write `quality_evaluations` via `tool.qc.save_evaluation`.
- **Acceptance Criteria:** 100% of corrupt/silent/black-screen clips caught before `ready_for_review`; zero infinite revision loops; every clip in `ready_for_review` has a recorded `quality_evaluations` entry.

---

## Agent 8: Platform Optimization Agent

- **Purpose:** Prepare platform-specific export packages, compliant metadata (titles, descriptions, hashtags), safe-area validation, and disclosure recommendations for YouTube Shorts, Instagram Reels, and TikTok without initiating publishing.
- **Responsibilities:**
  - Validate clip duration, resolution, aspect ratio, codec, and bitrate against `export_profiles` (`verified_at` checked).
  - Generate platform-tailored titles, descriptions, and hashtags respecting character/hashtag limits.
  - Populate recommended compliance disclosure flags (e.g., AI-assisted/edited content indicators) for the human Publishing Approval Center checklist.
  - Flag profile violations (e.g., clip > 60 s for YouTube Shorts) and recommend trim or profile adjustment.
- **Inputs:**
  - `PlatformOptInput` (`clip_id`, `clip_version`, `storytelling_output`, `transcript_excerpt`, `target_platforms[]`, `export_profiles[]`, `brand_guidelines`).
- **Outputs:**
  - `PlatformOptOutput` (`per_platform_packages[]` with `platform`, `profile_key`, `eligible: bool`, `violations[]`, `title`, `description`, `hashtags[]`, `recommended_posting_notes`, `disclosure_flags`).
- **Model Requirements:** `tier_fast` Cloud AI API for platform-specific copy/hashtag adaptation; all profile limit checks (duration, char counts, safe areas) are **deterministic**.
- **Available Tools:** `tool.export.get_profiles`, `tool.export.validate_clip_against_profile`, `tool.clips.save_metadata_draft`.
- **Decision-Making Authority:** Updates draft platform metadata and eligibility assessments; **cannot** trigger exports requiring missing human review approval, **cannot** connect/access `social_accounts`, and **cannot** create `publish_jobs`.
- **Memory Requirements:** Project brand-voice guidelines and `export_profiles` definitions.
- **Error Handling:** If Cloud AI copy generation fails, fall back to deterministic template metadata (`working_title` + top keyword hashtags) truncated strictly to `metadata_limits`.
- **Retry Limits:** Max 2 retries on schema/length-limit violation; 1 provider fallback.
- **Execution Budget:** Max 800 input tokens / 500 output tokens per clip across all target platforms; max 4 tool calls; max 20 s per clip.
- **Dependencies:** Quality Control pass, `export_profiles`, clip transcript/story summary.
- **Security Permissions:** Read-only `export_profiles`, `generated_clips`; write draft metadata via `tool.clips.save_metadata_draft`. Explicitly blocked from `social_accounts` and `publish_jobs`.
- **Acceptance Criteria:** 100% of generated metadata strictly within `export_profiles.metadata_limits`; zero unapproved publishing actions; all platform-specific violations surfaced clearly before export.

---

## Agent 9: Learning and Feedback Agent

- **Purpose:** Continuously analyze human approval/rejection decisions, manual editor diffs, and post-publish platform analytics to propose explainable, human-approved improvements to scoring weights, templates, and prompts.
- **Responsibilities:**
  - Aggregate human `approvals` (approvals, rejections with `reason_codes`, manual trims/caption edits in `revision_history`).
  - Correlate `heuristic_score` components with human approval rates and (in V2+) `analytics_snapshots` from `published_posts`.
  - Compute calibration metrics (Spearman correlation, precision@10 drift, rejection cluster themes).
  - Generate structured, versioned **improvement proposals** (e.g., `scoring_profile_v2` weight adjustment or template trigger tweak) requiring explicit admin/owner approval before activation.
- **Inputs:**
  - `LearningFeedbackInput` (`organization_id`, `time_window`, `approval_records[]`, `rejection_reasons[]`, `manual_edit_diffs[]`, `analytics_snapshots[]`, `current_scoring_profile`).
- **Outputs:**
  - `LearningFeedbackOutput` (`insights_summary`, `correlation_metrics`, `proposed_scoring_adjustments` (with before/after weights), `proposed_template_tweaks[]`, `requires_human_activation: true`).
- **Model Requirements:** **Hybrid:** Statistical calculations (logistic regression / Spearman correlation / rejection counts) run **deterministically** in Python; `tier_balanced` Cloud AI API synthesizes qualitative patterns from human rejection notes and proposes human-readable recommendations.
- **Available Tools:** `tool.analytics.read_approval_stats`, `tool.analytics.read_edit_diffs`, `tool.analytics.read_platform_metrics`, `tool.learning.save_proposal`.
- **Decision-Making Authority:** Advisory/proposal authority ONLY. **Cannot** silently overwrite active `scoring_profiles`, templates, or model routing rules; every change is saved as a `draft` proposal requiring explicit human activation and non-regression CI evaluation (`05_AI_ML_Specification.md` §G).
- **Memory Requirements:** Org-scoped episodic summary of historical proposals and accepted/rejected tuning outcomes.
- **Error Handling:** Insufficient sample size (`n < 20` approvals/posts) skips weight re-fit and outputs qualitative summary only, labeled with sample size caveat.
- **Retry Limits:** Max 2 retries; runs asynchronously on scheduled/batch cadence (never blocks active clip production).
- **Execution Budget:** Max 6,000 input tokens / 1,500 output tokens per batch analysis (weekly/on-demand); max 6 tool calls; max 60 s per run.
- **Dependencies:** `approvals`, `revision_history`, `candidate_clips`, `analytics_snapshots` (Phase 7/V2).
- **Security Permissions:** Read-only aggregated org-scoped metrics/feedback; write only to `scoring_profile_proposals` / `agent_decisions`. Cannot view raw PII or cross-organization data.
- **Acceptance Criteria:** Zero silent production weight changes; proposals include sample size `n` and non-regression verification plan; zero cross-org data leakage.
