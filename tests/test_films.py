from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from autofilm.core.films import FilmStore, film_slug
from autofilm.core.models import Transcript, TranscriptSegment
from autofilm.core.project import ProjectStore
from autofilm.media.ffmpeg_ops import ffmpeg, make_test_video
from autofilm.pipelines.english_shadowing import pipeline
from autofilm.pipelines.english_shadowing.curation import curate_heuristic, split_parts
from studio import lessons


def test_film_isolation(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path)
    films = FilmStore(store)
    assert film_slug("Đường phố Hà Nội") == "duong-pho-ha-noi"

    a = films.create("Let's Learn English")
    b = films.create("Another Film")
    with pytest.raises(ValueError):
        films.create("let's learn english")

    url = "https://www.youtube.com/watch?v=AGYPb0eeIs8"
    first = films.add_episode(a["id"], "english_shadowing", {"source": url})
    second = films.add_episode(a["id"], "english_shadowing", {"source": str(tmp_path / "talk.mp3")})
    other = films.add_episode(b["id"], "english_shadowing", {"source": url})
    assert first.job_id == "lets-learn-english-e01" and second.input["episode"] == 2
    assert second.input["media"] == "audio"
    assert store.job_dir(other.job_id).parent.name == b["id"]
    assert store.parts_dir(first.job_id) == store.films_dir / a["id"] / first.job_id / "parts"

    with pytest.raises(ValueError):
        films.add_episode(a["id"], "english_shadowing", {"source": "https://youtu.be/AGYPb0eeIs8"})
    with pytest.raises(ValueError):
        films.add_episode(a["id"], "english_shadowing", {"source": "https://youtu.be/aaaaaaaaaaa"}, episode=1)

    films.update(a["id"], title="VOA English")
    assert films.get(a["id"])["title"] == "VOA English"
    assert [s.job_id for s in films.episodes(a["id"])] == [first.job_id, second.job_id]
    assert len(store.list_jobs()) == 3


def test_split_parts_covers_everything() -> None:
    sentences = [TranscriptSegment(id=i, start=i * 5.0, end=i * 5.0 + 4, text="Hello there.") for i in range(30)]
    parts = split_parts(sentences, min_seconds=15, max_seconds=45)
    assert [s.id for p in parts for s in p] == list(range(30))
    assert len(parts) > 1 and all(p[-1].end - p[0].start <= 45 * 1.4 for p in parts)


def test_audio_episode_pipeline(tmp_path: Path, monkeypatch) -> None:
    video = make_test_video(tmp_path / "src.mp4", seconds=4.0, width=320, height=180)
    mp3 = tmp_path / "Bài nghe.mp3"
    ffmpeg(["-i", str(video), "-vn", "-c:a", "libmp3lame", str(mp3)])

    transcript = Transcript(duration=4.0, segments=[
        TranscriptSegment(id=1, start=0.2, end=1.6, text="Hello there my friend."),
        TranscriptSegment(id=2, start=2.0, end=3.5, text="This is a wonderful day."),
    ])
    monkeypatch.setattr(pipeline.ASRClient, "transcribe", lambda self, *a, **k: transcript)
    monkeypatch.setattr(pipeline.LLMClient, "available", lambda self: [])
    monkeypatch.setattr(pipeline, "curate_heuristic", lambda c, n, **k: curate_heuristic(c, n, translate=lambda s: "chào", ipa=lambda w: None, **k))

    workspace = tmp_path / "ws"
    store = ProjectStore(workspace)
    state = pipeline.run_english_shadowing(str(mp3), store=store, level="a1", full=True)
    assert state.job_id == "bai-nghe-e01" and state.input["media"] == "audio"
    part = store.parts_dir(state.job_id) / "part01"
    lesson = json.loads((part / "lesson.json").read_text(encoding="utf-8"))
    assert lesson["level"] == "A1" and lesson["media"] == "audio" and lesson["film_id"] == "bai-nghe"
    assert not (part / "video.mp4").exists() and (part / "listen.mp3").is_file()
    assert lessons.publish_files(lesson, with_audio=False) == ["listen.mp3", "shadow.mp3"]

    FilmStore(store).update("bai-nghe", title="Nghe buổi sáng")
    monkeypatch.setattr(lessons, "WORKSPACE", workspace)
    monkeypatch.setattr(lessons, "_query", lambda *a, **k: [])
    client = TestClient(app)
    items = client.get("/api/films/bai-nghe").json()
    assert items[0]["film_title"] == "Nghe buổi sáng" and items[0]["film_kind"] == "audio"
    assert client.get("/api/lessons/bai-nghe-e01-part01").json()["episode_id"] == "bai-nghe-e01"
    assert client.get("/film/bai-nghe").status_code == 200
    assert client.get("/api/films/missing").status_code == 404


def test_migrate_legacy(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path)
    state = store.create_job("english_shadowing", {"source": str(tmp_path / "old.mp4")}, job_id="legacy")
    old = store.job_dir("legacy")
    store.write_json("legacy", "01_source/source.json", {"path": str(old / "01_source" / "source.mp4"), "title": "Old Film"})
    store.write_json("legacy", "05_output/clip01/lesson.json", {"id": "legacy-clip01"})
    assert state.job_id == "legacy"

    assert FilmStore(store).migrate_legacy() == [("legacy", "old-film-e01")]
    new = store.job_dir("old-film-e01")
    assert not old.exists() and (new / "parts" / "clip01" / "lesson.json").is_file()
    assert store.read_json("old-film-e01", "01_source/source.json")["path"] == str(new / "01_source" / "source.mp4")
