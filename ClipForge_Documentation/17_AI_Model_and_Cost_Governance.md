# 17 AI Model and Cost Governance — ClipForge

**Document version:** 2.0.0  
**Status:** Proposed Architecture Migration (Pending Project-Owner Review)  
**Purpose:** Specify the provider-independent AI API Gateway, complexity-based model routing, token/cost governance, caching, rate limiting, and non-fabricated cost comparison framework.

---

## 1. Strategic Policy

1. **Cloud AI APIs as Primary Reasoning Strategy:** All agentic LLM reasoning uses Cloud AI APIs through a unified, provider-independent **AI API Gateway**.
2. **No Local Reasoning Default:** Local reasoning LLMs (e.g., Ollama) are **not** deployed as a default reasoning backend due to single-VPS CPU/RAM constraints (where CPU is reserved for `faster-whisper`, OpenCV/MediaPipe, and FFmpeg). Local models may only be enabled as an explicit, owner-approved opt-in plugin.
3. **Strict Separation of Media ML from LLM Reasoning:**
   - **Deterministic Media ML:** `faster-whisper` (ASR), Silero (VAD), PySceneDetect (scenes), MediaPipe/OpenCV (face/mouth tracking), and MiniLM/shingle dedup run locally in isolated Celery workers (`worker-asr`, `worker-analysis`) with **zero LLM token spend**.
   - **Cloud AI Reasoning:** Invoked only on compact, structured representations (shortlisted top windows, narrative transcripts, EDL metadata, QC summaries) — never raw video/audio files unless a future multimodal tier is explicitly opted in.
4. **Honest Free / Minimum Budget Stance:** Cloud AI APIs are **not** described as universally free. Where a provider explicitly offers a free tier or trial allowance (subject to provider terms, rate limits, and data policies), ClipForge's gateway may utilize it via configuration; otherwise, every workflow enforces strict configurable spend caps.

---

## 2. Provider-Independent AI API Gateway

The AI API Gateway (`backend/app/ai_gateway/`) is the **sole outbound channel** to Cloud AI APIs.

### 2.1 Required Gateway Capabilities
| Capability | Design Specification |
|---|---|
| **Multiple Provider Support** | Pluggable `LLMProviderAdapter` interface supporting multiple Cloud AI vendors (e.g., OpenAI-compatible, Google Gemini API, Anthropic-compatible endpoints) via standardized request/response normalization. |
| **Complexity-Based Model Routing** | Agents request an abstract `complexity_tier` (`tier_fast`, `tier_balanced`, `tier_reasoning`), never hardcoded vendor model strings. The gateway maps tiers to configured provider+model pairs. |
| **API Key Management** | Keys stored in Docker secrets / encrypted env (`sops`+age), injected only into `api` and `worker-agent` containers. Never passed to agents, logged, or returned in API responses. Supports key rotation and per-org BYOK (Bring Your Own Key) [V2]. |
| **Rate Limiting** | Redis sliding-window / token-bucket limiters tracking both **RPM** (requests/min) and **TPM** (tokens/min) per provider key and per organization to stay within free-tier or budget quotas. |
| **Token Tracking** | Every response extracts `prompt_tokens`, `completion_tokens`, `cached_tokens`, and `total_tokens` (or deterministic tokenizer fallback if provider omits counts) and persists them to `model_usage`. |
| **Cost Estimation** | Computes `estimated_cost_usd` using a configurable `provider_rate_cards` table/config (`input_per_1m`, `output_per_1m`, `cached_input_per_1m`) and writes to `cost_records`. |
| **Per-Job & Per-Agent Spending Limits** | Pre-flight check before every request reserves estimated max cost (`max_tokens × rate`). If `spent + reserved > job_cap` or `agent_cap`, gateway raises `BudgetExceededError` without calling the external API. |
| **Request Caching** | Exact-match & canonical-prompt cache in Redis/Postgres keyed by `sha256(provider_tier + model + schema_version + system_prompt + canonical_user_payload)`. Eliminates duplicate spend on retries, re-runs, or repeated template optimization. |
| **Retry Policies** | Exponential backoff + jitter (max 3 attempts) strictly for transient `429`, `502`, `503`, `504`, or network timeouts; immediate fail-fast on `400`/`401`/`403` config errors. |
| **Provider Fallback** | Ordered fallback list per `complexity_tier` (e.g., Primary Provider → Secondary Provider → Deterministic Classic Fallback), honoring `org.allow_cloud_ai` and `org.allowed_providers` privacy policies. |
| **Timeout Handling** | Strict connect timeout (5 s) and read timeout (30 s for `tier_fast`, 45 s for `tier_balanced`, 60 s for `tier_reasoning`). |
| **Usage Monitoring** | Real-time counters exported to `/api/v1/usage/costs`, SSE budget alerts (80% warning, 100% pause), and anomaly alerts. |

### 2.2 Gateway Request Lifecycle

```mermaid
flowchart TD
  Req[Agent Structured Request + complexity_tier] --> Priv{Org allows Cloud AI?}
  Priv -- no --> Classic[Return CloudDisabled -> Classic Heuristic Fallback]
  Priv -- yes --> Cache{Cache Hit?}
  Cache -- yes --> Hit[Return cached validated JSON, cost=0]
  Cache -- no --> Budget{Pre-flight Job + Agent + Org Budget OK?}
  Budget -- no --> Pause[Raise BudgetExceeded -> Orchestrator Safe Pause]
  Budget -- yes --> RL{Provider RPM/TPM Rate Limit OK?}
  RL -- wait/exceeded --> Backoff[Wait or Route to Fallback Provider]
  RL -- yes --> Call[HTTPS Call to Provider with Timeout]
  Call --> Res{Response OK & Valid JSON?}
  Res -- transient 429/5xx --> Retry{Retries left?}
  Retry -- yes --> Call
  Retry -- no --> Fallback{Fallback Provider Available?}
  Fallback -- yes --> Call
  Fallback -- no --> Degrade[Degrade gracefully / Classic Fallback]
  Res -- schema invalid --> Repair[1x Schema Repair Prompt or Fallback]
  Res -- ok --> Log[Record model_usage + cost_records + Store Cache] --> Out[Return Validated Pydantic Model]
```

---

## 3. Model Tiering Strategy (Shared Models, Task Complexity)

Rather than assigning 9 separate models to 9 agents, ClipForge routes tasks across **3 Cloud AI tiers** plus **0-cost deterministic execution**:

| Complexity Tier | Assigned Agents / Tasks | Relative Cost Profile | Typical Context Budget |
|---|---|---|---|
| **Tier 0 — Deterministic (No LLM)** | ASR (`faster-whisper`), VAD, PySceneDetect, OpenCV/MediaPipe, 8-component scoring, NMS, ASS builder, FFmpeg render, `ffprobe`/loudness QC | Zero API cost (compute only) | N/A |
| **`tier_fast`** | Orchestrator routing triage (rare), Caption & Audio polish, Quality Control semantic hint, Platform Optimization copy/hashtags | Lowest token cost / highest RPM | ≤ 1,500 in / ≤ 800 out |
| **`tier_balanced`** | Content Analysis multimodal synthesis, Highlight Discovery borderline re-rank, Learning & Feedback pattern synthesis | Moderate cost; strong JSON adherence | ≤ 15,000 in / ≤ 3,000 out |
| **`tier_reasoning`** | Storytelling narrative arcs & hooks, Editing Director complex EDL orchestration & QC defect repair | Highest unit cost; strictly gated to shortlisted clips only | ≤ 2,500 in / ≤ 1,000 out per clip |

**Cost-Containment Rules:**
- **Shortlist-first funnel:** A 2-hour video is NEVER fed raw to `tier_reasoning`. Deterministic ASR + heuristic scoring narrows 2 hours (~240 windows) down to the top 30 windows for `tier_balanced` (`Content Analysis`), and only the top 5–10 selected clips reach `tier_reasoning` (`Storytelling` & `Editing Director`).
- **Compact prompt serialization:** Transcripts are passed with integer relative timestamps (seconds) and stripped whitespace; raw feature arrays are pre-summarized numerically before prompting.

---

## 4. Explicit Autonomy Limits & Budget Controls

### 4.1 Default Per-Workflow Guardrails (Configurable per Org/Project)
| Control | Default MVP Pilot Limit | Hard Upper Ceiling | Behavior on Breach |
|---|---|---|---|
| **Max AI spend per job** | Configurable `job_budget_usd` (e.g., pilot cap set by admin) | Org `max_job_budget_usd` | Pause workflow at checkpoint (`paused_budget`), notify user |
| **Max total tokens per job** | 60,000 tokens | 200,000 tokens | Same as above |
| **Per-agent token share** | Analysis ≤ 35%, Highlight ≤ 20%, Story ≤ 20%, Editing ≤ 15%, Fast-tier ≤ 10% | Configurable | Degrade that agent to deterministic fallback or pause |
| **Max LLM calls per job** | 40 calls | 100 calls | Pause or degrade remaining clips |
| **Max tool calls per job** | 120 calls | 300 calls | Pause workflow + alert |
| **Max QC loops per clip** | 2 autonomous revisions | 3 revisions | Mark `fail_manual_review` / `degraded`, notify reviewer |
| **Max concurrent workflows / org** | 2 active workflows | 5 active workflows | Queue additional workflows (`status='queued'`) |
| **Max workflow wall-clock** | `max(900s, 3 × source_duration_s)` | 14,400 s (4 h) | Timeout pause; partial artifacts preserved |

### 4.2 Budget-Exhaustion Handling
1. When a budget ceiling is approached (80% threshold), emit SSE event `budget.warning` and in-app notification.
2. When a budget ceiling is reached (100%), the Gateway blocks any further external LLM calls.
3. The Orchestrator saves a clean LangGraph checkpoint (`status = 'paused_budget'`), preserves all deterministic outputs and already-rendered clips, and notifies the user with two options:
   - **Option A:** Approve a budget increase and **Resume** from the exact checkpoint (`POST /workflows/{id}/resume`).
   - **Option B:** **Finish in Classic Mode** (`execution_mode = 'classic_fallback'`), completing any remaining clips using zero-cost deterministic heuristics + template rules.

---

## 5. Cost Comparison Framework (No Invented Provider Prices)

Because Cloud AI provider pricing, free-tier allowances, and rate limits change frequently, ClipForge **does not hardcode or invent vendor prices in documentation**. Instead, operators evaluate and configure providers using the standardized **Rate-Card & Cost-Efficiency Formula** below.

### 5.1 Symbolic Cost Model per Source Video
For a source yielding $W$ shortlisted analysis windows and $N$ final clips (with $R$ average QC revision loops):

$$
C_{\text{job}} = C_{\text{analysis}} + C_{\text{highlight}} + N \cdot (C_{\text{story}} + (1 + R) \cdot (C_{\text{edit}} + C_{\text{caption}} + C_{\text{qc}}) + C_{\text{opt}})
$$

Where each step cost $C_s$ is computed from actual `provider_rate_cards` config:

$$
C_s = \frac{T_{\text{in}} - T_{\text{cached}}}{10^6} \cdot P_{\text{in}} + \frac{T_{\text{cached}}}{10^6} \cdot P_{\text{cached}} + \frac{T_{\text{out}}}{10^6} \cdot P_{\text{out}}
$$

- $T_{\text{in}}, T_{\text{cached}}, T_{\text{out}}$: Measured input, prompt-cached, and output tokens from `model_usage`.
- $P_{\text{in}}, P_{\text{cached}}, P_{\text{out}}$: Verified provider unit prices (USD per 1M tokens) stored in `provider_rate_cards` with a mandatory `verified_at` timestamp (or `0.00` only when operating strictly within a verified provider free-tier allowance).

### 5.2 Provider Evaluation Rubric (To Fill Before Production Selection)
| Evaluation Criterion | Free-Tier / Minimum-Budget Check | Production Tier Check |
|---|---|---|
| **Verified Free Allowance** | Does provider explicitly publish a no-cost tier (RPM/TPM/daily cap) compatible with pilot volume? | What is exact paid rate ($P_{\text{in}}, P_{\text{out}}$) once allowance is exceeded? |
| **Strict JSON / Structured Output** | Supports native JSON schema enforcement (`response_format` / tool calling) to minimize repair retries? | Retry failure rate on golden corpus (< 2% target) |
| **Data Privacy & Training Policy** | Does free tier allow provider training on prompts? (If yes, **block** for orgs requiring confidentiality!) | Paid API zero-data-retention / no-training guarantee |
| **Prompt Caching Support** | Supports prefix/context caching to cut repeated system-prompt & transcript tokens? | Cache hit discount factor |
| **Latency & Rate Limits** | P95 latency within node timeout; RPM/TPM supports ≥ 2 concurrent workflows | Burst headroom for batch jobs |

---

## 6. Privacy & Data Governance for Cloud AI APIs

- **Default Consent Control:** Organizations carry `settings.allow_cloud_ai` (boolean) and `settings.cloud_ai_data_policy` (`no_training_only` | `free_tier_allowed`).
- **PII / Secret Scrubbing:** Prompts never include user emails, OAuth tokens, payment info, internal storage paths, or system credentials.
- **Zero-Training Policy Enforcement:** If an org enables strict privacy (`no_training_only`), the Gateway will **refuse** routing to any provider tier whose terms permit model training on API payloads, automatically falling back to compliant providers or `classic_fallback`.
