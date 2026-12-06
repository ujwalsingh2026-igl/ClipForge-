# 12 Complete Product App Flow — ClipForge

**Document version:** 2.0.0  
**Source file:** `diagrams/complete_app_flow.mmd`  
End-to-end flow covering User → Dashboard → Source Upload → LangGraph Workflow & Budget Policy → Deterministic ASR/CV → Content Analysis → Highlight Discovery → Storytelling → Editing Director & Caption/Audio → Deterministic Render → Autonomous QC Loop → Platform Optimization → Mandatory Human Review & Destination-Bound Publishing Gate → Analytics → Learning & Feedback Proposals.

```mermaid
flowchart TD
  U(["Human User"]) --> LOGIN["Login / Register"]
  LOGIN -->|invalid or locked| LOGIN_ERR["Error, backoff, reset"] --> LOGIN
  LOGIN -->|ok| DASH["Dashboard"]

  DASH --> UP["Upload or Authorized URL Import"]
  UP --> ATT{"Rights attested?"}
  ATT -->|no| UP
  ATT -->|yes| VAL{"Validation: magic bytes, ffprobe, quota, SSRF"}
  VAL -->|fail| UP_ERR["Reject with reason"] --> UP
  VAL -->|ok| WF["Create LangGraph Workflow + Budget Policy"]

  WF --> MODE{"execution_mode?"}
  MODE -->|classic_fallback| CLASSIC["Classic Deterministic Pipeline"]
  MODE -->|agentic| DET["Celery Deterministic ASR (faster-whisper) + CV (OpenCV/MediaPipe)"]

  DET --> DET_OK{"ASR / CV ok?"}
  DET_OK -->|no speech| VIS["Flag no_speech: visual + audio only"] --> CA
  DET_OK -->|fatal| FAIL["Workflow Failed (partial artifacts kept)"]
  DET_OK -->|ok| CA["Content Analysis Agent (AI Gateway: tier_balanced)"]

  CA --> BUD{"Budget & Cancel Check"}
  BUD -->|cancel_requested| CANC["Cancelled cleanly"]
  BUD -->|budget_exhausted| PAUSE["Safe Pause: paused_budget + Notify"]
  PAUSE -->|resume + budget| CA
  PAUSE -->|switch_to_classic| CLASSIC

  BUD -->|ok| HD["Highlight Discovery Agent + Deterministic NMS"]
  CLASSIC --> GEN
  HD --> ANY{"Candidates found?"}
  ANY -->|no| NONE["Notify: adjust settings"] --> DASH
  ANY -->|yes| ST["Storytelling Agent (tier_reasoning)"]
  ST --> ED["Editing Director Agent + Caption/Audio Agent"]
  ED --> PVAL{"PlanValidator OK?"}
  PVAL -->|no| ED
  PVAL -->|yes| GEN["Sandboxed FFmpeg Render"]

  GEN --> QC["Deterministic QC + Quality Control Agent"]
  QC --> QCR{"QC Verdict"}
  QCR -->|"revise (attempt < 2)"| ED
  QCR -->|"fail after max retries"| MAN["Flag fail_manual_review"] --> REV
  QCR -->|pass| OPT["Platform Optimization Agent (metadata + limits)"]
  OPT --> REV["Human Review Dashboard (paused_human)"]

  REV --> DEC{"Human Reviewer Decision (Agents Blocked)"}
  DEC -->|reject| REJ["Store reason_codes -> Learning Agent"] --> ARCH["Archived"]
  DEC -->|revise / edit| EDIT["Workspace or Agent Revise -> version n+1 (approvals cleared)"] --> GEN
  DEC -->|approve| FLAG{"Low confidence or sensitive flag?"}
  FLAG -->|yes| ACK["Explicit acknowledge required"] --> APPR
  FLAG -->|no| APPR["Human Review Approval bound to content_hash"]

  APPR --> EXP["Export per Profile (Reels / Shorts / TikTok)"]
  EXP --> CHOOSE{"Download or Publish?"}
  CHOOSE -->|download| DL["Manual Upload by User"]
  CHOOSE -->|publish| PUBAPP["Publishing Approval Center: Checklist + Target Account"]
  PUBAPP --> GATE{"DB Trigger: Human Actor + Current Hash + Destination?"}
  GATE -->|no| BLOCK["Blocked by API & DB Trigger"] --> PUBAPP
  GATE -->|yes| PJ["worker-publish + publishing_attempts"]
  PJ --> RES{"Result"}
  RES -->|transient| PJ
  RES -->|quota or auth| PPAUSE["Pause + Notify"]
  RES -->|rejected| DL
  RES -->|ok| POST["Published Post + Metrics Sync -> Learning & Feedback Agent"]
```

## Reading Notes
- **Non-Bypassable Human Gate:** Publishing is reachable **only** through human-created approvals (`actor_type = 'human'`) bound to `content_hash` and target destination (`social_account_id`), enforced in API and PostgreSQL trigger (`07_Database_Design.md`).
- **Bounded Autonomy & Safe Pause:** Budget exhaustion or cancellation safely pauses or halts at a LangGraph checkpoint; users may top up budget or continue in zero-LLM `classic_fallback`.
- **Bounded QC Loop:** Quality Control Agent can trigger at most 2 autonomous revisions before surfacing to human review.
- **Learning Loop:** Post-publish analytics and human rejection/edit feedback generate draft proposals only; activation requires human admin approval.
