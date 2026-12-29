import json

import pytest
from typer.testing import CliRunner

from autofilm import cli
from autofilm.core.project import ProjectStore
from studio import lessons


@pytest.fixture
def publish(tmp_path, monkeypatch):
    uploaded = []
    monkeypatch.setattr(ProjectStore, "parts_dir", lambda self, job_id: tmp_path)
    monkeypatch.setattr(ProjectStore, "load_state", lambda self, job_id: type("S", (), {"input": {}})())
    monkeypatch.setattr(lessons, "publish_episode", lambda folders, with_audio=True: uploaded.extend(folders) or ["x"])

    def run(lesson, *args, used=10_000_000, answer=""):
        folder = tmp_path / "part01"
        folder.mkdir(exist_ok=True)
        (folder / "lesson.json").write_text(json.dumps(lesson), encoding="utf-8")
        for name in ("listen.mp3", "shadow.mp3", "video.mp4"):
            (folder / name).write_bytes(b"0" * 1000)
        monkeypatch.setattr(lessons, "database_size", lambda: used)
        result = CliRunner().invoke(cli.app, ["publish", "guard-test-episode", *args], input=answer)
        return result, uploaded

    return run


def test_youtube_lesson_uploads_without_asking(publish):
    result, uploaded = publish({"id": "a", "youtube_id": "abc"})
    assert result.exit_code == 0 and len(uploaded) == 1
    assert "10 MB / 1000 MB" in result.output


def test_own_video_asks_and_stops_by_default(publish):
    result, uploaded = publish({"id": "a"}, answer="\n")
    assert result.exit_code == 0 and not uploaded


def test_own_video_uploads_after_yes(publish):
    assert publish({"id": "a"}, answer="y\n")[1]


def test_yes_option_skips_the_question(publish):
    assert publish({"id": "a"}, "--yes")[1]


def test_nearly_full_database_asks(publish):
    result, uploaded = publish({"id": "a", "youtube_id": "abc"}, used=999_999_000, answer="n\n")
    assert result.exit_code == 0 and not uploaded


def test_upload_size_counts_only_sent_files(tmp_path):
    (tmp_path / "lesson.json").write_text('{"youtube_id": "abc"}', encoding="utf-8")
    (tmp_path / "listen.mp3").write_bytes(b"0" * 10)
    (tmp_path / "video.mp4").write_bytes(b"0" * 99)
    assert lessons.upload_size([tmp_path]) == (10, 0)
    (tmp_path / "lesson.json").write_text("{}", encoding="utf-8")
    assert lessons.upload_size([tmp_path]) == (109, 99)
