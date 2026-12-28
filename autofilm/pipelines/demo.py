from __future__ import annotations

from autofilm.core.models import JobState
from autofilm.core.orchestrator import Orchestrator
from autofilm.core.project import ProjectStore
from autofilm.media.ffmpeg_ops import cut_clip, duration_seconds, make_test_video, reframe


def _step_make_source(state: JobState, store: ProjectStore) -> str:
    output = store.job_dir(state.job_id) / "01_source" / "sample.mp4"
    make_test_video(output, seconds=3.0)
    return str(output)


def _step_cut(state: JobState, store: ProjectStore) -> str:
    source = store.job_dir(state.job_id) / "01_source" / "sample.mp4"
    output = store.job_dir(state.job_id) / "04_assets" / "clip.mp4"
    cut_clip(source, output, 0.4, 2.2)
    return str(output)


def _step_reframe(state: JobState, store: ProjectStore) -> str:
    source = store.job_dir(state.job_id) / "04_assets" / "clip.mp4"
    output = store.job_dir(state.job_id) / "05_output" / "vertical.mp4"
    reframe(source, output, 1080, 1920, blur_background=True)
    store.write_json(
        state.job_id,
        "05_output/metadata.json",
        {"duration": duration_seconds(output), "width": 1080, "height": 1920},
    )
    return str(output)


DEMO_STEPS = [
    ("make_source", _step_make_source),
    ("cut", _step_cut),
    ("reframe", _step_reframe),
]


def run_demo(*, job_id: str | None = None, resume: bool = True, from_step: str | None = None) -> JobState:
    store = ProjectStore()
    orchestrator = Orchestrator(store)
    if job_id:
        state = store.load_state(job_id)
    else:
        state = store.create_job("demo", {"kind": "core-smoke"})
    return orchestrator.run(state, DEMO_STEPS, resume=resume, from_step=from_step)
