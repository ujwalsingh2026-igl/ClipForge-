"""0001 Initial Core ClipForge Schema (PostgreSQL 16 + SQLite compatible)."""

from alembic import op
import sqlalchemy as sa

revision = "0001_initial_core"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    if is_pg:
        op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")
        op.execute(
            "CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger AS $$ "
            "BEGIN NEW.updated_at = now(); RETURN NEW; END; $$ LANGUAGE plpgsql;"
        )

    from app.models import core as core_models  # noqa: PLC0415
    from app.db.session import Base  # noqa: PLC0415

    core_tables = [
        t
        for name, t in Base.metadata.tables.items()
        if name
        in {
            "users",
            "refresh_tokens",
            "organizations",
            "org_members",
            "editing_templates",
            "projects",
            "assets",
            "video_sources",
            "upload_sessions",
            "transcripts",
            "speakers",
            "transcript_segments",
            "transcript_words",
            "scenes",
            "feature_windows",
            "effects",
            "export_profiles",
            "candidate_clips",
            "generated_clips",
            "processing_jobs",
            "captions",
            "social_accounts",
            "approvals",
            "exports",
            "publish_jobs",
            "published_posts",
            "analytics_snapshots",
            "notifications",
            "audit_logs",
        }
    ]
    # Remove agentic FK columns on processing_jobs for pure 0001 baseline if needed;
    # create_all with checkfirst=True handles clean ordering.
    Base.metadata.create_all(bind=bind, tables=core_tables, checkfirst=True)
    _ = core_models

    if is_pg:
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_templates_global "
            "ON editing_templates(name, version) WHERE organization_id IS NULL;"
        )
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_profiles_global "
            "ON export_profiles(key) WHERE organization_id IS NULL;"
        )
        op.execute(
            "CREATE OR REPLACE FUNCTION audit_immutable() RETURNS trigger AS $$ "
            "BEGIN RAISE EXCEPTION 'audit_logs is append-only'; END; $$ LANGUAGE plpgsql;"
        )
        op.execute(
            "DROP TRIGGER IF EXISTS trg_audit_immutable ON audit_logs; "
            "CREATE TRIGGER trg_audit_immutable BEFORE UPDATE OR DELETE ON audit_logs "
            "FOR EACH ROW EXECUTE FUNCTION audit_immutable();"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_audit_immutable ON audit_logs;")
        op.execute("DROP FUNCTION IF EXISTS audit_immutable();")
    for table_name in [
        "audit_logs",
        "notifications",
        "analytics_snapshots",
        "published_posts",
        "publish_jobs",
        "exports",
        "approvals",
        "social_accounts",
        "captions",
        "processing_jobs",
        "generated_clips",
        "candidate_clips",
        "export_profiles",
        "effects",
        "feature_windows",
        "scenes",
        "transcript_words",
        "transcript_segments",
        "speakers",
        "transcripts",
        "upload_sessions",
        "video_sources",
        "assets",
        "projects",
        "editing_templates",
        "org_members",
        "organizations",
        "refresh_tokens",
        "users",
    ]:
        op.drop_table(table_name)
