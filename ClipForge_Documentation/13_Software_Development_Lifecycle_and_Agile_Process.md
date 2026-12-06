# 13 Software Development Lifecycle & Agile Delivery Process — ClipForge

**Document version:** 2.0.0  
**Status:** Recommended project operating process (updated for Hybrid Multi-Agent AI Migration)  
**Last updated:** 2026-12-06

---

## 1. Purpose & Selected SDLC Model
**Selected model:** Agile SDLC using iterative and incremental delivery with Scrum-inspired two-week sprints (preserving all v1.1.0 governance, roles, ceremonies, and release controls).

Why Agile fits the v2.0.0 Agentic Migration:
- Agent prompts, complexity routing, QC thresholds, and cost budgets require iterative empirical evaluation against the golden corpus.
- Incremental migration (`09_Development_Roadmap.md` §1) allows introducing the AI Gateway, Tool Registry, Orchestrator, and individual agents one slice at a time while preserving `classic_fallback`.

---

## 2. Agentic Backlog Rules & Definition of Ready (DoR) Additions
In addition to v1.1.0 DoR criteria, any story touching an Agent, Tool, or AI Gateway must specify before sprint pull:
- Target agent's structured Pydantic I/O schema and complexity tier (`15_Agent_Specifications.md`).
- Allowed tools and explicit negative permissions (`16_Agent_Tool_Registry_and_Permissions.md`).
- Token, tool-call, retry, and wall-clock execution budgets (`17_AI_Model_and_Cost_Governance.md`).
- Deterministic fallback behavior if Cloud AI fails or budget pauses.
- Prompt-injection and human-approval-gate security considerations.

---

## 3. Definition of Done (DoD) Additions for Agentic Stories
In addition to v1.1.0 DoD criteria, agentic stories are **done** only when:
- Pydantic `extra='forbid'` output validation and deterministic fallback tests pass in CI (mocked gateway).
- Tool Registry permission negative tests prove disallowed tools and cross-org access are blocked.
- Budget reservation/pause tests confirm zero overspend past `max_cost_usd` / `max_tokens`.
- Prompt-injection test cases pass against untrusted transcript/metadata fixtures.
- Approval-gate tests confirm agents cannot approve or trigger publishing.
- Golden-corpus evaluation metrics (`10_QA_Testing_Plan.md`) show no regression.
- `model_versions`, `provider_rate_cards.verified_at`, and documentation updates (`14`–`17`, `07`, `08`) are current.

---

## 4. Incremental Migration Mapping & Gate Verification
| Migration Track | Agile Delivery Focus | Exit Evidence |
|---|---|---|
| M-0 Source Audit | Inspect existing code repo vs `[EXISTS-UNVERIFIED]` list | Gap report approved by Product Owner |
| M-1 Classic Stabilization | Auth, Postgres `0001`, Celery, ASR, FFmpeg, human approval | Classic E2E + recovery tests green |
| M-2..M-4 Foundation | Postgres `0002`, AI Gateway, Tool Registry, LangGraph Orchestrator | Checkpoint recovery, budget pause, permission denial tests green |
| M-5..M-8 Agents & QC | Incremental rollout of Analysis, Highlight, Storytelling, Editing, Caption/Audio, QC, Platform Opt | Golden-set evals + bounded QC loop tests green |
| M-9..M-10 Learning & Hardening | Learning & Feedback proposals, cost dashboards, red-team gate/injection audit | 0 gate bypasses, 0 S1 security defects |

---

## 5. Non-Negotiable Human Approval Invariant
Sprint review, Product Owner story acceptance, or Quality Control Agent `pass` verdicts **never** substitute for the per-clip human publishing approval. No agent, background worker, or scheduled task may approve or publish clips (`07_Database_Design.md`, `11_Security_Infrastructure.md`).
