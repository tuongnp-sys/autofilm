from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import edge_tts

from autofilm.core.config import Settings, get_settings
from autofilm.providers.base import ProviderError, TTSProvider


class EdgeTTSProvider(TTSProvider):
    name = "edge_tts"

    async def synthesize(
        self, text: str, output_path: Path, *, voice: str, boundary: str = "WordBoundary"
    ) -> list[dict[str, Any]]:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        communicate = edge_tts.Communicate(text, voice=voice, boundary=boundary, max_retries=0)
        words: list[dict[str, Any]] = []
        audio = bytearray()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio.extend(chunk["data"])
            elif chunk["type"] in {"WordBoundary", "SentenceBoundary"}:
                start = float(chunk.get("offset", 0)) / 10_000_000
                duration = float(chunk.get("duration", 0)) / 10_000_000
                words.append(
                    {
                        "word": chunk.get("text", ""),
                        "start": start,
                        "end": start + duration,
                    }
                )
        if not audio:
            raise ProviderError("edge-tts returned empty audio")
        output_path.write_bytes(bytes(audio))
        return words


class TTSClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.provider = EdgeTTSProvider()

    def default_voice(self, language: str = "en") -> str:
        if language.lower().startswith("vi"):
            return self.settings.tts.default_voice_vi
        return self.settings.tts.default_voice_en

    def synthesize(
        self,
        text: str,
        output_path: Path,
        *,
        language: str = "en",
        voice: str | None = None,
    ) -> list[dict[str, Any]]:
        chosen = voice or self.default_voice(language)
        fallback = "vi-VN-NamMinhNeural" if chosen.startswith("vi") else "en-US-GuyNeural"
        last_error: Exception | None = None
        attempts = [
            (chosen, "WordBoundary"),
            (chosen, "WordBoundary"),
            (chosen, "SentenceBoundary"),
            (fallback, "WordBoundary"),
            (chosen, "WordBoundary"),
        ]
        for attempt, (candidate, boundary) in enumerate(attempts):
            try:
                return asyncio.run(self.provider.synthesize(text, output_path, voice=candidate, boundary=boundary))
            except Exception as exc:  # noqa: BLE001 - edge-tts raises several transient errors
                last_error = exc
                time.sleep(0.8 * (attempt + 1))
        raise ProviderError(f"edge-tts failed: {last_error}")
