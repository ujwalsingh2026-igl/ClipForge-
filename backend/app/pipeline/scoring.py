"""Deterministic 8-component heuristic scoring, deduplication, NMS, and boundary snapping."""

import math
import statistics
from typing import Any

DEFAULT_SCORING_WEIGHTS: dict[str, float] = {
    "hook": 0.20,
    "emotion": 0.15,
    "context": 0.15,
    "dialogue": 0.10,
    "visual": 0.10,
    "reaction": 0.10,
    "shareability": 0.10,
    "independence": 0.10,
}

COMPONENT_FEATURE_MAP = {
    "hook": "hook_raw",
    "emotion": "emotion_raw",
    "context": "context_raw",
    "dialogue": "dialogue_raw",
    "visual": "visual_raw",
    "reaction": "reaction_raw",
    "shareability": "shareability_raw",
    "independence": "independence_raw",
}


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, x))))


def _jaccard_shingles(a: str, b: str, k: int = 3) -> float:
    toks_a = a.lower().split()
    toks_b = b.lower().split()
    if len(toks_a) < k or len(toks_b) < k:
        set_a, set_b = set(toks_a), set(toks_b)
    else:
        set_a = {tuple(toks_a[i : i + k]) for i in range(len(toks_a) - k + 1)}
        set_b = {tuple(toks_b[i : i + k]) for i in range(len(toks_b) - k + 1)}
    if not set_a and not set_b:
        return 0.0
    union = set_a | set_b
    return len(set_a & set_b) / len(union) if union else 0.0


def temporal_iou(a_start: int, a_end: int, b_start: int, b_end: int) -> float:
    inter = max(0, min(a_end, b_end) - max(a_start, b_start))
    if inter == 0:
        return 0.0
    union = max(a_end, b_end) - min(a_start, b_start)
    return inter / union if union > 0 else 0.0


def score_feature_windows(
    feature_windows: list[dict[str, Any]],
    *,
    weights: dict[str, float] | None = None,
    min_duration_ms: int = 15000,
    max_duration_ms: int = 60000,
    agent_boosts: dict[int, float] | None = None,
) -> list[dict[str, Any]]:
    """Compute transparent 8-component heuristic scores, penalties, and confidence."""
    w = weights or DEFAULT_SCORING_WEIGHTS
    if not feature_windows:
        return []

    # Compute robust median/MAD per component across the source
    medians: dict[str, float] = {}
    mads: dict[str, float] = {}
    for comp, feat_key in COMPONENT_FEATURE_MAP.items():
        vals = [float(fw["features"].get(feat_key, 0.5)) for fw in feature_windows]
        med = statistics.median(vals)
        mad = statistics.median([abs(v - med) for v in vals]) or 0.05
        medians[comp] = med
        mads[comp] = mad

    scored: list[dict[str, Any]] = []
    for idx, fw in enumerate(feature_windows):
        feats = fw["features"]
        comp_scores: dict[str, float] = {}
        for comp, feat_key in COMPONENT_FEATURE_MAP.items():
            raw = max(0.0, min(1.0, float(feats.get(feat_key, 0.5))))
            z = (raw - medians[comp]) / (1.4826 * mads[comp])
            s_rel = _sigmoid(0.9 * z)
            comp_scores[comp] = round(0.7 * s_rel + 0.3 * raw, 4)

        # Penalties
        penalties: dict[str, float] = {}
        p_mult = 1.0
        if feats.get("ends_mid_sentence"):
            penalties["ends_mid_sentence"] = 0.7
            p_mult *= 0.7
        if feats.get("starts_mid_sentence"):
            penalties["starts_mid_sentence"] = 0.8
            p_mult *= 0.8
        if float(feats.get("silence_ratio", 0.0)) > 0.35:
            penalties["high_silence"] = 0.7
            p_mult *= 0.7
        if float(feats.get("asr_confidence", 1.0)) < 0.6 and "no_speech" not in fw.get("degraded", []):
            penalties["low_asr_prob"] = 0.75
            p_mult *= 0.75
        if float(feats.get("sponsor_flag", 0.0)) >= 0.5:
            penalties["sponsor_detected"] = 0.5
            p_mult *= 0.5

        dur = int(fw["end_ms"]) - int(fw["start_ms"])
        if dur < min_duration_ms or dur > max_duration_ms:
            penalties["duration_out_of_range"] = 0.6
            p_mult *= 0.6

        base_sum = sum(w.get(k, 0.0) * comp_scores[k] for k in comp_scores)
        hs = round(max(0.0, min(100.0, 100.0 * base_sum * p_mult + (agent_boosts or {}).get(idx, 0.0))), 2)

        # Confidence score (0-1)
        degraded_list = fw.get("degraded") or []
        coverage = 0.75 if degraded_list else 1.0
        asr_q = float(feats.get("asr_confidence", 0.8))
        top4 = sorted(comp_scores.values(), reverse=True)[:4]
        sig_agree = max(0.0, 1.0 - (statistics.pstdev(top4) if len(top4) > 1 else 0.0))
        bound_q = 1.0 if (not feats.get("ends_mid_sentence") and not feats.get("starts_mid_sentence")) else 0.5
        confidence = round(max(0.0, min(1.0, 0.35 * coverage + 0.25 * asr_q + 0.20 * sig_agree + 0.20 * bound_q)), 3)

        scored.append(
            {
                "window_idx": idx,
                "start_ms": int(fw["start_ms"]),
                "end_ms": int(fw["end_ms"]),
                "text": fw.get("text", ""),
                "heuristic_score": hs,
                "confidence": confidence,
                "components": comp_scores,
                "penalties": penalties,
                "flags": list(degraded_list) + (["sponsor_risk"] if float(feats.get("sponsor_flag", 0.0)) >= 0.5 else []),
            }
        )

    return sorted(scored, key=lambda x: x["heuristic_score"], reverse=True)


def select_non_overlapping_candidates(
    ranked_windows: list[dict[str, Any]],
    *,
    clip_count: int = 10,
    iou_threshold: float = 0.10,
    min_gap_ms: int = 3000,
    max_per_5min_block: int = 2,
) -> list[dict[str, Any]]:
    """Apply semantic/shingle dedup, greedy NMS (IoU <= 0.10), and block diversity cap."""
    selected: list[dict[str, Any]] = []
    block_counts: dict[int, int] = {}

    for cand in ranked_windows:
        if len(selected) >= clip_count:
            break
        if "sponsor_risk" in (cand.get("flags") or []):
            continue

        s0, e0 = cand["start_ms"], cand["end_ms"]
        block_id = s0 // 300000
        if block_counts.get(block_id, 0) >= max_per_5min_block:
            continue

        conflict = False
        for prev in selected:
            if temporal_iou(s0, e0, prev["start_ms"], prev["end_ms"]) > iou_threshold:
                conflict = True
                break
            if abs(s0 - prev["end_ms"]) < min_gap_ms or abs(prev["start_ms"] - e0) < min_gap_ms:
                if min(e0, prev["end_ms"]) > max(s0, prev["start_ms"]):
                    conflict = True
                    break
            if cand.get("text") and prev.get("text") and _jaccard_shingles(cand["text"], prev["text"]) > 0.6:
                conflict = True
                break
        if conflict:
            continue

        selected.append({**cand, "rank": len(selected) + 1})
        block_counts[block_id] = block_counts.get(block_id, 0) + 1

    # If strict filters left zero candidates, safely pick top non-overlapping fallback
    if not selected and ranked_windows:
        top = ranked_windows[0]
        selected.append({**top, "rank": 1})

    return selected
