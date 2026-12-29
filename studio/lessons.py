from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from studio import db

ROOT_DIR = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT_DIR / "workspace"

FILES = {
    "video.mp4": "video/mp4",
    "listen.mp3": "audio/mpeg",
    "shadow.mp3": "audio/mpeg",
    "poster.jpg": "image/jpeg",
    "en.vtt": "text/vtt; charset=utf-8",
    "bilingual.vtt": "text/vtt; charset=utf-8",
    "script.txt": "text/plain; charset=utf-8",
}
FREE_STORAGE = 1_000_000_000  # Neon Free plan, per project
LESSON_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")

SCHEMA = """
create table if not exists lessons (
    id text primary key,
    data jsonb not null,
    published_at timestamptz not null default now()
);
create table if not exists lesson_files (
    lesson_id text not null references lessons(id) on delete cascade,
    name text not null,
    content bytea not null,
    primary key (lesson_id, name)
);
create table if not exists films (
    id text primary key,
    data jsonb not null,
    published_at timestamptz not null default now()
);
create table if not exists episodes (
    id text primary key,
    film_id text not null references films(id) on delete cascade,
    data jsonb not null
);
alter table lessons add column if not exists film_id text references films(id) on delete cascade;
alter table lessons add column if not exists episode_id text references episodes(id) on delete cascade;
create index if not exists lessons_film_idx on lessons (film_id);
create index if not exists lessons_episode_idx on lessons (episode_id);
"""

REMOTE_LESSONS = (
    "select l.id, l.data, f.data, e.data from lessons l "
    "left join films f on f.id = l.film_id left join episodes e on e.id = l.episode_id"
)


def _local_dirs() -> dict[str, Path]:
    found: dict[str, Path] = {}
    if not WORKSPACE.is_dir():
        return found
    paths = [*WORKSPACE.glob("films/*/*/parts/*/lesson.json"), *WORKSPACE.glob("*/05_output/*/lesson.json")]
    for path in paths:
        lesson_id = f"{path.parents[2].name}-{path.parent.name}"
        if LESSON_ID.match(lesson_id):
            found[lesson_id] = path.parent
    return found


_offline_until = 0.0


def _connect(timeout: int = 8):
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        return None
    return db.connect(url, timeout)


def _query(sql: str, params: tuple = ()) -> list[tuple]:
    global _offline_until
    local = WORKSPACE.is_dir() and not os.getenv("VERCEL")
    if local and time.monotonic() < _offline_until:
        return []
    try:
        conn = _connect(6 if local else 8)
    except Exception:  # noqa: BLE001 - local lessons still work when the database is down
        if local:
            _offline_until = time.monotonic() + 30
        return []
    if conn is None:
        return []
    try:
        with conn:
            return conn.execute(sql, params).fetchall()
    except Exception as exc:
        if db.is_missing_schema(exc):
            return []
        if not local or not db.is_offline(exc):
            raise
        _offline_until = time.monotonic() + 30
        return []


def summary(lesson: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "id", "title", "level", "description", "duration", "source_title", "youtube_id", "local_video", "media",
        "film_id", "film_title", "film_kind", "film_description", "episode_id", "episode", "episode_title", "part", "guided",
    )
    return {key: lesson.get(key) for key in keys}


def _place(lesson: dict[str, Any], film: dict[str, Any] | None = None, episode: dict[str, Any] | None = None) -> dict[str, Any]:
    lesson = dict(lesson)
    media = lesson.get("media") or "video"
    film_id = (film or {}).get("id") or lesson.get("film_id") or lesson["id"]
    lesson.update(
        media=media,
        film_id=film_id,
        film_title=(film or {}).get("title") or lesson.get("film_title") or lesson.get("source_title") or lesson.get("title"),
        film_kind=(film or {}).get("kind") or lesson.get("film_kind") or media,
        film_description=(film or {}).get("description", lesson.get("film_description") or ""),
        episode_id=(episode or {}).get("id") or lesson.get("episode_id") or film_id,
        episode=(episode or {}).get("number") or lesson.get("episode") or 1,
        episode_title=(episode or {}).get("title") or lesson.get("episode_title") or lesson.get("source_title") or lesson.get("title"),
        part=lesson.get("part") or 1,
    )
    return lesson


def _read_json(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _local_context(folder: Path, lesson: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    episode_dir = folder.parents[1]
    film = _read_json(episode_dir.parent / "film.json") if folder.parent.name == "parts" else None
    state = _read_json(episode_dir / "project.json") or {}
    meta = state.get("input") or {}
    media = lesson.get("media") or meta.get("media") or "video"
    if film is None:
        film = {"id": episode_dir.name, "title": lesson.get("source_title") or lesson.get("title"), "kind": media, "description": ""}
    episode = {
        "id": episode_dir.name,
        "film_id": film["id"],
        "number": int(meta.get("episode") or lesson.get("episode") or 1),
        "title": meta.get("title") or lesson.get("episode_title") or lesson.get("source_title") or lesson.get("title"),
        "media": media,
    }
    return film, episode


def _read_local(folder: Path) -> dict[str, Any]:
    lesson = _read_json(folder / "lesson.json") or {}
    film, episode = _local_context(folder, lesson)
    lesson = _place(lesson, film, episode)
    lesson["local_video"] = (folder / "video.mp4").is_file()
    return lesson


def _remote_lessons(where: str = "", params: tuple = ()) -> list[dict[str, Any]]:
    rows = _query(f"{REMOTE_LESSONS} {where} order by l.published_at desc", params)
    return [_place(data, film, episode) for _, data, film, episode in rows]


def list_lessons(source: str = "all") -> list[dict[str, Any]]:
    lessons: dict[str, dict[str, Any]] = {}
    if source != "remote":
        for lesson_id, folder in _local_dirs().items():
            lessons[lesson_id] = _read_local(folder)
    if source != "local":
        local_films = {item["film_id"] for item in lessons.values()}
        for item in _remote_lessons():
            if item["film_id"] not in local_films:
                lessons.setdefault(item["id"], item)
    return [summary(item) for item in lessons.values()]


def film_lessons(film_id: str) -> list[dict[str, Any]]:
    if not LESSON_ID.match(film_id):
        return []
    local = [_read_local(folder) for folder in _local_dirs().values() if film_id in (folder.parents[1].name, folder.parents[2].name)]
    items = [item for item in local if item["film_id"] == film_id]
    if not items:
        items = [item for item in _remote_lessons("where l.film_id = %s or l.id = %s", (film_id, film_id)) if item["film_id"] == film_id]
    items.sort(key=lambda item: (item["episode"], item["part"]))
    return [summary(item) for item in items]


def get_lesson(lesson_id: str) -> dict[str, Any] | None:
    if not LESSON_ID.match(lesson_id):
        return None
    folder = _local_dirs().get(lesson_id)
    if folder:
        return _read_local(folder)
    rows = _remote_lessons("where l.id = %s", (lesson_id,))
    return rows[0] if rows else None


def local_file(lesson_id: str, name: str) -> Path | None:
    folder = _local_dirs().get(lesson_id)
    if folder and (folder / name).is_file():
        return folder / name
    return None


def remote_size(lesson_id: str, name: str) -> int | None:
    rows = _query("select octet_length(content) from lesson_files where lesson_id = %s and name = %s", (lesson_id, name))
    return int(rows[0][0]) if rows else None


def remote_chunk(lesson_id: str, name: str, start: int, length: int) -> bytes:
    rows = _query(
        "select substring(content from %s for %s) from lesson_files where lesson_id = %s and name = %s",
        (start + 1, length, lesson_id, name),
    )
    return bytes(rows[0][0]) if rows else b""


def publish_files(lesson: dict[str, Any], *, with_audio: bool = True) -> list[str]:
    """Files stored in the database. Text files are regenerated from the lesson data."""
    if lesson.get("media") == "audio":
        return ["listen.mp3", "shadow.mp3"]
    names = ["listen.mp3", "shadow.mp3"] if with_audio else []
    if not lesson.get("youtube_id"):
        names += ["video.mp4", "poster.jpg"]
    return names


def upload_size(folders: list[Path], *, with_audio: bool = True) -> tuple[int, int]:
    """Bytes that publishing these lessons would send: (everything, video files only)."""
    total = video = 0
    for folder in folders:
        for name in publish_files(_read_json(folder / "lesson.json") or {}, with_audio=with_audio):
            path = folder / name
            if path.is_file():
                size = path.stat().st_size
                total += size
                video += size if name == "video.mp4" else 0
    return total, video


def database_size() -> int:
    conn = _connect()
    if conn is None:
        raise RuntimeError("DATABASE_URL is not set")
    with conn:
        return int(conn.execute("select pg_database_size(current_database())").fetchone()[0])


def _jsonb(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False)


def _film_record(film: dict[str, Any]) -> dict[str, Any]:
    return {key: film.get(key) or "" for key in ("id", "title", "kind", "description")}


def publish_episode(folders: list[Path], *, with_audio: bool = True) -> list[str]:
    """Replace one episode online without touching any other episode or film."""
    if not folders:
        return []
    first = _read_json(folders[0] / "lesson.json") or {}
    film, episode = _local_context(folders[0], first)
    film = _film_record(film)
    conn = _connect()
    if conn is None:
        raise RuntimeError("DATABASE_URL is not set")
    published: list[str] = []
    with conn:
        conn.execute(SCHEMA)
        conn.execute(
            "insert into films (id, data) values (%s, %s) on conflict (id) do update set data = excluded.data, published_at = now()",
            (film["id"], _jsonb(film)),
        )
        owner = conn.execute("select film_id from episodes where id = %s", (episode["id"],)).fetchone()
        if owner and owner[0] != film["id"]:
            raise ValueError(f"Episode {episode['id']} already belongs to film {owner[0]}")
        conn.execute(
            "insert into episodes (id, film_id, data) values (%s, %s, %s) on conflict (id) do update set data = excluded.data",
            (episode["id"], film["id"], _jsonb(episode)),
        )
        conn.execute("delete from lessons where episode_id = %s", (episode["id"],))
        for folder in folders:
            lesson = _place(_read_json(folder / "lesson.json") or {}, film, episode)
            lesson_id = lesson["id"]
            if not LESSON_ID.match(lesson_id):
                raise ValueError(f"Invalid lesson id: {lesson_id}")
            lesson.pop("local_video", None)
            lesson["has_audio"] = with_audio or lesson["media"] == "audio"
            conn.execute(
                "insert into lessons (id, data, film_id, episode_id) values (%s, %s, %s, %s)",
                (lesson_id, _jsonb(lesson), film["id"], episode["id"]),
            )
            for name in publish_files(lesson, with_audio=with_audio):
                path = folder / name
                if path.is_file():
                    conn.execute(
                        "insert into lesson_files (lesson_id, name, content) values (%s, %s, %s)",
                        (lesson_id, name, path.read_bytes()),
                    )
            published.append(lesson_id)
    return published


def sync_film(film: dict[str, Any]) -> bool:
    """Push renamed film details online if that film is already published."""
    conn = _connect()
    if conn is None:
        return False
    with conn:
        conn.execute(SCHEMA)
        return conn.execute("update films set data = %s where id = %s", (_jsonb(_film_record(film)), film["id"])).rowcount > 0


def unpublish(target: str) -> str | None:
    """Remove a whole film, one episode or one lesson. Returns what was removed."""
    conn = _connect()
    if conn is None:
        raise RuntimeError("DATABASE_URL is not set")
    with conn:
        conn.execute(SCHEMA)
        if conn.execute("delete from films where id = %s", (target,)).rowcount:
            return "film"
        row = conn.execute("delete from episodes where id = %s returning film_id", (target,)).fetchone()
        kind = "episode"
        if not row:
            row = conn.execute("delete from lessons where id = %s returning film_id", (target,)).fetchone()
            kind = "lesson"
        if not row:
            return None
        if row[0]:
            conn.execute(
                "delete from episodes e where e.film_id = %s and not exists (select 1 from lessons l where l.episode_id = e.id)",
                (row[0],),
            )
            conn.execute(
                "delete from films f where f.id = %s and not exists (select 1 from episodes e where e.film_id = f.id)",
                (row[0],),
            )
        return kind
