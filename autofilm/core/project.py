from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

from autofilm.core.config import get_settings
from autofilm.core.models import JobState, JobStepState, StepStatus, utc_now


JOB_SUBDIRS = ("01_source", "04_assets", "05_output")


def slugify(value: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip()).strip("-").lower()
    return text or "job"


class ProjectStore:
    def __init__(self, root: Path | None = None) -> None:
        settings = get_settings()
        self.root = Path(root) if root else settings.workspace_dir
        self.root.mkdir(parents=True, exist_ok=True)

    @property
    def films_dir(self) -> Path:
        return self.root / "films"

    def job_dir(self, job_id: str) -> Path:
        flat = self.root / job_id
        if flat.exists() or not self.films_dir.is_dir():
            return flat
        for film in self.films_dir.iterdir():
            nested = film / job_id
            if nested.is_dir():
                return nested
        return flat

    def parts_dir(self, job_id: str) -> Path:
        path = self.job_dir(job_id)
        return path / ("parts" if path.parent.parent == self.films_dir else "05_output")

    def create_job(
        self,
        pipeline: str,
        payload: dict[str, Any] | None = None,
        job_id: str | None = None,
        parent: Path | None = None,
    ) -> JobState:
        resolved_id = job_id or f"{slugify(pipeline)}-{uuid4().hex[:8]}"
        path = (parent / resolved_id) if parent else self.job_dir(resolved_id)
        path.mkdir(parents=True, exist_ok=True)
        for name in (("01_source", "parts") if parent else JOB_SUBDIRS):
            (path / name).mkdir(parents=True, exist_ok=True)
        state = JobState(job_id=resolved_id, pipeline=pipeline, input=payload or {})
        self.save_state(state)
        return state

    def state_path(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "project.json"

    def load_state(self, job_id: str) -> JobState:
        path = self.state_path(job_id)
        if not path.exists():
            raise FileNotFoundError(f"Job not found: {job_id}")
        return JobState.model_validate_json(path.read_text(encoding="utf-8"))

    def save_state(self, state: JobState) -> None:
        state.updated_at = utc_now()
        path = self.state_path(state.job_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(state.model_dump_json(indent=2), encoding="utf-8")

    def write_json(self, job_id: str, relative_path: str, data: Any) -> Path:
        path = self.job_dir(job_id) / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if hasattr(data, "model_dump"):
            payload = data.model_dump()
        else:
            payload = data
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def read_json(self, job_id: str, relative_path: str) -> Any:
        path = self.job_dir(job_id) / relative_path
        return json.loads(path.read_text(encoding="utf-8"))

    def list_jobs(self) -> list[JobState]:
        jobs: list[JobState] = []
        paths = [*self.root.glob("*/project.json"), *self.films_dir.glob("*/*/project.json")]
        for path in sorted(paths):
            jobs.append(JobState.model_validate_json(path.read_text(encoding="utf-8")))
        return jobs

    def ensure_steps(self, state: JobState, step_names: list[str]) -> JobState:
        existing = {step.name: step for step in state.steps}
        state.steps = [existing.get(name, JobStepState(name=name, status=StepStatus.pending)) for name in step_names]
        self.save_state(state)
        return state
