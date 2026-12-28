from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

import httpx

from autofilm.core.config import Settings, get_settings
from autofilm.core.models import Transcript, TranscriptSegment, WordTiming
from autofilm.providers.base import ASRProvider, ProviderError


def decode_audio(path: Path):
    """Decode to 16 kHz mono float32 with FFmpeg, independent of the PyAV version."""
    import numpy as np

    from autofilm.media.ffmpeg_ops import find_binary

    result = subprocess.run(
        [find_binary("ffmpeg"), "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
        capture_output=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        raise ProviderError(f"Could not decode audio: {result.stderr.decode('utf-8', 'replace')[-500:]}")
    return np.frombuffer(result.stdout, dtype=np.float32)


class GroqASRProvider(ASRProvider):
    name = "groq"

    def __init__(self, api_key: str, model: str, timeout: int) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def transcribe(self, audio_path: Path, *, language: str | None = "en") -> Transcript:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        data: dict = {
            "model": self.model,
            "response_format": "verbose_json",
            "timestamp_granularities[]": ["word", "segment"],
        }
        if language:
            data["language"] = language
        upload = audio_path
        if audio_path.stat().st_size > 20 * 1024 * 1024:
            from autofilm.media.ffmpeg_ops import compress_audio

            upload = compress_audio(audio_path, audio_path.with_suffix(".groq.mp3"))
        with upload.open("rb") as handle, httpx.Client(timeout=self.timeout) as client:
            response = client.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers=headers,
                data=data,
                files={"file": (upload.name, handle, "application/octet-stream")},
            )
        if response.status_code >= 400:
            raise ProviderError(f"groq ASR HTTP {response.status_code}: {response.text[:400]}")
        payload = response.json()
        return _from_verbose_json(payload, source="groq")


class FasterWhisperASRProvider(ASRProvider):
    name = "faster_whisper"

    def __init__(self, model: str, device: str = "cpu", compute_type: str = "int8") -> None:
        self.model_name = model
        self.device = device
        self.compute_type = compute_type
        self._model = None

    def _load(self):
        if self._model is None:
            os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
            logging.getLogger("huggingface_hub").setLevel(logging.ERROR)
            from faster_whisper import WhisperModel

            self._model = WhisperModel(
                self.model_name,
                device=self.device,
                compute_type=self.compute_type,
            )
        return self._model

    def transcribe(self, audio_path: Path, *, language: str | None = "en") -> Transcript:
        model = self._load()
        segments_iter, info = model.transcribe(
            decode_audio(audio_path),
            language=language,
            word_timestamps=True,
            vad_filter=True,
        )
        segments: list[TranscriptSegment] = []
        for index, segment in enumerate(segments_iter, start=1):
            words = [
                WordTiming(
                    word=word.word.strip(),
                    start=float(word.start or 0.0),
                    end=float(word.end or 0.0),
                    confidence=float(word.probability) if word.probability is not None else None,
                )
                for word in (segment.words or [])
                if word.word and word.word.strip()
            ]
            segments.append(
                TranscriptSegment(
                    id=index,
                    start=float(segment.start or 0.0),
                    end=float(segment.end or 0.0),
                    text=segment.text.strip(),
                    words=words,
                )
            )
        return Transcript(
            language=getattr(info, "language", language or "en"),
            duration=float(getattr(info, "duration", 0.0) or 0.0),
            source="faster_whisper",
            segments=segments,
        )


def _from_verbose_json(payload: dict, source: str) -> Transcript:
    raw_segments = payload.get("segments") or []
    raw_words = payload.get("words") or []
    segments: list[TranscriptSegment] = []
    for index, segment in enumerate(raw_segments, start=1):
        start = float(segment.get("start") or 0.0)
        end = float(segment.get("end") or 0.0)
        words = [
            WordTiming(
                word=str(word.get("word") or "").strip(),
                start=float(word.get("start") or 0.0),
                end=float(word.get("end") or 0.0),
            )
            for word in raw_words
            if start <= (float(word.get("start") or 0.0) + float(word.get("end") or 0.0)) / 2 < end
            and str(word.get("word") or "").strip()
        ]
        segments.append(
            TranscriptSegment(
                id=index,
                start=start,
                end=end,
                text=str(segment.get("text") or "").strip(),
                words=words,
            )
        )
    if not segments and payload.get("text"):
        segments.append(
            TranscriptSegment(
                id=1,
                start=0.0,
                end=float(payload.get("duration") or 0.0),
                text=str(payload["text"]).strip(),
            )
        )
    return Transcript(
        language=str(payload.get("language") or "en"),
        duration=float(payload.get("duration") or 0.0) or None,
        source=source,
        segments=segments,
    )


class ASRClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.providers = self._build_providers()

    def _build_providers(self) -> list[ASRProvider]:
        built: list[ASRProvider] = []
        timeout = self.settings.asr.timeout_seconds
        for item in self.settings.asr.providers:
            if not item.enabled:
                continue
            if item.name == "groq":
                api_key = self.settings.env(item.api_key_env or "GROQ_API_KEY")
                if api_key:
                    built.append(GroqASRProvider(api_key, item.model, timeout))
            elif item.name == "faster_whisper":
                built.append(
                    FasterWhisperASRProvider(
                        item.model,
                        device=item.device or "cpu",
                        compute_type=item.compute_type or "int8",
                    )
                )
        return built

    def available(self) -> list[str]:
        return [provider.name for provider in self.providers]

    def transcribe(self, audio_path: Path, *, language: str | None = "en") -> Transcript:
        if not self.providers:
            raise ProviderError("No ASR provider available")
        errors: list[str] = []
        for provider in self.providers:
            try:
                return provider.transcribe(audio_path, language=language)
            except Exception as exc:  # noqa: BLE001 - fallback to local whisper
                errors.append(f"{provider.name}: {exc}")
        raise ProviderError("All ASR providers failed: " + " | ".join(errors))
