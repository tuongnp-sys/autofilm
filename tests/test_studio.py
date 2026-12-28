from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app import app
from studio import lessons
from studio.routes import parse_range


def test_local_lessons_and_media(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(lessons, "WORKSPACE", tmp_path)
    monkeypatch.setattr(lessons, "_query", lambda *a, **k: [])
    folder = tmp_path / "job1" / "05_output" / "clip01"
    folder.mkdir(parents=True)
    (folder / "lesson.json").write_text(json.dumps({"id": "job1-clip01", "title": "Bài 1", "lines": []}), encoding="utf-8")
    (folder / "listen.mp3").write_bytes(b"0123456789")

    client = TestClient(app)
    assert client.get("/").status_code == 200
    assert client.get("/learn/job1-clip01").status_code == 200
    assert client.get("/api/lessons").json()[0]["id"] == "job1-clip01"
    assert client.get("/api/lessons/job1-clip01").json()["title"] == "Bài 1"
    assert client.get("/api/lessons/missing").status_code == 404

    partial = client.get("/media/job1-clip01/listen.mp3", headers={"Range": "bytes=2-4"})
    assert partial.status_code == 206 and partial.content == b"234"
    download = client.get("/media/job1-clip01/listen.mp3?download=1")
    assert "attachment" in download.headers["content-disposition"]
    assert client.get("/media/job1-clip01/lesson.json").status_code == 404


def test_remote_range(tmp_path: Path, monkeypatch) -> None:
    data = b"abcdefghij"
    monkeypatch.setattr(lessons, "WORKSPACE", tmp_path)
    monkeypatch.setattr(lessons, "remote_size", lambda *a: len(data))
    monkeypatch.setattr(lessons, "remote_chunk", lambda i, n, s, l: data[s : s + l])
    client = TestClient(app)
    res = client.get("/media/x/video.mp4", headers={"Range": "bytes=5-"})
    assert res.status_code == 206 and res.content == b"fghij"
    assert res.headers["content-range"] == "bytes 5-9/10"
    assert client.get("/media/x/video.mp4").content == data
    assert parse_range("bytes=-3", 10) == (7, 9)


def test_embedded_lesson_storage(tmp_path: Path, monkeypatch) -> None:
    lesson = {"id": "yt", "title": "Bài", "youtube_id": "AGYPb0eeIs8", "lines": [{"id": 1, "start": 0, "end": 1, "en": "Hi", "vi": "Chào"}]}
    assert lessons.publish_files(lesson) == ["listen.mp3", "shadow.mp3"]
    assert lessons.publish_files(lesson, with_audio=False) == []
    assert "video.mp4" in lessons.publish_files({"id": "local"})
    assert lessons.summary(lesson)["youtube_id"] == "AGYPb0eeIs8"

    folder = tmp_path / "local" / "job2" / "05_output" / "clip01"
    folder.mkdir(parents=True)
    (folder / "lesson.json").write_text(json.dumps({**lesson, "id": "job2-clip01"}), encoding="utf-8")
    monkeypatch.setattr(lessons, "WORKSPACE", tmp_path / "local")
    monkeypatch.setattr(lessons, "_query", lambda *a, **k: [])
    assert lessons.get_lesson("job2-clip01")["local_video"] is False
    (folder / "video.mp4").write_bytes(b"mp4")
    assert lessons.get_lesson("job2-clip01")["local_video"] is True
    assert lessons.list_lessons()[0]["local_video"] is True

    monkeypatch.setattr(lessons, "WORKSPACE", tmp_path)
    monkeypatch.setattr(lessons, "get_lesson", lambda i: lesson)
    res = TestClient(app).get("/media/yt/script.txt?download=1")
    assert res.status_code == 200 and "Chào" in res.text
    assert "attachment" in res.headers["content-disposition"]
