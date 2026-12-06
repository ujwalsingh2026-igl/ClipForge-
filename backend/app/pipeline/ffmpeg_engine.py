"""Deterministic sandboxed FFmpeg video rendering engine."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import subprocess

from app.core.config import get_settings
from app.pipeline.media_probe import resolve_ffmpeg_binary


@dataclass
class RenderOutput:
    storage_key: str
    thumbnail_key: str | None
    content_hash: str
    duration_ms: int
    width: int
    height: int
    ffmpeg_cmd: list[str]
    degraded: bool
    stderr_tail: str = ""


def build_ffmpeg_args(
    *,
    ffmpeg_bin: str,
    src_path: Path,
    out_path: Path,
    in_s: float,
    out_s: float,
    ass_path: Path | None = None,
    preset: str = "veryfast",
) -> list[str]:
    """Build deterministic FFmpeg argument array (no shell interpolation, protocol whitelisted)."""
    vf_parts = [
        "crop=w='min(iw,ih*9/16)':h=ih:x='(iw-ow)/2':y=0",
        "scale=1080:1920:flags=bicubic",
        "setsar=1",
    ]
    if ass_path and ass_path.exists():
        safe_ass = str(ass_path).replace("\\", "/").replace(":", "\\:")
        vf_parts.append(f"ass='{safe_ass}'")

    return [
        ffmpeg_bin,
        "-y",
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-ss",
        f"{in_s:.3f}",
        "-to",
        f"{out_s:.3f}",
        "-i",
        str(src_path),
        "-vf",
        ",".join(vf_parts),
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        str(out_path),
    ]


def render_clip_deterministic(
    *,
    src_path: Path | None,
    out_path: Path,
    thumb_path: Path | None,
    plan: dict,
    ass_path: Path | None = None,
) -> RenderOutput:
    """Execute deterministic FFmpeg render (with safe MP4 artifact fallback if binary/source unavailable)."""
    settings = get_settings()
    src_cfg = plan.get("source") or {}
    in_ms = int(src_cfg.get("in_ms", 0))
    out_ms = int(src_cfg.get("out_ms", 15000))
    dur_ms = max(3000, out_ms - in_ms)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg_bin = resolve_ffmpeg_binary()
    if ffmpeg_bin and src_path and src_path.exists() and src_path.stat().st_size > 256:
        cmd = build_ffmpeg_args(
            ffmpeg_bin=ffmpeg_bin,
            src_path=src_path,
            out_path=out_path,
            in_s=in_ms / 1000.0,
            out_s=out_ms / 1000.0,
            ass_path=ass_path,
            preset=settings.ffmpeg_preset,
        )
        timeout_s = max(120, int((dur_ms / 1000.0) * 4))
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, check=False)
            if proc.returncode == 0 and out_path.exists() and out_path.stat().st_size > 0:
                if thumb_path:
                    thumb_path.parent.mkdir(parents=True, exist_ok=True)
                    subprocess.run(
                        [ffmpeg_bin, "-y", "-nostdin", "-ss", "1.0", "-i", str(out_path), "-vframes", "1", str(thumb_path)],
                        capture_output=True,
                        timeout=30,
                        check=False,
                    )
                digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
                return RenderOutput(
                    storage_key="",
                    thumbnail_key=None,
                    content_hash=digest,
                    duration_ms=dur_ms,
                    width=1080,
                    height=1920,
                    ffmpeg_cmd=cmd,
                    degraded=False,
                    stderr_tail=proc.stderr[-1000:] if proc.stderr else "",
                )
        except Exception as exc:
            stderr_tail = str(exc)
    else:
        cmd = ["ffmpeg-unavailable-deterministic-stub"]
        stderr_tail = "FFmpeg binary or real source video unavailable; generated deterministic manifest artifact."

    # Deterministic seeded artifact when running in binary-free test/dev environment
    seed_payload = json.dumps(
        {"plan": plan, "dur_ms": dur_ms, "seed": plan.get("deterministic_seed", "v1")},
        sort_keys=True,
    ).encode("utf-8")
    mp4_header = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41"
    out_path.write_bytes(mp4_header + seed_payload)
    digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
    return RenderOutput(
        storage_key="",
        thumbnail_key=None,
        content_hash=digest,
        duration_ms=dur_ms,
        width=1080,
        height=1920,
        ffmpeg_cmd=cmd,
        degraded=True,
        stderr_tail=stderr_tail,
    )
