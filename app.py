"""AutoFilm Vercel/FastAPI entrypoint.

Vercel loads the top-level `app` object from this file.
Keep this module lightweight: video rendering stays on the local factory machine.
"""

from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI

from studio.routes import router

load_dotenv()

app = FastAPI(title="AutoFilm", version="0.1.0")


def _env_set(name: str) -> bool:
    return bool(os.getenv(name, "").strip())


def _database_status() -> dict[str, Any]:
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        return {"configured": False, "connected": False, "detail": "DATABASE_URL is empty"}

    try:
        import psycopg

        with psycopg.connect(url, connect_timeout=8) as conn:
            with conn.cursor() as cur:
                cur.execute("select current_database(), current_user")
                database, user = cur.fetchone()
        return {
            "configured": True,
            "connected": True,
            "database": database,
            "user": user,
        }
    except Exception as exc:  # noqa: BLE001 - health endpoint should never crash deploy checks
        return {
            "configured": True,
            "connected": False,
            "detail": type(exc).__name__,
        }


@app.get("/api/health")
def health() -> dict[str, Any]:
    db = _database_status()
    return {
        "ok": True,
        "app": os.getenv("APP_NAME", "autofilm"),
        "env": os.getenv("VERCEL_ENV") or os.getenv("APP_ENV", "development"),
        "github_repo": os.getenv("GITHUB_REPO_URL", "https://github.com/tuongnp-sys/autofilm"),
        "database": db,
        "providers": {
            "gemini": _env_set("GEMINI_API_KEY"),
            "groq": _env_set("GROQ_API_KEY"),
            "openrouter": _env_set("OPENROUTER_API_KEY"),
            "pexels": _env_set("PEXELS_API_KEY"),
            "pixabay": _env_set("PIXABAY_API_KEY"),
        },
    }

app.include_router(router)
