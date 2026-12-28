from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import app
from autofilm.core.films import FilmStore
from autofilm.core.models import EnglishLessonPlan, TranscriptSegment
from autofilm.core.packs import export_pack, parse_episodes
from autofilm.core.project import ProjectStore
from autofilm.media.ffmpeg_ops import make_test_video, probe
from autofilm.pipelines.english_shadowing import composer
from autofilm.pipelines.english_shadowing.curation import curate_heuristic


def _film(tmp_path: Path) -> ProjectStore:
    source = make_test_video(tmp_path / "src.mp4", seconds=3.0, width=1280, height=720)
    window = [TranscriptSegment(id=1, start=0.2, end=1.2, text="Hello there my friend."),
              TranscriptSegment(id=2, start=1.5, end=2.6, text="This is a wonderful day.")]
    clip = curate_heuristic([window], 1, padding=0.1, total=3.0, vocab_max=1, translate=lambda s: "chào", ipa=lambda w: None)[0]
    plan = EnglishLessonPlan(source_title="src", clips=[clip])
    store = ProjectStore(tmp_path / "ws")
    films = FilmStore(store)
    films.create("My Film", film_id="my-film")
    for n in (1, 2):
        state = films.add_episode("my-film", "english_shadowing", {"source": f"https://example.com/{n}", "title": f"Ep {n}"})
        composer.export_lesson(source, plan, clip, store.parts_dir(state.job_id) / "part01", f"{state.job_id}-part01", {},
                               youtube_id="AGYPb0eeIs8", placement={"part": 1})
    return store


def test_parse_episodes() -> None:
    assert parse_episodes("1-3, 7") == {1, 2, 3, 7}
    assert parse_episodes(None) is None
    with pytest.raises(ValueError):
        parse_episodes("5-2")


def test_export_pack(tmp_path: Path) -> None:
    store = _film(tmp_path)
    path = export_pack(store, "my-film", episodes={2}, quality="480")
    assert path.name == "my-film-e02.zip"
    with zipfile.ZipFile(path) as zf:
        assert all(i.compress_type == zipfile.ZIP_STORED for i in zf.infolist())
        manifest = json.loads(zf.read("manifest.json"))
        lesson = manifest["lessons"][0]
        assert manifest["format"] == "autofilm-pack" and len(manifest["lessons"]) == 1
        assert lesson["episode"] == 2 and lesson["youtube_id"] is None and lesson["local_video"]
        video = tmp_path / "v.mp4"
        video.write_bytes(zf.read(f"media/{lesson['id']}/video.mp4"))
        assert not zf.read(f"media/{lesson['id']}/listen.mp3").startswith(b"ID3")
    assert max(s.get("width") or 0 for s in probe(video)["streams"]) <= 854

    audio = export_pack(store, "my-film", audio_only=True)
    with zipfile.ZipFile(audio) as zf:
        lessons = json.loads(zf.read("manifest.json"))["lessons"]
        assert len(lessons) == 2 and all(l["media"] == "audio" for l in lessons)
        assert not any(n.endswith("video.mp4") for n in zf.namelist())


def test_pwa_routes_and_export_guard(tmp_path: Path, monkeypatch) -> None:
    client = TestClient(app)
    for path in ("/device", "/listen/x", "/sw.js", "/manifest.webmanifest", "/icon-180.png"):
        assert client.get(path).status_code == 200
    assert "const Device" in client.get("/").text
    assert client.get("/api/export").status_code == 404

    from autofilm.core import export_api
    store = ProjectStore(tmp_path)
    monkeypatch.setattr(export_api, "ProjectStore", lambda: store)
    local = FastAPI()
    local.include_router(export_api.router)
    c = TestClient(local)
    assert c.get("/api/export").json()["available"]
    assert c.post("/api/export", json={"film_id": "nope"}).status_code == 404
    assert c.post("/api/export", json={"film_id": "nope"}, headers={"Origin": "https://evil.example"}).status_code == 403
