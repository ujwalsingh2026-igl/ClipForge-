# 00 Pre-Analysis: Gaps, Contradictions, Risks, Decisions

**Document version:** 2.0.0  
**Last updated:** 2026-12-06  
**Migration context:** Updated for Hybrid Multi-Agent AI System migration (`14_Agentic_System_Architecture.md`).

> **Repository gap notice:** Inspection of `H:\My Drive\Clip forge` during v2.0.0 migration confirmed that no application source-code repository exists in this workspace (only documentation archives up to `ClipForge_Documentation_v1.1.0.zip`). All `EXISTS` tags from v1.1.0 remain unverified against code until the source repository is supplied.

---

## 1. Contradictions and Tensions
| ID | Issue | Resolution |
|---|---|---|
| C-1 | "Free / minimum budget" vs CPU media ML + Cloud AI APIs + cloud VPS | Software is OSS/free; infra (VPS) and Cloud AI usage beyond verified free-tier allowances are real costs. Enforce strict per-job/per-agent token & spend caps, cache prompts, shortlist before reasoning, and preserve zero-API-cost `classic_fallback`. |
| C-2 | "Authorized video sources" vs URL/livestream import | MVP = file upload + direct HTTPS file URL + owner-authorized OAuth sources. No scraping of third-party sites. Livestream ingestion = V2 and only for channels the user owns via official APIs. |
| C-3 | Emotion recognition vs privacy law | Facial emotion inference is biometric-adjacent (GDPR, BIPA, EU AI Act limits). Default to audio/text signals; visual "expression change" is opt-in, per-project, and `[EXP]`. |
| C-4 | Active speaker tracking on CPU | Real ASD models (TalkNet) are heavy. MVP uses heuristic: voice activity (VAD) correlated with mouth-landmark motion. TalkNet = V2/EXP with optional GPU. |
| C-5 | "Multi-tenant SaaS + subscriptions" vs MVP simplicity | MVP: single organization per user, no billing. Schema supports organizations, budgets, and cost records from day 1. Billing = V2. |
| C-6 | Publishing to 3 platforms | APIs differ materially (see §3). Publishing is Phase 6, per-platform adapters, export-for-manual-upload always available as fallback. |
| C-7 | Anime/meme effects vs copyright | Only original/CC0/licensed assets. Asset table carries license + attribution fields; `PlanValidator` and renderer refuse assets with unknown license. |
| C-8 | *(Updated v2.0.0)* Cloud AI APIs vs local Ollama default | **Resolved:** Cloud AI APIs via the provider-independent AI Gateway (`17_AI_Model_and_Cost_Governance.md`) are the primary reasoning strategy. Local reasoning LLMs (Ollama) are **not** the default on CPU-constrained VPS nodes (reserved for `faster-whisper`, OpenCV/MediaPipe, and FFmpeg). |
| C-9 | *(New v2.0.0)* Full agent autonomy vs mandatory human publishing approval | **Resolved:** Full autonomy applies to analysis, highlight discovery, storytelling, editing direction, caption/audio optimization, QC revision loops, and export prep. Publishing approval is a **non-negotiable human-only gate** enforced in UI, API, DB trigger, and `worker-publish`. |
| C-10 | *(New v2.0.0)* 9 agents vs cost/complexity bloat | **Resolved:** Do not instantiate 9 separate models. Share 3 Cloud AI complexity tiers (`tier_fast`, `tier_balanced`, `tier_reasoning`) behind one AI Gateway, and keep ASR/CV/FFmpeg deterministic. |

---

## 2. Technology Decisions (Trade-offs)
| ID | Choice | Alternatives | Decision |
|---|---|---|---|
| D-1 | FastAPI | Django, Flask | Keep. Async, typed schemas, OpenAPI 3.1. |
| D-2 | Celery + Redis | Arq, Dramatiq, Procrastinate | Keep Celery + Redis for heavy media workers (`ingest`, `asr`, `analysis`, `render`, `export`, `publish`) + agent graph execution (`worker-agent`); Redis also powers gateway rate limits & prompt cache. |
| D-3 | PostgreSQL 16 | SQLite | Postgres. Concurrency, JSONB, Alembic migrations, LangGraph checkpoints, publish-gate trigger. |
| D-4 | faster-whisper | whisper.cpp, WhisperX | Keep `faster-whisper` (`small`/`medium` int8 on CPU), **separate from LLM reasoning**, subject to cost/performance validation on target VPS. |
| D-5 | Speaker diarization | pyannote (gated), SpeechBrain | pyannote optional; SpeechBrain ECAPA clustering as open fallback. `[UNRESOLVED: licence check]` |
| D-6 | Captions | drawtext, ASS/libass, Remotion | ASS via libass for karaoke word highlight. Deterministic, CPU-friendly. |
| D-7 | Effects | Filter-only, pre-rendered overlays, Blender | Hybrid: FFmpeg filtergraph + pre-rendered alpha overlays (WebM VP9 alpha). |
| D-8 | Storage | Local FS, MinIO, S3 | `StorageBackend` adapter; local FS initially, S3-compatible later. |
| D-9 | Auth | Roll own, Keycloak, fastapi-users | Argon2id, JWT access (15 min) + rotating refresh cookie; explicit `actor_type='human'` enforcement for approvals. |
| D-10 | Frontend | HTML dashboard | React + TypeScript + Tailwind + Vite + TanStack Query. |
| D-11 | Migrations | Raw SQL | Alembic. |
| D-12 | Observability | Full Prometheus/Grafana | MVP: structlog JSON logs (`workflow_id`, `job_id`, `agent_execution_id`), `/healthz`, `/readyz`, AI usage dashboard; V2: Prometheus + Grafana. |
| D-13 | *(New v2.0.0)* Orchestration: LangGraph | Custom state machine, CrewAI, AutoGen | **LangGraph**: deterministic graph topology, Postgres checkpointing, native conditional QC cycles, human interrupts, cancellation, and strict Pydantic state ownership. |
| D-14 | *(New v2.0.0)* AI API Gateway | Direct SDK calls per agent | Custom provider-independent gateway supporting multiple Cloud AI providers, complexity routing, rate limits, caching, retries, fallbacks, and hard per-job spend limits. |

---

## 3. Platform Publishing Risks (Verify Before Building)
- **YouTube Shorts**: Data API v3 `videos.insert`; quota-costly; unverified projects restricted to private until audit.
- **Instagram Reels**: Graph API content publishing; Business/Creator account linked to Facebook Page, Meta app review, temporary public video URL required.
- **TikTok**: Content Posting API; requires app audit; unaudited clients post private; consent and disclosure UI mandatory.
- Consequence: `PublisherAdapter` interface; ship "Download export + metadata" first; adapters behind feature flags; **no agent ever touches publishing credentials or triggers publish**.

---

## 4. Technical & Agentic Risks
| ID | Risk | Mitigation |
|---|---|---|
| R-1 | CPU render/transcribe too slow | Queue priorities, 480p proxy analysis, per-job time limits, quality tiers, optional GPU worker. |
| R-2 | Transcript-only scoring yields poor clips | Combine audio prosody, scenes, faces + Content Analysis & Highlight Discovery agents; human review mandatory. |
| R-3 | Disk exhaustion from video | Retention policy, temp cleanup, per-org quotas, upload size cap, 90% watermark guard. |
| R-4 | Malicious uploads | Magic-byte validation, ffprobe sanity, sandboxed FFmpeg (no network, CPU/mem/time limits). |
| R-5 | Copyright claims on user content | Rights attestation at upload, audit log, takedown workflow, licensed assets only. |
| R-6 | Heuristic score misread as guarantee | Label as "Heuristic score", UI disclaimer, never display predicted views. |
| R-7 | Windows-managed deploy drift | Docker Compose + `.env` / encrypted secrets; deploy via SSH / GitHub Actions. |
| R-8 | *(New v2.0.0)* Runaway LLM spend or infinite QC loops | Pre-flight budget reservation, hard per-job/per-agent token & cost caps, max 2 QC revision cycles/clip, safe pause + classic fallback. |
| R-9 | *(New v2.0.0)* Prompt injection via video transcripts/metadata | Strict delimiter isolation, Pydantic `extra='forbid'` output validation, Tool Registry allow-lists, zero shell/SQL/arbitrary HTTP tools. |
| R-10 | *(New v2.0.0)* Cloud AI provider outage or free-tier throttling | Redis RPM/TPM rate limiting, prompt caching, ordered provider fallback chain, automatic `classic_fallback` mode. |
| R-11 | *(New v2.0.0)* Agent attempting self-approval or unauthorized publish | Hard negative tool boundaries, human-only JWT check on `/approve`, DB `enforce_publish_approval` trigger requiring `actor_type='human'` + exact `content_hash` + destination, network-isolated credentials. |
| R-12 | *(New v2.0.0)* Unverified existing source repository | Existing prototype capabilities (`[EXISTS]`) cannot be assumed implemented until the code repository is provided and audited before Phase A/1 implementation. |

---

## 5. Explicit Assumptions
- A-1 Initial users: tens, not thousands; single cloud VPS initially.
- A-2 Source videos up to 3 h / 10 GB (configurable).
- A-3 Languages: English first; Whisper multilingual enabled; UI English only.
- A-4 Output: 1080×1920, H.264/AAC, 30 fps (60 optional).
- A-5 Prototype code (when supplied) is Python 3.11+, partially reusable behind deterministic tool wrappers.
- A-6 Single-region deployment; no HA in MVP.
- A-7 Email via SMTP free tier or self-hosted relay.
- A-8 Cloud AI provider free-tier terms (including data-training clauses) must be verified before enabling free tiers for sensitive orgs.

---

## 6. Unresolved Decisions (Need Owner Input Before Production)
- Access to existing ClipForge source-code repository for pre-implementation audit.
- Target Cloud AI primary & fallback providers + verified rate-card/free-tier selection.
- Domain/TLS provider; target VPS vendor; diarization model licence; GPU worker timing; billing model.
