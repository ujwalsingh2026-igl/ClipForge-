"""Registers deterministic ClipForge services as controlled tools in ToolRegistry."""

from pathlib import Path
from typing import Any

from pydantic import Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agentic import QualityEvaluation, ScoringProposal
from app.models.core import (
    Approval,
    Asset,
    CandidateClip,
    Caption,
    EditingTemplate,
    ExportProfile,
    FeatureWindow,
    GeneratedClip,
    Scene,
    Transcript,
    TranscriptSegment,
    VideoSource,
)
from app.pipeline.captions import generate_ass_subtitles, validate_caption_words
from app.pipeline.plan_validator import validate_render_plan
from app.pipeline.qc import run_deterministic_qc
from app.pipeline.scoring import DEFAULT_SCORING_WEIGHTS, score_feature_windows, select_non_overlapping_candidates
from app.storage.backend import get_storage
from app.tools.registry import StrictToolInput, ToolContext, ToolRegistry


class SourceIdInput(StrictToolInput):
    source_id: str


class WindowBoundsInput(StrictToolInput):
    source_id: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)


class SaveAnnotationsInput(StrictToolInput):
    source_id: str
    annotations: list[dict[str, Any]]


class RunScorerInput(StrictToolInput):
    source_id: str
    min_duration_ms: int = 15000
    max_duration_ms: int = 60000
    clip_count: int = 10
    agent_boosts: dict[int, float] = Field(default_factory=dict)


class ValidatePlanInput(StrictToolInput):
    source_id: str
    plan: dict[str, Any]
    reduce_flashing: bool = False


class SaveCaptionsInput(StrictToolInput):
    clip_id: str
    language: str = "en"
    style: dict[str, Any]
    words: list[dict[str, Any]]
    safe_area: dict[str, int] = Field(default_factory=lambda: {"top": 130, "bottom": 270, "left": 60, "right": 120})


class RunQCInput(StrictToolInput):
    clip_id: str
    source_id: str
    revision_attempt: int = 0


class SaveProposalInput(StrictToolInput):
    workflow_id: str | None = None
    sample_size: int
    current_weights: dict[str, float]
    proposed_weights: dict[str, float]
    insights_summary: str
    metrics_snapshot: dict[str, Any] = Field(default_factory=dict)


def build_clipforge_tool_registry() -> ToolRegistry:
    """Create and populate the ClipForge ToolRegistry with exact agent allow-lists."""
    reg = ToolRegistry()

    async def _read_transcript(db: AsyncSession, ctx: ToolContext, args: SourceIdInput) -> dict[str, Any]:
        src = (
            await db.execute(
                select(VideoSource).where(VideoSource.id == args.source_id, VideoSource.organization_id == ctx.organization_id)
            )
        ).scalar_one()
        tr = (await db.execute(select(Transcript).where(Transcript.source_id == src.id))).scalar_one_or_none()
        if tr is None:
            return {"language": "en", "no_speech": True, "segments": []}
        segs = (
            await db.execute(
                select(TranscriptSegment).where(TranscriptSegment.transcript_id == tr.id).order_by(TranscriptSegment.idx)
            )
        ).scalars().all()
        return {
            "language": tr.language,
            "no_speech": tr.no_speech,
            "segments": [{"idx": s.idx, "start_ms": s.start_ms, "end_ms": s.end_ms, "text": s.text} for s in segs],
        }

    async def _read_feature_windows(db: AsyncSession, ctx: ToolContext, args: SourceIdInput) -> dict[str, Any]:
        src = (
            await db.execute(
                select(VideoSource).where(VideoSource.id == args.source_id, VideoSource.organization_id == ctx.organization_id)
            )
        ).scalar_one()
        rows = (
            await db.execute(select(FeatureWindow).where(FeatureWindow.source_id == src.id).order_by(FeatureWindow.start_ms))
        ).scalars().all()
        return {
            "windows": [
                {"idx": i, "start_ms": r.start_ms, "end_ms": r.end_ms, "features": r.features, "degraded": r.degraded}
                for i, r in enumerate(rows)
            ]
        }

    async def _read_scenes(db: AsyncSession, ctx: ToolContext, args: SourceIdInput) -> dict[str, Any]:
        src = (
            await db.execute(
                select(VideoSource).where(VideoSource.id == args.source_id, VideoSource.organization_id == ctx.organization_id)
            )
        ).scalar_one()
        rows = (await db.execute(select(Scene).where(Scene.source_id == src.id).order_by(Scene.idx))).scalars().all()
        return {"scenes": [{"idx": s.idx, "start_ms": s.start_ms, "end_ms": s.end_ms} for s in rows]}

    async def _validate_time_bounds(db: AsyncSession, ctx: ToolContext, args: WindowBoundsInput) -> dict[str, Any]:
        src = (
            await db.execute(
                select(VideoSource).where(VideoSource.id == args.source_id, VideoSource.organization_id == ctx.organization_id)
            )
        ).scalar_one()
        max_dur = src.duration_ms or 30000
        ok = 0 <= args.start_ms < args.end_ms <= max_dur and (args.end_ms - args.start_ms) >= 3000
        return {"valid": ok, "source_duration_ms": max_dur}

    async def _run_scorer(db: AsyncSession, ctx: ToolContext, args: RunScorerInput) -> dict[str, Any]:
        src = (
            await db.execute(
                select(VideoSource).where(VideoSource.id == args.source_id, VideoSource.organization_id == ctx.organization_id)
            )
        ).scalar_one()
        rows = (
            await db.execute(select(FeatureWindow).where(FeatureWindow.source_id == src.id).order_by(FeatureWindow.start_ms))
        ).scalars().all()
        fw_dicts = [
            {
                "start_ms": r.start_ms,
                "end_ms": r.end_ms,
                "text": r.features.get("text", ""),
                "features": r.features,
                "degraded": r.degraded,
            }
            for r in rows
        ]
        ranked = score_feature_windows(
            fw_dicts,
            min_duration_ms=args.min_duration_ms,
            max_duration_ms=args.max_duration_ms,
            agent_boosts=args.agent_boosts,
        )
        selected = select_non_overlapping_candidates(ranked, clip_count=args.clip_count)
        return {"selected": selected}

    async def _list_licensed_assets(db: AsyncSession, ctx: ToolContext, _args: StrictToolInput) -> dict[str, Any]:
        rows = (
            await db.execute(
                select(Asset).where(
                    or_(Asset.organization_id.is_(None), Asset.organization_id == ctx.organization_id),
                    Asset.license.is_not(None),
                )
            )
        ).scalars().all()
        return {
            "assets": [
                {"id": a.id, "kind": a.kind, "name": a.name, "license": a.license, "tags": a.tags}
                for a in rows
            ]
        }

    async def _validate_plan(db: AsyncSession, ctx: ToolContext, args: ValidatePlanInput) -> dict[str, Any]:
        src = (
            await db.execute(
                select(VideoSource).where(VideoSource.id == args.source_id, VideoSource.organization_id == ctx.organization_id)
            )
        ).scalar_one()
        asset_rows = (
            await db.execute(
                select(Asset.id).where(
                    or_(Asset.organization_id.is_(None), Asset.organization_id == ctx.organization_id),
                    Asset.license.is_not(None),
                )
            )
        ).scalars().all()
        res = validate_render_plan(
            args.plan,
            source_duration_ms=src.duration_ms or 30000,
            licensed_asset_ids=set(asset_rows),
            reduce_flashing=args.reduce_flashing,
        )
        return res.model_dump()

    async def _save_captions(db: AsyncSession, ctx: ToolContext, args: SaveCaptionsInput) -> dict[str, Any]:
        clip = (
            await db.execute(
                select(GeneratedClip).where(GeneratedClip.id == args.clip_id, GeneratedClip.organization_id == ctx.organization_id)
            )
        ).scalar_one()
        clip_dur_s = max(1.0, (clip.end_ms - clip.start_ms) / 1000.0)
        warnings = validate_caption_words(args.words, clip_duration_s=clip_dur_s)
        ass_content = generate_ass_subtitles(args.words, style=args.style, safe_area=args.safe_area)
        ass_key = f"org/{ctx.organization_id}/clips/{clip.id}/captions_v{clip.version}.ass"
        get_storage().put_bytes(ass_key, ass_content.encode("utf-8"))

        existing_cap = (await db.execute(select(Caption).where(Caption.clip_id == clip.id))).scalar_one_or_none()
        if existing_cap:
            existing_cap.language = args.language
            existing_cap.style = args.style
            existing_cap.words = args.words
            existing_cap.ass_storage_key = ass_key
        else:
            db.add(
                Caption(
                    clip_id=clip.id,
                    language=args.language,
                    style=args.style,
                    words=args.words,
                    ass_storage_key=ass_key,
                )
            )
        await db.flush()
        return {"ass_storage_key": ass_key, "warnings": warnings}

    async def _run_qc(db: AsyncSession, ctx: ToolContext, args: RunQCInput) -> dict[str, Any]:
        clip = (
            await db.execute(
                select(GeneratedClip).where(GeneratedClip.id == args.clip_id, GeneratedClip.organization_id == ctx.organization_id)
            )
        ).scalar_one()
        src = (
            await db.execute(
                select(VideoSource).where(VideoSource.id == args.source_id, VideoSource.organization_id == ctx.organization_id)
            )
        ).scalar_one()
        asset_rows = (
            await db.execute(
                select(Asset.id).where(
                    or_(Asset.organization_id.is_(None), Asset.organization_id == ctx.organization_id),
                    Asset.license.is_not(None),
                )
            )
        ).scalars().all()
        cap = (await db.execute(select(Caption).where(Caption.clip_id == clip.id))).scalar_one_or_none()
        clip_path: Path | None = get_storage().get_path(clip.storage_key) if clip.storage_key else None
        res = run_deterministic_qc(
            clip_path=clip_path,
            expected_duration_ms=clip.duration_ms or (clip.end_ms - clip.start_ms),
            render_plan=clip.render_plan or {},
            licensed_asset_ids=set(asset_rows),
            captions_words=cap.words if cap else [],
            source_duration_ms=src.duration_ms or 30000,
        )
        return res

    async def _get_export_profiles(db: AsyncSession, ctx: ToolContext, _args: StrictToolInput) -> dict[str, Any]:
        rows = (
            await db.execute(
                select(ExportProfile).where(
                    or_(ExportProfile.organization_id.is_(None), ExportProfile.organization_id == ctx.organization_id)
                )
            )
        ).scalars().all()
        return {
            "profiles": [
                {
                    "key": p.key,
                    "platform": p.platform,
                    "max_duration_s": p.max_duration_s,
                    "metadata_limits": p.metadata_limits,
                    "safe_area": p.safe_area,
                }
                for p in rows
            ]
        }

    async def _read_approval_stats(db: AsyncSession, ctx: ToolContext, _args: StrictToolInput) -> dict[str, Any]:
        rows = (
            await db.execute(
                select(Approval)
                .join(GeneratedClip, GeneratedClip.id == Approval.clip_id)
                .where(GeneratedClip.organization_id == ctx.organization_id)
            )
        ).scalars().all()
        approved = sum(1 for a in rows if a.decision == "approved")
        rejected = sum(1 for a in rows if a.decision == "rejected")
        reasons: dict[str, int] = {}
        for a in rows:
            if a.decision == "rejected":
                for rc in a.reason_codes or []:
                    reasons[rc] = reasons.get(rc, 0) + 1
        return {"total": len(rows), "approved": approved, "rejected": rejected, "reason_counts": reasons}

    async def _save_proposal(db: AsyncSession, ctx: ToolContext, args: SaveProposalInput) -> dict[str, Any]:
        prop = ScoringProposal(
            organization_id=ctx.organization_id,
            workflow_id=args.workflow_id,
            status="draft",
            sample_size=args.sample_size,
            current_weights=args.current_weights,
            proposed_weights=args.proposed_weights,
            insights_summary=args.insights_summary,
            metrics_snapshot=args.metrics_snapshot,
        )
        db.add(prop)
        await db.flush()
        return {"proposal_id": prop.id, "status": "draft"}

    reg.register(
        tool_id="tool.media.read_transcript",
        allowed_agents={"content_analysis", "highlight_discovery", "storytelling"},
        input_schema=SourceIdInput,
        handler=_read_transcript,
    )
    reg.register(
        tool_id="tool.media.read_feature_windows",
        allowed_agents={"content_analysis", "highlight_discovery"},
        input_schema=SourceIdInput,
        handler=_read_feature_windows,
    )
    reg.register(
        tool_id="tool.media.read_scenes",
        allowed_agents={"content_analysis", "storytelling"},
        input_schema=SourceIdInput,
        handler=_read_scenes,
    )
    reg.register(
        tool_id="tool.story.validate_time_bounds",
        allowed_agents={"storytelling"},
        input_schema=WindowBoundsInput,
        handler=_validate_time_bounds,
    )
    reg.register(
        tool_id="tool.scoring.run_heuristic_scorer",
        allowed_agents={"highlight_discovery"},
        input_schema=RunScorerInput,
        handler=_run_scorer,
    )
    reg.register(
        tool_id="tool.assets.list_licensed",
        allowed_agents={"editing_director", "caption_audio"},
        input_schema=StrictToolInput,
        handler=_list_licensed_assets,
    )
    reg.register(
        tool_id="tool.render.validate_plan",
        allowed_agents={"editing_director"},
        input_schema=ValidatePlanInput,
        handler=_validate_plan,
    )
    reg.register(
        tool_id="tool.captions.save",
        allowed_agents={"caption_audio"},
        input_schema=SaveCaptionsInput,
        handler=_save_captions,
    )
    reg.register(
        tool_id="tool.qc.run_ffprobe_checks",
        allowed_agents={"quality_control"},
        input_schema=RunQCInput,
        handler=_run_qc,
    )
    reg.register(
        tool_id="tool.export.get_profiles",
        allowed_agents={"platform_optimization", "caption_audio"},
        input_schema=StrictToolInput,
        handler=_get_export_profiles,
    )
    reg.register(
        tool_id="tool.analytics.read_approval_stats",
        allowed_agents={"learning_feedback"},
        input_schema=StrictToolInput,
        handler=_read_approval_stats,
    )
    reg.register(
        tool_id="tool.learning.save_proposal",
        allowed_agents={"learning_feedback"},
        input_schema=SaveProposalInput,
        handler=_save_proposal,
    )
    return reg
