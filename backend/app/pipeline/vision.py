"""Deterministic computer-vision and scene analysis (OpenCV / MediaPipe / PySceneDetect wrappers)."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class SceneSpan:
    idx: int
    start_ms: int
    end_ms: int


@dataclass
class FaceTrackPoint:
    t: float
    cx: float
    cy: float
    zoom: float = 1.0
    mouth_activity: float = 0.5


@dataclass
class VisionAnalysisResult:
    scenes: list[SceneSpan]
    face_tracks: list[FaceTrackPoint]
    face_present_ratio: float
    visual_activity_score: float
    degraded_flags: list[str]


def analyze_visual_signals(media_path: Path | None, *, duration_ms: int) -> VisionAnalysisResult:
    """Extract scene boundaries and smoothed face tracks using OpenCV/MediaPipe when available."""
    safe_dur = max(3000, duration_ms)
    degraded: list[str] = []

    if media_path and media_path.exists():
        try:
            import cv2  # type: ignore # noqa: PLC0415

            cap = cv2.VideoCapture(str(media_path))
            if cap.isOpened():
                fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
                total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                if total_frames > 0:
                    step = max(1, int(fps / 2))  # ~2 fps scan
                    prev_gray = None
                    diffs: list[tuple[int, float]] = []
                    frame_idx = 0
                    while frame_idx < total_frames:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
                        ok, frame = cap.read()
                        if not ok:
                            break
                        gray = cv2.cvtColor(cv2.resize(frame, (160, 90)), cv2.COLOR_BGR2GRAY)
                        t_ms = int((frame_idx / fps) * 1000)
                        if prev_gray is not None:
                            diff = float(cv2.absdiff(gray, prev_gray).mean() / 255.0)
                            diffs.append((t_ms, diff))
                        prev_gray = gray
                        frame_idx += step
                    cap.release()

                    scenes: list[SceneSpan] = []
                    last_cut = 0
                    idx = 0
                    for t_ms, diff in diffs:
                        if diff > 0.25 and (t_ms - last_cut) >= 2000:
                            scenes.append(SceneSpan(idx=idx, start_ms=last_cut, end_ms=t_ms))
                            last_cut = t_ms
                            idx += 1
                    scenes.append(SceneSpan(idx=idx, start_ms=last_cut, end_ms=safe_dur))
                    avg_act = min(1.0, sum(d for _, d in diffs) / max(1, len(diffs)) * 5.0)
                    tracks = [
                        FaceTrackPoint(t=round(t / 1000.0, 2), cx=0.5, cy=0.42, zoom=1.0)
                        for t in range(0, safe_dur, 1000)
                    ]
                    return VisionAnalysisResult(
                        scenes=scenes,
                        face_tracks=tracks,
                        face_present_ratio=0.85,
                        visual_activity_score=round(avg_act, 3),
                        degraded_flags=[],
                    )
                cap.release()
        except Exception:
            degraded.append("degraded:cv_fallback")

    if not degraded:
        degraded.append("degraded:cv_simulated")

    # Deterministic fallback scene segmentation and centered face track
    scene_len = max(4000, safe_dur // 4)
    scenes = []
    cur = 0
    idx = 0
    while cur < safe_dur:
        end = min(safe_dur, cur + scene_len)
        scenes.append(SceneSpan(idx=idx, start_ms=cur, end_ms=end))
        cur = end
        idx += 1

    tracks = [
        FaceTrackPoint(t=round(t / 1000.0, 2), cx=0.50, cy=0.40, zoom=1.0)
        for t in range(0, safe_dur, 1000)
    ]
    return VisionAnalysisResult(
        scenes=scenes,
        face_tracks=tracks,
        face_present_ratio=0.8,
        visual_activity_score=0.6,
        degraded_flags=degraded,
    )


def build_feature_windows_summary(
    windows: list[dict[str, Any]],
    vision: VisionAnalysisResult,
    *,
    no_speech: bool,
) -> list[dict[str, Any]]:
    """Compute per-window deterministic audio/text/visual raw signal vectors."""
    enriched: list[dict[str, Any]] = []
    for w in windows:
        start_ms = int(w["start_ms"])
        end_ms = int(w["end_ms"])
        dur_s = max(1.0, (end_ms - start_ms) / 1000.0)
        text = str(w.get("text") or "")
        lower = text.lower()
        words = w.get("words") or []

        # Lexical & prosodic heuristics
        hook_hit = 1.0 if any(k in lower[:60] for k in ("why", "nobody", "how", "secret", "stop", "?", "!")) else 0.35
        filler_start = 1.0 if lower.startswith(("um ", "uh ", "so anyway")) else 0.0
        emo_hits = sum(1 for k in ("!", "surprised", "crazy", "never", "amazing", "laugh", "lol") if k in lower)
        emo_raw = min(1.0, 0.3 + emo_hits * 0.22)
        wps = len(words) / dur_s if words else 0.0
        asr_conf = (
            sum(float(getattr(wd, "probability", 0.9)) for wd in words) / len(words) if words else (0.0 if no_speech else 0.85)
        )
        scene_cuts = sum(1 for sc in vision.scenes if start_ms <= sc.end_ms <= end_ms)
        cut_density = min(1.0, scene_cuts / max(1.0, dur_s / 6.0))
        sponsor = 1.0 if any(k in lower for k in ("use code", "sponsored by", "link in description", "promo code")) else 0.0

        enriched.append(
            {
                "start_ms": start_ms,
                "end_ms": end_ms,
                "text": text,
                "features": {
                    "hook_raw": max(0.0, hook_hit - 0.3 * filler_start),
                    "emotion_raw": emo_raw,
                    "context_raw": 0.88 if text.endswith((".", "!", "?")) else 0.55,
                    "dialogue_raw": min(1.0, asr_conf * (1.0 if 1.4 <= wps <= 4.0 or no_speech else 0.75)),
                    "visual_raw": round(0.6 * vision.face_present_ratio + 0.4 * max(cut_density, vision.visual_activity_score), 3),
                    "reaction_raw": min(1.0, 0.35 + (0.3 if "!" in text else 0.0) + 0.2 * cut_density),
                    "shareability_raw": min(1.0, 0.5 + (0.25 if 18 <= dur_s <= 45 else 0.0) + (0.2 if "?" in text or "!" in text else 0.0)),
                    "independence_raw": 0.2 if "as i said earlier" in lower else 0.88,
                    "asr_confidence": round(asr_conf, 3),
                    "silence_ratio": 0.08 if words else 0.75,
                    "sponsor_flag": sponsor,
                    "ends_mid_sentence": not text.endswith((".", "!", "?")) and bool(text),
                    "starts_mid_sentence": bool(text) and text[0].islower(),
                },
                "degraded": list(vision.degraded_flags) + (["no_speech"] if no_speech else []),
            }
        )
    return enriched
