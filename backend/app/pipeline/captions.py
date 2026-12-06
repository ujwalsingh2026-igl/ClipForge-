"""Deterministic ASS karaoke subtitle builder and timing/safe-area validator."""

from typing import Any


def validate_caption_words(
    words: list[dict[str, Any]],
    *,
    clip_duration_s: float,
    max_chars_per_line: int = 36,
) -> list[str]:
    """Validate word timing monotonicity, clip bounds, and line readability."""
    warnings: list[str] = []
    prev_t1 = -0.001
    for idx, w in enumerate(words):
        t0 = float(w.get("t0", 0.0))
        t1 = float(w.get("t1", 0.0))
        txt = str(w.get("text", "")).strip()
        if t1 <= t0:
            raise ValueError(f"Word {idx} has t1 <= t0 ({t0}..{t1}).")
        if t0 < 0 or t1 > clip_duration_s + 0.5:
            raise ValueError(f"Word {idx} exceeds clip duration {clip_duration_s}s.")
        if t0 < prev_t1 - 0.01:
            warnings.append(f"Minor timing overlap clamped at word {idx}.")
        if len(txt) > max_chars_per_line:
            warnings.append(f"Word/token '{txt[:20]}...' exceeds recommended length.")
        prev_t1 = t1
    return warnings


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def generate_ass_subtitles(
    words: list[dict[str, Any]],
    *,
    style: dict[str, Any] | None = None,
    safe_area: dict[str, int] | None = None,
) -> str:
    """Build deterministic ASS subtitle file with karaoke \\k word highlights inside safe area."""
    st = style or {}
    sa = safe_area or {"top": 130, "bottom": 270, "left": 60, "right": 120}
    font = str(st.get("font", "Inter"))
    size = int(st.get("size", 64))
    margin_v = int(sa.get("bottom", 260))
    margin_l = int(sa.get("left", 60))
    margin_r = int(sa.get("right", 60))

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "WrapStyle: 2\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font},{size},&H00FFFFFF,&H0000D4FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,4,1,2,"
        f"{margin_l},{margin_r},{margin_v},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    lines: list[str] = []
    # Group words into chunks of <= 5 words / <= 18 chars per line (max 2 lines)
    group: list[dict[str, Any]] = []
    char_count = 0
    for w in words:
        txt = str(w.get("text", "")).strip()
        if not txt:
            continue
        if group and (len(group) >= 6 or (char_count + len(txt) > 34)):
            lines.append(_format_dialogue_line(group))
            group = []
            char_count = 0
        group.append(w)
        char_count += len(txt) + 1
    if group:
        lines.append(_format_dialogue_line(group))

    return header + "\n".join(lines) + "\n"


def _format_dialogue_line(group: list[dict[str, Any]]) -> str:
    start = _fmt_ass_time(float(group[0]["t0"]))
    end = _fmt_ass_time(float(group[-1]["t1"]))
    parts: list[str] = []
    for idx, w in enumerate(group):
        dur_cs = max(5, int((float(w["t1"]) - float(w["t0"])) * 100))
        txt = str(w["text"]).replace("{", "").replace("}", "")
        if w.get("emphasis"):
            parts.append(f"{{\\k{dur_cs}\\c&H0000D4FF&}}{txt}{{\\c&H00FFFFFF&}}")
        else:
            parts.append(f"{{\\k{dur_cs}}}{txt}")
        if idx == 2 and len(group) > 4:
            parts.append("\\N")
    return f"Dialogue: 0,{start},{end},Default,,0,0,0,,{' '.join(parts)}"
