"""Keyless fallback helpers for translation and pronunciation."""

from __future__ import annotations

import html

import httpx


def translate_en_vi(text: str) -> str:
    query = text.strip()
    if not query:
        return ""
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


def lookup_ipa(word: str) -> str | None:
    try:
        response = httpx.get(
            f"https://api.dictionaryapi.dev/api/v2/entries/en/{word.lower()}",
            timeout=15,
            follow_redirects=True,
        )
        if response.status_code != 200:
            return None
        entries = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if entry.get("phonetic"):
            return entry["phonetic"]
        for item in entry.get("phonetics") or []:
            if item.get("text"):
                return item["text"]
    return None
