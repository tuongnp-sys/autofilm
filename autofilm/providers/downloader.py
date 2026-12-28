from __future__ import annotations

import re
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, urlparse

from autofilm.media.ffmpeg_ops import find_binary, probe
from autofilm.providers.base import ProviderError


@dataclass
class SourceMedia:
    path: str
    title: str
    url: str = ""
    license: str | None = None
    uploader: str | None = None
    duration: float = 0.0
    youtube_id: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def is_creative_commons(license_name: str | None) -> bool:
    text = (license_name or "").lower()
    return "creative commons" in text or text.startswith("cc ") or "cc-by" in text or "public domain" in text


def youtube_id(url: str) -> str | None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    parts = [p for p in parsed.path.split("/") if p]
    candidate = None
    if host == "youtu.be" and parts:
        candidate = parts[0]
    elif host in {"youtube.com", "music.youtube.com", "youtube-nocookie.com"}:
        if parts and parts[0] == "watch":
            candidate = parse_qs(parsed.query).get("v", [None])[0]
        elif len(parts) >= 2 and parts[0] in {"shorts", "embed", "live"}:
            candidate = parts[1]
    return candidate if candidate and re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate) else None


def _ydl_options(target_dir: Path, **extra) -> dict:
    options = {
        "outtmpl": str(target_dir / "source.%(ext)s"),
        "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "ffmpeg_location": str(Path(find_binary("ffmpeg")).parent),
        "js_runtimes": {"deno": {}, "node": {}},
    }
    options.update(extra)
    return options


def search_videos(query: str, *, limit: int = 5, creative_commons: bool = True) -> list[dict]:
    import yt_dlp

    if creative_commons:
        # YouTube search filter for Creative Commons licensed uploads.
        target = f"https://www.youtube.com/results?search_query={quote_plus(query)}&sp=EgIwAQ%253D%253D"
    else:
        target = f"ytsearch{limit}:{query}"
    options = {"quiet": True, "no_warnings": True, "extract_flat": True, "playlistend": limit}
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(target, download=False)
    results = []
    for entry in (info or {}).get("entries") or []:
        if not entry:
            continue
        url = entry.get("url") or entry.get("webpage_url") or ""
        if url and not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={entry.get('id') or url}"
        results.append(
            {
                "title": entry.get("title") or "",
                "url": url,
                "duration": entry.get("duration"),
                "uploader": entry.get("channel") or entry.get("uploader"),
            }
        )
    return results


def peek_title(source: str) -> str:
    if not source.startswith(("http://", "https://")):
        return Path(source).stem
    import yt_dlp

    options = {"quiet": True, "no_warnings": True, "noplaylist": True, "js_runtimes": {"deno": {}, "node": {}}}
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(source, download=False, process=False)
    except yt_dlp.utils.DownloadError as exc:
        raise ProviderError(f"yt-dlp failed: {exc}") from exc
    return (info or {}).get("title") or youtube_id(source) or "video"


def fetch_source(
    source: str,
    target_dir: Path,
    *,
    require_cc: bool = False,
    max_duration: float | None = None,
) -> SourceMedia:
    target_dir.mkdir(parents=True, exist_ok=True)
    local = Path(source).expanduser()
    if not source.startswith(("http://", "https://")):
        if not local.is_file():
            raise ProviderError(f"Source is neither a URL nor an existing file: {source}")
        destination = target_dir / f"source{local.suffix.lower()}"
        if local.resolve() != destination.resolve():
            shutil.copy2(local, destination)
        info = probe(destination)
        return SourceMedia(
            path=str(destination),
            title=local.stem,
            url=str(local.resolve()),
            license="local file",
            duration=float(info.get("format", {}).get("duration") or 0.0),
        )

    import yt_dlp

    embed_id = youtube_id(source)
    try:
        with yt_dlp.YoutubeDL(_ydl_options(target_dir)) as ydl:
            info = ydl.extract_info(source, download=False)
        license_name = info.get("license")
        if require_cc and not is_creative_commons(license_name):
            raise ProviderError(f"Video is not Creative Commons licensed (license: {license_name or 'unknown'})")
        duration = float(info.get("duration") or 0.0)
        if max_duration and duration > max_duration:
            raise ProviderError(f"Video is {duration:.0f}s long, above the {max_duration:.0f}s limit")
        if embed_id and info.get("playable_in_embed") is False:
            raise ProviderError("The owner of this YouTube video does not allow embedding")
        with yt_dlp.YoutubeDL(_ydl_options(target_dir)) as ydl:
            info = ydl.extract_info(source, download=True)
    except yt_dlp.utils.DownloadError as exc:
        raise ProviderError(f"yt-dlp failed: {exc}") from exc

    downloads = info.get("requested_downloads") or []
    path = Path(downloads[0]["filepath"]) if downloads and downloads[0].get("filepath") else None
    if path is None or not path.exists():
        candidates = [p for p in target_dir.glob("source.*") if p.suffix.lower() not in {".part", ".ytdl", ".json"}]
        if not candidates:
            raise ProviderError("yt-dlp finished without producing a media file")
        path = candidates[0]
    return SourceMedia(
        path=str(path),
        title=info.get("title") or "video",
        url=info.get("webpage_url") or source,
        license=info.get("license"),
        uploader=info.get("uploader") or info.get("channel"),
        duration=float(info.get("duration") or 0.0),
        youtube_id=embed_id,
    )
