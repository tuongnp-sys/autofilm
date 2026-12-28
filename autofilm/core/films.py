"""Film catalogue on disk: workspace/films/<film_id>/<episode_id>/parts/<part_id>."""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any

from autofilm.core.models import JobState, utc_now
from autofilm.core.project import ProjectStore

KINDS = ("film", "video", "audio")
AUDIO_SUFFIXES = {".mp3", ".m4a", ".wav", ".aac", ".ogg", ".opus", ".flac", ".wma"}
FILM_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


def film_slug(title: str) -> str:
    text = unicodedata.normalize("NFKD", title.replace("đ", "d").replace("Đ", "D"))
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text.replace("'", "")).strip("-")
    return text[:40].strip("-") or "film"


def source_key(source: str) -> str:
    from autofilm.providers.downloader import youtube_id

    if source.startswith(("http://", "https://")):
        embed = youtube_id(source)
        return f"youtube:{embed}" if embed else source.strip().rstrip("/")
    return str(Path(source).expanduser().resolve()).lower()


def guess_kind(source: str) -> str:
    if not source.startswith(("http://", "https://")) and Path(source).suffix.lower() in AUDIO_SUFFIXES:
        return "audio"
    return "video"


class FilmStore:
    def __init__(self, store: ProjectStore) -> None:
        self.store = store
        self.root = store.films_dir

    def film_dir(self, film_id: str) -> Path:
        if not FILM_ID.match(film_id):
            raise ValueError(f"Invalid film id: {film_id}")
        return self.root / film_id

    def exists(self, film_id: str) -> bool:
        return bool(FILM_ID.match(film_id)) and (self.root / film_id / "film.json").is_file()

    def get(self, film_id: str) -> dict[str, Any]:
        if not self.exists(film_id):
            raise FileNotFoundError(f"Film not found: {film_id}. Create it with: film new \"<title>\"")
        return json.loads((self.root / film_id / "film.json").read_text(encoding="utf-8"))

    def save(self, film: dict[str, Any]) -> dict[str, Any]:
        folder = self.film_dir(film["id"])
        folder.mkdir(parents=True, exist_ok=True)
        film["updated_at"] = utc_now()
        (folder / "film.json").write_text(json.dumps(film, ensure_ascii=False, indent=2), encoding="utf-8")
        return film

    def list(self) -> list[dict[str, Any]]:
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.root.glob("*/film.json"))]

    def _taken(self, film_id: str) -> bool:
        return (self.root / film_id).exists() or self.store.job_dir(film_id).exists()

    def create(
        self,
        title: str,
        *,
        kind: str = "film",
        description: str = "",
        film_id: str | None = None,
        auto: bool = False,
    ) -> dict[str, Any]:
        title = title.strip()
        if not title:
            raise ValueError("Film title is empty")
        if kind not in KINDS:
            raise ValueError(f"Film kind must be one of: {', '.join(KINDS)}")
        base = film_id or film_slug(title)
        self.film_dir(base)
        resolved = base
        if auto:
            n = 2
            while self._taken(resolved):
                resolved = f"{base}-{n}"
                n += 1
        else:
            taken = next((f for f in self.list() if f["id"] == base or f["title"].casefold() == title.casefold()), None)
            if taken:
                raise ValueError(f"Film already exists: {taken['id']} ({taken['title']})")
            if self._taken(base):
                raise ValueError(f"Film id is already taken: {base}")
        return self.save(
            {"id": resolved, "title": title, "kind": kind, "description": description.strip(), "auto": auto, "created_at": utc_now()}
        )

    def update(self, film_id: str, *, title: str | None = None, kind: str | None = None, description: str | None = None) -> dict[str, Any]:
        film = self.get(film_id)
        if title is not None:
            title = title.strip()
            if not title:
                raise ValueError("Film title is empty")
            if any(f["id"] != film_id and f["title"].casefold() == title.casefold() for f in self.list()):
                raise ValueError(f"Another film is already named {title}")
            film["title"] = title
        if kind is not None:
            if kind not in KINDS:
                raise ValueError(f"Film kind must be one of: {', '.join(KINDS)}")
            film["kind"] = kind
        if description is not None:
            film["description"] = description.strip()
        return self.save(film)

    def episodes(self, film_id: str) -> list[JobState]:
        folder = self.film_dir(film_id)
        states = [JobState.model_validate_json(p.read_text(encoding="utf-8")) for p in folder.glob("*/project.json")]
        return sorted(states, key=lambda s: int(s.input.get("episode") or 0))

    def add_episode(self, film_id: str, pipeline: str, payload: dict[str, Any], episode: int | None = None) -> JobState:
        film = self.get(film_id)
        existing = self.episodes(film_id)
        key = source_key(payload["source"])
        for state in existing:
            if source_key(state.input.get("source", "")) == key:
                raise ValueError(f"This source is already in film {film_id} as {state.job_id}")
        used = {int(s.input.get("episode") or 0) for s in existing}
        number = episode if episode is not None else max(used, default=0) + 1
        if not 1 <= number <= 999:
            raise ValueError("Episode number must be between 1 and 999")
        if number in used:
            raise ValueError(f"Episode {number} already exists in film {film_id}")
        episode_id = f"{film_id}-e{number:02d}"
        if self._taken(episode_id):
            raise ValueError(f"Episode id is already taken: {episode_id}")
        if existing and film.get("auto") and film["kind"] != "film":
            film["kind"] = "film"
            self.save(film)
        data = {**payload, "film_id": film_id, "episode": number, "media": guess_kind(payload["source"])}
        return self.store.create_job(pipeline, data, job_id=episode_id, parent=self.film_dir(film_id))

    def migrate_legacy(self, pipeline: str = "english_shadowing") -> list[tuple[str, str]]:
        """Move flat workspace jobs into their own films."""
        moved: list[tuple[str, str]] = []
        for path in sorted(self.store.root.glob("*/project.json")):
            state = JobState.model_validate_json(path.read_text(encoding="utf-8"))
            if state.pipeline != pipeline:
                continue
            old = path.parent
            source_file = old / "01_source" / "source.json"
            source = json.loads(source_file.read_text(encoding="utf-8")) if source_file.is_file() else {}
            src = state.input.get("source", "")
            title = source.get("title") or Path(src).stem or state.job_id
            film = self.create(title, kind=guess_kind(src), auto=True)
            episode_id = f"{film['id']}-e01"
            new = self.film_dir(film["id"]) / episode_id
            shutil.move(str(old), str(new))
            if (new / "05_output").is_dir():
                (new / "05_output").rename(new / "parts")
            assets = new / "04_assets"
            if assets.is_dir() and not any(assets.iterdir()):
                assets.rmdir()

            def relocate(value: str | None) -> str | None:
                if not value:
                    return value
                text = value.replace(str(old), str(new))
                return text.replace(str(new / "05_output"), str(new / "parts"))

            if source:
                source["path"] = relocate(source.get("path"))
                (new / "01_source" / "source.json").write_text(json.dumps(source, ensure_ascii=False, indent=2), encoding="utf-8")
            state.job_id = episode_id
            state.input.update({"film_id": film["id"], "episode": 1, "media": guess_kind(src)})
            for step in state.steps:
                step.artifact = relocate(step.artifact)
            self.store.save_state(state)
            moved.append((old.name, episode_id))
        return moved
