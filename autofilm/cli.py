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


for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(errors="replace")  # Vietnamese text must not crash redirected output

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
    if llm.available():
        rows.append(_check("llm:fallback", True, ", ".join(llm.available())))
    else:
        rows.append(("llm:fallback", "SKIP", "no key; heuristic + MyMemory fallback"))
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


@app.command()
def search(
    query: str = typer.Argument(..., help="Topic to search on YouTube"),
    limit: int = typer.Option(5, help="Number of results"),
    any_license: bool = typer.Option(False, "--any-license", help="Do not restrict to Creative Commons"),
) -> None:
    """Find source videos (Creative Commons by default)."""
    from autofilm.providers.downloader import search_videos

    results = search_videos(query, limit=limit, creative_commons=not any_license)
    for item in results:
        duration = f"{int(item['duration'])}s" if item.get("duration") else "?"
        console.print(f"[bold]{item['title']}[/bold] ({duration}) - {item.get('uploader') or ''}", highlight=False)
        console.print(f"  {item['url']}", highlight=False, soft_wrap=True)
    if not results:
        console.print("No results.")


film_app = typer.Typer(help="Manage films in the catalogue", no_args_is_help=True)
app.add_typer(film_app, name="film")


def _fail(exc: Exception) -> None:
    console.print(f"[red]Error:[/red] {exc}", highlight=False, soft_wrap=True)
    raise typer.Exit(code=1) from exc


@film_app.command("new")
def film_new(
    title: str = typer.Argument(..., help="Film title shown to learners"),
    kind: str = typer.Option("film", help="film, video or audio"),
    description: str = typer.Option("", help="Short description"),
    film_id: str | None = typer.Option(None, "--id", help="Custom id (lowercase letters, digits, dashes)"),
) -> None:
    """Create an empty film with its own id and folder."""
    from autofilm.core.films import FilmStore

    try:
        film = FilmStore(ProjectStore()).create(title, kind=kind, description=description, film_id=film_id)
    except ValueError as exc:
        _fail(exc)
    console.print(f"[green]Created film:[/green] {film['id']}", soft_wrap=True)
    console.print(f"Add content: python -m autofilm english <source> --film {film['id']}", soft_wrap=True)


@film_app.command("list")
def film_list() -> None:
    """List films and their episodes."""
    from autofilm.core.films import FilmStore

    store = ProjectStore()
    films = FilmStore(store)
    items = films.list()
    if not items:
        console.print("No films yet.")
    for film in items:
        console.print(f"[bold]{film['title']}[/bold] ({film['kind']}) - {film['id']}", highlight=False, soft_wrap=True)
        for state in films.episodes(film["id"]):
            parts = len(list(store.parts_dir(state.job_id).glob("*/lesson.json")))
            source_file = store.job_dir(state.job_id) / "01_source" / "source.json"
            name = state.input.get("title") or (
                store.read_json(state.job_id, "01_source/source.json").get("title") if source_file.is_file() else state.input.get("source")
            )
            console.print(f"  {state.job_id}  {state.status.value}  {parts} parts  {name}", highlight=False, soft_wrap=True)


@film_app.command("edit")
def film_edit(
    film_id: str = typer.Argument(..., help="Film id"),
    title: str | None = typer.Option(None, help="New title"),
    kind: str | None = typer.Option(None, help="film, video or audio"),
    description: str | None = typer.Option(None, help="New description"),
) -> None:
    """Change a film's details while keeping its id."""
    from autofilm.core.films import FilmStore
    from studio.lessons import sync_film

    try:
        film = FilmStore(ProjectStore()).update(film_id, title=title, kind=kind, description=description)
    except (ValueError, FileNotFoundError) as exc:
        _fail(exc)
    console.print(f"[green]Updated:[/green] {film['id']} - {film['title']}", highlight=False)
    try:
        if sync_film(film):
            console.print("Online catalogue updated.")
    except Exception as exc:  # noqa: BLE001 - local edit stays valid offline
        console.print(f"[yellow]Could not update the online catalogue:[/yellow] {type(exc).__name__}")


@film_app.command("migrate")
def film_migrate() -> None:
    """Move older flat English jobs into their own films."""
    from autofilm.core.films import FilmStore
    from autofilm.pipelines.english_shadowing.pipeline import run_english_shadowing

    store = ProjectStore()
    moved = FilmStore(store).migrate_legacy()
    for old, new in moved:
        state = store.load_state(new)
        if any(step.name == "compose" and step.status.value == "done" for step in state.steps):
            run_english_shadowing(job_id=new, from_step="compose", store=store)
        console.print(f"{old} -> {new}", soft_wrap=True)
    if not moved:
        console.print("Nothing to migrate.")


@app.command()
def english(
    source: str | None = typer.Argument(None, help="Video URL, local video file or audio file (.mp3, ...)"),
    job_id: str | None = typer.Option(None, help="Resume an existing episode"),
    film: str | None = typer.Option(None, help="Film id to add this source to (default: a new standalone entry)"),
    episode: int | None = typer.Option(None, help="Episode number inside the film (default: next)"),
    title: str | None = typer.Option(None, help="Episode title shown to learners"),
    level: str | None = typer.Option(None, help="Force level: A1, A2, B1, B2 or C1"),
    clips: int | None = typer.Option(None, help="Number of selected parts to produce"),
    full: bool = typer.Option(False, "--full", help="Split the whole source into consecutive parts"),
    guided: bool = typer.Option(False, "--guided", help="Build guided scenes with speakers for the step-by-step player"),
    require_cc: bool = typer.Option(False, "--require-cc", help="Only accept Creative Commons videos"),
    max_duration: float | None = typer.Option(None, help="Reject sources longer than this many seconds"),
    pause_for_review: bool = typer.Option(False, "--pause-for-review", help="Stop after 03_plan.json is written"),
    from_step: str | None = typer.Option(None, help="Re-run from: ingest, transcribe, plan, compose"),
    scale: float = typer.Option(1.0, help="Output resolution scale, e.g. 0.5 for a quick preview"),
    publish: bool = typer.Option(False, "--publish", help="Upload the finished episode to the web studio"),
) -> None:
    """Create immersive English lessons from real speech."""
    from autofilm.pipelines.english_shadowing.pipeline import STEP_NAMES, run_english_shadowing

    def report(name: str) -> None:
        console.print(f"[cyan]({STEP_NAMES.index(name) + 1}/{len(STEP_NAMES)}) {name}...[/cyan]")

    store = ProjectStore()
    try:
        state = run_english_shadowing(
            source,
            job_id=job_id,
            clips=clips,
            require_cc=require_cc,
            max_duration=max_duration,
            scale=scale,
            pause_for_review=pause_for_review,
            from_step=from_step,
            on_step=report,
            store=store,
            film=film,
            episode=episode,
            title=title,
            level=level,
            full=full,
            guided=guided,
        )
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        _fail(exc)

    job_dir = store.job_dir(state.job_id)
    console.print(f"Film: {state.input.get('film_id')}  Episode: {state.job_id}", soft_wrap=True)
    if state.input.get("llm_error"):
        console.print(f"[yellow]LLM unavailable, used fallback curation:[/yellow] {state.input['llm_error']}", highlight=False)
    plan_path = job_dir / "03_plan.json"
    if plan_path.exists():
        plan = store.read_json(state.job_id, "03_plan.json")
        console.print(f"Curated by: {plan.get('curated_by')}")
    if state.status.value == "paused":
        console.print(f"[yellow]Paused for review.[/yellow] Edit {plan_path}", soft_wrap=True)
        console.print(f"Then run: python -m autofilm english --job-id {state.job_id}", soft_wrap=True)
        return
    console.print(f"[green]Done:[/green] {store.parts_dir(state.job_id)}", soft_wrap=True)
    if publish:
        _publish(store, state.job_id)


def _show_storage(used: int) -> None:
    from studio.lessons import FREE_STORAGE

    console.print(
        f"Neon: đã dùng {used / 1e6:.0f} MB / {FREE_STORAGE / 1e6:.0f} MB miễn phí ({used / FREE_STORAGE:.0%})",
        soft_wrap=True, highlight=False,
    )


def _confirm_upload(folders: list[Path], with_audio: bool, yes: bool) -> None:
    """Show the space needed, and ask first when video is included or the free plan would overflow."""
    from studio.lessons import FREE_STORAGE, database_size, upload_size

    used = database_size()
    size, video = upload_size(folders, with_audio=with_audio)
    _show_storage(used)
    console.print(f"Sắp đưa lên: khoảng {size / 1e6:.1f} MB", highlight=False)
    warnings = []
    if video:
        warnings.append(
            f"Có {video / 1e6:.0f} MB video riêng (không có link YouTube). "
            "Nên dùng lệnh export để chép file .zip sang iPhone."
        )
    if used + size > FREE_STORAGE:
        warnings.append("Có thể vượt mức lưu trữ miễn phí. Nên xóa bớt bài cũ bằng lệnh unpublish.")
    for text in warnings:
        console.print(f"[yellow]Chú ý:[/yellow] {text}", soft_wrap=True, highlight=False)
    if warnings and not yes and not typer.confirm("Vẫn đưa lên Neon?", default=False):
        console.print("Đã dừng, chưa đưa gì lên.")
        raise typer.Exit()


def _publish(store: ProjectStore, target: str, with_audio: bool = True, yes: bool = False) -> None:
    from autofilm.core.films import FilmStore
    from studio.lessons import database_size, publish_episode

    films = FilmStore(store)
    episodes = [s.job_id for s in films.episodes(target)] if films.exists(target) else [target]
    base = get_settings().env("APP_URL").rstrip("/")
    ready = {e: sorted(p.parent for p in store.parts_dir(e).glob("*/lesson.json")) for e in episodes}
    ready = {e: folders for e, folders in ready.items() if folders}
    if not ready:
        console.print("[red]No exported lessons found. Check: film list[/red]")
        raise typer.Exit(code=1)
    _confirm_upload([f for folders in ready.values() for f in folders], with_audio, yes)
    for episode_id, folders in ready.items():
        ids = publish_episode(folders, with_audio=with_audio)
        console.print(f"Published {episode_id}: {len(ids)} parts", soft_wrap=True)
    _show_storage(database_size())
    film_id = target if films.exists(target) else store.load_state(target).input.get("film_id") or target
    console.print(f"[green]Online:[/green] {base}/film/{film_id}", soft_wrap=True)


@app.command()
def publish(
    target: str = typer.Argument(..., help="Film id (all episodes) or episode id"),
    no_audio: bool = typer.Option(False, "--no-audio", help="Skip the audio files of video lessons to save storage"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Upload without asking, even with video files or little space left"),
) -> None:
    """Upload a film or one episode to Neon so the Vercel studio can show it."""
    get_settings()
    _publish(ProjectStore(), target, with_audio=not no_audio, yes=yes)


@app.command()
def unpublish(target: str = typer.Argument(..., help="Film, episode or lesson id to remove from the online studio")) -> None:
    """Remove a film, an episode or a single lesson from the online studio."""
    from studio.lessons import unpublish as remove

    get_settings()
    kind = remove(target)
    console.print(f"Removed {kind}: {target}" if kind else "Nothing with that id is online.")


@app.command()
def studio(port: int = typer.Option(8000, help="Local port")) -> None:
    """Open the learning player locally."""
    import uvicorn

    from app import app as web
    from autofilm.core.export_api import router as export_router

    web.include_router(export_router)
    console.print(f"Studio: http://127.0.0.1:{port}")
    uvicorn.run(web, host="127.0.0.1", port=port)


@app.command()
def export(
    film_id: str = typer.Argument(..., help="Film id to package for the phone"),
    episodes: str | None = typer.Option(None, help="Episodes to include, e.g. 1-5,8 (default: all)"),
    audio_only: bool = typer.Option(False, "--audio-only", help="Leave out video files"),
    quality: str = typer.Option("720", help="Video quality: 720, 480 or original"),
    output: Path | None = typer.Option(None, help="Output .zip path"),
) -> None:
    """Export a film as one .zip to copy to your phone."""
    from autofilm.core.packs import export_pack, parse_episodes

    with console.status("Exporting...") as status:
        try:
            path = export_pack(
                ProjectStore(), film_id, output, episodes=parse_episodes(episodes), audio_only=audio_only,
                quality=quality, on_progress=lambda d, t: status.update(f"Exporting {d}/{t}"),
            )
        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            _fail(exc)
    console.print(f"[green]Exported:[/green] {path} ({path.stat().st_size / 1e6:.1f} MB)", soft_wrap=True)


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
