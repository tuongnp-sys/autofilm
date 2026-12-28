from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from autofilm.core.models import TranscriptSegment

HIGHLIGHT = "&H0030C8FF&"  # warm gold, ASS BGR


def _ass_time(seconds: float) -> str:
    total_cs = max(int(round(seconds * 100)), 0)
    hours, rem = divmod(total_cs, 360000)
    minutes, rem = divmod(rem, 6000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def escape_ass(text: str) -> str:
    return " ".join(text.replace("\\", "/").replace("{", "(").replace("}", ")").split())


def highlight_terms(text: str, terms: list[str]) -> str:
    safe = escape_ass(text)
    cleaned = sorted({escape_ass(t) for t in terms if t.strip()}, key=len, reverse=True)
    if not cleaned:
        return safe
    pattern = re.compile(r"(?<!\w)(" + "|".join(re.escape(t) for t in cleaned) + r")(?!\w)", re.IGNORECASE)
    return pattern.sub(lambda m: f"{{\\c{HIGHLIGHT}}}{m.group(1)}{{\\c&H00FFFFFF&}}", safe)


@dataclass
class SubtitleLayout:
    width: int
    height: int
    en_size: int
    vi_size: int
    alignment: int
    margin_v: int
    margin_x: int


def layout_for(width: int, height: int) -> SubtitleLayout:
    if height > width:
        scale = width / 1080
        return SubtitleLayout(width, height, int(64 * scale), int(50 * scale), 8, int(height * 0.58), int(70 * scale))
    scale = height / 1080
    return SubtitleLayout(width, height, int(64 * scale), int(52 * scale), 2, int(50 * scale), int(140 * scale))


def _header(layout: SubtitleLayout) -> str:
    def style(name: str, size: int, colour: str, bold: int, align: int, margin_v: int) -> str:
        return (
            f"Style: {name},Segoe UI,{size},{colour},&H000000FF,&H00101010,&H96000000,{bold},0,0,0,"
            f"100,100,0,0,1,{max(round(size / 16, 1), 1.5)},1,{align},{layout.margin_x},{layout.margin_x},{margin_v},1"
        )

    small = max(int(layout.vi_size * 0.8), 12)
    return "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            f"PlayResX: {layout.width}",
            f"PlayResY: {layout.height}",
            "WrapStyle: 0",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
            "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding",
            style("EN", layout.en_size, "&H00FFFFFF", -1, layout.alignment, layout.margin_v),
            style("VI", layout.vi_size, "&H00FFE7A8", -1, layout.alignment, layout.margin_v),
            style("Tag", small, "&H00FFFFFF", -1, 8, int(layout.height * 0.03)),
            style("Draw", 20, "&H00FFFFFF", 0, 7, 0),
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
            "",
        ]
    )


def _dialogue(start: float, end: float, text: str, style: str = "EN", layer: int = 0) -> str:
    return f"Dialogue: {layer},{_ass_time(start)},{_ass_time(end)},{style},,0,0,0,,{text}\n"


def _bilingual(en: str, vi: str | None, layout: SubtitleLayout, terms: list[str]) -> str:
    text = highlight_terms(en, terms)
    if vi and vi.strip():
        text += f"\\N{{\\rVI\\fs{layout.vi_size}}}{escape_ass(vi)}"
    return text


def write_ass(
    segments: list[TranscriptSegment],
    output: Path,
    *,
    translations: dict[int, str] | None = None,
    play_res: tuple[int, int] = (1080, 1920),
    terms: list[str] | None = None,
    label: str | None = None,
    duration: float | None = None,
) -> Path:
    layout = layout_for(*play_res)
    translations = translations or {}
    events = [_header(layout)]
    if label and duration:
        events.append(_dialogue(0, duration, escape_ass(label), "Tag"))
    for segment in segments:
        text = _bilingual(segment.text, translations.get(segment.id), layout, terms or [])
        events.append(_dialogue(segment.start, segment.end, text))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("".join(events), encoding="utf-8-sig")
    return output


def write_countdown_ass(
    output: Path,
    *,
    en: str,
    vi: str,
    duration: float,
    play_res: tuple[int, int],
    terms: list[str] | None = None,
) -> Path:
    layout = layout_for(*play_res)
    width, height = play_res
    vertical = height > width
    bar_w = int(width * (0.7 if vertical else 0.4))
    bar_h = max(int(min(width, height) * 0.018), 6)
    bar_x = (width - bar_w) // 2
    bar_y = int(height * (0.86 if vertical else 0.2))
    prompt_y = bar_y - int(layout.en_size * 1.1)
    rect = f"m 0 0 l {bar_w} 0 {bar_w} {bar_h} 0 {bar_h}"
    ms = int(duration * 1000)

    events = [_header(layout)]
    events.append(_dialogue(0, duration, _bilingual(en, vi, layout, terms or [])))
    events.append(
        _dialogue(
            0,
            duration,
            f"{{\\an5\\pos({width // 2},{prompt_y})\\c{HIGHLIGHT}}}Đến lượt bạn nói",
        )
    )
    events.append(
        _dialogue(0, duration, f"{{\\pos({bar_x},{bar_y})\\bord0\\shad0\\c&H505050&\\p1}}{rect}", "Draw", 1)
    )
    events.append(
        _dialogue(
            0,
            duration,
            f"{{\\pos({bar_x},{bar_y})\\bord0\\shad0\\c{HIGHLIGHT}\\t(0,{ms},\\fscx0)\\p1}}{rect}",
            "Draw",
            2,
        )
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("".join(events), encoding="utf-8-sig")
    return output
