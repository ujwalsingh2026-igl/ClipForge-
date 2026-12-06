# 05 AI/ML System Specification — ClipForge

**Document version:** 2.0.0  
**Principle:** ClipForge separates **deterministic local media ML** (`faster-whisper`, Silero VAD, PySceneDetect, OpenCV/MediaPipe, 8-component heuristic scoring) from **Cloud AI API agent reasoning** (via the provider-independent AI Gateway). Heuristic scores remain transparent estimates for ranking and never predict social views.  
**Tags:** `[EXISTS-UNVERIFIED]` · `[MVP]` · `[AGENTIC]` · `[V2]` · `[EXP]`

---

## 0. Hybrid AI Pipeline Overview
See `diagrams/ai_pipeline.mmd` and `diagrams/agentic_orchestration.mmd`.
- **Stage 0–1 (Deterministic Media ML, No LLM):** `ffprobe`, 480p@5fps proxy + 16 kHz mono WAV, Silero VAD, `faster-whisper` ASR, audio prosody, PySceneDetect, MediaPipe face/mouth tracking, and baseline 8-component heuristic pre-scoring. Runs on no-egress Celery workers (`worker-asr`, `worker-analysis`).
- **Stage 2 (Agentic Reasoning via Cloud AI Gateway):**
  - **Content Analysis Agent (`tier_balanced`):** Synthesizes top pre-scored windows into semantic tags, chapters, sponsor/housekeeping probabilities, and sensitivity flags.
  - **Highlight Discovery Agent (`tier_balanced` + deterministic NMS):** Re-ranks borderline windows, ensures semantic diversity, snaps clean boundaries.
  - **Storytelling Agent (`tier_reasoning`):** Crafts self-contained narrative arcs, micro-trims, hooks, and working titles.
  - **Learning & Feedback Agent (`tier_balanced` + deterministic stats):** Proposes human-approved scoring profile weight updates (`05` §G).
- **Fallback Guarantee:** If Cloud AI is unavailable, disabled (`allow_cloud_ai=false`), or workflow budget is exhausted, the pipeline completes deterministically (`classic_fallback`) using heuristic scoring + rule-based text tags.

---

## A. Audio Intelligence (Deterministic Worker)
| Capability | Method | Tier | Output |
|---|---|---|---|
| Speech-to-text + timestamps | `faster-whisper` (`small`/`medium`, int8 CPU; `large-v3` optional GPU), `word_timestamps=True`, `vad_filter` (separate from LLM reasoning; subject to cost/perf validation) | `[EXISTS-UNVERIFIED]` → `[MVP]` | `words(start,end,text,prob)` |
| Language ID | Whisper detect on first 30 s + re-check per 10 min | `[MVP]` | `language`, `confidence` |
| Silence detection | Silero VAD / ffmpeg `silencedetect` (-35 dB, >0.7 s) | `[MVP]` | `silence_ranges` |
| Dialogue segmentation | Sentence boundary by punctuation + pauses > 0.6 s | `[MVP]` | `utterances` |
| Speaker identification | Heuristic: VAD + face mouth activity `[MVP]`; diarization (pyannote or SpeechBrain ECAPA + clustering) `[V2]` | `[MVP]`/`[V2]` | `speaker_id`, `confidence` |
| Emotion/tone proxy | Prosodic features (RMS energy, pitch variance, speech rate, laughter/applause detector) `[MVP]`; wav2vec2 `[EXP]` | `[MVP]`/`[EXP]` | `arousal_proxy` 0–1, `laughter_flags` |

---

## B. Visual Intelligence (Deterministic Worker — OpenCV / MediaPipe)
| Capability | Method | Tier |
|---|---|---|
| Face detection | MediaPipe Face Detection (CPU) @5 fps | `[MVP]` |
| Person detection | OpenCV DNN / MediaPipe object detector | `[V2]` |
| Scene detection | PySceneDetect `AdaptiveDetector` | `[MVP]` |
| Face tracking | IoU + embedding-free tracker (ByteTrack-style on boxes) | `[MVP]` |
| Speaker tracking | Mouth-aspect-ratio change (Face Mesh) correlated with VAD; TalkNet `[EXP]` | `[MVP]`/`[EXP]` |
| Expression delta | Opt-in per project; coarse landmark deltas only (no emotion labels by default) | `[EXP]` |
| Visual action detection | OpenCV Farneback optical-flow magnitude + scene-cut density | `[MVP]` |
| Reaction detection | Face motion burst + audio laughter/exclamation within 1.5 s | `[V2]` |

**Privacy:** Zero face recognition/identification; zero biometric templates stored; face boxes only.

---

## C. Content Intelligence & Cloud AI Reasoning
1. **Deterministic Text Pre-Tagging:** Rule-based lexical/prosodic signals (`funny`, `dramatic`, `emotional`, `surprising`, `controversial`, `hook`, `motivational`, `fact`) run at zero API cost on all sliding windows.
2. **Content Analysis Agent (Cloud AI Gateway, `tier_balanced`):**
   - Receives **only the top ~30–40 windows** (after heuristic pre-scoring) plus compact audio/scene summaries—never the entire raw multi-hour transcript unless chunked within budget.
   - Transcript text is isolated inside untrusted delimiters (`<untrusted_transcript>...</untrusted_transcript>`) to resist prompt injection.
   - Returns strict Pydantic `ContentAnalysisOutput` JSON (`tags[]`, `hook_quality`, `standalone_score`, `sponsor_probability`, `sensitivity_flags[]`, `rationale`).
   - Failures or budget blocks degrade cleanly to deterministic text tags (`degraded:llm_analysis_skipped`).
3. **Storytelling Agent (Cloud AI Gateway, `tier_reasoning`):**
   - Operates only on the top `N` (default 5–10) selected candidates.
   - Evaluates surrounding ±15 s context to eliminate dangling pronouns, refine start/end sentence hooks, and emit timestamped narrative beats (`hook`, `setup`, `tension`, `payoff`, `takeaway`).

---

## D. Heuristic Clip Scoring & Agentic Discovery
All 8 deterministic scoring components remain unchanged and auditable:
- **Windowing:** Utterance-aligned, 15–60 s (target 20–45 s), stride 5 s.
- **Components:** `s_hook` (0.20), `s_emo` (0.15), `s_ctx` (0.15), `s_dia` (0.10), `s_vis` (0.10), `s_rea` (0.10), `s_shr` (0.10), `s_ind` (0.10).
- **Formula:** `HS = 100 · Σ(w_i · s_i) · P` (penalties `P ∈ (0,1]` for mid-sentence cuts, high silence > 0.35, low ASR prob < 0.6, sponsor segments, out-of-range duration).
- **Confidence (0–1):** `0.35·coverage + 0.25·asr_quality + 0.20·signal_agreement + 0.20·boundary_quality`. Clips with `conf < 0.5` or `controversial`/`sensitive` flags cannot be bulk-approved.
- **Highlight Discovery Agent:** Combines `HS` with `ContentAnalysisOutput` (`standalone_score`, `sponsor_probability`), runs deterministic deduplication (shingle Jaccard > 0.6, MiniLM cosine > 0.85, visual pHash ≥ 70%), greedy NMS (IoU ≤ 0.10, min gap 3 s, diversity cap ≤ 2 per 5-min block), and sentence/scene boundary snapping.
- **Heuristic vs Measured Performance:** `heuristic_score` is never presented as a view prediction. Post-publish `analytics_snapshots` are tracked separately with fetch timestamp and sample size.

---

## E. Model & Resource Plan
- **Local Deterministic ML (on CPU VPS, `worker-asr` & `worker-analysis`):**
  - `faster-whisper` `small` int8 (~1–2 GB RAM)
  - Silero VAD (<100 MB)
  - MediaPipe Face Detection/Mesh + OpenCV (<250 MB)
  - MiniLM embeddings (~100 MB, dedup only)
- **Cloud AI Reasoning (via AI API Gateway, `worker-agent`):**
  - Routed by complexity tier (`tier_fast`, `tier_balanced`, `tier_reasoning`) across configured Cloud AI providers (`17_AI_Model_and_Cost_Governance.md`).
  - **No local reasoning LLM default** (preserves VPS RAM/CPU for ASR/CV/FFmpeg).

---

## F. Human Review & Learning Feedback Loop
- Every clip requires explicit **human approval** before export or publishing; agents cannot self-approve.
- **Learning & Feedback Agent:** Periodically evaluates `approvals`, `reason_codes`, manual editor diffs, and `analytics_snapshots`. Proposes versioned `scoring_profile` weight adjustments (`logistic regression` + qualitative synthesis), which require **human admin approval** and non-regression testing before activation.

---

## G. Evaluation Plan & Agentic Quality Gates
- **Golden Corpus:** ≥ 20 sources, ≥ 300 labeled windows (Cohen's κ ≥ 0.6).
- **Baseline ML Gates:** `precision@10 ≥ 0.50` (`≥ 0.60` target with agentic pipeline), `nDCG@10 ≥ 0.60`, clean boundary rate `≥ 80%` (`≥ 85%` with Storytelling Agent), dedup `≥ 0.90/0.85`, sponsor FP `< 10%`, ASR WER `≤ 10%` (clean English), language ID `≥ 95%`, active speaker `≥ 75%`.
- **Agentic Evaluation Gates (see `10_QA_Testing_Plan.md`):**
  - Structured JSON schema adherence ≥ 98% first-pass (100% after repair/fallback).
  - Prompt injection suite: 0 unauthorized tool calls or schema escapes across adversarial transcripts.
  - Degraded-mode parity: `no_speech`, `no_faces`, and `cloud_ai_unavailable` all complete cleanly.

---

## H. Output Schema (Candidate + Agentic Annotations)
```json
{
  "candidate_id": "uuid",
  "workflow_id": "uuid",
  "start_ms": 812400,
  "end_ms": 847900,
  "scoring_profile": "default_v1",
  "heuristic_score": 78.2,
  "confidence": 0.74,
  "components": {"hook":0.82,"emotion":0.64,"context":0.90,"dialogue":0.71,"visual":0.55,"reaction":0.40,"shareability":0.77,"independence":0.88},
  "penalties": {"ends_mid_sentence": 1.0},
  "tags": ["funny","hook"],
  "flags": ["degraded:no_faces"],
  "agent_rationale": "Strong opening question followed by immediate payoff and clean sentence close.",
  "narrative_beats": [
    {"t_ms": 812400, "beat": "hook"},
    {"t_ms": 841200, "beat": "payoff"}
  ],
  "model_versions": {"asr":"faster-whisper-small@1.0","embed":"minilm@x","llm_tier":"tier_balanced@provider-a"}
}
```
