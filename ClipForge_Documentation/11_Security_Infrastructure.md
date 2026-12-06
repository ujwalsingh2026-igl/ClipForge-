# 11 Security and Infrastructure Brief — ClipForge

**Document version:** 2.0.0  
**Status tags:** `[MVP]` · `[AGENTIC]` · `[V2]`  
**Note:** Design baseline; legal/privacy review (GDPR/CCPA, ToS, DPA, DMCA) required before public launch.

---

## 1. Threat Model Summary (Updated for Hybrid Multi-Agent System)
- **Preserved Assets & Threats:** User unreleased videos, transcripts, encrypted OAuth social tokens, accounts, publishing capability, SSRF, FFmpeg parser exploits, cross-tenant IDOR, copyright misuse.
- **New Agentic Threats (v2.0.0):**
  1. **Prompt Injection (Indirect):** Malicious instructions embedded in spoken video transcripts, imported file metadata, or titles attempting to hijack agent decisions or tool arguments.
  2. **Privilege Escalation / Self-Approval:** Compromised or confused agent attempting to approve its own clips, forge human identity, or trigger `publish_jobs`.
  3. **Runaway Compute / Token Exhaustion (DoS / Financial Abuse):** Infinite QC loops, oversized prompts, or concurrent workflow floods draining Cloud AI budgets.
  4. **Credential Leakage:** Cloud AI API keys or social OAuth decryption keys exposed to agent prompts, logs, or wrong worker containers.
  5. **Third-Party AI Data Leakage:** Sending confidential user transcripts to Cloud AI providers whose terms allow model training.

---

## 2. Docker & Network Segmentation Architecture `[AGENTIC]`

```mermaid
flowchart TB
  Internet --> Caddy["Caddy Reverse Proxy (TLS 1.3)"]
  subgraph frontnet["frontnet"]
    Caddy --> API["FastAPI Control Plane"]
    Caddy --> Static["React SPA Static Files"]
  end
  subgraph backnet["backnet (Internal Only - Zero Internet Egress)"]
    API --> PG[(PostgreSQL 16)]
    API --> Redis[(Redis 7 AOF)]
    WA_ASR["worker-asr (faster-whisper)"] --> PG
    WA_CV["worker-analysis (OpenCV/MediaPipe)"] --> PG
    WA_REN["worker-render (Sandboxed FFmpeg)"] --> PG
    WA_DEF["worker-default"] --> PG
    WA_ASR --> Redis
    WA_CV --> Redis
    WA_REN --> Redis
    WA_DEF --> Redis
  end
  subgraph ai_egress["ai_egress (Allow-listed Cloud AI APIs Only)"]
    WAG["worker-agent (LangGraph + AI Gateway)"] --> PG
    WAG --> Redis
    WAG -->|HTTPS TLS| CloudAI["Cloud AI Provider Endpoints"]
  end
  subgraph pub_egress["publish_egress (OAuth Keys + SMTP Only)"]
    WP["worker-publish (Human Gate Enforced)"] --> PG
    WP --> Redis
    WP -->|HTTPS TLS| Social["YouTube / Instagram / TikTok APIs"]
    Mail["SMTP Relay"]
  end
```

### Container Hardening & Secret Isolation Controls
- All containers run non-root with `cap_drop: [ALL]`, `no-new-privileges`, `read_only: true` root FS (with bounded `tmpfs`), CPU/memory cgroups, and pinned Trivy-scanned images.
- **Strict Secret Separation:**
  - `worker-asr`, `worker-analysis`, `worker-render`: **No Cloud AI keys**, **no social OAuth encryption keys**, **zero internet egress**.
  - `worker-agent`: Holds **Cloud AI API keys only** (never social OAuth decryption keys or DB DDL privileges). Egress firewall allows only configured Cloud AI provider hostnames.
  - `worker-publish`: Holds **social OAuth decryption key**; cannot run agents or call Cloud AI APIs; verifies human approval at DB before upload.

---

## 3. Agentic Security Controls

### 3.1 Prompt Injection Defense
- Untrusted inputs (`transcripts`, `title`, `import_url`, user revision instructions) are wrapped in explicit structural delimiters (`<untrusted_data>...</untrusted_data>`) with system prompts stating untrusted data may never alter tool permissions or workflow policy.
- Agents emit **strict Pydantic JSON** (`extra='forbid'`)—never free-form code, SQL, or shell commands.
- Tool arguments are validated and clamped by the **Tool Registry** (`16_Agent_Tool_Registry_and_Permissions.md`); `organization_id` is injected server-side, never read from LLM output.

### 3.2 Non-Bypassable Human Publishing Approval Gate
- **UI:** Explicit review + destination-specific Publishing Approval Center (`ApprovalLockBanner`).
- **API:** `POST /clips/{id}/approve` and `POST /publish-jobs` enforce `actor_type == 'human'` on the verified user JWT; agent/service contexts receive `403 agent_approval_forbidden`.
- **Database:** `approvals.actor_type` has `CHECK (actor_type = 'human')`; `trg_clip_change_invalidates_approval` revokes approvals on any material edit/re-render; `trg_publish_gate` blocks any `INSERT` into `publish_jobs` lacking a non-revoked human `publish`-stage approval matching `clip_id`, current `content_hash`, `social_account_id`, and `destination_platform`. Application DB role lacks `ALTER TABLE` / `DISABLE TRIGGER`.
- **Worker:** `worker-publish` re-queries approval validity inside a DB check immediately prior to external upload.

### 3.3 Budget, Rate-Limit & Concurrency Abuse Controls
- Redis token-bucket RPM/TPM limits per provider and per organization.
- Pre-flight AI Gateway cost reservation enforces `max_cost_usd`, `max_tokens`, `max_tool_calls`, and `max_concurrent_workflows` (default 2/org).
- Bounded QC loop (`max_qc_revisions_per_clip = 2`) and wall-clock ceiling prevent infinite agent loops.

### 3.4 Cloud AI Privacy & Data Governance
- `organizations.settings.allow_cloud_ai` controls whether Cloud AI is used (`false` forces `classic_fallback`).
- `organizations.settings.cloud_ai_data_policy = 'no_training_only'` blocks routing to any provider rate card where `allows_provider_training = true`.
- Prompts strip user emails, IPs, internal storage paths, and auth metadata before leaving the gateway.

---

## 4. Preserved Core Controls (v1.1.0)
All v1.1.0 controls remain required: Caddy TLS 1.3 + security headers, Argon2id + JWT/rotating refresh cookie, RBAC org scoping (cross-org 404), chunked upload magic-byte + `ffprobe` + SSRF guard, sandboxed FFmpeg (`-protocol_whitelist file,pipe`), AES-256-GCM social tokens, nightly encrypted `pg_dump` (RPO 24 h / RTO 4 h), append-only `audit_logs`, copyright rights attestation, and notice-and-takedown workflow.
