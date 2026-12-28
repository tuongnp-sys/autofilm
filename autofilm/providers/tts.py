from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import edge_tts

from autofilm.core.config import Settings, get_settings
from autofilm.providers.base import ProviderError, TTSProvider


class EdgeTTSProvider(TTSProvider):
    name = "edge_tts"

    async def synthesize(self, text: str, output_path: Path, *, voice: str) -> list[dict[str, Any]]:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        communicate = edge_tts.Communicate(text, voice=voice, boundary="WordBoundary")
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
        return asyncio.run(self.provider.synthesize(text, output_path, voice=chosen))
