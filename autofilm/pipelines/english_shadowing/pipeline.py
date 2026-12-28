from __future__ import annotations

import shutil
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from autofilm.core.config import load_preset
from autofilm.core.films import FilmStore, guess_kind
from autofilm.core.models import EnglishLessonPlan, JobState, Transcript
from autofilm.core.orchestrator import Orchestrator
from autofilm.core.project import ProjectStore
from autofilm.media.ffmpeg_ops import extract_audio, probe
from autofilm.pipelines.english_shadowing import composer
from autofilm.pipelines.english_shadowing.curation import (
    LEVELS,
    curate_heuristic,
    curate_llm,
    find_candidates,
    split_parts,
    split_sentences,
)
from autofilm.providers.asr import ASRClient
from autofilm.providers.base import ProviderError
from autofilm.providers.downloader import fetch_source, peek_title, youtube_id
from autofilm.providers.llm import LLMClient

PIPELINE = "english_shadowing"
STEP_NAMES = ["ingest", "transcribe", "plan", "compose"]


def _source(state: JobState, store: ProjectStore) -> dict:
    return store.read_json(state.job_id, "01_source/source.json")


def _plan(state: JobState, store: ProjectStore) -> EnglishLessonPlan:
    return EnglishLessonPlan.model_validate(store.read_json(state.job_id, "03_plan.json"))


def step_ingest(state: JobState, store: ProjectStore) -> str:
    target = store.job_dir(state.job_id) / "01_source"
    for old in target.glob("*"):
        if old.is_file():
            old.unlink()
    media = fetch_source(
        state.input["source"],
        target,
        require_cc=bool(state.input.get("require_cc")),
        max_duration=state.input.get("max_duration"),
    )
    info = probe(Path(media.path))
    kinds = {s.get("codec_type") for s in info.get("streams", []) if not s.get("disposition", {}).get("attached_pic")}
    if "audio" not in kinds:
        raise ProviderError("Source must contain an audio track")
    state.input["media"] = "video" if "video" in kinds else "audio"
    if state.input["media"] == "audio":
        media.youtube_id = None
    film_id = state.input.get("film_id")
    if film_id:
        films = FilmStore(store)
        film = films.get(film_id)
        if film.get("auto") and len(films.episodes(film_id)) == 1 and film["kind"] != state.input["media"]:
            film["kind"] = state.input["media"]
            films.save(film)
    media.duration = float(info.get("format", {}).get("duration") or media.duration)
    extract_audio(Path(media.path), target / "audio.wav")
    return str(store.write_json(state.job_id, "01_source/source.json", media.to_dict()))


def step_transcribe(state: JobState, store: ProjectStore) -> str:
    audio = store.job_dir(state.job_id) / "01_source" / "audio.wav"
    transcript = ASRClient().transcribe(audio, language="en")
    if not transcript.segments:
        raise ProviderError("No English speech was detected in the source")
    if state.input.get("guided") and transcript.source == "groq":
        from autofilm.providers.align import realign

        transcript = realign(transcript, audio)
    return str(store.write_json(state.job_id, "02_transcript.json", transcript))


def _guided_plan(state: JobState, store: ProjectStore, preset: dict, source: dict, transcript: Transcript) -> str:
    from autofilm.pipelines.english_shadowing.guided import curate_guided

    llm = LLMClient()
    if not llm.available():
        raise ProviderError("Guided lessons need GEMINI_API_KEY or GROQ_API_KEY in .env")
    cache = store.job_dir(state.job_id) / "03_plan.partial.json"
    clips = curate_guided(
        llm, transcript, Path(source["path"]), source.get("title", ""),
        cache=cache,
        video=state.input.get("media") != "audio",
        padding=float(preset["clip"].get("padding", 0.25)),
        total=source.get("duration") or transcript.duration,
        vocab_max=int(preset.get("vocab", {}).get("max_items", 5)),
    )
    for index, clip in enumerate(clips, start=1):
        clip.clip_id = f"part{index:02d}"
        if state.input.get("level"):
            clip.level = state.input["level"]
    plan = EnglishLessonPlan(
        source_title=source.get("title", ""), source_url=source.get("url", ""), license=source.get("license"),
        curated_by=llm.last_provider or "llm", clips=clips,
    )
    path = store.write_json(state.job_id, "03_plan.json", plan)
    cache.unlink(missing_ok=True)
    return str(path)


def step_plan(state: JobState, store: ProjectStore) -> str:
    preset = load_preset(PIPELINE)
    clip_cfg = preset["clip"]
    vocab_cfg = preset.get("vocab", {})
    source = _source(state, store)
    transcript = Transcript.model_validate(store.read_json(state.job_id, "02_transcript.json"))
    if state.input.get("guided"):
        return _guided_plan(state, store, preset, source, transcript)
    sentences = split_sentences(transcript)
    bounds = {"min_seconds": float(clip_cfg["min_seconds"]), "max_seconds": float(clip_cfg["max_seconds"])}
    full = bool(state.input.get("full"))
    if full:
        candidates = split_parts(sentences, **bounds)
        count = len(candidates)
    else:
        count = max(1, int(state.input.get("clips") or clip_cfg.get("max_clips", 1)))
        candidates = find_candidates(sentences, limit=max(6, count * 2), **bounds)
    if not candidates:
        raise ProviderError("Transcript has no usable sentences")

    common = {
        "padding": float(clip_cfg.get("padding", 0.25)),
        "total": source.get("duration") or transcript.duration,
        "vocab_max": int(vocab_cfg.get("max_items", 5)),
    }
    llm = LLMClient()
    curated_by = "heuristic"
    clips = []
    vocab_min = int(vocab_cfg.get("min_items", 3))
    if llm.available() and full:
        # Curate each consecutive part on its own so none is dropped.
        for window in candidates:
            try:
                clips += curate_llm(llm, [window], 1, vocab_min=vocab_min, **common)
                curated_by = llm.last_provider or "llm"
            except ProviderError as exc:
                state.input["llm_error"] = str(exc)[:500]
                clips += curate_heuristic([window], 1, **common)
    elif llm.available():
        try:
            clips = curate_llm(llm, candidates, count, vocab_min=vocab_min, **common)
            curated_by = llm.last_provider or "llm"
        except ProviderError as exc:
            curated_by = "heuristic"
            state.input["llm_error"] = str(exc)[:500]
    if not clips:
        clips = curate_heuristic(candidates, count, **common)

    clips.sort(key=lambda clip: clip.start)
    level = state.input.get("level")
    for index, clip in enumerate(clips, start=1):
        clip.clip_id = f"part{index:02d}"
        if level:
            clip.level = level
        if clip.title == "Luyện nghe nói tiếng Anh":
            clip.title = f"Phần {index}"

    plan = EnglishLessonPlan(
        source_title=source.get("title", ""),
        source_url=source.get("url", ""),
        license=source.get("license"),
        curated_by=curated_by,
        clips=clips,
    )
    return str(store.write_json(state.job_id, "03_plan.json", plan))


def step_compose(state: JobState, store: ProjectStore) -> str:
    preset = load_preset(PIPELINE)
    info = _source(state, store)
    source = Path(info["path"])
    audio_only = state.input.get("media") == "audio"
    embed_id = None if audio_only else info.get("youtube_id") or youtube_id(info.get("url") or "")
    plan = _plan(state, store)
    out_dir = store.parts_dir(state.job_id)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    clips = sorted(plan.clips, key=lambda clip: clip.start)

    def export(index: int, clip) -> None:
        part_id = f"part{index:02d}"
        if clip.title.startswith("Luyện nghe nói tiếng Anh"):
            clip = clip.model_copy(update={"title": f"Phần {index}"})
        composer.export_lesson(
            source,
            plan,
            clip,
            out_dir / part_id,
            f"{state.job_id}-{part_id}",
            preset,
            scale=float(state.input.get("scale", 1.0)),
            youtube_id=embed_id,
            audio_only=audio_only,
            placement={
                "film_id": state.input.get("film_id") or state.job_id,
                "episode_id": state.job_id,
                "episode": int(state.input.get("episode") or 1),
                "episode_title": state.input.get("title") or plan.source_title,
                "part": index,
            },
        )

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda pair: export(*pair), enumerate(clips, start=1)))
    return str(out_dir)


STEPS = [
    ("ingest", step_ingest),
    ("transcribe", step_transcribe),
    ("plan", step_plan),
    ("compose", step_compose),
]


def run_english_shadowing(
    source: str | None = None,
    *,
    job_id: str | None = None,
    clips: int | None = None,
    require_cc: bool = False,
    max_duration: float | None = None,
    scale: float = 1.0,
    pause_for_review: bool = False,
    from_step: str | None = None,
    on_step: Callable[[str], None] | None = None,
    store: ProjectStore | None = None,
    film: str | None = None,
    episode: int | None = None,
    title: str | None = None,
    level: str | None = None,
    full: bool = False,
    guided: bool = False,
) -> JobState:
    store = store or ProjectStore()
    if level:
        level = level.strip().upper()
        if level not in LEVELS:
            raise ValueError(f"Level must be one of: {', '.join(sorted(LEVELS))}")
    if job_id:
        state = store.load_state(job_id)
        if state.pipeline != PIPELINE:
            raise ValueError(f"Job {job_id} belongs to pipeline {state.pipeline}")
        if film and film != state.input.get("film_id"):
            raise ValueError(f"{job_id} belongs to film {state.input.get('film_id')}")
        updates = {k: v for k, v in {"clips": clips, "title": title, "level": level, "full": full or None, "guided": guided or None}.items() if v is not None}
        changed = {k for k, v in updates.items() if state.input.get(k) != v}
        state.input.update(updates)
        if changed and not from_step:
            done = {s.name for s in state.steps if s.status.value == "done"}
            redo = "transcribe" if "guided" in changed else "plan" if changed - {"title"} else "compose"
            if redo in done:
                from_step = redo
    else:
        if not source:
            raise ValueError("Provide a source URL/file or an existing job id")
        if not source.startswith(("http://", "https://")):
            path = Path(source).expanduser().resolve()
            if not path.is_file():
                raise FileNotFoundError(f"Source file not found: {source}")
            source = str(path)
        films = FilmStore(store)
        if episode is not None and not 1 <= episode <= 999:
            raise ValueError("Episode number must be between 1 and 999")
        if film:
            films.get(film)
        else:
            film = films.create(title or peek_title(source), kind=guess_kind(source), auto=True)["id"]
        state = films.add_episode(
            film,
            PIPELINE,
            {
                "source": source,
                "clips": clips,
                "require_cc": require_cc,
                "max_duration": max_duration,
                "scale": scale,
                "title": title,
                "level": level,
                "full": full,
                "guided": guided,
            },
            episode,
        )
    return Orchestrator(store).run(
        state,
        STEPS,
        from_step=from_step,
        stop_after="plan" if pause_for_review else None,
        on_step=on_step,
    )
