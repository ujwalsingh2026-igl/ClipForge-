"""LangGraph Orchestrator Agent owning ClipForge workflow state, checkpoints, QC loops, and limits."""

from datetime import UTC, datetime
from typing import Any, TypedDict
import uuid

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.schemas import ContentAnalysisOutput, StorytellingOutput
from app.agents.specialists import (
    CaptionAudioAgent,
    ContentAnalysisAgent,
    EditingDirectorAgent,
    HighlightDiscoveryAgent,
    PlatformOptimizationAgent,
    QualityControlAgent,
    StorytellingAgent,
)
from app.ai_gateway.gateway import BudgetExceededError
from app.core.config import get_settings
from app.models.agentic import QualityEvaluation, RevisionHistory, WorkflowCheckpoint, WorkflowExecution
from app.models.core import (
    CandidateClip,
    FeatureWindow,
    GeneratedClip,
    ProcessingJob,
    Scene,
    Transcript,
    TranscriptSegment,
    TranscriptWord,
    VideoSource,
)
from app.pipeline.asr import build_utterance_windows, transcribe_media
from app.pipeline.ffmpeg_engine import render_clip_deterministic
from app.pipeline.vision import analyze_visual_signals, build_feature_windows_summary
from app.services.audit import create_notification, record_audit
from app.storage.backend import get_storage
from app.tools.clipforge_tools import build_clipforge_tool_registry


class ClipForgeWorkflowState(TypedDict, total=False):
    workflow_id: str
    organization_id: str
    project_id: str
    source_id: str
    user_id: str
    execution_mode: str
    template_id: str | None
    clip_count: int
    min_duration_ms: int
    max_duration_ms: int
    max_qc_revisions: int
    current_node: str
    status: str
    degraded_flags: list[str]
    no_speech: bool
    feature_windows: list[dict[str, Any]]
    analysis_output: dict[str, Any]
    selected_candidates: list[dict[str, Any]]
    active_candidate_idx: int
    active_clip_id: str | None
    active_story: dict[str, Any]
    active_plan: dict[str, Any]
    active_ass_key: str | None
    qc_revision_attempt: int
    qc_verdict: str
    qc_feedback: str | None
    generated_clip_ids: list[str]
    pause_reason: str | None


class OrchestratorAgent:
    """LangGraph-powered Orchestrator Agent owning workflow execution and checkpoints."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.tools = build_clipforge_tool_registry()
        self.content_agent = ContentAnalysisAgent()
        self.highlight_agent = HighlightDiscoveryAgent()
        self.story_agent = StorytellingAgent()
        self.editing_agent = EditingDirectorAgent()
        self.caption_agent = CaptionAudioAgent()
        self.qc_agent = QualityControlAgent()
        self.platform_agent = PlatformOptimizationAgent()

    async def _save_checkpoint(self, wf: WorkflowExecution, node_name: str, state: ClipForgeWorkflowState) -> None:
        wf.current_node = node_name
        cp = WorkflowCheckpoint(
            workflow_id=wf.id,
            checkpoint_ns="main",
            checkpoint_id=str(uuid.uuid4()),
            node_name=node_name,
            state_json={k: v for k, v in state.items() if k != "feature_windows"},
            channel_versions={"node": node_name},
        )
        self.db.add(cp)
        await self.db.flush()

    async def _check_cancel_or_wallclock(self, wf: WorkflowExecution) -> bool:
        await self.db.refresh(wf)
        if wf.cancel_requested:
            wf.status = "cancelled"
            wf.finished_at = datetime.now(UTC)
            await self.db.commit()
            return True
        if wf.started_at:
            elapsed = (datetime.now(UTC) - wf.started_at.replace(tzinfo=UTC)).total_seconds()
            max_wall = float((wf.budget_policy or {}).get("max_wall_clock_s", 1800))
            if elapsed > max_wall:
                wf.status = "paused_budget"
                wf.paused_at = datetime.now(UTC)
                wf.error_code = "wall_clock_limit"
                wf.error_message = "Workflow paused: execution duration ceiling reached."
                await self.db.commit()
                return True
        return False

    def build_graph(self, wf: WorkflowExecution):
        """Construct the LangGraph StateGraph for autonomous clip production."""
        use_cloud = wf.execution_mode == "agentic"

        async def node_asr_cv(state: ClipForgeWorkflowState) -> ClipForgeWorkflowState:
            if await self._check_cancel_or_wallclock(wf):
                return {**state, "status": wf.status}

            src = (await self.db.execute(select(VideoSource).where(VideoSource.id == state["source_id"]))).scalar_one()
            storage = get_storage()
            media_path = storage.get_path(src.storage_key) if src.storage_key else None
            dur_ms = src.duration_ms or 30000

            # Deterministic ASR (faster-whisper)
            asr = transcribe_media(media_path, duration_ms=dur_ms, language_override=src.language, title_hint=src.title)
            existing_tr = (await self.db.execute(select(Transcript).where(Transcript.source_id == src.id))).scalar_one_or_none()
            if existing_tr is None:
                tr = Transcript(
                    source_id=src.id,
                    language=asr.language,
                    language_confidence=asr.language_confidence,
                    model=asr.model,
                    no_speech=asr.no_speech,
                    full_text=asr.full_text,
                )
                self.db.add(tr)
                await self.db.flush()
                for seg in asr.segments:
                    seg_row = TranscriptSegment(
                        transcript_id=tr.id,
                        idx=seg.idx,
                        start_ms=seg.start_ms,
                        end_ms=seg.end_ms,
                        text=seg.text,
                        avg_logprob=seg.avg_logprob,
                    )
                    self.db.add(seg_row)
                    await self.db.flush()
                    for w_idx, wd in enumerate(seg.words):
                        self.db.add(
                            TranscriptWord(
                                segment_id=seg_row.id,
                                idx=w_idx,
                                start_ms=wd.start_ms,
                                end_ms=wd.end_ms,
                                word=wd.word,
                                probability=wd.probability,
                                is_emphasis=wd.is_emphasis,
                            )
                        )

            # Deterministic CV / Scenes
            vision = analyze_visual_signals(media_path, duration_ms=dur_ms)
            existing_scenes = (await self.db.execute(select(Scene).where(Scene.source_id == src.id))).scalars().all()
            if not existing_scenes:
                for sc in vision.scenes:
                    self.db.add(Scene(source_id=src.id, idx=sc.idx, start_ms=sc.start_ms, end_ms=sc.end_ms))

            raw_windows = build_utterance_windows(
                asr.segments,
                duration_ms=dur_ms,
                min_duration_ms=state["min_duration_ms"],
                max_duration_ms=state["max_duration_ms"],
            )
            fw_list = build_feature_windows_summary(raw_windows, vision, no_speech=asr.no_speech)
            existing_fw = (await self.db.execute(select(FeatureWindow).where(FeatureWindow.source_id == src.id))).scalars().all()
            if not existing_fw:
                for fw in fw_list:
                    self.db.add(
                        FeatureWindow(
                            source_id=src.id,
                            start_ms=fw["start_ms"],
                            end_ms=fw["end_ms"],
                            features={**fw["features"], "text": fw["text"]},
                            degraded=fw["degraded"],
                            analysis_version="v2.0",
                        )
                    )

            self.db.add(
                ProcessingJob(
                    organization_id=wf.organization_id,
                    source_id=src.id,
                    workflow_id=wf.id,
                    type="transcribe",
                    status="succeeded",
                    progress=100,
                    stage="asr_cv_complete",
                    attempt=1,
                    created_by=wf.created_by,
                    started_at=datetime.now(UTC),
                    finished_at=datetime.now(UTC),
                )
            )
            src.status = "analyzed"
            degraded = list(set((state.get("degraded_flags") or []) + vision.degraded_flags + (["no_speech"] if asr.no_speech else [])))
            wf.degraded_flags = degraded
            next_state: ClipForgeWorkflowState = {
                **state,
                "current_node": "content_analysis",
                "no_speech": asr.no_speech,
                "feature_windows": fw_list,
                "degraded_flags": degraded,
            }
            await self._save_checkpoint(wf, "dispatch_asr_cv", next_state)
            await self.db.commit()
            return next_state

        async def node_content_analysis(state: ClipForgeWorkflowState) -> ClipForgeWorkflowState:
            if await self._check_cancel_or_wallclock(wf):
                return {**state, "status": wf.status}
            try:
                out, deg = await self.content_agent.run(
                    self.db,
                    self.tools,
                    org_id=state["organization_id"],
                    workflow_id=wf.id,
                    user_id=state["user_id"],
                    source_id=state["source_id"],
                    windows=state.get("feature_windows") or [],
                    no_speech=bool(state.get("no_speech")),
                    use_cloud_ai=use_cloud and wf.execution_mode == "agentic",
                )
            except BudgetExceededError as exc:
                wf.status = "paused_budget"
                wf.paused_at = datetime.now(UTC)
                wf.error_code = "ai_budget_exhausted"
                wf.error_message = str(exc)
                await create_notification(
                    self.db,
                    user_id=wf.created_by,
                    organization_id=wf.organization_id,
                    notif_type="budget_paused",
                    title="Workflow paused: AI budget limit reached",
                    body="Top up workflow budget or resume in Classic Fallback mode.",
                    link=f"/workflows/{wf.id}",
                )
                await self.db.commit()
                return {**state, "status": "paused_budget", "pause_reason": str(exc)}

            degraded = list(state.get("degraded_flags") or [])
            if deg and "llm_degraded" not in degraded:
                degraded.append("llm_degraded")
            next_state: ClipForgeWorkflowState = {
                **state,
                "current_node": "highlight_discovery",
                "analysis_output": out.model_dump(),
                "degraded_flags": degraded,
            }
            await self._save_checkpoint(wf, "content_analysis", next_state)
            await self.db.commit()
            return next_state

        async def node_highlight_discovery(state: ClipForgeWorkflowState) -> ClipForgeWorkflowState:
            if await self._check_cancel_or_wallclock(wf):
                return {**state, "status": wf.status}
            analysis = ContentAnalysisOutput.model_validate(state["analysis_output"])
            try:
                selected, _out = await self.highlight_agent.run(
                    self.db,
                    self.tools,
                    org_id=state["organization_id"],
                    workflow_id=wf.id,
                    user_id=state["user_id"],
                    source_id=state["source_id"],
                    analysis=analysis,
                    clip_count=state["clip_count"],
                    min_duration_ms=state["min_duration_ms"],
                    max_duration_ms=state["max_duration_ms"],
                    use_cloud_ai=use_cloud and wf.execution_mode == "agentic",
                )
            except BudgetExceededError as exc:
                wf.status = "paused_budget"
                wf.paused_at = datetime.now(UTC)
                wf.error_code = "ai_budget_exhausted"
                wf.error_message = str(exc)
                await self.db.commit()
                return {**state, "status": "paused_budget", "pause_reason": str(exc)}

            for c in selected:
                cand_row = CandidateClip(
                    source_id=state["source_id"],
                    rank=c["rank"],
                    start_ms=c["start_ms"],
                    end_ms=c["end_ms"],
                    heuristic_score=c["heuristic_score"],
                    confidence=c["confidence"],
                    scoring_profile="default_v1",
                    components=c["components"],
                    penalties=c["penalties"],
                    tags=["highlight"],
                    flags=c.get("flags", []),
                    model_versions={"asr": get_settings().whisper_model_size, "mode": wf.execution_mode},
                )
                self.db.add(cand_row)
                await self.db.flush()
                c["candidate_id"] = cand_row.id

            next_state: ClipForgeWorkflowState = {
                **state,
                "current_node": "storytelling" if selected else "safe_exit",
                "selected_candidates": selected,
                "active_candidate_idx": 0,
                "generated_clip_ids": [],
            }
            await self._save_checkpoint(wf, "highlight_discovery", next_state)
            await self.db.commit()
            return next_state

        async def node_storytelling(state: ClipForgeWorkflowState) -> ClipForgeWorkflowState:
            if await self._check_cancel_or_wallclock(wf):
                return {**state, "status": wf.status}
            cands = state["selected_candidates"]
            idx = state.get("active_candidate_idx", 0)
            cand = cands[idx]
            src = (await self.db.execute(select(VideoSource).where(VideoSource.id == state["source_id"]))).scalar_one()

            try:
                story = await self.story_agent.run(
                    self.db,
                    self.tools,
                    org_id=state["organization_id"],
                    workflow_id=wf.id,
                    user_id=state["user_id"],
                    source_id=state["source_id"],
                    candidate=cand,
                    source_title=src.title,
                    use_cloud_ai=use_cloud and wf.execution_mode == "agentic",
                )
            except BudgetExceededError as exc:
                wf.status = "paused_budget"
                wf.paused_at = datetime.now(UTC)
                wf.error_code = "ai_budget_exhausted"
                wf.error_message = str(exc)
                await self.db.commit()
                return {**state, "status": "paused_budget", "pause_reason": str(exc)}

            clip = GeneratedClip(
                organization_id=state["organization_id"],
                candidate_id=cand["candidate_id"],
                source_id=state["source_id"],
                template_id=state.get("template_id"),
                version=1,
                start_ms=story.refined_start_ms,
                end_ms=story.refined_end_ms,
                title=story.working_title,
                description=story.story_rationale,
                hashtags=["#shorts", "#clipforge"],
                status="pending",
                created_by=state["user_id"],
            )
            self.db.add(clip)
            await self.db.flush()

            next_state: ClipForgeWorkflowState = {
                **state,
                "current_node": "editing_director",
                "active_clip_id": clip.id,
                "active_story": story.model_dump(),
                "qc_revision_attempt": 0,
                "qc_feedback": None,
                "generated_clip_ids": [*(state.get("generated_clip_ids") or []), clip.id],
            }
            await self._save_checkpoint(wf, "storytelling", next_state)
            await self.db.commit()
            return next_state

        async def node_editing_director(state: ClipForgeWorkflowState) -> ClipForgeWorkflowState:
            if await self._check_cancel_or_wallclock(wf):
                return {**state, "status": wf.status}
            src = (await self.db.execute(select(VideoSource).where(VideoSource.id == state["source_id"]))).scalar_one()
            story = StorytellingOutput.model_validate(state["active_story"])
            attempt = int(state.get("qc_revision_attempt", 0)) + 1
            try:
                plan = await self.editing_agent.run(
                    self.db,
                    self.tools,
                    org_id=state["organization_id"],
                    workflow_id=wf.id,
                    user_id=state["user_id"],
                    source_id=state["source_id"],
                    clip_id=state["active_clip_id"] or "",
                    story=story,
                    template_id=state.get("template_id"),
                    source_asset_key=src.storage_key or "",
                    qc_feedback=state.get("qc_feedback"),
                    attempt=attempt,
                    use_cloud_ai=use_cloud and wf.execution_mode == "agentic",
                )
            except BudgetExceededError as exc:
                wf.status = "paused_budget"
                wf.paused_at = datetime.now(UTC)
                wf.error_code = "ai_budget_exhausted"
                wf.error_message = str(exc)
                await self.db.commit()
                return {**state, "status": "paused_budget", "pause_reason": str(exc)}

            clip = (await self.db.execute(select(GeneratedClip).where(GeneratedClip.id == state["active_clip_id"]))).scalar_one()
            clip.render_plan = plan
            next_state: ClipForgeWorkflowState = {**state, "current_node": "caption_audio", "active_plan": plan}
            await self._save_checkpoint(wf, "editing_director", next_state)
            await self.db.commit()
            return next_state

        async def node_caption_audio(state: ClipForgeWorkflowState) -> ClipForgeWorkflowState:
            if await self._check_cancel_or_wallclock(wf):
                return {**state, "status": wf.status}
            clip = (await self.db.execute(select(GeneratedClip).where(GeneratedClip.id == state["active_clip_id"]))).scalar_one()
            # Extract words overlapping clip bounds
            tr = (await self.db.execute(select(Transcript).where(Transcript.source_id == state["source_id"]))).scalar_one_or_none()
            words_payload: list[dict[str, Any]] = []
            if tr:
                segs = (await self.db.execute(select(TranscriptSegment).where(TranscriptSegment.transcript_id == tr.id))).scalars().all()
                for s in segs:
                    w_rows = (await self.db.execute(select(TranscriptWord).where(TranscriptWord.segment_id == s.id))).scalars().all()
                    for w in w_rows:
                        if w.end_ms >= clip.start_ms and w.start_ms <= clip.end_ms:
                            t0 = max(0.0, (w.start_ms - clip.start_ms) / 1000.0)
                            t1 = max(t0 + 0.05, (w.end_ms - clip.start_ms) / 1000.0)
                            words_payload.append({"t0": round(t0, 3), "t1": round(t1, 3), "text": w.word, "emphasis": w.is_emphasis})

            if not words_payload:
                words_payload = [{"t0": 0.0, "t1": 2.0, "text": clip.title or "ClipForge", "emphasis": True}]

            try:
                _cap_out, ass_key = await self.caption_agent.run(
                    self.db,
                    self.tools,
                    org_id=state["organization_id"],
                    workflow_id=wf.id,
                    user_id=state["user_id"],
                    clip_id=clip.id,
                    words=words_payload,
                    attempt=int(state.get("qc_revision_attempt", 0)) + 1,
                    use_cloud_ai=use_cloud and wf.execution_mode == "agentic",
                )
            except BudgetExceededError as exc:
                wf.status = "paused_budget"
                wf.paused_at = datetime.now(UTC)
                wf.error_code = "ai_budget_exhausted"
                wf.error_message = str(exc)
                await self.db.commit()
                return {**state, "status": "paused_budget", "pause_reason": str(exc)}

            next_state: ClipForgeWorkflowState = {**state, "current_node": "dispatch_render", "active_ass_key": ass_key}
            await self._save_checkpoint(wf, "caption_audio", next_state)
            await self.db.commit()
            return next_state

        async def node_render(state: ClipForgeWorkflowState) -> ClipForgeWorkflowState:
            if await self._check_cancel_or_wallclock(wf):
                return {**state, "status": wf.status}
            clip = (await self.db.execute(select(GeneratedClip).where(GeneratedClip.id == state["active_clip_id"]))).scalar_one()
            src = (await self.db.execute(select(VideoSource).where(VideoSource.id == state["source_id"]))).scalar_one()
            storage = get_storage()
            rev_num = int(state.get("qc_revision_attempt", 0)) + 1
            prev_hash = clip.content_hash
            prev_ver = clip.version

            out_key = f"org/{state['organization_id']}/clips/{clip.id}/v{rev_num}.mp4"
            thumb_key = f"org/{state['organization_id']}/clips/{clip.id}/v{rev_num}_thumb.jpg"
            src_path = storage.get_path(src.storage_key) if src.storage_key else None
            ass_path = storage.get_path(state["active_ass_key"]) if state.get("active_ass_key") else None

            res = render_clip_deterministic(
                src_path=src_path,
                out_path=storage.get_path(out_key),
                thumb_path=storage.get_path(thumb_key),
                plan=state["active_plan"],
                ass_path=ass_path,
            )
            clip.version = rev_num
            clip.storage_key = out_key
            clip.thumbnail_key = thumb_key if storage.exists(thumb_key) else None
            clip.content_hash = res.content_hash
            clip.duration_ms = res.duration_ms
            clip.width = res.width
            clip.height = res.height
            clip.degraded = res.degraded
            clip.status = "rendering"

            if rev_num > 1:
                self.db.add(
                    RevisionHistory(
                        organization_id=state["organization_id"],
                        clip_id=clip.id,
                        from_version=prev_ver,
                        to_version=rev_num,
                        previous_content_hash=prev_hash,
                        new_content_hash=res.content_hash,
                        triggered_by_type="qc_agent",
                        workflow_id=wf.id,
                        reason=state.get("qc_feedback") or "Autonomous QC revision",
                        edl_diff={"revision": rev_num},
                    )
                )

            next_state: ClipForgeWorkflowState = {**state, "current_node": "quality_control"}
            await self._save_checkpoint(wf, "dispatch_render", next_state)
            await self.db.commit()
            return next_state

        async def node_quality_control(state: ClipForgeWorkflowState) -> ClipForgeWorkflowState:
            if await self._check_cancel_or_wallclock(wf):
                return {**state, "status": wf.status}
            clip = (await self.db.execute(select(GeneratedClip).where(GeneratedClip.id == state["active_clip_id"]))).scalar_one()
            rev_attempt = int(state.get("qc_revision_attempt", 0))
            qc_out, qc_raw = await self.qc_agent.run(
                self.db,
                self.tools,
                org_id=state["organization_id"],
                workflow_id=wf.id,
                user_id=state["user_id"],
                source_id=state["source_id"],
                clip_id=clip.id,
                revision_attempt=rev_attempt,
                max_qc_revisions=int(state.get("max_qc_revisions", 2)),
            )
            self.db.add(
                QualityEvaluation(
                    organization_id=state["organization_id"],
                    workflow_id=wf.id,
                    clip_id=clip.id,
                    clip_version=clip.version,
                    content_hash=clip.content_hash or "",
                    revision_attempt=rev_attempt,
                    verdict=qc_out.verdict,
                    qc_score=qc_out.qc_score,
                    deterministic_checks=qc_raw["checks"],
                    defects=[d.model_dump() for d in qc_out.defects],
                )
            )
            if qc_out.verdict == "pass":
                clip.status = "ready_for_review"
            elif qc_out.verdict == "fail_manual_review":
                clip.status = "ready_for_review"
                clip.degraded = True

            feedback = "; ".join(d.remediation_hint for d in qc_out.defects) if qc_out.defects else None
            next_state: ClipForgeWorkflowState = {
                **state,
                "qc_verdict": qc_out.verdict,
                "qc_feedback": feedback,
                "qc_revision_attempt": rev_attempt + (1 if qc_out.verdict in {"revise_editing", "revise_captions_audio"} else 0),
            }
            await self._save_checkpoint(wf, "quality_control", next_state)
            await self.db.commit()
            return next_state

        async def node_platform_opt(state: ClipForgeWorkflowState) -> ClipForgeWorkflowState:
            clip = (await self.db.execute(select(GeneratedClip).where(GeneratedClip.id == state["active_clip_id"]))).scalar_one()
            opt_out = await self.platform_agent.run(
                self.db,
                self.tools,
                org_id=state["organization_id"],
                workflow_id=wf.id,
                user_id=state["user_id"],
                clip_id=clip.id,
                working_title=clip.title or "ClipForge Highlight",
                summary_text=clip.description or "",
                use_cloud_ai=use_cloud and wf.execution_mode == "agentic",
            )
            if opt_out.packages:
                clip.hashtags = opt_out.packages[0].hashtags
            if clip.status != "ready_for_review":
                clip.status = "ready_for_review"

            next_idx = int(state.get("active_candidate_idx", 0)) + 1
            next_state: ClipForgeWorkflowState = {
                **state,
                "active_candidate_idx": next_idx,
                "current_node": "storytelling" if next_idx < len(state.get("selected_candidates") or []) else "await_human_approval",
            }
            await self._save_checkpoint(wf, "platform_optimization", next_state)
            await self.db.commit()
            return next_state

        async def node_await_human(state: ClipForgeWorkflowState) -> ClipForgeWorkflowState:
            wf.status = "paused_human"
            wf.paused_at = datetime.now(UTC)
            wf.current_node = "await_human_approval"
            await create_notification(
                self.db,
                user_id=wf.created_by,
                organization_id=wf.organization_id,
                notif_type="clips_ready",
                title=f"{len(state.get('generated_clip_ids') or [])} clip(s) ready for human review",
                body="Autonomous QC completed. Human approval is required before export or publishing.",
                link="/review",
            )
            await record_audit(
                self.db,
                action="workflow.ready_for_human_review",
                organization_id=wf.organization_id,
                actor_user_id=wf.created_by,
                entity_type="workflow_execution",
                entity_id=wf.id,
                metadata={"clips": state.get("generated_clip_ids", [])},
            )
            await self._save_checkpoint(wf, "await_human_approval", state)
            await self.db.commit()
            return {**state, "status": "paused_human"}

        def _after_ca(state: ClipForgeWorkflowState) -> str:
            if state.get("status") in {"paused_budget", "cancelled"}:
                return END
            return "highlight_discovery"

        def _after_hd(state: ClipForgeWorkflowState) -> str:
            if state.get("status") in {"paused_budget", "cancelled"}:
                return END
            if not state.get("selected_candidates"):
                return "await_human_approval"
            return "storytelling"

        def _after_budget_check(next_node: str):
            def _router(state: ClipForgeWorkflowState) -> str:
                if state.get("status") in {"paused_budget", "cancelled"}:
                    return END
                return next_node
            return _router

        def _after_qc(state: ClipForgeWorkflowState) -> str:
            if state.get("status") in {"paused_budget", "cancelled"}:
                return END
            v = state.get("qc_verdict", "pass")
            if v == "revise_editing":
                return "editing_director"
            if v == "revise_captions_audio":
                return "caption_audio"
            return "platform_optimization"

        def _after_platform(state: ClipForgeWorkflowState) -> str:
            if int(state.get("active_candidate_idx", 0)) < len(state.get("selected_candidates") or []):
                return "storytelling"
            return "await_human_approval"

        graph = StateGraph(ClipForgeWorkflowState)
        graph.add_node("dispatch_asr_cv", node_asr_cv)
        graph.add_node("content_analysis", node_content_analysis)
        graph.add_node("highlight_discovery", node_highlight_discovery)
        graph.add_node("storytelling", node_storytelling)
        graph.add_node("editing_director", node_editing_director)
        graph.add_node("caption_audio", node_caption_audio)
        graph.add_node("dispatch_render", node_render)
        graph.add_node("quality_control", node_quality_control)
        graph.add_node("platform_optimization", node_platform_opt)
        graph.add_node("await_human_approval", node_await_human)

        graph.add_edge(START, "dispatch_asr_cv")
        graph.add_conditional_edges("dispatch_asr_cv", _after_budget_check("content_analysis"))
        graph.add_conditional_edges("content_analysis", _after_ca)
        graph.add_conditional_edges("highlight_discovery", _after_hd)
        graph.add_conditional_edges("storytelling", _after_budget_check("editing_director"))
        graph.add_conditional_edges("editing_director", _after_budget_check("caption_audio"))
        graph.add_conditional_edges("caption_audio", _after_budget_check("dispatch_render"))
        graph.add_conditional_edges("dispatch_render", _after_budget_check("quality_control"))
        graph.add_conditional_edges("quality_control", _after_qc)
        graph.add_conditional_edges("platform_optimization", _after_platform)
        graph.add_edge("await_human_approval", END)
        return graph.compile()

    async def execute_workflow(
        self,
        wf: WorkflowExecution,
        *,
        clip_count: int = 3,
        min_duration_s: int = 15,
        max_duration_s: int = 60,
        template_id: str | None = None,
    ) -> WorkflowExecution:
        """Run or resume a LangGraph workflow from its initial or latest checkpoint."""
        wf.status = "running"
        wf.started_at = wf.started_at or datetime.now(UTC)
        await self.db.commit()

        initial_state: ClipForgeWorkflowState = {
            "workflow_id": wf.id,
            "organization_id": wf.organization_id,
            "project_id": wf.project_id,
            "source_id": wf.source_id,
            "user_id": wf.created_by,
            "execution_mode": wf.execution_mode,
            "template_id": template_id,
            "clip_count": clip_count,
            "min_duration_ms": min_duration_s * 1000,
            "max_duration_ms": max_duration_s * 1000,
            "max_qc_revisions": int((wf.budget_policy or {}).get("max_qc_revisions_per_clip", 2)),
            "current_node": wf.current_node,
            "status": "running",
            "degraded_flags": list(wf.degraded_flags or []),
        }
        compiled = self.build_graph(wf)
        try:
            await compiled.ainvoke(initial_state)
        except Exception as exc:
            wf.status = "failed"
            wf.error_code = type(exc).__name__
            wf.error_message = str(exc)
            wf.finished_at = datetime.now(UTC)
            await self.db.commit()
        await self.db.refresh(wf)
        return wf
