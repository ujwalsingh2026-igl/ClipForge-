# 06 Video Editing Engine Specification — ClipForge

**Document version:** 2.0.0  
**Principle:** **Agents decide *what* to edit; the deterministic engine executes *how*.**  
**Tags:** `[EXISTS-UNVERIFIED]` · `[MVP]` · `[AGENTIC]` · `[V2]` · `[EXP]`  
**Licensing invariant:** Assets must be original, CC0, or commercial-licensed; `PlanValidator` and the renderer refuse assets with unknown license.

---

## 1. Design Goals
Deterministic (same plan + seed → bit-reproducible frame hashes), modular, CPU-friendly, resumable, template-driven, and safe for autonomous agent direction. Agents produce structured Render Plans (EDLs) and Caption/Audio specs; they never construct raw FFmpeg command strings or invoke FFmpeg directly.

---

## 2. Agent-Directed Deterministic Architecture

```mermaid
flowchart LR
  Story[Storytelling Agent: Beats & Trims] --> Dir[Editing Director Agent]
  CapAg[Caption & Audio Agent] --> Plan
  Tpl[Template JSON + Licensed Assets] --> Dir
  Dir --> Plan[Render Plan JSON / EDL v2]
  Plan --> Val[Deterministic PlanValidator]
  Val -- invalid --> Dir
  Val -- valid --> Run[Sandboxed FFmpeg Stage Runner]
  Run --> S1[1 Cut + Normalize] --> S2[2 Reframe 9:16] --> S3[3 Zoom/Shake/Glitch FX]
  S3 --> S4[4 Overlays] --> S5[5 Captions ASS] --> S6[6 Color Grade]
  S6 --> S7[7 Audio SFX/Music/Loudnorm] --> S8[8 Platform Encode]
  S8 --> DetQC[Deterministic QC: ffprobe, blackdetect, loudness]
  DetQC --> QCAg[Quality Control Agent]
  QCAg -- pass --> Ready[ready_for_review]
  QCAg -- revise <= 2 --> Dir
```

- Stages 2–6 fuse into **one FFmpeg filtergraph** wherever possible (single decode/encode).
- Every render saves `plan.json`, exact argument array, `content_hash`, and `stderr` tail.
- Re-rendering any clip generates `version = n + 1`, computes a new `content_hash`, records `revision_history`, and **invalidates all prior approvals**.

---

## 3. Render Plan (EDL v2) Schema
Extended to capture agent provenance, narrative beat links, and deterministic seed:
```json
{
  "plan_version": 2,
  "workflow_id": "uuid",
  "generated_by_agent": "editing_director",
  "deterministic_seed": "sha256_clip_template_v1",
  "source": {"asset_key": "org/.../original.mp4", "in_ms": 812400, "out_ms": 847900},
  "output": {"profile": "tiktok_1080x1920_30"},
  "reframe": {
    "mode": "face_follow",
    "path": [{"t": 0.0, "cx": 0.52, "cy": 0.40, "zoom": 1.0}],
    "fallback": "blur_bg_fit"
  },
  "events": [
    {"t": 3.2, "type": "zoom_punch", "dur": 0.4, "scale": 1.25, "ease": "out_cubic", "beat_ref": "hook"},
    {"t": 3.2, "type": "sfx", "asset_id": "uuid_whoosh_01", "gain_db": -8},
    {"t": 12.0, "type": "impact_frame", "dur": 0.25, "style": "manga_ink", "beat_ref": "payoff"}
  ],
  "captions": {"style": "karaoke_pop", "ass_storage_key": "org/.../captions_v3.ass"},
  "grade": {"lut_asset_id": "uuid_cine_teal_orange", "intensity": 0.6},
  "audio": {"loudnorm": {"I": -14, "TP": -1.5, "LRA": 11}, "music_asset_id": null, "duck_db": -12},
  "intro_asset_id": null,
  "outro_asset_id": null
}
```

---

## 4. Deterministic PlanValidator Rules (Enforced Before FFmpeg)
Every Render Plan emitted by the **Editing Director Agent** or **Caption & Audio Agent** (or edited by a human) MUST pass `PlanValidator`:
1. **Time bounds:** `0 <= in_ms < out_ms <= source.duration_ms`; all event timestamps `t` and `t + dur` strictly within clip duration.
2. **Asset licensing:** Every `asset_id` (`sfx`, `overlay`, `lut`, `music`, `font`, `intro`, `outro`) exists in `assets`, is accessible to the `organization_id` (or global), and carries valid `license` metadata.
3. **Density & compatibility:** Respects template `max_per_clip`, `max_per_min`, `cooldown_s`, global cap (≤ 1 major FX / 4 s, ≤ 1 minor / 2 s), and compatibility matrix (no overlapping `glitch + shake`, no stacked zooms).
4. **Photosensitivity safety (WCAG 2.3.1):** Strictly ≤ 3 high-contrast flashes per second; flash durations ≤ 2 frames; disabled entirely when project/user `reduce_flashing = true`.
5. **Audio & caption safety:** `gain_db` clamped to `[-30, +3]`; caption timings monotonic and non-overlapping; ASS margins inside `export_profiles.safe_area`.

---

## 5. Feature Specifications, Templates & Autonomous QC Loop
- **Vertical Crop & Speaker Tracking:** MediaPipe face tracks smoothed via Kalman/EMA (8% dead-zone), speaker switching with 0.25 s ease and 1.2 s min hold, stacked split fallback for 2-speaker wide shots, blurred background fallback if no faces.
- **ASS Captions:** Word-level `\k` karaoke highlight + `\t` pop scale; emphasis words flagged by Caption & Audio Agent; ≤ 2 lines, ≤ 18 chars/line target.
- **Templates:** Versioned JSON (`Clean Cinematic`, `Hype Anime`, `Meme Comedy`). Agents select and parameterize within template `effect_pool` constraints—never inventing arbitrary FFmpeg filters.
- **Autonomous QC Remediation Loop:**
  - Deterministic checks run after every render: `ffprobe` duration (±0.1 s), stream presence, `blackdetect`, `silencedetect`, loudness (`-14 ± 1 LUFS`, `≤ -1.0 dBTP`), A/V sync, flash rate.
  - **Quality Control Agent** evaluates deterministic QC metrics + safe-area/caption metadata.
  - If defects are found (`revise_editing` or `revise_captions_audio`) and `revision_attempt < 2`, the Orchestrator routes back to Editing Director or Caption & Audio Agent with structured defect codes (e.g., `clip_loudness_out_of_range`, `caption_safe_area_clipping`, `black_frames_detected`).
  - On repeated failure (`revision_attempt == 2`), deterministic fallback strips complex effects (`simplified_graph`) or flags clip `fail_manual_review` for human inspection.

---

## 6. Sandboxed FFmpeg Execution Rules
- Unprivileged `worker-render` container on **no-egress `backnet`**.
- Argument arrays only (zero shell interpolation); `-protocol_whitelist file,pipe`; `-nostdin`; `nice`; cgroup CPU/RAM limits (< 2 GB RSS/render); timeout `max(120, 4 × clip_duration_s)`.
- Caption-only revisions reuse pre-caption cached intermediate keyed by upstream plan hash.
