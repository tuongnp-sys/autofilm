"""Local-only endpoints that build phone packs. Mounted by `autofilm studio`, never on Vercel."""

from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from autofilm.core.films import FilmStore
from autofilm.core.packs import QUALITIES, export_pack
from autofilm.core.project import ProjectStore

router = APIRouter(prefix="/api/export")
_jobs: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


class ExportRequest(BaseModel):
    film_id: str
    episodes: list[int] | None = None
    audio_only: bool = False
    quality: str = "720"


def _guard(request: Request) -> None:
    host = request.client.host if request.client else ""
    origin = request.headers.get("origin")
    if host not in {"127.0.0.1", "::1", "testclient"}:
        raise HTTPException(403, "Local only")
    if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403, "Cross-origin request refused")


@router.get("")
def available(request: Request) -> dict:
    _guard(request)
    return {"available": True, "qualities": list(QUALITIES)}


@router.get("/{film_id}")
def status(film_id: str, request: Request) -> dict:
    _guard(request)
    return _jobs.get(film_id, {"state": "idle"})


@router.post("")
def start(body: ExportRequest, request: Request) -> dict:
    _guard(request)
    store = ProjectStore()
    if not FilmStore(store).exists(body.film_id):
        raise HTTPException(404, "Film not found")
    if body.quality not in QUALITIES:
        raise HTTPException(400, "Invalid quality")
    with _lock:
        if _jobs.get(body.film_id, {}).get("state") == "running":
            return _jobs[body.film_id]
        job = {"state": "running", "done": 0, "total": 0}
        _jobs[body.film_id] = job

    def progress(done: int, total: int) -> None:
        job.update(done=done, total=total)

    def work() -> None:
        try:
            path = export_pack(
                store, body.film_id, episodes=set(body.episodes) if body.episodes else None,
                audio_only=body.audio_only, quality=body.quality, on_progress=progress,
            )
            job.update(state="done", path=str(path), size=path.stat().st_size)
        except Exception as exc:  # noqa: BLE001 - report to the page
            job.update(state="error", error=str(exc)[:300])

    threading.Thread(target=work, daemon=True).start()
    return job
