from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse

from studio import lessons, texts

router = APIRouter()
PAGE = Path(__file__).with_name("player.html")
CHUNK = 2 * 1024 * 1024
RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


@router.get("/", response_class=HTMLResponse)
@router.get("/learn/{lesson_id}", response_class=HTMLResponse)
@router.get("/film/{lesson_id}", response_class=HTMLResponse)
@router.get("/device", response_class=HTMLResponse)
@router.get("/listen/{lesson_id}", response_class=HTMLResponse)
def player_page(lesson_id: str | None = None) -> HTMLResponse:
    scripts = "".join(f"<script>{PAGE.with_name(name).read_text(encoding='utf-8')}</script>" for name in ("offline.js", "guided.js"))
    html = PAGE.read_text(encoding="utf-8").replace("<!--OFFLINE-->", scripts)
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


ASSETS = {
    "sw.js": "text/javascript; charset=utf-8",
    "manifest.webmanifest": "application/manifest+json",
    "icon-180.png": "image/png",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
}


def _asset(name: str):
    def serve() -> FileResponse:
        return FileResponse(PAGE.with_name(name), media_type=ASSETS[name], headers={"Cache-Control": "no-cache"})
    return serve


for _name in ASSETS:
    router.add_api_route(f"/{_name}", _asset(_name), methods=["GET", "HEAD"], include_in_schema=False)


@router.get("/api/films/{film_id}")
def get_film(film_id: str) -> list[dict]:
    items = lessons.film_lessons(film_id)
    if not items:
        raise HTTPException(404, "Film not found")
    return items


@router.get("/api/lessons")
def list_lessons(source: str = "all") -> list[dict]:
    return lessons.list_lessons(source)


@router.get("/api/lessons/{lesson_id}")
def get_lesson(lesson_id: str) -> dict:
    lesson = lessons.get_lesson(lesson_id)
    if lesson is None:
        raise HTTPException(404, "Lesson not found")
    return lesson


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    if not header:
        return None
    match = RANGE.match(header.strip())
    if not match or not (match.group(1) or match.group(2)):
        return None
    first, last = match.groups()
    if first:
        start = int(first)
        end = int(last) if last else size - 1
    else:
        start = max(size - int(last), 0)
        end = size - 1
    if start >= size or end < start:
        raise HTTPException(416, "Invalid range", headers={"Content-Range": f"bytes */{size}"})
    return start, min(end, size - 1)


@router.api_route("/media/{lesson_id}/{name}", methods=["GET", "HEAD"])
def media(lesson_id: str, name: str, request: Request, download: bool = False) -> Response:
    if name not in lessons.FILES or not lessons.LESSON_ID.match(lesson_id):
        raise HTTPException(404, "File not found")
    media_type = lessons.FILES[name]
    filename = f"{lesson_id}-{name}" if download else None

    path = lessons.local_file(lesson_id, name)
    if path:
        return FileResponse(path, media_type=media_type, filename=filename)

    if name in {"script.txt", "en.vtt", "bilingual.vtt"}:
        lesson = lessons.get_lesson(lesson_id)
        if lesson is None:
            raise HTTPException(404, "Lesson not found")
        headers = {"Content-Disposition": f'attachment; filename="{filename}"'} if filename else {}
        return Response(texts.render(lesson, name), media_type=media_type, headers=headers)

    size = lessons.remote_size(lesson_id, name)
    if size is None:
        raise HTTPException(404, "File not found")
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=3600"}
    if filename:
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'

    span = parse_range(request.headers.get("range"), size)
    if span:
        start, end = span
        end = min(end, start + CHUNK - 1)
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        headers["Content-Length"] = str(end - start + 1)
        body = b"" if request.method == "HEAD" else lessons.remote_chunk(lesson_id, name, start, end - start + 1)
        return Response(body, status_code=206, media_type=media_type, headers=headers)

    headers["Content-Length"] = str(size)
    if request.method == "HEAD":
        return Response(b"", media_type=media_type, headers=headers)

    def stream():
        offset = 0
        while offset < size:
            chunk = lessons.remote_chunk(lesson_id, name, offset, min(CHUNK, size - offset))
            if not chunk:
                break
            offset += len(chunk)
            yield chunk

    return StreamingResponse(stream(), media_type=media_type, headers=headers)
