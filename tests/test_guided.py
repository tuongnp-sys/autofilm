from __future__ import annotations

import json
import re
from pathlib import Path

from app import app
from fastapi.testclient import TestClient

from autofilm.core.models import EnglishLessonPlan, Transcript, TranscriptSegment, WordTiming
from autofilm.media.ffmpeg_ops import make_test_video
from autofilm.pipelines.english_shadowing import composer, guided
from autofilm.providers.align import _split_gap
from autofilm.providers.asr import _from_verbose_json


def _words(text: str, start: float = 0.0) -> list[WordTiming]:
    return [WordTiming(word=w, start=start + i * 0.3, end=start + i * 0.3 + 0.25) for i, w in enumerate(text.split())]


def _transcript(*chunks: list[WordTiming]) -> Transcript:
    words = [w for c in chunks for w in c]
    return Transcript(segments=[TranscriptSegment(id=1, start=words[0].start, end=words[-1].end, text=" ".join(w.word for w in words), words=words)])


def test_groq_words_follow_reading_order() -> None:
    payload = {
        "segments": [{"start": 0, "end": 2, "text": "Hi there."}, {"start": 2, "end": 4, "text": "Music"}, {"start": 4, "end": 6, "text": "Here's $10."}],
        "words": [{"word": "Hi", "start": 0, "end": 0.5}, {"word": "there.", "start": 2.1, "end": 2.3},
                  {"word": "Music", "start": 3, "end": 3.5}, {"word": "Here's $10.", "start": 4, "end": 5}],
    }
    t = _from_verbose_json(payload, "groq")
    assert [[w.word for w in s.words] for s in t.segments] == [["Hi", "there."], ["Here's", "$10."]]


def test_sentences_keep_titles_and_split_long_lines() -> None:
    long = "In Washington you can travel around the world with food trucks and it really does not cost a lot of money."
    lines = guided.sentences(_transcript(_words(f"Ms. Weaver is here. {long}")))
    assert lines[0].text == "Ms. Weaver is here."
    assert len(lines) == 3 and lines[2].text.startswith("and ")


def test_scenes_split_on_long_pauses() -> None:
    a = " ".join(["We are going to lunch now."] * 4)
    lines = guided.sentences(_transcript(_words(a), _words(a, 40)))
    assert len(guided.scenes(lines)) == 2


def test_gap_split_prefers_sentence_end() -> None:
    words = ["go", "now.", "Thanks.", "Okay,", "Jonathan"]
    anchors = [WordTiming(word="go", start=0, end=0.2), WordTiming(word="now.", start=0.2, end=0.5), None, None,
               WordTiming(word="Jonathan", start=20, end=20.5)]
    assert _split_gap(words, anchors, 1, 4, [(0, 1.0), (19.5, 21)]) == 3


class FakeLLM:
    last_provider = "fake"

    def complete_json(self, prompt: str, *, system=None, audio=None, mime="audio/mp3"):
        if '"level"' in prompt:
            return {"level": "A2", "summary": "Two friends meet.", "cast": [{"name": "Anna"}, {"name": "Pete"}], "pronouns": ""}
        assert audio and mime == "video/mp4"
        ids = [int(i) for i in re.findall(r'"id": (\d+), "at"', prompt)]
        return {"title": "gặp bạn", "description": "Hai người gặp nhau.",
                "lines": [{"id": i, "speaker": "anna" if n % 2 == 0 else "Pete", "vi": "chào", "tip": "", "key": n < 2}
                          for n, i in enumerate(ids)],
                "vocab": [{"term": "lunch", "meaning_vi": "bữa trưa"}, {"term": "missing", "meaning_vi": "x"}]}


def test_guided_lesson(tmp_path: Path) -> None:
    source = make_test_video(tmp_path / "src.mp4", seconds=6.0, width=320, height=180)
    t = _transcript(_words("Hi Pete. Want lunch? Sure thing.", 0.5))
    clips = guided.curate_guided(FakeLLM(), t, source, "Demo", padding=0.25, total=6.0, vocab_max=3)
    clip = clips[0]
    assert clip.guided and clip.title == "Gặp bạn" and clip.level == "A2"
    assert [l.speaker for l in clip.lines] == ["Anna", "Pete", "Anna"]
    assert [v.term for v in clip.vocab] == ["lunch"]
    lesson = composer.build_lesson("x-part01", EnglishLessonPlan(clips=clips), clip, {})
    assert lesson["guided"] and lesson["lines"][0]["speaker"] == "Anna" and lesson["lines"][0]["key"]
    json.dumps(lesson)


def test_guided_script_is_served() -> None:
    assert "function showGuided" in TestClient(app).get("/").text
