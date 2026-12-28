from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field


ROOT_DIR = Path(__file__).resolve().parents[2]


class LLMProviderConfig(BaseModel):
    name: str
    enabled: bool = True
    model: str
    api_key_env: str
    timeout_seconds: int | None = None
    fallback_models: list[str] = Field(default_factory=list)


class ASRProviderConfig(BaseModel):
    name: str
    enabled: bool = True
    model: str
    api_key_env: str | None = None
    device: str | None = None
    compute_type: str | None = None


class LLMConfig(BaseModel):
    timeout_seconds: int = 60
    max_retries: int = 3
    providers: list[LLMProviderConfig] = Field(default_factory=list)


class ASRConfig(BaseModel):
    timeout_seconds: int = 180
    providers: list[ASRProviderConfig] = Field(default_factory=list)


class TTSConfig(BaseModel):
    default_voice_en: str = "en-US-JennyNeural"
    default_voice_vi: str = "vi-VN-HoaiMyNeural"


class MediaConfig(BaseModel):
    ffmpeg_preset: str = "veryfast"
    video_codec: str = "libx264"
    audio_codec: str = "aac"
    crf: int = 23
    fonts: dict[str, str] = Field(default_factory=dict)


class Settings(BaseModel):
    root_dir: Path = ROOT_DIR
    workspace_dir: Path = ROOT_DIR / "workspace"
    providers_file: Path = ROOT_DIR / "config" / "providers.yaml"
    llm: LLMConfig = Field(default_factory=LLMConfig)
    asr: ASRConfig = Field(default_factory=ASRConfig)
    tts: TTSConfig = Field(default_factory=TTSConfig)
    media: MediaConfig = Field(default_factory=MediaConfig)

    def env(self, name: str, default: str = "") -> str:
        return os.getenv(name, default).strip()

    def has_env(self, name: str) -> bool:
        return bool(self.env(name))


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Config file must be a mapping: {path}")
    return data


def load_preset(name: str) -> dict[str, Any]:
    path = ROOT_DIR / "config" / "presets" / f"{name}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Preset not found: {path}")
    return _read_yaml(path)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    load_dotenv(ROOT_DIR / ".env")
    raw = _read_yaml(ROOT_DIR / "config" / "providers.yaml")
    workspace = raw.get("workspace_dir", "workspace")
    settings = Settings(
        workspace_dir=(ROOT_DIR / workspace).resolve(),
        llm=LLMConfig.model_validate(raw.get("llm") or {}),
        asr=ASRConfig.model_validate(raw.get("asr") or {}),
        tts=TTSConfig.model_validate(raw.get("tts") or {}),
        media=MediaConfig.model_validate(raw.get("media") or {}),
    )
    settings.workspace_dir.mkdir(parents=True, exist_ok=True)
    return settings
