"""Export an immersive lesson: local video, original voice and separate text layers."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from autofilm.core.models import EnglishClipPlan, EnglishLessonPlan
from autofilm.media.ffmpeg_ops import ffmpeg
from studio import texts


def _fmt(value: float) -> str:
    return f"{value:.3f}"


def lesson_lines(clip: EnglishClipPlan) -> list[dict[str, Any]]:
    duration = clip.end - clip.start
    lines = []
    for line in clip.lines:
        start = min(max(line.start - clip.start, 0.0), duration)
        end = min(max(line.end - clip.start, start), duration)
        if end > start and line.en.strip():
            item: dict[str, Any] = {"id": line.id, "start": round(start, 3), "end": round(end, 3), "en": line.en.strip(), "vi": line.vi.strip()}
            if clip.guided:
                item.update(speaker=line.speaker, tip=line.tip, key=line.key)
            lines.append(item)
    return lines


def _vocab_line(term: str, lines: list[dict[str, Any]]) -> int | None:
    pattern = re.compile(r"(?<!\w)" + re.escape(term.strip()) + r"(?!\w)", re.IGNORECASE)
    for line in lines:
        if pattern.search(line["en"]):
            return line["id"]
    return None


def build_lesson(
    lesson_id: str,
    plan: EnglishLessonPlan,
    clip: EnglishClipPlan,
    preset: dict[str, Any],
    youtube_id: str | None = None,
) -> dict[str, Any]:
    lines = lesson_lines(clip)
    return {
        **({"guided": True} if clip.guided else {}),
        "id": lesson_id,
        "title": clip.title,
        "level": clip.level,
        "description": clip.description,
        "duration": round(clip.end - clip.start, 3),
        "source_title": plan.source_title,
        "source_url": plan.source_url if plan.source_url.startswith("http") else "",
        "license": plan.license,
        "youtube_id": youtube_id,
        "source_start": round(clip.start, 3),
        "has_audio": True,
        "shadow_pause_ratio": float(preset.get("shadow_pause_ratio", 1.2)),
        "shadow_pause_min": float(preset.get("shadow_pause_min", 1.5)),
        "lines": lines,
        "vocab": [{**item.model_dump(), "line_id": _vocab_line(item.term, lines)} for item in clip.vocab],
    }


def export_video(source: Path, clip: EnglishClipPlan, output: Path, *, max_side: int, crf: int) -> Path:
    scale = (
        f"scale=w='min(iw,{max_side})':h='min(ih,{max_side})':"
        "force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1"
    )
    ffmpeg(
        [
            "-ss", _fmt(clip.start), "-t", _fmt(clip.end - clip.start), "-i", str(source),
            "-map", "0:v:0", "-map", "0:a:0", "-vf", scale,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-maxrate", "1200k", "-bufsize", "2400k",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart", str(output),
        ]
    )
    return output


def _mp3(bitrate: str) -> list[str]:
    return ["-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", bitrate]


def export_audio(source: Path, clip: EnglishClipPlan, output: Path, bitrate: str) -> Path:
    ffmpeg(["-ss", _fmt(clip.start), "-t", _fmt(clip.end - clip.start), "-i", str(source), "-vn", *_mp3(bitrate), str(output)])
    return output


def export_shadow_audio(audio: Path, lesson: dict[str, Any], output: Path, bitrate: str) -> Path:
    """Original sentences separated by silence so learners can repeat with the screen off."""
    lines = lesson["lines"]
    duration = lesson["duration"]
    chains = [f"[0:a]asplit={len(lines)}" + "".join(f"[in{i}]" for i in range(len(lines)))]
    for i, line in enumerate(lines):
        start = max(line["start"] - 0.1, 0.0)
        end = min(line["end"] + 0.15, duration)
        pause = max((end - start) * lesson["shadow_pause_ratio"], lesson["shadow_pause_min"])
        chains.append(
            f"[in{i}]atrim=start={_fmt(start)}:end={_fmt(end)},asetpts=PTS-STARTPTS,"
            f"apad=pad_dur={_fmt(pause)}[p{i}]"
        )
    chains.append("".join(f"[p{i}]" for i in range(len(lines))) + f"concat=n={len(lines)}:v=0:a=1[a]")
    ffmpeg(["-i", str(audio), "-filter_complex", ";".join(chains), "-map", "[a]", *_mp3(bitrate), str(output)])
    return output


def export_lesson(
    source: Path,
    plan: EnglishLessonPlan,
    clip: EnglishClipPlan,
    output_dir: Path,
    lesson_id: str,
    preset: dict[str, Any],
    *,
    scale: float = 1.0,
    youtube_id: str | None = None,
    audio_only: bool = False,
    placement: dict[str, Any] | None = None,
) -> Path:
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True)
    lesson = build_lesson(lesson_id, plan, clip, preset, None if audio_only else youtube_id)
    lesson["media"] = "audio" if audio_only else "video"
    lesson.update(placement or {})
    if not lesson["lines"]:
        raise ValueError(f"{clip.clip_id} has no spoken lines")

    bitrate = str(preset.get("audio", {}).get("bitrate", "64k"))
    if not audio_only:
        # Always keep a local copy for offline study; YouTube lessons are only embedded online.
        video_cfg = preset.get("video", {})
        max_side = max(int(video_cfg.get("max_side", 1280) * scale) // 2 * 2, 160)
        video = export_video(source, clip, output_dir / "video.mp4", max_side=max_side, crf=int(video_cfg.get("crf", 24)))
        ffmpeg(["-ss", _fmt(min(1.0, lesson["duration"] / 2)), "-i", str(video), "-frames:v", "1", "-q:v", "4", str(output_dir / "poster.jpg")])

    listen = export_audio(source, clip, output_dir / "listen.mp3", bitrate)
    export_shadow_audio(listen, lesson, output_dir / "shadow.mp3", bitrate)
    for name in ("en.vtt", "bilingual.vtt", "script.txt"):
        (output_dir / name).write_text(texts.render(lesson, name) or "", encoding="utf-8")
    (output_dir / "lesson.json").write_text(json.dumps(lesson, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_dir
