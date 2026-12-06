# 08 API Specification — ClipForge (REST, v1)

**Document version:** 2.0.0  
**Base:** `https://{host}/api/v1`. JSON UTF-8. Timestamps ISO 8601 UTC. IDs UUID.  
**Tags:** `[MVP]` · `[AGENTIC]` · `[V2]`

---

## 1. Conventions & Human-Actor Enforcement
- **Auth:** `Authorization: Bearer <access_jwt>` (15 min) for human users; refresh via httpOnly cookie on `/auth/refresh`. Cross-org access returns `404`.
- **Human-Only Guard (`human_only`):** Approval and publishing endpoints verify JWT `actor_type == 'human'` and reject any internal service/agent token with `403 agent_approval_forbidden`.
- **Idempotency:** `Idempotency-Key` header required on workflow-creating and job-creating POSTs.
- **Realtime SSE (`GET /events`):** Streams `workflow.started`, `workflow.node_changed`, `workflow.paused_budget`, `workflow.paused_human`, `agent.completed`, `qc.evaluated`, `job.progress`, `clip.ready`, `budget.warning`, `notification.new`.

---

## 2. Preserved v1.1 Endpoints (1–70)
Endpoints `1`–`70` from v1.1.0 (Auth, Me, Projects, Sources/Uploads, Jobs, Transcripts, Analysis, Candidates, Clips, Captions, Effects/Templates, Approvals, Exports, Publishing, Analytics, Notifications, Health) are **preserved for backward compatibility**.
- `POST /sources/{id}/process` accepts `execution_mode: "agentic" | "classic_fallback"` (defaults to `"agentic"` when Cloud AI is enabled for the org).
- `POST /clips/{id}/approve` is hardened (see §3.10) to require `destination_platform` / `social_account_id` for `stage='publish'` and enforce `human_only`.

---

## 3. New & Extended Agentic Endpoints (71–90)

| # | Method | URL | Auth / Role | Rate | Tier | Purpose |
|---|---|---|---|---|---|---|
| **Workflows (LangGraph Orchestration)** |
| 71 | POST | `/sources/{id}/workflows` | `editor+` | 20/min | AGENTIC | Create autonomous workflow with budget policy |
| 72 | GET | `/workflows` | `viewer+` | default | AGENTIC | List workflows (filter by `status`, `source_id`, `mode`) |
| 73 | GET | `/workflows/{id}` | `viewer+` | default | AGENTIC | Workflow status, current node, budget spent, degraded flags |
| 74 | POST | `/workflows/{id}/cancel` | `editor+` | 20/min | AGENTIC | Request safe workflow cancellation |
| 75 | POST | `/workflows/{id}/resume` | `editor+` | 20/min | AGENTIC | Resume paused workflow (e.g., after budget increase or classic fallback) |
| **Agent Monitoring & Activity** |
| 76 | GET | `/workflows/{id}/executions` | `viewer+` | default | AGENTIC | List `agent_executions` and node timing per workflow |
| 77 | GET | `/agents/executions/{execution_id}` | `viewer+` | default | AGENTIC | Inspect single agent execution + structured `agent_decisions` |
| 78 | GET | `/workflows/{id}/logs` | `viewer+` | default | AGENTIC | Unified agent activity, decision, and tool execution log |
| 79 | GET | `/workflows/{id}/tasks` | `viewer+` | default | AGENTIC | List delegated `agent_tasks` and linked `processing_jobs` |
| 80 | GET | `/tasks/{task_id}` | `viewer+` | default | AGENTIC | Detailed status of a delegated agent/worker task |
| **Cost, Token Usage & Budgets** |
| 81 | GET | `/usage/costs` | `viewer+` | default | AGENTIC | Org cost, token consumption, cache hit rate, provider breakdown |
| 82 | GET | `/workflows/{id}/usage` | `viewer+` | default | AGENTIC | Per-workflow & per-agent token/cost breakdown |
| 83 | GET | `/orgs/budgets` | `admin+` | default | AGENTIC | View org AI budget caps & active policy |
| 84 | PATCH | `/orgs/budgets` | `admin+` | 10/min | AGENTIC | Update org/default job AI budget limits & Cloud AI privacy policy |
| **Clip Revisions, Quality Control & Publishing Eligibility** |
| 85 | POST | `/clips/{id}/revise` | `editor+` | 20/min | AGENTIC | Request agent-assisted or manual clip revision (creates `n+1`, clears approval) |
| 86 | GET | `/clips/{id}/revisions` | `viewer+` | default | AGENTIC | Retrieve `revision_history` lineage and EDL diffs |
| 87 | GET | `/clips/{id}/evaluations` | `viewer+` | default | AGENTIC | Retrieve `quality_evaluations` (deterministic + QC Agent checks) |
| 88 | POST | `/clips/{id}/evaluate` | `editor+` | 20/min | AGENTIC | Re-run deterministic + QC Agent evaluation on current clip version |
| 89 | GET | `/clips/{id}/publishing-eligibility` | `viewer+` | default | AGENTIC | Check review/publish approval, `content_hash` currency, QC pass, profile limits |
| 90 | GET | `/exports/{id}/publishing-eligibility` | `viewer+` | default | AGENTIC | Verify export readiness & valid human publish-stage approval for destination |

---

## 4. Detailed Schemas & Validation Rules

### 4.1 `POST /sources/{id}/workflows` (Endpoint 71)
**Request:**
```json
{
  "execution_mode": "agentic",
  "settings": {
    "clip_count": 8,
    "min_duration_s": 15,
    "max_duration_s": 60,
    "template_id": "tpl_hype_anime_v1",
    "target_platforms": ["youtube_shorts", "tiktok"],
    "scoring_profile": "default_v1"
  },
  "budget_policy": {
    "max_cost_usd": 0.50,
    "max_tokens": 60000,
    "max_tool_calls": 120,
    "max_qc_revisions_per_clip": 2
  }
}
```
**Validation:** Source must be `ready`; `budget_policy` cannot exceed org `max_job_budget_usd`; `1 <= clip_count <= 30`; `Idempotency-Key` honored.  
**Response `202 Accepted`:**
```json
{"workflow_id":"…","source_id":"…","execution_mode":"agentic","status":"queued","current_node":"initialize_workflow"}
```
**Errors:** `409 source_not_ready`, `409 workflow_already_running`, `422 budget_exceeds_org_limit`.

### 4.2 `GET /workflows/{id}` (Endpoint 73)
**Response `200 OK`:**
```json
{
  "id": "…",
  "source_id": "…",
  "execution_mode": "agentic",
  "status": "running",
  "current_node": "editing_director",
  "budget": {
    "max_cost_usd": 0.50,
    "spent_cost_usd": 0.084,
    "max_tokens": 60000,
    "spent_tokens": 18420,
    "tool_calls_used": 19,
    "max_tool_calls": 120
  },
  "degraded_flags": [],
  "cancel_requested": false,
  "started_at": "2026-12-06T09:00:00Z",
  "finished_at": null
}
```

### 4.3 `POST /workflows/{id}/cancel` (Endpoint 74) & `POST /workflows/{id}/resume` (Endpoint 75)
- **Cancel:** Sets `cancel_requested = true`, revokes pending Celery subtasks, returns `202 {"id":"…","status":"cancelling"}`. Idempotent if already `cancelled`.
- **Resume Request:** `{"action": "increase_budget" | "switch_to_classic" | "continue", "new_max_cost_usd": 1.00, "new_max_tokens": 100000}` → `200 {"id":"…","status":"running","current_node":"…"}`. Fails `409` if workflow is `completed` or `cancelled`.

### 4.4 `GET /workflows/{id}/executions` (76) & `GET /workflows/{id}/logs` (78)
Returns chronological list of `agent_executions`, `agent_decisions` (sanitized rationale + structured JSON), and `tool_executions` (tool ID, permission status, latency, error code—never raw secrets or full prompt text if sensitive).

### 4.5 `GET /workflows/{id}/tasks` (79) & `GET /tasks/{task_id}` (80)
Returns `agent_tasks` mapped to underlying `processing_jobs` (`ingest`, `transcribe`, `analyze`, `render`), progress percentage, and retry attempt count.

### 4.6 `GET /usage/costs` (81) & `GET /workflows/{id}/usage` (82)
**Response `200 OK`:**
```json
{
  "period": {"from": "2026-12-01T00:00:00Z", "to": "2026-12-06T23:59:59Z"},
  "totals": {
    "requests": 142,
    "cache_hits": 38,
    "prompt_tokens": 210400,
    "cached_tokens": 54000,
    "completion_tokens": 41200,
    "estimated_cost_usd": 0.412,
    "cost_note": "Estimated using configured provider_rate_cards; verified_at checked per provider."
  },
  "by_agent": [
    {"agent_key": "content_analysis", "requests": 12, "total_tokens": 98000, "estimated_cost_usd": 0.165}
  ],
  "by_tier": [
    {"complexity_tier": "tier_fast", "requests": 80, "total_tokens": 52000}
  ]
}
```

### 4.7 `POST /clips/{id}/revise` (85) & `GET /clips/{id}/revisions` (86)
**Request (`revise`):**
```json
{"mode": "agent_guided", "instruction": "Tighten the opening 2 seconds and reduce shake intensity", "target_agents": ["storytelling","editing_director"]}
```
Validation: Checks org budget & concurrency; creates revision task; any resulting re-render produces `version = n + 1`, writes `revision_history`, and **automatically revokes prior approvals**. `202 Accepted {"task_id":"…","clip_id":"…"}`.

### 4.8 `GET /clips/{id}/evaluations` (87) & `POST /clips/{id}/evaluate` (88)
Returns `quality_evaluations` (`verdict`, `qc_score`, `deterministic_checks` (`duration_ok`, `audio_present`, `lufs`, `black_frames`, `flash_rate_per_s`), and `defects[]`).

### 4.9 Human Approval & Rejection (`48`, `49` Hardened)
- **`POST /clips/{id}/approve` (`reviewer+`, `human_only`):**
  ```json
  {
    "content_hash": "ab12…",
    "stage": "publish",
    "destination_platform": "youtube",
    "social_account_id": "uuid",
    "notes": "Verified hook and captions",
    "acknowledge_flags": true
  }
  ```
  - Rejects non-human tokens (`403 agent_approval_forbidden`).
  - `stage = 'publish'` **requires** `destination_platform` + active `social_account_id` belonging to the org.
  - `content_hash` must equal current `generated_clips.content_hash`, else `409 stale_version`.
- **`POST /clips/{id}/reject` (`reviewer+`, `human_only`):** Records `reason_codes`, `notes`, optional `regenerate` trigger; feeds `Learning & Feedback Agent` batch dataset.

### 4.10 `GET /clips/{id}/publishing-eligibility` (89) & `GET /exports/{id}/publishing-eligibility` (90)
**Response `200 OK`:**
```json
{
  "clip_id": "…",
  "clip_version": 2,
  "content_hash": "ab12…",
  "eligible": false,
  "checks": {
    "qc_passed": true,
    "review_approved_current_hash": true,
    "publish_approved_for_destination": false,
    "profile_limits_valid": true,
    "social_account_active": true
  },
  "blocking_reasons": ["missing_human_publish_approval_for_destination"]
}
```

---

## 5. Error Handling & Security Notes
- New error codes: `402/429 ai_budget_exhausted`, `403 agent_approval_forbidden`, `403 tool_permission_denied`, `409 stale_version`, `422 schema_validation_failed`, `503 ai_gateway_unavailable` (triggers `classic_fallback` suggestion).
- Strict Pydantic v2 (`extra='forbid'`), cursor pagination, `X-Request-ID`, and OpenAPI 3.1 typed TypeScript client generation remain mandatory.
