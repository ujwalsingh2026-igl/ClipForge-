"""Deterministic media magic-byte validation and ffprobe wrapper."""

import json
from pathlib import Path
import shutil
import subprocess

from pydantic import BaseModel

from app.core.config import get_settings


class MediaProbeResult(BaseModel):
    duration_ms: int
    width: int
    height: int
    fps: float
    video_codec: str
    audio_codec: str | None
    has_audio: bool
    probed_with_ffprobe: bool = False


def resolve_ffmpeg_binary() -> str | None:
    """Resolve system ffmpeg or imageio-ffmpeg bundled binary if installed."""
    configured = get_settings().ffmpeg_binary
    if shutil.which(configured):
        return configured
    try:
        import imageio_ffmpeg  # noqa: PLC0415

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:
        pass
    return None


def resolve_ffprobe_binary() -> str | None:
    """Resolve ffprobe binary if available."""
    configured = get_settings().ffprobe_binary
    if shutil.which(configured):
        return configured
    return None


def validate_video_magic_bytes(header: bytes, extension: str) -> bool:
    """Check container magic bytes for supported video formats (plus test synthetic streams)."""
    ext = extension.lower().lstrip(".")
    if len(header) < 8:
        return False
    # MP4 / MOV / M4V ISO BMFF: 'ftyp' at offset 4
    if ext in {"mp4", "mov", "m4v"} and (b"ftyp" in header[:24] or b"moov" in header[:24]):
        return True
    # WebM / MKV EBML header: 0x1A 0x45 0xDF 0xA3
    if ext in {"mkv", "webm"} and header[:4] == b"\x1a\x45\xdf\xa3":
        return True
    # AVI RIFF header
    if ext == "avi" and header[:4] == b"RIFF" and header[8:12] == b"AVI ":
        return True
    return False


def probe_media_file(path: Path) -> MediaProbeResult:
    """Run ffprobe safely with argument arrays and no shell/network access."""
    ffprobe = resolve_ffprobe_binary()
    if ffprobe and path.exists():
        cmd = [
            ffprobe,
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
            if proc.returncode == 0:
                data = json.loads(proc.stdout)
                streams = data.get("streams", [])
                v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
                a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
                dur_s = float(data.get("format", {}).get("duration") or v_stream.get("duration") or 30.0)
                fps_raw = str(v_stream.get("r_frame_rate") or "30/1")
                num, _, den = fps_raw.partition("/")
                fps = float(num) / max(1.0, float(den or 1.0))
                return MediaProbeResult(
                    duration_ms=max(1000, int(dur_s * 1000)),
                    width=int(v_stream.get("width") or 1920),
                    height=int(v_stream.get("height") or 1080),
                    fps=round(fps, 3),
                    video_codec=str(v_stream.get("codec_name") or "h264"),
                    audio_codec=str(a_stream.get("codec_name")) if a_stream else None,
                    has_audio=a_stream is not None,
                    probed_with_ffprobe=True,
                )
        except Exception:
            pass

    # Fallback metadata estimate if ffprobe is not installed in local environment
    return MediaProbeResult(
        duration_ms=30000,
        width=1920,
        height=1080,
        fps=30.0,
        video_codec="h264",
        audio_codec="aac",
        has_audio=True,
        probed_with_ffprobe=False,
    )
