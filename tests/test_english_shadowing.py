from __future__ import annotations

import json
from pathlib import Path

from autofilm.core.config import load_preset
from autofilm.core.models import EnglishLessonPlan, Transcript, TranscriptSegment, WordTiming
from autofilm.core.orchestrator import Orchestrator
from autofilm.core.project import ProjectStore
from autofilm.media.ffmpeg_ops import duration_seconds, make_test_video, mix_bgm, probe
from autofilm.media.subtitles import highlight_terms, write_countdown_ass
from autofilm.pipelines.english_shadowing import composer
from autofilm.pipelines.english_shadowing.curation import (
    curate_heuristic,
    curate_llm,
    find_candidates,
    split_sentences,
)
from autofilm.providers.downloader import is_creative_commons


def _transcript(sentences: int = 12) -> Transcript:
    segments = []
    t = 0.0
    for i in range(sentences):
        words = []
        for token in "We should schedule another important meeting tomorrow.".split():
            words.append(WordTiming(word=token, start=t, end=t + 0.4, confidence=0.9))
            t += 0.45
        segments.append(TranscriptSegment(id=i + 1, start=words[0].start, end=words[-1].end, text="x", words=words))
        t += 0.3
    return Transcript(segments=segments, duration=t)


def test_split_and_candidates() -> None:
    sentences = split_sentences(_transcript())
    assert len(sentences) == 12
    assert sentences[0].text.endswith("tomorrow.")
    candidates = find_candidates(sentences, min_seconds=15, max_seconds=20)
    assert candidates
    for window in candidates:
        assert 15 <= window[-1].end - window[0].start <= 20


def test_heuristic_and_llm_curation() -> None:
    window = split_sentences(_transcript(6))
    clips = curate_heuristic(
        [window], 1, padding=0.2, total=None, vocab_max=3, translate=lambda s: "nghĩa", ipa=lambda w: "/x/"
    )
    assert len(clips[0].vocab) == 3
    assert all(line.vi == "nghĩa" for line in clips[0].lines)

    class FakeLLM:
        def complete_json(self, prompt, system=None):
            return {
                "clips": [
                    {
                        "candidate_id": 0,
                        "level": "b2",
                        "title": "Hẹn họp",
                        "hashtags": ["english"],
                        "translations": [{"id": s.id, "vi": "câu"} for s in window],
                        "vocab": [{"term": "schedule", "meaning_vi": "lên lịch", "kind": "verb"}],
                    }
                ]
            }

    llm_clips = curate_llm(FakeLLM(), [window], 1, padding=0.2, total=None, vocab_min=1, vocab_max=3)
    assert llm_clips[0].level == "B2"
    assert llm_clips[0].hashtags == ["#english"]
    assert llm_clips[0].vocab[0].kind == "word"


def test_subtitle_helpers(tmp_path: Path) -> None:
    assert "\\c" in highlight_terms("Check in now", ["check in"])
    assert "{" not in highlight_terms("{bad}", [])
    path = write_countdown_ass(tmp_path / "c.ass", en="Hi", vi="Chào", duration=2, play_res=(1080, 1920))
    assert "Đến lượt bạn nói" in path.read_text(encoding="utf-8-sig")


def test_license_filter() -> None:
    assert is_creative_commons("Creative Commons Attribution license (reuse allowed)")
    assert not is_creative_commons(None)


def test_youtube_id() -> None:
    from autofilm.providers.downloader import youtube_id

    for url in (
        "https://www.youtube.com/watch?v=AGYPb0eeIs8&t=3",
        "https://youtu.be/AGYPb0eeIs8",
        "https://m.youtube.com/shorts/AGYPb0eeIs8",
    ):
        assert youtube_id(url) == "AGYPb0eeIs8"
    assert youtube_id("https://vimeo.com/123") is None
    assert youtube_id("D:/videos/a.mp4") is None


def test_pause_and_resume(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path)
    state = store.create_job("x")
    calls: list[str] = []
    steps = [(name, (lambda n: lambda s, p: calls.append(n))(name)) for name in ("a", "b", "c")]
    orch = Orchestrator(store)
    paused = orch.run(state, steps, stop_after="b")
    assert paused.status.value == "paused"
    done = orch.run(store.load_state(state.job_id), steps)
    assert done.status.value == "done"
    assert calls == ["a", "b", "c"]


def test_export_lesson(tmp_path: Path) -> None:
    source = make_test_video(tmp_path / "src.mp4", seconds=4.0, width=640, height=360)
    window = [
        TranscriptSegment(id=1, start=0.2, end=1.4, text="Hello there my friend."),
        TranscriptSegment(id=2, start=1.8, end=3.0, text="This is a wonderful day."),
    ]
    clip = curate_heuristic(
        [window], 1, padding=0.1, total=4.0, vocab_max=1, translate=lambda s: "xin chào", ipa=lambda w: "/x/"
    )[0]
    plan = EnglishLessonPlan(source_title="src", clips=[clip])
    out = composer.export_lesson(source, plan, clip, tmp_path / "lesson", "job-clip01", load_preset("english_shadowing"))

    lesson = json.loads((out / "lesson.json").read_text(encoding="utf-8"))
    video = next(s for s in probe(out / "video.mp4")["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (640, 360)
    assert abs(duration_seconds(out / "listen.mp3") - lesson["duration"]) < 0.3
    assert duration_seconds(out / "shadow.mp3") > lesson["duration"]
    assert lesson["vocab"][0]["line_id"] == 2
    assert "xin chào" in (out / "script.txt").read_text(encoding="utf-8")
    assert "xin chào" not in (out / "en.vtt").read_text(encoding="utf-8")
    assert "xin chào" in (out / "bilingual.vtt").read_text(encoding="utf-8")

    mixed = mix_bgm(out / "video.mp4", source, tmp_path / "mixed.mp4")
    assert abs(duration_seconds(mixed) - duration_seconds(out / "video.mp4")) < 0.5

    embedded = composer.export_lesson(
        source, plan, clip, tmp_path / "embedded", "job-clip02", load_preset("english_shadowing"), youtube_id="AGYPb0eeIs8"
    )
    data = json.loads((embedded / "lesson.json").read_text(encoding="utf-8"))
    assert data["youtube_id"] == "AGYPb0eeIs8" and data["source_start"] == round(clip.start, 3)
    assert (embedded / "video.mp4").is_file() and (embedded / "poster.jpg").is_file()
    assert abs(duration_seconds(embedded / "listen.mp3") - data["duration"]) < 0.3
