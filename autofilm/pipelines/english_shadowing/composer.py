from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from autofilm.core.models import EnglishClipPlan, EnglishLessonPlan, LessonLine, TranscriptSegment
from autofilm.media import cards
from autofilm.media.ffmpeg_ops import concat_videos, duration_seconds, encode_args, ffmpeg
from autofilm.media.subtitles import write_ass, write_countdown_ass
from autofilm.providers.base import ProviderError
from autofilm.providers.tts import TTSClient

ROUNDS = [
    ("Lần 1", "Nghe tự nhiên"),
    ("Lần 2", "Nghe chậm {speed}x + Song ngữ"),
    ("Lần 3", "Nhại theo / Shadowing"),
]


def _fmt(value: float) -> str:
    return f"{value:.3f}"


def render_base(source: Path, output: Path, clip: EnglishClipPlan, size: tuple[int, int]) -> Path:
    width, height = size
    vertical = height > width
    bg = (
        f"[a]scale={width // 4}:{height // 4}:force_original_aspect_ratio=increase,"
        f"crop={width // 4}:{height // 4},boxblur=10:2,eq=brightness=-0.35:saturation=0.5,scale={width}:{height}[bg];"
    )
    if vertical:
        fg_h = int(height * 0.36) // 2 * 2
        fg = f"[b]scale={width}:{fg_h}:force_original_aspect_ratio=decrease:force_divisible_by=2[fg];"
        place = f"[bg][fg]overlay=(W-w)/2:{int(height * 0.19)}+({fg_h}-h)/2"
    else:
        fg = f"[b]scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2[fg];"
        band = int(height * 0.24)
        place = f"[bg][fg]overlay=(W-w)/2:(H-h)/2,drawbox=x=0:y={height - band}:w={width}:h={band}:color=black@0.45:t=fill"
    graph = f"[0:v]fps=30,split=2[a][b];{bg}{fg}{place},setsar=1[v]"
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg(
        [
            "-ss", _fmt(clip.start),
            "-t", _fmt(clip.end - clip.start),
            "-i", str(source),
            "-filter_complex", graph,
            "-map", "[v]", "-map", "0:a:0",
            *encode_args(),
            str(output),
        ]
    )
    return output


def _still(image: Path, output: Path, duration: float, *, audio: Path | None = None, ass: Path | None = None) -> Path:
    workdir = output.parent
    args = ["-loop", "1", "-framerate", "30", "-t", _fmt(duration), "-i", image.name]
    if audio:
        args += ["-i", audio.name]
    else:
        args += ["-f", "lavfi", "-t", _fmt(duration), "-i", "anullsrc=r=48000:cl=stereo"]
    vf = "setsar=1" + (f",ass={ass.name}" if ass else "")
    args += [
        "-vf", vf,
        "-af", "apad",
        "-map", "0:v", "-map", "1:a",
        "-t", _fmt(duration),
        *encode_args(),
        output.name,
    ]
    ffmpeg(args, cwd=workdir)
    return output


def _segment(
    base: Path,
    output: Path,
    *,
    start: float,
    length: float,
    ass: Path,
    overlay: Path | None,
    speed: float = 1.0,
) -> Path:
    workdir = output.parent
    args = ["-ss", _fmt(start), "-t", _fmt(length), "-i", base.name]
    graph = f"[0:v]setpts={1 / speed:.6f}*(PTS-STARTPTS),fps=30[s];"
    current = "s"
    if overlay:
        args += ["-i", overlay.name]
        graph += "[s][1:v]overlay=0:0[o];"
        current = "o"
    graph += f"[{current}]ass={ass.name}[v];"
    audio = "asetpts=PTS-STARTPTS" + (f",atempo={speed:.4f}" if speed != 1.0 else "")
    graph += f"[0:a]{audio}[a]"
    args += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]", *encode_args(), output.name]
    ffmpeg(args, cwd=workdir)
    return output


def _relative_segments(lines: list[LessonLine], origin: float, speed: float, limit: float) -> list[TranscriptSegment]:
    segments = []
    for i, line in enumerate(lines):
        start = max((line.start - origin) / speed, 0.0)
        end = (line.end - origin) / speed + 0.25
        if i + 1 < len(lines):
            end = min(end, max((lines[i + 1].start - origin) / speed, start + 0.1))
        end = min(end, limit)
        if end > start:
            segments.append(TranscriptSegment(id=line.id, start=start, end=end, text=line.en))
    return segments


def _join_audio(parts: list[Path], output: Path, gap: float) -> Path:
    args: list[str] = []
    chains = []
    for i, part in enumerate(parts):
        args += ["-i", str(part)]
        chains.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,apad=pad_dur={gap}[p{i}]")
    joined = "".join(f"[p{i}]" for i in range(len(parts)))
    graph = ";".join(chains) + f";{joined}concat=n={len(parts)}:v=0:a=1[a]"
    ffmpeg([*args, "-filter_complex", graph, "-map", "[a]", "-c:a", "pcm_s16le", str(output)])
    return output


def build_assets(clip: EnglishClipPlan, assets: Path, size: tuple[int, int], preset: dict[str, Any]) -> Path:
    """Create cards and vocabulary narration for one clip."""
    assets.mkdir(parents=True, exist_ok=True)
    speed = preset.get("slow_speed", 0.8)
    voices = preset.get("voices", {})
    gap = float(preset.get("cards", {}).get("vocab_gap", 0.5))

    cards.title_card(
        assets / "intro.png",
        size,
        title=clip.title,
        level=clip.level,
        subtitle="Nghe 3 lần: tự nhiên · chậm + song ngữ · nhại theo",
    )
    for i, (heading, detail) in enumerate(ROUNDS, start=1):
        text = detail.format(speed=speed)
        cards.round_card(assets / f"round{i}.png", size, heading=heading, detail=text)
        if size[1] > size[0]:
            cards.frame_overlay(assets / f"overlay{i}.png", size, title=clip.title, level=clip.level, label=f"{heading}: {text}")

    tts = TTSClient()
    failures = {"en": 0, "vi": 0}
    for i, item in enumerate(clip.vocab, start=1):
        cards.vocab_card(assets / f"vocab{i}.png", size, item=item, index=i, total=len(clip.vocab))
        parts: list[Path] = []
        for language, text in (("en", item.term), ("vi", item.meaning_vi)):
            if failures[language] >= 2:
                continue
            audio = assets / f"vocab{i}_{language}.mp3"
            try:
                tts.synthesize(text, audio, language=language, voice=voices.get(language))
            except ProviderError:
                failures[language] += 1
                continue
            failures[language] = 0
            parts.append(audio)
        if parts:
            _join_audio(parts, assets / f"vocab{i}.wav", gap)
    return assets


def compose_clip(
    source: Path,
    clip: EnglishClipPlan,
    assets: Path,
    output: Path,
    size: tuple[int, int],
    preset: dict[str, Any],
) -> Path:
    work = assets / "render"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    for png in assets.glob("*.png"):
        shutil.copy2(png, work / png.name)
    for wav in assets.glob("vocab*.wav"):
        shutil.copy2(wav, work / wav.name)

    speed = float(preset.get("slow_speed", 0.8))
    ratio = float(preset.get("shadow_pause_ratio", 1.2))
    pause_min = float(preset.get("shadow_pause_min", 1.5))
    card_cfg = preset.get("cards", {})
    vertical = size[1] > size[0]
    terms = [item.term for item in clip.vocab]
    translations = {line.id: line.vi for line in clip.lines if line.vi}

    base = render_base(source, work / "base.mp4", clip, size)
    base_len = duration_seconds(base)

    def overlay(i: int) -> Path | None:
        return work / f"overlay{i}.png" if vertical else None

    def label(i: int) -> str | None:
        if vertical:
            return None
        heading, detail = ROUNDS[i - 1]
        return f"{clip.level} · {heading}: {detail.format(speed=speed)}"

    def round_intro(i: int) -> Path:
        return _still(work / f"round{i}.png", work / f"r{i}_card.mp4", float(card_cfg.get("round_seconds", 1.6)))

    pieces = [_still(work / "intro.png", work / "intro.mp4", float(card_cfg.get("intro_seconds", 2.5)))]

    pieces.append(round_intro(1))
    ass1 = write_ass(
        _relative_segments(clip.lines, clip.start, 1.0, base_len),
        work / "r1.ass",
        play_res=size,
        label=label(1),
        duration=base_len,
    )
    pieces.append(_segment(base, work / "r1.mp4", start=0, length=base_len, ass=ass1, overlay=overlay(1)))

    pieces.append(round_intro(2))
    slow_len = base_len / speed
    ass2 = write_ass(
        _relative_segments(clip.lines, clip.start, speed, slow_len),
        work / "r2.ass",
        translations=translations,
        play_res=size,
        terms=terms,
        label=label(2),
        duration=slow_len,
    )
    pieces.append(_segment(base, work / "r2.mp4", start=0, length=base_len, ass=ass2, overlay=overlay(2), speed=speed))

    pieces.append(round_intro(3))
    for n, line in enumerate(clip.lines, start=1):
        start = max(line.start - clip.start - 0.1, 0.0)
        end = min(line.end - clip.start + 0.15, base_len)
        length = end - start
        if length <= 0.1:
            continue
        seg = TranscriptSegment(id=line.id, start=0, end=length, text=line.en)
        ass = write_ass(
            [seg],
            work / f"s{n}.ass",
            translations=translations,
            play_res=size,
            terms=terms,
            label=label(3),
            duration=length,
        )
        pieces.append(_segment(base, work / f"s{n}.mp4", start=start, length=length, ass=ass, overlay=overlay(3)))

        frame = work / f"s{n}_last.png"
        grab = ["-ss", _fmt(max(end - 0.1, start)), "-i", base.name]
        if vertical:
            grab += ["-i", "overlay3.png", "-filter_complex", "[0:v][1:v]overlay=0:0"]
        ffmpeg([*grab, "-frames:v", "1", "-update", "1", frame.name], cwd=work)

        pause = max(length * ratio, pause_min)
        countdown = write_countdown_ass(
            work / f"p{n}.ass", en=line.en, vi=line.vi, duration=pause, play_res=size, terms=terms
        )
        pieces.append(_still(frame, work / f"p{n}.mp4", pause, ass=countdown))

    for i in range(1, len(clip.vocab) + 1):
        audio = work / f"vocab{i}.wav"
        if audio.exists():
            pieces.append(_still(work / f"vocab{i}.png", work / f"v{i}.mp4", duration_seconds(audio) + 0.3, audio=audio))
        else:
            pieces.append(_still(work / f"vocab{i}.png", work / f"v{i}.mp4", 3.0))

    concat_videos(pieces, output)
    shutil.rmtree(work, ignore_errors=True)
    return output


def write_metadata(plan: EnglishLessonPlan, clip: EnglishClipPlan, output: Path) -> Path:
    vocab = "\n".join(f"- {v.term} {v.ipa or ''}: {v.meaning_vi}".replace("  ", " ") for v in clip.vocab)
    source = plan.source_url if plan.source_url.startswith("http") else plan.source_title
    text = (
        f"TITLE: {clip.title} | Luyện nghe nói tiếng Anh {clip.level}\n\n"
        f"DESCRIPTION:\n{clip.description}\n\n"
        f"Trình độ: {clip.level}\n\n"
        f"Từ vựng:\n{vocab}\n\n"
        f"Nguồn: {source}\n"
        f"Giấy phép: {plan.license or 'chưa rõ'}\n\n"
        f"{' '.join(clip.hashtags)}\n"
    )
    output.write_text(text, encoding="utf-8")
    return output
