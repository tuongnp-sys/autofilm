from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from autofilm.core.models import Transcript


class ProviderError(RuntimeError):
    """Raised when a provider cannot complete a request."""


class LLMProvider(ABC):
    name: str

    @abstractmethod
    def complete(self, prompt: str, *, system: str | None = None, json_mode: bool = False) -> str:
        raise NotImplementedError

    def complete_json(self, prompt: str, *, system: str | None = None) -> Any:
        raise NotImplementedError


class ASRProvider(ABC):
    name: str

    @abstractmethod
    def transcribe(self, audio_path: Path, *, language: str | None = "en") -> Transcript:
        raise NotImplementedError


class TTSProvider(ABC):
    name: str

    @abstractmethod
    async def synthesize(self, text: str, output_path: Path, *, voice: str) -> list[dict[str, Any]]:
        raise NotImplementedError
