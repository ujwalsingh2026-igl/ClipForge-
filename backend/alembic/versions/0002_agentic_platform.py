"""0002 Agentic Orchestration, AI Gateway, Cost Governance, QC, and Publish Gate Hardening."""

from alembic import op
import sqlalchemy as sa

revision = "0002_agentic_platform"
down_revision = "0001_initial_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    from app.db.session import Base  # noqa: PLC0415
    from app.models import agentic as agentic_models  # noqa: F401, PLC0415

    agentic_table_names = {
        "agent_definitions",
        "workflow_executions",
        "workflow_checkpoints",
        "agent_executions",
        "agent_tasks",
        "agent_decisions",
        "tool_executions",
        "provider_rate_cards",
        "model_usage",
        "token_consumption",
        "cost_records",
        "quality_evaluations",
        "revision_history",
        "publishing_attempts",
        "scoring_proposals",
    }
    tables = [t for name, t in Base.metadata.tables.items() if name in agentic_table_names]
    Base.metadata.create_all(bind=bind, tables=tables, checkfirst=True)

    if bind.dialect.name == "postgresql":
        op.execute(
            """
            DO $$ BEGIN
              IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_jobs_workflow') THEN
                ALTER TABLE processing_jobs
                  ADD CONSTRAINT fk_jobs_workflow
                  FOREIGN KEY (workflow_id) REFERENCES workflow_executions(id) ON DELETE SET NULL;
              END IF;
            END $$;
            """
        )
        # Material change to generated_clips automatically revokes existing approvals
        op.execute(
            """
            CREATE OR REPLACE FUNCTION invalidate_approvals_on_clip_change() RETURNS trigger AS $$
            BEGIN
              IF (OLD.content_hash IS DISTINCT FROM NEW.content_hash)
                 OR (OLD.start_ms IS DISTINCT FROM NEW.start_ms)
                 OR (OLD.end_ms IS DISTINCT FROM NEW.end_ms)
                 OR (OLD.storage_key IS DISTINCT FROM NEW.storage_key) THEN
                UPDATE approvals
                  SET revoked_at = now()
                  WHERE clip_id = NEW.id AND revoked_at IS NULL;
              END IF;
              RETURN NEW;
            END; $$ LANGUAGE plpgsql;
            DROP TRIGGER IF EXISTS trg_clip_change_invalidates_approval ON generated_clips;
            CREATE TRIGGER trg_clip_change_invalidates_approval
              AFTER UPDATE ON generated_clips
              FOR EACH ROW EXECUTE FUNCTION invalidate_approvals_on_clip_change();
            """
        )
        # Hardened publish gate: requires human actor, non-revoked publish approval,
        # exact content_hash match, and matching destination social_account_id
        op.execute(
            """
            CREATE OR REPLACE FUNCTION enforce_publish_approval() RETURNS trigger AS $$
            DECLARE ok boolean;
            BEGIN
              SELECT EXISTS (
                SELECT 1 FROM approvals a
                JOIN exports e ON e.id = NEW.export_id
                JOIN generated_clips c ON c.id = e.clip_id
                JOIN social_accounts sa ON sa.id = NEW.social_account_id
                WHERE a.id = NEW.approval_id
                  AND a.actor_type = 'human'
                  AND a.decision = 'approved'
                  AND a.stage = 'publish'
                  AND a.revoked_at IS NULL
                  AND a.clip_id = c.id
                  AND a.content_hash = c.content_hash
                  AND a.social_account_id = NEW.social_account_id
                  AND a.destination_platform = sa.platform
              ) INTO ok;
              IF NOT ok THEN
                RAISE EXCEPTION 'publish blocked: requires non-revoked human publish-stage approval bound to exact clip hash and destination';
              END IF;
              RETURN NEW;
            END; $$ LANGUAGE plpgsql;
            DROP TRIGGER IF EXISTS trg_publish_gate ON publish_jobs;
            CREATE TRIGGER trg_publish_gate BEFORE INSERT ON publish_jobs
              FOR EACH ROW EXECUTE FUNCTION enforce_publish_approval();
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE processing_jobs DROP CONSTRAINT IF EXISTS fk_jobs_workflow;")
        op.execute("DROP TRIGGER IF EXISTS trg_publish_gate ON publish_jobs;")
        op.execute("DROP FUNCTION IF EXISTS enforce_publish_approval();")
        op.execute("DROP TRIGGER IF EXISTS trg_clip_change_invalidates_approval ON generated_clips;")
        op.execute("DROP FUNCTION IF EXISTS invalidate_approvals_on_clip_change();")
    for table_name in [
        "scoring_proposals",
        "publishing_attempts",
        "revision_history",
        "quality_evaluations",
        "cost_records",
        "token_consumption",
        "model_usage",
        "provider_rate_cards",
        "tool_executions",
        "agent_decisions",
        "agent_tasks",
        "agent_executions",
        "workflow_checkpoints",
        "workflow_executions",
        "agent_definitions",
    ]:
        op.drop_table(table_name)
