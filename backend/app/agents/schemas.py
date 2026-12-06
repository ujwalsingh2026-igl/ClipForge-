"""Strict Pydantic v2 structured output schemas for all 9 ClipForge agents."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AgentBaseSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WindowAnnotation(AgentBaseSchema):
    window_idx: int
    tags: list[str] = Field(default_factory=list)
    hook_quality: float = Field(ge=0.0, le=1.0)
    standalone_score: float = Field(ge=0.0, le=1.0)
    sponsor_probability: float = Field(ge=0.0, le=1.0)
    sensitivity_flags: list[str] = Field(default_factory=list)
    rationale: str = Field(max_length=500)


class ContentAnalysisOutput(AgentBaseSchema):
    topical_chapters: list[str] = Field(default_factory=list)
    window_annotations: list[WindowAnnotation] = Field(default_factory=list)
    summary: str = Field(max_length=1000)


class HighlightCandidatePick(AgentBaseSchema):
    window_idx: int
    rank: int = Field(ge=1)
    boost_points: float = Field(ge=-10.0, le=10.0, default=0.0)
    selection_rationale: str = Field(max_length=400)


class HighlightDiscoveryOutput(AgentBaseSchema):
    picks: list[HighlightCandidatePick] = Field(default_factory=list)
    strategy_notes: str = Field(max_length=500)


class NarrativeBeat(AgentBaseSchema):
    t_ms: int = Field(ge=0)
    beat_type: Literal["hook", "setup", "tension", "punchline", "payoff", "takeaway"]
    emphasis_text: str = Field(max_length=200)


class StorytellingOutput(AgentBaseSchema):
    refined_start_ms: int = Field(ge=0)
    refined_end_ms: int = Field(gt=0)
    narrative_beats: list[NarrativeBeat] = Field(default_factory=list)
    working_title: str = Field(min_length=1, max_length=150)
    story_rationale: str = Field(max_length=500)


class RenderEventSpec(AgentBaseSchema):
    t: float = Field(ge=0.0)
    type: Literal["zoom_punch", "shake", "impact_frame", "speed_lines", "glitch", "freeze", "sfx", "sfx_whoosh"]
    dur: float = Field(gt=0.0, le=5.0, default=0.4)
    scale: float | None = Field(default=None, ge=1.0, le=1.5)
    asset_id: str | None = None
    gain_db: float | None = Field(default=None, ge=-30.0, le=3.0)
    beat_ref: str | None = None


class EditingDirectorOutput(AgentBaseSchema):
    reframe_mode: Literal["face_follow", "speaker_split", "blur_bg_fit"] = "face_follow"
    events: list[RenderEventSpec] = Field(default_factory=list)
    grade_intensity: float = Field(ge=0.0, le=1.0, default=0.5)
    applied_rationale: str = Field(max_length=500)


class CaptionAudioOutput(AgentBaseSchema):
    emphasis_indices: list[int] = Field(default_factory=list)
    caption_style_preset: Literal["karaoke_pop", "clean_minimal", "bold_impact"] = "karaoke_pop"
    sfx_gain_db: float = Field(ge=-24.0, le=-3.0, default=-8.0)
    changes_summary: str = Field(max_length=400)


class QCDefect(AgentBaseSchema):
    code: str
    severity: Literal["minor", "major", "critical"]
    target_agent: Literal["editing_director", "caption_audio", "manual"]
    remediation_hint: str = Field(max_length=400)


class QualityControlOutput(AgentBaseSchema):
    verdict: Literal["pass", "revise_editing", "revise_captions_audio", "fail_manual_review"]
    qc_score: float = Field(ge=0.0, le=100.0)
    defects: list[QCDefect] = Field(default_factory=list)
    summary: str = Field(max_length=500)


class PlatformPackage(AgentBaseSchema):
    platform: Literal["instagram", "youtube", "tiktok"]
    profile_key: str
    title: str = Field(max_length=150)
    description: str = Field(max_length=2200)
    hashtags: list[str] = Field(default_factory=list)
    ai_disclosure_recommended: bool = True


class PlatformOptOutput(AgentBaseSchema):
    packages: list[PlatformPackage] = Field(default_factory=list)


class LearningFeedbackOutput(AgentBaseSchema):
    insights_summary: str = Field(max_length=1200)
    recommended_weight_deltas: dict[str, float] = Field(default_factory=dict)
    template_recommendations: list[str] = Field(default_factory=list)
