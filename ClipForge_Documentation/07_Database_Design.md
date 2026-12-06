# 07 Database Design — ClipForge (PostgreSQL 16)

**Document version:** 2.0.0  
**Conventions:** UUID PKs (`gen_random_uuid()`), `timestamptz`, `created_at/updated_at`, soft delete (`deleted_at`) on user content, enums via CHECK, all tenant tables carry `organization_id`. Migrations via Alembic (`0001_initial_core` + `0002_agentic_platform`). Extensions: `pgcrypto`, `citext`, `pg_trgm`.

> **Design rule (Zero Duplication):** Existing v1.1 tables (`processing_jobs`, `candidate_clips`, `generated_clips`, `approvals`, `publish_jobs`, `audit_logs`) are preserved and extended rather than duplicated.

---

## 1. Relationship Overview
See `diagrams/database_relationships.mmd`.

---

## 2. Existing Core Schema Evaluation & v2.0 Extensions

| Requirement (Section 9) | Table / Strategy | Relationship to Existing v1.1 Schema |
|---|---|---|
| Agent definitions | `agent_definitions` | **New** registry of the 9 agents, versions, complexity tiers, schemas, tool allow-lists |
| Workflow executions | `workflow_executions` | **New** LangGraph run state per `video_sources` / `projects`, budget & autonomy limits |
| Workflow checkpoints | `workflow_checkpoints` | **New** LangGraph persistent state snapshots (`thread_id = workflow_id`) |
| Agent executions | `agent_executions` | **New** individual agent node invocations inside a workflow |
| Agent tasks | `agent_tasks` | **New** delegated subtasks bridging agents to deterministic `processing_jobs` |
| Agent decisions | `agent_decisions` | **New** validated Pydantic decision outputs, rationale, schema version |
| Tool executions | `tool_executions` | **New** Tool Registry call audit, idempotency, permission check, latency |
| Model usage | `model_usage` | **New** AI Gateway call log (provider, model, tier, cache hit, latency, status) |
| Token consumption | `token_consumption` | **New** granular prompt/completion/cached/reasoning token ledger per `model_usage` |
| Cost records | `cost_records` | **New** estimated/actual USD cost & budget reservation ledger + `provider_rate_cards` |
| Quality evaluations | `quality_evaluations` | **New** deterministic + QC Agent evaluation per clip version (`content_hash`) |
| Revision history | `revision_history` | **New** complements `generated_clips.parent_version_id` with trigger source (QC vs human) & EDL diff |
| Human approvals | `approvals` (extended) | **Reused & hardened:** adds `actor_type = 'human'`, `destination_platform`, `social_account_id`, material-change invalidation trigger |
| Publishing attempts | `publishing_attempts` | **New** per-attempt API log under existing `publish_jobs` (no duplication of job queue) |

---

## 3. Core Schema Baseline (Migration `0001` — Preserved from v1.1.0)
All v1.1.0 core tables remain intact:
- **Identity & tenancy:** `users`, `refresh_tokens`, `organizations` (extended with `settings` holding `allow_cloud_ai`, `cloud_ai_data_policy`, `monthly_ai_budget_usd`), `org_members`, `projects`.
- **Storage & sources:** `assets`, `video_sources`, `upload_sessions`, `processing_jobs` (extended with optional `workflow_id`, `agent_task_id`).
- **Analysis outputs:** `transcripts`, `speakers`, `transcript_segments`, `transcript_words`, `scenes`, `feature_windows`.
- **Templates & profiles:** `editing_templates`, `effects`, `export_profiles`.
- **Clips & exports:** `candidate_clips`, `generated_clips`, `captions`, `exports`.
- **Publishing & platform:** `social_accounts`, `publish_jobs`, `published_posts`, `analytics_snapshots`, `notifications`, `audit_logs` (append-only trigger preserved).

---

## 4. Agentic & Governance Migration `0002` (SQL)

```sql
-- ============================================================
-- Migration 0002: Hybrid Multi-Agent Orchestration, AI Gateway,
-- Cost Governance, QC Loops, and Hardened Human Publish Gate
-- ============================================================

-- ===== 1. Agent Definitions =====
CREATE TABLE agent_definitions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_key text NOT NULL,                  -- 'orchestrator', 'content_analysis', ...
  version int NOT NULL DEFAULT 1,
  display_name text NOT NULL,
  default_complexity_tier text NOT NULL
    CHECK (default_complexity_tier IN ('deterministic','tier_fast','tier_balanced','tier_reasoning')),
  allowed_tools text[] NOT NULL DEFAULT '{}',
  default_limits jsonb NOT NULL DEFAULT '{}'::jsonb, -- max_tokens, max_tool_calls, timeout_s, max_retries
  output_schema_version text NOT NULL,
  is_active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (agent_key, version)
);

-- ===== 2. Workflow Executions & LangGraph Checkpoints =====
CREATE TABLE workflow_executions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  source_id uuid NOT NULL REFERENCES video_sources(id) ON DELETE CASCADE,
  execution_mode text NOT NULL DEFAULT 'agentic'
    CHECK (execution_mode IN ('agentic','classic_fallback')),
  status text NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued','running','waiting_worker','paused_budget','paused_human','cancelling','cancelled','completed','failed')),
  current_node text NOT NULL DEFAULT 'initialize_workflow',
  budget_policy jsonb NOT NULL,             -- max_cost_usd, max_tokens, max_tool_calls, max_wall_clock_s, per_agent_caps
  spent_cost_usd numeric(12,6) NOT NULL DEFAULT 0,
  spent_tokens bigint NOT NULL DEFAULT 0,
  tool_calls_used int NOT NULL DEFAULT 0,
  cancel_requested boolean NOT NULL DEFAULT false,
  degraded_flags text[] NOT NULL DEFAULT '{}',
  error_code text,
  error_message text,
  idempotency_key text,
  created_by uuid NOT NULL REFERENCES users(id),
  started_at timestamptz,
  paused_at timestamptz,
  finished_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_workflows_idem ON workflow_executions(organization_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX ix_workflows_org_status ON workflow_executions(organization_id, status, created_at DESC);
CREATE INDEX ix_workflows_source ON workflow_executions(source_id);

CREATE TABLE workflow_checkpoints (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workflow_id uuid NOT NULL REFERENCES workflow_executions(id) ON DELETE CASCADE,
  checkpoint_ns text NOT NULL DEFAULT '',
  checkpoint_id text NOT NULL,
  parent_checkpoint_id text,
  node_name text NOT NULL,
  state_json jsonb NOT NULL,
  channel_versions jsonb NOT NULL DEFAULT '{}'::jsonb,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (workflow_id, checkpoint_ns, checkpoint_id)
);
CREATE INDEX ix_checkpoints_wf_latest ON workflow_checkpoints(workflow_id, created_at DESC);

-- ===== 3. Agent Executions, Tasks, Decisions & Tool Calls =====
CREATE TABLE agent_executions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  workflow_id uuid NOT NULL REFERENCES workflow_executions(id) ON DELETE CASCADE,
  agent_definition_id uuid NOT NULL REFERENCES agent_definitions(id),
  node_name text NOT NULL,
  attempt int NOT NULL DEFAULT 1,
  status text NOT NULL DEFAULT 'running'
    CHECK (status IN ('running','succeeded','degraded','failed','cancelled')),
  input_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
  error_code text,
  error_message text,
  duration_ms int,
  started_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);
CREATE INDEX ix_agent_exec_wf ON agent_executions(workflow_id, started_at);

CREATE TABLE agent_tasks (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  workflow_id uuid NOT NULL REFERENCES workflow_executions(id) ON DELETE CASCADE,
  agent_execution_id uuid REFERENCES agent_executions(id) ON DELETE SET NULL,
  clip_id uuid REFERENCES generated_clips(id) ON DELETE CASCADE,
  task_type text NOT NULL,                  -- 'transcribe', 'analyze_cv', 'render_clip', 'qc_probe', 'story_batch'
  processing_job_id uuid REFERENCES processing_jobs(id) ON DELETE SET NULL,
  idempotency_key text NOT NULL,
  status text NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','dispatched','succeeded','failed','cancelled')),
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  result_summary jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (workflow_id, idempotency_key)
);
CREATE INDEX ix_agent_tasks_wf ON agent_tasks(workflow_id, status);

ALTER TABLE processing_jobs
  ADD COLUMN IF NOT EXISTS workflow_id uuid REFERENCES workflow_executions(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS agent_task_id uuid REFERENCES agent_tasks(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS ix_jobs_workflow ON processing_jobs(workflow_id) WHERE workflow_id IS NOT NULL;

CREATE TABLE agent_decisions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  workflow_id uuid NOT NULL REFERENCES workflow_executions(id) ON DELETE CASCADE,
  agent_execution_id uuid NOT NULL REFERENCES agent_executions(id) ON DELETE CASCADE,
  entity_type text NOT NULL,                -- 'source', 'candidate', 'clip', 'workflow'
  entity_id uuid,
  decision_type text NOT NULL,              -- 'route', 'content_tags', 'highlight_rank', 'story_arc', 'render_plan', 'qc_verdict', 'platform_opt', 'tuning_proposal'
  schema_version text NOT NULL,
  structured_output jsonb NOT NULL,
  rationale text,
  confidence numeric(4,3),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_decisions_wf ON agent_decisions(workflow_id, created_at);
CREATE INDEX ix_decisions_entity ON agent_decisions(entity_type, entity_id);

CREATE TABLE tool_executions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  workflow_id uuid NOT NULL REFERENCES workflow_executions(id) ON DELETE CASCADE,
  agent_execution_id uuid NOT NULL REFERENCES agent_executions(id) ON DELETE CASCADE,
  tool_id text NOT NULL,
  idempotency_key text NOT NULL,
  permission_granted boolean NOT NULL,
  args_hash char(64) NOT NULL,
  status text NOT NULL CHECK (status IN ('succeeded','denied','validation_error','failed','timeout')),
  latency_ms int,
  error_code text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_tool_exec_wf ON tool_executions(workflow_id, created_at);
CREATE UNIQUE INDEX ux_tool_exec_idem ON tool_executions(workflow_id, idempotency_key) WHERE status = 'succeeded';

-- ===== 4. AI Gateway: Model Usage, Tokens & Cost Governance =====
CREATE TABLE provider_rate_cards (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  provider text NOT NULL,
  model_name text NOT NULL,
  complexity_tier text NOT NULL CHECK (complexity_tier IN ('tier_fast','tier_balanced','tier_reasoning')),
  input_usd_per_1m numeric(10,6),           -- NULL until verified; 0 only for verified free-tier allowance
  cached_input_usd_per_1m numeric(10,6),
  output_usd_per_1m numeric(10,6),
  is_free_allowance boolean NOT NULL DEFAULT false,
  allows_provider_training boolean NOT NULL DEFAULT false,
  verified_at date,
  is_active boolean NOT NULL DEFAULT true,
  UNIQUE (provider, model_name)
);

CREATE TABLE model_usage (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  workflow_id uuid REFERENCES workflow_executions(id) ON DELETE SET NULL,
  agent_execution_id uuid REFERENCES agent_executions(id) ON DELETE SET NULL,
  provider text NOT NULL,
  model_name text NOT NULL,
  complexity_tier text NOT NULL CHECK (complexity_tier IN ('tier_fast','tier_balanced','tier_reasoning')),
  request_hash char(64) NOT NULL,
  cache_hit boolean NOT NULL DEFAULT false,
  fallback_used boolean NOT NULL DEFAULT false,
  status text NOT NULL CHECK (status IN ('succeeded','rate_limited','timeout','provider_error','schema_error','budget_blocked')),
  latency_ms int,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_model_usage_org_time ON model_usage(organization_id, created_at DESC);
CREATE INDEX ix_model_usage_wf ON model_usage(workflow_id);

CREATE TABLE token_consumption (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  model_usage_id uuid NOT NULL UNIQUE REFERENCES model_usage(id) ON DELETE CASCADE,
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  workflow_id uuid REFERENCES workflow_executions(id) ON DELETE SET NULL,
  prompt_tokens int NOT NULL DEFAULT 0 CHECK (prompt_tokens >= 0),
  cached_tokens int NOT NULL DEFAULT 0 CHECK (cached_tokens >= 0),
  completion_tokens int NOT NULL DEFAULT 0 CHECK (completion_tokens >= 0),
  total_tokens int GENERATED ALWAYS AS (prompt_tokens + completion_tokens) STORED,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_tokens_org_time ON token_consumption(organization_id, created_at DESC);
CREATE INDEX ix_tokens_wf ON token_consumption(workflow_id);

CREATE TABLE cost_records (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  workflow_id uuid REFERENCES workflow_executions(id) ON DELETE SET NULL,
  model_usage_id uuid REFERENCES model_usage(id) ON DELETE SET NULL,
  cost_type text NOT NULL CHECK (cost_type IN ('reservation','settlement','refund','adjustment')),
  estimated_cost_usd numeric(12,6) NOT NULL DEFAULT 0,
  rate_card_verified_at date,
  currency char(3) NOT NULL DEFAULT 'USD',
  notes text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_cost_org_time ON cost_records(organization_id, created_at DESC);
CREATE INDEX ix_cost_wf ON cost_records(workflow_id);

-- ===== 5. Quality Control & Clip Revision History =====
CREATE TABLE quality_evaluations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  workflow_id uuid REFERENCES workflow_executions(id) ON DELETE SET NULL,
  clip_id uuid NOT NULL REFERENCES generated_clips(id) ON DELETE CASCADE,
  clip_version int NOT NULL,
  content_hash char(64) NOT NULL,
  revision_attempt int NOT NULL DEFAULT 0,
  verdict text NOT NULL CHECK (verdict IN ('pass','revise_editing','revise_captions_audio','fail_manual_review')),
  qc_score numeric(5,2) CHECK (qc_score BETWEEN 0 AND 100),
  deterministic_checks jsonb NOT NULL,      -- ffprobe, blackdetect, silencedetect, loudnorm, flash_rate
  defects jsonb NOT NULL DEFAULT '[]'::jsonb,
  evaluated_by text NOT NULL DEFAULT 'quality_control_agent',
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_qc_clip_ver ON quality_evaluations(clip_id, clip_version DESC);

CREATE TABLE revision_history (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  clip_id uuid NOT NULL REFERENCES generated_clips(id) ON DELETE CASCADE,
  from_version int,
  to_version int NOT NULL,
  previous_content_hash char(64),
  new_content_hash char(64),
  triggered_by_type text NOT NULL CHECK (triggered_by_type IN ('human','qc_agent','editing_director_agent','caption_audio_agent')),
  triggered_by_user_id uuid REFERENCES users(id),
  workflow_id uuid REFERENCES workflow_executions(id) ON DELETE SET NULL,
  reason text NOT NULL,
  edl_diff jsonb NOT NULL DEFAULT '{}'::jsonb,
  invalidated_approval_count int NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_rev_clip ON revision_history(clip_id, to_version DESC);

-- ===== 6. Hardened Human Approvals & Publishing Attempts =====
ALTER TABLE approvals
  ADD COLUMN IF NOT EXISTS actor_type text NOT NULL DEFAULT 'human' CHECK (actor_type = 'human'),
  ADD COLUMN IF NOT EXISTS destination_platform text CHECK (destination_platform IN ('youtube','instagram','tiktok')),
  ADD COLUMN IF NOT EXISTS social_account_id uuid REFERENCES social_accounts(id);

-- Any material change to generated_clips (content_hash, start_ms, end_ms, storage_key)
-- automatically revokes active approvals for that clip!
CREATE OR REPLACE FUNCTION invalidate_approvals_on_clip_change() RETURNS trigger AS $$
BEGIN
  IF (OLD.content_hash IS DISTINCT FROM NEW.content_hash)
     OR (OLD.start_ms IS DISTINCT FROM NEW.start_ms)
     OR (OLD.end_ms IS DISTINCT FROM NEW.end_ms)
     OR (OLD.storage_key IS DISTINCT FROM NEW.storage_key) THEN
    UPDATE approvals
      SET revoked_at = now()
      WHERE clip_id = NEW.id AND revoked_at IS NULL;
  END IF;
  RETURN NEW;
END; $$ LANGUAGE plpgsql;

CREATE TRIGGER trg_clip_change_invalidates_approval
  AFTER UPDATE ON generated_clips
  FOR EACH ROW EXECUTE FUNCTION invalidate_approvals_on_clip_change();

-- Hardened Publish Gate: requires HUMAN actor, non-revoked publish approval,
-- exact content_hash match, AND matching destination social_account_id!
CREATE OR REPLACE FUNCTION enforce_publish_approval() RETURNS trigger AS $$
DECLARE ok boolean;
BEGIN
  SELECT EXISTS (
    SELECT 1 FROM approvals a
    JOIN exports e ON e.id = NEW.export_id
    JOIN generated_clips c ON c.id = e.clip_id
    JOIN social_accounts sa ON sa.id = NEW.social_account_id
    WHERE a.id = NEW.approval_id
      AND a.actor_type = 'human'
      AND a.decision = 'approved'
      AND a.stage = 'publish'
      AND a.revoked_at IS NULL
      AND a.clip_id = c.id
      AND a.content_hash = c.content_hash
      AND (a.social_account_id = NEW.social_account_id)
      AND (a.destination_platform = sa.platform)
  ) INTO ok;
  IF NOT ok THEN
    RAISE EXCEPTION 'publish blocked: requires non-revoked human publish-stage approval bound to exact clip hash and destination';
  END IF;
  RETURN NEW;
END; $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_publish_gate ON publish_jobs;
CREATE TRIGGER trg_publish_gate BEFORE INSERT ON publish_jobs
  FOR EACH ROW EXECUTE FUNCTION enforce_publish_approval();

CREATE TABLE publishing_attempts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  publish_job_id uuid NOT NULL REFERENCES publish_jobs(id) ON DELETE CASCADE,
  attempt_number int NOT NULL,
  status text NOT NULL CHECK (status IN ('uploading','succeeded','transient_error','quota_exceeded','auth_error','rejected')),
  http_status int,
  external_request_id text,
  error_code text,
  error_message text,
  duration_ms int,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (publish_job_id, attempt_number)
);
CREATE INDEX ix_pub_attempts_job ON publishing_attempts(publish_job_id, attempt_number DESC);
```

---

## 5. Retention Policies & Audit Requirements
- **`workflow_checkpoints` & `agent_decisions`:** Retained 90 days after workflow completion (or deleted with source/org deletion); latest checkpoint summary retained while clips exist.
- **`model_usage`, `token_consumption`, `cost_records`:** Retained ≥ 1 year for financial/quota auditing (org identifiers anonymized on account deletion).
- **`quality_evaluations` & `revision_history`:** Retained for the lifetime of `generated_clips`.
- **`approvals` & `audit_logs`:** `audit_logs` remains append-only (≥ 1 year). `approvals` never deleted while `published_posts` exist; `actor_type` is permanently locked to `'human'`.
- **RBAC at DB Layer:** Application DB role has no `ALTER TABLE` or `DISABLE TRIGGER` privileges, preventing runtime bypass of `trg_audit_immutable`, `trg_clip_change_invalidates_approval`, or `trg_publish_gate`.
