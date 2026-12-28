"""Export a film as one self-contained, uncompressed zip for the phone app."""

from __future__ import annotations

import json
import shutil
import tempfile
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from autofilm.core.films import FilmStore
from autofilm.core.models import utc_now
from autofilm.core.project import ProjectStore
from autofilm.media.ffmpeg_ops import duration_seconds, ffmpeg, probe

FORMAT = "autofilm-pack"
QUALITIES = {"720": 1280, "480": 854, "original": 0}


def parse_episodes(spec: str | None) -> set[int] | None:
    """Parse '1-5,8' into episode numbers."""
    if not spec:
        return None
    numbers: set[int] = set()
    for chunk in spec.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            first, _, last = chunk.partition("-")
            start, end = int(first), int(last or first)
        except ValueError as exc:
            raise ValueError(f"Invalid episode range: {chunk}") from exc
        if start > end:
            raise ValueError(f"Invalid episode range: {chunk}")
        numbers.update(range(start, end + 1))
    return numbers or None


def _shrink(source: Path, output: Path, max_side: int) -> Path:
    stream = next((s for s in probe(source).get("streams", []) if s.get("codec_type") == "video"), {})
    side = max(int(stream.get("width") or 0), int(stream.get("height") or 0))
    if not max_side or side <= max_side:
        return source
    ffmpeg([
        "-i", str(source),
        "-vf", f"scale=w='min(iw,{max_side})':h='min(ih,{max_side})':force_original_aspect_ratio=decrease:force_divisible_by=2",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(output),
    ])
    return output


def _raw_mp3(source: Path, output: Path) -> Path:
    # Without ID3/Xing headers the phone can join parts into one continuous track.
    ffmpeg(["-i", str(source), "-c", "copy", "-map_metadata", "-1", "-id3v2_version", "0", "-write_xing", "0", str(output)])
    return output


def export_pack(
    store: ProjectStore,
    film_id: str,
    output: Path | None = None,
    *,
    episodes: set[int] | None = None,
    audio_only: bool = False,
    quality: str = "720",
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    if quality not in QUALITIES:
        raise ValueError(f"Quality must be one of: {', '.join(QUALITIES)}")
    films = FilmStore(store)
    film = films.get(film_id)
    selected = [s for s in films.episodes(film_id) if episodes is None or int(s.input.get("episode") or 0) in episodes]
    parts: list[tuple[Any, Path]] = []
    for state in selected:
        parts += [(state, p.parent) for p in sorted(store.parts_dir(state.job_id).glob("*/lesson.json"))]
    if not parts:
        raise ValueError(f"No exported lessons found for {film_id}")

    if output is None:
        numbers = sorted({int(s.input.get("episode") or 1) for s, _ in parts})
        suffix = "" if episodes is None else (f"-e{numbers[0]:02d}" if len(numbers) == 1 else f"-e{numbers[0]:02d}-{numbers[-1]:02d}")
        suffix += "-audio" if audio_only else ""
        output = store.root / "exports" / f"{film_id}{suffix}.zip"
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)

    film_info = {key: film.get(key) or "" for key in ("id", "title", "kind", "description")}
    partial = output.with_suffix(".zip.part")
    try:
        _write_pack(partial, parts, film_info, audio_only, quality, on_progress)
        partial.replace(output)
    finally:
        partial.unlink(missing_ok=True)
    return output


def _write_pack(partial: Path, parts, film_info, audio_only: bool, quality: str, on_progress) -> None:
    lessons: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(dir=partial.parent) as tmp_name, zipfile.ZipFile(partial, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
        tmp = Path(tmp_name)

        def prepare(item: tuple[Any, Path]) -> tuple[dict[str, Any], dict[str, Path]]:
            state, folder = item
            lesson = json.loads((folder / "lesson.json").read_text(encoding="utf-8"))
            work = tmp / lesson["id"]
            work.mkdir()
            has_video = not audio_only and (folder / "video.mp4").is_file()
            files = {name: _raw_mp3(folder / name, work / name) for name in ("listen.mp3", "shadow.mp3")}
            if has_video:
                files["video.mp4"] = _shrink(folder / "video.mp4", work / "video.mp4", QUALITIES[quality])
                if (folder / "poster.jpg").is_file():
                    files["poster.jpg"] = folder / "poster.jpg"
            lesson.update(
                film_id=film_info["id"],
                film_title=film_info["title"],
                film_kind=film_info["kind"],
                film_description=film_info["description"],
                episode_id=state.job_id,
                episode=int(state.input.get("episode") or 1),
                episode_title=state.input.get("title") or lesson.get("episode_title") or lesson.get("source_title"),
                media="video" if has_video else "audio",
                has_audio=True,
                youtube_id=None,
                local_video=has_video,
                files=sorted(files),
                audio_durations={name: round(duration_seconds(files[name]), 3) for name in ("listen.mp3", "shadow.mp3")},
            )
            return lesson, files

        with ThreadPoolExecutor(3) as pool:
            for offset in range(0, len(parts), 6):
                for lesson, files in pool.map(prepare, parts[offset:offset + 6]):
                    for name, path in files.items():
                        zf.write(path, f"media/{lesson['id']}/{name}")
                    shutil.rmtree(tmp / lesson["id"], ignore_errors=True)
                    lessons.append(lesson)
                    if on_progress:
                        on_progress(len(lessons), len(parts))
        manifest = {"format": FORMAT, "version": 1, "created_at": utc_now(), "film": film_info, "audio_only": audio_only, "lessons": lessons}
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
