from __future__ import annotations

from collections.abc import Callable
from typing import Any

from autofilm.core.models import JobState, StepStatus, utc_now
from autofilm.core.project import ProjectStore


StepFn = Callable[[JobState, ProjectStore], Any]


class Orchestrator:
    def __init__(self, store: ProjectStore | None = None) -> None:
        self.store = store or ProjectStore()

    def run(
        self,
        state: JobState,
        steps: list[tuple[str, StepFn]],
        *,
        resume: bool = True,
        from_step: str | None = None,
    ) -> JobState:
        step_names = [name for name, _ in steps]
        state = self.store.ensure_steps(state, step_names)
        state.status = StepStatus.running
        state.error = None
        self.store.save_state(state)

        start_index = 0
        if from_step:
            if from_step not in step_names:
                raise ValueError(f"Unknown step '{from_step}'. Available: {', '.join(step_names)}")
            start_index = step_names.index(from_step)
            for name in step_names[start_index:]:
                step = state.step(name)
                step.status = StepStatus.pending
                step.error = None
                step.started_at = None
                step.finished_at = None

        for index, (name, fn) in enumerate(steps):
            step = state.step(name)
            if index < start_index:
                continue
            if resume and from_step is None and step.status == StepStatus.done:
                continue

            step.status = StepStatus.running
            step.started_at = utc_now()
            step.error = None
            self.store.save_state(state)
            try:
                artifact = fn(state, self.store)
                step.status = StepStatus.done
                step.finished_at = utc_now()
                if isinstance(artifact, str):
                    step.artifact = artifact
                self.store.save_state(state)
            except Exception as exc:  # noqa: BLE001 - persist failure then re-raise
                step.status = StepStatus.failed
                step.finished_at = utc_now()
                step.error = f"{type(exc).__name__}: {exc}"
                state.status = StepStatus.failed
                state.error = step.error
                self.store.save_state(state)
                raise

        state.status = StepStatus.done
        self.store.save_state(state)
        return state
