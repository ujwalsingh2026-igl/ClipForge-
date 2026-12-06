"""Deterministic Render Plan (EDL v2) validator enforcing bounds, licensing, density, and WCAG flash limits."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ValidationViolation(BaseModel):
    code: str
    message: str


class PlanValidationResult(BaseModel):
    valid: bool
    violations: list[ValidationViolation] = Field(default_factory=list)
    sanitized_plan: dict[str, Any] | None = None


INCOMPATIBLE_PAIRS = {
    frozenset({"glitch", "shake"}),
    frozenset({"impact_frame", "glitch"}),
}


def validate_render_plan(
    plan: dict[str, Any],
    *,
    source_duration_ms: int,
    licensed_asset_ids: set[str],
    reduce_flashing: bool = False,
) -> PlanValidationResult:
    """Validate an agent- or human-proposed EDL v2 before FFmpeg runs."""
    violations: list[ValidationViolation] = []
    src = plan.get("source") or {}
    in_ms = int(src.get("in_ms", 0))
    out_ms = int(src.get("out_ms", 0))

    if in_ms < 0 or out_ms <= in_ms or out_ms > max(source_duration_ms, out_ms if source_duration_ms <= 0 else source_duration_ms):
        violations.append(ValidationViolation(code="bounds_invalid", message="Clip in_ms/out_ms out of source bounds."))

    clip_dur_s = max(0.1, (out_ms - in_ms) / 1000.0)
    if clip_dur_s < 3.0 or clip_dur_s > 600.0:
        violations.append(ValidationViolation(code="duration_invalid", message="Clip duration must be between 3s and 600s."))

    events = list(plan.get("events") or [])
    flash_timestamps: list[float] = []
    valid_events: list[dict[str, Any]] = []
    major_count = 0

    for evt in events:
        t = float(evt.get("t", 0.0))
        dur = float(evt.get("dur", 0.3))
        etype = str(evt.get("type", ""))
        if t < 0 or (t + dur) > clip_dur_s + 0.05:
            violations.append(
                ValidationViolation(code="event_out_of_bounds", message=f"Event '{etype}' at {t}s exceeds clip duration.")
            )
            continue

        asset_id = evt.get("asset_id")
        if asset_id and str(asset_id) not in licensed_asset_ids:
            violations.append(
                ValidationViolation(code="unlicensed_asset", message=f"Asset '{asset_id}' is missing or unlicensed.")
            )
            continue

        if etype in {"impact_frame", "glitch"}:
            if reduce_flashing:
                violations.append(
                    ValidationViolation(code="photosensitivity_disabled", message="Flashing/glitch disabled by user setting.")
                )
                continue
            if etype == "impact_frame" and dur > 0.12:
                evt = {**evt, "dur": 0.08}
            flash_timestamps.append(t)

        if etype in {"impact_frame", "speed_lines", "glitch", "freeze"}:
            major_count += 1

        # Clamp audio SFX gain
        if etype in {"sfx", "sfx_whoosh"}:
            gain = float(evt.get("gain_db", -8.0))
            evt = {**evt, "gain_db": max(-30.0, min(3.0, gain))}

        valid_events.append(evt)

    # WCAG 2.3.1: <= 3 high-contrast flashes within any 1-second window
    flash_timestamps.sort()
    for i, ts in enumerate(flash_timestamps):
        window_flashes = [x for x in flash_timestamps[i:] if x - ts <= 1.0]
        if len(window_flashes) > 3:
            violations.append(
                ValidationViolation(code="wcag_flash_limit", message="Exceeds WCAG 2.3.1 max 3 flashes per second.")
            )
            break

    # Compatibility check: no forbidden overlapping pairs
    for i in range(len(valid_events)):
        for j in range(i + 1, len(valid_events)):
            e1, e2 = valid_events[i], valid_events[j]
            pair = frozenset({str(e1.get("type")), str(e2.get("type"))})
            if pair in INCOMPATIBLE_PAIRS:
                t1, d1 = float(e1.get("t", 0)), float(e1.get("dur", 0.3))
                t2, d2 = float(e2.get("t", 0)), float(e2.get("dur", 0.3))
                if min(t1 + d1, t2 + d2) > max(t1, t2):
                    violations.append(
                        ValidationViolation(code="incompatible_effects", message=f"Overlapping incompatible effects: {tuple(pair)}")
                    )

    # Global density cap: max 1 major effect per 4s
    if major_count > max(1, int(clip_dur_s / 4.0)):
        violations.append(
            ValidationViolation(code="density_cap_exceeded", message="Major effect density exceeds 1 per 4 seconds.")
        )

    # Check LUT / music asset licenses
    grade = plan.get("grade") or {}
    if grade.get("lut_asset_id") and str(grade["lut_asset_id"]) not in licensed_asset_ids:
        violations.append(ValidationViolation(code="unlicensed_asset", message="LUT asset unlicensed or missing."))

    audio = plan.get("audio") or {}
    if audio.get("music_asset_id") and str(audio["music_asset_id"]) not in licensed_asset_ids:
        violations.append(ValidationViolation(code="unlicensed_asset", message="Music asset unlicensed or missing."))

    sanitized = {**plan, "events": valid_events}
    return PlanValidationResult(valid=len(violations) == 0, violations=violations, sanitized_plan=sanitized)
