"""Agentic orchestration, AI Gateway, Cost Governance, QC, and Publishing Attempts ORM models (Migration 0002)."""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.core import JSONType, new_uuid, utc_now


class AgentDefinition(Base):
    __tablename__ = "agent_definitions"
    __table_args__ = (
        CheckConstraint(
            "default_complexity_tier IN ('deterministic','tier_fast','tier_balanced','tier_reasoning')",
            name="ck_agent_tier",
        ),
        UniqueConstraint("agent_key", "version", name="uq_agent_key_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    agent_key: Mapped[str] = mapped_column(String(60), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    default_complexity_tier: Mapped[str] = mapped_column(String(24), nullable=False)
    allowed_tools: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    default_limits: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    output_schema_version: Mapped[str] = mapped_column(String(40), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class WorkflowExecution(Base):
    __tablename__ = "workflow_executions"
    __table_args__ = (
        CheckConstraint("execution_mode IN ('agentic','classic_fallback')", name="ck_wf_mode"),
        CheckConstraint(
            "status IN ('queued','running','waiting_worker','paused_budget','paused_human','cancelling','cancelled','completed','failed')",
            name="ck_wf_status",
        ),
        Index("ix_workflows_org_status", "organization_id", "status", "created_at"),
        Index("ix_workflows_source", "source_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("video_sources.id", ondelete="CASCADE"), nullable=False
    )
    execution_mode: Mapped[str] = mapped_column(String(24), default="agentic", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="queued", nullable=False)
    current_node: Mapped[str] = mapped_column(String(60), default="initialize_workflow", nullable=False)
    budget_policy: Mapped[dict] = mapped_column(JSONType, nullable=False)
    spent_cost_usd: Mapped[float] = mapped_column(Numeric(12, 6), default=0, nullable=False)
    spent_tokens: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    tool_calls_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    degraded_flags: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    created_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class WorkflowCheckpoint(Base):
    __tablename__ = "workflow_checkpoints"
    __table_args__ = (
        UniqueConstraint("workflow_id", "checkpoint_ns", "checkpoint_id", name="uq_wf_checkpoint"),
        Index("ix_checkpoints_wf_latest", "workflow_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    workflow_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="CASCADE"), nullable=False
    )
    checkpoint_ns: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    checkpoint_id: Mapped[str] = mapped_column(String(120), nullable=False)
    parent_checkpoint_id: Mapped[str | None] = mapped_column(String(120))
    node_name: Mapped[str] = mapped_column(String(80), nullable=False)
    state_json: Mapped[dict] = mapped_column(JSONType, nullable=False)
    channel_versions: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    metadata_json: Mapped[dict] = mapped_column("metadata", JSONType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class AgentExecution(Base):
    __tablename__ = "agent_executions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running','succeeded','degraded','failed','cancelled')",
            name="ck_agent_exec_status",
        ),
        Index("ix_agent_exec_wf", "workflow_id", "started_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workflow_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="CASCADE"), nullable=False
    )
    agent_definition_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_definitions.id"), nullable=False
    )
    node_name: Mapped[str] = mapped_column(String(80), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="running", nullable=False)
    input_summary: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentTask(Base):
    __tablename__ = "agent_tasks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','dispatched','succeeded','failed','cancelled')",
            name="ck_agent_tasks_status",
        ),
        UniqueConstraint("workflow_id", "idempotency_key", name="uq_agent_task_idem"),
        Index("ix_agent_tasks_wf", "workflow_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workflow_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="CASCADE"), nullable=False
    )
    agent_execution_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_executions.id", ondelete="SET NULL")
    )
    clip_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("generated_clips.id", ondelete="CASCADE")
    )
    task_type: Mapped[str] = mapped_column(String(60), nullable=False)
    processing_job_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("processing_jobs.id", ondelete="SET NULL")
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    payload: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    result_summary: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class AgentDecision(Base):
    __tablename__ = "agent_decisions"
    __table_args__ = (
        Index("ix_decisions_wf", "workflow_id", "created_at"),
        Index("ix_decisions_entity", "entity_type", "entity_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workflow_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="CASCADE"), nullable=False
    )
    agent_execution_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_executions.id", ondelete="CASCADE"), nullable=False
    )
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(36))
    decision_type: Mapped[str] = mapped_column(String(60), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(40), nullable=False)
    structured_output: Mapped[dict] = mapped_column(JSONType, nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Numeric(4, 3))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class ToolExecution(Base):
    __tablename__ = "tool_executions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('succeeded','denied','validation_error','failed','timeout')",
            name="ck_tool_exec_status",
        ),
        Index("ix_tool_exec_wf", "workflow_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workflow_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="CASCADE"), nullable=False
    )
    agent_execution_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_executions.id", ondelete="CASCADE"), nullable=False
    )
    tool_id: Mapped[str] = mapped_column(String(80), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    permission_granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    args_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class ProviderRateCard(Base):
    __tablename__ = "provider_rate_cards"
    __table_args__ = (
        CheckConstraint(
            "complexity_tier IN ('tier_fast','tier_balanced','tier_reasoning')",
            name="ck_rate_card_tier",
        ),
        UniqueConstraint("provider", "model_name", name="uq_provider_model"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    provider: Mapped[str] = mapped_column(String(60), nullable=False)
    model_name: Mapped[str] = mapped_column(String(120), nullable=False)
    complexity_tier: Mapped[str] = mapped_column(String(24), nullable=False)
    input_usd_per_1m: Mapped[float | None] = mapped_column(Numeric(10, 6))
    cached_input_usd_per_1m: Mapped[float | None] = mapped_column(Numeric(10, 6))
    output_usd_per_1m: Mapped[float | None] = mapped_column(Numeric(10, 6))
    is_free_allowance: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allows_provider_training: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    verified_at: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ModelUsage(Base):
    __tablename__ = "model_usage"
    __table_args__ = (
        CheckConstraint(
            "complexity_tier IN ('tier_fast','tier_balanced','tier_reasoning')",
            name="ck_model_usage_tier",
        ),
        CheckConstraint(
            "status IN ('succeeded','rate_limited','timeout','provider_error','schema_error','budget_blocked')",
            name="ck_model_usage_status",
        ),
        Index("ix_model_usage_org_time", "organization_id", "created_at"),
        Index("ix_model_usage_wf", "workflow_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workflow_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="SET NULL")
    )
    agent_execution_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_executions.id", ondelete="SET NULL")
    )
    provider: Mapped[str] = mapped_column(String(60), nullable=False)
    model_name: Mapped[str] = mapped_column(String(120), nullable=False)
    complexity_tier: Mapped[str] = mapped_column(String(24), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    fallback_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class TokenConsumption(Base):
    __tablename__ = "token_consumption"
    __table_args__ = (
        Index("ix_tokens_org_time", "organization_id", "created_at"),
        Index("ix_tokens_wf", "workflow_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    model_usage_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("model_usage.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workflow_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="SET NULL")
    )
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class CostRecord(Base):
    __tablename__ = "cost_records"
    __table_args__ = (
        CheckConstraint("cost_type IN ('reservation','settlement','refund','adjustment')", name="ck_cost_type"),
        Index("ix_cost_org_time", "organization_id", "created_at"),
        Index("ix_cost_wf", "workflow_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workflow_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="SET NULL")
    )
    model_usage_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("model_usage.id", ondelete="SET NULL")
    )
    cost_type: Mapped[str] = mapped_column(String(20), nullable=False)
    estimated_cost_usd: Mapped[float] = mapped_column(Numeric(12, 6), default=0, nullable=False)
    rate_card_verified_at: Mapped[date | None] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class QualityEvaluation(Base):
    __tablename__ = "quality_evaluations"
    __table_args__ = (
        CheckConstraint(
            "verdict IN ('pass','revise_editing','revise_captions_audio','fail_manual_review')",
            name="ck_qc_verdict",
        ),
        Index("ix_qc_clip_ver", "clip_id", "clip_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workflow_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="SET NULL")
    )
    clip_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("generated_clips.id", ondelete="CASCADE"), nullable=False
    )
    clip_version: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    revision_attempt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    verdict: Mapped[str] = mapped_column(String(32), nullable=False)
    qc_score: Mapped[float | None] = mapped_column(Numeric(5, 2))
    deterministic_checks: Mapped[dict] = mapped_column(JSONType, nullable=False)
    defects: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    evaluated_by: Mapped[str] = mapped_column(String(60), default="quality_control_agent", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class RevisionHistory(Base):
    __tablename__ = "revision_history"
    __table_args__ = (
        CheckConstraint(
            "triggered_by_type IN ('human','qc_agent','editing_director_agent','caption_audio_agent')",
            name="ck_rev_trigger",
        ),
        Index("ix_rev_clip", "clip_id", "to_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    clip_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("generated_clips.id", ondelete="CASCADE"), nullable=False
    )
    from_version: Mapped[int | None] = mapped_column(Integer)
    to_version: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_content_hash: Mapped[str | None] = mapped_column(String(64))
    new_content_hash: Mapped[str | None] = mapped_column(String(64))
    triggered_by_type: Mapped[str] = mapped_column(String(40), nullable=False)
    triggered_by_user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"))
    workflow_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="SET NULL")
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    edl_diff: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    invalidated_approval_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class PublishingAttempt(Base):
    __tablename__ = "publishing_attempts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('uploading','succeeded','transient_error','quota_exceeded','auth_error','rejected')",
            name="ck_pub_attempt_status",
        ),
        UniqueConstraint("publish_job_id", "attempt_number", name="uq_pub_job_attempt"),
        Index("ix_pub_attempts_job", "publish_job_id", "attempt_number"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    publish_job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("publish_jobs.id", ondelete="CASCADE"), nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer)
    external_request_id: Mapped[str | None] = mapped_column(String(200))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class ScoringProposal(Base):
    """Learning & Feedback Agent draft proposals (require human admin activation)."""

    __tablename__ = "scoring_proposals"
    __table_args__ = (
        CheckConstraint("status IN ('draft','activated','dismissed')", name="ck_scoring_prop_status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workflow_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("workflow_executions.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    sample_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    current_weights: Mapped[dict] = mapped_column(JSONType, nullable=False)
    proposed_weights: Mapped[dict] = mapped_column(JSONType, nullable=False)
    insights_summary: Mapped[str] = mapped_column(Text, nullable=False)
    metrics_snapshot: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
