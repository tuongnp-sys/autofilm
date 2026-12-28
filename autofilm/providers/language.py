"""Keyless helpers for translation and pronunciation."""

from __future__ import annotations

import html
import json
import logging
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import httpx

from autofilm.core.config import get_settings

NLLB_REPO = "JustFrederik/nllb-200-distilled-600M-ct2-int8"
_lock = threading.Lock()
_translations: dict[str, str] = {}


class _LocalTranslator:
    def __init__(self) -> None:
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        logging.getLogger("huggingface_hub").setLevel(logging.ERROR)
        import ctranslate2
        from huggingface_hub import snapshot_download
        from tokenizers import Tokenizer

        files = ["config.json", "model.bin", "shared_vocabulary.txt", "tokenizer.json"]
        try:
            folder = Path(snapshot_download(NLLB_REPO, allow_patterns=files, local_files_only=True))
            if not all((folder / name).is_file() for name in files):
                raise FileNotFoundError(folder)
        except Exception:  # noqa: BLE001 - first run downloads the model
            folder = Path(snapshot_download(NLLB_REPO, allow_patterns=files))
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.model = ctranslate2.Translator(str(folder), device="cpu", compute_type="int8")

    def translate(self, texts: list[str]) -> list[str]:
        # NLLB tends to drop everything after the first sentence, so translate sentence by sentence.
        groups = [[s for s in re.split(r"(?<=[.!?])\s+", t) if s] for t in texts]
        flat = list(dict.fromkeys(s for g in groups for s in g))
        done = dict(zip(flat, self._translate(flat)))
        return [" ".join(done[s] for s in g).strip() for g in groups]

    def _translate(self, texts: list[str]) -> list[str]:
        batch = [["eng_Latn", *self.tokenizer.encode(t, add_special_tokens=False).tokens[:200], "</s>"] for t in texts]
        results = self.model.translate_batch(
            batch,
            target_prefix=[["vie_Latn"]] * len(batch),
            beam_size=3,
            max_batch_size=16,
            max_decoding_length=160,
            repetition_penalty=1.1,
        )
        out = []
        for result in results:
            ids = [self.tokenizer.token_to_id(tok) for tok in result.hypotheses[0][1:]]
            out.append(self.tokenizer.decode([i for i in ids if i is not None]).strip())
        return out


@lru_cache(maxsize=1)
def _local() -> _LocalTranslator | None:
    if os.getenv("AUTOFILM_TRANSLATOR", "local").lower() == "mymemory":
        return None
    try:
        return _LocalTranslator()
    except Exception:  # noqa: BLE001 - fall back to the online service
        return None


def _mymemory(query: str) -> str:
    if len(query.encode("utf-8")) > 480:
        query = query.encode("utf-8")[:480].decode("utf-8", "ignore")
    try:
        response = httpx.get(
            "https://api.mymemory.translated.net/get",
            params={"q": query, "langpair": "en|vi"},
            timeout=20,
        )
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError):
        return ""
    if data.get("quotaFinished") or str(data.get("responseStatus")) != "200":
        return ""
    translated = html.unescape(str((data.get("responseData") or {}).get("translatedText") or "")).strip()
    translated = translated.lstrip("-–— ").strip()
    return "" if translated.lower() == query.lower() else translated


def translate_many(texts: list[str]) -> dict[str, str]:
    wanted = list(dict.fromkeys(t.strip() for t in texts if t.strip()))
    missing = [t for t in wanted if t not in _translations]
    if missing:
        local = _local()
        results = local.translate(missing) if local else [_mymemory(t) for t in missing]
        for text, vi in zip(missing, results):
            if vi:
                _translations[text] = vi
    return {t: _translations.get(t, "") for t in wanted}


def translate_en_vi(text: str) -> str:
    query = text.strip()
    return translate_many([query]).get(query, "") if query else ""


@lru_cache(maxsize=1)
def _ipa_cache() -> dict[str, str | None]:
    path = _ipa_path()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _ipa_path() -> Path:
    return get_settings().workspace_dir / "_cache" / "ipa.json"


def _fetch_ipa(word: str) -> tuple[bool, str | None]:
    try:
        response = httpx.get(
            f"https://api.dictionaryapi.dev/api/v2/entries/en/{word}",
            timeout=10,
            follow_redirects=True,
        )
        if response.status_code == 404:
            return True, None
        if response.status_code != 200:
            return False, None
        entries = response.json()
    except (httpx.HTTPError, ValueError):
        return False, None
    if not isinstance(entries, list):
        return True, None
    for entry in entries:
        if entry.get("phonetic"):
            return True, entry["phonetic"]
        for item in entry.get("phonetics") or []:
            if item.get("text"):
                return True, item["text"]
    return True, None


_ipa_failed: set[str] = set()


def prefetch_ipa(words: list[str]) -> None:
    cache = _ipa_cache()
    missing = [w for w in dict.fromkeys(w.lower() for w in words) if w not in cache and w not in _ipa_failed]
    if not missing or len(_ipa_failed) > 20:
        return
    with ThreadPoolExecutor(8) as pool:
        for word, (ok, ipa) in zip(missing, pool.map(_fetch_ipa, missing)):
            if ok:
                cache[word] = ipa
            else:
                _ipa_failed.add(word)
    path = _ipa_path()
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


def lookup_ipa(word: str) -> str | None:
    key = word.lower()
    prefetch_ipa([key])
    return _ipa_cache().get(key)
