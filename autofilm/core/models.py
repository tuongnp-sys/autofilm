from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class StepStatus(str, Enum):
    pending = "pending"
    running = "running"
    done = "done"
    failed = "failed"
    skipped = "skipped"
    paused = "paused"


class WordTiming(BaseModel):
    word: str
    start: float
    end: float
    confidence: float | None = None


class TranscriptSegment(BaseModel):
    id: int
    start: float
    end: float
    text: str
    words: list[WordTiming] = Field(default_factory=list)


class Transcript(BaseModel):
    language: str = "en"
    duration: float | None = None
    source: str | None = None
    segments: list[TranscriptSegment] = Field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(segment.text.strip() for segment in self.segments if segment.text.strip())


class VocabItem(BaseModel):
    term: str
    ipa: str | None = None
    meaning_vi: str
    example: str | None = None
    kind: Literal["word", "phrasal_verb", "idiom", "collocation"] = "word"


class LessonLine(BaseModel):
    id: int
    start: float
    end: float
    en: str
    vi: str = ""
    speaker: str = ""
    tip: str = ""
    key: bool = False


class EnglishClipPlan(BaseModel):
    clip_id: str
    start: float
    end: float
    level: Literal["A1", "A2", "B1", "B2", "C1"] = "B1"
    title: str
    transcript_en: str
    translation_vi: str
    lines: list[LessonLine] = Field(default_factory=list)
    vocab: list[VocabItem] = Field(default_factory=list)
    description: str = ""
    hashtags: list[str] = Field(default_factory=list)
    notes: str | None = None
    guided: bool = False


class EnglishLessonPlan(BaseModel):
    source_title: str = ""
    source_url: str = ""
    license: str | None = None
    curated_by: str = "heuristic"
    clips: list[EnglishClipPlan] = Field(default_factory=list)


class StoryScene(BaseModel):
    scene_id: str
    narration: str
    visual_query: str | None = None
    image_prompt: str | None = None
    emotion: str | None = None
    duration: float | None = None


class JobStepState(BaseModel):
    name: str
    status: StepStatus = StepStatus.pending
    started_at: str | None = None
    finished_at: str | None = None
    artifact: str | None = None
    error: str | None = None


class JobState(BaseModel):
    job_id: str
    pipeline: str
    status: StepStatus = StepStatus.pending
    created_at: str = Field(default_factory=utc_now)
    updated_at: str = Field(default_factory=utc_now)
    input: dict[str, Any] = Field(default_factory=dict)
    steps: list[JobStepState] = Field(default_factory=list)
    error: str | None = None

    def step(self, name: str) -> JobStepState:
        for item in self.steps:
            if item.name == name:
                return item
        raise KeyError(f"Unknown step: {name}")
