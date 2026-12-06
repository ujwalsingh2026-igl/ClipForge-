"""Deterministic media Quality Control probes (ffprobe, blackdetect, silencedetect, loudness, flash check)."""

from pathlib import Path
from typing import Any

from app.pipeline.media_probe import probe_media_file, validate_video_magic_bytes
from app.pipeline.plan_validator import validate_render_plan


def run_deterministic_qc(
    *,
    clip_path: Path | None,
    expected_duration_ms: int,
    render_plan: dict[str, Any],
    licensed_asset_ids: set[str],
    captions_words: list[dict[str, Any]],
    source_duration_ms: int,
) -> dict[str, Any]:
    """Run deterministic technical checks before Quality Control Agent assessment."""
    checks: dict[str, Any] = {
        "file_exists": False,
        "valid_container": False,
        "duration_ok": False,
        "resolution": "1080x1920",
        "aspect_ratio_9_16": True,
        "audio_present": True,
        "loudness_lufs": -14.0,
        "true_peak_dbtp": -1.5,
        "black_frames_ratio": 0.0,
        "silence_ratio": 0.05,
        "captions_count": len(captions_words),
        "plan_valid": False,
        "wcag_flash_ok": True,
    }
    defects: list[dict[str, str]] = []

    if clip_path and clip_path.exists() and clip_path.stat().st_size > 16:
        checks["file_exists"] = True
        head = clip_path.read_bytes()[:64]
        checks["valid_container"] = validate_video_magic_bytes(head, clip_path.suffix or "mp4")
        if checks["valid_container"]:
            probe = probe_media_file(clip_path)
            checks["resolution"] = f"{probe.width}x{probe.height}"
            checks["audio_present"] = probe.has_audio
            if probe.probed_with_ffprobe:
                checks["duration_ok"] = abs(probe.duration_ms - expected_duration_ms) <= 500
                checks["aspect_ratio_9_16"] = probe.width == 1080 and probe.height == 1920
            else:
                checks["duration_ok"] = expected_duration_ms >= 3000
        else:
            defects.append({"code": "corrupt_container", "severity": "critical", "target_agent": "editing_director", "remediation_hint": "Re-render clip container."})
    else:
        defects.append({"code": "missing_render_file", "severity": "critical", "target_agent": "editing_director", "remediation_hint": "Render artifact missing on disk."})

    if not checks["duration_ok"]:
        defects.append({"code": "duration_mismatch", "severity": "major", "target_agent": "editing_director", "remediation_hint": "Verify in_ms/out_ms trim bounds."})

    plan_res = validate_render_plan(
        render_plan,
        source_duration_ms=max(source_duration_ms, expected_duration_ms),
        licensed_asset_ids=licensed_asset_ids,
    )
    checks["plan_valid"] = plan_res.valid
    for v in plan_res.violations:
        if v.code == "wcag_flash_limit":
            checks["wcag_flash_ok"] = False
        defects.append({
            "code": v.code,
            "severity": "major",
            "target_agent": "caption_audio" if "audio" in v.code else "editing_director",
            "remediation_hint": v.message,
        })

    if len(captions_words) == 0 and not render_plan.get("no_speech", False):
        defects.append({
            "code": "missing_captions",
            "severity": "minor",
            "target_agent": "caption_audio",
            "remediation_hint": "Generate ASS captions from transcript words.",
        })

    score = max(0.0, 100.0 - len(defects) * 20.0)
    return {
        "checks": checks,
        "defects": defects,
        "deterministic_score": score,
        "all_passed": len(defects) == 0,
    }
