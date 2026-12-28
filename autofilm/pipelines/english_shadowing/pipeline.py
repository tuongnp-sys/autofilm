from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

from autofilm.core.config import load_preset
from autofilm.core.models import EnglishLessonPlan, JobState, Transcript
from autofilm.core.orchestrator import Orchestrator
from autofilm.core.project import ProjectStore
from autofilm.media.ffmpeg_ops import extract_audio, probe
from autofilm.pipelines.english_shadowing import composer
from autofilm.pipelines.english_shadowing.curation import (
    curate_heuristic,
    curate_llm,
    find_candidates,
    split_sentences,
)
from autofilm.providers.asr import ASRClient
from autofilm.providers.base import ProviderError
from autofilm.providers.downloader import fetch_source
from autofilm.providers.llm import LLMClient

PIPELINE = "english_shadowing"
STEP_NAMES = ["ingest", "transcribe", "plan", "assets", "compose"]


def _size(state: JobState, preset: dict) -> tuple[int, int]:
    ratio = preset["aspect_ratios"][state.input.get("aspect", "vertical")]
    scale = float(state.input.get("scale", 1.0))
    return int(ratio["width"] * scale) // 2 * 2, int(ratio["height"] * scale) // 2 * 2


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
    kinds = {s.get("codec_type") for s in info.get("streams", [])}
    if not {"video", "audio"} <= kinds:
        raise ProviderError("Source must contain both video and audio")
    media.duration = float(info.get("format", {}).get("duration") or media.duration)
    extract_audio(Path(media.path), target / "audio.wav")
    return str(store.write_json(state.job_id, "01_source/source.json", media.to_dict()))


def step_transcribe(state: JobState, store: ProjectStore) -> str:
    audio = store.job_dir(state.job_id) / "01_source" / "audio.wav"
    transcript = ASRClient().transcribe(audio, language="en")
    if not transcript.segments:
        raise ProviderError("No English speech was detected in the source")
    return str(store.write_json(state.job_id, "02_transcript.json", transcript))


def step_plan(state: JobState, store: ProjectStore) -> str:
    preset = load_preset(PIPELINE)
    clip_cfg = preset["clip"]
    vocab_cfg = preset.get("vocab", {})
    source = _source(state, store)
    transcript = Transcript.model_validate(store.read_json(state.job_id, "02_transcript.json"))
    sentences = split_sentences(transcript)
    count = max(1, int(state.input.get("clips") or clip_cfg.get("max_clips", 1)))
    candidates = find_candidates(
        sentences,
        min_seconds=float(clip_cfg["min_seconds"]),
        max_seconds=float(clip_cfg["max_seconds"]),
        limit=max(6, count * 2),
    )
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
    if llm.available():
        try:
            clips = curate_llm(llm, candidates, count, vocab_min=int(vocab_cfg.get("min_items", 3)), **common)
            curated_by = llm.last_provider or "llm"
        except ProviderError as exc:
            curated_by = "heuristic"
            state.input["llm_error"] = str(exc)[:500]
    if not clips:
        clips = curate_heuristic(candidates, count, **common)

    plan = EnglishLessonPlan(
        source_title=source.get("title", ""),
        source_url=source.get("url", ""),
        license=source.get("license"),
        curated_by=curated_by,
        clips=clips,
    )
    return str(store.write_json(state.job_id, "03_plan.json", plan))


def step_assets(state: JobState, store: ProjectStore) -> str:
    preset = load_preset(PIPELINE)
    size = _size(state, preset)
    root = store.job_dir(state.job_id) / "04_assets"
    for clip in _plan(state, store).clips:
        target = root / clip.clip_id
        if target.exists():
            shutil.rmtree(target)
        composer.build_assets(clip, target, size, preset)
    return str(root)


def step_compose(state: JobState, store: ProjectStore) -> str:
    preset = load_preset(PIPELINE)
    size = _size(state, preset)
    job = store.job_dir(state.job_id)
    source = Path(_source(state, store)["path"])
    plan = _plan(state, store)
    out_dir = job / "05_output"
    out_dir.mkdir(parents=True, exist_ok=True)
    aspect = state.input.get("aspect", "vertical")
    for clip in plan.clips:
        stem = f"{clip.clip_id}_{aspect}"
        composer.compose_clip(source, clip, job / "04_assets" / clip.clip_id, out_dir / f"{stem}.mp4", size, preset)
        composer.write_metadata(plan, clip, out_dir / f"{stem}.metadata.txt")
    return str(out_dir)


STEPS = [
    ("ingest", step_ingest),
    ("transcribe", step_transcribe),
    ("plan", step_plan),
    ("assets", step_assets),
    ("compose", step_compose),
]


def run_english_shadowing(
    source: str | None = None,
    *,
    job_id: str | None = None,
    aspect: str = "vertical",
    clips: int | None = None,
    require_cc: bool = False,
    max_duration: float | None = None,
    scale: float = 1.0,
    pause_for_review: bool = False,
    from_step: str | None = None,
    on_step: Callable[[str], None] | None = None,
    store: ProjectStore | None = None,
) -> JobState:
    store = store or ProjectStore()
    if job_id:
        state = store.load_state(job_id)
        if state.pipeline != PIPELINE:
            raise ValueError(f"Job {job_id} belongs to pipeline {state.pipeline}")
    else:
        if not source:
            raise ValueError("Provide a source URL/file or an existing job id")
        if aspect not in {"vertical", "horizontal"}:
            raise ValueError("aspect must be vertical or horizontal")
        if not source.startswith(("http://", "https://")):
            source = str(Path(source).expanduser().resolve())
        state = store.create_job(
            PIPELINE,
            {
                "source": source,
                "aspect": aspect,
                "clips": clips,
                "require_cc": require_cc,
                "max_duration": max_duration,
                "scale": scale,
            },
        )
    return Orchestrator(store).run(
        state,
        STEPS,
        from_step=from_step,
        stop_after="plan" if pause_for_review else None,
        on_step=on_step,
    )
