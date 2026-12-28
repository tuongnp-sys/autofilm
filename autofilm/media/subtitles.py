from __future__ import annotations

from pathlib import Path

from autofilm.core.config import get_settings
from autofilm.core.models import TranscriptSegment


def _ass_time(seconds: float) -> str:
    total_cs = max(int(round(seconds * 100)), 0)
    hours, rem = divmod(total_cs, 360000)
    minutes, rem = divmod(rem, 6000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def write_ass(
    segments: list[TranscriptSegment],
    output: Path,
    *,
    translations: dict[int, str] | None = None,
    play_res: tuple[int, int] = (1080, 1920),
) -> Path:
    settings = get_settings()
    font_name = "Segoe UI"
    width, height = play_res
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: EN,{font_name},54,&H00FFFFFF,&H000000FF,&H00101010,&H64000000,-1,0,0,0,100,100,0,0,1,3,0,2,60,60,160,1
Style: VI,{font_name},42,&H0000E5FF,&H000000FF,&H00101010,&H64000000,0,0,0,0,100,100,0,0,1,3,0,2,60,60,90,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    translations = translations or {}
    for segment in segments:
        start = _ass_time(segment.start)
        end = _ass_time(segment.end)
        en = segment.text.replace("\n", " ").strip()
        lines.append(f"Dialogue: 0,{start},{end},EN,,0,0,0,,{en}\n")
        vi = translations.get(segment.id)
        if vi:
            lines.append(f"Dialogue: 0,{start},{end},VI,,0,0,0,,{vi.strip()}\n")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("".join(lines), encoding="utf-8-sig")
    _ = settings  # fonts are resolved by libass via installed family name
    return output
