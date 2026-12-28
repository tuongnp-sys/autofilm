from __future__ import annotations

from pathlib import Path

from autofilm.core.models import TranscriptSegment
from autofilm.core.orchestrator import Orchestrator
from autofilm.core.project import ProjectStore
from autofilm.media.subtitles import write_ass
from autofilm.providers.llm import extract_json


def test_extract_json_from_fenced_block() -> None:
    payload = extract_json('Here you go:\n```json\n{"ok": true, "n": 2}\n```')
    assert payload == {"ok": True, "n": 2}


def test_project_checkpoint_and_resume(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path)
    state = store.create_job("demo", {"x": 1}, job_id="demo-test")
    calls: list[str] = []

    def step_a(job, project):
        calls.append("a")
        project.write_json(job.job_id, "a.json", {"ok": True})
        return "a.json"

    def step_b(job, project):
        calls.append("b")
        return "b.json"

    orch = Orchestrator(store)
    done = orch.run(state, [("a", step_a), ("b", step_b)])
    assert done.status.value == "done"
    assert calls == ["a", "b"]

    calls.clear()
    resumed = orch.run(store.load_state("demo-test"), [("a", step_a), ("b", step_b)], resume=True)
    assert resumed.status.value == "done"
    assert calls == []


def test_write_ass_bilingual(tmp_path: Path) -> None:
    segments = [TranscriptSegment(id=1, start=0.0, end=1.5, text="Hello there")]
    path = write_ass(segments, tmp_path / "out.ass", translations={1: "Xin chào"})
    text = path.read_text(encoding="utf-8-sig")
    assert "Hello there" in text
    assert "Xin chào" in text
