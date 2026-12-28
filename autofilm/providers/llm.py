from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from autofilm.core.config import Settings, get_settings
from autofilm.providers.base import LLMProvider, ProviderError


JSON_BLOCK = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def extract_json(text: str) -> Any:
    candidate = text.strip()
    fenced = JSON_BLOCK.search(candidate)
    if fenced:
        candidate = fenced.group(1).strip()
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        starts = [index for index in (candidate.find("{"), candidate.find("[")) if index >= 0]
        if not starts:
            raise ProviderError("LLM response did not contain JSON")
        try:
            payload, _ = json.JSONDecoder().raw_decode(candidate[min(starts) :])
        except json.JSONDecodeError as exc:
            raise ProviderError(f"LLM JSON payload was invalid: {exc}") from exc
        return payload


class RetryableProviderError(ProviderError):
    """Transient failure worth retrying on the same provider."""


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout: int) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def complete(self, prompt: str, *, system: str | None = None, json_mode: bool = False) -> str:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent"
        )
        user_text = prompt if not json_mode else f"{prompt}\n\nReturn valid JSON only."
        payload: dict[str, Any] = {"contents": [{"role": "user", "parts": [{"text": user_text}]}]}
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        if json_mode:
            payload["generationConfig"] = {"responseMimeType": "application/json"}
        with httpx.Client(timeout=self.timeout) as client:
            response = client.post(url, headers={"x-goog-api-key": self.api_key}, json=payload)
            _raise_for_status(response, self.name)
            data = response.json()
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"Unexpected Gemini response: {str(data)[:400]}") from exc
        if not text:
            raise ProviderError("Gemini returned an empty response")
        return text


class OpenAICompatProvider(LLMProvider):
    def __init__(self, name: str, api_key: str, model: str, base_url: str, timeout: int) -> None:
        self.name = name
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def complete(self, prompt: str, *, system: str | None = None, json_mode: bool = False) -> str:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        user_text = prompt if not json_mode else f"{prompt}\n\nReturn valid JSON only."
        messages.append({"role": "user", "content": user_text})
        payload: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": 0.2}
        if json_mode and self.name != "openrouter":
            payload["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        if self.name == "openrouter":
            headers["HTTP-Referer"] = "https://autofilm-rosy.vercel.app"
            headers["X-Title"] = "AutoFilm"
        with httpx.Client(timeout=self.timeout) as client:
            response = client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
            _raise_for_status(response, self.name)
            data = response.json()
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"Unexpected {self.name} response: {str(data)[:400]}") from exc
        if not text:
            raise ProviderError(f"{self.name} returned an empty response")
        return text


def _raise_for_status(response: httpx.Response, provider: str) -> None:
    if response.status_code == 429:
        raise RetryableProviderError(f"{provider} rate limited (429)")
    if response.status_code >= 500:
        raise RetryableProviderError(f"{provider} HTTP {response.status_code}: {response.text[:400]}")
    if response.status_code >= 400:
        raise ProviderError(f"{provider} HTTP {response.status_code}: {response.text[:400]}")


class LLMClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.providers = self._build_providers()
        self.last_provider: str | None = None

    def _build_providers(self) -> list[LLMProvider]:
        built: list[LLMProvider] = []
        timeout = self.settings.llm.timeout_seconds
        for item in self.settings.llm.providers:
            if not item.enabled:
                continue
            api_key = self.settings.env(item.api_key_env)
            if not api_key:
                continue
            if item.name == "gemini":
                built.append(GeminiProvider(api_key, item.model, timeout))
            elif item.name == "groq":
                built.append(
                    OpenAICompatProvider(
                        "groq",
                        api_key,
                        item.model,
                        "https://api.groq.com/openai/v1",
                        timeout,
                    )
                )
            elif item.name == "openrouter":
                built.append(
                    OpenAICompatProvider(
                        "openrouter",
                        api_key,
                        item.model,
                        "https://openrouter.ai/api/v1",
                        timeout,
                    )
                )
        return built

    def available(self) -> list[str]:
        return [provider.name for provider in self.providers]

    def _run(self, prompt: str, system: str | None, json_mode: bool, parse: bool) -> Any:
        if not self.providers:
            raise ProviderError(
                "No LLM API key configured. Set GEMINI_API_KEY, GROQ_API_KEY, or OPENROUTER_API_KEY."
            )
        errors: list[str] = []
        retries = max(1, self.settings.llm.max_retries)
        for provider in self.providers:
            for attempt in range(1, retries + 1):
                try:
                    text = provider.complete(prompt, system=system, json_mode=json_mode)
                    result = extract_json(text) if parse else text
                    self.last_provider = provider.name
                    return result
                except (RetryableProviderError, httpx.TransportError) as exc:
                    errors.append(f"{provider.name} attempt {attempt}: {exc}")
                    if attempt < retries:
                        time.sleep(min(2**attempt, 8))
                except Exception as exc:  # noqa: BLE001 - fallback across free providers
                    errors.append(f"{provider.name}: {exc}")
                    break
        raise ProviderError("All LLM providers failed: " + " | ".join(errors))

    def complete(self, prompt: str, *, system: str | None = None, json_mode: bool = False) -> str:
        return self._run(prompt, system, json_mode, parse=False)

    def complete_json(self, prompt: str, *, system: str | None = None) -> Any:
        return self._run(prompt, system, True, parse=True)
