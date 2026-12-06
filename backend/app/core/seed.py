"""Idempotent database seeding for global templates, effects, profiles, agents, and rate cards."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agentic import AgentDefinition, ProviderRateCard
from app.models.core import Asset, EditingTemplate, Effect, ExportProfile


async def seed_defaults(db: AsyncSession) -> None:
    """Seed global templates, licensed assets/effects, export profiles, and agent definitions."""
    # 1. Global Export Profiles (verified_at=None until verified against live platform docs)
    profiles = [
        {
            "key": "instagram_reels",
            "platform": "instagram",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "max_duration_s": 90,
            "min_duration_s": 3,
            "video_bitrate_kbps": 6000,
            "max_size_mb": 250,
            "safe_area": {"top": 150, "bottom": 250, "left": 60, "right": 60},
            "metadata_limits": {"title_max": 100, "description_max": 2200, "hashtags_max": 30},
        },
        {
            "key": "youtube_shorts",
            "platform": "youtube",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "max_duration_s": 60,
            "min_duration_s": 3,
            "video_bitrate_kbps": 8000,
            "max_size_mb": 256,
            "safe_area": {"top": 120, "bottom": 200, "left": 60, "right": 60},
            "metadata_limits": {"title_max": 100, "description_max": 5000, "hashtags_max": 15},
        },
        {
            "key": "tiktok",
            "platform": "tiktok",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "max_duration_s": 600,
            "min_duration_s": 3,
            "video_bitrate_kbps": 6000,
            "max_size_mb": 287,
            "safe_area": {"top": 130, "bottom": 270, "left": 60, "right": 120},
            "metadata_limits": {"title_max": 150, "description_max": 2200, "hashtags_max": 20},
        },
    ]
    for p in profiles:
        existing = (
            await db.execute(
                select(ExportProfile).where(ExportProfile.organization_id.is_(None), ExportProfile.key == p["key"])
            )
        ).scalar_one_or_none()
        if existing is None:
            db.add(ExportProfile(organization_id=None, **p))

    # 2. Licensed Global Assets & Effects
    default_assets = [
        {
            "id": "00000000-0000-0000-0000-000000000101",
            "kind": "sfx",
            "name": "Whoosh Impact 01 (Original)",
            "storage_key": "global/assets/sfx/whoosh_01.wav",
            "mime_type": "audio/wav",
            "size_bytes": 44100,
            "duration_ms": 400,
            "license": "CC0-1.0",
            "attribution_required": False,
            "tags": ["whoosh", "transition", "hype"],
        },
        {
            "id": "00000000-0000-0000-0000-000000000102",
            "kind": "overlay",
            "name": "Radial Speed Lines (CC0)",
            "storage_key": "global/assets/overlays/speed_lines_radial.webm",
            "mime_type": "video/webm",
            "size_bytes": 120000,
            "duration_ms": 800,
            "license": "CC0-1.0",
            "attribution_required": False,
            "tags": ["anime", "speed_lines"],
        },
        {
            "id": "00000000-0000-0000-0000-000000000103",
            "kind": "lut",
            "name": "Cinematic Teal Orange Light",
            "storage_key": "global/assets/luts/cinematic_teal_orange.cube",
            "mime_type": "text/plain",
            "size_bytes": 12000,
            "duration_ms": None,
            "license": "original",
            "attribution_required": False,
            "tags": ["cinematic", "grade"],
        },
    ]
    for a in default_assets:
        if (await db.execute(select(Asset).where(Asset.id == a["id"]))).scalar_one_or_none() is None:
            db.add(Asset(organization_id=None, **a))

    default_effects = [
        {
            "key": "zoom_punch",
            "category": "zoom",
            "name": "Zoom Punch",
            "params_schema": {"scale": [1.05, 1.35], "dur": [0.2, 0.8]},
            "asset_id": None,
            "tier": "mvp",
        },
        {
            "key": "shake",
            "category": "shake",
            "name": "Impact Shake",
            "params_schema": {"amplitude_px": [4, 12], "dur": [0.2, 0.6]},
            "asset_id": None,
            "tier": "mvp",
        },
        {
            "key": "impact_frame",
            "category": "impact",
            "name": "Manga Impact Flash",
            "params_schema": {"dur": [0.04, 0.08]},
            "asset_id": None,
            "tier": "mvp",
        },
        {
            "key": "speed_lines",
            "category": "speed_lines",
            "name": "Anime Speed Lines",
            "params_schema": {"alpha": [0.2, 0.7], "dur": [0.4, 1.0]},
            "asset_id": "00000000-0000-0000-0000-000000000102",
            "tier": "mvp",
        },
        {
            "key": "sfx_whoosh",
            "category": "sfx",
            "name": "Transition Whoosh SFX",
            "params_schema": {"gain_db": [-20, -3]},
            "asset_id": "00000000-0000-0000-0000-000000000101",
            "tier": "mvp",
        },
    ]
    for ef in default_effects:
        if (await db.execute(select(Effect).where(Effect.key == ef["key"]))).scalar_one_or_none() is None:
            db.add(Effect(**ef))

    # 3. 3 Core MVP Editing Templates
    templates = [
        {
            "id": "00000000-0000-0000-0000-000000000001",
            "name": "Clean Cinematic",
            "version": 1,
            "definition": {
                "reframe": {"mode": "face_follow"},
                "caption_style": "clean_minimal",
                "grade": {"lut_asset_id": "00000000-0000-0000-0000-000000000103", "intensity": 0.4},
                "effect_pool": [
                    {"type": "zoom_punch", "triggers": ["emphasis_word", "hook"], "max_per_min": 3, "cooldown_s": 6}
                ],
                "intensity": 0.3,
            },
        },
        {
            "id": "00000000-0000-0000-0000-000000000002",
            "name": "Hype Anime",
            "version": 1,
            "definition": {
                "reframe": {"mode": "face_follow"},
                "caption_style": "karaoke_pop",
                "grade": {"lut_asset_id": "00000000-0000-0000-0000-000000000103", "intensity": 0.6},
                "effect_pool": [
                    {"type": "zoom_punch", "triggers": ["emphasis_word", "punchline"], "max_per_min": 6, "cooldown_s": 3},
                    {"type": "speed_lines", "triggers": ["dramatic", "hype"], "max_per_clip": 2, "cooldown_s": 8},
                    {"type": "impact_frame", "triggers": ["surprising", "payoff"], "max_per_clip": 1, "cooldown_s": 10},
                    {"type": "sfx_whoosh", "triggers": ["*"], "max_per_clip": 3, "cooldown_s": 4},
                ],
                "intensity": 0.7,
            },
        },
        {
            "id": "00000000-0000-0000-0000-000000000003",
            "name": "Meme Comedy",
            "version": 1,
            "definition": {
                "reframe": {"mode": "face_follow"},
                "caption_style": "karaoke_pop",
                "grade": {"lut_asset_id": None, "intensity": 0.0},
                "effect_pool": [
                    {"type": "zoom_punch", "triggers": ["punchline", "funny"], "max_per_min": 6, "cooldown_s": 3},
                    {"type": "shake", "triggers": ["loud_peak", "funny"], "max_per_min": 4, "cooldown_s": 5},
                    {"type": "sfx_whoosh", "triggers": ["*"], "max_per_clip": 3, "cooldown_s": 4},
                ],
                "intensity": 0.6,
            },
        },
    ]
    for tpl in templates:
        if (await db.execute(select(EditingTemplate).where(EditingTemplate.id == tpl["id"]))).scalar_one_or_none() is None:
            db.add(EditingTemplate(organization_id=None, **tpl))

    # 4. Seed all 9 Agent Definitions
    agents = [
        ("orchestrator", "Orchestrator Agent", "deterministic", ["tool.workflow.checkpoint_write", "tool.jobs.dispatch_celery", "tool.jobs.check_status", "tool.jobs.cancel", "tool.budget.check_and_reserve", "tool.notify.send_user", "tool.audit.record"], {"max_tokens": 2000, "max_tool_calls": 50, "timeout_s": 15, "max_retries": 3}),
        ("content_analysis", "Content Analysis Agent", "tier_balanced", ["tool.media.read_transcript", "tool.media.read_feature_windows", "tool.media.read_scenes", "tool.analysis.save_annotations"], {"max_tokens": 18000, "max_tool_calls": 6, "timeout_s": 60, "max_retries": 2}),
        ("highlight_discovery", "Highlight Discovery Agent", "tier_balanced", ["tool.scoring.run_heuristic_scorer", "tool.scoring.run_nms_dedup", "tool.scoring.snap_boundaries", "tool.candidates.persist_candidates"], {"max_tokens": 10000, "max_tool_calls": 6, "timeout_s": 45, "max_retries": 2}),
        ("storytelling", "Storytelling Agent", "tier_reasoning", ["tool.media.read_transcript_window", "tool.media.read_scenes", "tool.story.validate_time_bounds"], {"max_tokens": 10000, "max_tool_calls": 20, "timeout_s": 45, "max_retries": 2}),
        ("editing_director", "Editing Director Agent", "tier_reasoning", ["tool.templates.get", "tool.assets.list_licensed", "tool.media.read_face_tracks", "tool.render.validate_plan", "tool.render.save_plan"], {"max_tokens": 12000, "max_tool_calls": 20, "timeout_s": 45, "max_retries": 2}),
        ("caption_audio", "Caption and Audio Agent", "tier_fast", ["tool.captions.validate_timings", "tool.captions.generate_ass", "tool.audio.validate_mix_plan", "tool.captions.save"], {"max_tokens": 6000, "max_tool_calls": 15, "timeout_s": 30, "max_retries": 2}),
        ("quality_control", "Quality Control Agent", "tier_fast", ["tool.qc.run_ffprobe_checks", "tool.qc.run_black_silence_detect", "tool.qc.measure_loudness", "tool.qc.check_safe_area_and_flash", "tool.qc.save_evaluation"], {"max_tokens": 4000, "max_tool_calls": 20, "timeout_s": 30, "max_retries": 2}),
        ("platform_optimization", "Platform Optimization Agent", "tier_fast", ["tool.export.get_profiles", "tool.export.validate_clip_against_profile", "tool.clips.save_metadata_draft"], {"max_tokens": 4000, "max_tool_calls": 12, "timeout_s": 20, "max_retries": 2}),
        ("learning_feedback", "Learning and Feedback Agent", "tier_balanced", ["tool.analytics.read_approval_stats", "tool.analytics.read_edit_diffs", "tool.analytics.read_platform_metrics", "tool.learning.save_proposal"], {"max_tokens": 7500, "max_tool_calls": 6, "timeout_s": 60, "max_retries": 2}),
    ]
    for key, name, tier, tools, limits in agents:
        existing = (
            await db.execute(select(AgentDefinition).where(AgentDefinition.agent_key == key, AgentDefinition.version == 1))
        ).scalar_one_or_none()
        if existing is None:
            db.add(
                AgentDefinition(
                    agent_key=key,
                    version=1,
                    display_name=name,
                    default_complexity_tier=tier,
                    allowed_tools=tools,
                    default_limits=limits,
                    output_schema_version="2.0.0",
                )
            )

    # 5. Unverified Rate Card Placeholders (no fabricated provider prices: rates NULL until verified)
    rate_cards = [
        ("gemini", "gemini-3.5-flash-lite", "tier_fast", None, None, None, True, False),
        ("gemini", "gemini-3.5-flash", "tier_reasoning", None, None, None, False, False),
        ("openai", "gpt-4o-mini", "tier_fast", None, None, None, False, False),
        ("openai", "gpt-4o", "tier_reasoning", None, None, None, False, False),
    ]
    for prov, model, tier, p_in, p_cache, p_out, free_allow, allows_train in rate_cards:
        existing = (
            await db.execute(
                select(ProviderRateCard).where(ProviderRateCard.provider == prov, ProviderRateCard.model_name == model)
            )
        ).scalar_one_or_none()
        if existing is None:
            db.add(
                ProviderRateCard(
                    provider=prov,
                    model_name=model,
                    complexity_tier=tier,
                    input_usd_per_1m=p_in,
                    cached_input_usd_per_1m=p_cache,
                    output_usd_per_1m=p_out,
                    is_free_allowance=free_allow,
                    allows_provider_training=allows_train,
                    verified_at=None,
                )
            )

    await db.commit()
