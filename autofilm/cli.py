from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from autofilm.core.config import ROOT_DIR, get_settings
from autofilm.core.project import ProjectStore
from autofilm.media.ffmpeg_ops import find_binary
from autofilm.pipelines.demo import run_demo
from autofilm.providers.asr import ASRClient
from autofilm.providers.llm import LLMClient
from autofilm.providers.tts import TTSClient


app = typer.Typer(help="AutoFilm factory CLI", no_args_is_help=True)
console = Console()


def _check(name: str, ok: bool, detail: str) -> tuple[str, str, str]:
    return name, "OK" if ok else "MISSING", detail


@app.command()
def doctor() -> None:
    """Check local tools, fonts, API keys, and provider fallbacks."""
    settings = get_settings()
    rows: list[tuple[str, str, str]] = []

    rows.append(_check("python", True, sys.version.split()[0]))
    rows.append(_check("venv", (ROOT_DIR / ".venv" / "Scripts" / "python.exe").exists(), str(ROOT_DIR / ".venv")))

    for binary in ("ffmpeg", "ffprobe"):
        try:
            path = find_binary(binary)
            rows.append(_check(binary, True, path))
        except Exception as exc:  # noqa: BLE001
            rows.append(_check(binary, False, str(exc)))

    for label, path in settings.media.fonts.items():
        rows.append(_check(f"font:{label}", Path(path).exists(), path))

    packages = ["httpx", "pydantic", "yaml", "dotenv", "typer", "rich", "edge_tts", "faster_whisper", "yt_dlp"]
    for package in packages:
        rows.append(_check(f"pkg:{package}", importlib.util.find_spec(package) is not None, package))

    key_names = [
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "OPENROUTER_API_KEY",
        "DATABASE_URL",
        "PEXELS_API_KEY",
        "PIXABAY_API_KEY",
    ]
    for key in key_names:
        present = settings.has_env(key)
        optional = key not in {"DATABASE_URL"}
        status_ok = present or optional
        detail = "set" if present else ("optional / empty" if optional else "required")
        rows.append((f"env:{key}", "OK" if present else ("SKIP" if optional else "MISSING"), detail if status_ok else detail))

    llm = LLMClient(settings)
    asr = ASRClient(settings)
    rows.append(_check("llm:fallback", True, ", ".join(llm.available()) or "no cloud key yet; local JSON edit later"))
    rows.append(_check("asr:fallback", bool(asr.available()), ", ".join(asr.available()) or "none"))
    rows.append(_check("tts", True, TTSClient(settings).default_voice("en")))
    rows.append(_check("app_url", settings.has_env("APP_URL"), settings.env("APP_URL") or "unset"))

    table = Table(title="AutoFilm doctor")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Detail")
    failed = False
    for name, status, detail in rows:
        table.add_row(name, status, detail)
        if status == "MISSING":
            failed = True
    console.print(table)
    if failed:
        raise typer.Exit(code=1)


@app.command()
def jobs() -> None:
    """List workspace jobs and their latest status."""
    table = Table(title="AutoFilm jobs")
    table.add_column("Job")
    table.add_column("Pipeline")
    table.add_column("Status")
    table.add_column("Updated")
    for job in ProjectStore().list_jobs():
        table.add_row(job.job_id, job.pipeline, job.status.value, job.updated_at)
    console.print(table)


@app.command()
def demo(
    job_id: str | None = typer.Option(None, help="Resume an existing demo job"),
    resume: bool = typer.Option(True, help="Skip steps already marked done"),
    from_step: str | None = typer.Option(None, help="Re-run from this step: make_source, cut, reframe"),
) -> None:
    """Run the Milestone 1 core smoke pipeline (FFmpeg + checkpoints)."""
    state = run_demo(job_id=job_id, resume=resume, from_step=from_step)
    console.print(f"[green]Demo job {state.job_id} -> {state.status.value}[/green]")
    for step in state.steps:
        console.print(f"  - {step.name}: {step.status.value} {step.artifact or ''}")


@app.command("tts-smoke")
def tts_smoke(
    text: str = typer.Option("Hello from AutoFilm.", help="Text to synthesize"),
    language: str = typer.Option("en", help="en or vi"),
) -> None:
    """Generate a short Edge-TTS sample into workspace/."""
    settings = get_settings()
    output = settings.workspace_dir / "_smoke" / f"tts-{language}.mp3"
    words = TTSClient(settings).synthesize(text, output, language=language)
    console.print(f"Wrote {output} ({len(words)} word timings)")
