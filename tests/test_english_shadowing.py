from __future__ import annotations

from pathlib import Path

from autofilm.core.config import load_preset
from autofilm.core.models import Transcript, TranscriptSegment, WordTiming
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


def test_compose_horizontal(tmp_path: Path, monkeypatch) -> None:
    source = make_test_video(tmp_path / "src.mp4", seconds=4.0, width=640, height=360)
    window = [
        TranscriptSegment(id=1, start=0.2, end=1.4, text="Hello there my friend."),
        TranscriptSegment(id=2, start=1.8, end=3.0, text="This is a wonderful day."),
    ]
    clip = curate_heuristic(
        [window], 1, padding=0.1, total=4.0, vocab_max=1, translate=lambda s: "xin chào", ipa=lambda w: "/x/"
    )[0]

    class SilentTTS:
        def synthesize(self, text, output_path, **kwargs):
            from autofilm.providers.base import ProviderError

            raise ProviderError("offline")

    monkeypatch.setattr(composer, "TTSClient", SilentTTS)
    preset = load_preset("english_shadowing")
    size = (640, 360)
    assets = composer.build_assets(clip, tmp_path / "assets", size, preset)
    out = composer.compose_clip(source, clip, assets, tmp_path / "out.mp4", size, preset)
    video = next(s for s in probe(out)["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == size
    assert duration_seconds(out) > 10
    mixed = mix_bgm(out, source, tmp_path / "mixed.mp4")
    assert abs(duration_seconds(mixed) - duration_seconds(out)) < 0.5
