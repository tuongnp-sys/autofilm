"""AutoFilm Vercel/FastAPI entrypoint.

Vercel loads the top-level `app` object from this file.
Keep this module lightweight: video rendering stays on the local factory machine.
"""

from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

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


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    health_data = health()
    db = health_data["database"]
    db_label = "connected" if db.get("connected") else "not connected"
    return f"""<!doctype html>
<html lang="vi">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>AutoFilm Studio</title>
    <style>
      body {{
        margin: 0;
        font-family: Segoe UI, Arial, sans-serif;
        background: #0f1419;
        color: #e8eef5;
      }}
      main {{
        max-width: 760px;
        margin: 0 auto;
        padding: 48px 24px;
      }}
      h1 {{ margin-bottom: 8px; }}
      p {{ line-height: 1.6; color: #c5d0dc; }}
      .card {{
        background: #18222d;
        border: 1px solid #2b3b4c;
        border-radius: 12px;
        padding: 16px 18px;
        margin-top: 16px;
      }}
      code {{ color: #9ad1ff; }}
      a {{ color: #9ad1ff; }}
    </style>
  </head>
  <body>
    <main>
      <h1>AutoFilm Studio</h1>
      <p>Xưởng làm phim tự động đã có điểm vào Python trên Vercel. Trang này dùng để kiểm tra deploy và kết nối Neon.</p>
      <div class="card">
        <div>Trạng thái app: <code>ok</code></div>
        <div>Môi trường: <code>{health_data["env"]}</code></div>
        <div>Neon Postgres: <code>{db_label}</code></div>
        <div>Health JSON: <a href="/api/health">/api/health</a></div>
      </div>
    </main>
  </body>
</html>
"""
